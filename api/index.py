"""Vercel serverless entry point for the Flask app."""

import logging
import logging.handlers
import os
import pathlib
import sys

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

__all__ = ["app"]
