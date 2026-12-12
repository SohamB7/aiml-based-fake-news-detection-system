"""Web security controls: CSRF, headers, rate limiting, session guard."""

import logging
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from collections import defaultdict, deque
from functools import wraps
from logging.handlers import RotatingFileHandler
from typing import Any, Callable

from flask import (
    Flask, Response, abort, current_app, g, jsonify, redirect, request,
    session, url_for,
)
from flask.sessions import SecureCookieSessionInterface

from app.config import BASE_DIR
from app.services import tokens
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
        if request.method == "POST" and bearer_user_id() is not None:
            return view(*args, **kwargs)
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
# Login guards: browser session cookie OR Bearer JWT (API clients).
def _db_target() -> str:
    return (current_app.config.get("DATABASE_URL")
            or current_app.config["DATABASE_PATH"])


def bearer_user_id() -> int | None:
    """User id from a valid Authorization: Bearer token, else None."""
    if hasattr(g, "bearer_user_id"):
        return g.bearer_user_id
    g.bearer_user_id = None
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        payload = tokens.verify_token(
            current_app.config.get("SECRET_KEY") or "",
            header[len("Bearer "):].strip())
        if payload:
            from app.services import auth as auth_service

            user_id = int(payload["sub"])  # bounded by verify_token
            if auth_service.get_user_by_id(_db_target(), user_id):
                g.bearer_user_id = user_id
    return g.bearer_user_id


def current_user_id() -> int | None:
    # A Bearer header, when sent, decides on its own: an invalid
    # token must not silently fall back to the cookie session.
    if request.headers.get("Authorization", "").startswith("Bearer "):
        return bearer_user_id()
    return session.get("user_id")


def login_required_page(view: Callable) -> Callable:
    """Pages: redirect guests to the login page (session cookie only)."""
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any):
        if not session.get("user_id"):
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


def current_user() -> dict[str, Any] | None:
    """Logged-in user dict from the database, else None.

    Authorization always reads is_admin from the database, never from
    the session cookie or a token claim, so promotion and demotion
    take effect immediately and cannot be forged client-side.
    """
    user_id = current_user_id()
    if not user_id:
        return None
    if getattr(g, "current_user_id_cached", None) == user_id:
        return g.current_user_cached
    from app.services import auth as auth_service

    user = auth_service.get_user_by_id(_db_target(), user_id)
    g.current_user_id_cached = user_id
    g.current_user_cached = user
    return user


def is_current_user_admin() -> bool:
    user = current_user()
    return bool(user and user.get("is_admin"))


def require_admin(api: bool = False) -> Callable:
    """Server-side admin guard for a page (api=False) or API route.

    Guest: login redirect for pages, 401 JSON for the API.
    Logged-in non-admin: 403 either way. Admin: the view runs.
    Hiding the nav link is cosmetic; this check is the control.
    """
    def decorator(view: Callable) -> Callable:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any):
            if api:
                if not current_user_id():
                    return jsonify({"error": "Please log in first."}), 401
            elif not session.get("user_id"):
                return redirect(url_for("pages.login", next=request.path))
            user = current_user()
            if user is None:
                # Stale session/token for a deleted account.
                if api:
                    return jsonify({"error": "Please log in first."}), 401
                end_user_session()
                return redirect(url_for("pages.login", next=request.path))
            if not user.get("is_admin"):
                if api:
                    return jsonify({
                        "error": "Admin access is required."}), 403
                abort(403, description="Admin access is required.")
            return view(*args, **kwargs)
        return wrapped
    return decorator


def start_user_session(user: dict[str, Any],
                       remember_me: bool = False) -> None:
    """Log a user in with a fresh session (prevents session fixation:"""
    session.clear()
    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    session["last_activity"] = time.time()
    session["remember_me"] = bool(remember_me)
    session.permanent = True
    csrf_token()  # fresh CSRF token for the authenticated session


def end_user_session() -> None:
    session.clear()


