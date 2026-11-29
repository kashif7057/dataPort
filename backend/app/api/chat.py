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


@router.post("/threads/{thread_id}/messages", response_model=TurnOut, summary="Send a message")
def send_message(thread_id: str, body: MessageIn, user: User, conn: DB):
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
    first_question = next((m["content"] for m in result.messages if m.get("role") == "user"), None)
    try:
        req = rsvc.submit(conn, reader, user, settings, QuerySpec(**result.spec), nl_query=first_question,
                          thread_id=thread_id)
    except rsvc.RequestError as e:
        raise HTTPException(e.status, str(e)) from None
    return _out(result, {"request_id": str(req["request_id"]), "reference": f"DP-{req['request_no']:06d}",
                         "status": req["status"], "approval_reasons": req["approval_reasons"]})
