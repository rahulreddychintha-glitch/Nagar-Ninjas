import json
import re
from flask import Blueprint, current_app, jsonify, request, session

from ai_engine.analysis import analyze_report, build_analytics_summary
from backend.authentication import supabase_auth
from backend.authentication.auth import (
    admin_required,
    check_rate_limit,
    create_server_session,
    get_csrf_token,
    get_current_user,
    get_server_session,
    get_user_role,
    is_staff_user,
    login_required,
    public_user_dict,
    reset_rate_limit,
    revoke_server_session,
    sync_supabase_profile,
    validate_password_strength,
)
from backend.services.notifications import create_notification
from backend.services.uploads import save_image_upload, save_video_upload
from config import AVATAR_UPLOAD_DIR, Config
from database.database import generate_complaint_code, get_db, log_audit_event, safe_json_loads, utc_now_iso

api_bp = Blueprint("api", __name__, url_prefix="/api")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[+]?[0-9\s\-]{7,18}$")
MAX_USERNAME_LENGTH = 50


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
    is_anonymous = bool(row["is_anonymous"]) if "is_anonymous" in keys else False
    is_owner = row["user_id"] == current_user_id
    can_see_identity = (not is_anonymous) or is_owner or viewer_is_staff or include_internal
    can_see_exact_location = is_owner or viewer_is_staff or include_internal

    if can_see_identity:
        author_priv = safe_json_loads(row["user_privacy_prefs"], {}) if "user_privacy_prefs" in keys else {}
        author_loc = row["user_location"] if (author_priv.get("show_location", True) or is_owner or viewer_is_staff) else "Location hidden"
        author_obj = {
            "id": row["user_id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "profile_picture": row["profile_picture"],
            "location": author_loc,
            "account_type": row["account_type"],
            "is_verified_demo": bool(row["is_verified_demo"]),
        }
    else:
        author_obj = {
            "id": None,
            "username": "anonymous_citizen",
            "full_name": "Anonymous Citizen",
            "profile_picture": "",
            "location": "Protected",
            "account_type": "citizen",
            "is_verified_demo": False,
        }

    ai_override_band = (row["ai_override_band"] or "") if "ai_override_band" in keys else ""
    ai_override_reason = (row["ai_override_reason"] or "") if "ai_override_reason" in keys else ""

    data = {
        "id": rep_id,
        "complaint_code": row["complaint_code"],
        "user_id": row["user_id"] if can_see_identity else None,
        "is_anonymous": is_anonymous,
        "is_owner": is_owner,
        "author": author_obj,
        "title": row["title"],
        "description": row["description"],
        "category": row["category"],
        "image_paths": safe_json_loads(row["image_paths"], []),
        "video_path": row["video_path"] or "",
        "location": row["location"],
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
        "assigned_department": row["assigned_department"] or "",
        "resolution_info": row["resolution_info"] or "",
        "is_demo": bool(row["is_demo"]),
        "is_hidden": bool(row["is_hidden"]),
        "likes_count": likes_count,
        "comments_count": comments_count,
        "liked": liked,
        "saved": saved,
        "following_author": following if can_see_identity else False,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_internal:
        data["internal_notes"] = row["internal_notes"] or ""
    return data


_BASE_REPORT_SELECT = """
    SELECT r.*, u.username, u.full_name, u.profile_picture,
           u.location AS user_location, u.account_type, u.is_verified_demo,
           u.privacy_prefs AS user_privacy_prefs
    FROM reports r
    JOIN users u ON u.id = r.user_id
"""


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


@api_bp.route("/auth/signup", methods=["POST"])
def auth_signup():
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "local").split(",")[0].strip()
    allowed, retry_after = check_rate_limit(f"signup:{ip}", Config.SIGNUP_RATE_LIMIT, Config.SIGNUP_RATE_WINDOW_SECONDS)
    if not allowed:
        resp = jsonify({"error": f"Too many registration attempts. Please try again in {retry_after} seconds."})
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

    conn = get_db()
    try:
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

        redirect_url = Config.SUPABASE_REDIRECT_URL or f"{request.host_url.rstrip('/')}/login"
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
        except supabase_auth.SupabaseAuthError as exc:
            raw_msg = exc.message.lower()
            err_code = exc.code.lower()
            current_app.logger.warning(
                "Supabase signup error: status=%s code=%s message=%s",
                exc.status_code,
                exc.code or "none",
                exc.message[:200],
            )
            if "already registered" in raw_msg or "already exists" in raw_msg or "user_already_exists" in err_code:
                return jsonify({"error": "This email address is already registered."}), 409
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
            if exc.status_code == 429 or "rate limit" in raw_msg or "over_email_send_rate_limit" in err_code:
                resp = jsonify({
                    "error": "Email sending is temporarily limited. Please wait a few minutes before trying again — do not submit repeatedly.",
                    "code": "over_email_send_rate_limit",
                    "retry_after": 60,
                })
                resp.headers["Retry-After"] = "60"
                return resp, 429
            if "invalid" in raw_msg and "email" in raw_msg:
                return jsonify({"error": "Please enter a valid email address."}), 400
            if "password" in raw_msg:
                return jsonify({"error": "Password must contain at least 6 characters."}), 400
            if exc.status_code == 503 or err_code in {"supabase_not_configured", "supabase_unreachable"}:
                return jsonify({"error": "Authentication service is temporarily unavailable."}), 503
            return jsonify({"error": exc.message or "Unable to complete registration. Please try again."}), exc.status_code if 400 <= exc.status_code < 600 else 400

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
            return jsonify({
                "message": "Account created successfully.",
                "requires_verification": False,
                "csrf_token": csrf_token,
                "user": public_user_dict(user, include_email=True),
            }), 201

        # Email confirmation enabled in Supabase (recommended production flow)
        return jsonify({
            "message": "Registration successful. Please verify your email.",
            "requires_verification": True,
        }), 201
    finally:
        conn.close()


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

    redirect_to = f"{request.host_url.rstrip('/')}/reset-password"
    try:
        supabase_auth.send_password_recovery(email=email, redirect_to=redirect_to)
    except supabase_auth.SupabaseAuthError as exc:
        if exc.status_code == 503:
            return jsonify({"error": exc.message}), 503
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
# Feed, Reports, Create, Detail
# ---------------------------------------------------------------------------
@api_bp.route("/reports", methods=["GET"])
@login_required
def list_reports():
    user = get_current_user()
    sort = request.args.get("sort", "latest").lower()
    category = request.args.get("category", "").strip()
    location = request.args.get("location", "").strip()
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    band = request.args.get("band", "").strip()
    has_video = request.args.get("has_video", "").lower() in {"1", "true", "yes"}
    limit = min(max(int(request.args.get("limit", 40) or 40), 1), 100)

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
        where.append("lower(r.location) LIKE ?")
        params.append(f"%{location.lower()}%")
    if has_video:
        where.append("r.video_path != ''")
    if q:
        like_q = f"%{q.lower()}%"
        where.append(
            "(lower(r.title) LIKE ? OR lower(r.description) LIKE ? OR lower(r.location) LIKE ? "
            "OR lower(r.category) LIKE ? OR lower(r.complaint_code) LIKE ? OR lower(u.username) LIKE ?)"
        )
        params.extend([like_q, like_q, like_q, like_q, like_q, like_q])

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

    sql = f"{_BASE_REPORT_SELECT} WHERE {' AND '.join(where)} ORDER BY {order_sql} LIMIT ?"
    params.append(limit)

    conn = get_db()
    try:
        rows = conn.execute(sql, params).fetchall()
        staff = is_staff_user(user)
        reports = [_serialize_report(conn, r, user["id"], viewer_is_staff=staff) for r in rows]
        return jsonify({"reports": reports, "count": len(reports)})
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
    location = str(form.get("location", "")).strip()
    address = str(form.get("address", "")).strip()
    additional_info = str(form.get("additional_info", "")).strip()
    people_affected = str(form.get("people_affected", "dozens")).strip()
    safety_risk = str(form.get("safety_risk", "")).lower() in {"1", "true", "yes", "on"}
    is_anonymous = str(form.get("is_anonymous", "")).lower() in {"1", "true", "yes", "on"}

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
        cur = conn.execute(
            """
            INSERT INTO reports (
                complaint_code, user_id, title, description, category,
                image_paths, video_path, location, address, additional_info,
                latitude, longitude, duration_days, people_affected, safety_risk,
                ai_priority_score, ai_priority_band, ai_analysis, duplicate_count,
                status, is_anonymous, is_demo, is_hidden, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, 0, 0, ?, ?)
            """,
            (
                complaint_code, user["id"], title, description, category,
                json.dumps(image_paths), video_path, location, address, additional_info,
                lat, lng, duration_days, people_affected, 1 if safety_risk else 0,
                ai_result["priority_score"], ai_result["priority_band"],
                json.dumps(ai_result), ai_result["duplicate_count"], 1 if is_anonymous else 0, now, now,
            ),
        )
        rep_id = cur.lastrowid

        display_actor = "Anonymous Citizen" if is_anonymous else user["full_name"]
        # Immutable timeline steps
        conn.execute(
            """
            INSERT INTO complaint_history (report_id, previous_status, new_status, updated_by_id, updated_by_name, department, remarks, created_at)
            VALUES (?, NULL, 'Pending', ?, ?, '', 'Complaint submitted by citizen and logged in Nagar Ninjas.', ?)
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
            SELECT c.*, u.username, u.full_name, u.profile_picture, u.account_type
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
                "user_id": c["user_id"],
                "username": c["username"],
                "full_name": c["full_name"],
                "profile_picture": c["profile_picture"],
                "account_type": c["account_type"],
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
        target = conn.execute("SELECT * FROM users WHERE lower(username) = ?", (username.lower(),)).fetchone()
        if not target:
            return jsonify({"error": "User not found."}), 404
        is_self = target["id"] == viewer["id"]

        total_reports = conn.execute(
            "SELECT COUNT(*) FROM reports WHERE user_id = ? AND is_hidden = 0", (target["id"],)
        ).fetchone()[0]
        resolved_reports = conn.execute(
            "SELECT COUNT(*) FROM reports WHERE user_id = ? AND status = 'Resolved' AND is_hidden = 0", (target["id"],)
        ).fetchone()[0]
        pending_reports = conn.execute(
            "SELECT COUNT(*) FROM reports WHERE user_id = ? AND status IN ('Pending', 'Under Review', 'Assigned', 'Work in Progress') AND is_hidden = 0",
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
    location = str(data.get("location", user["location"])).strip()
    bio = str(data.get("bio", user["bio"])).strip()

    if len(full_name) < 2:
        return jsonify({"error": "Full name must be at least 2 characters."}), 400
    if len(location) < 2:
        return jsonify({"error": "Location must be at least 2 characters."}), 400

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
            SET full_name = ?, location = ?, bio = ?, profile_picture = ?,
                notification_prefs = ?, privacy_prefs = ?
            WHERE id = ?
            """,
            (full_name, location, bio[:240], avatar_path, notif_prefs, priv_prefs, user["id"]),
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
    remarks = str(data.get("remarks", "")).strip()
    toggle_hidden = data.get("is_hidden")
    ai_override_band = str(data.get("ai_override_band", "")).strip()
    ai_override_reason = str(data.get("ai_override_reason", "")).strip()

    if new_status not in Config.STATUSES:
        return jsonify({"error": "Invalid status value."}), 400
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
        hidden_val = rep["is_hidden"] if toggle_hidden is None else (1 if toggle_hidden else 0)
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE reports
            SET status = ?, assigned_department = ?, internal_notes = ?,
                resolution_info = ?, is_hidden = ?,
                ai_override_band = ?, ai_override_reason = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_status, department, internal_notes, resolution_info, hidden_val, ai_override_band, ai_override_reason, now, report_id),
        )
        log_audit_event(
            conn,
            admin_user["id"],
            f"{admin_user['username']} ({get_user_role(admin_user)})",
            "report_updated",
            "report",
            report_id,
            f"{rep['complaint_code']}: {prev_status} -> {new_status}; dept={department or 'unassigned'}; hidden={hidden_val}; override={ai_override_band or 'none'}",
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
