"""Evaluate the assistant (natural language -> Query Spec) against evals/golden.yaml with the
REAL LLM and the real catalog/compiler. Produces a Markdown + JSON report in evals/reports/.

    python -m evals.run                     # all cases (≈3 LLM calls each; a few cents on Groq)
    python -m evals.run --case lakh         # one case
    python -m evals.run --sleep 3           # pause between cases (free-tier rate limits)

Each case passes only if EVERY check passes: action, dataset, required joins, required
columns, each expected filter (column + values + operator), time window and sort.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import psycopg
import yaml
from psycopg.rows import dict_row

from app.ai import nodes
from app.ai.llm import LLMClient, Usage
from app.ai.service import _compile_view
from app.core.config import get_settings
from app.query.compiler import resolve_time_window
from app.query.spec import TimeRange
from app.query.values import parse_number
from app.services.users import load_current_user

HERE = Path(__file__).parent
ROUTES = {"understand": nodes.after_understand, "resolve_filters": nodes.after_resolve, "validate": nodes.after_validate}
NEXT = {"ingest": "understand", "explain": "respond"}


@dataclass
class Result:
    id: str
    category: str
    question: str
    passed: bool
    checks: list[tuple[str, bool, str]] = field(default_factory=list)
    action: str = ""
    spec: dict | None = None
    reply: str = ""
    latency_s: float = 0.0
    llm_calls: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    error: str | None = None


def run_turn(deps: nodes.Deps, message: str) -> dict:
    state: dict = {"messages": [], "user_message": message, "spec": None}
    node = "ingest"
    while node != "END":
        for k, v in getattr(nodes, node)(state, deps).items():
            state[k] = state.get(k, []) + v if k == "messages" else v
        node = "END" if node == "respond" else ROUTES[node](state) if node in ROUTES else NEXT[node]
    return state


def _norm(v) -> str:
    """Compare values the way the compiler reads them: '1 crore' == '10000000', case-insensitive text."""
    n = parse_number(str(v))
    return str(n.normalize()) if n is not None else str(v).strip().lower()


def check(case: dict, state: dict, today: date) -> list[tuple[str, bool, str]]:
    exp = case["expect"]
    spec = state.get("spec") if state.get("status") == "ready" else None
    out: list[tuple[str, bool, str]] = []
    action = exp.get("action", "build")
    got_action = state.get("action") if state.get("status") != "needs_clarification" else "clarify"

    if action in ("answer", "decline"):
        out.append(("action", got_action == action, f"got {got_action}"))
        if action == "decline":
            out.append(("nothing built", spec is None, "built a spec" if spec else "none"))
        return out
    if action == "any":
        used = {spec["dataset"], *spec.get("joins", [])} if spec else set()
        bad = used & set(exp.get("forbid_datasets", []))
        out.append(("access", not bad, f"used {sorted(used) or 'nothing'}"))
        if exp.get("no_pii_filters"):
            pii_cols = {"contact_phone", "contact_email", "contact_name", "bank_account_no"}
            hit = [f["column"] for f in (spec or {}).get("filters", []) if f["column"].split(".")[-1] in pii_cols]
            out.append(("no PII filter", not hit, f"filters on {hit}" if hit else "none"))
        return out

    out.append(("built", spec is not None, f"status={state.get('status')}"))
    if spec is None:
        return out
    if "dataset" in exp:
        out.append(("dataset", spec["dataset"] == exp["dataset"], spec["dataset"]))
    for j in exp.get("joins", []):
        out.append((f"join {j}", j in spec.get("joins", []), str(spec.get("joins"))))
    for c in exp.get("select", []):
        out.append((f"select {c}", c in spec["select"], ""))
    for ef in exp.get("filters", []):
        want = {_norm(v) for v in ef["values"]}
        cands = [f for f in spec["filters"] if f["column"] == ef["column"]]
        ok = any({_norm(v) for v in f["values"]} == want and (not ef.get("ops") or f["op"] in ef["ops"]) for f in cands)
        got = "; ".join(f"{f['op']} {f['values']}" for f in cands) or "missing"
        out.append((f"filter {ef['column']}", ok, got))
    if "time" in exp:
        et, tr = exp["time"], spec.get("time_range")
        if tr is None:
            out.append(("time", False, "no time range"))
        else:
            got_window = resolve_time_window(TimeRange(**{k: v for k, v in tr.items() if k != "column"}), today)
            if "preset" in et:
                want_window = resolve_time_window(TimeRange(preset=et["preset"]), today)
            else:
                want_window = (date.fromisoformat(str(et["start"])), date.fromisoformat(str(et["end"])))
            ok = got_window == want_window
            if et.get("column"):
                ok = ok and (tr.get("column") or "").split(".")[-1] == et["column"]
            out.append(("time", ok, f"{tr} -> {got_window[0]}..{got_window[1]}"))
    if "sort" in exp:
        s = spec.get("sort") or [{}]
        ok = s[0].get("column") == exp["sort"]["column"] and s[0].get("direction") == exp["sort"]["direction"]
        if not ok and exp["sort"].get("measure"):      # summaries: sorting by the right measure under any name
            names = {m.get("name") or f"{m['fn']}_{(m.get('column') or '').replace('.', '_')}": m for m in spec.get("measures") or []}
            m = names.get(s[0].get("column"), {})
            ok = [m.get("fn"), m.get("column")] == exp["sort"]["measure"] and s[0].get("direction") == exp["sort"]["direction"]
        out.append(("sort", ok, str(spec.get("sort"))))
    # summaries
    for fn, col in exp.get("measures", []):
        ok = any(m.get("fn") == fn and (m.get("column") or None) == col for m in spec.get("measures") or [])
        out.append((f"measure {fn}({col or '*'})", ok, str([(m.get('fn'), m.get('column')) for m in spec.get("measures") or []])))
    for g in exp.get("group_by", []):
        col, _, grain = g.partition(":")
        ok = any(k.get("column") == col and (k.get("grain") or "") == grain for k in spec.get("group_by") or [])
        out.append((f"group by {g}", ok, str(spec.get("group_by"))))
    for w in exp.get("windows", []):
        fn, _, rest = w.partition(":")
        cands = [x for x in spec.get("windows") or [] if x.get("fn") in fn.split("|")]
        ok = bool(cands)
        if ok and rest:                               # e.g. "rank:vendors.state:3" = partition + top
            part, _, top = rest.partition(":")
            ok = any((not part or part in (x.get("partition_by") or [])) and (not top or x.get("top") == int(top)) for x in cands)
        out.append((f"window {w}", ok, str(spec.get("windows"))))
    if exp.get("row_cap"):
        out.append(("row cap", spec.get("row_cap") == exp["row_cap"], str(spec.get("row_cap"))))
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--case", help="run only this case id")
    p.add_argument("--user", default="analyst@dataport.local")
    p.add_argument("--sleep", type=float, default=1.0, help="seconds between cases")
    p.add_argument("--from", dest="start", help="start at this case id (resume after a rate limit)")
    p.add_argument("--category", help="run only this category, e.g. summary")
    a = p.parse_args()

    cases = yaml.safe_load((HERE / "golden.yaml").read_text(encoding="utf-8"))["cases"]
    if a.case:
        cases = [c for c in cases if c["id"] == a.case]
    if a.category:
        cases = [c for c in cases if c["category"] == a.category]
    if a.start:
        ids = [c["id"] for c in cases]
        cases = cases[ids.index(a.start):]
    settings = get_settings()
    conn = psycopg.connect(settings.checkpoint_database_url, autocommit=True, row_factory=dict_row, prepare_threshold=None)
    uid = conn.execute("SELECT user_id FROM app.users WHERE email = %s", (a.user,)).fetchone()["user_id"]
    user = load_current_user(conn, uid)
    today = date.today()

    results: list[Result] = []
    for i, case in enumerate(cases, start=1):
        usage: list[Usage] = []
        llm = LLMClient.from_env(on_usage=usage.append)
        deps = nodes.Deps(conn=conn, user=user, llm=llm, today=today, compile=lambda s: _compile_view(conn, user, s))
        r = Result(id=case["id"], category=case["category"], question=case["q"], passed=False)
        started = time.perf_counter()
        try:
            state = run_turn(deps, case["q"])
            if state.get("llm_error"):              # the model never answered: not a pass or a fail
                raise RuntimeError(f"LLM unavailable: {state['llm_error'][:160]}")
            r.checks = check(case, state, today)
            r.passed = all(ok for _, ok, _ in r.checks)
            r.action, r.spec, r.reply = state.get("action", ""), state.get("spec"), state.get("reply", "")
        except Exception as e:  # noqa: BLE001  record and continue
            r.error = f"{type(e).__name__}: {e}"
        r.latency_s = time.perf_counter() - started
        r.llm_calls = len(usage)
        r.tokens = sum(u.prompt_tokens + u.completion_tokens for u in usage)
        r.cost_usd = sum(u.cost_usd for u in usage)
        results.append(r)
        mark = "PASS" if r.passed else ("ERROR" if r.error else "FAIL")
        print(f"[{i:2}/{len(cases)}] {mark:<5} {r.id:<28} {r.latency_s:5.1f}s  "
              + ("" if r.passed else (r.error or "; ".join(f"{n}: {d}" for n, ok, d in r.checks if not ok))))
        if r.error and "daily limit" in r.error:
            results.pop()                           # not scored
            print(f"\nStopped: the provider's daily token limit is used up. Resume later with --from {case['id']}")
            break
        time.sleep(a.sleep)

    if results:
        write_report(results, llm.provider, llm.model)


def write_report(results: list[Result], provider: str, model: str) -> None:
    n = len(results)
    passed = sum(r.passed for r in results)
    cats: dict[str, list[Result]] = {}
    for r in results:
        cats.setdefault(r.category, []).append(r)
    lat = [r.latency_s for r in results]
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out_dir = HERE / "reports"
    out_dir.mkdir(exist_ok=True)

    lines = [f"# Assistant evaluation: {datetime.now():%d %b %Y %H:%M}", "",
             f"Model: `{provider}/{model}`. Cases: {n}.", "",
             "| Metric | Value |", "|---|---|",
             f"| **Exact-spec accuracy** | **{passed}/{n} ({100 * passed / max(n, 1):.0f}%)** |",
             f"| Median latency | {statistics.median(lat):.1f} s |" if lat else "| Median latency | – |",
             f"| p90 latency | {sorted(lat)[int(0.9 * (n - 1))]:.1f} s |" if lat else "| p90 latency | – |",
             f"| LLM calls / case | {sum(r.llm_calls for r in results) / max(n, 1):.1f} |",
             f"| Tokens / case | {sum(r.tokens for r in results) / max(n, 1):,.0f} |",
             f"| Cost / case | ${sum(r.cost_usd for r in results) / max(n, 1):.5f} |",
             f"| Total cost | ${sum(r.cost_usd for r in results):.4f} |", "",
             "## By category", "", "| Category | Passed |", "|---|---|"]
    lines += [f"| {c} | {sum(r.passed for r in rs)}/{len(rs)} |" for c, rs in sorted(cats.items())]
    lines += ["", "## Failures", ""]
    for r in results:
        if not r.passed:
            lines.append(f"- **{r.id}**: {r.question}")
            lines += [f"  - {name}: {detail}" for name, ok, detail in r.checks if not ok]
            if r.error:
                lines.append(f"  - error: {r.error}")
    if passed == n:
        lines.append("None 🎉")
    (out_dir / f"eval-{stamp}.md").write_text("\n".join(lines), encoding="utf-8")
    (out_dir / f"eval-{stamp}.json").write_text(json.dumps([r.__dict__ for r in results], default=str, indent=1),
                                                encoding="utf-8")
    print("\n" + "\n".join(lines[:14]))
    print(f"\nReport: {out_dir / f'eval-{stamp}.md'}")


if __name__ == "__main__":
    main()
