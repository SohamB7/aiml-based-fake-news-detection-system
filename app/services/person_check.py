"""Public-figure verification: who is mentioned, from verified sources.

For a named person in the claim we show a small context card built
ONLY from source snippets: the Wikidata description / Wikipedia intro
(verbatim, trimmed) with links, plus trusted-outlet and fact-check
coverage of the person + claim from Live Web Check, and Google Fact
Check Tools results when a server-side FACTCHECK_API_KEY is set.
No biography is ever generated here: if Wikipedia/Wikidata cannot
verify the person, no card is shown. This never changes the verdict.
"""

import copy
import hashlib
import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Optional
from urllib.parse import quote

import requests

from app.services import live_check

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
FACTCHECK_API = ("https://factchecktools.googleapis.com"
                 "/v1alpha1/claims:search")
# Fixed hosts only; user text goes in query params, never in the host.
_ALLOWED_HOSTS = {"en.wikipedia.org", "www.wikidata.org",
                  "factchecktools.googleapis.com"}
TIMEOUT = (2.5, 5)  # connect, read seconds; bounded, graceful
MAX_RESPONSE_BYTES = 512 * 1024
MAX_PEOPLE = 3
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 128
DISCLAIMER = (
    "Person context is copied from Wikipedia/Wikidata and linked "
    "sources so you can check who a claim is about. It does not "
    "prove the claim true or false and never changes the verdict."
)

# Curated public figures (Indian + global): canonical name -> aliases
# as people actually type them, including common misspellings.
KNOWN_PUBLIC_FIGURES: dict[str, tuple[str, ...]] = {
    "Sachin Tendulkar": ("sachin tendulkar", "sachin tendulakar",
                         "sachin"),
    "Virat Kohli": ("virat kohli", "kohli"),
    "Rohit Sharma": ("rohit sharma",),
    "MS Dhoni": ("ms dhoni", "m s dhoni", "mahendra singh dhoni",
                 "dhoni"),
    "Kapil Dev": ("kapil dev",),
    "Neeraj Chopra": ("neeraj chopra",),
    "P. V. Sindhu": ("pv sindhu", "p v sindhu"),
    "Mary Kom": ("mary kom",),
    "Viswanathan Anand": ("viswanathan anand",),
    "Narendra Modi": ("narendra modi", "pm modi", "modi"),
    "Rahul Gandhi": ("rahul gandhi",),
    "Sonia Gandhi": ("sonia gandhi",),
    "Amit Shah": ("amit shah",),
    "Arvind Kejriwal": ("arvind kejriwal", "kejriwal"),
    "Mamata Banerjee": ("mamata banerjee",),
    "Yogi Adityanath": ("yogi adityanath",),
    "Nirmala Sitharaman": ("nirmala sitharaman",),
    "S. Jaishankar": ("s jaishankar", "jaishankar"),
    "A. P. J. Abdul Kalam": ("apj abdul kalam", "abdul kalam",
                             "dr kalam"),
    "Mahatma Gandhi": ("mahatma gandhi", "gandhiji"),
    "Jawaharlal Nehru": ("jawaharlal nehru", "nehru"),
    "Sardar Vallabhbhai Patel": ("sardar patel",
                                 "vallabhbhai patel"),
    "B. R. Ambedkar": ("br ambedkar", "babasaheb ambedkar",
                       "ambedkar"),
    "Indira Gandhi": ("indira gandhi",),
    "Atal Bihari Vajpayee": ("atal bihari vajpayee", "vajpayee"),
    "Shah Rukh Khan": ("shah rukh khan", "shahrukh khan", "srk"),
    "Salman Khan": ("salman khan",),
    "Aamir Khan": ("aamir khan",),
    "Amitabh Bachchan": ("amitabh bachchan", "big b"),
    "Akshay Kumar": ("akshay kumar",),
    "Deepika Padukone": ("deepika padukone",),
    "Priyanka Chopra": ("priyanka chopra",),
    "Alia Bhatt": ("alia bhatt",),
    "Ranveer Singh": ("ranveer singh",),
    "Rajinikanth": ("rajinikanth",),
    "A. R. Rahman": ("ar rahman", "a r rahman"),
    "Lata Mangeshkar": ("lata mangeshkar",),
    "Mukesh Ambani": ("mukesh ambani", "ambani"),
    "Gautam Adani": ("gautam adani", "adani"),
    "Ratan Tata": ("ratan tata",),
    "Sundar Pichai": ("sundar pichai",),
    "Satya Nadella": ("satya nadella",),
    "Elon Musk": ("elon musk", "musk"),
    "Donald Trump": ("donald trump", "trump"),
    "Joe Biden": ("joe biden", "biden"),
    "Kamala Harris": ("kamala harris",),
    "Barack Obama": ("barack obama", "obama"),
    "Vladimir Putin": ("vladimir putin", "putin"),
    "Xi Jinping": ("xi jinping",),
    "Rishi Sunak": ("rishi sunak",),
    "Keir Starmer": ("keir starmer",),
    "Justin Trudeau": ("justin trudeau", "trudeau"),
    "Volodymyr Zelenskyy": ("volodymyr zelenskyy", "zelensky"),
    "Benjamin Netanyahu": ("benjamin netanyahu", "netanyahu"),
    "Bill Gates": ("bill gates",),
    "Jeff Bezos": ("jeff bezos", "bezos"),
    "Mark Zuckerberg": ("mark zuckerberg", "zuckerberg"),
    "Tim Cook": ("tim cook",),
    "Cristiano Ronaldo": ("cristiano ronaldo", "ronaldo"),
    "Lionel Messi": ("lionel messi", "messi"),
    "Neymar": ("neymar",),
    "Serena Williams": ("serena williams",),
    "Novak Djokovic": ("novak djokovic", "djokovic"),
    "Roger Federer": ("roger federer", "federer"),
    "Taylor Swift": ("taylor swift",),
    "Albert Einstein": ("albert einstein", "einstein"),
    "Isaac Newton": ("isaac newton", "newton"),
    "Marie Curie": ("marie curie",),
    "Charles Darwin": ("charles darwin", "darwin"),
    "Alexander Fleming": ("alexander fleming",),
    "C. V. Raman": ("cv raman", "c v raman"),
    "Vikram Sarabhai": ("vikram sarabhai",),
    "Homi Bhabha": ("homi bhabha",),
    "Shakuntala Devi": ("shakuntala devi",),
    "Kalpana Chawla": ("kalpana chawla",),
    "Sunita Williams": ("sunita williams",),
    "Pope Francis": ("pope francis",),
    "Dalai Lama": ("dalai lama",),
    "Mother Teresa": ("mother teresa",),
    "Nelson Mandela": ("nelson mandela", "mandela"),
    "Martin Luther King Jr.": ("martin luther king",),
    "Abraham Lincoln": ("abraham lincoln", "lincoln"),
    "Winston Churchill": ("winston churchill", "churchill"),
    "Queen Elizabeth II": ("queen elizabeth",),
    "King Charles III": ("king charles",),
}

