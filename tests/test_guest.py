"""Guest check tests: text, link and file; nothing saved."""

import io
import sys
import zipfile
import zlib
from pathlib import Path

import pytest
from flask.testing import FlaskClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.constants import EXAMPLE_FAKE, EXAMPLE_REAL  # noqa: E402
from app.services import live_check as live_service  # noqa: E402
from app.services import url_extract  # noqa: E402


class AuthClient(FlaskClient):
    csrf_token_value = None

    def open(self, *args, **kwargs):
        if kwargs.get("method", "GET").upper() == "POST" \
                and self.csrf_token_value:
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-CSRFToken", self.csrf_token_value)
            kwargs["headers"] = headers
        return super().open(*args, **kwargs)


@pytest.fixture()
def guest(tmp_path):
    flask_app = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "test-history.db"),
    })
    flask_app.test_client_class = AuthClient
    with flask_app.test_client() as client:
        yield client


def csrf(client):
    token = client.get("/api/v1/csrf-token").get_json()["csrf_token"]
    client.csrf_token_value = token
    return token


def test_guest_home_shows_text_link_file_tabs(guest):
    response = guest.get("/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "Is this news real or fake?" in page and "Checking as guest" in page
    for element_id in ("tab-text", "tab-url", "tab-batch", "url-form",
                       "batch-form", "file-mode", "fetched-article",
                       "fetch-error", "paste-fallback-btn", "file-error"):
        assert f'id="{element_id}"' in page, element_id
    assert ">Text</button>" in page and ">Link</button>" in page
    assert ">Article File</button>" in page
    assert 'id="history"' not in page  # history stays login-only
    # File limits are stated before the choose-file control.
    assert page.index("file-limits") < page.index('id="batch-file"')
    assert "up to 1 MB" in page and "20" in page
    assert "Choose an article file" in page
    assert ".pdf" in page and ".docx" in page
    assert 'value="single" selected' in page  # article primary
    # Fetched-article provenance sits before the verdict in the DOM.
    assert page.index('id="fetched-article"') < page.index('id="verdict-box"')
    assert "Could not fetch that link" in page
    assert "No verdict was produced" in page


def test_guest_predict_exact_and_not_saved(guest):
    csrf(guest)
    fake = guest.post("/api/v1/predict", json={"text": EXAMPLE_FAKE})
    assert fake.status_code == 200
    data = fake.get_json()
    assert data["confidence"] == 89.58
    assert data["guest"] is True and data["saved"] is False
    assert "id" not in data
    real = guest.post("/api/v1/predict", json={"text": EXAMPLE_REAL})
    assert real.get_json()["confidence"] == 97.35
    # Registering afterwards shows an empty history: nothing was saved.
    guest.post("/register", data={
        "name": "Guest Tester", "email": "guest@example.com",
        "password": "guest-pass-123", "consent": "on",
        "csrf_token": guest.csrf_token_value})
    history = guest.get("/api/v1/history").get_json()["history"]
    assert history == []


def test_guest_form_predict_works(guest):
    csrf(guest)
    response = guest.post("/predict", data={"text": EXAMPLE_FAKE})
    assert response.status_code == 200
    assert b"89.58% confidence" in response.data
    assert b"Checking as guest" in response.data


def test_guest_predict_still_needs_csrf(guest):
    response = guest.post("/api/v1/predict", json={"text": EXAMPLE_FAKE})
    assert response.status_code == 400


def test_guest_login_only_endpoints_401(guest):
    csrf(guest)
    assert guest.get("/api/v1/history").status_code == 401
    assert guest.get("/api/v1/stats").status_code == 401
    assert guest.post("/api/v1/live-check",
                      json={"text": EXAMPLE_FAKE}).status_code == 401
    assert guest.post("/api/v1/feedback",
                      json={"id": 1, "correct": True}).status_code == 401
    assert guest.post("/api/v1/report", json={"id": 1}).status_code == 401
    assert guest.get("/api/v1/report/1").status_code == 401


def test_guest_rate_limit_is_stricter(guest):
    csrf(guest)
    for _ in range(10):
        assert guest.post("/api/v1/predict",
                          json={"text": EXAMPLE_FAKE}).status_code == 200
    assert guest.post("/api/v1/predict",
                      json={"text": EXAMPLE_FAKE}).status_code == 429


def _register(guest):
    csrf(guest)
    guest.post("/register", data={
        "name": "Guest Tester", "email": "guest2@example.com",
        "password": "guest-pass-123", "consent": "on",
        "csrf_token": guest.csrf_token_value})
    csrf(guest)


def _mock_article(monkeypatch, text=EXAMPLE_REAL):
    monkeypatch.setattr(url_extract, "fetch_url_text", lambda url, limit: ({
        "title": "Council Budget Report", "text": text,
        "final_url": "https://www.example.com/news/budget",
        "domain": "www.example.com", "published_date": "2026-12-01",
        "extract": text[:120]}, None))


def test_guest_link_check_metadata_and_not_saved(guest, monkeypatch):
    csrf(guest)
    _mock_article(monkeypatch)
    response = guest.post("/api/v1/predict-url",
                          json={"url": "https://example.com/budget"})
    assert response.status_code == 200
    data = response.get_json()
    assert data["confidence"] == 97.35 and data["verdict"] == "real"
    assert data["guest"] is True and data["saved"] is False
    assert "id" not in data
    # Provenance shown before the verdict in the UI.
    assert data["article_title"] == "Council Budget Report"
    assert data["article_final_url"] == \
        "https://www.example.com/news/budget"
    assert data["article_domain"] == "www.example.com"
    assert data["article_published_date"] == "2026-12-01"
    assert data["article_extract"].startswith("The municipal council")
    _register(guest)
    assert guest.get("/api/v1/history").get_json()["history"] == []


def test_guest_link_auto_live_check(tmp_path, monkeypatch):
    flask_app = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "live.db"),
        "LIVE_CHECK_AUTO": True})
    flask_app.test_client_class = AuthClient
    _mock_article(monkeypatch)
    calls = []
    monkeypatch.setattr(live_service, "search_web", lambda q: (
        calls.append(q) or ([{
            "title": "Story", "url": "https://reuters.com/x",
            "domain": "reuters.com", "snippet": "Coverage.",
            "source_type": "trusted"}], None)))
    with flask_app.test_client() as client:
        csrf(client)
        data = client.post(
            "/api/v1/predict-url",
            json={"url": "https://example.com/budget"}).get_json()
    assert len(calls) == 1  # automatic, no extra click
    assert data["live_check"]["status"] == "ok"
    assert data["combined_assessment"]["category"] == "sources_support"
    assert data["guest"] is True and data["saved"] is False


