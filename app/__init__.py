"""AIML-Based Fake News Detection System: application factory (create_app)."""

import logging
import os
import secrets
from logging.handlers import RotatingFileHandler
from typing import Any, Optional

import click
from flask import Flask, Response, jsonify, render_template, request

from app.blueprints.api import make_api_blueprint
from app.blueprints.pages import pages_bp
from app.constants import APP_VERSION
from app.config import BASE_DIR, CONFIGS, bounded_int, load_env_file
from app.ml.model_loader import Predictor
from app.security import setup_security
from app.services import auth, db, history, live_check

__all__ = ["create_app"]


def _setup_logging(app: Flask) -> None:
    """Log to the console and a rotating file."""
    log_dir = BASE_DIR / "logs"
    log_dir.mkdir(exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s")
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    file_handler = RotatingFileHandler(
        log_dir / "app.log", maxBytes=512_000, backupCount=3,
        encoding="utf-8")
    file_handler.setFormatter(formatter)
    app.logger.handlers = [console_handler, file_handler]
    app.logger.setLevel(logging.INFO)
    app.logger.propagate = False


def _register_error_handlers(app: Flask) -> None:
    """Friendly errors: JSON for the API, plain message otherwise."""

    def api_error(message: str, status: int) -> tuple[Response, int]:
        return jsonify({"error": message}), status

    @app.errorhandler(404)
    def not_found(error: Any):
        if request.path.startswith("/api/"):
            return api_error("That API endpoint does not exist.", 404)
        return render_template("404.html", version=APP_VERSION), 404

    @app.errorhandler(403)
    def forbidden(error: Any):
        if request.path.startswith("/api/"):
            return api_error("Admin access is required.", 403)
        return "Forbidden. Admin access is required.", 403

    @app.errorhandler(405)
    def method_not_allowed(error: Any):
        if request.path.startswith("/api/"):
            return api_error(
                "That method is not allowed for this endpoint.", 405)
        return "Method not allowed.", 405

    @app.errorhandler(400)
    def bad_request(error: Any):
        # Malformed JSON / oversized form fields land here: answer
        # cleanly instead of leaking a stack trace or hanging.
        if request.path.startswith("/api/"):
            return api_error("That request could not be read.", 400)
        return "Bad request. Please go back and try again.", 400

    @app.errorhandler(413)
    def too_large(error: Any):
        return api_error("The submitted data is too large.", 413)

    @app.errorhandler(429)
    def too_many(error: Any):
        if request.path.startswith("/api/"):
            return api_error(
                "Too many requests. Please wait a moment and try again.",
                429)
        return "Too many requests. Please wait and try again.", 429

    @app.errorhandler(500)
    def server_error(error: Any):
        app.logger.exception("Unhandled server error")
        if request.path.startswith("/api/"):
            return api_error("Something went wrong on the server.", 500)
        return "Something went wrong. Please try again.", 500


def create_app(config_name: Optional[str] = None,
               overrides: Optional[dict[str, Any]] = None) -> Flask:
    """Build and configure the Flask application."""
    load_env_file()
    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "development")

    # Templates/static live in the project root, not inside the package.
    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )
    if config_name not in CONFIGS:
        raise ValueError(
            f"Unknown FLASK_ENV {config_name!r}; expected one of "
            f"{sorted(CONFIGS)}."
        )
    app.config.from_object(CONFIGS[config_name])
    if config_name == "testing":
        live_check.clear_cache()  # no cached search leaks across tests
    if overrides:
        app.config.update(overrides)
    if not overrides or "ADMIN_EMAILS" not in overrides:
        # Re-read the seed at startup so the server environment (or a
        # local .env loaded above) is the source, not import time.
        # Testing keeps its empty default unless a test opts in.
        if config_name != "testing":
            app.config["ADMIN_EMAILS"] = os.environ.get(
                "ADMIN_EMAILS", "")

    # Numeric limits are re-bounded after overrides so a negative or
    for key, default, minimum, maximum in (
            ("JWT_EXPIRY_SECONDS", 3600, 1, 24 * 3600),
            ("MAX_TEXT_LENGTH", 20000, 1, 100000),
            ("MAX_CONTENT_LENGTH", 1024 * 1024, 1, 5 * 1024 * 1024),
            ("MAX_BATCH_ROWS", 100, 1, 1000),
            ("REMEMBER_ME_LIFETIME", 7 * 24 * 3600, 3600, 30 * 24 * 3600),
            ("SESSION_IDLE_TIMEOUT", 1800, 60, 24 * 3600),
            ("TRUSTED_PROXY_COUNT", 0, 0, 5)):
        app.config[key] = bounded_int(
            app.config.get(key, default), default, minimum, maximum)
    # X-Forwarded-For is honoured ONLY when the operator declares how
    trusted_proxies = app.config["TRUSTED_PROXY_COUNT"]
    if trusted_proxies:
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(  # type: ignore[method-assign]
            app.wsgi_app, x_for=trusted_proxies,
            x_proto=trusted_proxies, x_host=0, x_port=0, x_prefix=0)

    secret_key = app.config.get("SECRET_KEY")
    if config_name == "production":
        # The SECRET_KEY signs both session cookies and JWTs: a short,
        # guessable or placeholder value makes both forgeable.
        weak_markers = ("change-me", "changeme", "secret", "password",
                        "example", "default",
                        "your-", "replace", "placeholder", "12345")
        lowered = secret_key.lower() if isinstance(secret_key, str) else ""
        if (not isinstance(secret_key, str)
                or len(secret_key.strip()) < 32
                or secret_key.strip() != secret_key
                or len(set(secret_key)) < 10
                or any(marker in lowered for marker in weak_markers)):
            raise RuntimeError(
                "SECRET_KEY must be set to a random value of at least "
                "32 characters in production."
            )
    elif not secret_key:
        # Ephemeral per-process key for local development/testing only;
        # sessions are invalidated on restart.
        app.config["SECRET_KEY"] = secrets.token_urlsafe(32)

    _setup_logging(app)

    # Optional Sentry (SENTRY_DSN + optional sentry-sdk); no-op when
    # unset, warning-only when the SDK is missing. See app/launch.py.
    from app.launch import init_sentry

    init_sentry(app)

    # Load the trained model once; routes reach it via app.extensions.
    predictor = Predictor(app.config["MODEL_DIR"])
    app.extensions["predictor"] = predictor
    if predictor.error:
        app.logger.warning("Model not loaded: %s", predictor.error)

    database_url = app.config.get("DATABASE_URL")
    url_error = db.validate_database_url(database_url)
    if url_error:
        raise ValueError(url_error)
    db_target = database_url or app.config["DATABASE_PATH"]
    history.init_db(db_target)
    auth.init_users_table(db_target)
    setup_security(app)

    # Pages, canonical versioned API, and the legacy /api alias.
    app.register_blueprint(pages_bp)
    app.register_blueprint(make_api_blueprint("api_v1"),
                           url_prefix="/api/v1")
    app.register_blueprint(make_api_blueprint("api_legacy"),
                           url_prefix="/api")

    _register_error_handlers(app)
    _register_admin_cli(app, db_target)
    return app


def _register_admin_cli(app: Flask, db_target: str) -> None:
    """Operator commands: flask promote-admin / demote-admin <email>.

    Run where the server runs, for example:
        FLASK_APP=run.py flask promote-admin member@example.com
    The account must already exist (register first). This and the
    ADMIN_EMAILS seed are the only ways to grant the admin role.
    """

    @app.cli.command("promote-admin")
    @click.argument("email")
    def promote_admin(email: str) -> None:
        """Grant admin to an existing account by email."""
        if auth.set_admin(db_target, email, True):
            click.echo(f"Admin granted to {email.strip().lower()}")
        else:
            raise click.ClickException(
                "No account with that email. Register first, "
                "then promote.")

    @app.cli.command("demote-admin")
    @click.argument("email")
    def demote_admin(email: str) -> None:
        """Remove admin from an existing account by email."""
        if auth.set_admin(db_target, email, False):
            click.echo(f"Admin removed from {email.strip().lower()}")
        else:
            raise click.ClickException("No account with that email.")
