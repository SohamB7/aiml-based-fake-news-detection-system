"""Admin role tests: guard, ADMIN_EMAILS seed, CLI, mass assignment."""

import sqlite3
import sys
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from werkzeug.security import generate_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.constants import EXAMPLE_FAKE, EXAMPLE_REAL  # noqa: E402
from app.services import auth  # noqa: E402

PASSWORD = "TestPass123"
ADMIN_API = ["/api/v1/admin/users", "/api/v1/admin/stats",
             "/api/v1/admin/feedback"]


class AuthClient(FlaskClient):
    csrf_token_value = None

    def open(self, *args, **kwargs):
        if kwargs.get("method", "GET").upper() == "POST" \
                and self.csrf_token_value:
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-CSRFToken", self.csrf_token_value)
            kwargs["headers"] = headers
        return super().open(*args, **kwargs)


def make_app(tmp_path, **overrides):
    config = {"DATABASE_PATH": str(tmp_path / "test-history.db")}
    config.update(overrides)
    flask_app = create_app("testing", config)
    flask_app.test_client_class = AuthClient
    return flask_app


def csrf(client):
    token = client.get("/api/v1/csrf-token").get_json()["csrf_token"]
    client.csrf_token_value = token
    return token


def register(client, email="user@example.com", name="Test User", **extra):
    csrf(client)
    data = {"name": name, "email": email, "password": PASSWORD, "consent": "on",
            "csrf_token": client.csrf_token_value}
    data.update(extra)
    response = client.post("/register", data=data)
    if response.status_code == 302:
        csrf(client)  # session regenerated on login
    return response


def login(client, email="user@example.com"):
    csrf(client)
    response = client.post("/login", data={
        "email": email, "password": PASSWORD, "consent": "on",
        "csrf_token": client.csrf_token_value})
    if response.status_code == 302:
        csrf(client)
    return response


