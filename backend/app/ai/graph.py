"""LangGraph wiring: the agent steps from nodes.py as a state machine with a
human-in-the-loop gate, checkpointed in Postgres.

    START -> ingest -> understand -> resolve_filters -> validate -> explain -> respond -> await_user
                          ^ repair (max 2) ________________|                      |
                       understand -> respond (answer / clarify)                     |
    await_user = interrupt(): the graph pauses here until the user replies.        |
      resume {"type": "message", "text", "spec"}  -> ingest (next turn)  <----------+
      resume {"type": "confirm", "spec"}          -> finalize -> END

Because every step is checkpointed (PostgresSaver), a conversation survives page reloads,
server restarts and network drops: the next request resumes exactly where it paused.
"""
from __future__ import annotations

from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import nodes
from .nodes import AgentState, Deps


def build_graph(deps: Deps, checkpointer):
    """Compiled per request with `deps` (db connection, user, LLM) captured in closures,
    so nothing non-serialisable ever reaches the checkpoint."""

    def wrap(fn):
        return lambda state: fn(state, deps)

    def await_user(state: AgentState) -> Command[Literal["ingest", "finalize"]]:
        resume = interrupt({"status": state.get("status"), "reply": state.get("reply"),
                            "spec": state.get("spec"), "compiled": state.get("compiled")})
        client_spec = resume.get("spec") if isinstance(resume, dict) else None
        if isinstance(resume, dict) and resume.get("type") == "confirm":
            return Command(goto="finalize", update={"spec": client_spec or state.get("spec")})
        # The editor is the source of truth for the spec: user edits made between turns come back here.
        return Command(goto="ingest", update={"user_message": str(resume.get("text", "")),
                                              "spec": client_spec if client_spec is not None else state.get("spec")})

    def finalize(state: AgentState) -> dict:
        reply = "Confirmed. Submitting your request now."
        return {"status": "confirmed", "reply": reply, "messages": [{"role": "assistant", "content": reply}]}

    g = StateGraph(AgentState)
    for name in ("ingest", "understand", "resolve_filters", "validate", "explain", "respond"):
        g.add_node(name, wrap(getattr(nodes, name)))
    g.add_node("await_user", await_user)     # routes itself via Command(goto=...)
    g.add_node("finalize", finalize)

    g.add_edge(START, "ingest")
    g.add_edge("ingest", "understand")
    g.add_conditional_edges("understand", nodes.after_understand, ["understand", "resolve_filters", "respond"])
    g.add_conditional_edges("resolve_filters", nodes.after_resolve, ["validate", "respond"])
    g.add_conditional_edges("validate", nodes.after_validate, ["understand", "explain", "respond"])
    g.add_edge("explain", "respond")
    g.add_edge("respond", "await_user")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


def mermaid() -> str:
    """Diagram of the graph for the README: python -c "from app.ai.graph import mermaid; print(mermaid())" """
    from langgraph.checkpoint.memory import InMemorySaver
    return build_graph(None, InMemorySaver()).get_graph().draw_mermaid()  # type: ignore[arg-type]
