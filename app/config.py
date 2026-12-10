"""Configuration classes (development / production / testing), env-overridable."""

import os
from pathlib import Path

# Project root = folder that contains run.py, model/, templates/ ...
BASE_DIR = Path(__file__).resolve().parent.parent


def load_env_file() -> None:
    """Load KEY=value lines from a local .env file; real env vars win."""
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


# Load .env before the config classes below read os.environ.
load_env_file()


def _resolve_path(value: str) -> str:
    """Resolve a possibly relative path against the project root."""
    path = Path(value)
    return str(path if path.is_absolute() else BASE_DIR / path)


def env_flag(name: str, default: bool = False) -> bool:
    """Read a true/false setting from an environment variable."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    """Base settings shared by every environment."""

    # No built-in default: production requires SECRET_KEY in the
    # environment; development/testing get an ephemeral key per process.
    SECRET_KEY = os.environ.get("SECRET_KEY") or None
    DATABASE_PATH = _resolve_path(
        os.environ.get("DATABASE_PATH", "instance/history.db")
    )
    MODEL_DIR = str(BASE_DIR / "model")
    MAX_TEXT_LENGTH = int(os.environ.get("MAX_TEXT_LENGTH", "20000"))
    # Reject request bodies over 1 MB (also caps batch uploads).
    MAX_CONTENT_LENGTH = 1024 * 1024
    MAX_BATCH_ROWS = int(os.environ.get("MAX_BATCH_ROWS", "100"))
    HOST = os.environ.get("FLASK_HOST", "127.0.0.1")
    PORT = int(os.environ.get("FLASK_PORT", os.environ.get("PORT", "5000")))
    DEBUG = False
    TESTING = False
    # Session cookies: Secure=True needs HTTPS, so production only.
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    SESSION_IDLE_TIMEOUT = 30 * 60  # seconds
    PERMANENT_SESSION_LIFETIME = 30 * 60


class DevelopmentConfig(Config):
    """Local development: debug follows FLASK_DEBUG (off by default)."""

    DEBUG = env_flag("FLASK_DEBUG", False)


class ProductionConfig(Config):
    """Production: debug off, Secure cookies (requires HTTPS)."""

    DEBUG = False
    SESSION_COOKIE_SECURE = True


class TestingConfig(Config):
    """Tests: isolated database path is injected by the test fixture."""

    TESTING = True
    DEBUG = False


CONFIGS = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}
