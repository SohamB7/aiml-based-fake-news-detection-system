"""Prediction, word-level explanation, linguistic features, report building."""

import json
import re
from typing import Any, Optional

from app.ml.model_loader import Predictor
# Text cleaning: must match train_model.py exactly, or TF-IDF words won't align.
URL_PATTERN = re.compile(r"https?://\S+|www\.\S+")
NON_WORD_PATTERN = re.compile(r"[^a-z0-9\s]")
WHITESPACE_PATTERN = re.compile(r"\s+")

# Uncertainty routing: short claims and near-50/50 scores carry too little
UNCERTAIN_LOW = 35.0
UNCERTAIN_HIGH = 65.0
SHORT_TEXT_WORDS = 25


def clean_text(raw_text: Any) -> str:
    """Lowercase the text and remove URLs, punctuation and extra spaces."""
    if not isinstance(raw_text, str):
        return ""
    text = raw_text.lower()
    text = URL_PATTERN.sub(" ", text)
    text = NON_WORD_PATTERN.sub(" ", text)
    return WHITESPACE_PATTERN.sub(" ", text).strip()


def text_stats(raw_text: str) -> dict[str, int]:
    """Basic counts shown under the result."""
    words = raw_text.split()
    sentences = [s for s in re.split(r"[.!?]+", raw_text) if s.strip()]
    return {
        "words": len(words),
        "characters": len(raw_text),
        "sentences": len(sentences),
    }


def linguistic_features(raw_text: str) -> dict[str, Any]:
    """Writing-style signals for display only; not model inputs, verdict unaffected."""
    words = raw_text.split()
    sentences = [s for s in re.split(r"[.!?]+", raw_text) if s.strip()]
    letters = [c for c in raw_text if c.isalpha()]
    capital_letters = [c for c in letters if c.isupper()]
    cleaned_words = [clean_text(w) for w in words]
    cleaned_words = [w for w in cleaned_words if w]
    return {
        "word_count": len(words),
        "sentence_count": len(sentences),
        "avg_sentence_length": (
            round(len(words) / len(sentences), 1) if sentences else 0
        ),
        "avg_word_length": (
            round(sum(len(w) for w in cleaned_words) / len(cleaned_words), 1)
            if cleaned_words else 0
        ),
        "capital_letter_ratio": (
            round(len(capital_letters) / len(letters) * 100, 1)
            if letters else 0
        ),
        "exclamation_count": raw_text.count("!"),
        "question_count": raw_text.count("?"),
        "unique_word_ratio": (
            round(len(set(cleaned_words)) / len(cleaned_words) * 100, 1)
            if cleaned_words else 0
        ),
    }


def top_words(predictor: Predictor, features: Any,
              limit: int = 6) -> tuple[list, list]:
    """Top contributing words: TF-IDF value x Logistic Regression coefficient."""
    model = predictor.model
    if not hasattr(model, "coef_"):
        return [], []

    coefficients = model.coef_[0]
    feature_names = predictor.vectorizer.get_feature_names_out()

    # features is a sparse matrix with one row; get the non-zero entries
    row = features.tocoo()
    contributions = []
    for index, tfidf_value in zip(row.col, row.data):
        score = float(tfidf_value * coefficients[index])
        contributions.append((feature_names[index], round(score, 4)))

    fake_words = sorted(
        [c for c in contributions if c[1] > 0],
        key=lambda c: c[1], reverse=True,
    )[:limit]
    real_words = sorted(
        [c for c in contributions if c[1] < 0], key=lambda c: c[1]
    )[:limit]

    return (
        [{"word": w, "score": s} for w, s in fake_words],
        [{"word": w, "score": s} for w, s in real_words],
    )


