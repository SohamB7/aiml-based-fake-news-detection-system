"""Operator script: grant or remove the admin role by email.

Usage (account must already exist; register first):
    py manage_admin.py promote member@example.com
    py manage_admin.py demote member@example.com

Equivalent Flask commands:
    FLASK_APP=run.py flask promote-admin member@example.com
    FLASK_APP=run.py flask demote-admin member@example.com

This and the ADMIN_EMAILS server-environment seed (promotion on
register/login) are the only ways to grant admin. No admin email or
password is hardcoded in the project.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.config import _resolve_path, load_env_file  # noqa: E402
from app.services import auth  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in {"promote", "demote"}:
        print(__doc__.strip())
        return 2
    load_env_file()
    db_target = (os.environ.get("DATABASE_URL")
                 or _resolve_path(os.environ.get(
                     "DATABASE_PATH", "instance/history.db")))
    email = argv[2].strip().lower()
    granted = argv[1] == "promote"
    if not auth.set_admin(db_target, email, granted):
        print(f"No account with email {email}. Register first, "
              "then promote.")
        return 1
    print(f"Admin {'granted to' if granted else 'removed from'} {email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
