"""Automatic live check on every text check (search always mocked)."""

import sys
import time
from pathlib import Path

import pytest
from flask.testing import FlaskClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.constants import EXAMPLE_FAKE, EXAMPLE_REAL  # noqa: E402
from app.services import live_check as live  # noqa: E402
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
    app = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "t.db"),
        "LIVE_CHECK_AUTO": True,  # opt in; search is mocked per test
    })
    app.test_client_class = AuthClient
    with app.test_client() as client:
        token = client.get("/api/v1/csrf-token").get_json()["csrf_token"]
        client.csrf_token_value = token
        yield client


@pytest.fixture()
def user(guest):
    guest.post("/register", data={
        "name": "Live Tester", "email": "live@example.com",
        "password": "live-pass-123", "consent": "on",
        "csrf_token": guest.csrf_token_value})
    token = guest.get("/api/v1/csrf-token").get_json()["csrf_token"]
    guest.csrf_token_value = token
    return guest


def result(domain, source_type, snippet="Coverage of the council budget."):
    return {"title": f"Story on {domain}", "url": f"https://{domain}/x",
            "domain": domain, "snippet": snippet,
            "source_type": source_type}


def mock_search(monkeypatch, results, error=None):
    calls = []
    monkeypatch.setattr(
        live, "search_web",
        lambda q: calls.append(q) or (list(results), error))
    return calls


def test_guest_text_check_auto_live_support(guest, monkeypatch):
    calls = mock_search(monkeypatch, [result("reuters.com", "trusted")])
    data = guest.post("/api/v1/predict",
                      json={"text": EXAMPLE_REAL}).get_json()
    assert len(calls) == 1  # automatic, no extra click/endpoint
    assert data["guest"] is True and data["saved"] is False
    assert data["verdict"] == "real" and data["confidence"] == 97.35
    assert data["live_check"]["status"] == "ok"
    assert data["live_check"]["results"][0]["source_type"] == "trusted"
    combined = data["combined_assessment"]
    assert combined["category"] == "sources_support"
    assert combined["agreement"] == "aligns"
    assert combined["final_label"] == "Likely Real"
    assert "does not prove" in combined["text"]
    assert data["top_real_words"]  # small why-words stay


def test_login_auto_live_contradict_never_overrides_ml(user, monkeypatch):
    mock_search(monkeypatch, [result(
        "altnews.in", "fact_check",
        snippet="Fact check: this claim is false, a hoax.")])
    data = user.post("/api/v1/predict",
                     json={"text": EXAMPLE_REAL}).get_json()
    assert data["id"] >= 1 and data["saved"] is True
    combined = data["combined_assessment"]
    assert combined["category"] == "sources_contradict"
    assert combined["agreement"] == "conflicts"
    # ML verdict/label unchanged despite contradicting sources.
    assert data["verdict"] == "real" and data["confidence"] == 97.35
    assert combined["final_verdict"] == "real"
    report = user.get(f"/api/v1/report/{data['id']}").get_data(as_text=True)
    assert "Live web evidence" in report and "altnews.in" in report


def test_no_coverage_and_fact_check_found(guest, monkeypatch):
    mock_search(monkeypatch, [])
    data = guest.post("/api/v1/predict",
                      json={"text": EXAMPLE_FAKE}).get_json()
    combined = data["combined_assessment"]
    assert combined["category"] == "no_coverage"
    assert combined["agreement"] == "inconclusive"
    assert data["verdict"] == "fake"  # absence does not flip/confirm
    assert "does not prove" in combined["text"]

    live.clear_cache()
    mock_search(monkeypatch, [result("snopes.com", "fact_check",
                                     snippet="We examined this claim.")])
    data = guest.post("/api/v1/predict",
                      json={"text": EXAMPLE_FAKE}).get_json()
    # No debunk wording: conclusion is not inferred.
    assert data["combined_assessment"]["category"] == "fact_check_found"


