"""Chat API end to end (FastAPI + LangGraph + Postgres checkpointer) with a fake LLM."""
import pytest

pytest.importorskip("langgraph")

from app.ai import service as chat_service  # noqa: E402

from .test_agent import FakeLLM  # noqa: E402
from .test_api import analyst, client, login, other  # noqa: E402,F401


@pytest.fixture
def fake_llm(monkeypatch):
    script = []
    monkeypatch.setattr(chat_service.LLMClient, "from_env", classmethod(lambda cls, on_usage=None: FakeLLM(*script)))
    return script


def test_chat_builds_request_then_confirm(client, analyst, fake_llm):
    fake_llm += [{"action": "build", "spec": {"dataset": "invoices", "select": ["invoice_number", "total_amount"],
                                              "filters": [{"column": "status", "op": "eq", "values": ["Overdue"]}]}},
                 {"explanation": "Overdue invoices."}]
    tid = client.post("/api/chat/threads", headers=analyst).json()["thread_id"]
    r = client.post(f"/api/chat/threads/{tid}/messages", json={"text": "overdue invoices"}, headers=analyst)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["spec"]["filters"][0]["values"] == ["overdue"]           # case fixed deterministically
    assert body["compiled"]["sql"].startswith("SELECT")

    # history survives: a later GET (e.g. after page reload) returns the same conversation
    again = client.get(f"/api/chat/threads/{tid}", headers=analyst).json()
    assert [m["role"] for m in again["messages"]] == ["user", "assistant"]

    done = client.post(f"/api/chat/threads/{tid}/confirm", json={"spec": body["spec"]}, headers=analyst).json()
    assert done["status"] == "confirmed"
    assert done["request"]["reference"].startswith("DP-")          # "Looks good" submits the extract
    client.post(f"/api/requests/{done['request']['request_id']}/cancel", headers=analyst)


def test_cannot_confirm_twice(client, analyst, fake_llm):
    fake_llm += [{"action": "answer", "answer": "It is the invoice total."}]
    tid = client.post("/api/chat/threads", headers=analyst).json()["thread_id"]
    client.post(f"/api/chat/threads/{tid}/messages", json={"text": "what is invoice total?"}, headers=analyst)
    assert client.post(f"/api/chat/threads/{tid}/confirm", json={}, headers=analyst).status_code == 409


def test_threads_are_private(client, analyst, other, fake_llm):
    tid = client.post("/api/chat/threads", headers=analyst).json()["thread_id"]
    assert client.get(f"/api/chat/threads/{tid}", headers=other).status_code == 404
    assert client.post(f"/api/chat/threads/{tid}/messages", json={"text": "hi"}, headers=other).status_code == 404


def test_assistant_is_rate_limited_per_user(client, analyst, fake_llm):
    """30 assistant messages per 10 minutes (counted from app.llm_usage): the 31st gets 429."""
    import psycopg

    from app.core.config import get_settings
    tid = client.post("/api/chat/threads", headers=analyst).json()["thread_id"]
    limit = get_settings().chat_rate_limit
    with psycopg.connect(get_settings().database_url, autocommit=True, prepare_threshold=None) as c:
        c.execute("""INSERT INTO app.llm_usage (thread_id, node, provider, model, prompt_tokens, completion_tokens, cost_usd, latency_ms)
                     SELECT %s, 'understand', 'test', 'test', 0, 0, 0, 0 FROM generate_series(1, %s)""", (tid, limit))
        try:
            r = client.post(f"/api/chat/threads/{tid}/messages", json={"text": "overdue invoices"}, headers=analyst)
            assert r.status_code == 429 and "editor" in r.json()["detail"]
        finally:
            c.execute("DELETE FROM app.llm_usage WHERE thread_id = %s AND provider = 'test'", (tid,))
