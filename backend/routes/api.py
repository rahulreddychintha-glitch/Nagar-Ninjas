import hashlib
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from flask import Blueprint, current_app, jsonify, request, session

from ai_engine.analysis import analyze_report, build_analytics_summary
from backend.authentication import firebase_auth, supabase_auth
from backend.authentication.auth import (
    admin_required,
    check_rate_limit,
    create_server_session,
    extract_bearer_token,
    get_csrf_token,
    get_current_user,
    get_server_session,
    get_user_role,
    is_staff_user,
    login_required,
    mask_email,
    peek_rate_limit,
    public_user_dict,
    reset_rate_limit,
    revoke_server_session,
    sync_firebase_profile,
    sync_supabase_profile,
    validate_password_strength,
)
from backend.services.email_queue import (
    enqueue_email_job,
    is_rate_limit_error,
    is_transient_error,
)
from backend.services.notifications import create_notification
from backend.services.privacy import (
    PUBLIC_VERIFICATION_STATUSES,
    screen_text_for_pii_and_risk,
)
from backend.services.uploads import save_image_upload, save_video_upload
from config import AVATAR_UPLOAD_DIR, Config
from database.database import generate_complaint_code, get_db, log_audit_event, safe_json_loads, utc_now_iso

api_bp = Blueprint("api", __name__, url_prefix="/api")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[+]?[0-9\s\-]{7,18}$")
MAX_USERNAME_LENGTH = 50

# In-flight per-email guard to prevent simultaneous duplicate signup calls to Supabase
_SIGNUP_INFLIGHT_LOCK = threading.Lock()
_SIGNUP_INFLIGHT_EMAILS: set[str] = set()


def _client_ip() -> str:
    return request.headers.get("X-Forwarded-For", request.remote_addr or "local").split(",")[0].strip()


def _format_wait_duration(seconds: int) -> str:
    secs = max(1, int(seconds))
    if secs >= 120:
        mins = (secs + 59) // 60
        return f"{mins} minutes"
    if secs >= 60:
        return "1 minute"
    return f"{secs} second" if secs == 1 else f"{secs} seconds"


def _email_hash(email: str) -> str:
    return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()