def predict_news(predictor: Predictor, raw_text: Any,
                 max_text_length: int = 20000
                 ) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Main prediction function. Returns (result_dict, error_message)."""
    if not predictor.loaded:
        return None, predictor.error or "Model is not loaded."

    # News text is untrusted data only: it is cleaned and fed to the
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, "Please paste some news text first."
    if isinstance(max_text_length, bool) \
            or not isinstance(max_text_length, int) \
            or max_text_length < 1:
        max_text_length = 20000
    max_text_length = min(max_text_length, 100000)

    raw_text = raw_text.strip()
    if len(raw_text) > max_text_length:
        return None, (
            "This text is too long. Please paste at most %s characters "
            "(the headline and first few paragraphs are enough)."
            % f"{max_text_length:,}"
        )
    if len(raw_text.split()) < 5:
        return None, (
            "This text is too short to judge. Please paste at least "
            "one full sentence (5 or more words) from the news article."
        )

    cleaned = clean_text(raw_text)
    if not cleaned:
        return None, "After cleaning, no usable words were left in the text."

    features = predictor.vectorizer.transform([cleaned])

    # All-zero TF-IDF row (no known words) would make the prediction meaningless.
    if features.nnz == 0:
        return None, (
            "None of these words were seen during training, so the model "
            "cannot judge this text. Try a longer English news paragraph."
        )

    probabilities = predictor.model.predict_proba(features)[0]
    # classes_ is [0, 1] where 0 = real and 1 = fake
    class_index = {
        int(label): i for i, label in enumerate(predictor.model.classes_)
    }
    real_probability = float(probabilities[class_index[0]]) * 100
    fake_probability = float(probabilities[class_index[1]]) * 100

    if fake_probability >= real_probability:
        verdict, verdict_label, confidence = (
            "fake", "Likely Fake", fake_probability)
    else:
        verdict, verdict_label, confidence = (
            "real", "Likely Real", real_probability)

    word_count = len(raw_text.split())
    uncertain = (
        word_count < SHORT_TEXT_WORDS
        or UNCERTAIN_LOW <= fake_probability <= UNCERTAIN_HIGH
    )
    if uncertain:
        verdict_label = "Uncertain"
    uncertainty_reason = None
    if word_count < SHORT_TEXT_WORDS:
        uncertainty_reason = (
            "Short text: too little writing style to judge confidently. "
            "Live sources are checked automatically below."
        )
    elif uncertain:
        uncertainty_reason = (
            "The model score is close to 50/50. "
            "Live sources are checked automatically below."
        )

    fake_words, real_words = top_words(predictor, features)

    result = {
        "verdict": verdict,
        "verdict_label": verdict_label,
        "confidence": round(confidence, 2),
        "fake_probability": round(fake_probability, 2),
        "real_probability": round(real_probability, 2),
        "model": "logistic_regression",
        "uncertain": uncertain,
        "needs_live_check": uncertain,
        "uncertainty_reason": uncertainty_reason,
        "top_fake_words": fake_words,
        "top_real_words": real_words,
        "stats": text_stats(raw_text),
        "linguistic_features": linguistic_features(raw_text),
    }
    return result, None


def build_report(predictor: Predictor, check: dict[str, Any],
                 max_text_length: int = 20000) -> str:
    """Plain-text analysis report for one saved check (downloadable)."""
    result, _ = predict_news(predictor, check["full_text"], max_text_length)
    info = predictor.model_info() or {}
    lines = [
        "AIML-Based Fake News Detection System - Analysis Report",
        "=" * 58,
        "AI-Powered News Verification",
        "",
        f"Check ID      : {check['id']}",
        f"Date (UTC)    : {check['created_at']}",
        f"Source        : {check['source']}",
    ]
    if check.get("source_url"):
        lines.append(f"Source URL    : {check['source_url']}")
    lines += [
        "",
        f"Verdict       : {'Likely Fake' if check['verdict'] == 'fake' else 'Likely Real'}",
        f"Confidence    : {check['confidence']}%",
        f"Fake probability : {check['fake_probability']}%",
        f"Real probability : {check['real_probability']}%",
    ]
    if check.get("feedback"):
        lines.append(f"User feedback : prediction marked {check['feedback']}")
    if check.get("live_check"):
        try:
            evidence = json.loads(check["live_check"])
            lines += [
                "",
                "Live web evidence (separate from the model verdict)",
                f"  Sources found    : {evidence.get('total_sources')}",
                f"  Trusted outlets  : {', '.join(evidence.get('trusted_sources') or []) or 'none in top results'}",
                f"  Fact-checks      : {len(evidence.get('fact_checks') or [])}",
                f"  Summary          : {evidence.get('summary')}",
            ]
        except (ValueError, TypeError):
            pass
    if result:
        lines += ["", "Words pushing towards FAKE (word: contribution)"]
        lines += [f"  {w['word']}: {w['score']}"
                  for w in result["top_fake_words"]] or ["  (none)"]
        lines += ["", "Words pushing towards REAL (word: contribution)"]
        lines += [f"  {w['word']}: {w['score']}"
                  for w in result["top_real_words"]] or ["  (none)"]
        stats = result["stats"]
        lines += ["", f"Text stats    : {stats['words']} words, "
                      f"{stats['characters']} characters, "
                      f"{stats['sentences']} sentences"]
        lf = result["linguistic_features"]
        lines += [
            "",
            "Writing-style signals (information only, not used by the model)",
            f"  Avg sentence length : {lf['avg_sentence_length']} words",
            f"  Capital letters     : {lf['capital_letter_ratio']}%",
            f"  Exclamation marks   : {lf['exclamation_count']}",
            f"  Question marks      : {lf['question_count']}",
            f"  Unique words        : {lf['unique_word_ratio']}%",
        ]
    lines += [
        "",
        "Model",
        "-" * 58,
        f"Algorithm     : {info.get('algorithm', 'Logistic Regression')} with TF-IDF (20,000 features)",
        f"Training data : {info.get('train_articles')} articles, tested on {info.get('test_articles')}",
        f"Test accuracy : {round((info.get('accuracy') or 0) * 100, 2)}%",
        "",
        "Checked text",
        "-" * 58,
        check["full_text"],
        "",
        "Note: this model judges writing patterns, not facts. Always verify",
        "important news from a trusted source before sharing it.",
    ]
    return "\n".join(lines) + "\n"
