"""Agent steps as plain functions: (state, deps) -> state update.

Kept free of LangGraph imports so every step is unit-testable with a fake LLM.
graph.py wires them into a LangGraph StateGraph with a human-in-the-loop gate.

Flow:  ingest -> understand -> resolve_filters -> validate -> explain -> respond -> [await user]
                     ^  (repair, max 2) ______________|
       understand -> respond   when the user asked a question or a clarification is needed
"""
from __future__ import annotations

import json
import re
import logging
import operator
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Callable, TypedDict

from psycopg import Connection
from pydantic import ValidationError

from ..query.compiler import SpecError
from ..query.spec import QuerySpec
from ..query.validator import SqlRejected
from ..services import catalog as cat
from ..services.users import CurrentUser
from . import prompts
from .context import build_context, value_list_for
from .llm import LLMClient, LLMError

log = logging.getLogger("dataport.agent")

MAX_REPAIRS = 2
HISTORY_TURNS = 6


class AgentState(TypedDict, total=False):
    messages: Annotated[list[dict], operator.add]   # chat transcript (appended)
    user_message: str                               # current user turn
    spec: dict | None                               # last accepted spec (what the editor shows)
    draft: dict | None                              # spec being built this turn
    action: str                                     # build | answer | clarify | decline
    llm_error: str                                  # set when the model couldn't be reached (evals: not a real answer)
    assumptions: list[str]
    notes: list[str]                                # corrections made deterministically
    issues: list[dict]                              # [{field, message}]
    attempts: int
    compiled: dict | None
    explanation: str
    answer: str
    question: str
    reply: str
    status: str                                     # ready | answered | needs_clarification | confirmed


@dataclass
class Deps:
    conn: Connection
    user: CurrentUser
    llm: LLMClient
    today: date
    compile: Callable[[QuerySpec], dict]           # compile + validate; raises SpecError / SqlRejected


# ---------------------------------------------------------------- helpers
def _normalize_spec(raw: dict | None, previous: dict | None) -> dict | None:
    """Fill defaults and coerce types so small model slips don't cost a repair round-trip."""
    if not isinstance(raw, dict) or not raw.get("dataset"):
        return None
    filters = []
    for f in raw.get("filters") or []:
        if not isinstance(f, dict) or not f.get("column") or not f.get("op"):
            continue
        vals = f.get("values")
        if vals is None:
            vals = [] if f["op"] in ("is_null", "not_null") else [f.get("value", "")]
        if not isinstance(vals, list):
            vals = [vals]
        filters.append({"column": str(f["column"]), "op": str(f["op"]),
                        "values": ["true" if v is True else "false" if v is False else str(v) for v in vals]})
    tr = raw.get("time_range")
    if not (isinstance(tr, dict) and tr.get("preset")):
        tr = None
    else:
        tr = {k: tr.get(k) for k in ("preset", "column", "start", "end") if tr.get(k) is not None}
    sort = [s for s in (raw.get("sort") or []) if isinstance(s, dict) and s.get("column")]
    row_cap = raw.get("row_cap") or (previous or {}).get("row_cap") or 100_000

    def pick(d: Any, keys: tuple[str, ...]) -> dict:
        return {k: d[k] for k in keys if isinstance(d, dict) and d.get(k) not in (None, "", [])}

    group_by = [{"column": g} if isinstance(g, str) else pick(g, ("column", "grain")) for g in raw.get("group_by") or []]
    measures = []
    for m in raw.get("measures") or []:
        m = pick(m, ("fn", "column", "name"))
        if m.get("column") in ("*", "rows"):
            m.pop("column")
        if m.get("fn"):
            measures.append(m)
    windows = [pick(w, ("fn", "measure", "partition_by", "order", "top", "name")) for w in raw.get("windows") or []]
    mfilters = [{**pick(f, ("measure", "op")), "values": [str(v) for v in (f.get("values") or [f.get("value", "")])]}
                for f in raw.get("measure_filters") or [] if isinstance(f, dict)]
    summary = bool(measures or group_by)
    select = [] if summary else [str(s) for s in raw.get("select") or []]
    unmask = raw.get("unmask", (previous or {}).get("unmask") or [])
    return {
        "spec_version": 1, "dataset": str(raw["dataset"]), "joins": [str(j) for j in raw.get("joins") or []],
        "select": select, "filters": filters, "time_range": tr,
        "sort": [{"column": str(s["column"]), "direction": "desc" if s.get("direction") == "desc" else "asc"} for s in sort],
        "unmask": [] if summary else [str(u) for u in unmask if str(u) in select],
        "group_by": group_by, "measures": measures, "measure_filters": mfilters, "windows": windows,
        "row_cap": int(row_cap), "output": "csv",
    }


