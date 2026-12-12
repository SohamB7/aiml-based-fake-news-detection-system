"""Article-file and batch analysis from uploads, with row/size caps.

Single article: .txt/.pdf/.docx (extracted, ML + live check).
Batch (secondary): .txt lines / .csv rows, results table.
"""

import csv
import io
import re
from pathlib import Path
from typing import Any, Optional

from app.ml.model_loader import Predictor
from app.services import article_extract, history
from app.services.prediction import predict_news

MAX_UPLOAD_BYTES = 1024 * 1024  # mirrors MAX_CONTENT_LENGTH
# Magic-byte signatures of things that are not plain text, however the
_BINARY_MAGIC = (
    b"MZ", b"\x7fELF", b"PK\x03\x04", b"PK\x05\x06", b"%PDF-",
    b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"\x1f\x8b", b"Rar!",
    b"7z\xbc\xaf", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa", b"#!",
    b"\x00asm",  # WebAssembly
)
# Markup/script openers: an HTML page or script renamed to .txt/.csv.
_MARKUP_RE = re.compile(
    r"<\s*(?:!doctype\s+html|html|head|body|script|iframe|object|"
    r"embed|form|svg|math)\b|<\?php|<%|<jsp:", re.IGNORECASE)


def _sniff_error(raw: bytes, content: str) -> Optional[str]:
    """Reject binary/executable/HTML/script content renamed as text."""
    stripped = raw.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(_BINARY_MAGIC):
        return ("That file does not look like plain text. Please upload "
                "a .txt or .csv file saved as UTF-8.")
    if b"\x00" in raw:
        return ("That file does not look like plain text. Please upload "
                "a .txt or .csv file saved as UTF-8.")
    # Control bytes other than tab/newline/carriage-return/form-feed
    # mean binary content, even if it happened to decode as UTF-8.
    if any(b < 32 and b not in (9, 10, 12, 13) or b == 127 for b in raw):
        return ("That file does not look like plain text. Please upload "
                "a .txt or .csv file saved as UTF-8.")
    if _MARKUP_RE.search(content):
        return ("That file looks like a web page or script, not news "
                "text. Please upload a .txt or .csv file of news items.")
    return None


def _decode_upload(filename: str, raw: bytes):
    """Shared upload gate: size, exact extension, UTF-8, content sniff.

    Returns (suffix, content, error). Used by batch and single modes so
    neither path can skip the magic/markup/control-byte checks.
    """
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return None, None, "No news text was found in that file."
    if len(raw) > MAX_UPLOAD_BYTES:
        return None, None, "That file is too large. Please upload at most 1 MB."
    # Exact final extension only: "evil.txt.exe" and "evil.exe" fail,
    # "evil.exe.txt" still has to pass the content sniff below.
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix not in {".txt", ".csv"}:
        return None, None, "Please upload a .txt file (one news per line) or a .csv file with a text column."
    try:
        content = bytes(raw).decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, None, "That file is not readable text. Please upload a .txt or .csv file saved as UTF-8."
    sniff = _sniff_error(bytes(raw), content)
    if sniff:
        return None, None, sniff
    return suffix, content, None


def _csv_texts(content: str):
    """Text-column values from CSV content, or (None, error)."""
    try:
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames:
            return None, "That CSV file looks empty."
        column = None
        for candidate in reader.fieldnames:
            if candidate and candidate.strip().lower() in {
                    "text", "news", "article", "content"}:
                column = candidate
                break
        if column is None:
            column = reader.fieldnames[0]
        return [(row.get(column) or "").strip() for row in reader], None
    except csv.Error:
        # Oversized field, bad quoting, NULs etc.: a clean 400,
        # never an unhandled 500.
        return None, "That CSV file could not be read. Please check its formatting and try again."


def parse_single_text(filename: str, raw: bytes):
    """Whole file as ONE article: .txt/.pdf/.docx (or .csv joined)."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return None, "No news text was found in that file."
    if len(raw) > MAX_UPLOAD_BYTES:
        return None, "That file is too large. Please upload at most 1 MB."
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix == ".docx":
        return article_extract.extract_docx_text(bytes(raw))
    if suffix == ".pdf":
        return article_extract.extract_pdf_text(bytes(raw))
    if suffix not in {".txt", ".csv"}:
        return None, ("Please upload an article file: .txt, .pdf or "
                      ".docx for a single article, or .txt/.csv for "
                      "batch mode.")
    suffix, content, error = _decode_upload(filename, raw)
    if error:
        return None, error
    if suffix == ".csv":
        texts, error = _csv_texts(content)
        if error:
            return None, error
        text = "\n\n".join(t for t in texts if t).strip()
    else:
        text = content.strip()
    if not text:
        return None, "No news text was found in that file."
    return text, None


def parse_batch_texts(filename: str, raw: bytes,
                      max_rows: int) -> tuple[Optional[list[str]], Optional[str]]:
    """Turn an uploaded file into a list of news texts."""
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) \
            or max_rows < 1:
        max_rows = 100
    max_rows = min(max_rows, 1000)
    if Path(str(filename or "")).suffix.lower() in {".pdf", ".docx"}:
        return None, ("PDF and Word files are checked as a single "
                      "article. Please choose Single article mode, or "
                      "upload a .txt/.csv file for batch mode.")
    suffix, content, error = _decode_upload(filename, raw)
    if error:
        return None, error

    if suffix == ".csv":
        texts, error = _csv_texts(content)
        if error:
            return None, error
    else:
        texts = [line.strip() for line in content.splitlines()]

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
        if not isinstance(text, str):
            error_count += 1
            results.append({
                "row": index, "text_snippet": "",
                "error": "That item was not text.",
            })
            continue
        result, error = predict_news(predictor, text, max_text_length)
        if error:
            error_count += 1
            results.append({
                "row": index,
                "text_snippet": " ".join(text.split())[:160],
                "error": error,
            })
            continue
        if user_id is not None:  # guests: checked, never saved
            history.save_check(db_path, result, text.strip(),
                               source="batch", user_id=user_id)
        if result["verdict"] == "fake":
            fake_count += 1
        else:
            real_count += 1
        results.append({
            "row": index,
            **({"id": result["id"]} if user_id is not None else {}),
            "text_snippet": " ".join(text.split())[:160],
            "verdict": result["verdict"],
            "verdict_label": result["verdict_label"],
            "confidence": result["confidence"],
            "fake_probability": result["fake_probability"],
            "real_probability": result["real_probability"],
        })
    return {
        # No per-row live search in batch (cost/rate limits); check
        # individual items as text for automatic live sources.
        "live_check": {
            "status": "skipped", "per_row": False,
            "reason": ("Live web check is not run per batch row; "
                       "check an item individually as text for "
                       "automatic live sources."),
        },
        "total": len(texts),
        "fake_count": fake_count,
        "real_count": real_count,
        "error_count": error_count,
        "results": results,
    }


def _csv_safe(value: Any) -> Any:
    """Neutralise spreadsheet formula injection in downloaded CSVs:"""
    if isinstance(value, str) and value.lstrip("\t\r ")[:1] in {
            "=", "+", "-", "@", "|", "%"}:
        return "'" + value
    return value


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
            item.get("real_probability", ""),
            _csv_safe(item["text_snippet"]),
            _csv_safe(item.get("error", "")),
        ])
    return output.getvalue()