def test_guest_link_fetch_failure_no_verdict(guest, monkeypatch):
    csrf(guest)
    monkeypatch.setattr(url_extract, "fetch_url_text", lambda url, limit: (
        None, "Could not open that link. You can paste the article "
              "text instead."))
    response = guest.post("/api/v1/predict-url",
                          json={"url": "https://example.com/gone"})
    assert response.status_code == 400
    data = response.get_json()
    assert "paste" in data["error"]
    assert "verdict" not in data and "confidence" not in data


def test_guest_link_ssrf_blocked(guest):
    csrf(guest)
    # Five guest attempts (the guest cap); exhaustive SSRF list runs
    # as login in test_app/test_security_attacks.
    for url in ["http://localhost/admin",
                "http://169.254.169.254/latest/",
                "file:///etc/passwd",
                "https://user:pass@example.com/news",
                "https://example.com:8080/news"]:
        response = guest.post("/api/v1/predict-url", json={"url": url})
        assert response.status_code == 400, url
        assert "verdict" not in response.get_json()


def test_url_extract_final_url_domain_date(monkeypatch):
    html = (
        '<html><head><title>Budget Story</title>'
        '<meta property="article:published_time" '
        'content="2026-11-30T10:00:00+05:30"></head><body>'
        "<p>The municipal council in Pune reported the annual budget "
        "for road repairs and water supply. The statement included "
        "figures gathered from 240 records and said a review would "
        "follow.</p></body></html>")

    class FakeResponse:
        def __init__(self, status, headers, body=b""):
            self.status_code = status
            self.headers = headers
            self.encoding = "utf-8"
            self._body = body

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size=8192):
            yield self._body

    responses = [
        FakeResponse(302, {"Location": "https://www.example.com/final"}),
        FakeResponse(200, {"Content-Type": "text/html"}, html.encode()),
    ]
    monkeypatch.setattr(url_extract, "validate_public_url", lambda u: None)
    monkeypatch.setattr(url_extract.requests, "get",
                        lambda *a, **k: responses.pop(0))
    article, error = url_extract.fetch_url_text(
        "https://example.com/start", 20000)
    assert error is None
    assert article["final_url"] == "https://www.example.com/final"
    assert article["domain"] == "www.example.com"
    assert article["published_date"] == "2026-11-30"
    assert article["title"] == "Budget Story"
    assert article["extract"].startswith("The municipal council")


