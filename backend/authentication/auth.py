import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from database.database import get_db, safe_json_loads

# Thread-safe sliding-window in-memory rate limiter (single-node; swap with Redis for multi-worker)
_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_LAST_RATE_PRUNE = 0.0

PASSWORD_LETTER_RE = re.compile(r"[A-Za-z]")
PASSWORD_DIGIT_RE = re.compile(r"\d")


def hash_password(password: str) -> str:
    """Hash passwords using memory-hard scrypt (Werkzeug 3.0+)."""
    return generate_password_hash(password, method="scrypt", salt_length=16)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify password against scrypt or legacy pbkdf2:sha256 hashes."""
    return check_password_hash(password_hash, password)


def validate_password_strength(password: str) -> tuple[bool, str]:
    if len(password) < 6:
        return False, "Password must be at least 6 characters long."
    return True, ""


def _prune_stale_buckets(now: float, max_age: float = 3600.0) -> None:
    """Drop inactive rate-limit buckets periodically (caller holds _RATE_LOCK)."""
    global _LAST_RATE_PRUNE
    if now - _LAST_RATE_PRUNE < 120.0:
        return
    _LAST_RATE_PRUNE = now
    stale_keys = [k for k, q in _RATE_BUCKETS.items() if not q or (now - q[-1]) > max_age]
    for k in stale_keys:
        _RATE_BUCKETS.pop(k, None)


def peek_rate_limit(bucket_key: str, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
    """Check whether bucket is currently allowed WITHOUT recording a new attempt."""
    now = time.monotonic()
    with _RATE_LOCK:
        _prune_stale_buckets(now)
        q = _RATE_BUCKETS.get(bucket_key)
        if not q:
            return True, 0
        cutoff = now - window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            _RATE_BUCKETS.pop(bucket_key, None)
            return True, 0
        if len(q) >= max_attempts:
            retry_after = max(1, int(window_seconds - (now - q[0])))
            return False, retry_after
        return True, 0


def check_rate_limit(bucket_key: str, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
    """Return (allowed, retry_after_seconds) and record the attempt if allowed."""
    now = time.monotonic()
    with _RATE_LOCK:
        _prune_stale_buckets(now)
        q = _RATE_BUCKETS[bucket_key]
        cutoff = now - window_seconds
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= max_attempts:
            retry_after = max(1, int(window_seconds - (now - q[0])))
            return False, retry_after
        q.append(now)
        return True, 0


def reset_rate_limit(bucket_key: str) -> None:
    with _RATE_LOCK:
        _RATE_BUCKETS.pop(bucket_key, None)


def mask_email(email: str) -> str:
    """Mask an email address for privacy-safe structured logs (e.g. a***@gmail.com)."""
    value = (email or "").strip().lower()
    if "@" not in value:
        return "***"
    local, _, domain = value.partition("@")
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[0]}***@{domain}"


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf() -> bool:
    expected = session.get("_csrf_token")
    if not expected:
        return False
    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    if not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


def get_user_role(row) -> str:
    if row is None:
        return "citizen"
    role = row["role"] if "role" in row.keys() and row["role"] else None
    if role in Config.ROLES:
        return role
    return "admin" if row["account_type"] == "admin" else "citizen"


def is_staff_user(row) -> bool:
    return get_user_role(row) in {"moderator", "government_authority", "admin", "super_admin"}


def _unique_public_handle(conn) -> str:
    from backend.services.privacy import generate_public_handle
    for _ in range(12):
        candidate = generate_public_handle("ninja")
        if not conn.execute("SELECT 1 FROM users WHERE public_handle = ?", (candidate,)).fetchone():
            return candidate
    return generate_public_handle("citizen")


def sync_supabase_profile(conn, sb_user: dict, fallback_meta: dict | None = None):
    """Ensure a verified Supabase Auth user has a corresponding local profile row."""
    sb_uid = sb_user.get("id")
    email = (sb_user.get("email") or "").strip().lower()
    if not sb_uid or not email:
        raise ValueError("Verified Supabase user payload is missing id or email.")

    row = conn.execute("SELECT * FROM users WHERE supabase_uid = ?", (sb_uid,)).fetchone()
    if row:
        return row

    meta = {**(sb_user.get("user_metadata") or {}), **(fallback_meta or {})}
    full_name = str(meta.get("full_name") or "").strip() or "Citizen"
    username = str(meta.get("username") or "").strip().lower()
    location = str(meta.get("location") or "Not specified").strip()
    mobile_number = str(meta.get("mobile_number") or "").strip()
    public_handle = _unique_public_handle(conn)
    public_display_name = str(meta.get("public_display_name") or "").strip() or "Anonymous Citizen"

    # Never automatically derive public username from email prefix
    if not username:
        username = public_handle

    # Ensure unique username
    if conn.execute("SELECT 1 FROM users WHERE lower(username) = ?", (username,)).fetchone():
        username = public_handle

    # Link existing non-demo local row only if same email and no supabase_uid yet
    existing_email = conn.execute("SELECT * FROM users WHERE lower(email) = ? AND supabase_uid IS NULL AND is_demo = 0", (email,)).fetchone()
    if existing_email:
        conn.execute("UPDATE users SET supabase_uid = ? WHERE id = ?", (sb_uid, existing_email["id"]))
        conn.commit()
        return conn.execute("SELECT * FROM users WHERE id = ?", (existing_email["id"],)).fetchone()

    from database.database import utc_now_iso
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO users (
            supabase_uid, public_handle, public_display_name, full_name, username, email, mobile_number, password_hash,
            bio, location, account_type, role, is_demo, terms_accepted_at, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, '!supabase-managed-no-local-password', ?, ?, 'citizen', 'citizen', 0, ?, ?)
        """,
        (
            sb_uid,
            public_handle,
            public_display_name,
            full_name,
            username,
            email,
            mobile_number,
            f"Active citizen reporting civic issues in {location}.",
            location,
            now,
            now,
        ),
    )
    conn.commit()
    return conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()


