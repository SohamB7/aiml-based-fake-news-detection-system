"""JSON API blueprint: canonical /api/v1/* plus legacy /api/* alias."""

import json
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, Response, current_app, jsonify, request

from app.constants import APP_VERSION
from app.security import (
    csrf_protect, csrf_token, current_user_id, login_required_api,
    predict_rate_limit, rate_limit, require_admin,
)
from app.services import admin as admin_service
from app.services import auth as auth_service
from app.services import batch as batch_service
from app.services import tokens
from app.services import history, live_check, url_extract
from app.services.prediction import build_report, predict_news


def api_error(message: str, status: int = 400) -> tuple[Response, int]:
    """Consistent JSON error shape for every API endpoint."""
    return jsonify({"error": message}), status


# Guest Link/File decision: allowed for all visitors, nothing saved,
# stricter per-IP limits than login (link 5/min vs 30, file 3/min vs
# 20, batch rows 20 vs MAX_BATCH_ROWS). SSRF guards live in
# url_extract; upload sniffing/formula checks live in batch service.
GUEST_MAX_BATCH_ROWS = 20


def guest_aware_rate_limit(login_limit, guest_limit, scope):
    """Per-IP limit that is stricter for guests than logged-in users."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user_id = current_user_id()
            # A sent-but-invalid Bearer token must not downgrade to guest.
            if user_id is None and request.headers.get(
                    "Authorization", "").startswith("Bearer "):
                return api_error("Please log in first.", 401)
            limit = login_limit if user_id else guest_limit
            key_scope = scope if user_id else f"guest-{scope}"
            limiter = current_app.extensions["rate_limiter"]
            key = f"{key_scope}:{request.remote_addr or 'unknown'}"
            if not limiter.allow(key, limit, 60):
                return api_error(
                    "Too many requests. Please wait a moment and "
                    "try again.", 429)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def _predictor():
    return current_app.extensions["predictor"]


def _attach_live(result, text):
    """Automatic live check (config-gated); never blocks the verdict."""
    live_enabled = bool(current_app.config.get("LIVE_CHECK_AUTO", True))
    live_check.attach_live_check(
        result, text,
        enabled=live_enabled,
        cache_ttl=current_app.config.get(
            "LIVE_CHECK_CACHE_TTL_SECONDS", 600),
        cache_max=current_app.config.get(
            "LIVE_CHECK_CACHE_MAX_ENTRIES", 128),
        person_enabled=live_enabled and bool(
            current_app.config.get("PERSON_CHECK_AUTO", True)),
        factcheck_api_key=current_app.config.get(
            "FACTCHECK_API_KEY", ""))


def _save_live(result, user_id):
    """Persist live summary for a saved check, when search succeeded."""
    payload = result.get("live_check") or {}
    if payload.get("status") != "ok" or not result.get("id"):
        return
    history.save_live_check(
        _db_path(), result["id"],
        json.dumps({
            **{k: payload[k] for k in (
                "query", "total_sources", "trusted_sources",
                "fact_checks", "signal", "summary")},
            "combined_category":
                (result.get("combined_assessment") or {}).get("category"),
        }), user_id=user_id)


def _db_path() -> str:
    return (current_app.config.get("DATABASE_URL")
            or current_app.config["DATABASE_PATH"])


_MAX_ID = 9223372036854775807


def _json_object() -> dict:
    """Request JSON as an object; lists/strings/numbers/malformed"""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _parse_check_id(value) -> int | None:
    """Strict check-id: positive bounded int, or a digit string."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit() \
            and len(value.strip()) <= 19:
        number = int(value.strip())
    else:
        return None
    return number if 1 <= number <= _MAX_ID else None


