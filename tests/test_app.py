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
    """Test client that sends the CSRF token on POSTs automatically,"""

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
        "name": name, "email": email, "password": password, "consent": "on",
        "csrf_token": client.csrf_token_value,
    })


def login(client, email=TEST_EMAIL, password=TEST_PASSWORD):
    csrf(client)
    return client.post("/login", data={
        "email": email, "password": password, "consent": "on",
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
    assert b"Is this news real or fake?" in response.data
    assert b"Create account" in response.data


def test_home_page_shows_analyzer_when_logged_in(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Is this news real or fake?" in response.data
    assert b"Recent checks" in response.data  # history, no model marketing


def test_fake_example_is_predicted_fake(client):
    response = client.post("/api/v1/predict", json={"text": EXAMPLE_FAKE})
    assert response.status_code == 200
    data = response.get_json()
    assert data["verdict"] == "fake"
    assert data["confidence"] == 89.58
    assert data["fake_probability"] > data["real_probability"]
    assert data["id"] >= 1


def test_real_example_is_predicted_real(client):
    response = client.post("/api/v1/predict", json={"text": EXAMPLE_REAL})
    assert response.status_code == 200
    data = response.get_json()
    assert data["verdict"] == "real"
    assert data["confidence"] == 97.35


def test_legacy_api_alias_still_works(client):
    response = client.post("/api/predict", json={"text": EXAMPLE_FAKE})
    assert response.status_code == 200
    assert response.get_json()["confidence"] == 89.58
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


def test_api_docs_page_removed(guest):
    response = guest.get("/api/docs")
    assert response.status_code == 404
    assert b"/api/docs" not in guest.get("/").data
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
    assert "Analysis Report" in body and "97.35" in body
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
    assert data["results"][0]["confidence"] == 89.58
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
    assert "89.58" in response.get_data(as_text=True)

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


def test_guest_predict_but_login_for_rest(guest):
    csrf(guest)
    assert guest.post(
        "/api/v1/predict", json={"text": EXAMPLE_FAKE}).status_code == 200
    assert guest.get("/api/v1/history").status_code == 401
    # Link/file are guest-allowed now (stricter caps, nothing saved);
    # history/stats/feedback/report stay login-only.
    batch = guest.post("/api/v1/batch", json={"texts": [EXAMPLE_FAKE]})
    assert batch.status_code == 200
    assert batch.get_json()["guest"] is True
    assert batch.get_json()["saved"] is False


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
    assert verdict["confidence"] == 97.35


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


# Uncertainty routing + honest mixed benchmark

def test_short_true_claim_routes_to_uncertain(client):
    # Short factual claim: too little style signal for a confident label.
    resp = client.post("/api/v1/predict", json={
        "text": "Sachin Tendulkar is the only cricketer to score "
                "100 international centuries in cricket history."})
    data = resp.get_json()
    assert data["uncertain"] is True
    assert data["needs_live_check"] is True
    assert data["verdict_label"] == "Uncertain"


def test_builtin_examples_stay_labelled(client):
    for text, label in ((EXAMPLE_FAKE, "Likely Fake"),
                        (EXAMPLE_REAL, "Likely Real")):
        data = client.post(
            "/api/v1/predict", json={"text": text}).get_json()
        assert data["uncertain"] is False
        assert data["verdict_label"] == label


def test_metrics_carry_mixed_benchmark():
    import json
    metrics = json.loads(
        (Path(__file__).resolve().parent.parent
         / "model" / "metrics.json").read_text())
    assert metrics["production_variant"] == "b_combined_unbalanced"
    assert metrics["train_articles"] == 83767
    assert metrics["models"]["logistic_regression"]["accuracy"] == 0.9792
    mixed = metrics["mixed_benchmark"]["production_combined"]
    assert mixed["macro_balanced_accuracy"] == 0.7136
    assert "fp_rate" in mixed and "fn_rate" in mixed
    assert set(mixed["slices"]) == {
        "isot_test", "welfake_heldout", "liar_test", "fever_dev",
        "fakenewsnet_titles", "probe"}
    assert metrics["demo_claims"] == {
        "fake_example_fake_pct": 89.58, "real_example_real_pct": 97.35}
    assert metrics["sachin_claim"]["fake_pct"] == 64.73


# Professional features: rating box, about, remember-me, JWT, Postgres

def test_home_is_minimal_check_flow(guest):
    body = guest.get("/").get_data(as_text=True)
    assert "shield-icon" not in body and "brand-mark" not in body
    assert "example-fake" not in body and "example-real" not in body
    assert 'id="api-status"' in body
    assert 'id="theme-toggle"' not in body
    assert 'name="color-scheme" content="light dark"' in body
    assert "Is this news real or fake?" in body
    assert 'id="news-text"' in body and 'id="check-btn"' in body
    # No project explanation in the main flow; it lives on About.
    assert 'href="/about"' in body
    for gone in ("feature-card", "How It Works", "Model Performance",
                 "Data sources", "Reading the verdict"):
        assert gone not in body


def test_result_rating_markup_and_aria(client):
    body = client.get("/").get_data(as_text=True)
    assert 'id="rating-box"' in body
    assert "donut" not in body
    assert 'id="real-bar"' in body and 'id="fake-bar"' in body  # thin rules
    # Server-rendered (no-JS) result carries the exact demo percentages.
    csrf(client)
    page = client.post("/predict", data={
        "text": EXAMPLE_FAKE,
        "csrf_token": client.csrf_token_value}).get_data(as_text=True)
    assert "89.58 percent fake" in page
    assert "10.42 percent real" in page


def test_about_page_explains_project(guest):
    response = guest.get("/about")
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    for section in ("Objective", "Problem statement", "How the system works",
                    "Modules and features", "Datasets and honest coverage",
                    "ISOT", "WELFake", "LIAR", "Tech stack", "Evaluation",
                    "Limitations", "Future scope", "Team and guide",
                    "Dr. G. G. Taware"):
        assert section in body, section
    assert 'href="/about"' in body
    roles = (
        "Soham Santosh Bankar</td><td>Project Lead, Python and Frontend Developer, Documentation Lead",
        "Abhijit Rohidas Gadade</td><td>Data Analyst and Researcher",
        "Sarthak Dattatray Zagare</td><td>Software Tester and Data Support",
        "Sanket Arvind Khandagale</td><td>ML Model Evaluator",
    )
    positions = [body.index(role) for role in roles]
    assert positions == sorted(positions)
    for old_role in ("Team lead, integration and report",
                     "Data collection, preprocessing and literature",
                     "Models and evaluation",
                     "Frontend, testing and documentation"):
        assert old_role not in body


def test_health_reports_model_ready_and_accuracy(guest):
    data = guest.get("/api/v1/health").get_json()
    assert data["model_ready"] is True
    assert data["model_loaded"] is True  # original field kept
    assert data["model"] == "logistic_regression"
    assert data["model_accuracy"] == 0.9792
    assert data["version"] and data["status"] == "ok"


def _session_cookie_expiry(response):
    from datetime import datetime, timezone
    from email.utils import parsedate_to_datetime

    for header in response.headers.getlist("Set-Cookie"):
        if header.startswith("session=") and "Expires=" in header:
            expires = header.split("Expires=", 1)[1].split(";", 1)[0]
            return parsedate_to_datetime(expires), header
    raise AssertionError("no session cookie with Expires header")


def test_remember_me_extends_session_cookie(guest):
    from datetime import datetime, timedelta, timezone

    assert b'name="remember_me"' in guest.get("/login").data
    register(guest)
    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})

    csrf(guest)
    response = guest.post("/login", data={
        "email": TEST_EMAIL, "password": TEST_PASSWORD, "consent": "on",
        "remember_me": "on", "csrf_token": guest.csrf_token_value})
    assert response.status_code == 302
    expires, header = _session_cookie_expiry(response)
    assert expires > datetime.now(timezone.utc) + timedelta(days=6)
    assert "HttpOnly" in header and "SameSite=Lax" in header

    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    response = login(guest)  # no remember-me: short-lived cookie
    expires, _header = _session_cookie_expiry(response)
    assert expires < datetime.now(timezone.utc) + timedelta(hours=2)


def test_remember_me_survives_idle_timeout(guest):
    import time

    register(guest)
    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    csrf(guest)
    guest.post("/login", data={
        "email": TEST_EMAIL, "password": TEST_PASSWORD, "consent": "on",
        "remember_me": "on", "csrf_token": guest.csrf_token_value})
    with guest.session_transaction() as sess:
        sess["last_activity"] = time.time() - 3600  # idle for an hour
    assert guest.get("/api/v1/stats").status_code == 200

    csrf(guest)
    guest.post("/logout", data={"csrf_token": guest.csrf_token_value})
    login(guest)  # default session: 30-minute idle timeout applies
    with guest.session_transaction() as sess:
        sess["last_activity"] = time.time() - 3600
    assert guest.get("/api/v1/stats").status_code == 401


def _issue_token(client, email=TEST_EMAIL, password=TEST_PASSWORD):
    client.csrf_token_value = None  # token issue needs no CSRF token
    return client.post("/api/v1/auth/token",
                       json={"email": email, "password": password})


def test_jwt_issue_and_bearer_predict_without_session(tmp_path):
    flask_app = make_app(tmp_path)
    with flask_app.test_client() as client:
        register(client)
        csrf(client)
        client.post("/logout", data={"csrf_token": client.csrf_token_value})
        response = _issue_token(client)
        assert response.status_code == 200
        payload = response.get_json()
        assert payload["token_type"] == "Bearer"
        assert payload["expires_in"] == 3600
        token = payload["access_token"]
        assert token.count(".") == 2

    # Fresh client: no cookies at all, Bearer only, no CSRF header.
    with flask_app.test_client() as api_client:
        headers = {"Authorization": f"Bearer {token}"}
        response = api_client.post(
            "/api/v1/predict", json={"text": EXAMPLE_FAKE},
            headers=headers)
        assert response.status_code == 200
        assert response.get_json()["confidence"] == 89.58
        assert api_client.get(
            "/api/v1/stats", headers=headers).status_code == 200
        # Without token/CSRF guest predict is refused; stats need login.
        assert api_client.post(
            "/api/v1/predict", json={"text": EXAMPLE_FAKE}
        ).status_code == 400
        assert api_client.get("/api/v1/stats").status_code == 401


def test_jwt_wrong_password_is_generic(guest):
    register(guest)
    wrong = _issue_token(guest, password="wrong1234")
    unknown = _issue_token(guest, email="nobody@example.com",
                           password="wrong1234")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.get_json() == unknown.get_json()
    assert "Invalid email or password" in wrong.get_json()["error"]


def test_jwt_expired_and_tampered_rejected(tmp_path):
    from app.services import tokens

    flask_app = make_app(tmp_path)
    with flask_app.test_client() as client:
        register(client)
        user = {"id": 1, "name": "Test User", "email": TEST_EMAIL}
        secret = flask_app.config["SECRET_KEY"]
        expired = tokens.create_token(secret, user, expiry_seconds=-60)
        good = tokens.create_token(secret, user, expiry_seconds=3600)
        tampered = good[:-2] + ("aa" if not good.endswith("aa") else "bb")
        for bad in (expired, tampered, "not-a-token"):
            response = client.get(
                "/api/v1/stats",
                headers={"Authorization": f"Bearer {bad}"})
            assert response.status_code == 401, bad
        # A valid token works even alongside the session cookie.
        response = client.get(
            "/api/v1/stats", headers={"Authorization": f"Bearer {good}"})
        assert response.status_code == 200


def test_invalid_bearer_does_not_fall_back_to_session(client):
    response = client.get(
        "/api/v1/stats", headers={"Authorization": "Bearer garbage"})
    assert response.status_code == 401


def test_database_url_validation_and_placeholder_translation(tmp_path,
                                                             monkeypatch):
    import pytest as _pytest

    from app.services import db as db_service

    assert db_service.is_postgres_url("postgres://u:p@h/db")
    assert db_service.is_postgres_url("postgresql://u:p@h/db")
    assert not db_service.is_postgres_url("instance/history.db")
    assert db_service.translate_placeholders(
        "SELECT * FROM checks WHERE id = ?") == \
        "SELECT * FROM checks WHERE id = %s"
    assert db_service.validate_database_url(None) is None
    assert "DATABASE_URL" in db_service.validate_database_url("mysql://x")

    # Unsupported scheme: clear error at startup.
    with _pytest.raises(ValueError, match="DATABASE_URL"):
        create_app("testing", {
            "DATABASE_PATH": str(tmp_path / "x.db"),
            "DATABASE_URL": "mysql://u:p@h/db",
        })
    # PostgreSQL URL without the optional driver: clear install hint.
    monkeypatch.setattr(db_service, "_psycopg", None)
    with _pytest.raises(RuntimeError, match="requirements-optional"):
        create_app("testing", {
            "DATABASE_PATH": str(tmp_path / "y.db"),
            "DATABASE_URL": "postgresql://u:p@localhost/db",
        })


def test_api_docs_removed_jwt_endpoint_kept(guest):
    assert guest.get("/api/docs").status_code == 404
    health = guest.get("/api/v1/health").get_json()
    assert health["model_ready"] is True


def test_dark_mode_assets_and_deployment_files():
    root = Path(__file__).resolve().parent.parent
    ui_js = (root / "static" / "ui.js").read_text()
    assert "localStorage" not in ui_js
    assert "theme-toggle" not in ui_js and "data-theme" not in ui_js
    assert "/api/v1/health" in ui_js
    css = (root / "static" / "style.css").read_text()
    assert "@media (prefers-color-scheme: dark)" in css
    assert "color-scheme: light dark" in css
    assert "data-theme" not in css and ".theme-toggle" not in css
    assert ".rating-box" in css and ".rating-scale" in css
    assert ".donut" not in css
    deployment = (root / "DEPLOYMENT.md").read_text()
    for word in ("Render", "ephemeral", "DATABASE_URL", "SECRET_KEY",
                 "/api/v1/health", "Vercel"):
        assert word in deployment
    assert "healthCheckPath: /api/v1/health" in \
        (root / "render.yaml").read_text()
    assert "psycopg" in (root / "requirements-optional.txt").read_text()
    arch = (root / "docs" / "architecture.svg").read_text()
    assert arch.startswith("<svg") and "Live Web Check" in arch
