"""Vercel serverless entry point for the Flask app."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FLASK_ENV", "production")

from run import app  # noqa: E402

__all__ = ["app"]
