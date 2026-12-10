"""AIML-Based Fake News Detection System: application factory (create_app)."""

import logging
import os
import secrets
from logging.handlers import RotatingFileHandler
from typing import Any, Optional

from flask import Flask, Response, jsonify, request

from app.blueprints.api import make_api_blueprint
from app.blueprints.pages import pages_bp
from app.config import BASE_DIR, CONFIGS, load_env_file
from app.ml.model_loader import Predictor
from app.security import setup_security
from app.services import auth, history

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
        return "Page not found. Go back to the home page.", 404

    @app.errorhandler(405)
    def method_not_allowed(error: Any):
        if request.path.startswith("/api/"):
            return api_error(
                "That method is not allowed for this endpoint.", 405)
        return "Method not allowed.", 405

    @app.errorhandler(413)
    def too_large(error: Any):
        return api_error("The submitted data is too large.", 413)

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
    if overrides:
        app.config.update(overrides)

    secret_key = app.config.get("SECRET_KEY")
    if config_name == "production":
        if not secret_key or len(secret_key) < 32 or secret_key.startswith("change-me"):
            raise RuntimeError(
                "SECRET_KEY must be set to a random value of at least "
                "32 characters in production."
            )
    elif not secret_key:
        # Ephemeral per-process key for local development/testing only;
        # sessions are invalidated on restart.
        app.config["SECRET_KEY"] = secrets.token_urlsafe(32)

    _setup_logging(app)

    # Load the trained model once; routes reach it via app.extensions.
    predictor = Predictor(app.config["MODEL_DIR"])
    app.extensions["predictor"] = predictor
    if predictor.error:
        app.logger.warning("Model not loaded: %s", predictor.error)

    history.init_db(app.config["DATABASE_PATH"])
    auth.init_users_table(app.config["DATABASE_PATH"])
    setup_security(app)

    # Pages, canonical versioned API, and the legacy /api alias.
    app.register_blueprint(pages_bp)
    app.register_blueprint(make_api_blueprint("api_v1"),
                           url_prefix="/api/v1")
    app.register_blueprint(make_api_blueprint("api_legacy"),
                           url_prefix="/api")

    _register_error_handlers(app)
    return app
