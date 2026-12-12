"""Live web evidence: search the web for coverage of a claim."""

import base64
import copy
import re
import threading
import time
from collections import OrderedDict
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import parse_qs, urljoin, urlparse

import requests

SEARCH_URL = "https://html.duckduckgo.com/html/"
FALLBACK_SEARCH_URL = "https://www.bing.com/search"  # if DDG challenges us
MAX_RESULTS = 10
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 128
SEARCH_BUDGET_SECONDS = 12  # skip fallback past this; fetches time out too
DISCLAIMER = (
    "Web evidence only: coverage by trusted outlets supports credibility, "
    "but does not prove a story true, and absence of coverage does not "
    "prove it fake. Always read the linked sources yourself."
)
UNAVAILABLE = ("Live check unavailable: check your internet connection "
               "and try again. The model verdict above still stands.")

TRUSTED_DOMAINS = {
    "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk",
    "pti.in", "ptinews.com", "thehindu.com", "indianexpress.com",
    "ndtv.com", "timesofindia.indiatimes.com", "hindustantimes.com",
    "pib.gov.in",
}
FACT_CHECK_DOMAINS = {
    "altnews.in", "boomlive.in", "factly.in", "snopes.com",
    "politifact.com", "fullfact.org", "factcheck.org",
}

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "for",
    "with", "as", "at", "by", "from", "is", "are", "was", "were", "be",
    "been", "it", "its", "this", "that", "these", "those", "will",
    "would", "has", "have", "had", "said", "says", "after", "over",
    "under", "into", "about", "than", "then", "there", "their", "they",
    "he", "she", "we", "you", "his", "her", "our", "your", "not", "no",
}


# Explicit debunk wording only; mere fact-check presence proves nothing.
CONTRADICT_MARKERS = (
    "claim is false", "is false", "false claim", "rated false",
    "hoax", "debunked", "misleading claim", "no evidence",
    "did not happen", "not true", "pants on fire",
)

_cache: "OrderedDict[str, tuple[float, dict[str, Any]]]" = OrderedDict()
_cache_lock = threading.Lock()


def clear_cache() -> None:
    """Drop cached searches (tests / operator reset)."""
    with _cache_lock:
        _cache.clear()


def _cache_key(query: str) -> str:
    return " ".join(str(query).lower().split())


def _cache_get(query: str, ttl: float) -> Optional[dict[str, Any]]:
    if ttl <= 0:
        return None
    key = _cache_key(query)
    with _cache_lock:
        item = _cache.get(key)
        if item is None:
            return None
        stored_at, payload = item
        if time.monotonic() - stored_at > ttl:
            del _cache[key]
            return None
        _cache.move_to_end(key)
        return copy.deepcopy(payload)


def _cache_put(query: str, payload: dict[str, Any],
               ttl: float, max_entries: int) -> None:
    if ttl <= 0 or max_entries < 1 or payload.get("status") != "ok":
        return  # never cache failures: a retry may succeed
    key = _cache_key(query)
    with _cache_lock:
        _cache[key] = (time.monotonic(), copy.deepcopy(payload))
        _cache.move_to_end(key)
        while len(_cache) > max_entries:
            _cache.popitem(last=False)  # evict least recently used


def build_query(text: str, max_length: int = 110) -> str:
    """Keyword query from the claim: content words, order kept, capped."""
    words = re.findall(r"[a-z0-9]+", str(text).lower())
    seen: set[str] = set()
    keywords = []
    for word in words:
        if word in STOPWORDS or word in seen:
            continue
        if len(word) < 3 and not word.isdigit():
            continue
        seen.add(word)
        keywords.append(word)
    query = ""
    for word in keywords[:10]:
        candidate = f"{query} {word}".strip()
        if len(candidate) > max_length:
            break
        query = candidate
    return query


def classify_domain(domain: str) -> str:
    """Label a domain trusted / fact_check / other (subdomains included)."""
    domain = (domain or "").lower().strip()
    if domain.startswith("www."):
        domain = domain[4:]
    for label, domains in (("fact_check", FACT_CHECK_DOMAINS),
                           ("trusted", TRUSTED_DOMAINS)):
        if any(domain == d or domain.endswith("." + d) for d in domains):
            return label
    if domain == "gov.in" or domain.endswith(".gov.in"):
        return "trusted"  # official Indian government source
    return "other"


