"""Launch checklist: OG image, FAQ, honeypot, success states, titles."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402

PASSWORD = "Str0ngPass99"


def make_client(tmp_path, **overrides):
    config = {"DATABASE_PATH": str(tmp_path / "test-history.db")}
    config.update(overrides)
    return create_app("testing", config).test_client()


def csrf(client):
    token = client.get("/api/v1/csrf-token").get_json()["csrf_token"]
    client.csrf_token_value = token
    return token


def test_og_preview_image_meta_and_file(tmp_path):
    client = make_client(tmp_path)
    body = client.get("/").get_data(as_text=True)
    assert ('property="og:image" '
            'content="http://localhost/static/og-image.png"') in body
    assert 'property="og:image:width" content="1200"' in body
    assert 'property="og:image:alt"' in body
    assert 'name="twitter:image"' in body
    image = client.get("/static/og-image.png")
    assert image.status_code == 200
    assert image.mimetype == "image/png"


def test_unique_titles_and_descriptions(tmp_path):
    client = make_client(tmp_path)
    titles, descriptions = [], []
    for path in ("/", "/about", "/privacy", "/terms", "/login",
                 "/register", "/no-such-page"):
        body = client.get(path).get_data(as_text=True)
        titles.append(re.search(r"<title>(.*?)</title>", body).group(1))
        descriptions.append(re.search(
            r'name="description" content="(.*?)"', body).group(1))
    assert len(set(titles)) == len(titles)
    assert len(set(descriptions)) == len(descriptions)


def test_custom_404(tmp_path):
    response = make_client(tmp_path).get("/no-such-page")
    assert response.status_code == 404
    assert "Page not found" in response.get_data(as_text=True)


def test_about_faq_real_questions_no_testimonials(tmp_path):
    body = make_client(tmp_path).get("/about").get_data(as_text=True)
    assert "Frequently asked questions" in body
    assert "Do I need an account to check news?" in body
    assert "What does the confidence percentage mean?" in body
    lowered = body.lower()
    for fake in ("testimonial", "what our users say", "5-star",
                 "trusted by"):
        assert fake not in lowered


def test_honeypot_blocks_register_and_login(tmp_path):
    client = make_client(tmp_path)
    for path in ("/register", "/login"):
        body = client.get(path).get_data(as_text=True)
        assert 'name="company_website"' in body
    csrf(client)
    response = client.post("/register", data={
        "name": "Bot", "email": "bot@example.com",
        "password": PASSWORD, "consent": "on",
        "company_website": "http://spam.example",
        "csrf_token": client.csrf_token_value})
    assert response.status_code == 200  # not redirected: no account
    assert "Something went wrong" in response.get_data(as_text=True)
    csrf(client)
    response = client.post("/login", data={
        "email": "bot@example.com", "password": PASSWORD,
        "company_website": "filled-by-bot",
        "csrf_token": client.csrf_token_value})
    assert response.status_code == 200
    assert "Something went wrong" in response.get_data(as_text=True)


def test_register_success_message_shown_once(tmp_path):
    client = make_client(tmp_path)
    csrf(client)
    response = client.post("/register", data={
        "name": "Test User", "email": "new@example.com",
        "password": PASSWORD, "consent": "on",
        "csrf_token": client.csrf_token_value})
    assert response.status_code == 302
    home = client.get("/").get_data(as_text=True)
    assert "Account created. You are logged in" in home
    again = client.get("/").get_data(as_text=True)
    assert "Account created. You are logged in" not in again


def test_internal_links_resolve(tmp_path):
    client = make_client(tmp_path)
    seen = set()
    for path in ("/", "/about", "/privacy", "/terms", "/login",
                 "/register"):
        body = client.get(path).get_data(as_text=True)
        for href in re.findall(r'href="(/[^"#]*)"', body):
            seen.add(href.split("#")[0])
    for href in sorted(seen):
        if href.startswith("/static/"):
            continue
        assert client.get(href).status_code in (200, 302), href