def test_guest_link_rate_limit_5_per_minute(guest, monkeypatch):
    csrf(guest)
    _mock_article(monkeypatch)
    for _ in range(5):
        assert guest.post(
            "/api/v1/predict-url",
            json={"url": "https://example.com/budget"}).status_code == 200
    assert guest.post(
        "/api/v1/predict-url",
        json={"url": "https://example.com/budget"}).status_code == 429


def _upload(guest, filename, raw, mode=None):
    data = {"file": (io.BytesIO(raw), filename)}
    if mode:
        data["mode"] = mode
    return guest.post("/api/v1/batch", data=data,
                      content_type="multipart/form-data")


def test_guest_file_batch_table_csv_and_not_saved(guest):
    csrf(guest)
    txt = (EXAMPLE_FAKE + "\n" + EXAMPLE_REAL + "\ntoo short\n").encode()
    response = _upload(guest, "news.txt", txt)
    assert response.status_code == 200
    data = response.get_json()
    assert data["guest"] is True and data["saved"] is False
    assert data["max_rows"] == 20 and data["mode"] == "batch"
    assert data["total"] == 3 and data["error_count"] == 1
    assert data["results"][0]["confidence"] == 89.58
    assert data["results"][1]["confidence"] == 97.35
    assert all("id" not in row for row in data["results"])
    # Per-row error carries its reason.
    assert data["results"][2]["row"] == 3
    assert data["results"][2]["error"]
    # CSV download works for guests, formula injection neutralised.
    csv_response = guest.post(
        "/api/v1/batch?format=csv",
        json={"texts": ["=2+5 " + EXAMPLE_FAKE]})
    assert csv_response.status_code == 200
    assert "'=2+5" in csv_response.get_data(as_text=True)
    _register(guest)
    assert guest.get("/api/v1/history").get_json()["history"] == []


def test_guest_file_single_story_txt_and_csv(guest):
    csrf(guest)
    # Multi-line .txt is ONE story in single mode, demo exact.
    story = EXAMPLE_FAKE.replace(". The reported", ".\n\nThe reported")
    response = _upload(guest, "story.txt", story.encode(), mode="single")
    assert response.status_code == 200
    data = response.get_json()
    assert data["confidence"] == 89.58 and data["mode"] == "single"
    assert data["guest"] is True and data["saved"] is False
    assert "id" not in data and data["extracted_text"]
    csv_data = ('text\n"' + EXAMPLE_REAL + '"\n').encode()
    response = _upload(guest, "story.csv", csv_data, mode="single")
    assert response.get_json()["confidence"] == 97.35


def test_guest_file_row_cap_20_login_100(guest):
    csrf(guest)
    too_many = guest.post("/api/v1/batch",
                          json={"texts": [EXAMPLE_FAKE] * 21})
    assert too_many.status_code == 400
    assert "20" in too_many.get_json()["error"]
    txt = ("\n".join([EXAMPLE_FAKE] * 21)).encode()
    assert _upload(guest, "news.txt", txt).status_code == 400
    _register(guest)
    ok = guest.post("/api/v1/batch", json={"texts": [EXAMPLE_FAKE] * 21})
    assert ok.status_code == 200 and ok.get_json()["max_rows"] == 100
    assert ok.get_json()["saved"] is True
    assert all("id" in row for row in ok.get_json()["results"])