def sync_firebase_profile(conn, fb_claims: dict):
    """Ensure a verified Firebase Auth user has a corresponding local SQLite profile row."""
    fb_uid = str(fb_claims.get("uid") or fb_claims.get("user_id") or fb_claims.get("sub") or "").strip()
    email = str(fb_claims.get("email") or "").strip().lower()
    if not fb_uid or not email:
        raise ValueError("Verified Firebase token is missing uid or email.")

    row = conn.execute("SELECT * FROM users WHERE firebase_uid = ?", (fb_uid,)).fetchone()
    if row:
        return row

    # Link existing non-demo local row if same verified email and no firebase_uid yet
    existing_email = conn.execute(
        "SELECT * FROM users WHERE lower(email) = ? AND firebase_uid IS NULL AND is_demo = 0",
        (email,),
    ).fetchone()
    if existing_email:
        conn.execute("UPDATE users SET firebase_uid = ? WHERE id = ?", (fb_uid, existing_email["id"]))
        conn.commit()
        return conn.execute("SELECT * FROM users WHERE id = ?", (existing_email["id"],)).fetchone()

    # Never derive public username or display name from Firebase email or UID
    public_handle = _unique_public_handle(conn)
    display_name = str(fb_claims.get("name") or "").strip() or "Citizen"
    username = public_handle

    from database.database import utc_now_iso
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO users (
            firebase_uid, public_handle, public_display_name, full_name, username, email, mobile_number, password_hash,
            bio, location, account_type, role, is_demo, terms_accepted_at, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, '', '!firebase-managed-no-local-password', ?, 'Not specified', 'citizen', 'citizen', 0, ?, ?)
        """,
        (
            fb_uid,
            public_handle,
            "Anonymous Citizen",
            display_name,
            username,
            email,
            "Active citizen reporting civic issues on Nagar Ninjas.",
            now,
            now,
        ),
    )
    conn.commit()
    return conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()


def extract_bearer_token() -> str:
    """Read a Bearer token from the Authorization header, if present."""
    auth_header = request.headers.get("Authorization", "").strip()
    if not auth_header:
        return ""
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def public_user_dict(row, include_email: bool = False) -> dict:
    if row is None:
        return {}
    keys = set(row.keys())
    priv = safe_json_loads(row["privacy_prefs"], {}) if "privacy_prefs" in keys else {}
    show_location = priv.get("show_location", True)
    location = row["location"] if (include_email or show_location) else "Location hidden"
    public_handle = (row["public_handle"] if "public_handle" in keys and row["public_handle"] else "") or row["username"]
    public_display_name = (
        (row["public_display_name"] if "public_display_name" in keys and row["public_display_name"] else "")
        or "Anonymous Citizen"
    )
    if include_email:
        data = {
            "id": row["id"],
            "full_name": row["full_name"],
            "username": row["username"],
            "public_handle": public_handle,
            "public_display_name": public_display_name,
            "profile_picture": row["profile_picture"],
            "bio": row["bio"],
            "location": location,
            "account_type": row["account_type"],
            "role": get_user_role(row),
            "is_verified_demo": bool(row["is_verified_demo"]),
            "is_demo": bool(row["is_demo"]),
            "created_at": row["created_at"],
            "email": row["email"],
            "mobile_number": row["mobile_number"] if "mobile_number" in keys else "",
            "notification_prefs": safe_json_loads(row["notification_prefs"], {}) if "notification_prefs" in keys else {},
            "privacy_prefs": {
                "public_profile": priv.get("public_profile", True),
                "show_location": priv.get("show_location", True),
                "allow_messages": priv.get("allow_messages", True),
            },
        }
        return data

    # Strict public view: NEVER expose real name, email, phone, UID, or internal user id
    return {
        "username": public_handle,
        "public_handle": public_handle,
        "display_name": public_display_name,
        "bio": row["bio"],
        "location": location,
        "is_verified_demo": bool(row["is_verified_demo"]),
        "is_demo": bool(row["is_demo"]),
        "created_at": row["created_at"],
    }


def _hash_session_id(sid: str) -> str:
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


def create_server_session(
    conn,
    user_id: int,
    supabase_uid: str,
    access_token: str,
    refresh_token: str = "",
    remember_me: bool = False,
) -> str:
    """Store Supabase tokens server-side and return only an opaque session ID."""
    sid = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    ttl = Config.PERMANENT_SESSION_LIFETIME if remember_me else timedelta(hours=12)
    expires_at = (now + ttl).strftime("%Y-%m-%dT%H:%M:%SZ")
    created_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    conn.execute(
        """
        INSERT INTO auth_sessions (token_hash, user_id, supabase_uid, access_token, refresh_token, expires_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (_hash_session_id(sid), user_id, supabase_uid, access_token, refresh_token, expires_at, created_at),
    )
    conn.commit()
    return sid