def make_api_blueprint(name: str) -> Blueprint:
    """Build the API blueprint under a unique registration name."""
    bp = Blueprint(name, __name__)

    @bp.route("/health")
    def health() -> Response:
        """Quick status check, useful for deployment and monitoring."""
        predictor = _predictor()
        info = predictor.model_info() or {}
        return jsonify({
            "status": "ok" if predictor.loaded else "model_not_loaded",
            "model_loaded": predictor.loaded,
            "model_ready": predictor.loaded,
            "version": APP_VERSION,
            "api_version": "v1",
            "algorithm": info.get("algorithm"),
            "model": predictor.metrics.get("production_model"),
            "model_accuracy": info.get("accuracy"),
        })

    @bp.route("/csrf-token")
    def csrf_token_endpoint() -> Response:
        """Token for API clients; send it back as X-CSRFToken header."""
        return jsonify({"csrf_token": csrf_token()})

    @bp.route("/auth/token", methods=["POST"])
    @rate_limit(limit=10, window_seconds=300, scope="auth-token")
    def auth_token() -> tuple[Response, int] | Response:
        """POST {email, password} -> Bearer JWT for API clients."""
        data = _json_object()
        # Allowlist: only email/password are read; role/is_admin/etc.
        # in a crafted body are ignored. Admin comes from the
        # database row only, never from a token claim.
        email = data.get("email", request.form.get("email", ""))
        password = data.get("password", request.form.get("password", ""))
        if not isinstance(email, str) or not isinstance(password, str):
            return api_error("Invalid email or password.", 401)
        user, _error = auth_service.authenticate(
            _db_path(), email, password,
            security_logger=current_app.extensions["security_logger"],
            admin_emails=current_app.config.get("ADMIN_EMAILS", ""))
        if not user:
            return api_error("Invalid email or password.", 401)
        expiry = int(current_app.config.get("JWT_EXPIRY_SECONDS", 3600))
        token = tokens.create_token(
            current_app.config["SECRET_KEY"], user, expiry)
        current_app.logger.info("api token issued user_id=%s", user["id"])
        return jsonify({
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": expiry,
        })

    @bp.route("/predict", methods=["POST"])
    @csrf_protect
    @predict_rate_limit
    def predict() -> tuple[Response, int] | Response:
        """POST {"text": "..."} -> verdict and probabilities."""
        predictor = _predictor()
        data = _json_object()
        # Also accept normal form data, so simple tools can test it easily.
        text = data.get("text", request.form.get("text", ""))
        if not isinstance(text, str):
            return api_error("Please paste some news text first.")
        result, error = predict_news(
            predictor, text, current_app.config["MAX_TEXT_LENGTH"])
        if error:
            return api_error(error, 503 if not predictor.loaded else 400)
        user_id = current_user_id()
        _attach_live(result, text.strip())  # guest + login, automatic
        result["guest"] = user_id is None
        result["saved"] = user_id is not None
        if user_id is not None:
            history.save_check(_db_path(), result, text.strip(),
                               source="text", user_id=user_id)
            _save_live(result, user_id)
            current_app.logger.info(
                "check #%s verdict=%s confidence=%s source=text",
                result["id"], result["verdict"], result["confidence"])
        return jsonify(result)

    @bp.route("/predict-url", methods=["POST"])
    @csrf_protect
    @guest_aware_rate_limit(login_limit=30, guest_limit=5,
                            scope="predict-url")
    def predict_url() -> tuple[Response, int] | Response:
        """POST {"url": "..."} -> fetch the article, then predict."""
        predictor = _predictor()
        data = _json_object()
        raw_url = data.get("url", request.form.get("url", ""))
        url = raw_url.strip() if isinstance(raw_url, str) else ""
        if not url or len(url) > 2048:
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
        _attach_live(result, article["text"])  # URL checks too
        user_id = current_user_id()
        result["guest"] = user_id is None
        result["saved"] = user_id is not None
        if user_id is not None:
            history.save_check(_db_path(), result, article["text"],
                               source="url", source_url=url,
                               user_id=user_id)
            _save_live(result, user_id)
        result["source"] = "url"
        result["source_url"] = url
        result["article_title"] = article.get("title", "")
        result["extracted_text"] = article["text"]
        # Fetched-article provenance, shown before the verdict.
        result["article_final_url"] = article.get("final_url") or url
        result["article_domain"] = article.get("domain") or (
            urlparse(result["article_final_url"]).hostname or "")
        result["article_published_date"] = article.get(
            "published_date", "")
        result["article_extract"] = article.get("extract") or (
            " ".join(article["text"].split())[:320])
        return jsonify(result)

    @bp.route("/batch", methods=["POST"])
    @csrf_protect
    @guest_aware_rate_limit(login_limit=20, guest_limit=3, scope="batch")
    def batch() -> tuple[Response, int] | Response:
        """Article-file check: mode=single (one .txt/.pdf/.docx article,
        the primary use) or mode=batch (secondary, many .txt/.csv items).

        Guests may use both; nothing is saved for guests and the batch
        row cap is stricter (20 vs MAX_BATCH_ROWS for login).
        """
        predictor = _predictor()
        if not predictor.loaded:
            return api_error(predictor.error or "Model is not loaded.", 503)
        user_id = current_user_id()
        max_rows = current_app.config["MAX_BATCH_ROWS"]
        if user_id is None:
            max_rows = min(max_rows, GUEST_MAX_BATCH_ROWS)
        mode = (request.form.get("mode") or "batch").strip().lower()
        if mode not in {"batch", "single"}:
            return api_error("Please choose single article or batch mode.")

        uploaded = request.files.get("file")
        if mode == "single":
            if uploaded is None or not uploaded.filename:
                return api_error(
                    "Please choose an article file (.txt, .pdf or .docx) first.")
            text, error = batch_service.parse_single_text(
                uploaded.filename, uploaded.read())
            if error:
                return api_error(error, 400)
            result, error = predict_news(
                predictor, text, current_app.config["MAX_TEXT_LENGTH"])
            if error:
                return api_error(error, 400)
            _attach_live(result, text)  # single article: live sources too
            result["guest"] = user_id is None
            result["saved"] = user_id is not None
            result["mode"] = "single"
            if user_id is not None:
                history.save_check(_db_path(), result, text,
                                   source="file", user_id=user_id)
                _save_live(result, user_id)
            result["source"] = "file"
            result["extracted_text"] = text
            return jsonify(result)
        if uploaded is not None and uploaded.filename:
            texts, error = batch_service.parse_batch_texts(
                uploaded.filename, uploaded.read(), max_rows)
            if error:
                return api_error(error, 400)
        else:
            data = _json_object()
            texts = data.get("texts")
            if not isinstance(texts, list) or not texts:
                return api_error(
                    'Upload a .txt/.csv file, or send JSON '
                    '{"texts": ["news one", "news two"]}.')
            if len(texts) > max_rows:
                return api_error(
                    f"That request has {len(texts)} items. Please send "
                    f"at most {max_rows} news items at a time.")

        # Non-string items are dropped, never str()-coerced into text.
        texts = [t.strip() for t in texts
                 if isinstance(t, str) and t.strip()]
        if not texts:
            return api_error("No news text was found in that request.")

        outcome = batch_service.run_batch(
            predictor, _db_path(), texts,
            current_app.config["MAX_TEXT_LENGTH"],
            user_id=user_id)
        outcome["guest"] = user_id is None
        outcome["saved"] = user_id is not None
        outcome["mode"] = "batch"
        outcome["max_rows"] = max_rows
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
        """POST {text: ..., check_id: 1} -> live web evidence."""
        data = _json_object()
        raw_text = data.get("text", request.form.get("text", ""))
        text = raw_text.strip() if isinstance(raw_text, str) else ""
        if len(text.split()) < 5:
            return api_error(
                "Paste the news text first, then run the live check.")
        if len(text) > current_app.config["MAX_TEXT_LENGTH"]:
            return api_error("That text is too long for a live check.")

        # IDOR guard before any outbound search: a supplied check_id
        raw_check_id = data.get("check_id", data.get("id"))
        check_id = None
        if raw_check_id is not None:
            check_id = _parse_check_id(raw_check_id)
            if check_id is None:
                return api_error("Check id must be a positive number.")
            if history.get_check(_db_path(), check_id,
                                 user_id=current_user_id()) is None:
                return api_error("No saved check with that id.", 404)

        # The claim text is data only: it is reduced to plain keywords
        payload = live_check.live_check(
            text,
            cache_ttl=current_app.config.get(
                "LIVE_CHECK_CACHE_TTL_SECONDS", 600),
            cache_max=current_app.config.get(
                "LIVE_CHECK_CACHE_MAX_ENTRIES", 128))
        from app.services import person_check
        try:
            payload["person_context"] = person_check.person_context(
                text,
                enabled=bool(current_app.config.get(
                    "PERSON_CHECK_AUTO", True)),
                factcheck_api_key=current_app.config.get(
                    "FACTCHECK_API_KEY", ""),
                cache_ttl=current_app.config.get(
                    "LIVE_CHECK_CACHE_TTL_SECONDS", 600),
                cache_max=current_app.config.get(
                    "LIVE_CHECK_CACHE_MAX_ENTRIES", 128))
        except Exception:  # never break the live-check response
            payload["person_context"] = {
                "status": "unavailable", "people": [],
                "disclaimer": person_check.DISCLAIMER,
                "factcheck_api": "not_configured"}

        if check_id is not None and payload["status"] == "ok":
            saved = history.save_live_check(
                _db_path(), check_id,
                json.dumps({k: payload[k] for k in (
                    "query", "total_sources", "trusted_sources",
                    "fact_checks", "signal", "summary")}),
                user_id=current_user_id())
            payload["check_id"] = check_id
            payload["saved"] = saved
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
    @rate_limit(limit=60, window_seconds=60, scope="feedback")
    def feedback() -> tuple[Response, int] | Response:
        """POST {"id": 1, "correct": true} - user judges our prediction."""
        data = _json_object()
        raw_id = data.get("id", data.get("history_id"))
        correct = data.get("correct")
        if correct is None and "feedback" in data:
            label = data["feedback"]
            if isinstance(label, str) and label.lower() in {
                    "correct", "incorrect"}:
                correct = label.lower() == "correct"
        if raw_id is None or correct is None:
            return api_error('Send {"id": <check id>, "correct": true/false}.')
        # Strict types: "false"/0/1 must not be truthiness-coerced.
        if not isinstance(correct, bool):
            return api_error('Send {"id": <check id>, "correct": true/false}.')
        check_id = _parse_check_id(raw_id)
        if check_id is None:
            return api_error("Check id must be a positive number.")

        if not history.save_feedback(_db_path(), check_id, correct, user_id=current_user_id()):
            return api_error("No saved check with that id.", 404)
        feedback_value = "correct" if correct else "incorrect"
        current_app.logger.info(
            "feedback for check #%s: %s", check_id, feedback_value)
        return jsonify({"id": check_id, "feedback": feedback_value,
                        "message": "Thank you, your feedback was saved."})

    @bp.route("/report/<int:check_id>")
    @login_required_api
    def report_download(check_id: int) -> tuple[Response, int] | Response:
        """Download a plain-text report for one saved check."""
        if _parse_check_id(check_id) is None:
            # Negative/huge path ids: plain 404, never a driver overflow.
            return api_error("No saved check with that id.", 404)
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
    @rate_limit(limit=60, window_seconds=60, scope="report")
    def report() -> tuple[Response, int] | Response:
        """POST {"id": 1} -> same downloadable report as the GET route."""
        data = _json_object()
        raw_id = data.get("id", data.get("history_id"))
        if raw_id is None:
            return api_error('Send {"id": <check id>}.')
        check_id = _parse_check_id(raw_id)
        if check_id is None:
            return api_error("Check id must be a positive number.")
        return report_download(check_id)

    @bp.route("/admin/users")
    @require_admin(api=True)
    def admin_users() -> Response:
        """Admin only: accounts without password hashes."""
        return jsonify({"users": auth_service.list_users(_db_path())})

    @bp.route("/admin/stats")
    @require_admin(api=True)
    def admin_stats() -> Response:
        """Admin only: site-wide totals."""
        return jsonify(admin_service.admin_stats(_db_path()))

    @bp.route("/admin/feedback")
    @require_admin(api=True)
    def admin_feedback() -> Response:
        """Admin only: latest feedback queue."""
        return jsonify(
            {"feedback": admin_service.feedback_queue(_db_path())})

    return bp
