"""Single-article text extraction from .docx/.pdf uploads, stdlib only.

No new dependency: DOCX is a zip of XML (zipfile + ElementTree with
DOCTYPE/ENTITY rejected, macro parts rejected, zip-bomb caps), PDF
text is pulled from content streams (zlib FlateDecode, Tj/TJ string
operators, active-content markers rejected, decompression caps).

Extraction is best-effort by design: a scanned/image PDF or a PDF
whose fonts hide the text behind custom encodings yields too little
readable text and returns a clean error asking the user to paste the
article instead. It never invents text, so no verdict is produced
from a failed extraction.
"""

import io
import re
import time
import zipfile
import zlib
import xml.etree.ElementTree as ET
from typing import Optional

MAX_UPLOAD_BYTES = 1024 * 1024  # mirrors MAX_CONTENT_LENGTH

# DOCX zip-bomb / abuse caps (upload itself is already <= 1 MB).
_DOCX_MAX_ENTRIES = 200
_DOCX_MAX_TOTAL_UNCOMPRESSED = 5 * 1024 * 1024
_DOCX_MAX_DOCUMENT_XML = 2 * 1024 * 1024
_DOCX_MAX_RATIO = 100  # uncompressed:compressed per entry

# PDF caps.
_PDF_MAX_STREAMS = 100
_PDF_MAX_PAGES = 100
_PDF_MAX_DECOMPRESSED = 5 * 1024 * 1024
_PDF_MAX_TEXT_CHARS = 200_000
_PDF_TIME_BUDGET_SECONDS = 5.0
_PDF_PAGE_RE = re.compile(rb"/Type\s*/Page(?![a-zA-Z])")
_PDF_LIMIT_ERROR = (
    "That PDF could not be read within safe limits. Please paste "
    "the article text instead. No verdict was produced.")
_PDF_ACTIVE_MARKERS = (
    b"/JavaScript", b"/JS", b"/OpenAction", b"/AA", b"/Launch",
    b"/EmbeddedFile", b"/RichMedia", b"/Encrypt",
)


def extract_docx_text(raw: bytes) -> tuple[Optional[str], Optional[str]]:
    """Text of a .docx article, or (None, error). Macros rejected."""
    if not raw.startswith(b"PK\x03\x04"):
        return None, ("That file does not look like a Word .docx file. "
                      "Please upload the original .docx, or paste the "
                      "article text instead.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
        infos = archive.infolist()
    except zipfile.BadZipFile:
        return None, ("That .docx file could not be opened. Please "
                      "upload the original .docx, or paste the article "
                      "text instead.")
    if len(infos) > _DOCX_MAX_ENTRIES:
        return None, "That .docx file has too many parts to check safely."
    names = [info.filename for info in infos]
    total_uncompressed = 0
    for info in infos:
        if info.flag_bits & 0x1:  # encrypted entry
            return None, ("That .docx file is password-protected. "
                          "Please upload an unprotected copy, or paste "
                          "the article text instead.")
        total_uncompressed += info.file_size
        if total_uncompressed > _DOCX_MAX_TOTAL_UNCOMPRESSED:
            return None, ("That .docx file expands to too much data to "
                          "check safely (possible zip bomb).")
        if info.compress_size and info.file_size > 1024 * 1024 and \
                info.file_size / info.compress_size > _DOCX_MAX_RATIO:
            return None, ("That .docx file expands to too much data to "
                          "check safely (possible zip bomb).")
        lowered = info.filename.lower()
        if "vbaproject" in lowered or lowered.endswith(".bin"):
            return None, ("That file contains macros or embedded "
                          "objects, so it cannot be checked. Please "
                          "save it as a plain .docx without macros, or "
                          "paste the article text instead.")
    if "[Content_Types].xml" not in names or \
            "word/document.xml" not in names:
        return None, ("That file does not look like a Word .docx file. "
                      "Please upload the original .docx, or paste the "
                      "article text instead.")
    try:
        content_types = archive.read("[Content_Types].xml")
    except (KeyError, zipfile.BadZipFile, RuntimeError):
        return None, "That .docx file could not be read safely."
    if b"macroEnabled" in content_types or b"vbaProject" in content_types:
        return None, ("That file contains macros, so it cannot be "
                      "checked. Please save it as a plain .docx "
                      "without macros, or paste the article text "
                      "instead.")
    document_info = archive.getinfo("word/document.xml")
    if document_info.file_size > _DOCX_MAX_DOCUMENT_XML:
        return None, "That article is too large to check as one file."
    try:
        document_xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile, RuntimeError):
        return None, "That .docx file could not be read safely."
    if len(document_xml) > _DOCX_MAX_DOCUMENT_XML:
        return None, "That article is too large to check as one file."
    # XXE / entity-expansion guard: real Word documents need neither.
    if b"<!DOCTYPE" in document_xml or b"<!ENTITY" in document_xml:
        return None, "That .docx file could not be read safely."
    try:
        root = ET.fromstring(document_xml)
    except ET.ParseError:
        return None, "That .docx file could not be read safely."

    paragraphs: list[str] = []
    current: list[str] = []

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    for element in root.iter():
        name = local(element.tag)
        if name == "t" and element.text:
            current.append(element.text)
        elif name in {"tab", "br"}:
            current.append(" ")
        elif name == "p":
            text = "".join(current).strip()
            if text:
                paragraphs.append(text)
            current = []
    tail = "".join(current).strip()
    if tail:
        paragraphs.append(tail)
    text = "\n\n".join(paragraphs).strip()
    if not text:
        return None, ("No readable article text was found in that "
                      ".docx file. Please paste the article text "
                      "instead.")
    return text, None