def get_server_session(sid: str | None = None):
    raw_sid = sid or session.get("sid")
    if not raw_sid:
        return None
    token_hash = _hash_session_id(raw_sid)
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM auth_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
        if not row:
            return None
        try:
            exp = datetime.strptime(row["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
            conn.commit()
            return None
        if exp <= datetime.now(timezone.utc):
            conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
            conn.commit()
            return None
        return row
    finally:
        conn.close()


def revoke_server_session(sid: str | None = None) -> str:
    """Delete server-side session and return its access_token (for upstream Supabase signout)."""
    raw_sid = sid or session.get("sid")
    if not raw_sid:
        return ""
    token_hash = _hash_session_id(raw_sid)
    conn = get_db()
    try:
        row = conn.execute("SELECT access_token FROM auth_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
        access_token = row["access_token"] if row else ""
        conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
        conn.commit()
        return access_token
    finally:
        conn.close()


def get_current_user():
    # If an opaque server-side session ID exists, verify it is active & unexpired
    sid = session.get("sid")
    if sid:
        srow = get_server_session(sid)
        if not srow:
            session.clear()
            return None
        user_id = srow["user_id"]
    else:
        user_id = session.get("user_id")
    if not user_id:
        return None
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return row
    finally:
        conn.close()


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if not user:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required. Please log in."}), 401
            return redirect(url_for("pages.login_page", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def roles_required(*allowed_roles: str):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_current_user()
            if not user:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required."}), 401
                return redirect(url_for("pages.login_page", next=request.path))
            role = get_user_role(user)
            if role not in allowed_roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Access denied. Insufficient permissions for this action."}), 403
                return redirect(url_for("pages.home_page"))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def admin_required(fn):
    return roles_required("admin", "super_admin", "moderator", "government_authority")(fn)
