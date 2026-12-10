"""User accounts: registration, login with lockout, password change. See SECURITY.md."""

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from werkzeug.security import check_password_hash, generate_password_hash

from app.services.history import get_db

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def init_users_table(db_path: str) -> None:
    """Create the users table if it does not exist yet."""
    with get_db(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_login TEXT,
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT
            )
            """
        )


def validate_registration(name: str, email: str,
                          password: str) -> Optional[str]:
    """Friendly validation errors for the register form."""
    if not name or len(name.strip()) < 2:
        return "Please enter your name."
    if len(name) > 100:
        return "That name is too long."
    if not email or not EMAIL_PATTERN.match(email.strip()):
        return "Please enter a valid email address."
    if len(email) > 254:
        return "That email address is too long."
    return validate_password(password)


def validate_password(password: str) -> Optional[str]:
    """Password policy: at least 8 characters, letters and numbers."""
    if not password or len(password) < 8:
        return "Please choose a password with at least 8 characters."
    if len(password) > 128:
        return "That password is too long (maximum 128 characters)."
    if not any(c.isalpha() for c in password):
        return "Your password needs at least one letter."
    if not any(c.isdigit() for c in password):
        return "Your password needs at least one number."
    return None


def create_user(db_path: str, name: str, email: str,
                password: str) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Register a user with a hashed password. Returns (user, error)."""
    error = validate_registration(name, email, password)
    if error:
        return None, error
    email = email.strip().lower()
    password_hash = generate_password_hash(password)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        with get_db(db_path) as connection:
            cursor = connection.execute(
                "INSERT INTO users (name, email, password_hash, created_at) "
                "VALUES (?, ?, ?, ?)",
                (name.strip(), email, password_hash, created_at),
            )
            user_id = int(cursor.lastrowid)
    except sqlite3.IntegrityError:
        # UNIQUE(email) clash. Generic message on purpose.
        return None, (
            "We could not create an account with those details. "
            "If you already have an account, try logging in instead."
        )
    return {"id": user_id, "name": name.strip(), "email": email}, None


def get_user_by_id(db_path: str, user_id: int) -> Optional[dict[str, Any]]:
    with get_db(db_path) as connection:
        row = connection.execute(
            "SELECT id, name, email, created_at, last_login "
            "FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def authenticate(db_path: str, email: str, password: str,
                 security_logger=None
                 ) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Check credentials with brute-force lockout; errors stay generic. Returns (user, error)."""
    generic = "Invalid email or password. Please try again."
    email = (email or "").strip().lower()
    now = datetime.now(timezone.utc)

    with get_db(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()

        if row is None:
            # Timing-equalization check so timing does not reveal unknown emails.
            check_password_hash(generate_password_hash("timing-check"), password or "")
            if security_logger:
                security_logger.warning("login failed (unknown email)")
            return None, generic

        locked_until = row["locked_until"]
        if locked_until:
            unlock_at = datetime.fromisoformat(locked_until)
            if now < unlock_at:
                if security_logger:
                    security_logger.warning(
                        "login blocked: account locked user_id=%s", row["id"])
                return None, (
                    "Too many failed attempts. This account is locked "
                    "for a short time. Please wait and try again."
                )
            # Lock expired: reset the counter before checking.
            connection.execute(
                "UPDATE users SET failed_attempts = 0, locked_until = NULL "
                "WHERE id = ?",
                (row["id"],),
            )

        if not check_password_hash(row["password_hash"], password or ""):
            attempts = (row["failed_attempts"] or 0) + 1
            new_lock = None
            if attempts >= MAX_FAILED_ATTEMPTS:
                new_lock = (now + timedelta(minutes=LOCKOUT_MINUTES)
                            ).isoformat(timespec="seconds")
            connection.execute(
                "UPDATE users SET failed_attempts = ?, locked_until = ? "
                "WHERE id = ?",
                (attempts, new_lock, row["id"]),
            )
            if security_logger:
                security_logger.warning(
                    "login failed user_id=%s attempts=%s locked=%s",
                    row["id"], attempts, bool(new_lock))
            if new_lock:
                return None, (
                    "Too many failed attempts. This account is locked "
                    "for 15 minutes. Please wait and try again."
                )
            return None, generic

        connection.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, "
            "last_login = ? WHERE id = ?",
            (now.isoformat(timespec="seconds"), row["id"]),
        )

    if security_logger:
        security_logger.info("login success user_id=%s", row["id"])
    return {"id": row["id"], "name": row["name"], "email": row["email"]}, None


def change_password(db_path: str, user_id: int, current_password: str,
                    new_password: str) -> Optional[str]:
    """Change a logged-in user's password. Returns error or None."""
    error = validate_password(new_password)
    if error:
        return error
    with get_db(db_path) as connection:
        row = connection.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None:
            return "Your account could not be found. Please log in again."
        if not check_password_hash(row["password_hash"], current_password or ""):
            return "Your current password is incorrect."
        connection.execute(
            "UPDATE users SET password_hash = ?, failed_attempts = 0, "
            "locked_until = NULL WHERE id = ?",
            (generate_password_hash(new_password), user_id),
        )
    return None
