"""Password UX: common rejection, toggle, meter, monospace."""
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import create_app  # noqa: E402
from app.services.auth import validate_password

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    app = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "test.db"),
        "TESTING": True,
    })
    client = app.test_client()
    token = client.get("/api/v1/csrf-token").get_json()["csrf_token"]
    client.environ_base["HTTP_X_CSRFTOKEN"] = token
    return client


@pytest.mark.parametrize("weak", [
    "password123", "qwerty123", "letmein99", "india123",
    "12345678", "abcdefgh", "aaaaaaaa1", "welcome2026",
])
def test_common_passwords_rejected_server_side(weak):
    assert "too common" in validate_password(weak)


def test_strong_password_accepted():
    assert validate_password("river-stone-42-lantern") is None


def test_register_rejects_common_password(client):
    response = client.post("/register", data={
        "name": "Test User", "email": "weak@example.com",
        "password": "password123", "consent": "on",
    })
    assert response.status_code == 200
    assert b"too common" in response.data


@pytest.mark.parametrize("page", ["/register", "/login"])
def test_password_ux_markup(client, page):
    html = client.get(page).get_data(as_text=True)
    assert "password-input" in html
    assert "data-password-toggle" in html
    assert "Show" in html


def test_register_has_calm_meter_and_rules(client):
    html = client.get("/register").get_data(as_text=True)
    assert "password-meter" in html
    assert "data-new-password" in html
    for rule in ("length", "letter", "number", "common"):
        assert f'data-rule="{rule}"' in html


def test_password_css_and_js():
    css = (ROOT / "static" / "style.css").read_text()
    js = (ROOT / "static" / "ui.js").read_text()
    assert "ui-monospace" in css
    assert "password-meter" in css
    assert "data-password-toggle" in js
    assert "isCommon" in js
    # Calm feedback: late state is amber, meter green when good.
    # Show/Hide button must never move on hover/touch: fixed width,
    # no scale press effect, transform only centres it vertically.
    assert "button.password-toggle:active:not(:disabled)" in css
    assert "translateY(-50%)" in css.split("button.password-toggle:active")[1].split("}")[0]
    assert ".password-message.is-late" in css
    assert "var(--amber-ink)" in css
