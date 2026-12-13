"""Regression tests for the approved 20-attacks audit fixes."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_supabase_rls_script_closes_data_api():
    sql = (ROOT / "supabase-rls.sql").read_text(encoding="utf-8")
    lowered = sql.lower()
    for table in ("users", "checks"):
        assert f"alter table public.{table} enable row level security" \
            in lowered
        assert f"revoke all on table public.{table} from anon, authenticated" \
            in lowered
    assert "security_invoker = true" in lowered
    assert "create policy" not in lowered


def test_cache_headers_block_cdn_replay(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT))
    from app import create_app

    client = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "test-history.db"),
    }).test_client()
    for path in ("/", "/login", "/api/v1/health", "/robots.txt"):
        response = client.get(path)
        assert response.headers["Cache-Control"] == "private, no-store", path
    static = client.get("/static/style.css")
    assert static.status_code == 200
    assert static.headers["Cache-Control"] == "public, max-age=3600"


def test_render_proxy_and_site_url_defaults():
    render = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert 'key: TRUSTED_PROXY_COUNT' in render
    assert 'value: "1"' in render
    assert "key: SITE_URL" in render
    deploy = (ROOT / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "`1` on Render alone, `2` with Cloudflare" in deploy
    assert "Required in production" in deploy


def test_gunicorn_exact_pin():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert '"gunicorn==23.0.0"' in dockerfile
    assert "gunicorn>=" not in dockerfile
    assert "-r requirements-optional.txt" in dockerfile
    deploy = (ROOT / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "gunicorn==23.0.0" in deploy


def test_pdf_extraction_budgets(monkeypatch):
    import sys
    sys.path.insert(0, str(ROOT))
    from app.services import article_extract

    many_pages = b"%PDF-1.4\n" + b"<< /Type /Page >>\n" * 101
    text, error = article_extract.extract_pdf_text(many_pages)
    assert text is None and "too many pages" in error

    oversized = b"%PDF-1.4\n" + b"x" * article_extract.MAX_UPLOAD_BYTES
    text, error = article_extract.extract_pdf_text(oversized)
    assert text is None and "safe limits" in error

    monkeypatch.setattr(
        article_extract, "_PDF_TIME_BUDGET_SECONDS", -1.0)
    content = b"BT (hello world this is a test article) Tj ET"
    raw = (b"%PDF-1.4\n<< /Type /Page >>\nstream\n" + content +
           b"\nendstream\n%%EOF")
    text, error = article_extract.extract_pdf_text(raw)
    assert text is None and "safe limits" in error
