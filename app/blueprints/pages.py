"""Page routes: home, about, register/login/logout, admin panel."""

import json

from xml.sax.saxutils import escape as xml_escape

from flask import (
    Blueprint, Response, current_app, redirect, render_template,
    request, session, url_for,
)

from app.launch import PUBLIC_PAGES, site_base

from app.constants import APP_VERSION
from app.security import (
    csrf_protect, current_user_id, end_user_session, login_required_page,
    predict_rate_limit, rate_limit, require_admin, start_user_session,
)
from app.services import admin as admin_service
from app.services import auth, history, live_check
from app.services.prediction import predict_news

pages_bp = Blueprint("pages", __name__)


def _security_logger():
    return current_app.extensions["security_logger"]


def _db_target() -> str:
    return (current_app.config.get("DATABASE_URL")
            or current_app.config["DATABASE_PATH"])


def _honeypot_filled() -> bool:
    """Spam trap: the hidden field is invisible to people, so a
    filled value means an automated form submission."""
    return bool(request.form.get("company_website", "").strip())


def _home_context(**extra):
    predictor = current_app.extensions["predictor"]
    context = {
        "info": predictor.model_info(),
        "model_error": predictor.error,
        "version": APP_VERSION,
    }
    context.update(extra)
    return context


@pages_bp.route("/")
def home() -> str:
    return render_template(
        "index.html",
        **_home_context(flash_message=session.pop("flash_message", None)))


@pages_bp.route("/about")
def about() -> str:
    """What the system does, how it works, and its limits."""
    return render_template("about.html", **_home_context())


@pages_bp.route("/register", methods=["GET", "POST"])
@csrf_protect
@rate_limit(limit=10, window_seconds=3600, scope="register")
def register():
    if current_user_id():
        return redirect(url_for("pages.home"))
    error = None
    if request.method == "POST" and _honeypot_filled():
        _security_logger().warning("register honeypot triggered")
        error = "Something went wrong. Please try again."
    elif request.method == "POST":
        # Allowlist: only name/email/password are read from the form.
        # role/is_admin fields in a crafted request are ignored; the
        # ADMIN_EMAILS seed comes from server config, never the form.
        if not request.form.get("consent"):
            error = "Please accept the Privacy Policy and Terms."
            user = None
        else:
            user, error = auth.create_user(
                _db_target(),
                request.form.get("name", ""),
                request.form.get("email", ""),
                request.form.get("password", ""),
                admin_emails=current_app.config.get("ADMIN_EMAILS", ""),
            )
        if user:
            _security_logger().info("register success user_id=%s", user["id"])
            start_user_session(user)
            session["flash_message"] = (
                "Account created. You are logged in; your checks "
                "will now be saved to your history.")
            return redirect(url_for("pages.home"))
        _security_logger().warning("register failed")
    return render_template(
        "register.html", error=error, version=APP_VERSION,
        name=request.form.get("name", ""),
        email=request.form.get("email", ""),
    )


@pages_bp.route("/login", methods=["GET", "POST"])
@csrf_protect
@rate_limit(limit=20, window_seconds=300, scope="login")
def login():
    if current_user_id():
        return redirect(url_for("pages.home"))
    error = None
    if request.method == "POST" and _honeypot_filled():
        _security_logger().warning("login honeypot triggered")
        error = "Something went wrong. Please try again."
    elif request.method == "POST":
        user, error = auth.authenticate(
            _db_target(),
            request.form.get("email", ""),
            request.form.get("password", ""),
            security_logger=_security_logger(),
            admin_emails=current_app.config.get("ADMIN_EMAILS", ""),
        )
        if user:
            remember = request.form.get("remember_me", "").lower() in {
                "on", "true", "1", "yes"}
            start_user_session(user, remember_me=remember)
            next_page = request.args.get("next", "")
            # Only allow local redirect targets (no open redirect).
            if next_page.startswith("/") and not next_page.startswith("//"):
                return redirect(next_page)
            return redirect(url_for("pages.home"))
    return render_template(
        "login.html", error=error, version=APP_VERSION,
        email=request.form.get("email", ""),
    )