def db_row(app, email):
    db = sqlite3.connect(app.config["DATABASE_PATH"])
    db.row_factory = sqlite3.Row
    row = db.execute(
        "SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    db.close()
    return row


@pytest.fixture()
def app(tmp_path):
    return make_app(tmp_path)


def test_guest_admin_page_redirects_and_api_401(app):
    guest = app.test_client()
    response = guest.get("/admin")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    assert "next=/admin" in response.headers["Location"]
    for path in ADMIN_API:
        response = guest.get(path)
        assert response.status_code == 401, path
        assert "password_hash" not in response.get_data(as_text=True)


def test_normal_user_403_everywhere_and_no_nav_link(app):
    with app.test_client() as client:
        # Mass assignment attempt at registration must be ignored.
        response = register(client, role="admin", is_admin="1",
                            is_staff="true")
        assert response.status_code == 302
        assert client.get("/admin").status_code == 403
        for path in ADMIN_API:
            assert client.get(path).status_code == 403, path
        for page in ("/", "/about"):
            assert b'href="/admin"' not in client.get(page).data, page
    assert db_row(app, "user@example.com")["is_admin"] == 0


def test_mass_assignment_on_other_posts_grants_nothing(app):
    with app.test_client() as client:
        register(client)
        # Profile-style post (change password) carrying role fields.
        response = client.post("/change-password", data={
            "current_password": PASSWORD, "new_password": PASSWORD,
            "confirm_password": PASSWORD,
            "is_admin": "1", "role": "admin",
            "csrf_token": client.csrf_token_value})
        assert response.status_code == 200
        # Token issue carrying role fields; token itself has no role.
        client.csrf_token_value = None
        token = client.post("/api/v1/auth/token", json={
            "email": "user@example.com", "password": PASSWORD, "consent": "on",
            "role": "admin", "is_admin": True}).get_json()["access_token"]
        assert client.get("/admin").status_code == 403
    with app.test_client() as api_client:
        headers = {"Authorization": f"Bearer {token}"}
        for path in ADMIN_API:
            assert api_client.get(path, headers=headers).status_code == 403
    assert db_row(app, "user@example.com")["is_admin"] == 0


def test_admin_via_admin_emails_on_register(tmp_path):
    app = make_app(
        tmp_path,
        ADMIN_EMAILS=" Lead@Example.com , second@example.com ")
    with app.test_client() as admin:
        register(admin, email="lead@example.com", name="Lead User")
        assert admin.get("/admin").status_code == 200
        assert b'href="/admin"' in admin.get("/").data
        # A check plus feedback, so stats and the queue have content.
        data = admin.post("/api/v1/predict",
                          json={"text": EXAMPLE_FAKE}).get_json()
        assert data["confidence"] == 89.58
        assert admin.post("/api/v1/feedback", json={
            "id": data["id"], "correct": True}).status_code == 200
        real = admin.post("/api/v1/predict",
                          json={"text": EXAMPLE_REAL}).get_json()
        assert real["confidence"] == 97.35

        users = admin.get("/api/v1/admin/users").get_json()["users"]
        assert len(users) == 1
        assert users[0]["email"] == "lead@example.com"
        assert users[0]["is_admin"] is True
        assert set(users[0]) == {"id", "name", "email", "created_at",
                                 "last_login", "is_admin"}

        stats = admin.get("/api/v1/admin/stats").get_json()
        assert stats["total_users"] == 1
        assert stats["admin_users"] == 1
        assert stats["total_checks"] == 2
        assert stats["feedback_total"] == 1
        assert stats["feedback_correct"] == 1

        queue = admin.get("/api/v1/admin/feedback").get_json()["feedback"]
        assert len(queue) == 1
        assert queue[0]["feedback"] == "correct"
        assert queue[0]["user_email"] == "lead@example.com"

        panel = admin.get("/admin").get_data(as_text=True)
        assert "Lead User" in panel and "lead@example.com" in panel
        # The stored hash must never reach any admin response.
        stored_hash = db_row(app, "lead@example.com")["password_hash"]
        for path in ["/admin"] + ADMIN_API:
            body = admin.get(path).get_data(as_text=True)
            assert "password_hash" not in body, path
            assert stored_hash not in body, path
    assert db_row(app, "lead@example.com")["is_admin"] == 1


def test_admin_emails_promotion_on_login(tmp_path):
    # Registered before the seed existed: still a normal user.
    app = make_app(tmp_path)
    with app.test_client() as client:
        register(client, email="member@example.com", name="Member User")
        assert client.get("/admin").status_code == 403
    assert db_row(app, "member@example.com")["is_admin"] == 0

    # Operator adds the email to ADMIN_EMAILS and restarts: the next
    # login promotes the existing account.
    seeded = make_app(tmp_path, ADMIN_EMAILS="member@example.com")
    with seeded.test_client() as client:
        assert login(client, email="member@example.com").status_code == 302
        assert client.get("/admin").status_code == 200
        for path in ADMIN_API:
            assert client.get(path).status_code == 200, path
    assert db_row(seeded, "member@example.com")["is_admin"] == 1


def test_cli_promote_and_demote(app):
    with app.test_client() as client:
        register(client, email="member@example.com", name="Member User")
        assert client.get("/admin").status_code == 403

        runner = app.test_cli_runner()
        result = runner.invoke(
            args=["promote-admin", "member@example.com"])
        assert result.exit_code == 0, result.output
        # Same live session: authorization reads the database.
        assert client.get("/admin").status_code == 200

        result = runner.invoke(args=["demote-admin", "member@example.com"])
        assert result.exit_code == 0, result.output
        assert client.get("/admin").status_code == 403

        result = runner.invoke(args=["promote-admin", "ghost@example.com"])
        assert result.exit_code != 0
    assert db_row(app, "member@example.com")["is_admin"] == 0


def test_admin_token_works_normal_token_does_not(tmp_path):
    app = make_app(tmp_path, ADMIN_EMAILS="lead@example.com")
    with app.test_client() as client:
        register(client, email="lead@example.com", name="Lead User")
        client.csrf_token_value = None
        token = client.post("/api/v1/auth/token", json={
            "email": "lead@example.com",
            "password": PASSWORD}).get_json()["access_token"]
    with app.test_client() as api_client:
        headers = {"Authorization": f"Bearer {token}"}
        for path in ADMIN_API:
            assert api_client.get(path, headers=headers).status_code == 200


def test_existing_database_migrates_is_admin_default_false(tmp_path):
    db_path = tmp_path / "old.db"
    db = sqlite3.connect(db_path)
    db.execute("""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL, created_at TEXT NOT NULL,
            last_login TEXT, failed_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT)""")
    db.execute(
        "INSERT INTO users (name, email, password_hash, created_at) "
        "VALUES (?, ?, ?, ?)",
        ("Old User", "old@example.com", generate_password_hash(PASSWORD),
         "2026-01-01T00:00:00+00:00"))
    db.commit()
    db.close()

    app = create_app("testing", {"DATABASE_PATH": str(db_path)})
    app.test_client_class = AuthClient
    db = sqlite3.connect(db_path)
    columns = {row[1]: row for row in db.execute("PRAGMA table_info(users)")}
    assert "is_admin" in columns
    assert db.execute(
        "SELECT is_admin FROM users WHERE email = 'old@example.com'"
    ).fetchone()[0] == 0
    db.close()

    with app.test_client() as client:
        assert login(client, email="old@example.com").status_code == 302
        assert client.get("/admin").status_code == 403


def test_parse_admin_emails():
    assert auth.parse_admin_emails(None) == set()
    assert auth.parse_admin_emails("") == set()
    assert auth.parse_admin_emails(
        " A@Example.com,not-an-email, b@example.com ,,") == {
            "a@example.com", "b@example.com"}
    assert auth.parse_admin_emails(["C@Example.com"]) == {"c@example.com"}
