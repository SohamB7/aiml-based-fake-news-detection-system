"""Test suite: py -m pytest tests -v (fresh app + temp DB per test)."""

import io
import sqlite3
import sys
from pathlib import Path

import pytest
from flask.testing import FlaskClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.constants import EXAMPLE_FAKE, EXAMPLE_REAL  # noqa: E402
from app.services import url_extract  # noqa: E402
from app.services.prediction import clean_text, linguistic_features  # noqa: E402

TEST_EMAIL = "user@example.com"
TEST_PASSWORD = "TestPass123"


class AuthClient(FlaskClient):
    """Test client that sends the CSRF token on POSTs automatically,
    exactly like our JavaScript does with the X-CSRFToken header."""

    csrf_token_value = None

    def open(self, *args, **kwargs):
        if kwargs.get("method", "GET").upper() == "POST" and self.csrf_token_value:
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-CSRFToken", self.csrf_token_value)
            kwargs["headers"] = headers
        return super().open(*args, **kwargs)


def make_app(tmp_path):
    flask_app = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "test-history.db"),
    })
    flask_app.test_client_class = AuthClient
    return flask_app


def csrf(client):
    token = client.get("/api/v1/csrf-token").get_json()["csrf_token"]
    client.csrf_token_value = token
    return token


def register(client, email=TEST_EMAIL, password=TEST_PASSWORD, name="Test User"):
    csrf(client)
    return client.post("/register", data={
        "name": name, "email": email, "password": password,
        "csrf_token": client.csrf_token_value,
    })


def login(client, email=TEST_EMAIL, password=TEST_PASSWORD):
    csrf(client)
    return client.post("/login", data={
        "email": email, "password": password,
        "csrf_token": client.csrf_token_value,
    })


@pytest.fixture()
def guest(tmp_path):
    """Unauthenticated client."""
    flask_app = make_app(tmp_path)
    with flask_app.test_client() as client:
        yield client


@pytest.fixture()
def client(tmp_path):
    """Authenticated client (registered + logged in)."""
    flask_app = make_app(tmp_path)
    with flask_app.test_client() as test_client:
        register(test_client)
        csrf(test_client)  # session regenerated on login: fresh token
        yield test_client
# Pages and prediction (verified example outputs must stay exact)
def test_home_page_loads_for_guest(guest):
    response = guest.get("/")
    assert response.status_code == 200
    assert b"Fake News Detection" in response.data
    assert b"AI-Powered News Verification" in response.data
    assert b"Create account" in response.data


