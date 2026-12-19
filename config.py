import os
import secrets
from datetime import timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv(env_path: Path) -> None:
    """Minimal zero-dependency .env loader. Never overrides already-set OS env vars."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            if not key:
                continue
            val = val.strip().strip('"').strip("'")
            os.environ.setdefault(key, val)
    except OSError:
        pass


# Load .env before Config class attributes are evaluated
_load_dotenv(BASE_DIR / ".env")

INSTANCE_DIR = BASE_DIR / "instance"
FRONTEND_DIR = BASE_DIR / "frontend"
TEMPLATES_DIR = FRONTEND_DIR / "templates"
STATIC_DIR = FRONTEND_DIR / "static"
UPLOAD_ROOT = STATIC_DIR / "uploads"
IMAGE_UPLOAD_DIR = UPLOAD_ROOT / "images"
VIDEO_UPLOAD_DIR = UPLOAD_ROOT / "videos"
AVATAR_UPLOAD_DIR = UPLOAD_ROOT / "avatars"

# Ensure runtime directories exist
for _dir in (INSTANCE_DIR, UPLOAD_ROOT, IMAGE_UPLOAD_DIR, VIDEO_UPLOAD_DIR, AVATAR_UPLOAD_DIR):
    _dir.mkdir(parents=True, exist_ok=True)


IS_PRODUCTION = os.environ.get("FLASK_ENV", "development").lower() == "production"
_RAW_SECRET = os.environ.get("SECRET_KEY", "").strip()
if IS_PRODUCTION and len(_RAW_SECRET) < 32:
    raise RuntimeError(
        "SECRET_KEY environment variable must be set to a strong random value (at least 32 characters) in production."
    )


def _get_dev_secret() -> str:
    """Persist a CSPRNG secret locally so Flask auto-reloads don't break active CSRF/session cookies."""
    secret_file = INSTANCE_DIR / ".dev_secret"
    if secret_file.is_file():
        existing = secret_file.read_text(encoding="utf-8").strip()
        if len(existing) >= 32:
            return existing
    generated = secrets.token_hex(32)
    try:
        secret_file.write_text(generated, encoding="utf-8")
    except OSError:
        pass
    return generated


