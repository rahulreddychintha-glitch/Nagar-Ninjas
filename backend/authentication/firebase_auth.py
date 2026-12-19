"""Server-side Firebase ID token verification for Nagar Ninjas.

Verification strategy (secure in both modes; zero private key required on free tier):
1. If FIREBASE_SERVICE_ACCOUNT_JSON (inline JSON string or file path) or
   GOOGLE_APPLICATION_CREDENTIALS is set, initializes the official Firebase Admin SDK
   and verifies tokens via firebase_admin.auth.verify_id_token().
2. Otherwise, verifies the JWT signature and claims (iss, aud, exp, iat, sub) against
   Google's official Firebase public x509 certificates via google.oauth2.id_token.

Never logs raw ID tokens or service account credentials.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

from config import Config

logger = logging.getLogger(__name__)

_INIT_LOCK = threading.Lock()
_ADMIN_APP = None
_ADMIN_INIT_ATTEMPTED = False


class FirebaseAuthError(Exception):
    def __init__(self, message: str, status_code: int = 401, code: str = "invalid_token"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def _load_service_account_dict() -> dict[str, Any] | None:
    raw = (Config.FIREBASE_SERVICE_ACCOUNT_JSON or "").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        return json.loads(raw)
    if os.path.isfile(raw):
        with open(raw, "r", encoding="utf-8") as fh:
            return json.load(fh)
    raise ValueError("FIREBASE_SERVICE_ACCOUNT_JSON must be a valid JSON string or readable file path.")


def has_service_account() -> bool:
    return bool(
        (Config.FIREBASE_SERVICE_ACCOUNT_JSON or "").strip()
        or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    )


def _get_admin_app():
    """Lazily initialize Firebase Admin SDK if credentials are configured."""
    global _ADMIN_APP, _ADMIN_INIT_ATTEMPTED
    if _ADMIN_APP is not None:
        return _ADMIN_APP
    if _ADMIN_INIT_ATTEMPTED:
        return None

    with _INIT_LOCK:
        if _ADMIN_APP is not None:
            return _ADMIN_APP
        if _ADMIN_INIT_ATTEMPTED:
            return None
        _ADMIN_INIT_ATTEMPTED = True

        if not has_service_account():
            return None

        try:
            import firebase_admin
            from firebase_admin import credentials
        except ImportError:
            logger.warning("firebase_auth.admin_sdk_missing; falling back to public-cert verification")
            return None

        try:
            if firebase_admin._apps:
                _ADMIN_APP = firebase_admin.get_app()
                return _ADMIN_APP

            sa_dict = _load_service_account_dict()
            options = {"projectId": Config.FIREBASE_PROJECT_ID} if Config.FIREBASE_PROJECT_ID else None
            if sa_dict is not None:
                cred = credentials.Certificate(sa_dict)
                _ADMIN_APP = firebase_admin.initialize_app(cred, options=options)
            else:
                _ADMIN_APP = firebase_admin.initialize_app(options=options)
            logger.info("firebase_auth.admin_sdk_initialized project=%s", Config.FIREBASE_PROJECT_ID)
            return _ADMIN_APP
        except Exception as exc:
            # Never log credential contents
            logger.error("firebase_auth.admin_sdk_init_failed error_type=%s", type(exc).__name__)
            return None


def verify_id_token(id_token: str) -> dict[str, Any]:
    """Verify a Firebase ID token and return its decoded claims dict.

    Returned dict always includes `uid` (mapped from `uid` or `sub`) and `email`.
    Raises FirebaseAuthError on missing, malformed, invalid, or expired tokens.
    """
    token = (id_token or "").strip()
    if not token:
        raise FirebaseAuthError("Authentication token is missing.", status_code=401, code="missing_token")
    if token.count(".") != 2:
        raise FirebaseAuthError("Invalid authentication token format.", status_code=401, code="invalid_token")

    project_id = (Config.FIREBASE_PROJECT_ID or "").strip()
    if not project_id:
        raise FirebaseAuthError(
            "Firebase project is not configured on the server.",
            status_code=503,
            code="firebase_not_configured",
        )

    # Mode 1: Firebase Admin SDK (when service account credentials are provided)
    admin_app = _get_admin_app()
    if admin_app is not None:
        try:
            from firebase_admin import auth as fb_admin_auth
            decoded = fb_admin_auth.verify_id_token(token, app=admin_app, check_revoked=False)
            uid = decoded.get("uid") or decoded.get("sub")
            if not uid:
                raise FirebaseAuthError("Verified token is missing user identifier.", status_code=401, code="invalid_token")
            decoded["uid"] = uid
            return decoded
        except FirebaseAuthError:
            raise
        except Exception as exc:
            name = type(exc).__name__.lower()
            if "expired" in name:
                raise FirebaseAuthError("Your session has expired. Please sign in again.", status_code=401, code="expired_token") from exc
            if "revoked" in name:
                raise FirebaseAuthError("Your session has been revoked. Please sign in again.", status_code=401, code="revoked_token") from exc
            logger.warning("firebase_auth.verify_failed mode=admin error_type=%s", type(exc).__name__)
            raise FirebaseAuthError("Invalid or expired authentication token.", status_code=401, code="invalid_token") from exc

    # Mode 2: Google public-cert verification (zero service-account key required)
    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token
    except ImportError as exc:
        logger.error("firebase_auth.google_auth_missing")
        raise FirebaseAuthError(
            "Firebase token verification dependencies are not installed on the server.",
            status_code=503,
            code="firebase_deps_missing",
        ) from exc

    try:
        req_adapter = google_requests.Request()
        decoded = google_id_token.verify_firebase_token(token, req_adapter, audience=project_id)
    except ValueError as exc:
        msg = str(exc).lower()
        logger.warning("firebase_auth.verify_failed mode=public_cert reason=%s", msg[:120])
        if "expired" in msg:
            raise FirebaseAuthError("Your session has expired. Please sign in again.", status_code=401, code="expired_token") from exc
        raise FirebaseAuthError("Invalid or expired authentication token.", status_code=401, code="invalid_token") from exc
    except Exception as exc:
        logger.error("firebase_auth.verify_error mode=public_cert error_type=%s", type(exc).__name__)
        raise FirebaseAuthError(
            "Unable to verify authentication token right now. Please try again.",
            status_code=503,
            code="verification_unavailable",
        ) from exc

    if not decoded:
        raise FirebaseAuthError("Invalid authentication token.", status_code=401, code="invalid_token")

    uid = decoded.get("user_id") or decoded.get("uid") or decoded.get("sub")
    if not uid:
        raise FirebaseAuthError("Verified token is missing user identifier.", status_code=401, code="invalid_token")
    decoded["uid"] = uid
    return decoded
