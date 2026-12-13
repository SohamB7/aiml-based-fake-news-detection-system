"""Launch stack: robots/sitemap, SEO meta, optional Umami/Sentry.

Run: py -m pytest tests/test_launch.py -v
Everything must work with no launch env vars set (the default).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.launch import init_sentry, umami_settings  # noqa: E402

UMAMI_ID = "123e4567-e89b-12d3-a456-426614174000"


def make_client(tmp_path, **overrides):
    config = {"DATABASE_PATH": str(tmp_path / "test-history.db")}
    config.update(overrides)
    return create_app("testing", config).test_client()


def test_robots_txt(tmp_path):
    response = make_client(tmp_path).get("/robots.txt")
    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    body = response.get_data(as_text=True)
    assert "User-agent: *" in body
    assert "Disallow: /admin" in body
    assert "Disallow: /api/" in body
    assert "Sitemap: http://localhost/sitemap.xml" in body


def test_sitemap_lists_public_pages_only(tmp_path):
    response = make_client(tmp_path).get("/sitemap.xml")
    assert response.status_code == 200
    assert "xml" in response.mimetype
    body = response.get_data(as_text=True)
    for path in ("/", "/about", "/privacy", "/terms"):
        assert f"<loc>http://localhost{path}</loc>" in body
    for path in ("/admin", "/login", "/register", "/change-password"):
        assert path not in body


def test_site_url_drives_canonical_robots_and_sitemap(tmp_path):
    client = make_client(tmp_path, SITE_URL="https://news.example.com/")
    home = client.get("/").get_data(as_text=True)
    assert ('<link rel="canonical" '
            'href="https://news.example.com/">') in home
    assert "Sitemap: https://news.example.com/sitemap.xml" in (
        client.get("/robots.txt").get_data(as_text=True))
    assert "<loc>https://news.example.com/about</loc>" in (
        client.get("/sitemap.xml").get_data(as_text=True))


def test_website_name_is_fake_news_detection_only(tmp_path):
    body = make_client(tmp_path).get("/").get_data(as_text=True)
    assert "<title>Fake News Detection</title>" in body
    assert "AIML-Based" not in body
    assert 'property="og:site_name" content="Fake News Detection"' in body


def test_seo_meta_on_public_page(tmp_path):
    body = make_client(tmp_path).get("/about").get_data(as_text=True)
    assert '<link rel="canonical" href="http://localhost/about">' in body
    assert 'property="og:title"' in body
    assert 'property="og:description"' in body
    assert 'property="og:url" content="http://localhost/about"' in body
    assert 'name="twitter:card" content="summary_large_image"' in body
    assert 'property="og:locale" content="en_IN"' in body
    assert 'name="twitter:image:alt"' in body
    assert 'type="application/ld+json"' in body
    assert '"@type": "WebApplication"' in body
    assert '"image": "http://localhost/static/og-image.png"' in body
    assert 'name="robots" content="noindex' not in body


def test_auth_pages_are_noindex(tmp_path):
    client = make_client(tmp_path)
    for path in ("/login", "/register"):
        body = client.get(path).get_data(as_text=True)
        assert 'name="robots" content="noindex, nofollow"' in body
        assert "application/ld+json" not in body


def test_no_analytics_or_verification_when_env_unset(tmp_path):
    response = make_client(tmp_path).get("/")
    body = response.get_data(as_text=True)
    assert "umami" not in body.lower()
    assert "google-site-verification" not in body
    csp = response.headers["Content-Security-Policy"]
    assert "script-src 'self';" in csp
    assert "connect-src 'self';" in csp
    assert "http" not in csp  # no third-party origin allowed


def test_umami_script_and_csp_when_configured(tmp_path):
    client = make_client(tmp_path, UMAMI_WEBSITE_ID=UMAMI_ID)
    response = client.get("/")
    body = response.get_data(as_text=True)
    assert 'src="https://cloud.umami.is/script.js"' in body
    assert f'data-website-id="{UMAMI_ID}"' in body
    csp = response.headers["Content-Security-Policy"]
    assert "script-src 'self' https://cloud.umami.is;" in csp
    assert "connect-src 'self' https://cloud.umami.is;" in csp


def test_umami_malformed_config_disables_analytics():
    # Bad id or non-https script URL: no tag, no CSP widening.
    assert umami_settings({"UMAMI_WEBSITE_ID": 'x"><script>'}) is None
    assert umami_settings({
        "UMAMI_WEBSITE_ID": UMAMI_ID,
        "UMAMI_SCRIPT_URL": "http://cloud.umami.is/script.js",
    }) is None
    assert umami_settings({}) is None
    settings = umami_settings({
        "UMAMI_WEBSITE_ID": UMAMI_ID,
        "UMAMI_SCRIPT_URL": "https://stats.example.com/script.js",
    })
    assert settings["origin"] == "https://stats.example.com"


def test_google_site_verification_meta_when_set(tmp_path):
    client = make_client(
        tmp_path, GOOGLE_SITE_VERIFICATION="test-token-123")
    body = client.get("/").get_data(as_text=True)
    assert ('name="google-site-verification" '
            'content="test-token-123"') in body


def test_whatsapp_share_link_uses_canonical_url(tmp_path):
    client = make_client(tmp_path, SITE_URL="https://news.example.com")
    body = client.get("/").get_data(as_text=True)
    assert "https://wa.me/?text=" in body
    # Jinja's urlencode encodes the colon but keeps slashes; either
    # form is a valid wa.me text parameter.
    assert "https%3A//news.example.com/" in body
    assert 'rel="noopener noreferrer"' in body


def test_sentry_off_without_dsn(tmp_path):
    app = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "test-history.db")})
    assert init_sentry(app) is False


def test_favicon_logo_links_and_files(tmp_path):
    from pathlib import Path
    client = make_client(tmp_path)
    body = client.get("/").get_data(as_text=True)
    for name in ("favicon.svg", "favicon.ico", "favicon-32.png", "favicon-16.png",
                 "apple-touch-icon.png", "site.webmanifest"):
        assert name in body
        assert client.get(f"/static/{name}").status_code == 200
    static = Path(__file__).resolve().parents[1] / "static"
    assert (static / "favicon.png").stat().st_size > 10000
    import struct
    def png_size(name):
        data = (static / name).read_bytes()[:24]
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        return struct.unpack(">II", data[16:24])
    assert png_size("favicon.png") == (512, 512)
    assert png_size("favicon-32.png") == (32, 32)
    assert png_size("favicon-16.png") == (16, 16)
    assert png_size("apple-touch-icon.png") == (180, 180)
    svg = (static / "favicon.svg").read_text()
    for colour in ("#00295D", "#FEF6D6", "#D92A2C", "#019357"):
        assert colour in svg
    assert "<image" not in svg