# Capitalised sequences that are usually places/orgs/titles, not people.
_NOT_A_PERSON = {
    "india", "indian", "delhi", "mumbai", "pune", "maharashtra",
    "reserve bank", "supreme court", "high court", "prime minister",
    "chief minister", "government", "ministry", "parliament",
    "world cup", "olympic", "olympics", "cricket", "bollywood",
    "new delhi", "united states", "united kingdom", "south pole",
    "mount everest", "taj mahal", "january", "february", "march",
    "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday",
    "breaking news", "live", "god", "king", "queen",
}
_NAME_RE = re.compile(
    r"\b(?:[A-Z][a-z]+(?:['-][A-Z][a-z]+)?)"
    r"(?:\s+(?:[A-Z]\.|[A-Z][a-z]+)){1,2}\b")

_cache: "OrderedDict[str, tuple[float, dict[str, Any]]]" = OrderedDict()
_cache_lock = threading.Lock()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def extract_people(text: str, limit: int = MAX_PEOPLE
                   ) -> list[dict[str, str]]:
    """Curated aliases first, then capitalised-name patterns.

    Pattern hits are only candidates: they are shown only after
    Wikidata confirms a human (P31 = Q5), so places/orgs drop out.
    """
    raw = str(text or "")
    lowered = " " + re.sub(r"[^a-z0-9]+", " ", raw.lower()) + " "
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    # Longest alias first so "sachin tendulakar" beats bare "sachin".
    aliases = sorted(
        ((alias, name) for name, group in KNOWN_PUBLIC_FIGURES.items()
         for alias in group),
        key=lambda pair: -len(pair[0]))
    for alias, name in aliases:
        if name in seen:
            continue
        if f" {alias} " in lowered:
            found.append({"name": name, "matched_text": alias,
                          "source": "curated"})
            seen.add(name)
            if len(found) >= limit:
                return found
    for match in _NAME_RE.finditer(raw):
        candidate = match.group(0).strip()
        words = candidate.lower().replace(".", "").split()
        if any(w in _NOT_A_PERSON for w in words) \
                or " ".join(words) in _NOT_A_PERSON:
            continue
        if candidate in seen:
            continue
        # Sentence-initial capitalisation is weak evidence: a pattern
        # name at the very start still needs Wikidata human proof.
        found.append({"name": candidate, "matched_text": candidate,
                      "source": "pattern"})
        seen.add(candidate)
        if len(found) >= limit:
            break
    return found


