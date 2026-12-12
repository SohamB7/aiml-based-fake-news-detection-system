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


def bounded_int(value, default: int, minimum: int, maximum: int) -> int:
    """Coerce a config number into [minimum, maximum]."""
    if isinstance(value, bool):
        return default
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if number < minimum:
        return default
    return min(number, maximum)


def env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    """Bounded integer setting from the environment (never crashes)."""
    return bounded_int(os.environ.get(name, default), default,
                       minimum, maximum)


class Config:
    """Base settings shared by every environment."""

    # No built-in default: production requires SECRET_KEY in the
    # environment; development/testing get an ephemeral key per process.
    SECRET_KEY = os.environ.get("SECRET_KEY") or None
    DATABASE_PATH = _resolve_path(
        os.environ.get("DATABASE_PATH", "instance/history.db")
    )
    # Optional PostgreSQL URL; when set it replaces the SQLite file.
    DATABASE_URL = os.environ.get("DATABASE_URL") or None
    # Admin seed: comma-separated emails, server environment only.
    # An account whose email is listed is promoted on register/login.
    # No admin email or password is hardcoded anywhere in the code.
    ADMIN_EMAILS = os.environ.get("ADMIN_EMAILS", "")
    # JWT API tokens: lifetime in seconds (default one hour, max a day).
    JWT_EXPIRY_SECONDS = env_int("JWT_EXPIRY_SECONDS", 3600, 1, 24 * 3600)
    MODEL_DIR = str(BASE_DIR / "model")
    MAX_TEXT_LENGTH = env_int("MAX_TEXT_LENGTH", 20000, 1, 100000)
    # Reject request bodies over 1 MB (also caps batch uploads).
    MAX_CONTENT_LENGTH = 1024 * 1024
    MAX_BATCH_ROWS = env_int("MAX_BATCH_ROWS", 100, 1, 1000)
    # Automatic live web check on every text/URL check (guest + login).
    LIVE_CHECK_AUTO = env_flag("LIVE_CHECK_AUTO", True)
    LIVE_CHECK_CACHE_TTL_SECONDS = env_int(
        "LIVE_CHECK_CACHE_TTL_SECONDS", 600, 0, 86400)
    LIVE_CHECK_CACHE_MAX_ENTRIES = env_int(
        "LIVE_CHECK_CACHE_MAX_ENTRIES", 128, 1, 10000)
    # Public-figure context (Wikipedia/Wikidata, no key needed).
    PERSON_CHECK_AUTO = env_flag("PERSON_CHECK_AUTO", True)
    # Optional Google Fact Check Tools API key. Server environment
    # only: never sent to the browser, logged, or put in responses.
    # Empty (default) disables that source gracefully.
    FACTCHECK_API_KEY = os.environ.get("FACTCHECK_API_KEY", "")
    # Launch stack (all optional, blank = feature off; DEPLOYMENT.md).
    # Canonical origin for SEO/sitemap URLs, e.g. https://example.com.
    # Blank falls back to the request host (fine for local dev).
    SITE_URL = os.environ.get("SITE_URL", "")
    # Umami analytics: script tag + CSP allowance only when the
    # website id is set. UMAMI_SCRIPT_URL is for self-hosted Umami.
    UMAMI_WEBSITE_ID = os.environ.get("UMAMI_WEBSITE_ID", "")
    UMAMI_SCRIPT_URL = os.environ.get(
        "UMAMI_SCRIPT_URL", "https://cloud.umami.is/script.js")
    # Sentry error reporting, server-side only, needs the optional
    # sentry-sdk. Blank (default) disables it entirely.
    SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
    SENTRY_ENVIRONMENT = os.environ.get("SENTRY_ENVIRONMENT", "")
    # Google Search Console URL-prefix verification token (meta tag).
    # Blank = no tag; the DNS TXT method needs no code at all.
    GOOGLE_SITE_VERIFICATION = os.environ.get(
        "GOOGLE_SITE_VERIFICATION", "")
    HOST = os.environ.get("FLASK_HOST", "127.0.0.1")
    PORT = bounded_int(
        os.environ.get("FLASK_PORT", os.environ.get("PORT", "5000")),
        5000, 1, 65535)
    # Reverse proxies whose X-Forwarded-For may be trusted for rate
    TRUSTED_PROXY_COUNT = env_int("TRUSTED_PROXY_COUNT", 0, 0, 5)
    DEBUG = False
    TESTING = False
    # Session cookies: Secure=True needs HTTPS, so production only.
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    # HSTS only in production (HTTPS); sending it over plain
    # http://localhost would break local development.
    HSTS_ENABLED = False
    SESSION_IDLE_TIMEOUT = 30 * 60  # seconds
    PERMANENT_SESSION_LIFETIME = 30 * 60
    # "Remember me" logins stay signed in this long (default 7 days).
    REMEMBER_ME_LIFETIME = env_int(
        "REMEMBER_ME_LIFETIME_SECONDS", 7 * 24 * 60 * 60,
        3600, 30 * 24 * 60 * 60)


class DevelopmentConfig(Config):
    """Local development: debug follows FLASK_DEBUG (off by default)."""

    DEBUG = env_flag("FLASK_DEBUG", False)


class ProductionConfig(Config):
    """Production: debug off, Secure cookies (requires HTTPS)."""

    DEBUG = False
    SESSION_COOKIE_SECURE = True
    HSTS_ENABLED = True


class TestingConfig(Config):
    """Tests: isolated database path is injected by the test fixture."""

    TESTING = True
    DEBUG = False
    # Tests mock search and opt in explicitly: no live network by default.
    LIVE_CHECK_AUTO = False
    PERSON_CHECK_AUTO = False
    # Never let a developer fact-check key leak into the test suite.
    FACTCHECK_API_KEY = ""
    # Never let a developer DATABASE_URL leak into the test suite.
    DATABASE_URL = None
    # Same for the admin seed: tests opt in explicitly per app.
    ADMIN_EMAILS = ""
    # Launch-stack features off in tests unless a test opts in:
    # no analytics script, no Sentry, no canonical-host leakage.
    SITE_URL = ""
    UMAMI_WEBSITE_ID = ""
    SENTRY_DSN = ""
    GOOGLE_SITE_VERIFICATION = ""


CONFIGS = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}