def test_home_page_shows_analyzer_when_logged_in(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"News Analyzer" in response.data
    assert b"Confusion Matrix" in response.data


def test_fake_example_is_predicted_fake(client):
    response = client.post("/api/v1/predict", json={"text": EXAMPLE_FAKE})
    assert response.status_code == 200
    data = response.get_json()
    assert data["verdict"] == "fake"
    assert data["confidence"] == 76.7
    assert data["fake_probability"] > data["real_probability"]
    assert data["id"] >= 1


def test_real_example_is_predicted_real(client):
    response = client.post("/api/v1/predict", json={"text": EXAMPLE_REAL})
    assert response.status_code == 200
    data = response.get_json()
    assert data["verdict"] == "real"
    assert data["confidence"] == 81.44


def test_legacy_api_alias_still_works(client):
    response = client.post("/api/predict", json={"text": EXAMPLE_FAKE})
    assert response.status_code == 200
    assert response.get_json()["confidence"] == 76.7
    assert client.get("/api/health").status_code == 200


def test_empty_and_short_and_long_input(client):
    assert client.post("/api/v1/predict", json={"text": ""}).status_code == 400
    assert client.post(
        "/api/v1/predict", json={"text": "hello"}).status_code == 400
    response = client.post(
        "/api/v1/predict", json={"text": "word " * 6000})
    assert response.status_code == 400
    assert "too long" in response.get_json()["error"]


def test_result_has_explanation_stats_and_linguistic(client):
    data = client.post(
        "/api/v1/predict", json={"text": EXAMPLE_FAKE}).get_json()
    assert data["top_fake_words"] and data["top_real_words"]
    assert data["stats"]["words"] > 10
    lf = data["linguistic_features"]
    assert lf["word_count"] == data["stats"]["words"]
    assert lf["sentence_count"] >= 1
    assert "capital_letter_ratio" in lf
    assert "unique_word_ratio" in lf


def test_linguistic_features_values():
    lf = linguistic_features("BREAKING NEWS!!! Is this TRUE?? Yes it is.")
    assert lf["exclamation_count"] == 3
    assert lf["question_count"] == 2
    assert lf["capital_letter_ratio"] > 20
    assert lf["sentence_count"] == 3


def test_clean_text_removes_urls_and_punctuation():
    cleaned = clean_text("Check THIS news!!! https://example.com/fake-story")
    assert cleaned == "check this news"


def test_health_is_public(guest):
    response = guest.get("/api/v1/health")
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "ok"
    assert data["model_loaded"] is True
    assert data["api_version"] == "v1"


def test_api_docs_page(guest):
    response = guest.get("/api/docs")
    assert response.status_code == 200
    assert b"/api/v1/predict" in response.data
    assert b"/api/v1/batch" in response.data
# History, stats, feedback, report
def test_history_and_stats_grow_after_checks(client):
    assert client.get("/api/v1/stats").get_json()["total_checks"] == 0
    client.post("/api/v1/predict", json={"text": EXAMPLE_FAKE})
    client.post("/api/v1/predict", json={"text": EXAMPLE_REAL})
    stats = client.get("/api/v1/stats").get_json()
    assert stats["total_checks"] == 2
    assert stats["fake_count"] == 1 and stats["real_count"] == 1
    history = client.get("/api/v1/history").get_json()["history"]
    assert len(history) == 2
    assert history[0]["verdict"] == "real"


def test_feedback_is_saved_and_counted(client):
    check_id = client.post(
        "/api/v1/predict", json={"text": EXAMPLE_FAKE}).get_json()["id"]
    response = client.post(
        "/api/v1/feedback", json={"id": check_id, "correct": True})
    assert response.status_code == 200
    stats = client.get("/api/v1/stats").get_json()
    assert stats["feedback_accuracy"] == 100.0


def test_feedback_unknown_id_is_404(client):
    assert client.post(
        "/api/v1/feedback", json={"id": 9999, "correct": True}
    ).status_code == 404


def test_report_download(client):
    check_id = client.post(
        "/api/v1/predict", json={"text": EXAMPLE_REAL}).get_json()["id"]
    response = client.get(f"/api/v1/report/{check_id}")
    assert response.status_code == 200
    assert "attachment" in response.headers["Content-Disposition"]
    body = response.get_data(as_text=True)
    assert "Analysis Report" in body and "81.44" in body
    assert client.get("/api/v1/report/9999").status_code == 404


def test_predict_url_rejects_bad_urls(client):
    for url in ["", "ftp://example.com/news", "http://localhost/admin",
                "http://127.0.0.1:5000/", "http://192.168.1.1/router",
                "not-a-url"]:
        response = client.post("/api/v1/predict-url", json={"url": url})
        assert response.status_code == 400, url


def test_predict_url_extracts_and_predicts(client, monkeypatch):
    article_html = (
        "<html><head><title>Council Budget Report</title></head><body>"
        "<nav>Home Sports Weather</nav>"
        "<p>The municipal council in Pune reported the annual budget for "
        "road repairs and water supply. The statement included figures "
        "gathered from 240 records and said a review would follow.</p>"
        "<script>var tracking = true;</script></body></html>"
    )

    class FakeResponse:
        headers = {"Content-Type": "text/html; charset=utf-8"}
        encoding = "utf-8"

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size=8192):
            yield article_html.encode("utf-8")

    monkeypatch.setattr(url_extract, "validate_public_url", lambda url: None)
    monkeypatch.setattr(
        url_extract.requests, "get", lambda *a, **k: FakeResponse())

    response = client.post(
        "/api/v1/predict-url", json={"url": "https://example.com/budget"})
    assert response.status_code == 200
    data = response.get_json()
    assert data["verdict"] == "real"
    assert data["article_title"] == "Council Budget Report"


def test_unknown_api_endpoint_is_json_404(client):
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert "error" in response.get_json()
# Batch analysis
def test_batch_json_texts(client):
    response = client.post("/api/v1/batch", json={
        "texts": [EXAMPLE_FAKE, EXAMPLE_REAL, "too short"]})
    assert response.status_code == 200
    data = response.get_json()
    assert data["total"] == 3
    assert data["fake_count"] == 1 and data["real_count"] == 1
    assert data["error_count"] == 1
    assert data["results"][0]["confidence"] == 76.7
    # Batch rows are saved to history.
    assert client.get("/api/v1/stats").get_json()["total_checks"] == 2


