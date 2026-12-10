"""Article extraction from a URL (stdlib html.parser; private IPs blocked, SSRF guard)."""

import ipaddress
import socket
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urlparse

import requests


class ArticleTextParser(HTMLParser):
    """Collect readable text from paragraphs and headings."""

    SKIP_TAGS = {"script", "style", "noscript", "nav", "footer",
                 "header", "aside", "form", "svg"}
    TEXT_TAGS = {"p", "h1", "h2", "h3", "title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._current_tag: Optional[str] = None
        self._buffer: list[str] = []
        self.blocks: list[str] = []
        self.title = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self.TEXT_TAGS and self._skip_depth == 0:
            self._current_tag = tag
            self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag == self._current_tag:
            text = " ".join("".join(self._buffer).split())
            if tag == "title":
                self.title = text
            elif len(text) >= 40:  # skip menus, captions, button labels
                self.blocks.append(text)
            self._current_tag = None
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._current_tag and self._skip_depth == 0:
            self._buffer.append(data)


def validate_public_url(url: str) -> Optional[str]:
    """Return an error message if the URL is not a public http(s) URL."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return "Only http:// and https:// links are supported."
    hostname = parsed.hostname
    if not hostname:
        return "That link does not look like a valid URL."
    if hostname.lower() in {"localhost"} or hostname.lower().endswith(".local"):
        return "Local addresses are not allowed."
    try:
        addresses = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return "Could not find that website. Check the link and your internet."
    for entry in addresses:
        ip = ipaddress.ip_address(entry[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            return "Local or private network addresses are not allowed."
    return None


def fetch_url_text(url: str, max_text_length: int = 20000
                   ) -> tuple[Optional[dict[str, str]], Optional[str]]:
    """Download a page and extract article text. Returns (result, error)."""
    error = validate_public_url(url)
    if error:
        return None, error
    try:
        response = requests.get(
            url,
            timeout=8,
            stream=True,
            headers={"User-Agent": "Mozilla/5.0 (FakeNewsDetection/1.0)"},
        )
        response.raise_for_status()
    except requests.exceptions.Timeout:
        return None, "That website took too long to respond. Try again or paste the text."
    except requests.exceptions.RequestException:
        return None, ("Could not open that link. It may need internet, block "
                      "automated access, or be incorrect. You can paste the "
                      "article text instead.")

    content_type = response.headers.get("Content-Type", "")
    if "html" not in content_type and "text" not in content_type:
        return None, "That link is not a web page we can read."

    # Read at most 1 MB so a huge page cannot block request handling.
    chunks, total = [], 0
    for chunk in response.iter_content(chunk_size=8192):
        chunks.append(chunk)
        total += len(chunk)
        if total > 1024 * 1024:
            break
    html = b"".join(chunks).decode(response.encoding or "utf-8", errors="ignore")

    parser = ArticleTextParser()
    parser.feed(html)
    text = "\n\n".join(parser.blocks).strip()
    if len(text.split()) < 20:
        return None, ("We could not extract enough article text from that page. "
                      "Please copy the headline and a few paragraphs and paste them.")
    return {"title": parser.title, "text": text[:max_text_length]}, None
