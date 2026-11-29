"""Extract requests: submission, approval workflow, state transitions, notifications.

State machine (every change is a guarded UPDATE ... WHERE status = <expected>, so two
approvers clicking at once, or approve-vs-cancel races, can never both win):

    pending_approval --approve--> queued --worker--> running --> completed --24h--> expired
          |  \\--reject--> rejected                         \\--> failed
          \\--cancel (requester)--> rejected            queued --cancel--> rejected
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from ..core.config import Settings
from ..query.spec import QuerySpec
from . import audit, mailer
from . import query as qsvc
from .users import CurrentUser

ACTIVE = ("pending_approval", "queued", "running")


class RequestError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(message)


_SELECT = """
    SELECT r.*, ds.code AS dataset, ds.name AS dataset_name, dm.code AS domain,
           u.email AS requester_email, u.full_name AS requester_name,
           a.full_name AS approver_name
      FROM app.extract_request r
      JOIN app.users u ON u.user_id = r.requested_by
      LEFT JOIN catalog.dataset ds ON ds.dataset_id = r.dataset_id
      LEFT JOIN catalog.domain dm ON dm.domain_id = r.domain_id
      LEFT JOIN app.users a ON a.user_id = r.approved_by
"""


def _get(conn: Connection, request_id: UUID | str) -> dict | None:
    return conn.execute(_SELECT + " WHERE r.request_id = %s", (str(request_id),)).fetchone()


def _event(conn: Connection, request_id: Any, frm: str | None, to: str, actor: UUID | None, note: str | None = None) -> None:
    conn.execute("INSERT INTO app.request_event (request_id, from_status, to_status, actor_id, note) VALUES (%s,%s,%s,%s,%s)",
                 (request_id, frm, to, actor, note))


def transition(conn: Connection, request_id: Any, frm: tuple[str, ...], to: str, actor: UUID | None,
               note: str | None = None, **fields: Any) -> dict | None:
    """Guarded state change. Returns the updated row, or None if the request was not in `frm`."""
    sets = ", ".join(f"{k} = %({k})s" for k in fields)
    row = conn.execute(
        f"""UPDATE app.extract_request SET status = %(to)s, updated_at = now(){', ' + sets if sets else ''}
             WHERE request_id = %(id)s AND status = ANY(%(frm)s)
         RETURNING status""",
        {"to": to, "id": str(request_id), "frm": list(frm), **fields},
    ).fetchone()
    if row is None:
        return None
    _event(conn, request_id, ",".join(frm), to, actor, note)
    return _get(conn, request_id)


def enqueue(conn: Connection, kind: str, payload: dict, priority: int = 0) -> None:
    # the insert trigger NOTIFYs the worker (LISTEN dataport_jobs)
    conn.execute("INSERT INTO jobs.job (kind, payload, priority) VALUES (%s, %s, %s)", (kind, Jsonb(payload), priority))


def notify(conn: Connection, settings: Settings, kind: str, req: dict, recipients: list[dict]) -> None:
    """In-app notification rows + an email job per recipient batch."""
    if not recipients:
        return
    subject, text, html_body = mailer.render(kind, settings, req)
    for r in recipients:
        conn.execute("INSERT INTO app.notification (user_id, request_id, title, body) VALUES (%s, %s, %s, %s)",
                     (r["user_id"], req["request_id"], subject, text.split("\n\n")[1] if "\n\n" in text else text))
    enqueue(conn, "send_email", {"to": [r["email"] for r in recipients], "subject": subject, "text": text, "html": html_body})


def approvers_for(conn: Connection, req: dict) -> list[dict]:
    """Approvers of the request's domain, never the requester. (Platform admins don't approve
    data access: they manage metadata.)"""
    return conn.execute(
        """SELECT DISTINCT u.user_id, u.email FROM app.users u
             JOIN app.user_domain_access a ON a.user_id = u.user_id
            WHERE u.is_active AND u.user_id <> %s AND u.role = 'approver' AND a.domain_id = %s""",
        (req["requested_by"], req["domain_id"]),
    ).fetchall()


# ---------------------------------------------------------------- submit
def submit(conn: Connection, reader: Connection, user: CurrentUser, settings: Settings, spec: QuerySpec,
           *, nl_query: str | None = None, thread_id: str | None = None) -> dict:
    active = conn.execute("SELECT count(*) AS n FROM app.extract_request WHERE requested_by = %s AND status = ANY(%s)",
                          (user.user_id, list(ACTIVE))).fetchone()["n"]
    if active >= settings.max_active_requests:
        raise RequestError(429, f"You already have {active} requests in progress. Wait for one to finish.")

    prepared = qsvc.prepare(conn, user, spec)                      # SpecError / SqlRejected propagate
    estimate = qsvc.count_rows(reader, prepared.compiled, settings)
    reasons = qsvc.approval_reasons(prepared.compiled, estimate, settings)
    base = prepared.compiled.datasets[0]
    ds = conn.execute("SELECT dataset_id, domain_id FROM catalog.dataset WHERE code = %s", (base,)).fetchone()
    status = "pending_approval" if reasons else "queued"
    if reasons and not approvers_for(conn, {"requested_by": user.user_id, "domain_id": ds["domain_id"]}):
        # don't create a request that nobody is allowed to approve (requesters never approve their own)
        raise RequestError(409, "This request needs approval, but no other approver is set up for this domain. "
                                "Remove the reason (e.g. the unmasked columns or the row count) or ask an admin to add an approver.")

    row = conn.execute(
        """INSERT INTO app.extract_request
               (requested_by, domain_id, dataset_id, nl_query, query_spec, spec_hash, generated_sql, sql_hash,
                estimated_rows, status, needs_approval, approval_reasons, thread_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING request_id""",
        (user.user_id, ds["domain_id"], ds["dataset_id"], nl_query, Jsonb(spec.model_dump(mode="json")),
         prepared.spec_hash, prepared.display_sql, prepared.sql_hash, estimate.count, status, bool(reasons),
         reasons, thread_id),
    ).fetchone()
    rid = row["request_id"]
    _event(conn, rid, None, status, user.user_id, "submitted")
    audit.record(conn, "request.submitted", actor_id=user.user_id, actor_email=user.email, request_id=rid,
                 details={"spec_hash": prepared.spec_hash, "sql_hash": prepared.sql_hash, "datasets": prepared.compiled.datasets,
                          "estimated_rows": estimate.count, "approval_reasons": reasons})
    req = _get(conn, rid)
    if status == "queued":
        enqueue(conn, "run_extract", {"request_id": str(rid)}, priority=1)
    else:
        notify(conn, settings, "approval_needed", req, approvers_for(conn, req))
    return req


# ---------------------------------------------------------------- read
def list_mine(conn: Connection, user: CurrentUser, limit: int = 50) -> list[dict]:
    return conn.execute(_SELECT + " WHERE r.requested_by = %s ORDER BY r.created_at DESC LIMIT %s",
                        (user.user_id, limit)).fetchall()


def list_pending_approvals(conn: Connection, user: CurrentUser) -> list[dict]:
    if user.role != "approver":
        return []
    return conn.execute(
        _SELECT + """ WHERE r.status = 'pending_approval' AND r.requested_by <> %s AND r.domain_id = ANY(%s)
                      ORDER BY r.created_at""",
        (user.user_id, list(user.domain_ids))).fetchall()


def get_visible(conn: Connection, user: CurrentUser, request_id: str) -> dict:
    """Requester, or an approver/admin of the request's domain. Everyone else: 404."""
    try:
        req = _get(conn, UUID(request_id))
    except ValueError:
        req = None
    if req and (req["requested_by"] == user.user_id
                or (user.role == "approver" and req["domain_id"] in user.domain_ids)):
        return req
    raise RequestError(404, "Request not found")


def events(conn: Connection, request_id: Any) -> list[dict]:
    return conn.execute(
        """SELECT e.to_status, e.note, e.created_at, u.full_name AS actor
             FROM app.request_event e LEFT JOIN app.users u ON u.user_id = e.actor_id
            WHERE e.request_id = %s ORDER BY e.event_id""", (request_id,)).fetchall()


# ---------------------------------------------------------------- approve / reject / cancel
def _approver_check(user: CurrentUser, req: dict) -> None:
    if user.role != "approver":
        raise RequestError(403, "Only approvers can review requests")
    if req["requested_by"] == user.user_id:
        raise RequestError(403, "You cannot approve your own request")   # separation of duties
    if req["domain_id"] not in user.domain_ids:
        raise RequestError(404, "Request not found")


def approve(conn: Connection, user: CurrentUser, settings: Settings, request_id: str, note: str | None) -> dict:
    req = get_visible(conn, user, request_id)
    _approver_check(user, req)
    updated = transition(conn, req["request_id"], ("pending_approval",), "queued", user.user_id, note,
                         approved_by=user.user_id, approved_at=datetime.now().astimezone())
    if updated is None:
        raise RequestError(409, f"Request is {req['status']}, not pending approval")
    enqueue(conn, "run_extract", {"request_id": str(req["request_id"])}, priority=1)
    audit.record(conn, "request.approved", actor_id=user.user_id, actor_email=user.email,
                 request_id=req["request_id"], details={"note": note, "reasons": req["approval_reasons"]})
    notify(conn, settings, "approved", updated, [{"user_id": req["requested_by"], "email": req["requester_email"]}])
    return updated


def reject(conn: Connection, user: CurrentUser, settings: Settings, request_id: str, note: str) -> dict:
    req = get_visible(conn, user, request_id)
    _approver_check(user, req)
    updated = transition(conn, req["request_id"], ("pending_approval",), "rejected", user.user_id, note,
                         approved_by=user.user_id, approved_at=datetime.now().astimezone(), rejection_note=note)
    if updated is None:
        raise RequestError(409, f"Request is {req['status']}, not pending approval")
    audit.record(conn, "request.rejected", actor_id=user.user_id, actor_email=user.email,
                 request_id=req["request_id"], details={"note": note})
    notify(conn, settings, "rejected", updated, [{"user_id": req["requested_by"], "email": req["requester_email"]}])
    return updated


def cancel(conn: Connection, user: CurrentUser, request_id: str) -> dict:
    req = get_visible(conn, user, request_id)
    if req["requested_by"] != user.user_id:
        raise RequestError(403, "Only the requester can cancel")
    updated = transition(conn, req["request_id"], ("pending_approval", "queued"), "rejected", user.user_id,
                         "cancelled by requester", rejection_note="Cancelled by requester")
    if updated is None:
        raise RequestError(409, f"Request is {req['status']} and can no longer be cancelled")
    audit.record(conn, "request.cancelled", actor_id=user.user_id, actor_email=user.email, request_id=req["request_id"])
    return updated


def record_download(conn: Connection, user: CurrentUser, req: dict, ip: str) -> None:
    conn.execute("""UPDATE app.extract_request SET download_count = download_count + 1, last_downloaded_at = now()
                     WHERE request_id = %s""", (req["request_id"],))
    audit.record(conn, "extract.downloaded", actor_id=user.user_id, actor_email=user.email,
                 request_id=req["request_id"], details={"ip": ip, "file_sha256": req["file_sha256"]})
