from flask import Blueprint, redirect, render_template, session, url_for

from backend.authentication.auth import admin_required, get_current_user, login_required, public_user_dict
from config import Config

pages_bp = Blueprint("pages", __name__)


def _page_ctx(active_nav: str = "", **extra):
    user = get_current_user()
    ctx = {
        "active_nav": active_nav,
        "current_user": public_user_dict(user, include_email=True) if user else None,
        "categories": Config.CATEGORIES,
        "statuses": Config.STATUSES,
        "departments": Config.DEPARTMENTS,
    }
    ctx.update(extra)
    return ctx


@pages_bp.route("/")
def index():
    if session.get("user_id"):
        return redirect(url_for("pages.home_page"))
    return render_template("index.html")


@pages_bp.route("/login")
def login_page():
    if session.get("user_id"):
        return redirect(url_for("pages.home_page"))
    return render_template("login.html")


@pages_bp.route("/signup")
def signup_page():
    if session.get("user_id"):
        return redirect(url_for("pages.home_page"))
    return render_template("signup.html")


@pages_bp.route("/forgot-password")
def forgot_password_page():
    return render_template("forgot_password.html")


@pages_bp.route("/reset-password")
def reset_password_page():
    return render_template("reset_password.html")


@pages_bp.route("/finish-sign-in")
@pages_bp.route("/finishSignIn.html")
def finish_sign_in_page():
    return render_template("finish_sign_in.html")


@pages_bp.route("/home")
@login_required
def home_page():
    return render_template("home.html", **_page_ctx("home"))


@pages_bp.route("/reels")
@login_required
def reels_page():
    return render_template("reels.html", **_page_ctx("reels"))


@pages_bp.route("/explore")
@login_required
def explore_page():
    return render_template("explore.html", **_page_ctx("explore"))


@pages_bp.route("/create")
@login_required
def create_report_page():
    return render_template("create_report.html", **_page_ctx("create"))


@pages_bp.route("/messages")
@login_required
def messages_page():
    return render_template("messages.html", **_page_ctx("messages"))


@pages_bp.route("/notifications")
@login_required
def notifications_page():
    return render_template("notifications.html", **_page_ctx("notifications"))


@pages_bp.route("/profile")
@login_required
def profile_page():
    user = get_current_user()
    return render_template("profile.html", **_page_ctx("profile", target_username=user["username"]))


@pages_bp.route("/profile/<username>")
@login_required
def user_profile_page(username: str):
    return render_template("profile.html", **_page_ctx("profile", target_username=username))


@pages_bp.route("/settings")
@login_required
def settings_page():
    return render_template("settings.html", **_page_ctx("settings"))


@pages_bp.route("/reports/<int:report_id>")
@login_required
def report_detail_page(report_id: int):
    return render_template("report_detail.html", **_page_ctx("home", report_id=report_id))


@pages_bp.route("/admin")
@admin_required
def admin_page():
    return render_template("admin.html", **_page_ctx("admin"))
