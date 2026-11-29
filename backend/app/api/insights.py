"""Admin insights: the success metrics from 01-Vision-and-Scope, computed live.

  * % of requests self-served (no data-team ticket, no approver needed)
  * median time from request to delivered extract
  * assistant first-try success (requests built without needing clarification)
  * LLM cost per successful extract
  * governance: validator rejections, failed logins, audit-chain integrity
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .deps import DB, require_role

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/insights", summary="Success metrics (admin)", dependencies=[Depends(require_role("admin"))])
def insights(conn: DB) -> dict:
    status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, count(*)::int AS n FROM app.extract_request GROUP BY status").fetchall()}
    req = conn.execute(
        """SELECT count(*) FILTER (WHERE coalesce(rejection_note, '') <> 'Cancelled by requester')::int AS submitted,
                  count(*) FILTER (WHERE status IN ('completed','expired'))::int     AS delivered,
                  count(*) FILTER (WHERE status IN ('completed','expired') AND NOT needs_approval)::int AS self_served,
                  count(*) FILTER (WHERE needs_approval)::int                         AS needed_approval,
                  percentile_cont(0.5) WITHIN GROUP (
                      ORDER BY extract(epoch FROM completed_at - created_at))
                      FILTER (WHERE status IN ('completed','expired'))               AS median_delivery_s,
                  percentile_cont(0.5) WITHIN GROUP (
                      ORDER BY extract(epoch FROM completed_at - created_at))
                      FILTER (WHERE status IN ('completed','expired') AND NOT needs_approval) AS median_self_served_s,
                  coalesce(sum(row_count) FILTER (WHERE status IN ('completed','expired')), 0)::bigint AS rows_delivered,
                  coalesce(sum(download_count), 0)::int                               AS downloads
             FROM app.extract_request""").fetchone()
    llm = conn.execute(
        """SELECT count(*)::int AS calls, coalesce(sum(prompt_tokens + completion_tokens), 0)::bigint AS tokens,
                  coalesce(sum(cost_usd), 0)::float AS cost_usd,
                  coalesce(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms), 0)::int AS median_latency_ms
             FROM app.llm_usage WHERE created_at > now() - interval '30 days'""").fetchone()
    by_node = conn.execute(
        """SELECT node, count(*)::int AS calls, coalesce(sum(cost_usd), 0)::float AS cost_usd,
                  coalesce(avg(latency_ms), 0)::int AS avg_latency_ms
             FROM app.llm_usage WHERE created_at > now() - interval '30 days' GROUP BY node ORDER BY calls DESC""").fetchall()
    # cost of the conversations that ended in a delivered extract
    per_extract = conn.execute(
        """SELECT coalesce(sum(u.cost_usd), 0)::float / nullif(count(DISTINCT r.request_id), 0) AS usd
             FROM app.extract_request r JOIN app.llm_usage u ON u.thread_id = r.thread_id
            WHERE r.status IN ('completed','expired')""").fetchone()["usd"]
    chat = conn.execute(
        """SELECT count(*) FILTER (WHERE details->>'status' = 'ready')::int               AS ready,
                  count(*) FILTER (WHERE details->>'status' = 'needs_clarification')::int AS clarify,
                  count(*) FILTER (WHERE details->>'status' = 'answered')::int            AS answered
             FROM app.audit_log WHERE action = 'chat.message'""").fetchone()
    gov = conn.execute(
        """SELECT count(*) FILTER (WHERE action = 'query.validator_rejected')::int AS validator_rejections,
                  count(*) FILTER (WHERE action = 'auth.login_failed' AND occurred_at > now() - interval '7 days')::int AS failed_logins_7d,
                  count(*)::int AS audit_rows
             FROM app.audit_log""").fetchone()
    broken_at = conn.execute("SELECT app.verify_audit_chain() AS id").fetchone()["id"]
    top = conn.execute(
        """SELECT ds.name, count(*)::int AS n FROM app.extract_request r JOIN catalog.dataset ds USING (dataset_id)
            GROUP BY ds.name ORDER BY n DESC LIMIT 6""").fetchall()
    failures = conn.execute(
        """SELECT request_no, error_message, completed_at FROM app.extract_request
            WHERE status = 'failed' ORDER BY completed_at DESC NULLS LAST LIMIT 5""").fetchall()

    built = chat["ready"] + chat["clarify"]
    return {
        "requests": {**req, "by_status": status,
                     "self_served_pct": round(100 * req["self_served"] / req["submitted"], 1) if req["submitted"] else None},
        "assistant": {**chat, "first_try_pct": round(100 * chat["ready"] / built, 1) if built else None},
        "llm": {**llm, "cost_per_extract_usd": per_extract, "by_node": by_node},
        "governance": {**gov, "audit_chain_intact": broken_at is None, "audit_broken_at": broken_at},
        "top_datasets": top,
        "recent_failures": failures,
    }
