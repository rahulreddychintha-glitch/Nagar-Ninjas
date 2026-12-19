"""Server-side Supabase Auth client using Python standard library (zero extra deps).

Uses Supabase GoTrue REST API (/auth/v1/*) so Flask keeps authenticated sessions
in HttpOnly, SameSite=Lax, Secure (production) cookies without trusting unverified
frontend user objects or exposing SUPABASE_SERVICE_ROLE_KEY to the browser.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Any

from config import Config

logger = logging.getLogger(__name__)


def _parse_retry_after(header_value: str | None) -> int | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) into positive seconds."""
    if not header_value:
        return None
    raw = str(header_value).strip()
    if not raw:
        return None
    if raw.isdigit():
        secs = int(raw)
        return max(1, min(secs, Config.EMAIL_PROVIDER_MAX_RETRY_AFTER))
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        secs = int((dt - datetime.now(timezone.utc)).total_seconds())
        return max(1, min(secs, Config.EMAIL_PROVIDER_MAX_RETRY_AFTER))
    except (TypeError, ValueError):
        return None


class SupabaseAuthError(Exception):
    def __init__(
        self,
        message: str,
        status_code: int = 400,
        code: str = "",
        retry_after: int | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.retry_after = retry_after


def is_configured() -> bool:
    return bool(Config.SUPABASE_URL and Config.SUPABASE_ANON_KEY)


def _require_configured() -> None:
    if not is_configured():
        raise SupabaseAuthError(
            "Supabase Auth is not configured on this server. Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY (or SUPABASE_ANON_KEY) in your .env file.",
            status_code=503,
            code="supabase_not_configured",
        )


def _request(
    path: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    bearer_token: str | None = None,
    use_service_role: bool = False,
) -> dict[str, Any]:
    _require_configured()
    api_key = Config.SUPABASE_SERVICE_ROLE_KEY if use_service_role else Config.SUPABASE_ANON_KEY
    if use_service_role and not api_key:
        raise SupabaseAuthError(
            "SUPABASE_SERVICE_ROLE_KEY is required on the server for this administrative operation.",
            status_code=503,
            code="service_role_missing",
        )

    url = f"{Config.SUPABASE_URL}{path}"
    headers = {
        "apikey": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    elif use_service_role:
        headers["Authorization"] = f"Bearer {api_key}"

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8") or "{}"
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8") if exc.fp else "{}"
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        msg = (
            body.get("msg")
            or body.get("error_description")
            or body.get("message")
            or body.get("error")
            or f"Authentication request failed ({exc.code})."
        )
        code = str(body.get("error_code") or body.get("code") or "")
        retry_after = _parse_retry_after(exc.headers.get("Retry-After") if exc.headers else None)
        raise SupabaseAuthError(
            str(msg),
            status_code=exc.code,
            code=code,
            retry_after=retry_after,
        ) from exc
    except urllib.error.URLError as exc:
        raise SupabaseAuthError(
            "Unable to reach Supabase authentication service. Please check SUPABASE_URL and network access.",
            status_code=503,
            code="supabase_unreachable",
        ) from exc
    except TimeoutError as exc:
        raise SupabaseAuthError(
            "Supabase authentication service timed out. Please try again.",
            status_code=504,
            code="supabase_timeout",
        ) from exc


def sign_up(email: str, password: str, metadata: dict[str, Any], email_redirect_to: str = "") -> dict[str, Any]:
    body: dict[str, Any] = {
        "email": email,
        "password": password,
        "data": metadata,
    }
    path = "/auth/v1/signup"
    if email_redirect_to:
        from urllib.parse import quote
        path = f"{path}?redirect_to={quote(email_redirect_to, safe='')}"
    return _request(path, method="POST", payload=body)


def sign_in_with_password(email: str, password: str) -> dict[str, Any]:
    return _request(
        "/auth/v1/token?grant_type=password",
        method="POST",
        payload={"email": email, "password": password},
    )


def get_user(access_token: str) -> dict[str, Any]:
    return _request("/auth/v1/user", method="GET", bearer_token=access_token)


def refresh_session(refresh_token: str) -> dict[str, Any]:
    return _request(
        "/auth/v1/token?grant_type=refresh_token",
        method="POST",
        payload={"refresh_token": refresh_token},
    )


def resend_signup_confirmation(email: str, email_redirect_to: str = "") -> dict[str, Any]:
    """Request Supabase Auth to resend a signup verification email (/auth/v1/resend)."""
    path = "/auth/v1/resend"
    if email_redirect_to:
        from urllib.parse import quote
        path = f"{path}?redirect_to={quote(email_redirect_to, safe='')}"
    return _request(path, method="POST", payload={"type": "signup", "email": email})


def send_password_recovery(email: str, redirect_to: str = "") -> dict[str, Any]:
    path = "/auth/v1/recover"
    if redirect_to:
        from urllib.parse import quote
        path = f"{path}?redirect_to={quote(redirect_to, safe='')}"
    return _request(path, method="POST", payload={"email": email})


def update_password(access_token: str, new_password: str) -> dict[str, Any]:
    return _request(
        "/auth/v1/user",
        method="PUT",
        payload={"password": new_password},
        bearer_token=access_token,
    )


def sign_out(access_token: str) -> None:
    if not access_token or not is_configured():
        return
    try:
        _request("/auth/v1/logout", method="POST", bearer_token=access_token)
    except SupabaseAuthError:
        pass


def admin_delete_user(supabase_uid: str) -> None:
    """Server-side only: deletes a user in Supabase Auth using SUPABASE_SERVICE_ROLE_KEY."""
    _request(f"/auth/v1/admin/users/{supabase_uid}", method="DELETE", use_service_role=True)
