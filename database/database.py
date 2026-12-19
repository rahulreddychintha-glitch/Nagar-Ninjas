import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from config import Config

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_db(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or Config.SQLITE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply safe, idempotent schema migrations for existing SQLite databases."""
    user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "role" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'citizen'")
        conn.execute("UPDATE users SET role = 'admin' WHERE account_type = 'admin'")
    if "mobile_number" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN mobile_number TEXT NOT NULL DEFAULT ''")
    if "terms_accepted_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN terms_accepted_at TEXT NOT NULL DEFAULT ''")
    if "supabase_uid" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN supabase_uid TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_supabase_uid ON users (supabase_uid) WHERE supabase_uid IS NOT NULL")
    if "firebase_uid" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN firebase_uid TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_firebase_uid ON users (firebase_uid) WHERE firebase_uid IS NOT NULL")
    if "public_handle" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN public_handle TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_public_handle ON users (public_handle) WHERE public_handle IS NOT NULL")
    if "public_display_name" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN public_display_name TEXT NOT NULL DEFAULT ''")

    # Backfill non-identifying public handles for existing users without touching private account data
    missing_handles = conn.execute(
        "SELECT id FROM users WHERE public_handle IS NULL OR public_handle = ''"
    ).fetchall()
    if missing_handles:
        from backend.services.privacy import generate_public_handle
        for r in missing_handles:
            for _ in range(8):
                candidate = generate_public_handle("ninja")
                if not conn.execute("SELECT 1 FROM users WHERE public_handle = ?", (candidate,)).fetchone():
                    conn.execute(
                        "UPDATE users SET public_handle = ?, public_display_name = CASE WHEN public_display_name = '' THEN ? ELSE public_display_name END WHERE id = ?",
                        (candidate, "Anonymous Citizen", r["id"]),
                    )
                    break

    report_cols = {r["name"] for r in conn.execute("PRAGMA table_info(reports)").fetchall()}
    if "is_anonymous" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN is_anonymous INTEGER NOT NULL DEFAULT 0")
    if "ai_override_band" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN ai_override_band TEXT NOT NULL DEFAULT ''")
    if "ai_override_reason" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN ai_override_reason TEXT NOT NULL DEFAULT ''")
    if "state" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN state TEXT NOT NULL DEFAULT ''")
    if "district" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN district TEXT NOT NULL DEFAULT ''")
    if "city" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN city TEXT NOT NULL DEFAULT ''")
    if "locality" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN locality TEXT NOT NULL DEFAULT ''")
    if "verification_status" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'Reported Allegation'")
    if "official_response" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN official_response TEXT NOT NULL DEFAULT ''")
    if "content_flags" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN content_flags TEXT NOT NULL DEFAULT '[]'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reports_locality ON reports (state, district, city, locality)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_reports_verification ON reports (verification_status)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER,
            actor_name TEXT NOT NULL,
            action TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id INTEGER,
            details TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (actor_id) REFERENCES users (id) ON DELETE SET NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs (created_at DESC)")

    # Server-side opaque session store (keeps Supabase tokens OUT of client cookies)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            supabase_uid TEXT,
            access_token TEXT NOT NULL DEFAULT '',
            refresh_token TEXT NOT NULL DEFAULT '',
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions (user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_auth_sessions_exp ON auth_sessions (expires_at)")

    # Persistent background email queue (verification resends & deferred recovery emails)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS email_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_type TEXT NOT NULL,
            recipient_email TEXT NOT NULL,
            redirect_url TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 4,
            next_run_at TEXT NOT NULL,
            last_error TEXT NOT NULL DEFAULT '',
            last_status_code INTEGER,
            idempotency_key TEXT UNIQUE,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_queue_status_next ON email_queue (status, next_run_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email_queue_recipient ON email_queue (recipient_email, job_type)")

    # Signup request idempotency / deduplication cache
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS signup_idempotency (
            idempotency_key TEXT PRIMARY KEY,
            email_hash TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'in_progress',
            http_status INTEGER NOT NULL DEFAULT 0,
            response_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_signup_idem_email ON signup_idempotency (email_hash)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_signup_idem_exp ON signup_idempotency (expires_at)")

    # Citizen complaint flags (reporting abuse, privacy leaks, threats, personal accusations)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS complaint_flags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER NOT NULL,
            reporter_id INTEGER,
            flag_type TEXT NOT NULL DEFAULT 'other',
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            admin_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            reviewed_at TEXT NOT NULL DEFAULT '',
            reviewed_by_id INTEGER,
            FOREIGN KEY (report_id) REFERENCES reports (id) ON DELETE CASCADE,
            FOREIGN KEY (reporter_id) REFERENCES users (id) ON DELETE SET NULL,
            FOREIGN KEY (reviewed_by_id) REFERENCES users (id) ON DELETE SET NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_complaint_flags_status ON complaint_flags (status, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_complaint_flags_report ON complaint_flags (report_id)")

    # Correction requests for inaccurate complaint details
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS complaint_corrections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER NOT NULL,
            submitted_by_id INTEGER,
            correction_text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            admin_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            reviewed_at TEXT NOT NULL DEFAULT '',
            reviewed_by_id INTEGER,
            FOREIGN KEY (report_id) REFERENCES reports (id) ON DELETE CASCADE,
            FOREIGN KEY (submitted_by_id) REFERENCES users (id) ON DELETE SET NULL,
            FOREIGN KEY (reviewed_by_id) REFERENCES users (id) ON DELETE SET NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_complaint_corrections_status ON complaint_corrections (status, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_complaint_corrections_report ON complaint_corrections (report_id)")


def log_audit_event(
    conn: sqlite3.Connection,
    actor_id: int | None,
    actor_name: str,
    action: str,
    target_type: str,
    target_id: int | None = None,
    details: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (actor_id, actor_name, action, target_type, target_id, details, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (actor_id, actor_name, action, target_type, target_id, details, utc_now_iso()),
    )


def init_db(db_path: Path | None = None) -> None:
    conn = get_db(db_path)
    try:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn.executescript(schema_sql)
        _apply_migrations(conn)
        conn.commit()
    finally:
        conn.close()


def generate_complaint_code(conn: sqlite3.Connection) -> str:
    year = datetime.now(timezone.utc).year
    row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM reports").fetchone()
    next_num = int(row["max_id"]) + 1
    return f"NN-{year}-{next_num:05d}"


def safe_json_loads(raw: str | None, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default
