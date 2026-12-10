"""Web security controls: CSRF, headers, rate limiting, session guard. See SECURITY.md."""

import logging
import secrets
import time
from collections import defaultdict, deque
from functools import wraps
from logging.handlers import RotatingFileHandler
from typing import Any, Callable

from flask import (
    Flask, Response, abort, current_app, jsonify, redirect, request,
    session, url_for,
)

from app.config import BASE_DIR
# CSRF: session token required on every state-changing POST.


def csrf_token() -> str:
    """Return the session CSRF token, creating it if needed."""
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf() -> bool:
    """Constant-time comparison of the submitted token."""
    expected = session.get("csrf_token", "")
    submitted = (
        request.headers.get("X-CSRFToken")
        or request.form.get("csrf_token")
        or ""
    )
    if not expected or not submitted:
        return False
    return secrets.compare_digest(expected, submitted)


def csrf_protect(view: Callable) -> Callable:
    """Decorator: reject POSTs without a valid CSRF token."""
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any):
        if request.method == "POST" and not validate_csrf():
            if request.path.startswith("/api/"):
                return jsonify({
                    "error": "Your session expired or the form was "
                             "invalid. Please refresh the page and try again."
                }), 400
            abort(400, description="Invalid or missing CSRF token. "
                                   "Please refresh the page and try again.")
        return view(*args, **kwargs)
    return wrapped
# Login guards
def current_user_id() -> int | None:
    return session.get("user_id")


def login_required_page(view: Callable) -> Callable:
    """Pages: redirect guests to the login page."""
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any):
        if not current_user_id():
            return redirect(url_for("pages.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def login_required_api(view: Callable) -> Callable:
    """API: return 401 JSON instead of a redirect."""
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any):
        if not current_user_id():
            return jsonify({
                "error": "Please log in first."
            }), 401
        return view(*args, **kwargs)
    return wrapped


def start_user_session(user: dict[str, Any]) -> None:
    """Log a user in with a fresh session (prevents session fixation:
    any session id an attacker planted before login becomes useless)."""
    session.clear()
    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    session["last_activity"] = time.time()
    session.permanent = True
    csrf_token()  # fresh CSRF token for the authenticated session


def end_user_session() -> None:
    session.clear()
# In-memory per-IP rate limiter (single-process; use Redis/proxy at scale).
class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.time()
        bucket = self._hits[key]
        while bucket and bucket[0] <= now - window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True


def rate_limit(limit: int, window_seconds: int, scope: str) -> Callable:
    """Decorator factory: 429 when an IP exceeds the limit."""
    def decorator(view: Callable) -> Callable:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any):
            if request.method != "POST":
                return view(*args, **kwargs)
            limiter: RateLimiter = current_app.extensions["rate_limiter"]
            key = f"{scope}:{request.remote_addr or 'unknown'}"
            if not limiter.allow(key, limit, window_seconds):
                if request.path.startswith("/api/"):
                    return jsonify({
                        "error": "Too many requests. Please wait a "
                                 "moment and try again."
                    }), 429
                abort(429, description="Too many requests. Please wait "
                                       "a moment and try again.")
            return view(*args, **kwargs)
        return wrapped
    return decorator
# Security headers + idle session timeout + security event log
def setup_security(app: Flask) -> None:
    """Register headers, idle timeout, limiter and security logger."""
    app.extensions["rate_limiter"] = RateLimiter()

    log_dir = BASE_DIR / "logs"
    log_dir.mkdir(exist_ok=True)
    security_logger = logging.getLogger("security")
    security_logger.handlers = []
    handler = RotatingFileHandler(
        log_dir / "security.log", maxBytes=512_000, backupCount=3,
        encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s"))
    security_logger.addHandler(handler)
    security_logger.setLevel(logging.INFO)
    security_logger.propagate = False
    app.extensions["security_logger"] = security_logger

    @app.before_request
    def enforce_idle_timeout() -> Response | None:
        """Log out after 30 minutes of inactivity."""
        if session.get("user_id"):
            last = session.get("last_activity", 0)
            timeout = app.config.get("SESSION_IDLE_TIMEOUT", 1800)
            if time.time() - last > timeout:
                end_user_session()
                if request.path.startswith("/api/"):
                    return jsonify({
                        "error": "Your session timed out. Please log in again."
                    }), 401
                return redirect(url_for("pages.login"))
            session["last_activity"] = time.time()
        return None

    @app.after_request
    def add_security_headers(response: Response) -> Response:
        # Strict CSP: only our own static files; hence no inline JS in templates.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()")
        return response

    @app.context_processor
    def inject_template_globals() -> dict[str, Any]:
        return {
            "csrf_token": csrf_token,
            "current_user_name": session.get("user_name"),
            "is_logged_in": bool(session.get("user_id")),
        }