def _fetch_json(url: str, params: dict[str, Any]
                ) -> Optional[dict[str, Any]]:
    """GET one fixed API host; None on any failure. Never logs params
    (the Fact Check key travels in params and must stay server-side).
    """
    from urllib.parse import urlparse
    if urlparse(url).hostname not in _ALLOWED_HOSTS:
        return None
    headers = {
        "User-Agent": ("AIML-Fake-News-Detection/3.0 "
                       "(educational project; Wikipedia/Wikidata API)"),
        "Accept": "application/json",
    }
    try:
        response = requests.get(url, params=params, timeout=TIMEOUT,
                                stream=True, headers=headers,
                                allow_redirects=False)
        if getattr(response, "status_code", 200) != 200:
            return None
        chunks, total = [], 0
        for chunk in response.iter_content(chunk_size=8192):
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                return None
        import json
        data = json.loads(b"".join(chunks).decode("utf-8",
                                                   errors="ignore"))
        return data if isinstance(data, dict) else None
    except Exception:  # network/JSON failure must never break a check
        return None


def _trim(text: Any, limit: int = 420) -> str:
    snippet = " ".join(str(text or "").split())
    if len(snippet) <= limit:
        return snippet
    return snippet[:limit].rsplit(" ", 1)[0] + "…"


def wikidata_lookup(name: str) -> Optional[dict[str, Any]]:
    """First Wikidata entity for `name` that is a human (P31=Q5)."""
    search = _fetch_json(WIKIDATA_API, {
        "action": "wbsearchentities", "search": name,
        "language": "en", "format": "json", "limit": 3})
    if not search:
        return None
    for hit in search.get("search") or []:
        qid = hit.get("id")
        if not qid:
            continue
        entity_data = _fetch_json(WIKIDATA_API, {
            "action": "wbgetentities", "ids": qid,
            "props": "labels|descriptions|claims|sitelinks",
            "languages": "en", "format": "json"})
        entity = ((entity_data or {}).get("entities") or {}).get(qid)
        if not entity:
            continue
        p31 = entity.get("claims", {}).get("P31") or []
        is_human = any(
            (claim.get("mainsnak", {}).get("datavalue", {})
             .get("value", {}).get("id") == "Q5")
            for claim in p31 if isinstance(claim, dict))
        if not is_human:
            continue
        label = (entity.get("labels", {}).get("en", {})
                 .get("value") or hit.get("label") or name)
        description = (entity.get("descriptions", {}).get("en", {})
                       .get("value") or hit.get("description") or "")
        wiki_title = (entity.get("sitelinks", {}).get("enwiki", {})
                      .get("title"))
        return {
            "name": label,
            "description": _trim(description, 200),
            "wikidata_url": f"https://www.wikidata.org/wiki/{qid}",
            "wikipedia_title": wiki_title,
        }
    return None


def wikipedia_lookup(title: str) -> Optional[dict[str, Any]]:
    """Wikipedia intro extract (verbatim snippet) + page link."""
    data = _fetch_json(WIKIPEDIA_API, {
        "action": "query", "prop": "extracts|info", "exintro": 1,
        "explaintext": 1, "inprop": "url", "redirects": 1,
        "titles": title, "format": "json"})
    pages = ((data or {}).get("query") or {}).get("pages") or {}
    for page in pages.values():
        if not isinstance(page, dict) or "missing" in page:
            continue
        snippet = _trim(page.get("extract"))
        if not snippet:
            continue
        url = page.get("fullurl") or (
            "https://en.wikipedia.org/wiki/"
            + quote(str(page.get("title") or title).replace(" ", "_")))
        if not url.startswith("https://en.wikipedia.org/"):
            url = ("https://en.wikipedia.org/wiki/"
                   + quote(str(page.get("title") or title)
                           .replace(" ", "_")))
        return {"title": page.get("title") or title, "url": url,
                "snippet": snippet}
    return None


