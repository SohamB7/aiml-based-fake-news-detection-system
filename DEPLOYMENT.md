# Deployment

The app is a single Flask service: it serves the pages, the static
files and the JSON API from one process, and loads the trained model
from `model/` at startup. One service is the recommended shape —
there is no separate frontend build to deploy.

## Environment variables

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `SECRET_KEY` | **Yes, in production** | ephemeral in dev | Signs session cookies and JWT API tokens. Random, 32+ characters. |
| `FLASK_ENV` | Production only | `development` | Set to `production` for Secure cookies and the SECRET_KEY check. |
| `DATABASE_URL` | No | unset (SQLite) | `postgres://…` / `postgresql://…` URL. When set, accounts and history live in PostgreSQL instead of `instance/history.db`. Needs `requirements-optional.txt`. |
| `DATABASE_PATH` | No | `instance/history.db` | SQLite file location (ignored when `DATABASE_URL` is set). |
| `JWT_EXPIRY_SECONDS` | No | `3600` | Lifetime of API Bearer tokens. |
| `ADMIN_EMAILS` | No | unset (no admins) | Comma-separated account emails promoted to admin on register/login. Server environment only; never commit real values. Alternatively promote an existing account with `FLASK_APP=run.py flask promote-admin <email>` or `py manage_admin.py promote <email>` (`demote` removes it). |
| `REMEMBER_ME_LIFETIME_SECONDS` | No | `604800` (7 days) | How long a "remember me" login stays signed in. |
| `MAX_TEXT_LENGTH` | No | `20000` | Longest news text accepted, in characters. |
| `MAX_BATCH_ROWS` | No | `100` | Most items accepted in one batch check. |
| `FLASK_HOST` / `FLASK_PORT` (or `PORT`) | No | `127.0.0.1` / `5000` | Bind address for `py run.py`. Hosts usually inject `PORT`. |
| `FLASK_DEBUG` | No | `0` | Development auto-reload. Never enable in production. |
| `TRUSTED_PROXY_COUNT` | No | `0` | Trusted reverse proxies in front of the app whose `X-Forwarded-For` may be used for rate limiting. `0` ignores the header (spoof-proof); set to the exact proxy count: `1` on Render alone, `2` with Cloudflare proxying in front of Render, never higher than the real count. |
| `LIVE_CHECK_AUTO` | No | `1` | Automatic live web check on text/link/file checks. `0` = ML-only assessment. |
| `PERSON_CHECK_AUTO` | No | `1` | Public-figure context card (Wikipedia/Wikidata). Needs `LIVE_CHECK_AUTO`. `0` disables it. |
| `FACTCHECK_API_KEY` | No | unset | Optional Google Fact Check Tools API key. Server environment only: never sent to the browser, logged, or included in responses. Unset = that source is skipped gracefully; everything else still works. |
| `SITE_URL` | No | unset (request host) | Canonical origin for SEO canonical/OG URLs, `robots.txt` and `sitemap.xml`, e.g. `https://example.com` (no trailing slash). Required in production: set it to the canonical https origin so canonical/OG URLs never come from a request Host header. |
| `UMAMI_WEBSITE_ID` | No | unset (analytics off) | Umami analytics website id. The script tag and its CSP allowance appear only when set. |
| `UMAMI_SCRIPT_URL` | No | `https://cloud.umami.is/script.js` | Umami script URL; change only for self-hosted Umami. Must be https or analytics stays off. |
| `SENTRY_DSN` | No | unset (off) | Sentry error reporting, server-side only; needs `sentry-sdk` from `requirements-optional.txt`. DSN set without the SDK = warning logged, app unaffected. |
| `SENTRY_ENVIRONMENT` | No | `production` | Environment label sent to Sentry. |
| `GOOGLE_SITE_VERIFICATION` | No | unset | Search Console URL-prefix verification token, emitted as a meta tag when set. DNS TXT verification needs no variable. |
| `RESEND_API_KEY` / `EMAIL_FROM` | No | unset | Reserved for a future password-reset email flow. **Not wired up yet: setting them today sends nothing.** |

Generate a `SECRET_KEY` with:

```
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep it stable across restarts and instances: changing it logs
everyone out and invalidates issued API tokens.

## External verification APIs

All optional and server-side; the model verdict never depends on
them. Fixed hosts only — claim text travels as URL-encoded query
parameters and can never choose the destination.

| Source | Key | Used for | Limits in this app |
| --- | --- | --- | --- |
| DuckDuckGo HTML search (Bing fallback) | none | Live Web Check; person + claim trusted/fact-check coverage | 1 search per check (+1 per verified person, max 3 people); 2.5s connect / 5s read timeout; 1 MB cap; results cached 10 min (max 128 entries) |
| Wikidata API (`wbsearchentities`, `wbgetentities`) | none | Confirm a named person is a human (P31 = Q5); description snippet | Max 3 people per check, sequential; same timeouts; 512 KB cap; person cards cached 10 min |
| Wikipedia API (`prop=extracts`) | none | Intro snippet + page link, copied verbatim (trimmed) | Same as Wikidata |
| Google Fact Check Tools (`claims:search`) | `FACTCHECK_API_KEY` (optional) | Published fact-check reviews (publisher, rating, link) | 1 call per verified person, page size 5; same timeouts; key server-side only |

Fallbacks: offline, timeout, HTTP error, malformed JSON, an
unverified name, or a missing `FACTCHECK_API_KEY` all degrade to
"no card / ML-only assessment" with the verdict unchanged — never an
exception and never an invented biography. Respect each provider's
terms and rate limits; the caps above keep usage at human scale.
Tests mock every external call (`tests/test_person_check.py`,
`tests/test_auto_live_check.py`); no network or key is needed.

## Health check

`GET /api/v1/health` is public and returns JSON with `status`,
`model_ready`, `version` and the model's test accuracy. Point your
host's health check at it; a `200` with `"status": "ok"` means the
process is up **and** the model loaded.

## Docker

```
docker build -t fake-news-detection .
docker run -p 5000:5000 -e SECRET_KEY=<a-long-random-value> fake-news-detection
```

The image runs gunicorn as a non-root user with
`FLASK_ENV=production` and a built-in `HEALTHCHECK` against
`/api/v1/health`. For PostgreSQL, install the optional driver in
your image (or extend the Dockerfile) and pass `DATABASE_URL`:

```
docker run -p 5000:5000 \
  -e SECRET_KEY=<a-long-random-value> \
  -e DATABASE_URL=postgresql://user:password@host:5432/dbname \
  fake-news-detection
```

Without `DATABASE_URL`, the SQLite file lives inside the container:
mount a volume at `/app/instance` if history must survive restarts.

## Render

`render.yaml` in the project root defines one web service built
from the Dockerfile, with `healthCheckPath: /api/v1/health` and a
generated `SECRET_KEY`. Create the service from the repository
(Blueprint or "New Web Service" → Docker) and it deploys as-is.

**Ephemeral filesystem warning:** Render's disk is wiped on every
deploy/restart, so the default SQLite database — accounts, history,
feedback — would be lost. For anything beyond a demo:

1. Add a Render PostgreSQL database (or any hosted Postgres).
2. Set `DATABASE_URL` on the web service to its connection string.
3. The Docker image already installs `requirements-optional.txt`,
   so the `psycopg` Postgres driver is present. Only set
   `DATABASE_URL`; no extra install step is needed.

The model artifacts in `model/` ship inside the image/repository,
so they persist across deploys; only runtime data needs the
database. Retraining produces new artifacts — commit/deploy them
like code, never write them at runtime.

## Vercel

Not recommended as a single deployment: Vercel's Python functions
are stateless and short-lived, the model files are large, and
SQLite/history would not persist. Splitting a static frontend onto
Vercel while the Flask API runs elsewhere is possible but adds CORS
and cookie complexity for no benefit here — the Flask service
already serves the frontend. Prefer one container service
(Render, Fly.io, a VPS, …) as above.

## Model artifact handling

- `model/model.joblib`, `model/tfidf_vectorizer.joblib` and
  `model/metrics.json` are read once at startup; a restart picks up
  new artifacts.
- Deploy artifacts with the code (image or repository) so the
  running model always matches the metrics the UI displays.
- If artifacts are missing or fail to load, the app still starts,
  `/api/v1/health` reports `"model_ready": false`, and prediction
  endpoints return a clear 503 instead of crashing.

## Launch stack

The relevant parts of a typical free launch stack, mapped to this
project. Everything optional is off until its environment variable
is set; the app runs identically with none of them configured.

| Piece | Decision here |
| --- | --- |
| GitHub | Yes: code + model artifacts in the repo; the host deploys from it. Never commit `.env` or real secrets. |
| Backend host | Render ( `render.yaml` included) or Railway: one Docker web service running gunicorn, health check `/api/v1/health`, `FLASK_ENV=production`, generated/stable `SECRET_KEY`, `TRUSTED_PROXY_COUNT=1` behind the platform proxy. Vercel/Netlify are not used for the backend (see Vercel section above); there is no separate frontend to host. |
| Database | Supabase Postgres (free tier) via `DATABASE_URL`, with `psycopg` from `requirements-optional.txt` installed in the image. Use the connection string from Supabase project settings; keep it server-side only. SQLite stays the zero-config local default. |
| MongoDB Atlas | Not used. Accounts, history, feedback and admin data are relational (users own history rows, feedback joins to checks, uniqueness on email) and the app already speaks SQL to SQLite/Postgres. Mongo would mean a second data layer for no benefit. |
| Domain + DNS | Cloudflare registrar/DNS in front of the host: add the custom domain on Render/Railway first, then create the CNAME record Cloudflare-side pointing at the target the host gives you. Keep Cloudflare SSL mode "Full (strict)" once the host certificate is issued, and remember the extra proxy hop when setting `TRUSTED_PROXY_COUNT`. Set `SITE_URL=https://your-domain` after DNS resolves. A domain is the one part that is not free. |
| Analytics | Umami (cloud free tier or self-hosted), optional: set `UMAMI_WEBSITE_ID` (and `UMAMI_SCRIPT_URL` only if self-hosting). The script tag renders only when the id is set, and the CSP then allows exactly that one origin for `script-src`/`connect-src`; unset, no analytics code or third-party origin appears anywhere. No cookies, so no consent banner is added. |
| Error tracking | Sentry, optional and server-side only: set `SENTRY_DSN` and install `sentry-sdk` from `requirements-optional.txt`. Without the SDK the app logs a warning and runs normally; `send_default_pii=False`, no tracing. |
| Email | Resend is the planned provider for a future password-reset flow. `RESEND_API_KEY` / `EMAIL_FROM` are documented in `.env.example` but **nothing sends email yet** — there is no fake send. When built: key server-side only, verify the sending domain in Resend (SPF/DKIM records in Cloudflare DNS), use a domain address (e.g. `no-reply@your-domain`), never a personal inbox. Domain email (receiving mail at the domain) is separate: Cloudflare Email Routing can forward `hello@your-domain` to a personal inbox for free. |
| Payments | Not needed: there is no paid product, so no Paddle/Stripe checkout, webhooks or tax handling. Revisit only if a paid tier ever exists. |
| Forms | In-app (check, feedback, auth) with CSRF + rate limits; no Tally/external form service needed. |
| Next.js / Prisma / Google login | Not adopted. Flask stays: the model loads in-process, templates already serve the whole UI, and session + JWT auth already exist. Next.js would split frontend/backend and add CORS/cookie complexity; Prisma is a Node ORM and does not apply to a Python/SQLite-Postgres app; Google OAuth login adds a provider dependency and account-linking edge cases the current email/password auth does not need. Cursor is an editor choice, not a runtime component. |