def test_batch_txt_and_csv_upload(client):
    txt = (EXAMPLE_FAKE + "\n" + EXAMPLE_REAL + "\n").encode()
    response = client.post(
        "/api/v1/batch",
        data={"file": (io.BytesIO(txt), "news.txt")},
        content_type="multipart/form-data")
    assert response.status_code == 200
    assert response.get_json()["total"] == 2

    csv_data = ('text\n"' + EXAMPLE_REAL + '"\n').encode()
    response = client.post(
        "/api/v1/batch",
        data={"file": (io.BytesIO(csv_data), "news.csv")},
        content_type="multipart/form-data")
    assert response.status_code == 200
    assert response.get_json()["real_count"] == 1


def test_batch_csv_download_and_validation(client):
    response = client.post(
        "/api/v1/batch?format=csv",
        json={"texts": [EXAMPLE_FAKE, EXAMPLE_REAL]})
    assert response.status_code == 200
    assert "text/csv" in response.content_type
    assert "76.7" in response.get_data(as_text=True)

    bad = client.post(
        "/api/v1/batch",
        data={"file": (io.BytesIO(b"x"), "news.exe")},
        content_type="multipart/form-data")
    assert bad.status_code == 400

    too_many = client.post(
        "/api/v1/batch", json={"texts": [EXAMPLE_REAL] * 101})
    assert too_many.status_code == 400
# Authentication and security
def test_register_login_logout_flow(guest):
    response = register(guest)
    assert response.status_code == 302  # logged in, redirected home
    assert guest.get("/api/v1/stats").status_code == 200

    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    assert guest.get("/api/v1/stats").status_code == 401

    response = login(guest)
    assert response.status_code == 302
    csrf(guest)
    assert guest.get("/api/v1/stats").status_code == 200


def test_wrong_password_generic_error(guest):
    register(guest)
    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    response = login(guest, password="wrong1234")
    assert response.status_code == 200
    assert b"Invalid email or password" in response.data
    # Unknown email gives the same generic message (no enumeration).
    response = login(guest, email="nobody@example.com", password="wrong1234")
    assert b"Invalid email or password" in response.data


def test_duplicate_email_generic_error(guest):
    register(guest)
    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    response = register(guest)
    assert response.status_code == 200
    assert b"could not create an account" in response.data


def test_weak_password_rejected(guest):
    response = register(guest, password="short1")
    assert b"at least 8 characters" in response.data
    response = register(guest, password="onlyletters")
    assert b"at least one number" in response.data


def test_lockout_after_five_failed_logins(guest):
    register(guest)
    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    for _ in range(5):
        response = login(guest, password="wrong1234")
    assert b"locked" in response.data
    # Even the correct password is refused while locked.
    response = login(guest)
    assert b"locked" in response.data
    assert guest.get("/api/v1/stats").status_code == 401


def test_auth_required_redirect_and_401(guest):
    response = guest.post("/predict", data={"text": EXAMPLE_FAKE})
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    assert guest.post(
        "/api/v1/predict", json={"text": EXAMPLE_FAKE}).status_code == 401
    assert guest.get("/api/v1/history").status_code == 401
    assert guest.post(
        "/api/v1/batch", json={"texts": [EXAMPLE_FAKE]}).status_code == 401


def test_csrf_token_required(client):
    client.csrf_token_value = None  # stop auto-injecting the header
    response = client.post("/api/v1/predict", json={"text": EXAMPLE_FAKE})
    assert response.status_code == 400
    response = client.post(
        "/api/v1/predict", json={"text": EXAMPLE_FAKE},
        headers={"X-CSRFToken": "not-the-real-token"})
    assert response.status_code == 400


def test_password_stored_hashed_not_plain(tmp_path):
    flask_app = make_app(tmp_path)
    with flask_app.test_client() as client:
        register(client)
    db = sqlite3.connect(tmp_path / "test-history.db")
    stored = db.execute(
        "SELECT password_hash FROM users WHERE email = ?",
        (TEST_EMAIL,)).fetchone()[0]
    assert stored != TEST_PASSWORD
    assert TEST_PASSWORD not in stored
    assert stored.startswith(("scrypt:", "pbkdf2:"))