def _real_url(href: str) -> str:
    """Unwrap DuckDuckGo redirect links (//duckduckgo.com/l/?uddg=...)."""
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if parsed.hostname and parsed.hostname.endswith("duckduckgo.com"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        return target or ""
    if parsed.hostname and parsed.hostname.endswith("bing.com"):
        # Bing wraps targets as u=a1<base64url of the real URL>.
        encoded = parse_qs(parsed.query).get("u", [""])[0]
        if encoded.startswith("a1"):
            encoded = encoded[2:]
            encoded += "=" * (-len(encoded) % 4)
            try:
                return base64.urlsafe_b64decode(encoded).decode(
                    "utf-8", errors="ignore")
            except Exception:
                return ""
        return ""
    return href


class _ResultParser(HTMLParser):
    """Collect title/link/snippet from DuckDuckGo result blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._field: Optional[str] = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag != "a":
            return
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if "result__a" in classes:
            url = _real_url(attr.get("href") or "")
            self.results.append({"title": "", "url": url, "snippet": ""})
            self._field, self._buffer = "title", []
        elif "result__snippet" in classes and self.results:
            self._field, self._buffer = "snippet", []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._field and self.results:
            text = " ".join("".join(self._buffer).split())
            self.results[-1][self._field] = text
            self._field, self._buffer = None, []

    def handle_data(self, data: str) -> None:
        if self._field:
            self._buffer.append(data)


class _BingResultParser(HTMLParser):
    """Collect title/link/snippet from Bing li.b_algo result blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._in_result = False
        self._in_h2 = False
        self._field: Optional[str] = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "li" and "b_algo" in classes:
            self._in_result = True
            self.results.append({"title": "", "url": "", "snippet": ""})
        elif self._in_result and tag == "h2":
            self._in_h2 = True
        elif self._in_h2 and tag == "a" and not self.results[-1]["url"]:
            self.results[-1]["url"] = _real_url(attr.get("href") or "")
            self._field, self._buffer = "title", []
        elif self._in_result and tag == "p" and not self.results[-1]["snippet"]:
            self._field, self._buffer = "snippet", []

    def handle_endtag(self, tag: str) -> None:
        if tag == "li":
            self._in_result = False
        if tag == "h2":
            self._in_h2 = False
        if tag in {"a", "p"} and self._field and self.results:
            text = " ".join("".join(self._buffer).split())
            if self._field == "snippet":
                text = text.removesuffix("Read more").strip()
            if text:
                self.results[-1][self._field] = text
            self._field, self._buffer = None, []

    def handle_data(self, data: str) -> None:
        if self._field:
            self._buffer.append(data)


def parse_results(html: str, limit: int = MAX_RESULTS) -> list[dict[str, Any]]:
    """Parse search HTML into classified results (http/https links only)."""
    parser = _BingResultParser() if "b_algo" in (html or "") else _ResultParser()
    try:
        parser.feed(html or "")
    except Exception:  # malformed HTML must never break the request
        return []
    results = []
    seen_urls: set[str] = set()
    for item in parser.results:
        if item["url"] in seen_urls:
            continue
        seen_urls.add(item["url"])
        parsed = urlparse(item["url"])
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            continue
        domain = parsed.hostname.lower()
        if domain.startswith("www."):
            domain = domain[4:]
        results.append({
            "title": item["title"] or domain,
            "url": item["url"],
            "domain": domain,
            "snippet": item["snippet"],
            "source_type": classify_domain(domain),
        })
        if len(results) >= limit:
            break
    return results


_SEARCH_HOSTS = {"html.duckduckgo.com", "duckduckgo.com",
                 "www.bing.com", "bing.com"}


def _fetch_search_html(url: str, query: str) -> Optional[str]:
    """GET one fixed search host; None on any network/HTTP failure."""
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/124.0 Safari/537.36"),
        "Accept-Language": "en-IN,en;q=0.9",
    }
    try:
        for hop in range(4):
            response = requests.get(
                url,
                params={"q": query} if hop == 0 else None,
                timeout=(2.5, 5),  # connect, read: bounded, graceful
                stream=True,
                allow_redirects=False,
                headers=headers,
            )
            if getattr(response, "status_code", 200) in {301, 302, 303, 307, 308}:
                location = urljoin(url, response.headers.get("Location", ""))
                parsed = urlparse(location)
                if (parsed.scheme != "https"
                        or (parsed.hostname or "").lower()
                        not in _SEARCH_HOSTS):
                    return None
                url = location
                continue
            break
        response.raise_for_status()
    except requests.exceptions.RequestException:
        return None
    chunks, total = [], 0
    for chunk in response.iter_content(chunk_size=8192):
        chunks.append(chunk)
        total += len(chunk)
        if total > 1024 * 1024:  # 1 MB cap, same as URL fetch
            break
    return b"".join(chunks).decode(
        response.encoding or "utf-8", errors="ignore")


