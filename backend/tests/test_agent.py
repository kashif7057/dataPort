"""Agent tests against the real catalog (Neon) with a scripted fake LLM: no API key, no cost.

Covers the nodes (filter mapping, repair loop, refusal of hallucinated values) and the
LangGraph wiring (interrupt -> resume -> confirm, state survives a rebuilt graph)."""
import os
from datetime import date

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("sqlglot")
psycopg = pytest.importorskip("psycopg")
from psycopg.rows import dict_row  # noqa: E402

from app.ai import nodes  # noqa: E402
from app.ai.service import _compile_view  # noqa: E402
from app.services.users import load_current_user  # noqa: E402

DB_URL = os.getenv("DATABASE_URL")
if not DB_URL:
    pytest.skip("DATABASE_URL not set", allow_module_level=True)


class FakeLLM:
    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def complete_json(self, system, messages, node, max_tokens=2000):
        self.calls.append((node, system, messages))
        out = self.script.pop(0)
        return out(system, messages) if callable(out) else out


@pytest.fixture(scope="module")
def conn():
    with psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row, prepare_threshold=None) as c:
        yield c


def user(conn, email):
    uid = conn.execute("SELECT user_id FROM app.users WHERE email = %s", (email,)).fetchone()["user_id"]
    return load_current_user(conn, uid)


def deps(conn, email, llm):
    u = user(conn, email)
    return nodes.Deps(conn=conn, user=u, llm=llm, today=date(2026, 11, 28),
                      compile=lambda spec: _compile_view(conn, u, spec))


ROUTES = {"understand": nodes.after_understand, "resolve_filters": nodes.after_resolve,
          "validate": nodes.after_validate}
NEXT = {"ingest": "understand", "explain": "respond"}


def run(d, message, spec=None):
    """Run one turn through the nodes exactly as the graph routes them."""
    state = {"messages": [], "user_message": message, "spec": spec}
    node, trace = "ingest", []
    while node != "END":
        trace.append(node)
        for k, v in getattr(nodes, node)(state, d).items():
            state[k] = state.get(k, []) + v if k == "messages" else v
        node = "END" if node == "respond" else ROUTES[node](state) if node in ROUTES else NEXT[node]
    return state, trace


GOOD = {"action": "build", "assumptions": ["Used invoice date."], "spec": {
    "dataset": "invoices", "joins": ["vendors"],
    "select": ["invoice_number", "vendors.vendor_name", "vendors.state", "total_amount", "status"],
    "filters": [{"column": "status", "op": "eq", "values": ["pending"]},
                {"column": "total_amount", "op": "gte", "values": ["500000"]},
                {"column": "vendors.state", "op": "eq", "values": ["Kerla"]}],
    "time_range": {"preset": "current_fy"}, "sort": [{"column": "total_amount", "direction": "desc"}]}}


def test_build_maps_values_and_discards_hallucinations(conn):
    llm = FakeLLM(GOOD, {"values": ["unpaid", "overdue", "made-up"]}, {"explanation": "Big unpaid Kerala invoices."})
    state, trace = run(deps(conn, "analyst@dataport.local", llm), "pending invoices over 5 lakh from Kerla vendors")
    assert trace == ["ingest", "understand", "resolve_filters", "validate", "explain", "respond"]
    assert state["status"] == "ready"
    f = {x["column"]: x for x in state["spec"]["filters"]}
    assert f["status"] == {"column": "status", "op": "in", "values": ["unpaid", "overdue"]}   # 'made-up' dropped
    assert f["vendors.state"]["values"] == ["Kerala"]
    assert "Interpreted 'Kerla' as 'Kerala'" in state["reply"]
    assert state["compiled"]["sql"].startswith("SELECT")


def test_context_respects_domain_and_row_policy(conn):
    llm = FakeLLM(lambda system, msgs: {"action": "answer", "answer": system})
    state, _ = run(deps(conn, "analyst.south@dataport.local", llm), "vendors by state")
    prompt = state["answer"]
    assert "DATASET payroll" not in prompt and "DATASET employees" not in prompt
    state_line = next(line for line in prompt.splitlines() if line.strip().startswith("- state "))
    assert "Maharashtra" not in state_line and "Kerala" in state_line


def test_repair_loop(conn):
    bad = {"action": "build", "spec": {"dataset": "invoices", "select": ["invoice_no"]}}

    def fixed(system, msgs):
        assert "rejected by the compiler" in msgs[-1]["content"]
        return {"action": "build", "spec": {"dataset": "invoices", "select": ["invoice_number"]}}

    state, trace = run(deps(conn, "analyst@dataport.local", FakeLLM(bad, fixed, {"explanation": "ok"})), "invoice numbers")
    assert trace.count("understand") == 2 and state["status"] == "ready"


def test_unmappable_value_becomes_question(conn):
    spec = {"action": "build", "spec": {"dataset": "invoices", "select": ["invoice_number"],
                                        "filters": [{"column": "status", "op": "eq", "values": ["frozen"]}]}}
    state, _ = run(deps(conn, "analyst@dataport.local", FakeLLM(spec, {"values": []})), "frozen invoices")
    assert state["status"] == "needs_clarification" and "frozen" in state["reply"]


def test_llm_cannot_reach_other_domain(conn):
    pay = {"action": "build", "spec": {"dataset": "payroll", "select": ["net_pay"]}}
    state, _ = run(deps(conn, "analyst@dataport.local", FakeLLM(pay, pay, pay)), "everyone's salary")
    assert state["status"] == "needs_clarification" and state.get("compiled") is None


def test_graph_interrupt_resume_confirm(conn):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    from app.ai.graph import build_graph

    saver = InMemorySaver()
    simple = {"action": "build", "spec": {"dataset": "invoices", "select": ["invoice_number", "status"]}}

    def refine(system, msgs):
        assert "CURRENT SPEC" in msgs[-1]["content"]
        return {"action": "build", "spec": {"dataset": "invoices", "select": ["invoice_number", "status"],
                                            "filters": [{"column": "status", "op": "eq", "values": ["overdue"]}]}}

    llm = FakeLLM(simple, {"explanation": "All invoices."}, refine, {"explanation": "Overdue only."})
    cfg = {"configurable": {"thread_id": "test-thread"}}

    g = build_graph(deps(conn, "analyst@dataport.local", llm), saver)
    g.invoke({"user_message": "invoice numbers and status", "spec": None}, cfg)
    snap = g.get_state(cfg)
    assert snap.next == ("await_user",) and snap.values["status"] == "ready"

    # a fresh graph object (as after a server restart) resumes from the checkpoint
    g2 = build_graph(deps(conn, "analyst@dataport.local", llm), saver)
    g2.invoke(Command(resume={"type": "message", "text": "only overdue", "spec": snap.values["spec"]}), cfg)
    v = g2.get_state(cfg).values
    assert v["spec"]["filters"][0]["values"] == ["overdue"] and len(v["messages"]) == 4

    g2.invoke(Command(resume={"type": "confirm", "spec": v["spec"]}), cfg)
    final = g2.get_state(cfg)
    assert final.values["status"] == "confirmed" and not final.next