class Config:
    SECRET_KEY = _RAW_SECRET or _get_dev_secret()
    IS_PRODUCTION = IS_PRODUCTION
    # SQLite by default; structured so a future PostgreSQL migration can swap DATABASE_URL
    DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{INSTANCE_DIR / 'nagar_ninjas.db'}")
    SQLITE_PATH = Path(os.environ.get("SQLITE_PATH", str(INSTANCE_DIR / "nagar_ninjas.db")))

    # Session & cookie security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = IS_PRODUCTION
    PERMANENT_SESSION_LIFETIME = timedelta(days=14)

    # Supabase Auth configuration (never commit real secrets; load from environment / .env)
    # Explicit precedence: SUPABASE_URL -> NEXT_PUBLIC_SUPABASE_URL
    SUPABASE_URL = (
        os.environ.get("SUPABASE_URL", "")
        or os.environ.get("NEXT_PUBLIC_SUPABASE_URL", "")
    ).strip().rstrip("/")
    # Explicit precedence: SUPABASE_PUBLISHABLE_KEY -> SUPABASE_ANON_KEY -> NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY
    SUPABASE_ANON_KEY = (
        os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
        or os.environ.get("SUPABASE_ANON_KEY", "")
        or os.environ.get("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "")
    ).strip()
    SUPABASE_PUBLISHABLE_KEY = SUPABASE_ANON_KEY
    # Server-side only — NEVER expose SUPABASE_SERVICE_ROLE_KEY to templates or browser JS
    SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    SUPABASE_REDIRECT_URL = os.environ.get("SUPABASE_REDIRECT_URL", "").strip()

    # Firebase Authentication configuration (public Web SDK values; env-overridable)
    FIREBASE_API_KEY = os.environ.get("FIREBASE_API_KEY", "AIzaSyBLMVwgzl16c7UkyGDeeCBSS1HQ8TjMUkE").strip()
    FIREBASE_AUTH_DOMAIN = os.environ.get("FIREBASE_AUTH_DOMAIN", "nagar-ninjas.firebaseapp.com").strip()
    FIREBASE_PROJECT_ID = os.environ.get("FIREBASE_PROJECT_ID", "nagar-ninjas").strip()
    FIREBASE_STORAGE_BUCKET = os.environ.get("FIREBASE_STORAGE_BUCKET", "nagar-ninjas.firebasestorage.app").strip()
    FIREBASE_MESSAGING_SENDER_ID = os.environ.get("FIREBASE_MESSAGING_SENDER_ID", "680618050692").strip()
    FIREBASE_APP_ID = os.environ.get("FIREBASE_APP_ID", "1:680618050692:web:60a2709738e09ccf31aed1").strip()
    FIREBASE_MEASUREMENT_ID = os.environ.get("FIREBASE_MEASUREMENT_ID", "G-8LH6711S8V").strip()
    # Server-side only — NEVER expose FIREBASE_SERVICE_ACCOUNT_JSON to templates or browser JS
    FIREBASE_SERVICE_ACCOUNT_JSON = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()

    # Roles for RBAC
    ROLES = ("citizen", "moderator", "government_authority", "admin", "super_admin")

    # Rate limiting (requests per window; env-overridable to match email provider quota)
    LOGIN_RATE_LIMIT = int(os.environ.get("LOGIN_RATE_LIMIT", "8"))
    LOGIN_RATE_WINDOW_SECONDS = int(os.environ.get("LOGIN_RATE_WINDOW_SECONDS", "300"))
    SIGNUP_RATE_LIMIT = int(os.environ.get("SIGNUP_RATE_LIMIT", "20"))
    SIGNUP_RATE_WINDOW_SECONDS = int(os.environ.get("SIGNUP_RATE_WINDOW_SECONDS", "600"))
    FORGOT_PASSWORD_RATE_LIMIT = int(os.environ.get("FORGOT_PASSWORD_RATE_LIMIT", "5"))
    FORGOT_PASSWORD_RATE_WINDOW_SECONDS = int(os.environ.get("FORGOT_PASSWORD_RATE_WINDOW_SECONDS", "600"))

    # Verification email cooldown & background email queue settings
    # Default 60s aligns with Supabase Auth's default 1 email / 60s per-address limit.
    # When custom SMTP is configured in Supabase Dashboard, set EMAIL_RESEND_COOLDOWN_SECONDS=30-60.
    EMAIL_RESEND_COOLDOWN_SECONDS = int(os.environ.get("EMAIL_RESEND_COOLDOWN_SECONDS", "60"))
    EMAIL_PROVIDER_MAX_RETRY_AFTER = int(os.environ.get("EMAIL_PROVIDER_MAX_RETRY_AFTER", "3600"))
    EMAIL_QUEUE_ENABLED = os.environ.get("EMAIL_QUEUE_ENABLED", "1") == "1"
    EMAIL_QUEUE_MAX_ATTEMPTS = int(os.environ.get("EMAIL_QUEUE_MAX_ATTEMPTS", "4"))
    EMAIL_QUEUE_BASE_BACKOFF_SECONDS = int(os.environ.get("EMAIL_QUEUE_BASE_BACKOFF_SECONDS", "30"))
    EMAIL_QUEUE_POLL_INTERVAL_SECONDS = float(os.environ.get("EMAIL_QUEUE_POLL_INTERVAL_SECONDS", "5.0"))
    SIGNUP_IDEMPOTENCY_TTL_SECONDS = int(os.environ.get("SIGNUP_IDEMPOTENCY_TTL_SECONDS", "120"))

    # Upload limits (total request limit 60 MB for video evidence)
    MAX_CONTENT_LENGTH = 60 * 1024 * 1024
    MAX_IMAGE_BYTES = 10 * 1024 * 1024
    MAX_VIDEO_BYTES = 50 * 1024 * 1024
    MAX_IMAGES_PER_REPORT = 5

    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
    ALLOWED_VIDEO_EXTENSIONS = {"mp4", "webm", "mov"}

    CATEGORIES = [
        "Roads",
        "Water",
        "Electricity",
        "Drainage",
        "Sanitation",
        "Public Infrastructure",
        "Other",
    ]

    STATUSES = [
        "Pending",
        "Under Review",
        "Assigned",
        "Work in Progress",
        "Resolved",
        "Rejected",
    ]

    DEPARTMENTS = [
        "Roads & Engineering Department",
        "Water Supply & Pipeline Wing",
        "Electrical & Street Lighting Wing",
        "Drainage & Sewerage Department",
        "Sanitation & Solid Waste Management",
        "Public Infrastructure & Parks",
        "General Municipal Grievance Cell",
    ]

    DEBUG = False if IS_PRODUCTION else (os.environ.get("FLASK_DEBUG", "1") == "1")
    HOST = os.environ.get("HOST", "127.0.0.1")
    PORT = int(os.environ.get("PORT", "5000"))