def search_web(query: str) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Search fixed hosts only (DuckDuckGo, Bing fallback)."""
    started = time.monotonic()
    html = _fetch_search_html(SEARCH_URL, query)
    if html:
        results = parse_results(html)
        if results:
            return results, None
        challenged = ("anomaly" in html.lower()
                      or "captcha" in html.lower())
        if not challenged:
            return [], None  # genuine no-results answer
    # DuckDuckGo challenged us or was unreachable: try the fallback,
    # unless the first attempt already ate the time budget.
    if time.monotonic() - started > SEARCH_BUDGET_SECONDS:
        return [], UNAVAILABLE
    html = _fetch_search_html(FALLBACK_SEARCH_URL, query)
    if html:
        return parse_results(html), None
    return [], UNAVAILABLE


def summarize_evidence(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts + a careful summary sentence (never a truth claim)."""
    trusted = sorted({r["domain"] for r in results
                      if r["source_type"] == "trusted"})
    fact_checks = [{"title": r["title"], "domain": r["domain"],
                    "url": r["url"]} for r in results
                   if r["source_type"] == "fact_check"]
    total = len(results)

    if fact_checks:
        signal = "fact_check_found"
        summary = (
            f"Fact-checking sites appear in the results "
            f"({', '.join(sorted({f['domain'] for f in fact_checks}))}). "
            "Open those reports to see what they concluded about this claim."
        )
        if trusted:
            summary += (f" It is also covered by trusted outlets: "
                        f"{', '.join(trusted)}.")
    elif len(trusted) >= 2:
        signal = "trusted_coverage"
        summary = (
            f"Covered by {len(trusted)} trusted outlets "
            f"({', '.join(trusted)}). Independent coverage by established "
            "outlets supports credibility, but does not prove the claim."
        )
    elif len(trusted) == 1:
        signal = "trusted_coverage"
        summary = (
            f"Covered by one trusted outlet ({trusted[0]}). Treat that as "
            "supporting evidence, not proof: compare the details yourself."
        )
    elif total:
        signal = "unknown_only"
        summary = (
            f"Found {total} matching result(s), but only on other/unknown "
            "sites: no trusted outlet or fact-checker in the top results. "
            "That does not prove the story is fake; check the sources "
            "manually before sharing."
        )
    else:
        signal = "no_coverage"
        summary = (
            "No matching coverage found in the top web results. Absence of "
            "coverage does not prove a story is fake: it may be new, "
            "local, or phrased differently."
        )
    return {
        "total_sources": total,
        "trusted_sources": trusted,
        "trusted_count": len(trusted),
        "fact_checks": fact_checks,
        "fact_check_count": len(fact_checks),
        "signal": signal,
        "summary": summary,
    }



def _contradicting(results: list[dict[str, Any]]) -> list[str]:
    """Domains whose title/snippet explicitly debunks the claim."""
    found = []
    for r in results:
        if r.get("source_type") not in {"trusted", "fact_check"}:
            continue
        haystack = f"{r.get('title', '')} {r.get('snippet', '')}".lower()
        if any(marker in haystack for marker in CONTRADICT_MARKERS):
            found.append(r["domain"])
    return sorted(set(found))


