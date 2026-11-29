"""Background worker: runs approved extracts and sends emails.

    python -m app.worker              # run until Ctrl+C
    python -m app.worker --once       # process what's queued, then exit (handy for demos/tests)

* Claims jobs with jobs.claim_next() (FOR UPDATE SKIP LOCKED): run as many workers as you
  like, a job is never processed twice.
* Sleeps on Postgres LISTEN/NOTIFY instead of polling every second: the queue insert trigger
  wakes it instantly, and an idle worker barely touches the database (Neon compute hours).
* Every extract is recompiled with the requester's *current* permissions and executed as
  dataport_reader (SELECT-only, read-only transaction) via COPY ... TO STDOUT.
* Files are written atomically (temp file + rename) with a SHA-256 recorded for integrity.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import socket
import time
from datetime import datetime, timedelta
from pathlib import Path

import psycopg
from psycopg import errors
from psycopg.rows import dict_row

from .core.config import Settings, get_settings
from .query.spec import QuerySpec
from .services import audit, mailer
from .services import query as qsvc
from .services import requests as rsvc
from .services.users import load_current_user

log = logging.getLogger("dataport.worker")
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
EXTRACT_TIMEOUT_MS = 10 * 60 * 1000
IDLE_WAIT_S = 60            # max sleep between checks when nothing is notified
HOUSEKEEPING_EVERY_S = 300


def _connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, autocommit=True, row_factory=dict_row, prepare_threshold=None, connect_timeout=15)


class Worker:
    def __init__(self, settings: Settings):
        self.s = settings
        self.export_dir = Path(settings.export_dir)
        self.export_dir.mkdir(parents=True, exist_ok=True)
        self.conn = _connect(settings.checkpoint_database_url)     # direct URL: LISTEN needs a session
        self.reader = _connect(settings.reader_database_url)
        self.conn.execute("LISTEN dataport_jobs")
        self.last_housekeeping = 0.0

    # ------------------------------------------------------------ loop
    def _ensure_connections(self) -> None:
        """Neon closes idle connections when compute scales to zero: reconnect transparently."""
        if self.conn.closed or self.conn.broken:
            log.info("reconnecting (app connection)")
            self.conn = _connect(self.s.checkpoint_database_url)
            self.conn.execute("LISTEN dataport_jobs")
        if self.reader.closed or self.reader.broken:
            log.info("reconnecting (reader connection)")
            self.reader = _connect(self.s.reader_database_url)

    def run(self, once: bool = False) -> None:
        log.info("worker %s started; exports -> %s", WORKER_ID, self.export_dir)
        while True:
            try:
                self._ensure_connections()
                self.housekeeping()
                job = self.conn.execute("SELECT * FROM jobs.claim_next(%s)", (WORKER_ID,)).fetchone()
                if job:
                    self.handle(job)
                    continue
                if once:
                    return
                # nothing to do: block until NOTIFY (or timeout for housekeeping)
                for _ in self.conn.notifies(timeout=IDLE_WAIT_S, stop_after=1):
                    pass
            except psycopg.OperationalError as e:
                log.warning("database connection problem: %s; retrying in 5s", e)
                time.sleep(5)

    def handle(self, job: dict) -> None:
        started = time.perf_counter()
        try:
            if job["kind"] == "run_extract":
                self.run_extract(job["payload"]["request_id"])
            elif job["kind"] == "refresh_stats":
                rows = self.conn.execute("SELECT * FROM catalog.refresh_stats()").fetchall()
                audit.record(self.conn, "catalog.stats_refreshed", details={"datasets": len(rows), **job["payload"]})
            elif job["kind"] == "send_email":
                p = job["payload"]
                mailer.send(self.s, p["to"], p["subject"], p["text"], p["html"])
            else:
                raise ValueError(f"unknown job kind {job['kind']}")
            self.conn.execute("UPDATE jobs.job SET status = 'done', finished_at = now(), locked_at = NULL WHERE job_id = %s",
                              (job["job_id"],))
            log.info("job %s %s done in %.1fs", job["job_id"], job["kind"], time.perf_counter() - started)
        except PermanentFailure as e:
            self._finish_failed(job, str(e), retry=False)
        except Exception as e:  # noqa: BLE001  transient: retry with backoff
            log.warning("job %s failed: %s", job["job_id"], e)
            self._finish_failed(job, f"{type(e).__name__}: {e}", retry=True)

    def _finish_failed(self, job: dict, error: str, retry: bool) -> None:
        self._ensure_connections()
        if retry and job["attempts"] < job["max_attempts"]:
            if job["kind"] == "run_extract":     # put the request back so the retry can pick it up
                rsvc.transition(self.conn, job["payload"]["request_id"], ("running",), "queued", None,
                                f"retrying after error: {error[:200]}")
            self.conn.execute(
                """UPDATE jobs.job SET status = 'queued', last_error = %s, locked_at = NULL, locked_by = NULL,
                          run_after = now() + make_interval(secs => %s) WHERE job_id = %s""",
                (error[:1000], 30 * job["attempts"], job["job_id"]))
            return
        self.conn.execute("UPDATE jobs.job SET status = 'failed', last_error = %s, finished_at = now() WHERE job_id = %s",
                          (error[:1000], job["job_id"]))
        if job["kind"] == "run_extract":
            rid = job["payload"]["request_id"]
            req = rsvc.transition(self.conn, rid, ("running", "queued"), "failed", None, error[:300],
                                  error_message=error[:500], completed_at=datetime.now().astimezone())
            if req:
                audit.record(self.conn, "extract.failed", request_id=req["request_id"], details={"error": error[:500]})
                rsvc.notify(self.conn, self.s, "failed", req,
                            [{"user_id": req["requested_by"], "email": req["requester_email"]}])

    # ------------------------------------------------------------ extract
    def run_extract(self, request_id: str) -> None:
        req = rsvc.transition(self.conn, request_id, ("queued",), "running", None, f"picked up by {WORKER_ID}",
                              started_at=datetime.now().astimezone())
        if req is None:
            log.info("request %s is no longer queued (cancelled?); skipping", request_id)
            return
        user = load_current_user(self.conn, req["requested_by"])
        if user is None:
            raise PermanentFailure("Requester account is no longer active")

        # Recompile with the requester's CURRENT permissions: revoked access is honoured even
        # for requests approved earlier. Same compiler + validator as the preview.
        try:
            # columns asked to be unmasked are released only if an approver actually approved this request
            prepared = qsvc.prepare(self.conn, user, QuerySpec(**req["query_spec"]),
                                    unmask_approved=req.get("approved_by") is not None)
        except Exception as e:  # noqa: BLE001  SpecError / SqlRejected / ValidationError
            raise PermanentFailure(f"Request is no longer valid for this user: {e}") from None

        path = self.export_dir / f"{request_id}.csv"
        tmp = path.with_suffix(".part")
        sha = hashlib.sha256()
        rows = 0
        copy_sql = f"COPY ({prepared.compiled.sql}) TO STDOUT WITH (FORMAT csv, HEADER true)"
        try:
            with self.reader.transaction():
                self.reader.execute("SELECT set_config('dataport.pii_key', %s, true)", (self.s.pii_hmac_key,))
                self.reader.execute("SELECT set_config('statement_timeout', %s, true)", (str(EXTRACT_TIMEOUT_MS),))
                # ClientCursor binds the parameters client-side (COPY cannot take server-side params);
                # values are still escaped by psycopg, never string-formatted by us.
                with psycopg.ClientCursor(self.reader) as cur, tmp.open("wb") as f:
                    bom = "﻿".encode()            # so Excel opens ₹ and Indian names correctly
                    f.write(bom)
                    sha.update(bom)
                    with cur.copy(copy_sql, prepared.compiled.params) as copy:
                        for chunk in copy:
                            data = bytes(chunk)
                            f.write(data)
                            sha.update(data)
                            rows += data.count(b"\n")
            rows = max(rows - 1, 0)                         # minus header line
            os.replace(tmp, path)
        except errors.QueryCanceled:
            tmp.unlink(missing_ok=True)
            raise PermanentFailure("The extract took longer than 10 minutes. Narrow the filters or date range.") from None
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        expires = datetime.now().astimezone() + timedelta(hours=self.s.download_ttl_hours)
        done = rsvc.transition(self.conn, request_id, ("running",), "completed", None, None,
                               row_count=rows, file_path=str(path), file_size_bytes=path.stat().st_size,
                               file_sha256=sha.hexdigest(), download_expires_at=expires,
                               completed_at=datetime.now().astimezone(),
                               generated_sql=prepared.display_sql, sql_hash=prepared.sql_hash)
        audit.record(self.conn, "extract.completed", request_id=done["request_id"],
                     details={"rows": rows, "sha256": sha.hexdigest(), "sql_hash": prepared.sql_hash})
        done["expires_text"] = expires.strftime("%d %b %Y, %H:%M")
        rsvc.notify(self.conn, self.s, "completed", done, [{"user_id": done["requested_by"], "email": done["requester_email"]}])

    # ------------------------------------------------------------ housekeeping
    def housekeeping(self) -> None:
        if time.monotonic() - self.last_housekeeping < HOUSEKEEPING_EVERY_S:
            return
        self.last_housekeeping = time.monotonic()
        n = self.conn.execute("SELECT jobs.requeue_stale(interval '15 minutes') AS n").fetchone()["n"]
        if n:
            log.warning("requeued %d stale job(s)", n)
        # expire downloads: delete the file, keep the audit trail
        for r in self.conn.execute(
                """SELECT request_id, file_path FROM app.extract_request
                    WHERE status = 'completed' AND download_expires_at < now()""").fetchall():
            if r["file_path"]:
                Path(r["file_path"]).unlink(missing_ok=True)
            if rsvc.transition(self.conn, r["request_id"], ("completed",), "expired", None, "download window ended",
                               file_path=None):
                audit.record(self.conn, "extract.expired", request_id=r["request_id"])


class PermanentFailure(Exception):
    """Not worth retrying (invalid spec, timeout, inactive user)."""


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--once", action="store_true", help="process queued jobs and exit")
    a = p.parse_args()
    w = Worker(get_settings())
    try:
        w.run(once=a.once)
    except KeyboardInterrupt:
        log.info("worker stopped")


if __name__ == "__main__":
    main()
