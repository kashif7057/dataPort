"""Chat service: thread ownership, running a turn through the graph, confirming."""
from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import date
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from ..query.spec import QuerySpec
from ..services import query as qsvc
from ..services.users import CurrentUser
from .llm import LLMClient, Usage
from .nodes import Deps

log = logging.getLogger("dataport.chat")

_checkpoint_pool: ConnectionPool | None = None
_saver = None


def open_checkpointer(url: str) -> None:
    """LangGraph's PostgresSaver needs autocommit + dict rows; prepared statements off for Neon."""
    global _checkpoint_pool, _saver
    from langgraph.checkpoint.postgres import PostgresSaver

    _checkpoint_pool = ConnectionPool(url, min_size=1, max_size=4, open=True, name="dataport-checkpoints",
                                      kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
                                      check=ConnectionPool.check_connection)
    _saver = PostgresSaver(_checkpoint_pool)
    _saver.setup()            # creates checkpoint tables once (idempotent)


def close_checkpointer() -> None:
    global _checkpoint_pool, _saver
    if _checkpoint_pool is not None:
        _checkpoint_pool.close()
    _checkpoint_pool = _saver = None


class ThreadNotFound(Exception):
    pass


class NotConfirmable(Exception):
    pass


@dataclass
class TurnResult:
    thread_id: str
    status: str
    reply: str
    spec: dict | None
    compiled: dict | None
    messages: list[dict]


def create_thread(conn: Connection, user: CurrentUser) -> str:
    thread_id = "t_" + secrets.token_urlsafe(16)
    conn.execute("INSERT INTO app.chat_thread (thread_id, user_id) VALUES (%s, %s)", (thread_id, user.user_id))
    return thread_id


def _check_owner(conn: Connection, user: CurrentUser, thread_id: str) -> None:
    row = conn.execute("SELECT user_id FROM app.chat_thread WHERE thread_id = %s", (thread_id,)).fetchone()
    if row is None or row["user_id"] != user.user_id:
        raise ThreadNotFound(thread_id)            # same answer for "not yours" and "doesn't exist"


def _compile_view(conn: Connection, user: CurrentUser, spec: QuerySpec) -> dict[str, Any]:
    p = qsvc.prepare(conn, user, spec)
    c = p.compiled
    return {"sql": p.display_sql, "spec_hash": p.spec_hash, "sql_hash": p.sql_hash,
            "columns": [vars(o) for o in c.columns], "datasets": c.datasets, "summary": c.summary,
            "warnings": c.warnings, "row_cap": c.row_cap,
            "time_window": [d.isoformat() for d in c.time_window] if c.time_window else None,
            "approval_reasons": c.approval_reasons, "is_summary": c.is_summary}


def _graph(conn: Connection, user: CurrentUser, thread_id: str):
    from .graph import build_graph

    def record_usage(u: Usage) -> None:
        conn.execute(
            """INSERT INTO app.llm_usage (thread_id, node, provider, model, prompt_tokens, completion_tokens,
                                          cost_usd, latency_ms) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (thread_id, u.node, u.provider, u.model, u.prompt_tokens, u.completion_tokens, u.cost_usd, u.latency_ms))

    deps = Deps(conn=conn, user=user, llm=LLMClient.from_env(on_usage=record_usage), today=date.today(),
                compile=lambda spec: _compile_view(conn, user, spec))
    return build_graph(deps, _saver), {"configurable": {"thread_id": thread_id}}


def _result(graph, config, thread_id: str) -> TurnResult:
    v = graph.get_state(config).values
    return TurnResult(thread_id=thread_id, status=v.get("status", ""), reply=v.get("reply", ""),
                      spec=v.get("spec"), compiled=v.get("compiled"), messages=v.get("messages", []))


def run_turn(conn: Connection, user: CurrentUser, thread_id: str, text: str, spec: dict | None) -> TurnResult:
    from langgraph.types import Command

    _check_owner(conn, user, thread_id)
    graph, config = _graph(conn, user, thread_id)
    if graph.get_state(config).next:                       # paused at await_user: resume it
        graph.invoke(Command(resume={"type": "message", "text": text, "spec": spec}), config)
    else:                                                  # new thread, or finished (confirmed) one
        graph.invoke({"user_message": text, "spec": spec}, config)
    result = _result(graph, config, thread_id)
    conn.execute(
        """UPDATE app.chat_thread SET status = %s, dataset = %s, updated_at = now(),
                  title = COALESCE(title, left(%s, 80)) WHERE thread_id = %s""",
        (result.status, (result.spec or {}).get("dataset"), text, thread_id))
    return result


def confirm(conn: Connection, user: CurrentUser, thread_id: str, spec: dict | None) -> TurnResult:
    from langgraph.types import Command

    _check_owner(conn, user, thread_id)
    graph, config = _graph(conn, user, thread_id)
    state = graph.get_state(config)
    if not state.next or state.values.get("status") != "ready":
        raise NotConfirmable("There is no ready request to confirm in this conversation.")
    if spec is not None:
        _compile_view(conn, user, QuerySpec(**spec))       # edited spec must still compile for this user
    graph.invoke(Command(resume={"type": "confirm", "spec": spec}), config)
    result = _result(graph, config, thread_id)
    conn.execute("UPDATE app.chat_thread SET status = %s, updated_at = now() WHERE thread_id = %s",
                 (result.status, thread_id))
    return result


def get_thread(conn: Connection, user: CurrentUser, thread_id: str) -> TurnResult:
    _check_owner(conn, user, thread_id)
    from .graph import build_graph
    graph = build_graph(None, _saver)  # type: ignore[arg-type]  # read-only: nodes are not executed
    config = {"configurable": {"thread_id": thread_id}}
    return _result(graph, config, thread_id)