def google_fact_checks(query: str, api_key: Optional[str]
                       ) -> dict[str, Any]:
    """Google Fact Check Tools claims:search (optional, key-gated).

    The key is read server-side only and is never returned, logged,
    or sent to the browser. No key -> graceful not_configured.
    """
    if not api_key:
        return {"status": "not_configured", "reviews": []}
    data = _fetch_json(FACTCHECK_API, {
        "query": query, "languageCode": "en", "pageSize": 5,
        "key": api_key})
    if data is None:
        return {"status": "unavailable", "reviews": []}
    reviews = []
    for claim in data.get("claims") or []:
        for review in claim.get("claimReview") or []:
            url = str(review.get("url") or "")
            if not url.startswith(("https://", "http://")):
                continue
            reviews.append({
                "claim": _trim(claim.get("text"), 200),
                "publisher": _trim(
                    (review.get("publisher") or {}).get("name"), 80),
                "rating": _trim(review.get("textualRating"), 80),
                "title": _trim(review.get("title"), 160),
                "url": url,
            })
            if len(reviews) >= 5:
                break
        if len(reviews) >= 5:
            break
    return {"status": "ok", "reviews": reviews}


def _claim_sources(name: str, text: str) -> list[dict[str, Any]]:
    """Trusted / fact-check coverage of person + claim (live search)."""
    query = live_check.build_query(f"{name} {text}")
    if name.lower() not in query:
        query = f"{name} {query}".strip()[:140]
    try:
        results, _error = live_check.search_web(query)
    except Exception:
        return []
    return [r for r in results
            if r.get("source_type") in {"trusted", "fact_check"}][:5]


def person_context(text: str, enabled: bool = True,
                   factcheck_api_key: Optional[str] = None,
                   cache_ttl: float = CACHE_TTL_SECONDS,
                   cache_max: int = CACHE_MAX_ENTRIES
                   ) -> dict[str, Any]:
    """Verified person cards for the claim, or an honest empty state."""
    if factcheck_api_key is None:
        factcheck_api_key = os.environ.get("FACTCHECK_API_KEY", "")
    base: dict[str, Any] = {"people": [], "disclaimer": DISCLAIMER,
                            "factcheck_api": (
                                "configured" if factcheck_api_key
                                else "not_configured")}
    if not enabled:
        return {**base, "status": "skipped"}
    candidates = extract_people(text)
    if not candidates:
        return {**base, "status": "no_person"}
    cache_key = hashlib.sha256(
        " ".join(str(text).lower().split()).encode()).hexdigest()
    if cache_ttl > 0:
        with _cache_lock:
            hit = _cache.get(cache_key)
            if hit and time.monotonic() - hit[0] <= cache_ttl:
                _cache.move_to_end(cache_key)
                return copy.deepcopy(hit[1])
    people = []
    for candidate in candidates:
        wiki_entity = wikidata_lookup(candidate["name"])
        wikipedia = None
        if wiki_entity and wiki_entity.get("wikipedia_title"):
            wikipedia = wikipedia_lookup(
                wiki_entity["wikipedia_title"])
        elif candidate["source"] == "curated":
            # Curated figure whose Wikidata search missed: a real
            # Wikipedia page is still verified source material.
            wikipedia = wikipedia_lookup(candidate["name"])
        if not wiki_entity and not wikipedia:
            continue  # unverified candidate: show nothing, invent none
        name = (wiki_entity or {}).get("name") or candidate["name"]
        fact_checks = google_fact_checks(
            live_check.build_query(f"{name} {text}"),
            factcheck_api_key)
        people.append({
            "name": name,
            "matched_text": candidate["matched_text"],
            "verified": True,
            "description": (wiki_entity or {}).get("description", ""),
            "description_source": "Wikidata" if wiki_entity else "",
            "wikidata_url": (wiki_entity or {}).get("wikidata_url"),
            "wikipedia": wikipedia,
            "claim_sources": _claim_sources(name, text),
            "fact_checks": fact_checks["reviews"],
            "factcheck_status": fact_checks["status"],
        })
    payload = {**base,
               "status": "ok" if people else "unavailable",
               "people": people}
    if cache_ttl > 0 and cache_max >= 1 and people:
        with _cache_lock:
            _cache[cache_key] = (time.monotonic(),
                                 copy.deepcopy(payload))
            _cache.move_to_end(cache_key)
            while len(_cache) > cache_max:
                _cache.popitem(last=False)
    return payload