def test_security_headers_present(guest):
    response = guest.get("/")
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "Referrer-Policy" in response.headers
    assert "Permissions-Policy" in response.headers
    cookie = response.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_per_user_history_isolation(tmp_path):
    flask_app = make_app(tmp_path)
    with flask_app.test_client() as first:
        register(first, email="first@example.com")
        csrf(first)
        check_id = first.post(
            "/api/v1/predict", json={"text": EXAMPLE_FAKE}
        ).get_json()["id"]
        assert first.get("/api/v1/stats").get_json()["total_checks"] == 1

    with flask_app.test_client() as second:
        register(second, email="second@example.com", name="Second")
        csrf(second)
        # Second user sees none of the first user's data.
        assert second.get("/api/v1/stats").get_json()["total_checks"] == 0
        assert second.get("/api/v1/history").get_json()["history"] == []
        assert second.get(f"/api/v1/report/{check_id}").status_code == 404
        assert second.post(
            "/api/v1/feedback", json={"id": check_id, "correct": True}
        ).status_code == 404


def test_change_password(guest):
    register(guest)
    csrf(guest)
    response = guest.post("/change-password", data={
        "current_password": TEST_PASSWORD,
        "new_password": "newpass5678",
        "confirm_password": "newpass5678",
        "csrf_token": guest.csrf_token_value,
    })
    assert b"password has been changed" in response.data
    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    assert login(guest, password=TEST_PASSWORD).status_code == 200
    assert login(guest, password="newpass5678").status_code == 302
# Live web check (network mocked; tests stay offline)
DDG_FIXTURE = """
<html><body>
<div class="result results_links web-result">
  <h2 class="result__title">
    <a rel="nofollow" class="result__a"
       href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.reuters.com%2Fworld%2Fbudget-story&amp;rut=abc">
       Council budget report published</a></h2>
  <a class="result__snippet" href="//duckduckgo.com/l/?uddg=x">
    The council reported the annual budget for road repairs.</a>
</div>
<div class="result results_links web-result">
  <h2 class="result__title">
    <a rel="nofollow" class="result__a"
       href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.altnews.in%2Ffact-check%2Fbudget-claim%2F&amp;rut=def">
       Fact check: budget claim</a></h2>
  <a class="result__snippet" href="//duckduckgo.com/l/?uddg=y">
    The viral claim about diverted funds is misleading.</a>
</div>
<div class="result results_links web-result">
  <h2 class="result__title">
    <a rel="nofollow" class="result__a"
       href="https://random-blog.example.com/budget">
       Shocking budget truth</a></h2>
  <a class="result__snippet" href="https://random-blog.example.com/budget">
    You will not believe this story.</a>
</div>
</body></html>
"""


def test_live_check_query_and_domain_classification():
    from app.services.live_check import build_query, classify_domain

    query = build_query(EXAMPLE_FAKE)
    assert "municipal" in query and "council" in query
    assert "the" not in query.split()
    assert len(query) <= 150
    assert classify_domain("www.reuters.com") == "trusted"
    assert classify_domain("timesofindia.indiatimes.com") == "trusted"
    assert classify_domain("hindi.ndtv.com") == "trusted"
    assert classify_domain("altnews.in") == "fact_check"
    assert classify_domain("www.snopes.com") == "fact_check"
    assert classify_domain("random-blog.example.com") == "other"
    # Lookalike domains must not inherit trust.
    assert classify_domain("reuters.com.evil.example") == "other"
    assert classify_domain("notreuters.com") == "other"
    assert classify_domain("isro.gov.in") == "trusted"
    assert classify_domain("gov.in.evil.example") == "other"


def test_live_check_parser_fixture():
    from app.services.live_check import parse_results, summarize_evidence

    results = parse_results(DDG_FIXTURE)
    assert len(results) == 3
    assert results[0]["domain"] == "reuters.com"
    assert results[0]["url"] == "https://www.reuters.com/world/budget-story"
    assert results[0]["source_type"] == "trusted"
    assert "annual budget" in results[0]["snippet"]
    assert results[1]["source_type"] == "fact_check"
    assert results[2]["source_type"] == "other"

    summary = summarize_evidence(results)
    assert summary["total_sources"] == 3
    assert summary["trusted_sources"] == ["reuters.com"]
    assert summary["fact_check_count"] == 1
    assert summary["signal"] == "fact_check_found"
    empty = summarize_evidence([])
    assert empty["signal"] == "no_coverage"
    assert "does not prove" in empty["summary"]


