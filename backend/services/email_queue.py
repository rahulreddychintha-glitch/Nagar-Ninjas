"""Persistent background email queue for Nagar Ninjas.

Handles deferred/retried verification-resend and password-recovery calls to Supabase Auth
using the existing SQLite database (zero extra dependencies) with:
- exponential backoff on transient failures (5xx, timeout, network unreachable)
- Retry-After honoring on 429 over_email_send_rate_limit responses (never bypasses provider limits)
- idempotent deduplication so duplicate requests never enqueue multiple identical emails
- privacy-safe structured logging (masked email addresses; never logs passwords or API keys)
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.authentication import supabase_auth
from backend.authentication.auth import mask_email
from config import Config
from database.database import get_db

logger = logging.getLogger(__name__)

_WORKER_LOCK = threading.Lock()
_WORKER_THREAD: threading.Thread | None = None
_WAKE_EVENT = threading.Event()
_STOP_EVENT = threading.Event()

# Job statuses: pending -> processing -> sent | failed | cancelled
VALID_JOB_TYPES = {"resend_signup_verification", "password_recovery"}


def _utc_iso(dt: datetime | None = None) -> str:
    target = dt or datetime.now(timezone.utc)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def _email_hash(email: str) -> str:
    return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()


def is_rate_limit_error(exc: supabase_auth.SupabaseAuthError) -> bool:
    raw_msg = (exc.message or "").lower()
    err_code = (exc.code or "").lower()
    return (
        exc.status_code == 429
        or "over_email_send_rate_limit" in err_code
        or "rate limit" in raw_msg
        or "too many requests" in raw_msg
    )


def is_transient_error(exc: supabase_auth.SupabaseAuthError) -> bool:
    return exc.status_code in {408, 425, 500, 502, 503, 504} or (exc.code or "").lower() in {
        "supabase_unreachable",
        "supabase_timeout",
    }


def compute_backoff_seconds(
    attempt: int,
    retry_after: int | None = None,
    base_seconds: int | None = None,
) -> int:
    """Compute exponential backoff delay, honoring a provider Retry-After header when present."""
    if retry_after is not None and retry_after > 0:
        return min(int(retry_after), Config.EMAIL_PROVIDER_MAX_RETRY_AFTER)
    base = base_seconds if base_seconds is not None else Config.EMAIL_QUEUE_BASE_BACKOFF_SECONDS
    delay = base * (2 ** max(0, attempt - 1))
    return min(delay, Config.EMAIL_PROVIDER_MAX_RETRY_AFTER)


def enqueue_email_job(
    job_type: str,
    recipient_email: str,
    redirect_url: str = "",
    payload: dict[str, Any] | None = None,
    delay_seconds: int = 0,
    idempotency_key: str | None = None,
    max_attempts: int | None = None,
    db_path=None,
) -> tuple[int, bool]:
    """Enqueue an email job idempotently.

    Returns (job_id, created_new). If an active/pending job with the same
    idempotency_key or same (job_type, recipient_email) already exists, returns
    that existing job id with created_new=False.
    """
    if job_type not in VALID_JOB_TYPES:
        raise ValueError(f"Unsupported email job_type: {job_type}")

    email = (recipient_email or "").strip().lower()
    now = datetime.now(timezone.utc)
    next_run = now + timedelta(seconds=max(0, int(delay_seconds)))
    created_at = _utc_iso(now)
    next_run_iso = _utc_iso(next_run)
    max_att = max_attempts if max_attempts is not None else Config.EMAIL_QUEUE_MAX_ATTEMPTS

    conn = get_db(db_path)
    try:
        # Deduplicate by explicit idempotency key first
        if idempotency_key:
            existing = conn.execute(
                "SELECT id FROM email_queue WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                return int(existing["id"]), False

        # Also avoid duplicate pending/processing jobs for the exact same recipient + type
        existing_active = conn.execute(
            """
            SELECT id FROM email_queue
            WHERE job_type = ? AND recipient_email = ? AND status IN ('pending', 'processing')
            ORDER BY id DESC LIMIT 1
            """,
            (job_type, email),
        ).fetchone()
        if existing_active:
            return int(existing_active["id"]), False

        cur = conn.execute(
            """
            INSERT INTO email_queue (
                job_type, recipient_email, redirect_url, payload_json,
                status, attempts, max_attempts, next_run_at,
                last_error, last_status_code, idempotency_key,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'pending', 0, ?, ?, '', NULL, ?, ?, ?)
            """,
            (
                job_type,
                email,
                redirect_url,
                json.dumps(payload or {}),
                max_att,
                next_run_iso,
                idempotency_key,
                created_at,
                created_at,
            ),
        )
        conn.commit()
        job_id = int(cur.lastrowid)
        logger.info(
            "email_queue.enqueued id=%s type=%s recipient=%s delay=%ss",
            job_id,
            job_type,
            mask_email(email),
            max(0, int(delay_seconds)),
        )
        _WAKE_EVENT.set()
        return job_id, True
    finally:
        conn.close()


def _execute_job(row) -> None:
    job_type = row["job_type"]
    email = row["recipient_email"]
    redirect_url = row["redirect_url"] or ""
    if job_type == "resend_signup_verification":
        supabase_auth.resend_signup_confirmation(email=email, email_redirect_to=redirect_url)
    elif job_type == "password_recovery":
        supabase_auth.send_password_recovery(email=email, redirect_to=redirect_url)
    else:
        raise ValueError(f"Unknown email job type: {job_type}")


def process_due_jobs(limit: int = 10, db_path=None) -> dict[str, int]:
    """Process due pending email jobs once. Safe to call from worker thread or tests."""
    stats = {"processed": 0, "sent": 0, "retried": 0, "failed": 0}
    now_iso = _utc_iso()

    conn = get_db(db_path)
    try:
        rows = conn.execute(
            """
            SELECT * FROM email_queue
            WHERE status = 'pending' AND next_run_at <= ?
            ORDER BY next_run_at ASC, id ASC
            LIMIT ?
            """,
            (now_iso, limit),
        ).fetchall()

        for row in rows:
            job_id = row["id"]
            # Atomically claim the job
            claimed = conn.execute(
                """
                UPDATE email_queue
                SET status = 'processing', attempts = attempts + 1, updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (_utc_iso(), job_id),
            )
            conn.commit()
            if claimed.rowcount != 1:
                continue

            stats["processed"] += 1
            attempt_num = int(row["attempts"]) + 1
            max_attempts = int(row["max_attempts"])
            masked = mask_email(row["recipient_email"])

            try:
                _execute_job(row)
                conn.execute(
                    """
                    UPDATE email_queue
                    SET status = 'sent', last_error = '', last_status_code = 200, updated_at = ?
                    WHERE id = ?
                    """,
                    (_utc_iso(), job_id),
                )
                conn.commit()
                stats["sent"] += 1
                logger.info(
                    "email_queue.sent id=%s type=%s recipient=%s attempt=%s",
                    job_id,
                    row["job_type"],
                    masked,
                    attempt_num,
                )
            except supabase_auth.SupabaseAuthError as exc:
                rate_limited = is_rate_limit_error(exc)
                transient = is_transient_error(exc)
                err_summary = (exc.message or "")[:240]

                if (rate_limited or transient) and attempt_num < max_attempts:
                    delay = compute_backoff_seconds(
                        attempt=attempt_num,
                        retry_after=exc.retry_after if rate_limited else None,
                    )
                    next_run = _utc_iso(datetime.now(timezone.utc) + timedelta(seconds=delay))
                    conn.execute(
                        """
                        UPDATE email_queue
                        SET status = 'pending', next_run_at = ?, last_error = ?, last_status_code = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (next_run, err_summary, exc.status_code, _utc_iso(), job_id),
                    )
                    conn.commit()
                    stats["retried"] += 1
                    logger.warning(
                        "email_queue.retry id=%s type=%s recipient=%s status=%s code=%s attempt=%s/%s next_delay=%ss",
                        job_id,
                        row["job_type"],
                        masked,
                        exc.status_code,
                        exc.code or "none",
                        attempt_num,
                        max_attempts,
                        delay,
                    )
                    # If provider rate-limited us globally, stop draining this batch
                    if rate_limited:
                        break
                else:
                    conn.execute(
                        """
                        UPDATE email_queue
                        SET status = 'failed', last_error = ?, last_status_code = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (err_summary, exc.status_code, _utc_iso(), job_id),
                    )
                    conn.commit()
                    stats["failed"] += 1
                    logger.error(
                        "email_queue.failed id=%s type=%s recipient=%s status=%s code=%s attempt=%s/%s error=%s",
                        job_id,
                        row["job_type"],
                        masked,
                        exc.status_code,
                        exc.code or "none",
                        attempt_num,
                        max_attempts,
                        err_summary,
                    )
            except Exception as exc:
                err_summary = str(exc)[:240]
                conn.execute(
                    """
                    UPDATE email_queue
                    SET status = 'failed', last_error = ?, last_status_code = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (err_summary, _utc_iso(), job_id),
                )
                conn.commit()
                stats["failed"] += 1
                logger.exception(
                    "email_queue.unexpected_error id=%s type=%s recipient=%s",
                    job_id,
                    row["job_type"],
                    masked,
                )
    finally:
        conn.close()

    return stats


def _worker_loop(poll_interval: float) -> None:
    logger.info("email_queue.worker_started poll_interval=%.1fs", poll_interval)
    while not _STOP_EVENT.is_set():
        try:
            process_due_jobs()
        except Exception:
            logger.exception("email_queue.worker_tick_error")
        _WAKE_EVENT.wait(timeout=poll_interval)
        _WAKE_EVENT.clear()


def start_email_queue_worker() -> None:
    """Start the daemon background email queue worker once per process."""
    global _WORKER_THREAD
    if not Config.EMAIL_QUEUE_ENABLED:
        return
    with _WORKER_LOCK:
        if _WORKER_THREAD is not None and _WORKER_THREAD.is_alive():
            return
        _STOP_EVENT.clear()
        _WORKER_THREAD = threading.Thread(
            target=_worker_loop,
            args=(max(1.0, float(Config.EMAIL_QUEUE_POLL_INTERVAL_SECONDS)),),
            name="nagar-ninjas-email-queue",
            daemon=True,
        )
        _WORKER_THREAD.start()


def stop_email_queue_worker() -> None:
    _STOP_EVENT.set()
    _WAKE_EVENT.set()


def get_queue_stats(db_path=None) -> dict[str, int]:
    """Return aggregate counts by job status (safe for monitoring/diagnostics)."""
    conn = get_db(db_path)
    try:
        rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM email_queue GROUP BY status").fetchall()
        counts = {"pending": 0, "processing": 0, "sent": 0, "failed": 0}
        for row in rows:
            counts[row["status"]] = int(row["cnt"])
        return counts
    finally:
        conn.close()
