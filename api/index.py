"""Vercel serverless entry point for the Flask app."""

import logging
import logging.handlers
import os
import pathlib
import sys
from urllib.parse import parse_qsl, unquote, urlencode

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FLASK_ENV", "production")

# Vercel's filesystem is read-only apart from /tmp, so file logging in
# app._setup_logging cannot create logs/. Fall back to console logging,
# which Vercel captures as runtime logs.
_orig_mkdir = pathlib.Path.mkdir


def _mkdir(self, *args, **kwargs):
    try:
        return _orig_mkdir(self, *args, **kwargs)
    except OSError:
        return None


pathlib.Path.mkdir = _mkdir
logging.handlers.RotatingFileHandler = lambda *a, **k: logging.StreamHandler()

from run import app  # noqa: E402


class _RestorePath:
    """Restore the original path passed by the vercel.json rewrite.

    The rewrite sends every request to /api/index.py?__path=<original>,
    so Flask would otherwise see /api/index.py for all routes.
    """

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        pairs = parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        rest = [(k, v) for k, v in pairs if k != "__path"]
        for key, value in pairs:
            if key == "__path":
                environ["PATH_INFO"] = "/" + unquote(value).lstrip("/")
                environ["QUERY_STRING"] = urlencode(rest)
                break
        return self.wsgi_app(environ, start_response)


app.wsgi_app = _RestorePath(app.wsgi_app)

__all__ = ["app"]