def combined_assessment(result: dict[str, Any],
                        payload: dict[str, Any]) -> dict[str, Any]:
    """Deterministic ML + live-sources assessment; ML never overridden.

    Rules: unavailable/skipped -> ML-only; explicit debunk wording in a
    trusted/fact-check result -> sources_contradict; >=1 trusted outlet
    -> sources_support (coverage supports credibility, not proof);
    fact-check present without a debunk marker -> fact_check_found
    (conclusion not inferred); otherwise no_coverage (absence proves
    nothing). Uncertainty routing is preserved in final_label.
    """
    verdict = result.get("verdict", "real")
    confidence = result.get("confidence", 0)
    uncertain = bool(result.get("uncertain"))
    ml_text = (f"ML model leans {verdict} at {confidence}%"
               + (" (uncertain: short or near-50/50 text)" if uncertain
                  else "") + ", judging writing patterns only.")
    status = payload.get("status", "unavailable")
    trusted = payload.get("trusted_sources") or []
    contradicting = _contradicting(payload.get("results") or [])

    if status != "ok":
        category, label = "unavailable", "ML-only assessment"
        agreement = "ml_only"
        why = ("Live sources were unavailable (offline or search "
               "failed), so this is labelled ML-only."
               if status == "unavailable" else
               "Live check was not run, so this is labelled ML-only.")
    elif contradicting:
        category, label = "sources_contradict", "Sources contradict the claim"
        agreement = ("inconclusive" if uncertain else
                     "aligns" if verdict == "fake" else "conflicts")
        why = (f"Trusted/fact-check result(s) from "
               f"{', '.join(contradicting)} use explicit debunk wording. "
               "Read them before sharing.")
    elif trusted:
        category, label = "sources_support", "Sources support credibility"
        agreement = ("inconclusive" if uncertain else
                     "aligns" if verdict == "real" else "conflicts")
        why = (f"Covered by trusted outlet(s): {', '.join(trusted)}. "
               "Coverage supports credibility but does not prove the "
               "claim or its details.")
        if payload.get("fact_check_count"):
            why += " A fact-check also appears; read its conclusion."
    elif payload.get("fact_check_count"):
        category, label = "fact_check_found", "Fact-check found: read it"
        agreement = "inconclusive"
        why = ("A fact-checking site covers this claim, but its "
               "conclusion is not inferred from the listing alone.")
    else:
        category, label = "no_coverage", "No trusted coverage found"
        agreement = "inconclusive"
        why = ("No trusted or fact-check coverage in the top results"
               + (" (only other/unknown sites matched)"
                  if payload.get("total_sources") else "")
               + ". Absence of coverage does not prove a story fake; "
               "it may be new, local, or phrased differently.")

    relation = {
        "aligns": "The two signals align.",
        "conflicts": ("The two signals conflict, so verify manually; "
                      "coverage alone does not override the ML verdict."),
        "inconclusive": "Together they are inconclusive; verify manually.",
        "ml_only": "No second signal is available.",
    }[agreement]
    if uncertain:
        relation += " The result stays Uncertain."
    return {
        "category": category,
        "label": label,
        "text": f"{ml_text} {why} {relation}",
        "agreement": agreement,
        "ml_verdict": verdict,
        "ml_confidence": confidence,
        "uncertain": uncertain,
        # Final label is the ML label (Uncertain preserved), never
        # flipped solely because of coverage or its absence.
        "final_verdict": verdict,
        "final_label": result.get("verdict_label")
        or ("Likely Fake" if verdict == "fake" else "Likely Real"),
        "trusted_sources": trusted,
        "contradicting_sources": contradicting,
    }


def live_check(text: str, cache_ttl: float = CACHE_TTL_SECONDS,
               cache_max: int = CACHE_MAX_ENTRIES) -> dict[str, Any]:
    """Full live-check payload for the API (status ok / unavailable)."""
    query = build_query(text)
    payload: dict[str, Any] = {
        "status": "ok",
        "query": query,
        "results": [],
        "cached": False,
        "disclaimer": DISCLAIMER,
    }
    if not query:
        payload.update(status="unavailable", error=UNAVAILABLE,
                       **summarize_evidence([]))
        return payload
    cached = _cache_get(query, cache_ttl)
    if cached is not None:
        cached["cached"] = True
        return cached
    try:
        results, error = search_web(query)
    except Exception:  # search failure must never break prediction
        results, error = [], UNAVAILABLE
    payload["results"] = results
    payload.update(summarize_evidence(results))
    if error:
        payload.update(status="unavailable", error=error)
    _cache_put(query, payload, cache_ttl, cache_max)
    return payload


def attach_live_check(result: dict[str, Any], text: str,
                      enabled: bool = True,
                      cache_ttl: float = CACHE_TTL_SECONDS,
                      cache_max: int = CACHE_MAX_ENTRIES,
                      person_enabled: Optional[bool] = None,
                      factcheck_api_key: Optional[str] = None
                      ) -> dict[str, Any]:
    """Add live_check + combined_assessment + person_context.

    Person context (verified Wikipedia/Wikidata snippets and
    person+claim sources) is evidence only; it never changes the
    verdict or the combined assessment. person_enabled defaults to
    following `enabled`; callers pass the server config explicitly.
    """
    if enabled:
        payload = live_check(text, cache_ttl=cache_ttl, cache_max=cache_max)
    else:
        payload = {
            "status": "skipped", "query": "",  # no search ran
            "results": [], "cached": False, "disclaimer": DISCLAIMER,
            "error": "Live check is disabled on this server.",
            **summarize_evidence([]),
        }
    result["live_check"] = payload
    result["combined_assessment"] = combined_assessment(result, payload)
    # Lazy import: person_check reuses this module's search.
    from app.services import person_check
    try:
        people = person_check.person_context(
            text,
            enabled=enabled if person_enabled is None
            else bool(person_enabled),
            factcheck_api_key=factcheck_api_key,
            cache_ttl=cache_ttl, cache_max=cache_max)
    except Exception:  # person lookup must never break a prediction
        people = {"status": "unavailable", "people": [],
                  "disclaimer": person_check.DISCLAIMER,
                  "factcheck_api": "not_configured"}
    result["person_context"] = people
    payload["person_context"] = people
    return result