def test_live_check_endpoint_mocked_success(client, monkeypatch):
    from app.services import live_check as live_service

    monkeypatch.setattr(
        live_service, "search_web",
        lambda query: (live_service.parse_results(DDG_FIXTURE), None))
    check_id = client.post(
        "/api/v1/predict", json={"text": EXAMPLE_FAKE}).get_json()["id"]
    response = client.post("/api/v1/live-check", json={
        "text": EXAMPLE_FAKE, "check_id": check_id})
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "ok"
    assert data["total_sources"] == 3
    assert data["trusted_sources"] == ["reuters.com"]
    assert data["fact_checks"][0]["domain"] == "altnews.in"
    assert data["saved"] is True
    assert "does not prove" in data["disclaimer"]
    # Legacy alias works too, and the summary lands in the report.
    assert client.post(
        "/api/live-check", json={"text": EXAMPLE_FAKE}
    ).status_code == 200
    report = client.get(f"/api/v1/report/{check_id}").get_data(as_text=True)
    assert "Live web evidence" in report
    assert "reuters.com" in report


def test_live_check_endpoint_unavailable_is_graceful(client, monkeypatch):
    from app.services import live_check as live_service

    monkeypatch.setattr(
        live_service, "search_web",
        lambda query: ([], live_service.UNAVAILABLE))
    response = client.post(
        "/api/v1/live-check", json={"text": EXAMPLE_REAL})
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "unavailable"
    assert "internet" in data["error"]
    assert data["results"] == []
    # Model verdict path is unaffected by live-check failure.
    verdict = client.post(
        "/api/v1/predict", json={"text": EXAMPLE_REAL}).get_json()
    assert verdict["confidence"] == 81.44


def test_live_check_requires_login(guest):
    assert guest.post(
        "/api/v1/live-check", json={"text": EXAMPLE_FAKE}
    ).status_code == 401


def test_live_check_requires_csrf_and_text(client):
    client.csrf_token_value = None
    assert client.post(
        "/api/v1/live-check", json={"text": EXAMPLE_FAKE}
    ).status_code == 400
    csrf(client)
    assert client.post(
        "/api/v1/live-check", json={"text": "too short"}
    ).status_code == 400


BING_FIXTURE = """
<html><body><ol>
<li class="b_algo"><h2><a target="_blank"
  href="https://www.bing.com/ck/a?!&amp;&amp;p=xyz&amp;u=a1aHR0cHM6Ly93d3cuYmJjLmNvbS9uZXdzL3B1bmUtYnVkZ2V0&amp;ntb=1">
  Pune council budget explained</a></h2>
  <div class="b_caption"><p>The council reported its annual budget.</p></div></li>
<li class="b_algo"><h2><a href="https://unknown-site.example/story">
  Budget shock story</a></h2>
  <div class="b_caption"><p>Unverified claims spread online.</p></div></li>
</ol></body></html>
"""


def test_live_check_bing_parser_and_fallback(monkeypatch):
    from app.services import live_check as live_service

    results = live_service.parse_results(BING_FIXTURE)
    assert len(results) == 2
    assert results[0]["domain"] == "bbc.com"
    assert results[0]["url"] == "https://www.bbc.com/news/pune-budget"
    assert results[0]["source_type"] == "trusted"
    assert "annual budget" in results[0]["snippet"]

    # DuckDuckGo challenged (anomaly page) -> Bing fallback answers.
    pages = {live_service.SEARCH_URL: "<html>anomaly captcha</html>",
             live_service.FALLBACK_SEARCH_URL: BING_FIXTURE}
    monkeypatch.setattr(live_service, "_fetch_search_html",
                        lambda url, query: pages.get(url))
    results, error = live_service.search_web("pune council budget")
    assert error is None and len(results) == 2

    # Both sources down -> friendly unavailable, never an exception.
    monkeypatch.setattr(live_service, "_fetch_search_html",
                        lambda url, query: None)
    results, error = live_service.search_web("pune council budget")
    assert results == [] and "unavailable" in error
