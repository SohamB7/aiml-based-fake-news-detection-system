"""JSON API blueprint: canonical /api/v1/* plus legacy /api/* alias."""

import json

from flask import Blueprint, Response, current_app, jsonify, request

from app.constants import APP_VERSION
from app.security import (
    csrf_protect, csrf_token, current_user_id, login_required_api,
    rate_limit,
)
from app.services import batch as batch_service
from app.services import history, live_check, url_extract
from app.services.prediction import build_report, predict_news


def api_error(message: str, status: int = 400) -> tuple[Response, int]:
    """Consistent JSON error shape for every API endpoint."""
    return jsonify({"error": message}), status


def _predictor():
    return current_app.extensions["predictor"]


def _db_path() -> str:
    return current_app.config["DATABASE_PATH"]


def make_api_blueprint(name: str) -> Blueprint:
    """Build the API blueprint under a unique registration name."""
    bp = Blueprint(name, __name__)

    @bp.route("/health")
    def health() -> Response:
        """Quick status check, useful for deployment and monitoring."""
        predictor = _predictor()
        return jsonify({
            "status": "ok" if predictor.loaded else "model_not_loaded",
            "model_loaded": predictor.loaded,
            "version": APP_VERSION,
            "api_version": "v1",
            "algorithm": (predictor.model_info() or {}).get("algorithm"),
        })

    @bp.route("/csrf-token")
    def csrf_token_endpoint() -> Response:
        """Token for API clients; send it back as X-CSRFToken header."""
        return jsonify({"csrf_token": csrf_token()})

    @bp.route("/predict", methods=["POST"])
    @login_required_api
    @csrf_protect
    @rate_limit(limit=60, window_seconds=60, scope="predict")
    def predict() -> tuple[Response, int] | Response:
        """POST {"text": "..."} -> verdict and probabilities."""
        predictor = _predictor()
        data = request.get_json(silent=True) or {}
        # Also accept normal form data, so simple tools can test it easily.
        text = data.get("text", request.form.get("text", ""))
        result, error = predict_news(
            predictor, text, current_app.config["MAX_TEXT_LENGTH"])
        if error:
            return api_error(error, 503 if not predictor.loaded else 400)
        history.save_check(_db_path(), result, str(text).strip(),
                           source="text", user_id=current_user_id())
        current_app.logger.info(
            "check #%s verdict=%s confidence=%s source=text",
            result["id"], result["verdict"], result["confidence"])
        return jsonify(result)

    @bp.route("/predict-url", methods=["POST"])
    @login_required_api
    @csrf_protect
    @rate_limit(limit=30, window_seconds=60, scope="predict-url")
    def predict_url() -> tuple[Response, int] | Response:
        """POST {"url": "..."} -> fetch the article, then predict."""
        predictor = _predictor()
        data = request.get_json(silent=True) or {}
        url = str(data.get("url", request.form.get("url", ""))).strip()
        if not url:
            return api_error("Please paste a news article link first.")
        if not predictor.loaded:
            return api_error(predictor.error or "Model is not loaded.", 503)

        article, error = url_extract.fetch_url_text(
            url, current_app.config["MAX_TEXT_LENGTH"])
        if error:
            return api_error(error, 400)

        result, error = predict_news(
            predictor, article["text"],
            current_app.config["MAX_TEXT_LENGTH"])
        if error:
            return api_error(error, 400)
        history.save_check(_db_path(), result, article["text"],
                           source="url", source_url=url,
                           user_id=current_user_id())
        result["article_title"] = article["title"]
        result["extracted_text"] = article["text"]
        return jsonify(result)

    @bp.route("/batch", methods=["POST"])
    @login_required_api
    @csrf_protect
    @rate_limit(limit=20, window_seconds=60, scope="batch")
    def batch() -> tuple[Response, int] | Response:
        """Check many news items at once (file upload or JSON {"texts": [...]})."""
        predictor = _predictor()
        if not predictor.loaded:
            return api_error(predictor.error or "Model is not loaded.", 503)
        max_rows = current_app.config["MAX_BATCH_ROWS"]

        uploaded = request.files.get("file")
        if uploaded is not None and uploaded.filename:
            texts, error = batch_service.parse_batch_texts(
                uploaded.filename, uploaded.read(), max_rows)
            if error:
                return api_error(error, 400)
        else:
            data = request.get_json(silent=True) or {}
            texts = data.get("texts")
            if not isinstance(texts, list) or not texts:
                return api_error(
                    'Upload a .txt/.csv file, or send JSON '
                    '{"texts": ["news one", "news two"]}.')
            texts = [str(t).strip() for t in texts if str(t).strip()]
            if not texts:
                return api_error("No news text was found in that request.")
            if len(texts) > max_rows:
                return api_error(
                    f"That request has {len(texts)} items. Please send "
                    f"at most {max_rows} news items at a time.")

        outcome = batch_service.run_batch(
            predictor, _db_path(), texts,
            current_app.config["MAX_TEXT_LENGTH"],
            user_id=current_user_id())
        current_app.logger.info(
            "batch check total=%s fake=%s real=%s errors=%s",
            outcome["total"], outcome["fake_count"],
            outcome["real_count"], outcome["error_count"])

        if request.args.get("format", "").lower() == "csv":
            return Response(
                batch_service.batch_results_csv(outcome),
                mimetype="text/csv",
                headers={"Content-Disposition":
                         "attachment; filename=batch-results.csv"},
            )
        return jsonify(outcome)

    @bp.route("/live-check", methods=["POST"])
    @login_required_api
    @csrf_protect
    @rate_limit(limit=20, window_seconds=60, scope="live-check")
    def live_check_endpoint() -> tuple[Response, int] | Response:
        """POST {"text": "...", "check_id": 1} -> live web evidence.

        Searches the web for coverage of the claim. Always 200 with a
        status field (ok / unavailable) so the UI degrades gracefully
        offline; the ML verdict is never changed by this evidence.
        """
        data = request.get_json(silent=True) or {}
        text = str(data.get("text", request.form.get("text", ""))).strip()
        if len(text.split()) < 5:
            return api_error(
                "Paste the news text first, then run the live check.")
        if len(text) > current_app.config["MAX_TEXT_LENGTH"]:
            return api_error("That text is too long for a live check.")

        payload = live_check.live_check(text)

        check_id = data.get("check_id", data.get("id"))
        if check_id is not None and payload["status"] == "ok":
            try:
                saved = history.save_live_check(
                    _db_path(), int(check_id),
                    json.dumps({k: payload[k] for k in (
                        "query", "total_sources", "trusted_sources",
                        "fact_checks", "signal", "summary")}),
                    user_id=current_user_id())
                payload["check_id"] = int(check_id)
                payload["saved"] = saved
            except (TypeError, ValueError):
                pass  # a bad id must not break the evidence response
        current_app.logger.info(
            "live-check status=%s sources=%s trusted=%s fact_checks=%s",
            payload["status"], payload["total_sources"],
            payload["trusted_count"], payload["fact_check_count"])
        return jsonify(payload)

    @bp.route("/history")
    @login_required_api
    def history_list() -> Response:
        """Latest 20 checks, newest first."""
        return jsonify({"history": history.recent_history(_db_path(), 20, user_id=current_user_id())})

    @bp.route("/stats")
    @login_required_api
    def stats() -> Response:
        """Totals for the stats strip on the home page."""
        return jsonify(history.statistics(_db_path(), user_id=current_user_id()))

    @bp.route("/feedback", methods=["POST"])
    @login_required_api
    @csrf_protect
    def feedback() -> tuple[Response, int] | Response:
        """POST {"id": 1, "correct": true} - user judges our prediction."""
        data = request.get_json(silent=True) or {}
        check_id = data.get("id", data.get("history_id"))
        correct = data.get("correct")
        if correct is None and "feedback" in data:
            correct = str(data["feedback"]).lower() == "correct"
        if check_id is None or correct is None:
            return api_error('Send {"id": <check id>, "correct": true/false}.')
        try:
            check_id = int(check_id)
        except (TypeError, ValueError):
            return api_error("Check id must be a number.")

        if not history.save_feedback(_db_path(), check_id, bool(correct), user_id=current_user_id()):
            return api_error("No saved check with that id.", 404)
        feedback_value = "correct" if bool(correct) else "incorrect"
        current_app.logger.info(
            "feedback for check #%s: %s", check_id, feedback_value)
        return jsonify({"id": check_id, "feedback": feedback_value,
                        "message": "Thank you, your feedback was saved."})

    @bp.route("/report/<int:check_id>")
    @login_required_api
    def report_download(check_id: int) -> tuple[Response, int] | Response:
        """Download a plain-text report for one saved check."""
        check = history.get_check(_db_path(), check_id, user_id=current_user_id())
        if check is None:
            return api_error("No saved check with that id.", 404)
        return Response(
            build_report(_predictor(), check,
                         current_app.config["MAX_TEXT_LENGTH"]),
            mimetype="text/plain",
            headers={"Content-Disposition":
                     f"attachment; filename=fake-news-report-{check_id}.txt"},
        )

    @bp.route("/report", methods=["POST"])
    @login_required_api
    @csrf_protect
    def report() -> tuple[Response, int] | Response:
        """POST {"id": 1} -> same downloadable report as the GET route."""
        data = request.get_json(silent=True) or {}
        check_id = data.get("id", data.get("history_id"))
        if check_id is None:
            return api_error('Send {"id": <check id>}.')
        try:
            return report_download(int(check_id))
        except (TypeError, ValueError):
            return api_error("Check id must be a number.")

    return bp
