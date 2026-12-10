"""SQLite storage for check history, statistics and feedback (path passed in for tests)."""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


def get_db(db_path: str) -> sqlite3.Connection:
    """Open a connection to the history database (created if missing)."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def init_db(db_path: str) -> None:
    """Create the checks table if it does not exist yet."""
    with get_db(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'text',
                source_url TEXT,
                text_snippet TEXT NOT NULL,
                full_text TEXT NOT NULL,
                verdict TEXT NOT NULL,
                confidence REAL NOT NULL,
                fake_probability REAL NOT NULL,
                real_probability REAL NOT NULL,
                feedback TEXT,
                feedback_at TEXT,
                user_id INTEGER
            )
            """
        )
        # Migrations for databases created before these columns existed.
        columns = [row[1] for row in connection.execute(
            "PRAGMA table_info(checks)")]
        if "user_id" not in columns:
            connection.execute(
                "ALTER TABLE checks ADD COLUMN user_id INTEGER")
        if "live_check" not in columns:
            connection.execute(
                "ALTER TABLE checks ADD COLUMN live_check TEXT")


def save_check(db_path: str, result: dict[str, Any], text: str,
               source: str = "text",
               source_url: Optional[str] = None,
               user_id: Optional[int] = None) -> int:
    """Save one prediction, stamp the result dict, return its row id."""
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    snippet = " ".join(text.split())[:240]
    with get_db(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO checks (created_at, source, source_url, text_snippet,
                                full_text, verdict, confidence,
                                fake_probability, real_probability, user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (created_at, source, source_url, snippet, text,
             result["verdict"], result["confidence"],
             result["fake_probability"], result["real_probability"], user_id),
        )
        check_id = int(cursor.lastrowid)
    result["id"] = check_id
    result["created_at"] = created_at
    result["source"] = source
    if source_url:
        result["source_url"] = source_url
    return check_id


def get_check(db_path: str, check_id: int,
              user_id: Optional[int] = None) -> Optional[dict[str, Any]]:
    """Fetch one saved check by id. With user_id, only the owner's
    check is returned (per-user isolation)."""
    with get_db(db_path) as connection:
        if user_id is None:
            row = connection.execute(
                "SELECT * FROM checks WHERE id = ?", (check_id,)
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT * FROM checks WHERE id = ? AND user_id = ?",
                (check_id, user_id),
            ).fetchone()
    return dict(row) if row else None


def recent_history(db_path: str, limit: int = 20,
                   user_id: Optional[int] = None) -> list[dict[str, Any]]:
    """Latest checks for one user, newest first."""
    with get_db(db_path) as connection:
        rows = connection.execute(
            """
            SELECT id, created_at, source, source_url, text_snippet, verdict,
                   confidence, fake_probability, real_probability, feedback
            FROM checks WHERE (? IS NULL OR user_id = ?)
            ORDER BY id DESC LIMIT ?
            """,
            (user_id, user_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def statistics(db_path: str,
               user_id: Optional[int] = None) -> dict[str, Any]:
    """Totals for the stats strip on the home page."""
    with get_db(db_path) as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(verdict = 'fake') AS fake_count,
                   SUM(verdict = 'real') AS real_count,
                   AVG(confidence) AS avg_confidence,
                   SUM(feedback IS NOT NULL) AS feedback_total,
                   SUM(feedback = 'correct') AS feedback_correct
            FROM checks
            WHERE (? IS NULL OR user_id = ?)
            """,
            (user_id, user_id),
        ).fetchone()
    feedback_total = row["feedback_total"] or 0
    feedback_correct = row["feedback_correct"] or 0
    return {
        "total_checks": row["total"] or 0,
        "fake_count": row["fake_count"] or 0,
        "real_count": row["real_count"] or 0,
        "avg_confidence": (
            round(row["avg_confidence"], 2) if row["avg_confidence"] else None
        ),
        "feedback_total": feedback_total,
        "feedback_correct": feedback_correct,
        "feedback_accuracy": (
            round(feedback_correct / feedback_total * 100, 2)
            if feedback_total else None
        ),
    }


def save_feedback(db_path: str, check_id: int, correct: bool,
                  user_id: Optional[int] = None) -> bool:
    """Store feedback for analysis (no auto-retraining). False if check id unknown."""
    feedback = "correct" if correct else "incorrect"
    with get_db(db_path) as connection:
        cursor = connection.execute(
            "UPDATE checks SET feedback = ?, feedback_at = ? "
            "WHERE id = ? AND (? IS NULL OR user_id = ?)",
            (feedback,
             datetime.now(timezone.utc).isoformat(timespec="seconds"),
             check_id, user_id, user_id),
        )
        return cursor.rowcount > 0


def save_live_check(db_path: str, check_id: int, summary_json: str,
                    user_id: Optional[int] = None) -> bool:
    """Attach a live web-check summary (JSON text) to a saved check."""
    with get_db(db_path) as connection:
        cursor = connection.execute(
            "UPDATE checks SET live_check = ? "
            "WHERE id = ? AND (? IS NULL OR user_id = ?)",
            (summary_json, check_id, user_id, user_id),
        )
        return cursor.rowcount > 0
