"""Admin panel data: user list, site totals, feedback queue.

Read-only. Callers must pass require_admin first; nothing here checks
authorization. Password hashes are never selected.
"""

from typing import Any

from app.services import auth, history
from app.services.history import get_db


def admin_stats(db_path: str) -> dict[str, Any]:
    """Site-wide totals for the admin panel and admin stats API."""
    users = auth.list_users(db_path, limit=1000)
    stats = history.statistics(db_path)  # unscoped: every user
    with get_db(db_path) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS total_users, "
            "SUM(CASE WHEN is_admin THEN 1 ELSE 0 END) AS admin_users "
            "FROM users"
        ).fetchone()
        feedback_row = connection.execute(
            "SELECT "
            "SUM(CASE WHEN feedback = 'incorrect' THEN 1 ELSE 0 END) "
            "AS feedback_incorrect FROM checks"
        ).fetchone()
    stats.update({
        "total_users": int(row["total_users"] or 0),
        "admin_users": int(row["admin_users"] or 0),
        "listed_users": len(users),
        "feedback_incorrect": int(
            feedback_row["feedback_incorrect"] or 0),
    })
    return stats


def feedback_queue(db_path: str, limit: int = 50) -> list[dict[str, Any]]:
    """Latest user feedback, newest first, with the account named."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        limit = 50
    limit = max(1, min(limit, 200))
    with get_db(db_path) as connection:
        rows = connection.execute(
            """
            SELECT checks.id, checks.created_at, checks.feedback,
                   checks.feedback_at, checks.verdict,
                   checks.confidence, checks.text_snippet,
                   users.name AS user_name, users.email AS user_email
            FROM checks
            LEFT JOIN users ON users.id = checks.user_id
            WHERE checks.feedback IS NOT NULL
            ORDER BY checks.feedback_at DESC, checks.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