def _pydantic_issues(e: ValidationError) -> list[dict]:
    return [{"field": ".".join(str(x) for x in err["loc"]), "message": err["msg"]} for err in e.errors()]


def _split_ref(ref: str, base: str) -> tuple[str, str]:
    return (ref.split(".", 1)[0], ref.split(".", 1)[1]) if "." in ref else (base, ref)


# ---------------------------------------------------------------- nodes
def ingest(state: AgentState, deps: Deps) -> dict:
    return {
        "messages": [{"role": "user", "content": state["user_message"]}],
        "draft": None, "action": "", "assumptions": [], "notes": [], "issues": [], "attempts": 0,
        "explanation": "", "answer": "", "question": "",
    }


def understand(state: AgentState, deps: Deps) -> dict:
    current = state.get("spec")
    pinned = [current["dataset"], *current.get("joins", [])] if current else []
    system = prompts.spec_builder(build_context(deps.conn, deps.user, state["user_message"], pinned), deps.today)

    history = [m for m in state.get("messages", [])[:-1] if m["role"] in ("user", "assistant")][-HISTORY_TURNS:]
    msgs = [{"role": m["role"], "content": m["content"]} for m in history]
    msgs.append({"role": "user", "content": prompts.user_turn(state["user_message"], current)})
    if state.get("issues") and state.get("draft"):
        msgs.append({"role": "assistant", "content": json.dumps({"action": "build", "spec": state["draft"]})})
        msgs.append({"role": "user", "content": prompts.REPAIR.format(
            issues="\n".join(f"- {i['field']}: {i['message']}" for i in state["issues"]))})

    try:
        out = deps.llm.complete_json(system, msgs, node="understand")
    except LLMError as e:
        log.warning("understand failed: %s", e)
        busy = "has reached its usage limit for now" if e.rate_limited else "is unavailable right now"
        return {"action": "clarify", "llm_error": str(e), "issues": [],
                "question": f"The assistant {busy}. You can still build the request with the editor."}

    # "How many vendors did we pay…" is a request for numbers, not a question about the catalog: if the
    # model answered in words, ask it once more to build the summary instead.
    if out.get("action") == "answer" and _asks_for_numbers(state["user_message"]):
        try:
            out = deps.llm.complete_json(system, [*msgs, {"role": "assistant", "content": json.dumps(out)},
                                                  {"role": "user", "content": prompts.NUMBERS_NUDGE}],
                                         node="understand")
        except LLMError as e:
            log.warning("understand retry failed: %s", e)

    action = out.get("action") if out.get("action") in ("build", "answer", "clarify", "decline") else "build"
    update: dict[str, Any] = {"action": action, "assumptions": [str(a) for a in out.get("assumptions") or []][:6],
                              "answer": str(out.get("answer") or ""), "question": str(out.get("question") or "")}
    # Second line of defence: a free-text answer to a message that mentions nothing in the catalog
    # (no dataset, column, synonym or DataPort word) is treated as off-topic, whatever the model said.
    if action == "answer" and not current and not is_on_topic(deps.conn, state["user_message"]):
        log.info("answer to off-topic message suppressed")
        action = update["action"] = "decline"
    if action != "build":
        return {**update, "issues": []}

    draft = _normalize_spec(out.get("spec"), current)
    if draft is None:
        return {**update, "action": "clarify", "issues": [],
                "question": update["question"] or "Which data would you like: invoices, payments, vendors or ledger entries?"}
    try:
        QuerySpec(**draft)
    except ValidationError as e:
        return {**update, "draft": draft, "issues": _pydantic_issues(e), "attempts": state.get("attempts", 0) + 1}
    return {**update, "draft": draft, "issues": []}


