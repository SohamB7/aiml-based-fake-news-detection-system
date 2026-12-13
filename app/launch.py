"""Launch-stack helpers: SEO URLs, optional Umami, optional Sentry.

Everything here is opt-in via environment variables and degrades to
"feature off" when unset or malformed -- the app must run identically
with none of them configured (see DEPLOYMENT.md, "Launch stack").
"""

import json
import re
from typing import Any, Optional
from urllib.parse import urlparse

from markupsafe import Markup

# Public, indexable pages: path -> (title, description). Auth/admin
# pages are deliberately absent; they get a noindex robots meta and
# are excluded from the sitemap instead.
PUBLIC_PAGES = {
    "/": (
        "AIML-Based Fake News Detection System",
        "Check a news story by text, link or file and see whether "
        "it looks real or fake, with confidence and live sources.",
    ),
    "/about": (
        "About - AIML-Based Fake News Detection",
        "About the AIML-Based Fake News Detection System: objective, "
        "problem, methodology, datasets, modules, tech stack, "
        "evaluation, limitations and team.",
    ),
    "/privacy": (
        "Privacy Policy - AIML-Based Fake News Detection",
        "Privacy Policy for the AIML-Based Fake News Detection "
        "System: what data is stored and how it is used.",
    ),
    "/terms": (
        "Terms of Use - AIML-Based Fake News Detection",
        "Terms of Use for the AIML-Based Fake News Detection "
        "System: results are a signal, not a fact-check.",
    ),
}

_DEFAULT_TITLE, _DEFAULT_DESCRIPTION = PUBLIC_PAGES["/"]
_UMAMI_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
DEFAULT_UMAMI_SCRIPT_URL = "https://cloud.umami.is/script.js"


def site_base(config: Any, request: Any) -> str:
    """Canonical origin (no trailing slash) for absolute URLs.

    SITE_URL wins when it is a valid http(s) origin, so canonical /
    sitemap URLs stay stable behind proxies and custom domains.
    Otherwise fall back to the request's own host (local dev).
    """
    configured = str(config.get("SITE_URL") or "").strip().rstrip("/")
    if configured:
        parsed = urlparse(configured)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return str(request.url_root).rstrip("/")


def umami_settings(config: Any) -> Optional[dict[str, str]]:
    """Validated Umami settings, or None when analytics is off.

    Both the template script tag and the CSP allowance come from this
    one function, so they can never disagree: an unset/malformed
    website id or a non-https script URL disables analytics entirely
    rather than emitting a broken tag or widening the CSP.
    """
    website_id = str(config.get("UMAMI_WEBSITE_ID") or "").strip()
    if not _UMAMI_ID_RE.match(website_id):
        return None
    script_url = str(
        config.get("UMAMI_SCRIPT_URL") or DEFAULT_UMAMI_SCRIPT_URL
    ).strip()
    parsed = urlparse(script_url)
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return {
        "website_id": website_id,
        "script_url": script_url,
        "origin": f"https://{parsed.netloc}",
    }


def seo_context(config: Any, request: Any) -> dict[str, Any]:
    """Template globals for templates/_seo_head.html."""
    path = request.path or "/"
    title, description = PUBLIC_PAGES.get(
        path, (_DEFAULT_TITLE, _DEFAULT_DESCRIPTION))
    base = site_base(config, request)
    json_ld = ""
    if path in PUBLIC_PAGES:
        json_ld = Markup(json.dumps({
            "@context": "https://schema.org",
            "@type": "WebApplication",
            "name": "AIML-Based Fake News Detection System",
            "url": base + "/",
            "description": _DEFAULT_DESCRIPTION,
            "applicationCategory": "UtilitiesApplication",
            "operatingSystem": "Web",
            "inLanguage": "en",
            "image": base + "/static/og-image.png",
            "offers": {"@type": "Offer", "price": "0",
                       "priceCurrency": "INR"},
        }).replace("</", "<\\/"))
    return {
        "seo_canonical_url": base + path,
        "seo_title": title,
        "seo_description": description,
        "seo_noindex": path not in PUBLIC_PAGES,
        "seo_json_ld": json_ld,
        "seo_og_image_url": base + "/static/og-image.png",
        "google_site_verification": str(
            config.get("GOOGLE_SITE_VERIFICATION") or "").strip(),
        "umami": umami_settings(config),
    }


def init_sentry(app: Any) -> bool:
    """Initialise Sentry server-side iff SENTRY_DSN is set.

    sentry-sdk is an optional dependency (requirements-optional.txt):
    a DSN without the SDK logs a warning and the app runs normally.
    The DSN itself is never logged. Returns True when initialised.
    """
    dsn = str(app.config.get("SENTRY_DSN") or "").strip()
    if not dsn:
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
    except ImportError:
        app.logger.warning(
            "SENTRY_DSN is set but sentry-sdk is not installed; "
            "error reporting is disabled. Install "
            "requirements-optional.txt to enable it.")
        return False
    sentry_sdk.init(
        dsn=dsn,
        integrations=[FlaskIntegration()],
        environment=str(
            app.config.get("SENTRY_ENVIRONMENT") or "production"),
        # Never attach request bodies, cookies or user data by default.
        send_default_pii=False,
        traces_sample_rate=0.0,
    )
    return True
