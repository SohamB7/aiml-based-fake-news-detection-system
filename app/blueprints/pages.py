"""Page routes: home, register/login/logout, change password, API docs."""

from flask import (
    Blueprint, current_app, redirect, render_template, request, session,
    url_for,
)

from app.constants import APP_VERSION, EXAMPLE_FAKE, EXAMPLE_REAL
from app.security import (
    csrf_protect, current_user_id, end_user_session, login_required_page,
    rate_limit, start_user_session,
)
from app.services import auth, history
from app.services.prediction import predict_news

pages_bp = Blueprint("pages", __name__)


def _security_logger():
    return current_app.extensions["security_logger"]


def _home_context(**extra):
    predictor = current_app.extensions["predictor"]
    context = {
        "info": predictor.model_info(),
        "model_error": predictor.error,
        "example_fake": EXAMPLE_FAKE,
        "example_real": EXAMPLE_REAL,
        "version": APP_VERSION,
    }
    context.update(extra)
    return context


@pages_bp.route("/")
def home() -> str:
    return render_template("index.html", **_home_context())


@pages_bp.route("/register", methods=["GET", "POST"])
@csrf_protect
@rate_limit(limit=10, window_seconds=3600, scope="register")
def register():
    if current_user_id():
        return redirect(url_for("pages.home"))
    error = None
    if request.method == "POST":
        user, error = auth.create_user(
            current_app.config["DATABASE_PATH"],
            request.form.get("name", ""),
            request.form.get("email", ""),
            request.form.get("password", ""),
        )
        if user:
            _security_logger().info("register success user_id=%s", user["id"])
            start_user_session(user)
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
    if request.method == "POST":
        user, error = auth.authenticate(
            current_app.config["DATABASE_PATH"],
            request.form.get("email", ""),
            request.form.get("password", ""),
            security_logger=_security_logger(),
        )
        if user:
            start_user_session(user)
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
                current_app.config["DATABASE_PATH"],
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
@login_required_page
@csrf_protect
@rate_limit(limit=60, window_seconds=60, scope="predict")
def predict_form() -> str:
    """Same prediction, but returns the page again (works without JS)."""
    predictor = current_app.extensions["predictor"]
    text = request.form.get("text", "")
    result, error = predict_news(
        predictor, text, current_app.config["MAX_TEXT_LENGTH"])
    if result:
        history.save_check(
            current_app.config["DATABASE_PATH"], result, text.strip(),
            source="text", user_id=current_user_id())
    return render_template(
        "index.html",
        **_home_context(submitted_text=text, result=result, error=error),
    )


@pages_bp.route("/api/docs")
def api_docs() -> str:
    """Human-readable API documentation (no Swagger dependency)."""
    return render_template("api_docs.html", version=APP_VERSION)