_GENERAL_WORDS = {
    "data", "dataset", "datasets", "column", "columns", "field", "fields", "table", "tables", "extract", "extracts",
    "report", "request", "requests", "approve", "approval", "approver", "mask", "masked", "pii", "csv", "export",
    "dataport", "catalog", "finance", "payroll", "rows", "row", "filter", "filters", "hello", "hi", "hey",
    "fy", "quarter", "month", "gst", "tds", "inr", "lakh", "crore", "amount",
}
_STOP = {"the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "is", "are", "was", "were", "who", "me",
         "my", "it", "this", "that", "with", "by", "at", "be", "do", "does", "did", "you", "your", "i", "we", "please"}


def _words(text: str) -> set[str]:
    import re
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2 and w not in _STOP}


_NUMBER_CUES = re.compile(r"\b(how many|how much|number of|count of|total|sum of|average|avg|top \d+|biggest|largest|"
                          r"highest|lowest|rank|share of|per (month|quarter|year|state|vendor)|by (month|quarter|year))\b")


def _asks_for_numbers(message: str) -> bool:
    m = message.lower()
    return bool(_NUMBER_CUES.search(m)) and not re.search(r"\b(mean|means|meaning|what is the|define|definition)\b", m)


def is_on_topic(conn: Connection, message: str) -> bool:
    """True if the message shares a word with the catalog vocabulary or DataPort's own vocabulary."""
    rows = conn.execute(
        """SELECT d.code || ' ' || d.name || ' ' || coalesce(dm.name, '') || ' ' ||
                  coalesce(string_agg(c.name || ' ' || c.display_name || ' ' || array_to_string(c.synonyms, ' '), ' '), '') AS v
             FROM catalog.dataset d JOIN catalog.domain dm USING (domain_id)
             LEFT JOIN catalog.column_meta c USING (dataset_id)
            GROUP BY d.code, d.name, dm.name""").fetchall()
    vocab = set(_GENERAL_WORDS)
    for r in rows:
        vocab |= _words(r["v"].replace("_", " "))
    vocab |= {w[:-1] for w in vocab if w.endswith("s")}           # vendors -> vendor
    import re
    if re.match(r"\s*(hi|hey|hello|good (morning|afternoon|evening))\b", message.lower()) or "what can you" in message.lower():
        return True                                                  # greetings / "what can you do?"
    msg = _words(message)
    return bool(msg & vocab or {w[:-1] for w in msg if w.endswith("s")} & vocab)


def resolve_filters(state: AgentState, deps: Deps) -> dict:
    """Deterministic first (exact / case fix / trigram suggestion), LLM fallback constrained
    to the column's allowed values. Anything still unresolved becomes a question for the user."""
    draft = json.loads(json.dumps(state["draft"]))
    notes: list[str] = []
    issues: list[dict] = []
    for i, f in enumerate(draft["filters"]):
        if f["op"] in ("is_null", "not_null", "contains") or not f["values"]:
            continue
        ds_code, col_name = _split_ref(f["column"], draft["dataset"])
        ds = cat.get_dataset(deps.conn, deps.user, ds_code)
        col = cat.get_column(deps.conn, ds["dataset_id"], col_name) if ds else None
        if not col or not col["has_value_list"] or col["is_pii"]:
            continue                                   # compiler validates types/formats
        allowed = cat.allowed_values(deps.conn, deps.user, ds["dataset_id"], col_name)
        resolved: list[str] = []
        for r in cat.verify_values(deps.conn, col, f["values"], allowed):
            if r["status"] == "exact":
                resolved.append(r["value"])
            elif r["status"] == "corrected":
                resolved.append(r["value"])
            elif r["status"] == "suggestions":
                resolved.append(r["suggestions"][0])
                notes.append(f"Interpreted '{r['input']}' as '{r['suggestions'][0]}' ({col['display_name']}).")
            else:
                options = value_list_for(deps.conn, deps.user, ds_code, col_name)
                mapped: list[str] = []
                if options:
                    try:
                        out = deps.llm.complete_json(
                            "You map user wording to a column's allowed values.",
                            [{"role": "user", "content": prompts.VALUE_MAPPER.format(
                                display=col["display_name"], dataset=ds_code, column=col_name,
                                description=col["description"], allowed=" | ".join(options), value=r["input"])}],
                            node="resolve_filters", max_tokens=300)
                        mapped = [v for v in out.get("values") or [] if v in options]   # never trust unlisted values
                    except LLMError:
                        mapped = []
                if mapped:
                    resolved.extend(mapped)
                    notes.append(f"Interpreted '{r['input']}' as {', '.join(repr(m) for m in mapped)} ({col['display_name']}).")
                else:
                    sample = ", ".join(options[:8]) if options else "no listed values"
                    issues.append({"field": f"filters[{i}]",
                                   "message": f"I couldn't find '{r['input']}' in {col['display_name']}. Options include: {sample}."})
        f["values"] = list(dict.fromkeys(resolved))
        if len(f["values"]) > 1 and f["op"] in ("eq", "neq"):
            f["op"] = "in" if f["op"] == "eq" else "not_in"
    return {"draft": draft, "notes": notes, "issues": issues}