def _get_cached_signup_response(conn, idempotency_key: str, email_hash: str):
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = None
    if idempotency_key:
        row = conn.execute(
            "SELECT * FROM signup_idempotency WHERE idempotency_key = ? AND expires_at > ?",
            (idempotency_key, now_iso),
        ).fetchone()
    if not row:
        row = conn.execute(
            """
            SELECT * FROM signup_idempotency
            WHERE email_hash = ? AND status = 'completed' AND http_status = 201 AND expires_at > ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (email_hash, now_iso),
        ).fetchone()
    if row and row["status"] == "completed" and row["response_json"]:
        try:
            return json.loads(row["response_json"]), int(row["http_status"] or 200)
        except (ValueError, TypeError):
            return None
    return None


def _store_signup_idempotency(
    conn,
    idempotency_key: str,
    email_hash: str,
    http_status: int,
    payload: dict,
    ttl_seconds: int | None = None,
) -> None:
    if not idempotency_key:
        return
    now = datetime.now(timezone.utc)
    ttl = ttl_seconds if ttl_seconds is not None else Config.SIGNUP_IDEMPOTENCY_TTL_SECONDS
    expires_at = (now + timedelta(seconds=max(10, ttl))).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("DELETE FROM signup_idempotency WHERE expires_at <= ?", (now_iso,))
    conn.execute(
        """
        INSERT INTO signup_idempotency (idempotency_key, email_hash, status, http_status, response_json, created_at, expires_at)
        VALUES (?, ?, 'completed', ?, ?, ?, ?)
        ON CONFLICT(idempotency_key) DO UPDATE SET
            status = 'completed',
            http_status = excluded.http_status,
            response_json = excluded.response_json,
            expires_at = excluded.expires_at
        """,
        (
            idempotency_key[:128],
            email_hash,
            int(http_status),
            json.dumps(payload),
            now_iso,
            expires_at,
        ),
    )
    conn.commit()


def _serialize_report(
    conn,
    row,
    current_user_id: int,
    include_internal: bool = False,
    viewer_is_staff: bool = False,
) -> dict:
    rep_id = row["id"]
    likes_count = conn.execute("SELECT COUNT(*) FROM likes WHERE report_id = ?", (rep_id,)).fetchone()[0]
    comments_count = conn.execute("SELECT COUNT(*) FROM comments WHERE report_id = ?", (rep_id,)).fetchone()[0]
    liked = bool(
        conn.execute(
            "SELECT 1 FROM likes WHERE report_id = ? AND user_id = ?", (rep_id, current_user_id)
        ).fetchone()
    )
    saved = bool(
        conn.execute(
            "SELECT 1 FROM saved_reports WHERE report_id = ? AND user_id = ?", (rep_id, current_user_id)
        ).fetchone()
    )
    following = bool(
        conn.execute(
            "SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?", (current_user_id, row["user_id"])
        ).fetchone()
    )

    keys = set(row.keys())
    is_anonymous = bool(row["is_anonymous"]) if "is_anonymous" in keys else True
    is_owner = row["user_id"] == current_user_id
    can_see_private_identity = is_owner or viewer_is_staff or include_internal
    can_see_exact_location = is_owner or viewer_is_staff or include_internal

    public_handle = (row["public_handle"] if "public_handle" in keys and row["public_handle"] else "") or "anonymous_citizen"
    public_display_name = (row["public_display_name"] if "public_display_name" in keys and row["public_display_name"] else "") or "Anonymous Citizen"

    if can_see_private_identity and not is_anonymous:
        author_priv = safe_json_loads(row["user_privacy_prefs"], {}) if "user_privacy_prefs" in keys else {}
        author_loc = row["user_location"] if (author_priv.get("show_location", True) or is_owner or viewer_is_staff) else "Location hidden"
        author_obj = {
            "id": row["user_id"],
            "username": public_handle,
            "public_handle": public_handle,
            "display_name": public_display_name,
            "full_name": row["full_name"],
            "profile_picture": row["profile_picture"],
            "location": author_loc,
            "account_type": row["account_type"],
            "is_verified_demo": bool(row["is_verified_demo"]),
        }
    elif can_see_private_identity:
        # Owner or staff viewing an anonymous complaint
        author_obj = {
            "id": row["user_id"],
            "username": public_handle,
            "public_handle": public_handle,
            "display_name": public_display_name,
            "full_name": "Anonymous Citizen",
            "profile_picture": "",
            "location": "Protected",
            "account_type": "citizen",
            "is_verified_demo": False,
        }
    else:
        # Public / other users: NEVER expose real name, email, phone, UID, or internal user id
        author_obj = {
            "id": None,
            "username": public_handle,
            "public_handle": public_handle,
            "display_name": public_display_name,
            "full_name": public_display_name if not is_anonymous else "Anonymous Citizen",
            "profile_picture": "",
            "location": "Protected",
            "account_type": "citizen",
            "is_verified_demo": False,
        }

    ai_override_band = (row["ai_override_band"] or "") if "ai_override_band" in keys else ""
    ai_override_reason = (row["ai_override_reason"] or "") if "ai_override_reason" in keys else ""
    verification_status = (row["verification_status"] or "Reported Allegation") if "verification_status" in keys else "Reported Allegation"
    official_response = (row["official_response"] or "") if "official_response" in keys else ""
    state = (row["state"] or "") if "state" in keys else ""
    district = (row["district"] or "") if "district" in keys else ""
    city = (row["city"] or "") if "city" in keys else ""
    locality = (row["locality"] or "") if "locality" in keys else ""

    data = {
        "id": rep_id,
        "complaint_code": row["complaint_code"],
        "user_id": row["user_id"] if can_see_private_identity else None,
        "anonymous_username": public_handle,
        "is_anonymous": is_anonymous,
        "is_owner": is_owner,
        "author": author_obj,
        "title": row["title"],
        "description": row["description"],
        "category": row["category"],
        "image_paths": safe_json_loads(row["image_paths"], []),
        "video_path": row["video_path"] or "",
        "location": row["location"],
        "state": state,
        "district": district,
        "city": city,
        "locality": locality,
        "address": (row["address"] or "") if can_see_exact_location else "",
        "additional_info": row["additional_info"] or "",
        "latitude": row["latitude"] if can_see_exact_location else None,
        "longitude": row["longitude"] if can_see_exact_location else None,
        "exact_location_protected": bool((row["address"] or row["latitude"] is not None) and not can_see_exact_location),
        "duration_days": row["duration_days"],
        "people_affected": row["people_affected"],
        "safety_risk": bool(row["safety_risk"]),
        "ai_priority_score": round(float(row["ai_priority_score"] or 0), 1),
        "ai_priority_band": row["ai_priority_band"],
        "ai_is_estimate": True,
        "ai_override_band": ai_override_band,
        "ai_override_reason": ai_override_reason,
        "effective_priority_band": ai_override_band or row["ai_priority_band"],
        "ai_analysis": safe_json_loads(row["ai_analysis"], {}),
        "duplicate_count": int(row["duplicate_count"] or 0),
        "status": row["status"],
        "verification_status": verification_status,
        "official_response": official_response,
        "assigned_department": row["assigned_department"] or "",
        "resolution_info": row["resolution_info"] or "",
        "is_demo": bool(row["is_demo"]),
        "is_hidden": bool(row["is_hidden"]),
        "likes_count": likes_count,
        "comments_count": comments_count,
        "liked": liked,
        "saved": saved,
        "following_author": following if can_see_private_identity else False,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_internal or is_owner:
        data["content_flags"] = safe_json_loads(row["content_flags"], []) if "content_flags" in keys else []
    if include_internal:
        data["internal_notes"] = row["internal_notes"] or ""
    return data


_BASE_REPORT_SELECT = """
    SELECT r.*, u.username, u.public_handle, u.public_display_name, u.full_name, u.profile_picture,
           u.location AS user_location, u.account_type, u.is_verified_demo,
           u.privacy_prefs AS user_privacy_prefs
    FROM reports r
    JOIN users u ON u.id = r.user_id
"""


# Strict allow-listed public SQL query — NEVER selects email, mobile, UID, password_hash, full_name, address, or coordinates
_PUBLIC_REPORT_SELECT = """
    SELECT r.id, r.complaint_code, r.title, r.description, r.category,
           r.image_paths, r.video_path, r.location,
           r.state, r.district, r.city, r.locality,
           r.status, r.verification_status, r.official_response,
           r.resolution_info, r.assigned_department,
           r.ai_priority_band, r.created_at, r.updated_at,
           u.public_handle, u.public_display_name
    FROM reports r
    JOIN users u ON u.id = r.user_id
"""


def _serialize_public_report(row) -> dict:
    """Return ONLY approved public fields for unauthenticated / public complaint views."""
    handle = row["public_handle"] or "anonymous_citizen"
    display = row["public_display_name"] or "Anonymous Citizen"
    return {
        "id": row["id"],
        "complaint_code": row["complaint_code"],
        "anonymous_username": handle,
        "display_name": display,
        "title": row["title"],
        "description": row["description"],
        "category": row["category"],
        "location": row["location"],
        "state": row["state"] or "",
        "district": row["district"] or "",
        "city": row["city"] or "",
        "locality": row["locality"] or "",
        "status": row["status"],
        "verification_status": row["verification_status"] or "Reported Allegation",
        "official_response": row["official_response"] or "",
        "assigned_department": row["assigned_department"] or "",
        "resolution_info": row["resolution_info"] or "",
        "ai_priority_band": row["ai_priority_band"],
        "image_paths": safe_json_loads(row["image_paths"], []),
        "video_path": row["video_path"] or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# ---------------------------------------------------------------------------
# Health & Config
# ---------------------------------------------------------------------------
@api_bp.route("/health")
def health():
    return jsonify({"status": "ok", "service": "Nagar Ninjas", "engine": "rules-v1.0.0"})


@api_bp.route("/nav/counts")
@login_required
def nav_counts():
    user = get_current_user()
    conn = get_db()
    try:
        unread_notif = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (user["id"],)
        ).fetchone()[0]
        unread_msg = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE receiver_id = ? AND is_read = 0", (user["id"],)
        ).fetchone()[0]
        return jsonify({"unread_notifications": unread_notif, "unread_messages": unread_msg})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
@api_bp.route("/auth/me")
def auth_me():
    user = get_current_user()
    if not user:
        return jsonify({"authenticated": False, "user": None})
    return jsonify({"authenticated": True, "user": public_user_dict(user, include_email=True)})


@api_bp.route("/me")
def api_me():
    """Protected endpoint returning verified UID and email.

    Accepts either:
    - Authorization: Bearer <Firebase ID Token> (verified server-side), OR
    - An active server-side HttpOnly session cookie (Firebase or Supabase).
    """
    bearer = extract_bearer_token()
    if bearer:
        try:
            claims = firebase_auth.verify_id_token(bearer)
        except firebase_auth.FirebaseAuthError as exc:
            return jsonify({"error": exc.message, "code": exc.code}), exc.status_code
        uid = claims["uid"]
        email = str(claims.get("email") or "").strip().lower()
        conn = get_db()
        try:
            user = sync_firebase_profile(conn, claims) if email else None
            return jsonify({
                "authenticated": True,
                "uid": uid,
                "email": email,
                "auth_provider": "firebase",
                "user": public_user_dict(user, include_email=True) if user else None,
            })
        finally:
            conn.close()

    user = get_current_user()
    if not user:
        return jsonify({"error": "Authentication required. Provide a valid Bearer token or sign in."}), 401
    keys = set(user.keys())
    uid = (user["firebase_uid"] if "firebase_uid" in keys and user["firebase_uid"] else None) or (
        user["supabase_uid"] if "supabase_uid" in keys and user["supabase_uid"] else str(user["id"])
    )
    provider = "firebase" if ("firebase_uid" in keys and user["firebase_uid"]) else "supabase"
    return jsonify({
        "authenticated": True,
        "uid": uid,
        "email": user["email"],
        "auth_provider": provider,
        "user": public_user_dict(user, include_email=True),
    })


@api_bp.route("/auth/firebase/session", methods=["POST"])
def auth_firebase_session():
    """Verify a Firebase ID token and establish an opaque HttpOnly Flask session."""
    data = request.get_json(silent=True) or {}
    id_token = extract_bearer_token() or str(data.get("id_token", "")).strip()
    if not id_token:
        return jsonify({"error": "Firebase ID token is required."}), 401

    try:
        claims = firebase_auth.verify_id_token(id_token)
    except firebase_auth.FirebaseAuthError as exc:
        current_app.logger.warning("auth.firebase.session_rejected code=%s status=%s", exc.code, exc.status_code)
        return jsonify({"error": exc.message, "code": exc.code}), exc.status_code

    fb_uid = claims["uid"]
    email = str(claims.get("email") or "").strip().lower()
    if not email:
        return jsonify({"error": "Firebase account is missing a verified email address."}), 400

    remember_me = bool(data.get("remember_me", True))
    conn = get_db()
    try:
        user = sync_firebase_profile(conn, claims)
        sid = create_server_session(
            conn,
            user_id=user["id"],
            supabase_uid=fb_uid,
            access_token="",
            refresh_token="",
            remember_me=remember_me,
        )
        session.clear()
        session["sid"] = sid
        session["user_id"] = user["id"]
        session.permanent = remember_me
        csrf_token = get_csrf_token()
        current_app.logger.info("auth.firebase.session_created email=%s", mask_email(email))
        return jsonify({
            "message": "Signed in successfully.",
            "uid": fb_uid,
            "email": email,
            "csrf_token": csrf_token,
            "user": public_user_dict(user, include_email=True),
        })
    finally:
        conn.close()


@api_bp.route("/auth/signup", methods=["POST"])
def auth_signup():
    ip = _client_ip()
    ip_bucket = f"signup:{ip}"
    # Peek first so validation errors (typos, unchecked terms) do NOT consume rate-limit quota
    allowed, retry_after = peek_rate_limit(ip_bucket, Config.SIGNUP_RATE_LIMIT, Config.SIGNUP_RATE_WINDOW_SECONDS)
    if not allowed:
        wait_text = _format_wait_duration(retry_after)
        resp = jsonify({
            "error": f"Too many registration attempts from your network. Please wait {wait_text} and try again.",
            "code": "ip_rate_limited",
            "retry_after": retry_after,
        })
        resp.headers["Retry-After"] = str(retry_after)
        return resp, 429

    data = request.get_json(silent=True) or {}
    full_name = str(data.get("full_name", "")).strip()
    username = str(data.get("username", "")).strip().lower()
    email = str(data.get("email", "")).strip().lower()
    mobile_number = str(data.get("mobile_number", "")).strip()
    password = str(data.get("password", ""))
    confirm_password = data.get("confirm_password")
    location = str(data.get("location", "")).strip()
    accepted_terms = bool(data.get("accepted_terms", False))
    idempotency_key = (
        request.headers.get("Idempotency-Key")
        or str(data.get("idempotency_key", "")).strip()
    )[:128]

    if len(full_name) < 2:
        return jsonify({"error": "Please enter your full name."}), 400
    if not username:
        return jsonify({"error": "Please enter a username.", "field": "username"}), 400
    if len(username) > MAX_USERNAME_LENGTH:
        return jsonify({"error": f"Username must be {MAX_USERNAME_LENGTH} characters or fewer.", "field": "username"}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if mobile_number and not PHONE_RE.match(mobile_number):
        return jsonify({"error": "Please enter a valid mobile number or leave it blank."}), 400
    ok_pw, pw_err = validate_password_strength(password)
    if not ok_pw:
        return jsonify({"error": pw_err}), 400
    if confirm_password is not None and str(confirm_password) != password:
        return jsonify({"error": "Passwords do not match."}), 400
    if not accepted_terms:
        return jsonify({"error": "Please accept the Terms of Use and Privacy Policy to continue."}), 400

    email_h = _email_hash(email)
    masked = mask_email(email)

    conn = get_db()
    in_flight_acquired = False
    try:
        # 1. Return cached response for duplicate/retried signup requests (no extra email sent)
        cached = _get_cached_signup_response(conn, idempotency_key, email_h)
        if cached is not None:
            cached_body, cached_status = cached
            current_app.logger.info("auth.signup.deduplicated email=%s status=%s", masked, cached_status)
            return jsonify({**cached_body, "deduplicated": True}), cached_status

        exists = conn.execute(
            "SELECT 1 FROM users WHERE lower(username) = ?", (username,)
        ).fetchone()
        if exists:
            return jsonify({"error": "Your username is already taken.", "field": "username"}), 409

        email_exists = conn.execute(
            "SELECT 1 FROM users WHERE lower(email) = ? AND is_demo = 0", (email,)
        ).fetchone()
        if email_exists:
            return jsonify({"error": "This email address is already registered. Please sign in instead."}), 409

        # 2. Prevent simultaneous duplicate requests for the same email
        with _SIGNUP_INFLIGHT_LOCK:
            if email_h in _SIGNUP_INFLIGHT_EMAILS:
                current_app.logger.info("auth.signup.in_flight_blocked email=%s", masked)
                resp = jsonify({
                    "error": "Your registration is already being processed. Please wait a moment.",
                    "code": "signup_in_progress",
                    "retry_after": 5,
                })
                resp.headers["Retry-After"] = "5"
                return resp, 409
            _SIGNUP_INFLIGHT_EMAILS.add(email_h)
            in_flight_acquired = True

        # 3. Record IP signup attempt now that validation & deduplication passed
        allowed, retry_after = check_rate_limit(
            ip_bucket, Config.SIGNUP_RATE_LIMIT, Config.SIGNUP_RATE_WINDOW_SECONDS
        )
        if not allowed:
            wait_text = _format_wait_duration(retry_after)
            resp = jsonify({
                "error": f"Too many registration attempts from your network. Please wait {wait_text} and try again.",
                "code": "ip_rate_limited",
                "retry_after": retry_after,
            })
            resp.headers["Retry-After"] = str(retry_after)
            return resp, 429

        # 4. Enforce per-email cooldown to avoid burning provider quota on rapid repeats
        email_bucket = f"signup_email:{email_h}"
        email_allowed, email_retry = peek_rate_limit(email_bucket, 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)
        if not email_allowed:
            wait_text = _format_wait_duration(email_retry)
            resp = jsonify({
                "error": f"A verification request for this email was just sent. Please wait {wait_text} before trying again.",
                "code": "email_cooldown",
                "retry_after": email_retry,
                "email": email,
                "can_resend": True,
            })
            resp.headers["Retry-After"] = str(email_retry)
            return resp, 429

        redirect_url = Config.SUPABASE_REDIRECT_URL or f"{request.host_url.rstrip('/')}/login"
        sb_resp = None
        last_exc = None
        # Retry transient provider/network errors once with short backoff; NEVER retry 429
        for attempt in range(2):
            try:
                sb_resp = supabase_auth.sign_up(
                    email=email,
                    password=password,
                    metadata={
                        "full_name": full_name,
                        "username": username,
                        "location": location,
                    },
                    email_redirect_to=redirect_url,
                )
                last_exc = None
                break
            except supabase_auth.SupabaseAuthError as exc:
                last_exc = exc
                if attempt == 0 and is_transient_error(exc) and exc.code != "supabase_not_configured":
                    current_app.logger.warning(
                        "auth.signup.transient_retry email=%s status=%s code=%s",
                        masked,
                        exc.status_code,
                        exc.code or "none",
                    )
                    time.sleep(0.6)
                    continue
                break

        if last_exc is not None:
            exc = last_exc
            raw_msg = exc.message.lower()
            err_code = exc.code.lower()
            current_app.logger.warning(
                "auth.signup.provider_error email=%s status=%s code=%s retry_after=%s message=%s",
                masked,
                exc.status_code,
                exc.code or "none",
                exc.retry_after,
                exc.message[:200],
            )
            if "already registered" in raw_msg or "already exists" in raw_msg or "user_already_exists" in err_code:
                return jsonify({"error": "This email address is already registered. Please sign in or resend your verification email."}), 409
            if "profiles_username_check" in raw_msg:
                return jsonify({
                    "error": "Username rejected by the live database constraint. Run database/migrations/001_relax_profiles_username_check.sql in Supabase SQL Editor.",
                    "field": "username",
                }), 400
            if "duplicate key" in raw_msg and "username" in raw_msg:
                return jsonify({"error": "Your username is already taken.", "field": "username"}), 409
            if "database error saving new user" in raw_msg:
                return jsonify({
                    "error": "Database error creating user profile. Check the handle_new_user() trigger and public.profiles constraints in Supabase.",
                }), 500
            if is_rate_limit_error(exc):
                actual_retry = exc.retry_after or Config.EMAIL_RESEND_COOLDOWN_SECONDS
                wait_text = _format_wait_duration(actual_retry)
                err_payload = {
                    "error": f"Our email service is temporarily busy. Please wait {wait_text} before trying again.",
                    "code": "over_email_send_rate_limit",
                    "retry_after": actual_retry,
                    "email": email,
                    "can_resend": True,
                }
                _store_signup_idempotency(conn, idempotency_key, email_h, 429, err_payload, ttl_seconds=min(actual_retry, 60))
                resp = jsonify(err_payload)
                resp.headers["Retry-After"] = str(actual_retry)
                return resp, 429
            if "invalid" in raw_msg and "email" in raw_msg:
                return jsonify({"error": "Please enter a valid email address."}), 400
            if "password" in raw_msg:
                return jsonify({"error": "Password must contain at least 6 characters."}), 400
            if exc.status_code in {503, 504} or err_code in {"supabase_not_configured", "supabase_unreachable", "supabase_timeout"}:
                return jsonify({
                    "error": "Our authentication service is temporarily unavailable. Please try again in a moment.",
                    "code": "service_unavailable",
                    "retry_after": 15,
                }), 503
            return jsonify({"error": exc.message or "Unable to complete registration. Please try again."}), exc.status_code if 400 <= exc.status_code < 600 else 400

        # Record per-email cooldown only after Supabase accepted the request
        check_rate_limit(email_bucket, 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)
        check_rate_limit(f"resend_email:{email_h}", 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)

        sb_user = sb_resp.get("user") or sb_resp
        access_token = sb_resp.get("access_token")
        refresh_token = sb_resp.get("refresh_token")

        if access_token and sb_user.get("id"):
            user = sync_supabase_profile(
                conn,
                sb_user,
                fallback_meta={"full_name": full_name, "username": username, "location": location, "mobile_number": mobile_number},
            )
            sid = create_server_session(
                conn,
                user_id=user["id"],
                supabase_uid=sb_user["id"],
                access_token=access_token,
                refresh_token=refresh_token or "",
                remember_me=False,
            )
            session.clear()
            session["sid"] = sid
            session["user_id"] = user["id"]
            csrf_token = get_csrf_token()
            payload = {
                "message": "Account created successfully.",
                "requires_verification": False,
                "csrf_token": csrf_token,
                "user": public_user_dict(user, include_email=True),
            }
            _store_signup_idempotency(conn, idempotency_key, email_h, 201, {
                "message": payload["message"],
                "requires_verification": False,
            })
            current_app.logger.info("auth.signup.success email=%s verification=false", masked)
            return jsonify(payload), 201

        # Email confirmation enabled in Supabase (recommended production flow)
        verify_payload = {
            "message": "Account created! Please check your inbox (and spam folder) for the verification link.",
            "requires_verification": True,
            "email": email,
            "resend_after": Config.EMAIL_RESEND_COOLDOWN_SECONDS,
        }
        _store_signup_idempotency(conn, idempotency_key, email_h, 201, verify_payload)
        current_app.logger.info("auth.signup.success email=%s verification=true", masked)
        return jsonify(verify_payload), 201
    finally:
        if in_flight_acquired:
            with _SIGNUP_INFLIGHT_LOCK:
                _SIGNUP_INFLIGHT_EMAILS.discard(email_h)
        conn.close()


@api_bp.route("/auth/resend-verification", methods=["POST"])
def auth_resend_verification():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400

    ip = _client_ip()
    email_h = _email_hash(email)
    masked = mask_email(email)

    # Per-IP guard (prevents abuse)
    ip_allowed, ip_retry = peek_rate_limit(
        f"resend_ip:{ip}", Config.SIGNUP_RATE_LIMIT, Config.SIGNUP_RATE_WINDOW_SECONDS
    )
    if not ip_allowed:
        wait_text = _format_wait_duration(ip_retry)
        resp = jsonify({
            "error": f"Too many verification email requests. Please wait {wait_text} before trying again.",
            "code": "ip_rate_limited",
            "retry_after": ip_retry,
        })
        resp.headers["Retry-After"] = str(ip_retry)
        return resp, 429

    # Per-email cooldown (30–60s configurable; default 60s to match Supabase Auth)
    email_bucket = f"resend_email:{email_h}"
    email_allowed, email_retry = peek_rate_limit(email_bucket, 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)
    if not email_allowed:
        wait_text = _format_wait_duration(email_retry)
        resp = jsonify({
            "error": f"A verification email was just requested. Please wait {wait_text} before requesting another.",
            "code": "email_cooldown",
            "retry_after": email_retry,
        })
        resp.headers["Retry-After"] = str(email_retry)
        return resp, 429

    check_rate_limit(f"resend_ip:{ip}", Config.SIGNUP_RATE_LIMIT, Config.SIGNUP_RATE_WINDOW_SECONDS)
    redirect_url = Config.SUPABASE_REDIRECT_URL or f"{request.host_url.rstrip('/')}/login"

    try:
        supabase_auth.resend_signup_confirmation(email=email, email_redirect_to=redirect_url)
    except supabase_auth.SupabaseAuthError as exc:
        current_app.logger.warning(
            "auth.resend.provider_error email=%s status=%s code=%s retry_after=%s message=%s",
            masked,
            exc.status_code,
            exc.code or "none",
            exc.retry_after,
            exc.message[:200],
        )
        if is_rate_limit_error(exc):
            actual_retry = exc.retry_after or Config.EMAIL_RESEND_COOLDOWN_SECONDS
            wait_text = _format_wait_duration(actual_retry)
            resp = jsonify({
                "error": f"Our email service is temporarily busy. Please wait {wait_text} before requesting another email.",
                "code": "over_email_send_rate_limit",
                "retry_after": actual_retry,
            })
            resp.headers["Retry-After"] = str(actual_retry)
            return resp, 429
        if is_transient_error(exc) and exc.code != "supabase_not_configured":
            # Enqueue for background delivery with exponential backoff
            job_id, _ = enqueue_email_job(
                job_type="resend_signup_verification",
                recipient_email=email,
                redirect_url=redirect_url,
                delay_seconds=Config.EMAIL_QUEUE_BASE_BACKOFF_SECONDS,
            )
            check_rate_limit(email_bucket, 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)
            current_app.logger.info("auth.resend.queued job_id=%s email=%s", job_id, masked)
            return jsonify({
                "message": "Verification email queued and will be sent automatically shortly. Please check your inbox in a minute.",
                "queued": True,
                "resend_after": Config.EMAIL_RESEND_COOLDOWN_SECONDS,
            }), 202
        if exc.status_code == 503:
            return jsonify({"error": "Authentication service is temporarily unavailable."}), 503
        # Keep generic success on non-rate-limit errors to prevent account enumeration
        check_rate_limit(email_bucket, 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)
        return jsonify({
            "message": "If an unverified account exists for this email, a new verification link has been sent.",
            "resend_after": Config.EMAIL_RESEND_COOLDOWN_SECONDS,
        })

    check_rate_limit(email_bucket, 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)
    current_app.logger.info("auth.resend.sent email=%s", masked)
    return jsonify({
        "message": "A new verification email has been sent. Please check your inbox and spam folder.",
        "resend_after": Config.EMAIL_RESEND_COOLDOWN_SECONDS,
    })


@api_bp.route("/auth/login", methods=["POST"])
def auth_login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", data.get("identifier", ""))).strip().lower()
    password = str(data.get("password", ""))
    remember_me = bool(data.get("remember_me", False))
    if not email or not password:
        return jsonify({"error": "Please enter both email address and password."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please sign in with your registered email address."}), 400

    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "local").split(",")[0].strip()
    bucket_key = f"login:{ip}:{email}"
    allowed, retry_after = check_rate_limit(bucket_key, Config.LOGIN_RATE_LIMIT, Config.LOGIN_RATE_WINDOW_SECONDS)
    if not allowed:
        resp = jsonify({"error": f"Too many failed login attempts. Please wait {retry_after} seconds before trying again."})
        resp.headers["Retry-After"] = str(retry_after)
        return resp, 429

    try:
        sb_resp = supabase_auth.sign_in_with_password(email=email, password=password)
    except supabase_auth.SupabaseAuthError as exc:
        msg = exc.message
        raw_msg = msg.lower()
        current_app.logger.warning(
            "Supabase login error: status=%s code=%s message=%s",
            exc.status_code,
            exc.code or "none",
            msg[:200],
        )
        if "email not confirmed" in raw_msg:
            return jsonify({"error": "Please verify your email before signing in. Check your inbox for the confirmation link."}), 403
        if exc.status_code == 429 or "rate limit" in raw_msg:
            return jsonify({"error": "Too many sign-in attempts. Please wait a few minutes and try again."}), 429
        if exc.status_code == 503:
            return jsonify({"error": "Authentication service is temporarily unavailable."}), 503
        return jsonify({"error": "Invalid email or password. Please try again."}), 401

    sb_user = sb_resp.get("user") or {}
    access_token = sb_resp.get("access_token")
    refresh_token = sb_resp.get("refresh_token")
    if not access_token or not sb_user.get("id"):
        return jsonify({"error": "Authentication failed. Please try again."}), 401

    reset_rate_limit(bucket_key)
    conn = get_db()
    try:
        user = sync_supabase_profile(conn, sb_user)
        sid = create_server_session(
            conn,
            user_id=user["id"],
            supabase_uid=sb_user["id"],
            access_token=access_token,
            refresh_token=refresh_token or "",
            remember_me=remember_me,
        )
        session.clear()
        session["sid"] = sid
        session["user_id"] = user["id"]
        session.permanent = remember_me
        csrf_token = get_csrf_token()
        return jsonify({
            "message": "Signed in successfully.",
            "csrf_token": csrf_token,
            "user": public_user_dict(user, include_email=True),
        })
    finally:
        conn.close()


@api_bp.route("/auth/logout", methods=["POST"])
def auth_logout():
    token = revoke_server_session()
    supabase_auth.sign_out(token)
    session.clear()
    return jsonify({"message": "Signed out successfully."})


@api_bp.route("/auth/forgot-password", methods=["POST"])
def auth_forgot_password():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400

    ip = _client_ip()
    email_h = _email_hash(email)
    masked = mask_email(email)

    ip_allowed, ip_retry = check_rate_limit(
        f"forgot_ip:{ip}", Config.FORGOT_PASSWORD_RATE_LIMIT, Config.FORGOT_PASSWORD_RATE_WINDOW_SECONDS
    )
    if not ip_allowed:
        wait_text = _format_wait_duration(ip_retry)
        resp = jsonify({
            "error": f"Too many password reset requests. Please wait {wait_text} before trying again.",
            "code": "ip_rate_limited",
            "retry_after": ip_retry,
        })
        resp.headers["Retry-After"] = str(ip_retry)
        return resp, 429

    email_allowed, email_retry = peek_rate_limit(
        f"forgot_email:{email_h}", 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS
    )
    if not email_allowed:
        wait_text = _format_wait_duration(email_retry)
        resp = jsonify({
            "error": f"A password reset email was just requested. Please wait {wait_text} before trying again.",
            "code": "email_cooldown",
            "retry_after": email_retry,
        })
        resp.headers["Retry-After"] = str(email_retry)
        return resp, 429

    check_rate_limit(f"forgot_email:{email_h}", 1, Config.EMAIL_RESEND_COOLDOWN_SECONDS)
    redirect_to = f"{request.host_url.rstrip('/')}/reset-password"
    try:
        supabase_auth.send_password_recovery(email=email, redirect_to=redirect_to)
    except supabase_auth.SupabaseAuthError as exc:
        current_app.logger.warning(
            "auth.forgot_password.provider_error email=%s status=%s code=%s retry_after=%s",
            masked,
            exc.status_code,
            exc.code or "none",
            exc.retry_after,
        )
        if is_rate_limit_error(exc):
            actual_retry = exc.retry_after or Config.EMAIL_RESEND_COOLDOWN_SECONDS
            wait_text = _format_wait_duration(actual_retry)
            resp = jsonify({
                "error": f"Our email service is temporarily busy. Please wait {wait_text} before trying again.",
                "code": "over_email_send_rate_limit",
                "retry_after": actual_retry,
            })
            resp.headers["Retry-After"] = str(actual_retry)
            return resp, 429
        if is_transient_error(exc) and exc.code != "supabase_not_configured":
            enqueue_email_job(
                job_type="password_recovery",
                recipient_email=email,
                redirect_url=redirect_to,
                delay_seconds=Config.EMAIL_QUEUE_BASE_BACKOFF_SECONDS,
            )
            return jsonify({
                "message": "If an account exists for that email address, a password recovery link has been queued for delivery.",
                "queued": True,
            }), 202
        if exc.status_code == 503:
            return jsonify({"error": "Authentication service is temporarily unavailable."}), 503
        # Deliberately generic response to prevent account enumeration
    return jsonify({
        "message": "If an account exists for that email address, a password recovery link has been sent."
    })


@api_bp.route("/auth/reset-password", methods=["POST"])
def auth_reset_password():
    data = request.get_json(silent=True) or {}
    access_token = str(data.get("access_token", "")).strip()
    new_pw = str(data.get("new_password", ""))
    confirm_pw = str(data.get("confirm_password", ""))

    if not access_token:
        return jsonify({"error": "Invalid or expired recovery session. Please request a new reset link."}), 401
    ok_pw, pw_err = validate_password_strength(new_pw)
    if not ok_pw:
        return jsonify({"error": pw_err}), 400
    if new_pw != confirm_pw:
        return jsonify({"error": "Passwords do not match."}), 400

    try:
        supabase_auth.update_password(access_token=access_token, new_password=new_pw)
    except supabase_auth.SupabaseAuthError as exc:
        return jsonify({"error": exc.message}), exc.status_code if exc.status_code >= 400 else 400

    return jsonify({"message": "Password updated successfully. You can now sign in with your new password."})


@api_bp.route("/auth/change-password", methods=["POST"])
@login_required
def auth_change_password():
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    new_pw = str(data.get("new_password", ""))
    ok_pw, pw_err = validate_password_strength(new_pw)
    if not ok_pw:
        return jsonify({"error": pw_err}), 400

    srow = get_server_session()
    access_token = srow["access_token"] if srow else ""
    if not access_token:
        return jsonify({"error": "Session expired. Please sign in again to change your password."}), 401

    try:
        supabase_auth.update_password(access_token=access_token, new_password=new_pw)
    except supabase_auth.SupabaseAuthError as exc:
        return jsonify({"error": exc.message}), exc.status_code if exc.status_code >= 400 else 400

    conn = get_db()
    try:
        log_audit_event(conn, user["id"], user["username"], "password_changed", "user", user["id"], "User updated password via Supabase Auth.")
        conn.commit()
        return jsonify({"message": "Password updated successfully."})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# AI Preview & Analytics
# ---------------------------------------------------------------------------
@api_bp.route("/ai/preview", methods=["POST"])
@login_required
def ai_preview():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()
    description = str(data.get("description", "")).strip()
    category = str(data.get("category", "Other")).strip()
    location = str(data.get("location", "")).strip()
    address = str(data.get("address", "")).strip()
    additional_info = str(data.get("additional_info", "")).strip()
    image_count = int(data.get("image_count", 0) or 0)
    has_video = bool(data.get("has_video", False))
    has_coords = bool(data.get("has_coords", False))
    people_affected = str(data.get("people_affected", "dozens"))
    safety_risk_flag = bool(data.get("safety_risk", False))
    duration_days = data.get("duration_days")
    try:
        duration_days = int(duration_days) if duration_days else None
    except (ValueError, TypeError):
        duration_days = None

    if category not in Config.CATEGORIES:
        category = "Other"

    conn = get_db()
    try:
        existing = [
            dict(r) for r in conn.execute(
                "SELECT id, complaint_code, title, description, category, location, status FROM reports WHERE is_hidden = 0"
            ).fetchall()
        ]
        result = analyze_report(
            title=title,
            description=description,
            category=category,
            location=location,
            address=address,
            additional_info=additional_info,
            image_count=image_count,
            has_video=has_video,
            has_coords=has_coords,
            duration_days=duration_days,
            people_affected=people_affected,
            safety_risk_flag=safety_risk_flag,
            existing_reports=existing,
        )
        return jsonify(result)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Privacy Pre-Screening & Public Privacy-First Complaint Endpoints
# ---------------------------------------------------------------------------
@api_bp.route("/privacy/screen", methods=["POST"])
@login_required
def screen_privacy():
    """Screen draft complaint text for phone numbers, emails, IDs, threats, or personal accusations."""
    data = request.get_json(silent=True) or {}
    combined = f"{data.get('title', '')}\n{data.get('description', '')}\n{data.get('additional_info', '')}"
    result = screen_text_for_pii_and_risk(combined)
    return jsonify(result)


@api_bp.route("/public/reports", methods=["GET"])
def public_list_reports():
    """Public privacy-first complaint list (strict allow-listed columns only)."""
    state = request.args.get("state", "").strip()
    district = request.args.get("district", "").strip()
    city = request.args.get("city", "").strip()
    locality = request.args.get("locality", "").strip()
    category = request.args.get("category", "").strip()
    status = request.args.get("status", "").strip()
    verification_status = request.args.get("verification_status", "").strip()
    limit = min(max(int(request.args.get("limit", 40) or 40), 1), 100)

    where = ["r.is_hidden = 0"]
    params: list = []
    if category and category != "All":
        where.append("r.category = ?")
        params.append(category)
    if status and status != "All":
        where.append("r.status = ?")
        params.append(status)
    if verification_status and verification_status != "All":
        where.append("r.verification_status = ?")
        params.append(verification_status)
    if state:
        where.append("lower(r.state) LIKE ?")
        params.append(f"%{state.lower()}%")
    if district:
        where.append("lower(r.district) LIKE ?")
        params.append(f"%{district.lower()}%")
    if city:
        where.append("(lower(r.city) LIKE ? OR lower(r.location) LIKE ?)")
        params.extend([f"%{city.lower()}%", f"%{city.lower()}%"])
    if locality:
        where.append("(lower(r.locality) LIKE ? OR lower(r.location) LIKE ?)")
        params.extend([f"%{locality.lower()}%", f"%{locality.lower()}%"])

    sql = f"{_PUBLIC_REPORT_SELECT} WHERE {' AND '.join(where)} ORDER BY r.created_at DESC LIMIT ?"
    params.append(limit)
    conn = get_db()
    try:
        rows = conn.execute(sql, params).fetchall()
        reports = [_serialize_public_report(r) for r in rows]
        return jsonify({"reports": reports, "count": len(reports)})
    finally:
        conn.close()


@api_bp.route("/public/reports/<int:report_id>", methods=["GET"])
def public_get_report(report_id: int):
    """Public privacy-first complaint detail (strict allow-listed columns only)."""
    conn = get_db()
    try:
        row = conn.execute(
            f"{_PUBLIC_REPORT_SELECT} WHERE r.id = ? AND r.is_hidden = 0",
            (report_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": "Complaint not found."}), 404
        return jsonify({"report": _serialize_public_report(row)})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Feed, Reports, Create, Detail
# ---------------------------------------------------------------------------
@api_bp.route("/reports", methods=["GET"])
@login_required
def list_reports():
    user = get_current_user()
    sort = request.args.get("sort", "latest").lower()
    category = request.args.get("category", "").strip()
    location = request.args.get("location", "").strip()
    state = request.args.get("state", "").strip()
    district = request.args.get("district", "").strip()
    city = request.args.get("city", "").strip()
    locality = request.args.get("locality", "").strip()
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    band = request.args.get("band", "").strip()
    has_video = request.args.get("has_video", "").lower() in {"1", "true", "yes"}
    try:
        limit = min(max(int(request.args.get("limit", 40) or 40), 1), 100)
    except (ValueError, TypeError):
        limit = 40
    try:
        offset = max(int(request.args.get("offset", 0) or 0), 0)
    except (ValueError, TypeError):
        offset = 0

    where = ["r.is_hidden = 0"]
    params: list = []

    if category and category != "All":
        where.append("r.category = ?")
        params.append(category)
    if status and status != "All":
        where.append("r.status = ?")
        params.append(status)
    if band and band != "All":
        where.append("r.ai_priority_band = ?")
        params.append(band)
    if location:
        where.append("(lower(r.location) LIKE ? OR lower(r.locality) LIKE ? OR lower(r.city) LIKE ?)")
        like_loc = f"%{location.lower()}%"
        params.extend([like_loc, like_loc, like_loc])
    if state:
        where.append("lower(r.state) LIKE ?")
        params.append(f"%{state.lower()}%")
    if district:
        where.append("lower(r.district) LIKE ?")
        params.append(f"%{district.lower()}%")
    if city:
        where.append("(lower(r.city) LIKE ? OR lower(r.location) LIKE ?)")
        params.extend([f"%{city.lower()}%", f"%{city.lower()}%"])
    if locality:
        where.append("(lower(r.locality) LIKE ? OR lower(r.location) LIKE ?)")
        params.extend([f"%{locality.lower()}%", f"%{locality.lower()}%"])
    if has_video:
        where.append("r.video_path != ''")
    if q:
        like_q = f"%{q.lower()}%"
        where.append(
            "(lower(r.title) LIKE ? OR lower(r.description) LIKE ? OR lower(r.location) LIKE ? "
            "OR lower(r.locality) LIKE ? OR lower(r.city) LIKE ? "
            "OR lower(r.category) LIKE ? OR lower(r.complaint_code) LIKE ? OR lower(u.public_handle) LIKE ?)"
        )
        params.extend([like_q, like_q, like_q, like_q, like_q, like_q, like_q, like_q])

    order_sql = "r.created_at DESC"
    if sort == "critical" or sort == "priority":
        order_sql = "r.ai_priority_score DESC, r.created_at DESC"
    elif sort == "trending":
        order_sql = "((SELECT COUNT(*) FROM likes l WHERE l.report_id = r.id) * 2 + (SELECT COUNT(*) FROM comments c WHERE c.report_id = r.id) * 3 + r.ai_priority_score * 0.25) DESC"
    elif sort == "nearby":
        user_city = (user["location"] or "").split(",")[0].strip().lower()
        if user_city:
            order_sql = "CASE WHEN lower(r.location) LIKE ? THEN 0 ELSE 1 END, r.ai_priority_score DESC"
            params.append(f"%{user_city}%")
    elif sort == "location":
        order_sql = "r.location ASC, r.ai_priority_score DESC"
    elif sort == "category":
        order_sql = "r.category ASC, r.ai_priority_score DESC"

    where_sql = " AND ".join(where)
    count_sql = f"SELECT COUNT(*) FROM reports r JOIN users u ON u.id = r.user_id WHERE {where_sql}"
    sql = f"{_BASE_REPORT_SELECT} WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?"

    conn = get_db()
    try:
        total = int(conn.execute(count_sql, params).fetchone()[0])
        rows = conn.execute(sql, [*params, limit, offset]).fetchall()
        staff = is_staff_user(user)
        reports = [_serialize_report(conn, r, user["id"], viewer_is_staff=staff) for r in rows]
        has_more = (offset + len(reports)) < total
        return jsonify({
            "reports": reports,
            "count": len(reports),
            "total": total,
            "offset": offset,
            "has_more": has_more,
        })
    finally:
        conn.close()


@api_bp.route("/reports", methods=["POST"])
@login_required
def create_report():
    user = get_current_user()
    if request.content_type and "multipart/form-data" in request.content_type:
        form = request.form
        images = request.files.getlist("images")
        video = request.files.get("video")
    else:
        form = request.get_json(silent=True) or {}
        images = []
        video = None

    title = str(form.get("title", "")).strip()
    description = str(form.get("description", "")).strip()
    category = str(form.get("category", "")).strip()
    state = str(form.get("state", "")).strip()
    district = str(form.get("district", "")).strip()
    city = str(form.get("city", "")).strip()
    locality = str(form.get("locality", "")).strip()
    location = str(form.get("location", "")).strip()
    if not location:
        parts = [p for p in (locality, city, district, state) if p]
        location = ", ".join(parts)
    address = str(form.get("address", "")).strip()
    additional_info = str(form.get("additional_info", "")).strip()
    people_affected = str(form.get("people_affected", "dozens")).strip()
    safety_risk = str(form.get("safety_risk", "")).lower() in {"1", "true", "yes", "on"}
    # Privacy-first default: anonymous unless explicitly set to false/0
    raw_anon = form.get("is_anonymous")
    is_anonymous = True if raw_anon is None or str(raw_anon).strip() == "" else str(raw_anon).lower() in {"1", "true", "yes", "on"}

    try:
        duration_days = max(1, min(int(form.get("duration_days", 3) or 3), 365))
    except (ValueError, TypeError):
        duration_days = 3

    lat = None
    lng = None
    if form.get("latitude") and form.get("longitude"):
        try:
            lat = float(form.get("latitude"))
            lng = float(form.get("longitude"))
        except (ValueError, TypeError):
            lat, lng = None, None

    if len(title) < 4:
        return jsonify({"error": "Please enter a clear issue title (at least 4 characters)."}), 400
    if len(description) < 12:
        return jsonify({"error": "Please describe the problem in at least 12 characters."}), 400
    if category not in Config.CATEGORIES:
        return jsonify({"error": "Please select a valid civic issue category."}), 400
    if len(location) < 2:
        return jsonify({"error": "Please enter or detect the issue location."}), 400

    image_paths: list[str] = []
    video_path = ""
    try:
        valid_images = [f for f in images if f and f.filename]
        if len(valid_images) > Config.MAX_IMAGES_PER_REPORT:
            return jsonify({"error": f"You can upload up to {Config.MAX_IMAGES_PER_REPORT} images per report."}), 400
        for img in valid_images:
            image_paths.append(save_image_upload(img, prefix="rpt"))
        if video and video.filename:
            video_path = save_video_upload(video)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    conn = get_db()
    try:
        existing = [
            dict(r) for r in conn.execute(
                "SELECT id, complaint_code, title, description, category, location, status FROM reports WHERE is_hidden = 0"
            ).fetchall()
        ]
        ai_result = analyze_report(
            title=title,
            description=description,
            category=category,
            location=location,
            address=address,
            additional_info=additional_info,
            image_count=len(image_paths),
            has_video=bool(video_path),
            has_coords=lat is not None and lng is not None,
            duration_days=duration_days,
            people_affected=people_affected,
            safety_risk_flag=safety_risk,
            existing_reports=existing,
        )

        complaint_code = generate_complaint_code(conn)
        now = utc_now_iso()
        screening = screen_text_for_pii_and_risk(f"{title}\n{description}\n{additional_info}")
        content_flags_json = json.dumps(screening["risk_flags"])
        cur = conn.execute(
            """
            INSERT INTO reports (
                complaint_code, user_id, title, description, category,
                image_paths, video_path, location, state, district, city, locality,
                address, additional_info,
                latitude, longitude, duration_days, people_affected, safety_risk,
                ai_priority_score, ai_priority_band, ai_analysis, duplicate_count,
                status, verification_status, content_flags, is_anonymous, is_demo, is_hidden, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', 'Reported Allegation', ?, ?, 0, 0, ?, ?)
            """,
            (
                complaint_code, user["id"], title, description, category,
                json.dumps(image_paths), video_path, location, state, district, city, locality,
                address, additional_info,
                lat, lng, duration_days, people_affected, 1 if safety_risk else 0,
                ai_result["priority_score"], ai_result["priority_band"],
                json.dumps(ai_result), ai_result["duplicate_count"],
                content_flags_json, 1 if is_anonymous else 0, now, now,
            ),
        )
        rep_id = cur.lastrowid

        public_handle = (user["public_handle"] if "public_handle" in user.keys() and user["public_handle"] else "") or "Anonymous Citizen"
        display_actor = public_handle if is_anonymous else (user["public_display_name"] if "public_display_name" in user.keys() and user["public_display_name"] else public_handle)
        # Immutable timeline steps (never record real name/email in public history)
        conn.execute(
            """
            INSERT INTO complaint_history (report_id, previous_status, new_status, updated_by_id, updated_by_name, department, remarks, created_at)
            VALUES (?, NULL, 'Pending', ?, ?, '', 'Complaint submitted and logged as a Reported Allegation awaiting review.', ?)
            """,
            (rep_id, user["id"], display_actor, now),
        )
        conn.execute(
            """
            INSERT INTO complaint_history (report_id, previous_status, new_status, updated_by_id, updated_by_name, department, remarks, created_at)
            VALUES (?, 'Pending', 'Pending', NULL, 'Nagar Ninjas AI Engine (rules-v1.0.0)', '', ?, ?)
            """,
            (
                rep_id,
                f"AI priority analysis completed: {ai_result['priority_score']}% ({ai_result['priority_band']}). Awaiting human review.",
                now,
            ),
        )
        create_notification(
            conn,
            user_id=user["id"],
            report_id=rep_id,
            notification_text=(
                f"Complaint {complaint_code} submitted successfully! "
                f"AI priority score: {ai_result['priority_score']}% ({ai_result['priority_band']}). Status: Pending."
            ),
            notification_type="submission",
        )
        conn.commit()

        row = conn.execute(f"{_BASE_REPORT_SELECT} WHERE r.id = ?", (rep_id,)).fetchone()
        return jsonify({
            "message": f"Report {complaint_code} submitted successfully!",
            "privacy_warnings": screening["pii_warnings"],
            "risk_flags": screening["risk_flags"],
            "report": _serialize_report(conn, row, user["id"]),
        }), 201
    finally:
        conn.close()


@api_bp.route("/reports/<int:report_id>")
@login_required
def get_report(report_id: int):
    user = get_current_user()
    conn = get_db()
    try:
        row = conn.execute(f"{_BASE_REPORT_SELECT} WHERE r.id = ?", (report_id,)).fetchone()
        staff = is_staff_user(user)
        if not row or (row["is_hidden"] and not staff and row["user_id"] != user["id"]):
            return jsonify({"error": "Report not found."}), 404

        include_internal = staff
        report = _serialize_report(conn, row, user["id"], include_internal=include_internal, viewer_is_staff=staff)

        comments_rows = conn.execute(
            """
            SELECT c.*, u.public_handle, u.public_display_name, u.account_type
            FROM comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.report_id = ?
            ORDER BY c.created_at ASC
            """,
            (report_id,),
        ).fetchall()
        comments = [
            {
                "id": c["id"],
                "report_id": c["report_id"],
                "user_id": c["user_id"] if (staff or c["user_id"] == user["id"]) else None,
                "username": c["public_handle"] or "anonymous_citizen",
                "full_name": c["public_display_name"] or "Anonymous Citizen",
                "profile_picture": "",
                "account_type": "citizen" if c["account_type"] != "admin" else "admin",
                "comment_text": c["comment_text"],
                "created_at": c["created_at"],
            }
            for c in comments_rows
        ]

        history_rows = conn.execute(
            "SELECT * FROM complaint_history WHERE report_id = ? ORDER BY created_at ASC, id ASC",
            (report_id,),
        ).fetchall()
        history = [
            {
                "id": h["id"],
                "previous_status": h["previous_status"],
                "new_status": h["new_status"],
                "updated_by_name": h["updated_by_name"],
                "department": h["department"] or "",
                "remarks": h["remarks"],
                "created_at": h["created_at"],
            }
            for h in history_rows
        ]

        return jsonify({"report": report, "comments": comments, "history": history})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Interactions: Like, Save, Comments, Follow
# ---------------------------------------------------------------------------
@api_bp.route("/reports/<int:report_id>/like", methods=["POST"])
@login_required
def toggle_like(report_id: int):
    user = get_current_user()
    conn = get_db()
    try:
        rep = conn.execute("SELECT id, user_id, title FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not rep:
            return jsonify({"error": "Report not found."}), 404
        existing = conn.execute(
            "SELECT id FROM likes WHERE user_id = ? AND report_id = ?", (user["id"], report_id)
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM likes WHERE id = ?", (existing["id"],))
            liked = False
        else:
            conn.execute(
                "INSERT INTO likes (user_id, report_id, created_at) VALUES (?, ?, ?)",
                (user["id"], report_id, utc_now_iso()),
            )
            liked = True
            create_notification(
                conn,
                user_id=rep["user_id"],
                actor_id=user["id"],
                report_id=report_id,
                notification_text=f"@{user['username']} supported your report: \"{rep['title'][:60]}\".",
                notification_type="like",
            )
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM likes WHERE report_id = ?", (report_id,)).fetchone()[0]
        return jsonify({"liked": liked, "likes_count": count})
    finally:
        conn.close()


@api_bp.route("/reports/<int:report_id>/save", methods=["POST"])
@login_required
def toggle_save(report_id: int):
    user = get_current_user()
    conn = get_db()
    try:
        existing = conn.execute(
            "SELECT id FROM saved_reports WHERE user_id = ? AND report_id = ?", (user["id"], report_id)
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM saved_reports WHERE id = ?", (existing["id"],))
            saved = False
        else:
            conn.execute(
                "INSERT INTO saved_reports (user_id, report_id, created_at) VALUES (?, ?, ?)",
                (user["id"], report_id, utc_now_iso()),
            )
            saved = True
        conn.commit()
        return jsonify({"saved": saved})
    finally:
        conn.close()


@api_bp.route("/reports/<int:report_id>/comments", methods=["GET"])
@login_required
def list_comments(report_id: int):
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT c.*, u.username, u.full_name, u.profile_picture, u.account_type
            FROM comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.report_id = ?
            ORDER BY c.created_at ASC
            """,
            (report_id,),
        ).fetchall()
        return jsonify({
            "comments": [
                {
                    "id": c["id"],
                    "user_id": c["user_id"],
                    "username": c["username"],
                    "full_name": c["full_name"],
                    "profile_picture": c["profile_picture"],
                    "account_type": c["account_type"],
                    "comment_text": c["comment_text"],
                    "created_at": c["created_at"],
                }
                for c in rows
            ]
        })
    finally:
        conn.close()


@api_bp.route("/reports/<int:report_id>/comments", methods=["POST"])
@login_required
def add_comment(report_id: int):
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    text = str(data.get("comment_text", "")).strip()
    if not text:
        return jsonify({"error": "Comment cannot be empty."}), 400
    if len(text) > 500:
        return jsonify({"error": "Comment must be 500 characters or fewer."}), 400

    conn = get_db()
    try:
        rep = conn.execute("SELECT id, user_id, title FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not rep:
            return jsonify({"error": "Report not found."}), 404
        now = utc_now_iso()
        cur = conn.execute(
            "INSERT INTO comments (report_id, user_id, comment_text, created_at) VALUES (?, ?, ?, ?)",
            (report_id, user["id"], text, now),
        )
        create_notification(
            conn,
            user_id=rep["user_id"],
            actor_id=user["id"],
            report_id=report_id,
            notification_text=f"@{user['username']} commented on \"{rep['title'][:45]}\": {text[:70]}",
            notification_type="comment",
        )
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM comments WHERE report_id = ?", (report_id,)).fetchone()[0]
        return jsonify({
            "comment": {
                "id": cur.lastrowid,
                "user_id": user["id"],
                "username": user["username"],
                "full_name": user["full_name"],
                "profile_picture": user["profile_picture"],
                "account_type": user["account_type"],
                "comment_text": text,
                "created_at": now,
            },
            "comments_count": count,
        }), 201
    finally:
        conn.close()


@api_bp.route("/users/<int:target_id>/follow", methods=["POST"])
@login_required
def toggle_follow(target_id: int):
    user = get_current_user()
    if target_id == user["id"]:
        return jsonify({"error": "You cannot follow yourself."}), 400
    conn = get_db()
    try:
        target = conn.execute("SELECT id, username FROM users WHERE id = ?", (target_id,)).fetchone()
        if not target:
            return jsonify({"error": "User not found."}), 404
        existing = conn.execute(
            "SELECT id FROM follows WHERE follower_id = ? AND following_id = ?",
            (user["id"], target_id),
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM follows WHERE id = ?", (existing["id"],))
            following = False
        else:
            conn.execute(
                "INSERT INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
                (user["id"], target_id, utc_now_iso()),
            )
            following = True
            create_notification(
                conn,
                user_id=target_id,
                actor_id=user["id"],
                notification_text=f"@{user['username']} started following your civic updates.",
                notification_type="follow",
            )
        conn.commit()
        followers = conn.execute("SELECT COUNT(*) FROM follows WHERE following_id = ?", (target_id,)).fetchone()[0]
        return jsonify({"following": following, "followers_count": followers})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Explore, Representatives & Suggested Users
# ---------------------------------------------------------------------------
@api_bp.route("/users/suggested")
@login_required
def suggested_users():
    user = get_current_user()
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT u.*,
                   (SELECT COUNT(*) FROM reports r WHERE r.user_id = u.id AND r.is_hidden = 0) AS report_count,
                   (SELECT COUNT(*) FROM follows f WHERE f.follower_id = ? AND f.following_id = u.id) AS is_following
            FROM users u
            WHERE u.id != ? AND u.account_type = 'citizen'
            ORDER BY report_count DESC, u.id ASC
            LIMIT 6
            """,
            (user["id"], user["id"]),
        ).fetchall()
        items = []
        for r in rows:
            d = public_user_dict(r)
            d["report_count"] = r["report_count"]
            d["following"] = bool(r["is_following"])
            items.append(d)
        return jsonify({"users": items})
    finally:
        conn.close()


@api_bp.route("/representatives")
@login_required
def list_representatives():
    q = request.args.get("q", "").strip().lower()
    location = request.args.get("location", "").strip().lower()
    conn = get_db()
    try:
        where = []
        params = []
        if q:
            like = f"%{q}%"
            where.append("(lower(name) LIKE ? OR lower(role) LIKE ? OR lower(department) LIKE ? OR lower(location) LIKE ? OR lower(ward) LIKE ?)")
            params.extend([like, like, like, like, like])
        if location:
            where.append("lower(location) LIKE ?")
            params.append(f"%{location}%")
        sql = "SELECT * FROM representatives"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY location ASC, department ASC"
        rows = conn.execute(sql, params).fetchall()
        return jsonify({"representatives": [dict(r) for r in rows]})
    finally:
        conn.close()


@api_bp.route("/search")
@login_required
def global_search():
    user = get_current_user()
    q = request.args.get("q", "").strip()
    like = f"%{q.lower()}%"
    conn = get_db()
    try:
        reports_rows = conn.execute(
            f"""
            {_BASE_REPORT_SELECT}
            WHERE r.is_hidden = 0 AND (
                lower(r.title) LIKE ? OR lower(r.description) LIKE ? OR
                lower(r.location) LIKE ? OR lower(r.category) LIKE ? OR
                lower(r.complaint_code) LIKE ? OR lower(u.username) LIKE ?
            )
            ORDER BY r.ai_priority_score DESC
            LIMIT 20
            """,
            (like, like, like, like, like, like),
        ).fetchall()
        users_rows = conn.execute(
            """
            SELECT * FROM users
            WHERE lower(username) LIKE ? OR lower(full_name) LIKE ? OR lower(location) LIKE ?
            LIMIT 10
            """,
            (like, like, like),
        ).fetchall()
        reps_rows = conn.execute(
            """
            SELECT * FROM representatives
            WHERE lower(name) LIKE ? OR lower(department) LIKE ? OR lower(location) LIKE ? OR lower(ward) LIKE ?
            LIMIT 10
            """,
            (like, like, like, like),
        ).fetchall()
        return jsonify({
            "reports": [_serialize_report(conn, r, user["id"]) for r in reports_rows],
            "users": [public_user_dict(u) for u in users_rows],
            "representatives": [dict(r) for r in reps_rows],
        })
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Profile & Settings
# ---------------------------------------------------------------------------
@api_bp.route("/users/<username>/profile")
@login_required
def get_profile(username: str):
    viewer = get_current_user()
    conn = get_db()
    try:
        target = conn.execute(
            "SELECT * FROM users WHERE lower(username) = ? OR lower(public_handle) = ?",
            (username.lower(), username.lower()),
        ).fetchone()
        if not target:
            return jsonify({"error": "User not found."}), 404
        is_self = target["id"] == viewer["id"]
        staff = is_staff_user(viewer)
        vis_filter = "" if (is_self or staff) else "AND is_anonymous = 0"

        total_reports = conn.execute(
            f"SELECT COUNT(*) FROM reports WHERE user_id = ? AND is_hidden = 0 {vis_filter}", (target["id"],)
        ).fetchone()[0]
        resolved_reports = conn.execute(
            f"SELECT COUNT(*) FROM reports WHERE user_id = ? AND status = 'Resolved' AND is_hidden = 0 {vis_filter}", (target["id"],)
        ).fetchone()[0]
        pending_reports = conn.execute(
            f"SELECT COUNT(*) FROM reports WHERE user_id = ? AND status IN ('Pending', 'Under Review', 'Assigned', 'Work in Progress') AND is_hidden = 0 {vis_filter}",
            (target["id"],),
        ).fetchone()[0]
        followers_count = conn.execute("SELECT COUNT(*) FROM follows WHERE following_id = ?", (target["id"],)).fetchone()[0]
        following_count = conn.execute("SELECT COUNT(*) FROM follows WHERE follower_id = ?", (target["id"],)).fetchone()[0]
        is_following = bool(
            conn.execute(
                "SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?", (viewer["id"], target["id"])
            ).fetchone()
        )

        staff = is_staff_user(viewer)
        target_priv = safe_json_loads(target["privacy_prefs"], {})
        is_private_profile = (not target_priv.get("public_profile", True)) and (not is_self) and (not staff)

        anon_filter = "" if (is_self or staff) else "AND r.is_anonymous = 0"
        if is_private_profile:
            posts = []
            reels = []
        else:
            posts_rows = conn.execute(
                f"{_BASE_REPORT_SELECT} WHERE r.user_id = ? AND r.is_hidden = 0 {anon_filter} ORDER BY r.created_at DESC",
                (target["id"],),
            ).fetchall()
            posts = [_serialize_report(conn, r, viewer["id"], viewer_is_staff=staff) for r in posts_rows]
            reels = [p for p in posts if p["video_path"]]

        saved = []
        if is_self:
            saved_rows = conn.execute(
                f"""
                {_BASE_REPORT_SELECT}
                JOIN saved_reports s ON s.report_id = r.id
                WHERE s.user_id = ? AND r.is_hidden = 0
                ORDER BY s.created_at DESC
                """,
                (target["id"],),
            ).fetchall()
            saved = [_serialize_report(conn, r, viewer["id"]) for r in saved_rows]

        return jsonify({
            "user": public_user_dict(target, include_email=is_self),
            "is_self": is_self,
            "is_private_profile": is_private_profile,
            "is_following": is_following,
            "stats": {
                "total_reports": total_reports,
                "resolved": resolved_reports,
                "pending": pending_reports,
                "followers": followers_count,
                "following": following_count,
            },
            "posts": posts,
            "reels": reels,
            "saved": saved,
            "complaints": posts if is_self else [],
        })
    finally:
        conn.close()


@api_bp.route("/profile/update", methods=["POST"])
@login_required
def update_profile():
    user = get_current_user()
    if request.content_type and "multipart/form-data" in request.content_type:
        data = request.form
        avatar_file = request.files.get("profile_picture")
    else:
        data = request.get_json(silent=True) or {}
        avatar_file = None

    full_name = str(data.get("full_name", user["full_name"])).strip()
    public_display_name = str(
        data.get("public_display_name", user["public_display_name"] if "public_display_name" in user.keys() else "Anonymous Citizen")
    ).strip()[:40] or "Anonymous Citizen"
    location = str(data.get("location", user["location"])).strip()
    bio = str(data.get("bio", user["bio"])).strip()

    if len(full_name) < 2:
        return jsonify({"error": "Full name must be at least 2 characters."}), 400
    if len(location) < 2:
        return jsonify({"error": "Location must be at least 2 characters."}), 400
    if screen_text_for_pii_and_risk(public_display_name)["has_pii"]:
        return jsonify({"error": "Public display name must not contain email addresses, phone numbers, or ID numbers."}), 400

    avatar_path = user["profile_picture"]
    if avatar_file and avatar_file.filename:
        try:
            avatar_path = save_image_upload(avatar_file, target_dir=AVATAR_UPLOAD_DIR, prefix="avt")
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    notif_prefs = user["notification_prefs"]
    priv_prefs = user["privacy_prefs"]
    if "notification_prefs" in data and isinstance(data["notification_prefs"], dict):
        notif_prefs = json.dumps(data["notification_prefs"])
    if "privacy_prefs" in data and isinstance(data["privacy_prefs"], dict):
        priv_prefs = json.dumps(data["privacy_prefs"])

    conn = get_db()
    try:
        conn.execute(
            """
            UPDATE users
            SET full_name = ?, public_display_name = ?, location = ?, bio = ?, profile_picture = ?,
                notification_prefs = ?, privacy_prefs = ?
            WHERE id = ?
            """,
            (full_name, public_display_name, location, bio[:240], avatar_path, notif_prefs, priv_prefs, user["id"]),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        return jsonify({"message": "Profile updated successfully.", "user": public_user_dict(updated, include_email=True)})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Messages (Instagram-DM-inspired local messaging)
# ---------------------------------------------------------------------------
@api_bp.route("/messages/conversations")
@login_required
def list_conversations():
    user = get_current_user()
    uid = user["id"]
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT u.* FROM users u
            WHERE u.id != ?
            ORDER BY u.id ASC
            """,
            (uid,),
        ).fetchall()
        convs = []
        for u in rows:
            last_msg = conn.execute(
                """
                SELECT * FROM messages
                WHERE (sender_id = ? AND receiver_id = ?) OR (sender_id = ? AND receiver_id = ?)
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                (uid, u["id"], u["id"], uid),
            ).fetchone()
            unread = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE sender_id = ? AND receiver_id = ? AND is_read = 0",
                (u["id"], uid),
            ).fetchone()[0]
            convs.append({
                "user": public_user_dict(u),
                "last_message": dict(last_msg) if last_msg else None,
                "unread_count": unread,
            })
        convs.sort(
            key=lambda c: (
                c["last_message"]["created_at"] if c["last_message"] else "",
                c["unread_count"],
            ),
            reverse=True,
        )
        return jsonify({"conversations": convs})
    finally:
        conn.close()


@api_bp.route("/messages/<int:other_user_id>", methods=["GET"])
@login_required
def get_thread(other_user_id: int):
    user = get_current_user()
    uid = user["id"]
    conn = get_db()
    try:
        other = conn.execute("SELECT * FROM users WHERE id = ?", (other_user_id,)).fetchone()
        if not other:
            return jsonify({"error": "User not found."}), 404
        conn.execute(
            "UPDATE messages SET is_read = 1 WHERE sender_id = ? AND receiver_id = ? AND is_read = 0",
            (other_user_id, uid),
        )
        conn.commit()
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE (sender_id = ? AND receiver_id = ?) OR (sender_id = ? AND receiver_id = ?)
            ORDER BY created_at ASC, id ASC
            """,
            (uid, other_user_id, other_user_id, uid),
        ).fetchall()
        return jsonify({"other_user": public_user_dict(other), "messages": [dict(r) for r in rows]})
    finally:
        conn.close()


@api_bp.route("/messages/<int:other_user_id>", methods=["POST"])
@login_required
def send_message(other_user_id: int):
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    text = str(data.get("message", "")).strip()
    if not text:
        return jsonify({"error": "Message cannot be empty."}), 400
    if len(text) > 1000:
        return jsonify({"error": "Message must be 1000 characters or fewer."}), 400

    conn = get_db()
    try:
        other = conn.execute("SELECT id, username, privacy_prefs FROM users WHERE id = ?", (other_user_id,)).fetchone()
        if not other:
            return jsonify({"error": "Recipient not found."}), 404
        other_priv = safe_json_loads(other["privacy_prefs"], {})
        if not other_priv.get("allow_messages", True) and not is_staff_user(user):
            return jsonify({"error": "This citizen has disabled direct messages in their privacy settings."}), 403
        now = utc_now_iso()
        cur = conn.execute(
            "INSERT INTO messages (sender_id, receiver_id, message, is_read, created_at) VALUES (?, ?, ?, 0, ?)",
            (user["id"], other_user_id, text, now),
        )
        create_notification(
            conn,
            user_id=other_user_id,
            actor_id=user["id"],
            notification_text=f"New message from @{user['username']}: {text[:70]}",
            notification_type="message",
        )
        conn.commit()
        return jsonify({
            "message": {
                "id": cur.lastrowid,
                "sender_id": user["id"],
                "receiver_id": other_user_id,
                "message": text,
                "is_read": 0,
                "created_at": now,
            }
        }), 201
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------
@api_bp.route("/notifications")
@login_required
def list_notifications():
    user = get_current_user()
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT n.*, u.username AS actor_username, u.profile_picture AS actor_picture
            FROM notifications n
            LEFT JOIN users u ON u.id = n.actor_id
            WHERE n.user_id = ?
            ORDER BY n.created_at DESC, n.id DESC
            LIMIT 80
            """,
            (user["id"],),
        ).fetchall()
        return jsonify({"notifications": [dict(r) for r in rows]})
    finally:
        conn.close()


@api_bp.route("/notifications/mark-read", methods=["POST"])
@login_required
def mark_notifications_read():
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    notif_id = data.get("id")
    conn = get_db()
    try:
        if notif_id:
            conn.execute(
                "UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?",
                (int(notif_id), user["id"]),
            )
        else:
            conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user["id"],))
        conn.commit()
        return jsonify({"message": "Notifications marked as read."})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Admin & AI Monitoring Dashboard (strictly admin role)
# ---------------------------------------------------------------------------
@api_bp.route("/admin/analytics")
@admin_required
def admin_analytics():
    conn = get_db()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM reports ORDER BY created_at DESC").fetchall()]
        summary = build_analytics_summary(rows)
        summary["total_users"] = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        summary["hidden_reports"] = sum(1 for r in rows if r.get("is_hidden"))
        return jsonify(summary)
    finally:
        conn.close()


@api_bp.route("/admin/reports")
@admin_required
def admin_reports():
    user = get_current_user()
    sort = request.args.get("sort", "critical").lower()
    category = request.args.get("category", "").strip()
    band = request.args.get("band", "").strip()
    status = request.args.get("status", "").strip()
    location = request.args.get("location", "").strip()
    q = request.args.get("q", "").strip()

    where = []
    params = []
    if category and category != "All":
        where.append("r.category = ?")
        params.append(category)
    if band and band != "All":
        where.append("r.ai_priority_band = ?")
        params.append(band)
    if status and status != "All":
        where.append("r.status = ?")
        params.append(status)
    if location:
        where.append("lower(r.location) LIKE ?")
        params.append(f"%{location.lower()}%")
    if q:
        like_q = f"%{q.lower()}%"
        where.append("(lower(r.title) LIKE ? OR lower(r.complaint_code) LIKE ? OR lower(r.location) LIKE ? OR lower(u.username) LIKE ?)")
        params.extend([like_q, like_q, like_q, like_q])

    order_map = {
        "critical": "r.ai_priority_score DESC, r.created_at DESC",
        "high": "r.ai_priority_score DESC, r.created_at DESC",
        "recent": "r.created_at DESC",
        "location": "r.location ASC, r.ai_priority_score DESC",
        "category": "r.category ASC, r.ai_priority_score DESC",
    }
    order_sql = order_map.get(sort, order_map["critical"])

    sql = _BASE_REPORT_SELECT
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {order_sql}"

    conn = get_db()
    try:
        rows = conn.execute(sql, params).fetchall()
        reports = [_serialize_report(conn, r, user["id"], include_internal=True, viewer_is_staff=True) for r in rows]
        return jsonify({"reports": reports, "count": len(reports)})
    finally:
        conn.close()


@api_bp.route("/admin/reports/<int:report_id>/update", methods=["POST"])
@admin_required
def admin_update_report(report_id: int):
    admin_user = get_current_user()
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status", "")).strip()
    department = str(data.get("assigned_department", "")).strip()
    internal_notes = str(data.get("internal_notes", "")).strip()
    resolution_info = str(data.get("resolution_info", "")).strip()
    official_response = data.get("official_response")
    verification_status = str(data.get("verification_status", "")).strip()
    remarks = str(data.get("remarks", "")).strip()
    toggle_hidden = data.get("is_hidden")
    ai_override_band = str(data.get("ai_override_band", "")).strip()
    ai_override_reason = str(data.get("ai_override_reason", "")).strip()

    if new_status not in Config.STATUSES:
        return jsonify({"error": "Invalid status value."}), 400
    if verification_status and verification_status not in PUBLIC_VERIFICATION_STATUSES:
        return jsonify({"error": "Invalid verification status value."}), 400
    if ai_override_band and ai_override_band not in {"Critical", "High", "Medium", "Low"}:
        return jsonify({"error": "Invalid AI override priority band."}), 400
    if new_status == "Rejected" and len(remarks) < 5:
        return jsonify({"error": "Please provide an explanation in Remarks when rejecting a complaint."}), 400

    conn = get_db()
    try:
        rep = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not rep:
            return jsonify({"error": "Report not found."}), 404
        prev_status = rep["status"]
        rep_keys = set(rep.keys())
        hidden_val = rep["is_hidden"] if toggle_hidden is None else (1 if toggle_hidden else 0)
        ver_val = verification_status or (rep["verification_status"] if "verification_status" in rep_keys else "Reported Allegation")
        off_resp_val = (
            (rep["official_response"] if "official_response" in rep_keys else "")
            if official_response is None
            else str(official_response).strip()
        )
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE reports
            SET status = ?, verification_status = ?, assigned_department = ?,
                internal_notes = ?, resolution_info = ?, official_response = ?, is_hidden = ?,
                ai_override_band = ?, ai_override_reason = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_status, ver_val, department, internal_notes, resolution_info, off_resp_val, hidden_val, ai_override_band, ai_override_reason, now, report_id),
        )
        log_audit_event(
            conn,
            admin_user["id"],
            f"{admin_user['username']} ({get_user_role(admin_user)})",
            "report_updated",
            "report",
            report_id,
            f"{rep['complaint_code']}: {prev_status} -> {new_status}; verification={ver_val}; dept={department or 'unassigned'}; hidden={hidden_val}; override={ai_override_band or 'none'}",
        )

        hist_remark = remarks or f"Updated by {admin_user['full_name']} ({new_status})."
        conn.execute(
            """
            INSERT INTO complaint_history (report_id, previous_status, new_status, updated_by_id, updated_by_name, department, remarks, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (report_id, prev_status, new_status, admin_user["id"], f"{admin_user['full_name']} (Admin)", department, hist_remark, now),
        )

        if prev_status != new_status or remarks:
            dept_note = f" Assigned to {department}." if department else ""
            create_notification(
                conn,
                user_id=rep["user_id"],
                actor_id=admin_user["id"],
                report_id=report_id,
                notification_text=f"Status update for {rep['complaint_code']}: {new_status}.{dept_note} {remarks[:90]}".strip(),
                notification_type="status_update",
            )

        conn.commit()
        updated = conn.execute(f"{_BASE_REPORT_SELECT} WHERE r.id = ?", (report_id,)).fetchone()
        return jsonify({
            "message": f"Complaint {rep['complaint_code']} updated to {new_status}.",
            "report": _serialize_report(conn, updated, admin_user["id"], include_internal=True, viewer_is_staff=True),
        })
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Privacy: Data Export & Account Deletion
# ---------------------------------------------------------------------------
@api_bp.route("/account/export", methods=["GET"])
@login_required
def export_account_data():
    user = get_current_user()
    conn = get_db()
    try:
        reports = [dict(r) for r in conn.execute("SELECT * FROM reports WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)).fetchall()]
        comments = [dict(r) for r in conn.execute("SELECT * FROM comments WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)).fetchall()]
        notifications = [dict(r) for r in conn.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)).fetchall()]
        payload = {
            "exported_at": utc_now_iso(),
            "profile": public_user_dict(user, include_email=True),
            "reports": reports,
            "comments": comments,
            "notifications": notifications,
        }
        return jsonify(payload)
    finally:
        conn.close()


@api_bp.route("/account/delete", methods=["POST"])
@login_required
def delete_account():
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    password = str(data.get("password", ""))
    if not password:
        return jsonify({"error": "Please enter your password to confirm account deletion."}), 400

    # Re-verify credentials directly with Supabase Auth before destructive deletion
    try:
        supabase_auth.sign_in_with_password(email=user["email"], password=password)
    except supabase_auth.SupabaseAuthError as exc:
        if exc.status_code == 503:
            return jsonify({"error": exc.message}), 503
        return jsonify({"error": "Password verification failed. Account was not deleted."}), 401

    sb_uid = user["supabase_uid"] if "supabase_uid" in user.keys() else None
    if sb_uid and Config.SUPABASE_SERVICE_ROLE_KEY:
        try:
            supabase_auth.admin_delete_user(sb_uid)
        except supabase_auth.SupabaseAuthError as exc:
            return jsonify({"error": exc.message}), exc.status_code if exc.status_code >= 400 else 500

    conn = get_db()
    try:
        log_audit_event(conn, user["id"], user["username"], "account_deleted", "user", user["id"], "User deleted account.")
        conn.execute("DELETE FROM users WHERE id = ?", (user["id"],))
        conn.commit()
        session.clear()
        return jsonify({"message": "Your account and associated records have been permanently deleted."})
    finally:
        conn.close()


@api_bp.route("/admin/audit-logs", methods=["GET"])
@admin_required
def admin_audit_logs():
    conn = get_db()
    try:
        rows = conn.execute("SELECT * FROM audit_logs ORDER BY created_at DESC, id DESC LIMIT 100").fetchall()
        return jsonify({"logs": [dict(r) for r in rows]})
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Citizen Reporting, Correction Requests & Admin Moderation
# ---------------------------------------------------------------------------
VALID_FLAG_TYPES = {"abuse", "privacy_leak", "threat", "personal_accusation", "inaccurate_info", "spam", "other"}


@api_bp.route("/reports/<int:report_id>/flag", methods=["POST"])
@login_required
def flag_report(report_id: int):
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    flag_type = str(data.get("flag_type", "other")).strip().lower()
    reason = str(data.get("reason", "")).strip()
    if flag_type not in VALID_FLAG_TYPES:
        return jsonify({"error": "Invalid report reason type."}), 400
    if len(reason) < 5:
        return jsonify({"error": "Please briefly describe why you are reporting this complaint (at least 5 characters)."}), 400

    conn = get_db()
    try:
        rep = conn.execute("SELECT id, complaint_code FROM reports WHERE id = ? AND is_hidden = 0", (report_id,)).fetchone()
        if not rep:
            return jsonify({"error": "Complaint not found."}), 404
        dup = conn.execute(
            "SELECT id FROM complaint_flags WHERE report_id = ? AND reporter_id = ? AND status = 'open'",
            (report_id, user["id"]),
        ).fetchone()
        if dup:
            return jsonify({"error": "You have already reported this complaint for review."}), 409

        now = utc_now_iso()
        cur = conn.execute(
            """
            INSERT INTO complaint_flags (report_id, reporter_id, flag_type, reason, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (report_id, user["id"], flag_type, reason[:500], now),
        )
        log_audit_event(
            conn,
            user["id"],
            user["public_handle"] if "public_handle" in user.keys() and user["public_handle"] else "citizen",
            "complaint_flagged",
            "report",
            report_id,
            f"{rep['complaint_code']}: flag_type={flag_type}",
        )
        conn.commit()
        return jsonify({
            "message": "Thank you. This complaint has been flagged for moderator review.",
            "flag_id": cur.lastrowid,
        }), 201
    finally:
        conn.close()


@api_bp.route("/reports/<int:report_id>/correction", methods=["POST"])
@login_required
def submit_correction(report_id: int):
    user = get_current_user()
    data = request.get_json(silent=True) or {}
    correction_text = str(data.get("correction_text", "")).strip()
    if len(correction_text) < 10:
        return jsonify({"error": "Please provide clear factual correction details (at least 10 characters)."}), 400
    if screen_text_for_pii_and_risk(correction_text)["has_pii"]:
        return jsonify({"error": "Please remove phone numbers, email addresses, or ID numbers from your correction before submitting."}), 400

    conn = get_db()
    try:
        rep = conn.execute("SELECT id, complaint_code FROM reports WHERE id = ? AND is_hidden = 0", (report_id,)).fetchone()
        if not rep:
            return jsonify({"error": "Complaint not found."}), 404
        now = utc_now_iso()
        cur = conn.execute(
            """
            INSERT INTO complaint_corrections (report_id, submitted_by_id, correction_text, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            """,
            (report_id, user["id"], correction_text[:1000], now),
        )
        log_audit_event(
            conn,
            user["id"],
            user["public_handle"] if "public_handle" in user.keys() and user["public_handle"] else "citizen",
            "correction_submitted",
            "report",
            report_id,
            f"{rep['complaint_code']}: correction request submitted",
        )
        conn.commit()
        return jsonify({
            "message": "Correction request submitted for moderator verification.",
            "correction_id": cur.lastrowid,
        }), 201
    finally:
        conn.close()


@api_bp.route("/admin/moderation", methods=["GET"])
@admin_required
def admin_moderation_queue():
    conn = get_db()
    try:
        flags = conn.execute(
            """
            SELECT f.id, f.report_id, f.flag_type, f.reason, f.status, f.admin_notes,
                   f.created_at, f.reviewed_at, r.complaint_code, r.title, r.is_hidden, r.verification_status
            FROM complaint_flags f
            JOIN reports r ON r.id = f.report_id
            ORDER BY CASE WHEN f.status = 'open' THEN 0 ELSE 1 END, f.created_at DESC
            LIMIT 100
            """
        ).fetchall()
        corrections = conn.execute(
            """
            SELECT c.id, c.report_id, c.correction_text, c.status, c.admin_notes,
                   c.created_at, c.reviewed_at, r.complaint_code, r.title, r.verification_status
            FROM complaint_corrections c
            JOIN reports r ON r.id = c.report_id
            ORDER BY CASE WHEN c.status = 'pending' THEN 0 ELSE 1 END, c.created_at DESC
            LIMIT 100
            """
        ).fetchall()
        flagged_risk_reports = conn.execute(
            """
            SELECT id, complaint_code, title, location, status, verification_status, content_flags, is_hidden, created_at
            FROM reports
            WHERE content_flags IS NOT NULL AND content_flags != '[]' AND content_flags != ''
            ORDER BY created_at DESC
            LIMIT 50
            """
        ).fetchall()
        return jsonify({
            "flags": [dict(f) for f in flags],
            "corrections": [dict(c) for c in corrections],
            "risk_reports": [
                {**dict(r), "content_flags": safe_json_loads(r["content_flags"], [])}
                for r in flagged_risk_reports
            ],
        })
    finally:
        conn.close()


@api_bp.route("/admin/flags/<int:flag_id>/review", methods=["POST"])
@admin_required
def admin_review_flag(flag_id: int):
    admin_user = get_current_user()
    data = request.get_json(silent=True) or {}
    decision = str(data.get("status", "reviewed")).strip().lower()
    admin_notes = str(data.get("admin_notes", "")).strip()
    hide_report = bool(data.get("hide_report", False))
    if decision not in {"reviewed", "dismissed", "action_taken"}:
        return jsonify({"error": "Invalid moderation decision."}), 400

    conn = get_db()
    try:
        flag = conn.execute("SELECT * FROM complaint_flags WHERE id = ?", (flag_id,)).fetchone()
        if not flag:
            return jsonify({"error": "Flag not found."}), 404
        now = utc_now_iso()
        conn.execute(
            """
            UPDATE complaint_flags
            SET status = ?, admin_notes = ?, reviewed_at = ?, reviewed_by_id = ?
            WHERE id = ?
            """,
            (decision, admin_notes[:500], now, admin_user["id"], flag_id),
        )
        if hide_report:
            conn.execute(
                "UPDATE reports SET is_hidden = 1, verification_status = 'Rejected', updated_at = ? WHERE id = ?",
                (now, flag["report_id"]),
            )
        log_audit_event(
            conn,
            admin_user["id"],
            f"{admin_user['username']} ({get_user_role(admin_user)})",
            "flag_reviewed",
            "report",
            flag["report_id"],
            f"flag_id={flag_id}; decision={decision}; hide_report={hide_report}",
        )
        conn.commit()
        return jsonify({"message": "Moderation decision recorded.", "status": decision, "report_hidden": hide_report})
    finally:
        conn.close()


@api_bp.route("/admin/corrections/<int:correction_id>/review", methods=["POST"])
@admin_required
def admin_review_correction(correction_id: int):
    admin_user = get_current_user()
    data = request.get_json(silent=True) or {}
    decision = str(data.get("status", "")).strip().lower()
    admin_notes = str(data.get("admin_notes", "")).strip()
    official_response = str(data.get("official_response", "")).strip()
    verification_status = str(data.get("verification_status", "")).strip()
    if decision not in {"approved", "rejected"}:
        return jsonify({"error": "Decision must be 'approved' or 'rejected'."}), 400
    if verification_status and verification_status not in PUBLIC_VERIFICATION_STATUSES:
        return jsonify({"error": "Invalid verification status."}), 400

    conn = get_db()
    try:
        corr = conn.execute("SELECT * FROM complaint_corrections WHERE id = ?", (correction_id,)).fetchone()
        if not corr:
            return jsonify({"error": "Correction request not found."}), 404
        now = utc_now_iso()
        conn.execute(
            """
            UPDATE complaint_corrections
            SET status = ?, admin_notes = ?, reviewed_at = ?, reviewed_by_id = ?
            WHERE id = ?
            """,
            (decision, admin_notes[:500], now, admin_user["id"], correction_id),
        )
        if decision == "approved":
            ver_status = verification_status or "Disputed / Needs Correction"
            if official_response:
                conn.execute(
                    "UPDATE reports SET verification_status = ?, official_response = ?, updated_at = ? WHERE id = ?",
                    (ver_status, official_response[:1000], now, corr["report_id"]),
                )
            else:
                conn.execute(
                    "UPDATE reports SET verification_status = ?, updated_at = ? WHERE id = ?",
                    (ver_status, now, corr["report_id"]),
                )
        log_audit_event(
            conn,
            admin_user["id"],
            f"{admin_user['username']} ({get_user_role(admin_user)})",
            "correction_reviewed",
            "report",
            corr["report_id"],
            f"correction_id={correction_id}; decision={decision}",
        )
        conn.commit()
        return jsonify({"message": f"Correction {decision}.", "status": decision})
    finally:
        conn.close()