Free-tier honesty: Render free services sleep when idle (first hit
after sleep is slow) and Supabase free projects pause after
inactivity. That is fine for a demo/college launch; a paid instance
is the fix if cold starts matter, not a rewrite.

### SEO and Google indexing

- `/robots.txt` allows the public pages, disallows `/admin`,
  `/api/` and `/change-password`, and points at the sitemap.
- `/sitemap.xml` lists only `/`, `/about`, `/privacy`, `/terms`,
  built from `SITE_URL` when set.
- Every page head carries canonical, Open Graph and Twitter card
  tags (`templates/_seo_head.html`); public pages also carry honest
  WebApplication JSON-LD structured data. Auth/admin/404 pages get
  `noindex, nofollow`. OG tags are what WhatsApp/social previews
  render; the home and about footers carry a WhatsApp share link
  (`templates/_share.html`, plain link, no script). Set `SITE_URL`
  to the final public origin so canonical, sitemap and preview-image
  URLs are absolute and stable; a custom domain ranks and shares
  better than a free subdomain. No code can guarantee first place
  on Google: ranking depends on indexing, relevance, links and
  competition.
- Search Console: add the property, verify either by DNS TXT
  record in Cloudflare (Domain property, recommended) or by the
  HTML-tag method with the token in `GOOGLE_SITE_VERIFICATION`
  (URL-prefix property), then submit
  `https://your-domain/sitemap.xml` under Sitemaps and use URL
  Inspection on `/` to request indexing, then test the shared link
  preview in WhatsApp. Indexing and ranking are Google's decision
  and timeline, not something the code can force.

### Backups

- Postgres (Supabase): take a logical backup before risky changes
  and on a schedule once real users exist, e.g.
  `pg_dump "$DATABASE_URL" -Fc -f backup-$(date +%F).dump`
  (restore: `pg_restore -d "$DATABASE_URL" backup-YYYY-MM-DD.dump`).
  Keep dumps out of the git repo; they contain user emails and
  history. Check what point-in-time recovery your Supabase plan
  includes rather than assuming it.
- SQLite (local/demo): copy `instance/history.db` while the app is
  stopped, or use `sqlite3 instance/history.db ".backup file.db"`.

## Pre-launch checklist (GO / NO-GO)

Verify each item on the deployed HTTPS URL, not only locally:

- [ ] Mobile: home, about, login, register usable at ~360px width,
      no horizontal scroll, tap targets reachable.
- [ ] Every link: nav, footer, privacy/terms, share link, and the
      404 page links all resolve; no placeholder hrefs.