def validate(state: AgentState, deps: Deps) -> dict:
    try:
        compiled = deps.compile(QuerySpec(**state["draft"]))
    except ValidationError as e:
        return {"issues": _pydantic_issues(e), "attempts": state.get("attempts", 0) + 1}
    except SpecError as e:
        return {"issues": [{"field": i.field, "message": i.message} for i in e.issues],
                "attempts": state.get("attempts", 0) + 1}
    except SqlRejected:
        return {"issues": [{"field": "spec", "message": "Rejected by the safety validator"}], "attempts": MAX_REPAIRS}
    return {"spec": state["draft"], "compiled": compiled, "issues": []}


def explain(state: AgentState, deps: Deps) -> dict:
    c = state["compiled"]
    fallback = " ".join(c["summary"])
    try:
        out = deps.llm.complete_json(
            "You explain data extracts in plain language.",
            [{"role": "user", "content": prompts.EXPLAINER.format(
                summary="; ".join(c["summary"]), columns=", ".join(col["header"] for col in c["columns"]),
                reasons="; ".join(c["approval_reasons"]) or "none (self-approve)", sql=c["sql"])}],
            node="explain", max_tokens=400)
        return {"explanation": str(out.get("explanation") or fallback)}
    except LLMError:
        return {"explanation": fallback}


def respond(state: AgentState, deps: Deps) -> dict:
    action = state.get("action")
    if action == "decline":
        # fixed text: the model's own words are never shown for an off-topic message
        reply, status = prompts.DECLINE, "answered"
    elif action == "answer":
        reply, status = state.get("answer") or "I'm not sure.", "answered"
    elif action == "clarify":
        reply, status = state.get("question") or "Could you tell me a bit more?", "needs_clarification"
    elif state.get("issues"):
        reply = "I couldn't build that request yet:\n" + "\n".join(f"• {i['message']}" for i in state["issues"])
        status = "needs_clarification"
    else:
        parts = [state.get("explanation", "")]
        extra = (state.get("notes") or []) + (state.get("assumptions") or [])
        if extra:
            parts.append("Notes:\n" + "\n".join(f"• {n}" for n in extra))
        parts.append("Review it on the left, edit anything, or tell me what to change. Say \"looks good\" to confirm.")
        reply, status = "\n\n".join(p for p in parts if p), "ready"
    return {"reply": reply, "status": status, "messages": [{"role": "assistant", "content": reply}]}


# ---------------------------------------------------------------- routing
def after_understand(state: AgentState) -> str:
    if state.get("action") in ("answer", "clarify", "decline"):
        return "respond"
    if state.get("issues"):
        return "understand" if state.get("attempts", 0) < MAX_REPAIRS else "respond"
    return "resolve_filters"


def after_resolve(state: AgentState) -> str:
    return "respond" if state.get("issues") else "validate"


def after_validate(state: AgentState) -> str:
    if state.get("issues"):
        return "understand" if state.get("attempts", 0) < MAX_REPAIRS else "respond"
    return "explain"