def _pdf_unescape(data: bytes) -> str:
    """Decode a PDF literal string body (escapes already delimited)."""
    out = bytearray()
    index = 0
    while index < len(data):
        byte = data[index]
        if byte == 0x5C and index + 1 < len(data):  # backslash escape
            nxt = data[index + 1]
            simple = {ord("n"): 10, ord("r"): 13, ord("t"): 9,
                      ord("b"): 8, ord("f"): 12,
                      ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nxt in simple:
                out.append(simple[nxt])
                index += 2
            elif 48 <= nxt <= 55:  # up to 3 octal digits
                end = index + 1
                while end < len(data) and end < index + 4 and \
                        48 <= data[end] <= 55:
                    end += 1
                out.append(int(data[index + 1:end], 8) & 0xFF)
                index = end
            elif nxt in (10, 13):  # line continuation
                index += 2
                if nxt == 13 and index < len(data) and data[index] == 10:
                    index += 1
            else:
                out.append(nxt)
                index += 2
        else:
            out.append(byte)
            index += 1
    # UTF-16BE with BOM is how some producers store literal strings.
    if out.startswith(b"\xfe\xff"):
        return bytes(out[2:]).decode("utf-16-be", errors="ignore")
    return bytes(out).decode("latin-1", errors="ignore")


_LITERAL_RE = re.compile(rb"\((?:\\.|[^()\\]|\([^()]*\))*\)", re.DOTALL)
_HEX_RE = re.compile(rb"<([0-9A-Fa-f\s]{2,})>")


def _pdf_stream_text(content: bytes,
                     deadline: float | None = None) -> list[str]:
    """Text-showing operands (Tj, TJ, ', \") from one content stream."""
    pieces: list[str] = []
    # TJ arrays and Tj/'/" operands: take every literal/hex string
    # that is followed (within the same operator group) by a text
    # operator, plus strings inside [...] TJ arrays.
    token_re = re.compile(
        rb"\[(?P<array>(?:\\.|[^\]\\])*)\]\s*TJ"
        rb"|(?P<literal>\((?:\\.|[^()\\])*\))\s*(?:Tj|'|\")"
        rb"|<(?P<hex>[0-9A-Fa-f\s]{2,})>\s*(?:Tj|'|\")",
        re.DOTALL)
    for match in token_re.finditer(content):
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError
        if match.group("array") is not None:
            array = match.group("array")
            line = "".join(
                _pdf_unescape(m.group(0)[1:-1])
                for m in _LITERAL_RE.finditer(array))
            if not line:
                line = "".join(
                    _hex_to_text(m.group(1))
                    for m in _HEX_RE.finditer(array))
            if line.strip():
                pieces.append(line)
        elif match.group("literal") is not None:
            line = _pdf_unescape(match.group("literal")[1:-1])
            if line.strip():
                pieces.append(line)
        else:
            line = _hex_to_text(match.group("hex"))
            if line.strip():
                pieces.append(line)
    return pieces


def _hex_to_text(hex_bytes: bytes) -> str:
    cleaned = re.sub(rb"\s+", b"", hex_bytes)
    if len(cleaned) % 2:
        cleaned += b"0"
    try:
        data = bytes.fromhex(cleaned.decode("ascii"))
    except ValueError:
        return ""
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="ignore")
    return data.decode("latin-1", errors="ignore")


