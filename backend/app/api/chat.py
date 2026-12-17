"""Chat API: natural language -> reviewed Query Spec (LangGraph agent with a human-in-the-loop gate)."""
from __future__ import annotations

import logging
from typing import Any

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection
from pydantic import BaseModel, Field, ValidationError

from ..ai import service as chat
from ..ai.llm import LLMError
from ..core.db import get_reader_conn
from ..query.compiler import SpecError
from ..query.spec import QuerySpec
from ..services import audit
from ..services import requests as rsvc
from .deps import DB, AppSettings, DataUser as User

Reader = Annotated[Connection, Depends(get_reader_conn)]

router = APIRouter(prefix="/api/chat", tags=["chat"])
log = logging.getLogger("dataport.chat")


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    spec: dict[str, Any] | None = Field(default=None, description="The spec currently shown in the editor (user edits)")


class ConfirmIn(BaseModel):
    spec: dict[str, Any] | None = None


class TurnOut(BaseModel):
    thread_id: str
    status: str
    reply: str
    spec: dict[str, Any] | None
    compiled: dict[str, Any] | None
    messages: list[dict[str, Any]]
    request: dict[str, Any] | None = None       # set when confirming submitted an extract request


def _out(r: chat.TurnResult, request: dict | None = None) -> TurnOut:
    return TurnOut(**vars(r), request=request)


@router.post("/threads", summary="Start a conversation")
def create_thread(user: User, conn: DB) -> dict:
    return {"thread_id": chat.create_thread(conn, user)}


@router.get("/threads/{thread_id}", response_model=TurnOut, summary="Conversation so far (resumes after reload)")
def get_thread(thread_id: str, user: User, conn: DB):
    try:
        return _out(chat.get_thread(conn, user, thread_id))
    except chat.ThreadNotFound:
        raise HTTPException(404, "Conversation not found") from None


def check_rate_limit(conn, user, settings) -> None:
    """Per-user cap on assistant messages, counted from app.llm_usage (one 'understand' call per
    message), so it holds across API processes and restarts. The editor has no limit."""
    n = conn.execute(
        """SELECT count(*) AS n FROM app.llm_usage u JOIN app.chat_thread t ON t.thread_id = u.thread_id
            WHERE t.user_id = %s AND u.node = 'understand'
              AND u.created_at > now() - make_interval(secs => %s)""",
        (user.user_id, settings.chat_rate_window_s)).fetchone()["n"]
    if n >= settings.chat_rate_limit:
        audit.record(conn, "chat.rate_limited", actor_id=user.user_id, actor_email=user.email, details={"count": n})
        minutes = max(1, settings.chat_rate_window_s // 60)
        raise HTTPException(429, f"You've sent {settings.chat_rate_limit} messages to the assistant in the last {minutes} "
                                 "minutes. Please wait a few minutes, or keep going in the editor, which has no limit.",
                            headers={"Retry-After": "120"})


@router.post("/threads/{thread_id}/messages", response_model=TurnOut, summary="Send a message")
def send_message(thread_id: str, body: MessageIn, user: User, conn: DB, settings: AppSettings):
    check_rate_limit(conn, user, settings)
    try:
        result = chat.run_turn(conn, user, thread_id, body.text, body.spec)
    except chat.ThreadNotFound:
        raise HTTPException(404, "Conversation not found") from None
    except RuntimeError as e:                         # LLM not configured
        raise HTTPException(503, str(e)) from None
    except LLMError as e:
        log.warning("LLM error: %s", e)
        raise HTTPException(502, "The assistant is unavailable right now. Try again, or use the editor.") from None
    audit.record(conn, "chat.message", actor_id=user.user_id, actor_email=user.email,
                 details={"thread_id": thread_id, "status": result.status,
                          "spec_hash": (result.compiled or {}).get("spec_hash")})
    return _out(result)


def request_title(messages: list[dict]) -> str | None:
    """Name a request after the question that produced IT, not after the conversation's first message:
    the latest real question (4+ words) since the previous confirmation; short refinements such as
    "only Kerala" are appended to it."""
    msgs = list(messages)
    while msgs and msgs[-1].get("role") == "assistant":           # the reply to this confirmation
        msgs.pop()
    since = 0
    for i, m in enumerate(msgs):
        if m.get("role") == "assistant" and str(m.get("content", "")).startswith("Confirmed."):
            since = i + 1
    asks = [str(m["content"]).strip() for m in msgs[since:] if m.get("role") == "user" and str(m.get("content", "")).strip()]
    if not asks:
        return None
    main = max((k for k, a in enumerate(asks) if len(a.split()) >= 4), default=len(asks) - 1)
    title = asks[main] + "".join(f" · {a}" for a in asks[main + 1:])
    return title[:300]


@router.post("/threads/{thread_id}/confirm", response_model=TurnOut,
             summary="Confirm (HITL gate) and submit the extract request")
def confirm(thread_id: str, body: ConfirmIn, user: User, conn: DB, reader: Reader, settings: AppSettings):
    try:
        result = chat.confirm(conn, user, thread_id, body.spec)
    except chat.ThreadNotFound:
        raise HTTPException(404, "Conversation not found") from None
    except chat.NotConfirmable as e:
        raise HTTPException(409, str(e)) from None
    except (SpecError, ValidationError) as e:
        raise HTTPException(422, f"The edited request is not valid: {e}") from None
    audit.record(conn, "chat.confirmed", actor_id=user.user_id, actor_email=user.email,
                 details={"thread_id": thread_id, "spec_hash": (result.compiled or {}).get("spec_hash")})
    first_question = request_title(result.messages)
    try:
        req = rsvc.submit(conn, reader, user, settings, QuerySpec(**result.spec), nl_query=first_question,
                          thread_id=thread_id)
    except rsvc.RequestError as e:
        raise HTTPException(e.status, str(e)) from None
    return _out(result, {"request_id": str(req["request_id"]), "reference": f"DP-{req['request_no']:06d}",
                         "status": req["status"], "approval_reasons": req["approval_reasons"]})
