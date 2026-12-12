"""Article extraction from a URL (stdlib html.parser; private IPs blocked."""

import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urljoin, urlparse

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
        self.published = ""
        self.og_title = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "meta":
            data = {k.lower(): (v or "") for k, v in attrs if k}
            key = (data.get("property") or data.get("name") or "").lower()
            if key in {"article:published_time", "datepublished",
                       "publishdate", "pubdate"} and not self.published:
                self.published = data.get("content", "").strip()
            elif key == "og:title" and not self.og_title:
                self.og_title = data.get("content", "").strip()
        elif tag == "time" and not self.published:
            data = {k.lower(): (v or "") for k, v in attrs if k}
            if data.get("datetime"):
                self.published = data["datetime"].strip()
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
    if not isinstance(url, str) or len(url) > 2048:
        return "That link does not look like a valid URL."
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return "Only http:// and https:// links are supported."
    if parsed.username or parsed.password:
        # Embedded credentials would be saved in history/reports.
        return "Links with embedded usernames or passwords are not supported."
    try:
        port = parsed.port
    except ValueError:
        return "That link does not look like a valid URL."
    # Default ports only: a news link never needs :22/:8080/etc., and
    # blocking them stops port-probing of public hosts via this fetch
    # (matters more now that guests may submit links).
    if port is not None and port != (443 if parsed.scheme == "https"
                                     else 80):
        return "Links with non-standard ports are not supported."
    hostname = parsed.hostname
    if not hostname:
        return "That link does not look like a valid URL."
    host = hostname.lower().rstrip(".")
    if host in {"localhost"} or host.endswith(".local"):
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
    # Redirects are followed manually (max 3) and every hop is
    response = None
    try:
        for _hop in range(4):
            error = validate_public_url(url)
            if error:
                return None, error
            response = requests.get(
                url,
                timeout=(3.05, 8),  # connect, read
                stream=True,
                allow_redirects=False,
                headers={"User-Agent": "Mozilla/5.0 (FakeNewsDetection/1.0)"},
            )
            if getattr(response, "status_code", 200) in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location", "")
                if not location:
                    break
                url = urljoin(url, location)
                continue
            break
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
    # Published date is display-only: keep an ISO-like prefix, drop
    # anything else a page tries to put in the meta tag.
    published = ""
    match = re.match(r"(\d{4}-\d{2}-\d{2})", parser.published or "")
    if match:
        published = match.group(1)
    final_url = url  # after any validated redirects
    return {
        "title": parser.title or parser.og_title,
        "text": text[:max_text_length],
        "final_url": final_url,
        "domain": (urlparse(final_url).hostname or "").lower(),
        "published_date": published,
        "extract": " ".join(text.split())[:320],
    }, None