def test_guest_file_upload_abuse_rejected(guest):
    csrf(guest)
    # Three guest attempts (the guest cap), covering batch + single;
    # the exhaustive renamed-binary list runs as login in
    # test_security_attacks.
    attacks = [
        ("news.txt", b"MZ\x90\x00" + b"A" * 200, None),
        ("news.txt", b"<html><body><script>alert(1)</script></body></html>",
         "single"),
        ("news.txt.exe", EXAMPLE_FAKE.encode(), None),
    ]
    for filename, raw, mode in attacks:
        response = _upload(guest, filename, raw, mode=mode)
        assert response.status_code == 400, (filename, mode)


def test_guest_file_oversized_and_bad_mode(guest):
    csrf(guest)
    oversized = _upload(guest, "news.txt", b"a " * (600 * 1024))
    assert oversized.status_code in (400, 413)
    assert _upload(guest, "news.txt", EXAMPLE_FAKE.encode(),
                   mode="bogus").status_code == 400
    assert guest.post("/api/v1/batch", data={"mode": "single"},
                      content_type="multipart/form-data").status_code == 400


def test_guest_file_rate_limit_3_per_minute(guest):
    csrf(guest)
    for _ in range(3):
        assert _upload(guest, "news.txt",
                       (EXAMPLE_FAKE + "\n").encode()).status_code == 200
    assert _upload(guest, "news.txt",
                   (EXAMPLE_FAKE + "\n").encode()).status_code == 429


def test_login_link_and_file_saved(guest, monkeypatch):
    _register(guest)
    _mock_article(monkeypatch)
    data = guest.post("/api/v1/predict-url",
                      json={"url": "https://example.com/budget"}).get_json()
    assert data["saved"] is True and data["guest"] is False
    assert data["id"] >= 1 and data["confidence"] == 97.35
    single = _upload(guest, "story.txt", EXAMPLE_FAKE.encode(),
                     mode="single").get_json()
    assert single["saved"] is True and single["id"] >= 1
    assert single["confidence"] == 89.58
    history = guest.get("/api/v1/history").get_json()["history"]
    assert [row["source"] for row in history] == ["file", "url"]


def test_invalid_bearer_does_not_downgrade_to_guest(guest, monkeypatch):
    csrf(guest)
    _mock_article(monkeypatch)
    headers = {"Authorization": "Bearer not-a-real-token"}
    assert guest.post("/api/v1/predict-url", headers=headers,
                      json={"url": "https://example.com/x"}
                      ).status_code == 401
    assert guest.post("/api/v1/batch", headers=headers,
                      json={"texts": [EXAMPLE_FAKE]}).status_code == 401


def test_login_link_ssrf_exhaustive(guest):
    _register(guest)
    for url in ["http://localhost./admin", "http://127.0.0.1:5000/",
                "http://192.168.1.1/router", "http://10.0.0.5/",
                "http://[::1]/", "ftp://example.com/news",
                "http://example.com:22/", "not-a-url", ""]:
        response = guest.post("/api/v1/predict-url", json={"url": url})
        assert response.status_code == 400, url


def _docx(paragraphs, extra=None, content_types=None, document_xml=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml", content_types or (
                '<?xml version="1.0"?><Types><Override '
                'PartName="/word/document.xml" ContentType="application/'
                'vnd.openxmlformats-officedocument.wordprocessingml.'
                'document.main+xml"/></Types>'))
        if document_xml is None:
            body = "".join(
                f"<w:p><w:r><w:t>{para}</w:t></w:r></w:p>"
                for para in paragraphs)
            document_xml = (
                '<?xml version="1.0"?>'
                '<w:document xmlns:w="urn:wordprocessingml">'
                f"<w:body>{body}</w:body></w:document>")
        archive.writestr("word/document.xml", document_xml)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _pdf(text, extra=b""):
    escaped = text.replace("\\", "\\\\").replace(
        "(", "\\(").replace(")", "\\)")
    content = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
    compressed = zlib.compress(content)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n"
        % len(compressed) + compressed + b"\nendstream",
    ]
    out = b"%PDF-1.4\n" + extra
    for number, obj in enumerate(objects, 1):
        out += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    return out + b"trailer << /Root 1 0 R >>\n%%EOF"


