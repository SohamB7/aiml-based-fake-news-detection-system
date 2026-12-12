# Security Policy and Design

AIML-Based Fake News Detection System. This document describes the
security controls implemented, the authentication design, deployment
requirements, and known limitations.

## Reporting a problem

Report suspected vulnerabilities privately to the maintainers with
reproduction details. Do not test against accounts or data you do
not own.

## Protections implemented

| Threat | Control in this project |
| --- | --- |
| Password theft from database | Passwords hashed with `werkzeug.security` (scrypt). Plain text is never stored or logged. Hashing is one-way, unlike encryption. |
| Brute-force login | 5 failed attempts lock the account for 15 minutes; per-IP rate limiting on login/register/predict/feedback endpoints (HTTP 429). `X-Forwarded-For` is ignored unless `TRUSTED_PROXY_COUNT` declares the exact number of trusted proxies, so the header cannot be spoofed to reset a limit. |
| User enumeration | Generic "Invalid email or password" for unknown email, wrong password and lockout; duplicate-email registration returns a generic message; a timing-equalization hash check reduces timing differences. |
| CSRF (forged requests using your cookies) | Random per-session token required on every form and state-changing API POST, compared in constant time (`secrets.compare_digest`). |
| Session fixation / hijacking | Session is cleared and regenerated on login and logout; cookies are HttpOnly + SameSite=Lax; Secure flag on in production config; 30-minute idle timeout. |
| XSS (script injection) | Jinja autoescaping in templates; JavaScript builds DOM with `textContent`, never `innerHTML` with user text; strict Content-Security-Policy (`default-src 'self'`, no inline JS); display names are allowlisted to letters/spaces/hyphens/apostrophes/periods (max 100 chars) so markup is never stored. |
| Transport downgrade | Production config sends `Strict-Transport-Security` (HSTS, one year, includeSubDomains) so browsers force HTTPS. Not sent in local http development. |
| Cross-origin API abuse | No CORS headers are sent: the API is same-origin only, so other websites cannot read responses from a visitor's browser. |
| Clickjacking / MIME sniffing | `X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, Referrer-Policy, Permissions-Policy on every response. |
| SQL injection | Parameterized queries everywhere; user input is never concatenated into SQL. |
| SSRF via article-URL feature | Guests may submit links (5/min per IP; login 30/min), so guards are strict: only public http/https URLs on default ports (80/443); localhost and private/reserved/link-local IPs blocked after DNS resolution and re-checked on every redirect hop (max 3); embedded credentials rejected; connect/read timeouts; 1 MB response cap; fetched title/domain/date/final URL/extract shown before the verdict, and a failed fetch shows a distinct error with paste fallback, never a verdict. Residual risk: DNS is re-resolved by the HTTP client after validation (rebinding TOCTOU); pinning resolved IPs is future work. |
| SSRF / abuse via live web check | Outbound requests go only to fixed search hosts (DuckDuckGo HTML, Bing fallback); the claim text is sent as a URL-encoded search query and can never choose the destination. Login + CSRF required, per-IP rate limit (20/min), 8-second timeout, 1 MB response cap. Result links are shown only if http/https and rendered with `textContent`. |
| SSRF / key leakage via person & fact-check APIs | Wikipedia/Wikidata (no key) and optional Google Fact Check Tools calls go only to fixed hosts (`en.wikipedia.org`, `www.wikidata.org`, `factchecktools.googleapis.com`); names/claims are query parameters only. Max 3 people per check, 2.5s/5s timeouts, 512 KB cap, 10-minute cache. `FACTCHECK_API_KEY` lives only in the server environment: it is never sent to the browser, returned in responses, or logged (request params are never logged); absent key = that source skipped. Person cards copy source snippets verbatim with links — no generated biography, and unverified names show nothing. |
| Privacy of checked text | The ML prediction itself is fully local. Two optional features send data out: article-URL fetch requests that URL, and live web check sends keywords from the checked text as a search query to DuckDuckGo (Bing fallback). Neither sends your account details or password. If the text is sensitive, skip the live check. |
| Oversized / malicious uploads | Guests may upload (3/min per IP; login 20/min): 1 MB request cap, batch row cap 20 for guests / 100 for login, exact extension plus content checks per type: .txt/.csv sniffing (magic bytes, NUL/control bytes, HTML/script/shebang openers) so renamed binaries/scripts are rejected; .docx (stdlib zip+XML) requires real Word parts, rejects macros/embedded .bin/encrypted entries/DOCTYPE-ENTITY, and caps entries, total uncompressed size, document.xml size and compression ratio (zip bombs); .pdf (stdlib stream text extraction) requires %PDF magic, rejects JavaScript/OpenAction/Launch/embedded-file/encrypted markers, and caps streams, pages (100), decompressed size, extracted text (200,000 chars) and extraction time (5 seconds), with a readability gate so scanned/custom-encoded PDFs fail cleanly with paste fallback instead of a verdict on gibberish; uploads are parsed in memory, never saved or executed; per-row errors are reported with reasons; downloaded CSVs neutralise spreadsheet formula injection. |
| Data leakage between users (IDOR) | Every check belongs to a user (`user_id`); history, stats, feedback, reports and live-check attachment are scoped to the logged-in user, and another user's id returns the same 404 as a nonexistent one. Ownership always comes from the session/token, never a `user_id` field in the request. |
| JWT forgery | HS256 pinned (allowlist of one; `none`/other algorithms rejected), signature verified in constant time before any claim is trusted, `iss`/`aud`/`exp`/`iat`/`nbf`/`sub` strictly typed and bounded, 24-hour maximum lifetime, no role claim (admin is read from the database row, never the token). Production refuses a short/placeholder/low-entropy `SECRET_KEY`. |
| Mass assignment / privilege escalation | Registration, token issue, change-password and prediction read an allowlist of fields only; `role`/`is_admin`/`id`/`user_id` in a crafted request are ignored. `users.is_admin` defaults to false and is set only by the server-side `ADMIN_EMAILS` seed or the operator CLI (see Admin role). There is no payment, coupon, OTP or password-reset surface. |
| Numeric / type abuse | Check ids must be positive bounded integers (bool/float/negative/huge/injection strings rejected, never truncated or overflowed); non-object JSON and wrong-typed fields return clean 4xx; numeric config values are bounded so a negative/huge setting cannot disable a limit. |
| Prompt injection | There is no LLM in the prediction path: news text is data for the TF-IDF model only, and the live-check query is reduced to at most 10 plain `[a-z0-9]` keywords sent URL-encoded to fixed search hosts. |
| Information disclosure | Generic error pages/JSON, no stack traces to users, debug off by default, secrets only from environment variables (`.env.example` contains no real values). |
| Vulnerable dependencies | `pip-audit` step in GitHub Actions CI; minimum-version requirements so security fixes are picked up. |
| Web cache poisoning | Pages and API responses send `Cache-Control: private, no-store` (with `Vary: Cookie, Authorization`), so a CDN cannot store or replay a session, CSRF token, verdict or host-derived canonical URL for another visitor. Only `/static/` assets are `public, max-age=3600`. Production must set `SITE_URL` to the canonical https origin. |
| Supabase Data API exposure | On Supabase/Postgres, run `supabase-rls.sql` in the SQL Editor after first start and before real user data: RLS enabled on `users`/`checks` with no public policies, grants revoked from `anon`/`authenticated`, public views set to `security_invoker`. The app connects server-side only. |
| No audit trail | Security events (register, login success/failure, lockout, logout, password change) logged to `logs/security.log` — never passwords or tokens. |

## Authentication design

- Register with name, email and password (minimum 8 characters,
  letters + numbers). Email is unique and stored lowercased.
- Login creates a fresh server-side session cookie; history, stats,
  feedback and report download require login.
  `GET /api/v1/health` and the landing page are public. Guests may
  check text (10/min), article links (5/min) and .txt/.csv files
  (3/min, batch max 20 rows): CSRF-protected, nothing saved, and an
  invalid Bearer token is rejected (401) rather than downgraded to
  guest.
- Change-password page verifies the current password first.
- Email password reset is not implemented; no mail service is
  configured. An operator with database access can reset a password
  by updating the user's `password_hash` with a new
  `werkzeug.security.generate_password_hash(...)` value after
  verifying the user's identity through a trusted channel.

## Admin role

- `users.is_admin` defaults to false (existing databases are migrated
  on startup). The four team members are the intended admins, but no
  admin email or password is hardcoded anywhere.
- Grant admin in one of two server-side ways: set `ADMIN_EMAILS` in
  the server environment to a comma-separated list of the members'
  account emails (promotion happens on their next register/login), or
  run `FLASK_APP=run.py flask promote-admin <email>` /
  `py manage_admin.py promote <email>` for an existing account.
  `demote-admin` / `manage_admin.py demote` removes it; removing an
  email from `ADMIN_EMAILS` alone does not demote.
- `require_admin` runs server-side on `/admin` and
  `/api/v1/admin/users|stats|feedback`: guests get a login redirect
  (page) or 401 (API), logged-in non-admins get 403, admins get the
  panel. The Admin nav link is shown only to admins, but hiding it is
  not the control. Authorization reads `is_admin` from the database
  on every request, never from the session or a token claim, and
  admin responses never include password hashes.

## Deployment checklist

1. Serve over **HTTPS** behind a reverse proxy (nginx/Caddy) and set
   `FLASK_ENV=production` so session cookies get the Secure flag.
2. Set a long random `SECRET_KEY` in the environment; never commit `.env`.
3. Run with a production WSGI server (gunicorn on Linux, exact pin
   `gunicorn==23.0.0` in the Dockerfile; waitress on Windows), not
   the Flask development server. Set `TRUSTED_PROXY_COUNT` to the
   exact proxy count (Render alone `1`, Cloudflare + Render `2`).
4. Back up `instance/history.db`; restrict file permissions on the
   database, `logs/` and `.env`.
5. Keep dependencies updated; watch the CI `pip-audit` step.
6. Add email verification/reset and multi-factor authentication
   before real public use.

## Limitations

- No system is attack-proof. These controls raise the cost of common
  attacks (OWASP-style basics); they are not a professional security audit.
- Local runs use `http://127.0.0.1` (localhost), so traffic
  is unencrypted on the same machine. That is acceptable only for
  local development, never for a public deployment.
- Rate limiting is in-memory and per-process; a multi-server
  deployment would need a shared limiter (e.g. Redis or the proxy).
- The ML model judges writing patterns, not facts, and can be fooled
  by well-written fake news. Security controls do not change that.