- [ ] Forms: guest check, login, register, change password,
      feedback submit and show success/error states.
- [ ] Speed: first load under ~3s on a normal connection. Static
      assets are small (one CSS, two JS files, an SVG favicon; no
      raster images to compress); the host/Cloudflare provides
      gzip/brotli. Expect a slow first hit on a sleeping free tier.
- [ ] HTTPS: custom domain serves a valid certificate, http
      redirects to https, `FLASK_ENV=production` (Secure cookies +
      HSTS on), `SITE_URL` matches the https domain.
- [ ] Browsers: check Chrome and Safari (WebKit) at least once;
      Safari is the usual source of date/input quirks.
- [ ] Typos: read every public page once out loud; check titles
      and meta descriptions.
- [ ] Sharing: WhatsApp share link opens with the canonical URL
      and the preview shows the OG title/description.
- [ ] Domain email: forwarding/sending addresses decided (see
      Email above); no personal address exposed on the site.
- [ ] Analytics: Umami either intentionally on (id set, page views
      arriving) or intentionally off (no script in page source).
- [ ] Indexing: `robots.txt` and `sitemap.xml` reachable on the
      domain, Search Console verified, sitemap submitted.
- [ ] Backups: one `pg_dump` taken and restore path understood
      before real users register.
- [ ] Payments: n/a, no paid product.

## Supabase row level security (required before real user data)

The app connects to Postgres server-side with `DATABASE_URL` and
enforces per-user access in code. Browser clients must never reach
the `users` or `checks` tables through Supabase's Data API
(PostgREST) with the public anon key or an authenticated role.

Exact steps (operator does this in Supabase; nothing here connects
to production for you):

1. Deploy/start the app once against the Supabase database so the
   `users` and `checks` tables are created.
2. In the Supabase dashboard open **SQL Editor**, paste the whole
   contents of `supabase-rls.sql` from the project root, and run it.
   It is idempotent, so re-running it is safe.
3. Confirm the verification queries at the end of the script show
   `rowsecurity = true` for both tables and no policies for
   `anon`/`authenticated`.
4. In **Table Editor**, confirm both tables show RLS enabled. Do
   not add permissive policies, and do not expose the service-role
   key or `DATABASE_URL` to the browser.

The script enables RLS with no public policies, revokes table and
sequence grants from `anon`/`authenticated`, sets
`security_invoker = true` on any public-schema view (PostgreSQL
15+), and revokes default Data API grants for future tables. The
app's own server-side connection keeps working.

## Free deployment, step by step (Render + Supabase, Rs 0)

1. Push this project to a GitHub repository (never commit `.env`).
2. Create a free Supabase project. Copy the Session pooler Postgres connection string from Project Settings, Database. Add `?sslmode=require` if not present.
3. On Render: New, Web Service, connect the GitHub repository, choose Docker runtime (the included `Dockerfile` and `render.yaml` are used). Free plan.
4. Environment variables on Render: `FLASK_ENV=production`, `SECRET_KEY` (long random, generate value), `DATABASE_URL` (Supabase string, server-side only), `TRUSTED_PROXY_COUNT=1`, optional `ADMIN_EMAILS` (team member emails), optional `FACTCHECK_API_KEY`, `UMAMI_WEBSITE_ID`, `SENTRY_DSN`.
5. `psycopg` for Postgres is already installed in the Docker image from `requirements-optional.txt`; no extra step. SQLite-only deploy remains a throwaway demo option (accounts/history are lost on restart on Render free).
6. Health check path: `/api/v1/health`. Start command is in the Dockerfile: `gunicorn run:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 60`. For a non-Docker Python service use Build `pip install -r requirements.txt "gunicorn==23.0.0"` (exact pin, same as the Dockerfile) and that start command.
7. Deploy. Open the `onrender.com` URL on desktop and on your phone browser. First hit after idle sleep takes about a minute on free tier. Then run `supabase-rls.sql` in the Supabase SQL Editor (see the RLS section above) before any real user registers.
8. Optional custom domain via Cloudflare DNS (domain registration is the only paid part), then set `SITE_URL=https://your-domain` (required in production so canonical/OG URLs never come from a request Host header), verify Google Search Console and submit `/sitemap.xml`. If Cloudflare proxying is on, set `TRUSTED_PROXY_COUNT=2` (Cloudflare + Render); Render alone is `1`. Never set it higher than the real proxy count.

Phone test without deployment: run `FLASK_HOST=0.0.0.0 py run.py` on laptop, phone on same WiFi opens `http://<laptop-IP>:5000`. Local network only, never expose this to the internet, stop it after testing.

Free limits: Render free sleeps after about 15 minutes idle, ephemeral disk, 512 MB RAM. Supabase free pauses after about a week of low activity, 500 MB database, no backups. Wake both before any demo and keep local run as the primary demo.