@pages_bp.route("/logout", methods=["POST"])
@csrf_protect
def logout():
    user_id = current_user_id()
    end_user_session()
    if user_id:
        _security_logger().info("logout user_id=%s", user_id)
    return redirect(url_for("pages.home"))


@pages_bp.route("/change-password", methods=["GET", "POST"])
@login_required_page
@csrf_protect
@rate_limit(limit=10, window_seconds=300, scope="change-password")
def change_password():
    error = message = None
    if request.method == "POST":
        if (request.form.get("new_password", "")
                != request.form.get("confirm_password", "")):
            error = "The new passwords do not match. Please type them again."
        else:
            error = auth.change_password(
                _db_target(),
                current_user_id(),
                request.form.get("current_password", ""),
                request.form.get("new_password", ""),
            )
        if not error:
            _security_logger().info(
                "password changed user_id=%s", current_user_id())
            message = "Your password has been changed."
    return render_template(
        "change_password.html", error=error, message=message,
        version=APP_VERSION)


@pages_bp.route("/predict", methods=["POST"])
@csrf_protect
@predict_rate_limit
def predict_form() -> str:
    """Same prediction, but returns the page again (works without JS)."""
    predictor = current_app.extensions["predictor"]
    text = request.form.get("text", "")
    result, error = predict_news(
        predictor, text, current_app.config["MAX_TEXT_LENGTH"])
    if result:
        # Automatic live check, guest + login (no extra click).
        live_enabled = bool(
            current_app.config.get("LIVE_CHECK_AUTO", True))
        live_check.attach_live_check(
            result, text.strip(),
            enabled=live_enabled,
            cache_ttl=current_app.config.get(
                "LIVE_CHECK_CACHE_TTL_SECONDS", 600),
            cache_max=current_app.config.get(
                "LIVE_CHECK_CACHE_MAX_ENTRIES", 128),
            person_enabled=live_enabled and bool(
                current_app.config.get("PERSON_CHECK_AUTO", True)),
            factcheck_api_key=current_app.config.get(
                "FACTCHECK_API_KEY", ""))
    if result and current_user_id() is not None:
        history.save_check(
            _db_target(), result, text.strip(),
            source="text", user_id=current_user_id())
        payload = result.get("live_check") or {}
        if payload.get("status") == "ok":
            history.save_live_check(
                _db_target(), result["id"],
                json.dumps({k: payload[k] for k in (
                    "query", "total_sources", "trusted_sources",
                    "fact_checks", "signal", "summary")}),
                user_id=current_user_id())
    return render_template(
        "index.html",
        **_home_context(submitted_text=text, result=result, error=error),
    )


@pages_bp.route("/admin")
@require_admin()
def admin_panel() -> str:
    """Admin panel: users, site totals, feedback queue.

    require_admin runs server-side on every request: guests go to
    the login page, logged-in non-admins get 403.
    """
    db_target = _db_target()
    return render_template(
        "admin.html",
        version=APP_VERSION,
        users=auth.list_users(db_target),
        stats=admin_service.admin_stats(db_target),
        feedback=admin_service.feedback_queue(db_target),
    )


@pages_bp.route("/privacy")
def privacy() -> str:
    """Privacy policy page."""
    return render_template("privacy.html", version=APP_VERSION)


@pages_bp.route("/terms")
def terms() -> str:
    """Terms of use page."""
    return render_template("terms.html", version=APP_VERSION)


@pages_bp.route("/robots.txt")
def robots_txt() -> Response:
    """Crawler rules: public pages indexable, app/API paths not."""
    base = site_base(current_app.config, request)
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin\n"
        "Disallow: /api/\n"
        "Disallow: /change-password\n"
        f"\nSitemap: {base}/sitemap.xml\n"
    )
    return Response(body, mimetype="text/plain")


@pages_bp.route("/sitemap.xml")
def sitemap_xml() -> Response:
    """Sitemap of the public pages only (see app.launch.PUBLIC_PAGES)."""
    base = site_base(current_app.config, request)
    urls = "".join(
        f"  <url><loc>{xml_escape(base + path)}</loc></url>\n"
        for path in PUBLIC_PAGES)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n"
    )
    return Response(body, mimetype="application/xml")