class RememberMeSessionInterface(SecureCookieSessionInterface):
    """Cookie expiry follows the remember-me choice made at login."""

    def get_expiration_time(self, app: Flask, session: Any):
        if not session.permanent:
            return None
        if session.get("remember_me"):
            seconds = app.config.get("REMEMBER_ME_LIFETIME", 7 * 24 * 3600)
        else:
            seconds = app.config.get("SESSION_IDLE_TIMEOUT", 1800)
        return datetime.now(timezone.utc) + timedelta(seconds=seconds)


# In-memory per-IP rate limiter (single-process; use Redis/proxy at scale).
class RateLimiter:
    MAX_KEYS = 10000  # rotating IPs must not grow memory without bound

    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, now: float, window_seconds: int) -> None:
        """Drop expired buckets; if still full, drop the oldest keys."""
        expired = [k for k, b in self._hits.items()
                   if not b or b[-1] <= now - window_seconds]
        for key in expired:
            del self._hits[key]
        while len(self._hits) >= self.MAX_KEYS:
            oldest = min(self._hits, key=lambda k: self._hits[k][-1])
            del self._hits[oldest]

    def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        if limit < 1 or window_seconds < 1:
            return False
        key = str(key)[:200]
        now = time.time()
        with self._lock:  # threaded server: no race past the limit
            if key not in self._hits and len(self._hits) >= self.MAX_KEYS:
                self._prune(now, window_seconds)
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
def predict_rate_limit(view: Callable) -> Callable:
    # Guests get a stricter limit than logged-in users.
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any):
        user_id = current_user_id()
        limit, scope = (60, "predict") if user_id else (10, "guest-predict")
        limiter: RateLimiter = current_app.extensions["rate_limiter"]
        key = f"{scope}:{request.remote_addr or 'unknown'}"
        if not limiter.allow(key, limit, 60):
            if request.path.startswith("/api/"):
                return jsonify({"error": "Too many requests. Please wait a "
                                         "moment and try again."}), 429
            abort(429, description="Too many requests. Please wait "
                                   "a moment and try again.")
        return view(*args, **kwargs)
    return wrapped


# Security headers + idle session timeout + security event log
def setup_security(app: Flask) -> None:
    """Register headers, idle timeout, limiter and security logger."""
    app.extensions["rate_limiter"] = RateLimiter()
    app.session_interface = RememberMeSessionInterface()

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
        """Log out after 30 idle minutes (7 days if remembered)."""
        if bearer_user_id() is not None:
            return None  # token auth has its own expiry
        if session.get("user_id"):
            last = session.get("last_activity", 0)
            if session.get("remember_me"):
                timeout = app.config.get(
                    "REMEMBER_ME_LIFETIME", 7 * 24 * 3600)
            else:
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
        # Strict CSP: only our own static files; hence no inline JS
        # in templates. Sole exception: when Umami analytics is
        # configured, its exact origin (and nothing else) is allowed
        # to load the script and receive the page-view beacon.
        from app.launch import umami_settings

        umami = umami_settings(app.config)
        umami_origin = f" {umami['origin']}" if umami else ""
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self'{umami_origin}; "
            "style-src 'self'; "
            f"img-src 'self' data:; font-src 'self'; "
            f"connect-src 'self'{umami_origin}; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()")
        # HSTS: production/HTTPS only (see config). Forces browsers
        # to use HTTPS for this host for one year.
        if app.config.get("HSTS_ENABLED"):
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains")
        # Cache poisoning guard: pages/API carry session state, CSRF
        # tokens, verdicts and host-derived canonical URLs, so a CDN
        # must never store or replay them for another visitor. Only
        # versioned static assets may be cached publicly.
        if request.path.startswith("/static/"):
            response.headers["Cache-Control"] = "public, max-age=3600"
        else:
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Vary"] = "Cookie, Authorization"
        # CORS: intentionally no Access-Control-Allow-Origin header.
        return response

    @app.context_processor
    def inject_template_globals() -> dict[str, Any]:
        # is_admin comes from the database (see current_user), so the
        # Admin nav link appears only for real admins. The /admin
        # route still enforces require_admin server-side.
        from app.launch import seo_context

        return {
            **seo_context(app.config, request),
            "csrf_token": csrf_token,
            "current_user_name": session.get("user_name"),
            "is_logged_in": bool(session.get("user_id")),
            "is_admin": bool(session.get("user_id"))
            and is_current_user_admin(),
        }