def extract_pdf_text(raw: bytes) -> tuple[Optional[str], Optional[str]]:
    """Text of a .pdf article, or (None, error). Best-effort stdlib."""
    deadline = time.monotonic() + _PDF_TIME_BUDGET_SECONDS
    if len(raw) > MAX_UPLOAD_BYTES:
        return None, _PDF_LIMIT_ERROR
    if not raw.startswith(b"%PDF-"):
        return None, ("That file does not look like a PDF. Please "
                      "upload the original .pdf, or paste the article "
                      "text instead.")
    for marker in _PDF_ACTIVE_MARKERS:
        if marker in raw:
            return None, ("That PDF contains active or encrypted "
                          "content, so it cannot be checked safely. "
                          "Please upload a plain text PDF, or paste "
                          "the article text instead.")
    if len(_PDF_PAGE_RE.findall(raw)) > _PDF_MAX_PAGES:
        return None, "That PDF has too many pages to check safely."
    streams = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", raw,
                         re.DOTALL)
    if len(streams) > _PDF_MAX_STREAMS:
        return None, "That PDF has too many parts to check safely."
    pieces: list[str] = []
    total_decompressed = 0
    total_text_chars = 0
    for stream in streams:
        if time.monotonic() > deadline:
            return None, _PDF_LIMIT_ERROR
        content = stream
        # FlateDecode streams decompress; plain streams are used as-is.
        try:
            decompressor = zlib.decompressobj()
            remaining = _PDF_MAX_DECOMPRESSED - total_decompressed
            inflated = decompressor.decompress(stream, remaining + 1)
            if inflated:
                content = inflated
        except zlib.error:
            pass
        total_decompressed += len(content)
        if total_decompressed > _PDF_MAX_DECOMPRESSED:
            return None, ("That PDF expands to too much data to check "
                          "safely (possible decompression bomb).")
        if b"Tj" in content or b"TJ" in content:
            try:
                new_pieces = _pdf_stream_text(content, deadline)
            except TimeoutError:
                return None, _PDF_LIMIT_ERROR
            total_text_chars += sum(len(piece) for piece in new_pieces)
            if total_text_chars > _PDF_MAX_TEXT_CHARS:
                return None, _PDF_LIMIT_ERROR
            pieces.extend(new_pieces)
    text = "\n".join(piece.strip() for piece in pieces if piece.strip())
    text = re.sub(r"[ \t]+", " ", text).strip()
    # Readability gate: custom-encoded/subset fonts can yield glyph
    # gibberish. Refuse rather than verdict gibberish.
    letters = sum(char.isalpha() for char in text)
    words = [w for w in text.split() if any(c.isalpha() for c in w)]
    if len(words) < 20 or letters < 0.6 * max(len(text), 1):
        return None, ("We could not extract readable article text from "
                      "that PDF (it may be scanned images or use "
                      "embedded fonts). Please paste the article text "
                      "instead. No verdict was produced.")
    return text, None
