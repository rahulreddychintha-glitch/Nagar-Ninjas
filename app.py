from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import RequestEntityTooLarge

from backend.authentication.auth import get_csrf_token, validate_csrf
from backend.routes.api import api_bp
from backend.routes.pages import pages_bp
from backend.services.email_queue import start_email_queue_worker
from config import Config, STATIC_DIR, TEMPLATES_DIR
from database.database import init_db
from database.seed import seed_demo_data


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=str(TEMPLATES_DIR),
        static_folder=str(STATIC_DIR),
        static_url_path="/static",
    )
    app.config.from_object(Config)

    # Initialise schema and idempotent demo data on startup
    init_db()
    seed_demo_data()

    # Start background email queue worker (avoid duplicate thread in Werkzeug reloader parent)
    import os
    if not app.config.get("TESTING") and (not Config.DEBUG or os.environ.get("WERKZEUG_RUN_MAIN") == "true"):
        start_email_queue_worker()

    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp)

    @app.context_processor
    def inject_security_context():
        return {
            "csrf_token": get_csrf_token(),
            # Only public values are exposed to templates — never service role / admin keys
            "supabase_url": Config.SUPABASE_URL,
            "supabase_anon_key": Config.SUPABASE_ANON_KEY,
            "supabase_configured": bool(Config.SUPABASE_URL and Config.SUPABASE_ANON_KEY),
            "firebase_config": {
                "apiKey": Config.FIREBASE_API_KEY,
                "authDomain": Config.FIREBASE_AUTH_DOMAIN,
                "projectId": Config.FIREBASE_PROJECT_ID,
                "storageBucket": Config.FIREBASE_STORAGE_BUCKET,
                "messagingSenderId": Config.FIREBASE_MESSAGING_SENDER_ID,
                "appId": Config.FIREBASE_APP_ID,
                "measurementId": Config.FIREBASE_MEASUREMENT_ID,
            },
            "firebase_configured": bool(Config.FIREBASE_API_KEY and Config.FIREBASE_PROJECT_ID),
        }

    @app.before_request
    def enforce_csrf():
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.path.startswith("/api/"):
            # Require valid session-bound CSRF token on state-changing API requests
            if not validate_csrf():
                return jsonify({"error": "Invalid or missing CSRF token. Please refresh the page and try again."}), 403

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(self), camera=(), microphone=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://www.gstatic.com https://apis.google.com https://www.googletagmanager.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
            "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; "
            "img-src 'self' data: blob:; "
            "media-src 'self' blob:; "
            "connect-src 'self' https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com https://*.firebaseapp.com https://*.google-analytics.com https://www.gstatic.com; "
            "frame-src 'self' https://*.firebaseapp.com https://accounts.google.com; "
            "object-src 'none'; "
            "frame-ancestors 'self';"
        )
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def handle_too_large(_err):
        return jsonify({"error": "Upload exceeds maximum allowed size (50 MB video / 10 MB per image)."}), 413

    @app.errorhandler(404)
    def handle_404(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Endpoint not found."}), 404
        return render_template("404.html"), 404

    @app.errorhandler(500)
    def handle_500(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "An internal server error occurred."}), 500
        return render_template("404.html", message="Something went wrong on our side."), 500

    return app


app = create_app()

if __name__ == "__main__":
    print("=" * 64)
    print("  NAGAR NINJAS — Civic AI Platform")
    print(f"  Running at: http://{Config.HOST}:{Config.PORT}")
    if Config.SUPABASE_URL and Config.SUPABASE_ANON_KEY:
        print("  Auth provider: Supabase Auth (configured)")
    else:
        print("  Auth provider: Supabase Auth (NOT CONFIGURED — set SUPABASE_URL & SUPABASE_PUBLISHABLE_KEY)")
    print("=" * 64)
    app.run(host=Config.HOST, port=Config.PORT, debug=Config.DEBUG)