def test_unavailable_and_search_exception_are_ml_only(guest, monkeypatch):
    mock_search(monkeypatch, [], error=live.UNAVAILABLE)
    data = guest.post("/api/v1/predict",
                      json={"text": EXAMPLE_REAL}).get_json()
    assert data["live_check"]["status"] == "unavailable"
    combined = data["combined_assessment"]
    assert combined["category"] == "unavailable"
    assert combined["agreement"] == "ml_only"
    assert "ML-only" in combined["text"]
    assert data["confidence"] == 97.35

    def boom(query):
        raise RuntimeError("offline")

    monkeypatch.setattr(live, "search_web", boom)
    data = guest.post("/api/v1/predict",
                      json={"text": EXAMPLE_FAKE}).get_json()
    assert data["combined_assessment"]["category"] == "unavailable"
    assert data["confidence"] == 89.58


def test_uncertain_routing_preserved_with_live(guest, monkeypatch):
    mock_search(monkeypatch, [result("bbc.com", "trusted")])
    data = guest.post("/api/v1/predict", json={
        "text": "Sachin Tendulkar is the only cricketer to score "
                "100 international centuries in cricket history."
    }).get_json()
    assert data["uncertain"] is True and data["needs_live_check"] is True
    combined = data["combined_assessment"]
    assert combined["category"] == "sources_support"
    assert combined["agreement"] == "inconclusive"
    assert combined["final_label"] == "Uncertain"
    assert "stays Uncertain" in combined["text"]


def test_cache_normalized_query_ttl_and_cap(guest, monkeypatch):
    calls = mock_search(monkeypatch, [result("reuters.com", "trusted")])
    first = guest.post("/api/v1/predict",
                       json={"text": EXAMPLE_REAL}).get_json()
    # Stopword-only change -> same normalized query -> cache hit.
    second = guest.post("/api/v1/predict",
                        json={"text": "The " + EXAMPLE_REAL}).get_json()
    assert len(calls) == 1
    assert first["live_check"]["cached"] is False
    assert second["live_check"]["cached"] is True

    # Expired entry is re-searched; failures are never cached.
    key = live._cache_key(first["live_check"]["query"])
    stored_at, payload = live._cache[key]
    live._cache[key] = (stored_at - 10000, payload)
    guest.post("/api/v1/predict", json={"text": EXAMPLE_REAL})
    assert len(calls) == 2

    live.clear_cache()
    for i in range(5):
        live.live_check(f"unique claim number {i} about council budget "
                        "roads water supply review", cache_max=2)
    assert len(live._cache) <= 2
    assert time.monotonic() > 0  # TTL uses monotonic clock


def test_url_auto_live_and_batch_skips_live(user, monkeypatch):
    calls = mock_search(monkeypatch, [result("thehindu.com", "trusted")])
    monkeypatch.setattr(url_extract, "fetch_url_text", lambda url, limit: (
        {"title": "Budget", "text": EXAMPLE_REAL}, None))
    data = user.post("/api/v1/predict-url",
                     json={"url": "https://example.com/budget"}).get_json()
    assert data["live_check"]["status"] == "ok"
    assert data["combined_assessment"]["category"] == "sources_support"
    assert len(calls) == 1

    batch = user.post("/api/v1/batch",
                      json={"texts": [EXAMPLE_FAKE, EXAMPLE_REAL]})
    body = batch.get_json()
    assert body["live_check"]["status"] == "skipped"
    assert body["live_check"]["per_row"] is False
    assert "not run per batch row" in body["live_check"]["reason"]
    assert len(calls) == 1  # no per-row search


def test_ui_auto_panel_no_button_guest_and_login(guest, monkeypatch):
    mock_search(monkeypatch, [result("reuters.com", "trusted")])
    page = guest.get("/").get_data(as_text=True)
    assert 'id="live-check-btn"' not in page
    assert 'id="combined-assessment"' in page
    assert "Checked automatically" in page
    # No-JS form result carries combined assessment + sources.
    page = guest.post("/predict", data={
        "text": EXAMPLE_REAL,
        "csrf_token": guest.csrf_token_value}).get_data(as_text=True)
    assert "Sources support credibility" in page
    assert "reuters.com" in page
