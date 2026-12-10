"""Batch analysis from .txt/.csv upload or JSON list, with row/size caps."""

import csv
import io
from typing import Any, Optional

from app.ml.model_loader import Predictor
from app.services import history
from app.services.prediction import predict_news


def parse_batch_texts(filename: str, raw: bytes,
                      max_rows: int) -> tuple[Optional[list[str]], Optional[str]]:
    """Turn an uploaded file into a list of news texts."""
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, "That file is not readable text. Please upload a .txt or .csv file saved as UTF-8."

    name = (filename or "").lower()
    if name.endswith(".csv"):
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames:
            return None, "That CSV file looks empty."
        # Prefer a column called text/news/article; else first column.
        column = None
        for candidate in reader.fieldnames:
            if candidate and candidate.strip().lower() in {
                    "text", "news", "article", "content"}:
                column = candidate
                break
        if column is None:
            column = reader.fieldnames[0]
        texts = [(row.get(column) or "").strip() for row in reader]
    elif name.endswith(".txt"):
        texts = [line.strip() for line in content.splitlines()]
    else:
        return None, "Please upload a .txt file (one news per line) or a .csv file with a text column."

    texts = [t for t in texts if t]
    if not texts:
        return None, "No news text was found in that file."
    if len(texts) > max_rows:
        return None, (
            f"That file has {len(texts)} items. Please upload at most "
            f"{max_rows} news items at a time."
        )
    return texts, None


def run_batch(predictor: Predictor, db_path: str, texts: list[str],
              max_text_length: int = 20000,
              user_id: int | None = None) -> dict[str, Any]:
    """Predict every text; bad rows get an error entry, not a crash."""
    results = []
    fake_count = real_count = error_count = 0
    for index, text in enumerate(texts, start=1):
        result, error = predict_news(predictor, text, max_text_length)
        if error:
            error_count += 1
            results.append({
                "row": index,
                "text_snippet": " ".join(text.split())[:160],
                "error": error,
            })
            continue
        history.save_check(db_path, result, text.strip(), source="batch", user_id=user_id)
        if result["verdict"] == "fake":
            fake_count += 1
        else:
            real_count += 1
        results.append({
            "row": index,
            "id": result["id"],
            "text_snippet": " ".join(text.split())[:160],
            "verdict": result["verdict"],
            "verdict_label": result["verdict_label"],
            "confidence": result["confidence"],
            "fake_probability": result["fake_probability"],
            "real_probability": result["real_probability"],
        })
    return {
        "total": len(texts),
        "fake_count": fake_count,
        "real_count": real_count,
        "error_count": error_count,
        "results": results,
    }


def batch_results_csv(batch: dict[str, Any]) -> str:
    """Same batch results as a downloadable CSV string."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["row", "check_id", "verdict", "confidence_percent",
                     "fake_probability_percent", "real_probability_percent",
                     "text_snippet", "error"])
    for item in batch["results"]:
        writer.writerow([
            item["row"], item.get("id", ""), item.get("verdict", ""),
            item.get("confidence", ""), item.get("fake_probability", ""),
            item.get("real_probability", ""), item["text_snippet"],
            item.get("error", ""),
        ])
    return output.getvalue()