def test_guest_article_file_docx_and_pdf_exact(guest):
    csrf(guest)
    response = _upload(guest, "article.docx", _docx([EXAMPLE_FAKE]),
                       mode="single")
    assert response.status_code == 200
    data = response.get_json()
    assert data["confidence"] == 89.58 and data["guest"] is True
    assert data["saved"] is False and "id" not in data
    response = _upload(guest, "article.pdf", _pdf(EXAMPLE_REAL),
                       mode="single")
    assert response.status_code == 200
    data = response.get_json()
    assert data["confidence"] == 97.35 and data["verdict"] == "real"
    assert data["extracted_text"].startswith("The municipal council")


def test_guest_article_file_docx_abuse_rejected(guest):
    csrf(guest)
    # Macro part, macroEnabled content type, renamed text: 3 attempts.
    macro = _upload(guest, "article.docx", _docx(
        [EXAMPLE_FAKE], {"word/vbaProject.bin": b"MZ\x90\x00"}),
        mode="single")
    assert macro.status_code == 400
    assert "macro" in macro.get_json()["error"]
    macro_ct = _upload(guest, "article.docx", _docx(
        [EXAMPLE_FAKE], content_types=(
            '<?xml version="1.0"?><Types><Override '
            'ContentType="application/vnd.ms-word.document.'
            'macroEnabled.main+xml"/></Types>')), mode="single")
    assert macro_ct.status_code == 400
    renamed = _upload(guest, "article.docx", EXAMPLE_FAKE.encode(),
                      mode="single")
    assert renamed.status_code == 400


def test_guest_article_file_docx_zip_bomb_and_xxe(guest):
    csrf(guest)
    # Highly compressible huge document.xml inside a small upload.
    bomb_xml = ('<?xml version="1.0"?><w:document xmlns:w="urn:x">'
                "<w:body><w:p><w:r><w:t>" + "a " * (2 * 1024 * 1024) +
                "</w:t></w:r></w:p></w:body></w:document>")
    bomb = _docx([], document_xml=bomb_xml)
    assert len(bomb) < 1024 * 1024
    assert _upload(guest, "article.docx", bomb,
                   mode="single").status_code == 400
    xxe = _docx([], document_xml=(
        '<?xml version="1.0"?><!DOCTYPE w:document '
        '[<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<w:document xmlns:w="urn:x"><w:body><w:p><w:r>'
        "<w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"))
    assert _upload(guest, "article.docx", xxe,
                   mode="single").status_code == 400
    not_word = io.BytesIO()
    with zipfile.ZipFile(not_word, "w") as archive:
        archive.writestr("hello.txt", EXAMPLE_FAKE)
    assert _upload(guest, "article.docx", not_word.getvalue(),
                   mode="single").status_code == 400


def test_guest_article_file_pdf_abuse_rejected(guest):
    csrf(guest)
    active = _upload(guest, "article.pdf", _pdf(
        EXAMPLE_FAKE, extra=b"<< /OpenAction 1 /JavaScript 2 >>\n"),
        mode="single")
    assert active.status_code == 400
    assert "verdict" not in active.get_json()
    scanned = _upload(guest, "article.pdf", _pdf("short"),
                      mode="single")
    assert scanned.status_code == 400
    assert "paste" in scanned.get_json()["error"]
    renamed = _upload(guest, "article.pdf", EXAMPLE_FAKE.encode(),
                      mode="single")
    assert renamed.status_code == 400


def test_article_formats_rejected_in_batch_mode(guest):
    csrf(guest)
    for filename, raw in [("article.pdf", _pdf(EXAMPLE_FAKE)),
                          ("article.docx", _docx([EXAMPLE_FAKE]))]:
        response = _upload(guest, filename, raw)  # batch is default
        assert response.status_code == 400
        assert "single" in response.get_json()["error"].lower()


def test_login_article_file_docx_saved(guest):
    _register(guest)
    data = _upload(guest, "article.docx", _docx([EXAMPLE_REAL]),
                   mode="single").get_json()
    assert data["saved"] is True and data["id"] >= 1
    assert data["confidence"] == 97.35
    history = guest.get("/api/v1/history").get_json()["history"]
    assert history[0]["source"] == "file"
