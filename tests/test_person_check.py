"""Public-figure verification (all external APIs mocked)."""

import sys
from pathlib import Path

import pytest
from flask.testing import FlaskClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.services import live_check as live  # noqa: E402
from app.services import person_check as person  # noqa: E402

SACHIN = ("sachin tendulakar have an record of scoring 100 centuries "
          "in cricket and thats why people call him GOD of cricket")


def fake_fetch(url, params):
    """Dispatch by fixed host; mirrors the real API shapes."""
    if "wikidata.org" in url and params.get("action") == \
            "wbsearchentities":
        return {"search": [{"id": "Q9488", "label": "Sachin Tendulkar",
                            "description": "Indian former cricketer"}]}
    if "wikidata.org" in url:
        return {"entities": {"Q9488": {
            "labels": {"en": {"value": "Sachin Tendulkar"}},
            "descriptions": {"en": {"value":
                                    "Indian former cricketer"}},
            "claims": {"P31": [{"mainsnak": {"datavalue": {
                "value": {"id": "Q5"}}}}]},
            "sitelinks": {"enwiki": {"title": "Sachin Tendulkar"}}}}}
    if "wikipedia.org" in url:
        return {"query": {"pages": {"1": {
            "title": "Sachin Tendulkar",
            "fullurl": "https://en.wikipedia.org/wiki/Sachin_Tendulkar",
            "extract": "Sachin Tendulkar is an Indian former "
                       "international cricketer."}}}}
    if "factchecktools.googleapis.com" in url:
        assert params.get("key") == "test-key-not-real"
        return {"claims": [{"text": "100 centuries claim",
                            "claimReview": [{
                                "publisher": {"name": "Example Check"},
                                "textualRating": "True",
                                "title": "Review title",
                                "url": "https://example.com/review"}]}]}
    raise AssertionError(url)


@pytest.fixture(autouse=True)
def _clear():
    person.clear_cache()
    live.clear_cache()
    yield
    person.clear_cache()
    live.clear_cache()


def test_extract_curated_alias_and_misspelling():
    found = person.extract_people(SACHIN)
    assert found[0]["name"] == "Sachin Tendulkar"
    assert found[0]["source"] == "curated"
    assert person.extract_people(
        "The municipal council reported the annual budget.") == []


def test_extract_pattern_candidate():
    found = person.extract_people(
        "Officials said Priya Sharma announced the new scheme today.")
    assert any(f["name"] == "Priya Sharma" and f["source"] == "pattern"
               for f in found)


def test_person_context_verified_snippets_only(monkeypatch):
    monkeypatch.setattr(person, "_fetch_json", fake_fetch)
    monkeypatch.setattr(live, "search_web", lambda q: ([
        {"title": "Tendulkar record", "url": "https://bbc.com/x",
         "domain": "bbc.com", "snippet": "100 centuries",
         "source_type": "trusted"},
        {"title": "Blog", "url": "https://blog.example/x",
         "domain": "blog.example", "snippet": "",
         "source_type": "other"}], None))
    payload = person.person_context(SACHIN, factcheck_api_key="")
    assert payload["status"] == "ok"
    assert payload["factcheck_api"] == "not_configured"
    card = payload["people"][0]
    assert card["name"] == "Sachin Tendulkar" and card["verified"]
    assert card["description"] == "Indian former cricketer"
    assert card["wikipedia"]["url"].startswith(
        "https://en.wikipedia.org/")
    assert "former international cricketer" in \
        card["wikipedia"]["snippet"]
    # Only trusted/fact-check claim sources; key absence is graceful.
    assert [s["domain"] for s in card["claim_sources"]] == ["bbc.com"]
    assert card["fact_checks"] == []
    assert card["factcheck_status"] == "not_configured"


def test_google_factcheck_key_server_side_only(monkeypatch):
    monkeypatch.setattr(person, "_fetch_json", fake_fetch)
    monkeypatch.setattr(live, "search_web", lambda q: ([], None))
    payload = person.person_context(
        SACHIN, factcheck_api_key="test-key-not-real")
    card = payload["people"][0]
    assert payload["factcheck_api"] == "configured"
    assert card["fact_checks"][0]["publisher"] == "Example Check"
    assert card["fact_checks"][0]["rating"] == "True"
    assert "test-key-not-real" not in str(payload)  # never returned


def test_unverified_pattern_person_shows_nothing(monkeypatch):
    # Wikidata says the entity is not a human -> no invented bio/card.
    monkeypatch.setattr(person, "_fetch_json", lambda url, params: (
        {"search": [{"id": "Q1", "label": "Priya Sharma"}]}
        if params.get("action") == "wbsearchentities" else
        {"entities": {"Q1": {"claims": {"P31": [{"mainsnak": {
            "datavalue": {"value": {"id": "Q515"}}}}]}}}}))
    monkeypatch.setattr(live, "search_web", lambda q: ([], None))
    payload = person.person_context(
        "Officials said Priya Sharma announced the scheme today.",
        factcheck_api_key="")
    assert payload["people"] == []
    assert payload["status"] == "unavailable"


def test_api_failure_is_graceful(monkeypatch):
    monkeypatch.setattr(person, "_fetch_json", lambda url, params: None)
    monkeypatch.setattr(live, "search_web",
                        lambda q: ([], live.UNAVAILABLE))
    payload = person.person_context(SACHIN, factcheck_api_key="")
    assert payload["people"] == []  # no crash, no hallucinated card


class AuthClient(FlaskClient):
    csrf_token_value = None

    def open(self, *args, **kwargs):
        if kwargs.get("method", "GET").upper() == "POST" \
                and self.csrf_token_value:
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-CSRFToken", self.csrf_token_value)
            kwargs["headers"] = headers
        return super().open(*args, **kwargs)


def test_sachin_short_claim_uncertain_live_and_person(
        tmp_path, monkeypatch):
    monkeypatch.setattr(person, "_fetch_json", fake_fetch)
    monkeypatch.setattr(live, "search_web", lambda q: ([
        {"title": "Tendulkar 100 centuries", "url": "https://bbc.com/x",
         "domain": "bbc.com", "snippet": "record",
         "source_type": "trusted"}], None))
    app = create_app("testing", {
        "DATABASE_PATH": str(tmp_path / "t.db"),
        "LIVE_CHECK_AUTO": True, "PERSON_CHECK_AUTO": True,
        "FACTCHECK_API_KEY": ""})
    app.test_client_class = AuthClient
    with app.test_client() as client:
        token = client.get("/").headers.get("X-CSRFToken") or \
            client.get("/api/v1/csrf-token").get_json()["csrf_token"]
        client.csrf_token_value = token
        data = client.post("/api/v1/predict",
                           json={"text": SACHIN}).get_json()
    # Short claim still routes Uncertain + live; person card attached.
    assert data["uncertain"] is True
    assert data["needs_live_check"] is True
    assert data["verdict_label"] == "Uncertain"
    assert data["live_check"]["status"] == "ok"
    assert data["combined_assessment"]["final_label"] == "Uncertain"
    people = data["person_context"]["people"]
    assert people[0]["name"] == "Sachin Tendulkar"
    assert data["live_check"]["person_context"]["people"] == people
