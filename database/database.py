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

    report_cols = {r["name"] for r in conn.execute("PRAGMA table_info(reports)").fetchall()}
    if "is_anonymous" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN is_anonymous INTEGER NOT NULL DEFAULT 0")
    if "ai_override_band" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN ai_override_band TEXT NOT NULL DEFAULT ''")
    if "ai_override_reason" not in report_cols:
        conn.execute("ALTER TABLE reports ADD COLUMN ai_override_reason TEXT NOT NULL DEFAULT ''")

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
