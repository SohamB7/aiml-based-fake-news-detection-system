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
| Brute-force login | 5 failed attempts lock the account for 15 minutes; per-IP rate limiting on login/register/predict endpoints (HTTP 429). |
| User enumeration | Generic "Invalid email or password" for unknown email, wrong password and lockout; duplicate-email registration returns a generic message; a timing-equalization hash check reduces timing differences. |
| CSRF (forged requests using your cookies) | Random per-session token required on every form and state-changing API POST, compared in constant time (`secrets.compare_digest`). |
| Session fixation / hijacking | Session is cleared and regenerated on login and logout; cookies are HttpOnly + SameSite=Lax; Secure flag on in production config; 30-minute idle timeout. |
| XSS (script injection) | Jinja autoescaping in templates; JavaScript builds DOM with `textContent`, never `innerHTML` with user text; strict Content-Security-Policy (`default-src 'self'`, no inline JS). |
| Clickjacking / MIME sniffing | `X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, Referrer-Policy, Permissions-Policy on every response. |
| SQL injection | Parameterized queries everywhere; user input is never concatenated into SQL. |
| SSRF via article-URL feature | Only public http/https URLs; localhost and private/reserved IPs blocked after DNS resolution; 8-second timeout; 1 MB response cap. |
| SSRF / abuse via live web check | Outbound requests go only to fixed search hosts (DuckDuckGo HTML, Bing fallback); the claim text is sent as a URL-encoded search query and can never choose the destination. Login + CSRF required, per-IP rate limit (20/min), 8-second timeout, 1 MB response cap. Result links are shown only if http/https and rendered with `textContent`. |
| Privacy of checked text | The ML prediction itself is fully local. Two optional features send data out: article-URL fetch requests that URL, and live web check sends keywords from the checked text as a search query to DuckDuckGo (Bing fallback). Neither sends your account details or password. If the text is sensitive, skip the live check. |
| Oversized / malicious uploads | 1 MB request cap, batch row cap (100), extension + UTF-8 validation, per-row errors instead of crashes. |
| Data leakage between users | Every check belongs to a user (`user_id`); history, stats, feedback and reports are filtered by the logged-in user. |
| Information disclosure | Generic error pages/JSON, no stack traces to users, debug off by default, secrets only from environment variables (`.env.example` contains no real values). |
| Vulnerable dependencies | `pip-audit` step in GitHub Actions CI; minimum-version requirements so security fixes are picked up. |
| No audit trail | Security events (register, login success/failure, lockout, logout, password change) logged to `logs/security.log` — never passwords or tokens. |

## Authentication design

- Register with name, email and password (minimum 8 characters,
  letters + numbers). Email is unique and stored lowercased.
- Login creates a fresh server-side session cookie; the analyzer,
  history, stats, feedback, batch analysis, live web check and
  report download all require login. `GET /api/v1/health` and the landing page are public.
- Change-password page verifies the current password first.
- Email password reset is not implemented; no mail service is
  configured. An operator with database access can reset a password
  by updating the user's `password_hash` with a new
  `werkzeug.security.generate_password_hash(...)` value after
  verifying the user's identity through a trusted channel.

## Deployment checklist

1. Serve over **HTTPS** behind a reverse proxy (nginx/Caddy) and set
   `FLASK_ENV=production` so session cookies get the Secure flag.
2. Set a long random `SECRET_KEY` in the environment; never commit `.env`.
3. Run with a production WSGI server (gunicorn on Linux, waitress on
   Windows), not the Flask development server.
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
