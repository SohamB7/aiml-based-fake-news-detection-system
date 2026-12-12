"""Unified result dashboard: real evidence only, no invented models."""

import sys
from pathlib import Path

import pytest
from flask.testing import FlaskClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.constants import EXAMPLE_FAKE  # noqa: E402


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
        "DATABASE_PATH": str(tmp_path / "dashboard.db"),
    })
    flask_app.test_client_class = AuthClient
    with flask_app.test_client() as client:
        token = client.get("/api/v1/csrf-token").get_json()["csrf_token"]
        client.csrf_token_value = token
        yield client


def test_dashboard_cards_use_real_result_fields(guest):
    body = guest.get("/").get_data(as_text=True)
    for heading in ("Evidence at a glance", "Linguistic signals",
                    "Source and domain trust",
                    "Cross-reference and fact-check",
                    "Model explanation"):
        assert heading in body
    for element_id in ("dash-avg-sentence", "dash-sources",
                       "dash-cross-label", "dash-fake-words"):
        assert f'id="{element_id}"' in body
    assert "TF-IDF value multiplied by the Logistic Regression" in body
    assert "do not change the verdict" in body


def test_dashboard_has_no_fake_multimodal_claims(guest):
    for path in ("/", "/about"):
        body = guest.get(path).get_data(as_text=True)
        assert 'class="section-label"' not in body
        assert 'class="dateline"' not in body
        for claim in ("RoBERTa", "CLIP", "Grad-CAM", "ResNet",
                      "multimodal", "Sample 1", "Sample 2", "Sample 3",
                      "image splicing", "heatmap"):
            assert claim not in body, (path, claim)


def test_about_describes_dashboard_accurately(guest):
    body = guest.get("/about").get_data(as_text=True)
    assert "Unified result dashboard" in body
    assert "does\n          not inspect images, video or audio" in body \
        or "does not inspect images, video or audio" in body


def test_server_rendered_dashboard_keeps_demo_exact(guest):
    page = guest.post("/predict", data={
        "text": EXAMPLE_FAKE,
        "csrf_token": guest.csrf_token_value,
    }).get_data(as_text=True)
    assert "89.58% confidence" in page
    assert "Evidence at a glance" in page
    assert "Trusted domains:" in page or \
        "No trusted domain in the live results." in page
