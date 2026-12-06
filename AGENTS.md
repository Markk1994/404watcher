# AGENTS.md

Guidance for AI coding assistants (Claude Code, Codex, Cursor, Copilot and others)
working in this repository. Humans: see README.md and CONTRIBUTING.md.

## What this is

404Watcher: free, self-hosted source code (not a hosted service). A FastAPI app that signs users in with Facebook Login, reads their Meta
ad accounts (read-only `ads_read`), checks every active ad's destination URL on a
schedule and emails an alert when a landing page returns 404 or 503.

## Helping a user set this up

The user runs everything on their own side. Nothing is hosted by the authors. Walk them
through it in this order and ask for each item; never invent values.

What the user must provide:

1. **A machine to run it**: their computer (fine for one person) or a VPS with Docker.
   For colleagues or clients to use it, it needs a domain with HTTPS through any reverse
   proxy (Caddy, Nginx, Traefik). Writing that proxy config is part of the setup.
2. **A Meta app** at developers.facebook.com: type Business, product Facebook Login,
   their domain or `localhost` in App domains and Valid OAuth Redirect URIs. They give you
   the App ID and App Secret. Colleagues are added as app testers; App Review for
   `ads_read` is only needed for sign-ins from strangers.
3. **An SMTP account** for alert emails (Gmail with an app password, or any provider):
   host, port, user, password, sender address.
4. **Optional**: admin user IDs, `MAX_AD_ACCOUNTS`, analytics IDs, operator name and
   contact for the privacy and terms pages.

What you generate for them (never reuse values from examples or other projects):

- `JWT_SECRET_KEY`: `python -c "import secrets; print(secrets.token_urlsafe(48))"`
- `ENCRYPTION_KEY`: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- `POSTGRES_PASSWORD`: a random string

Steps:

1. `cp .env.example .env` and fill it in. Never print secrets back into chat logs or
   commit `.env`. Tell the user to back up `ENCRYPTION_KEY`: losing it means everyone must
   sign in again.
2. `docker compose up -d --build`, then `docker compose logs -f web worker` until both run.
3. Open `BASE_URL`, sign in with Facebook, enable ad accounts in the dashboard, run a
   manual check.
4. Behind HTTPS set `COOKIE_SECURE=true` and restart.
5. First user's ID is usually `1`: put it in `ADMIN_USER_IDS` for `/admin`.

## Architecture in one minute

- **Web**: `main.py` (FastAPI, Jinja2 pages, APScheduler started on app startup),
  routers in `auth.py` (`/auth`), `api_ads.py` (`/ads`), `admin.py` (`/admin`).
  `/` redirects to `/login` or `/dashboard`; there is no marketing site.
- **Worker**: Celery (`celery_app.py`, tasks in `services.py`) with Redis as broker.
  The hourly job `run_global_scheduled_check` enqueues `process_bulk_check_background_task`
  per user.
- **Scanning**: `ad_checker.py` pulls ads from the Graph API (v24.0), deduplicates
  URLs, checks them in a thread pool (10 s timeout, redirects followed) and keeps only
  404 and 503 results (the "STRICT MODE" block). Change detection rules there.
- **Data**: SQLAlchemy models in `models.py`, access in `crud.py`. Tables are created on
  startup (`create_all`); there are no migrations yet, so schema changes need one (Alembic welcome).
- **Access**: there is no billing. `auth.facebook_login` gives every signed-in user
  `tier=AGENCY_MAX`, `subscription_status=ACTIVE`; the limit comes from `MAX_AD_ACCOUNTS`
  (`crud.TIER_LIMITS`). The tier/status columns are internal plumbing, never shown as plans.
- **i18n**: `translations/{en,cs,sk}.json`, English at `/`, Czech `/cs/`, Slovak `/sk/`.
  `{{SUPPORT_EMAIL}}` and `{{SERVICE_OPERATOR}}` in the JSON are filled from env at load.
- **Templates** get globals `base_url`, `support_email`, `ga4_id`, `google_ads_id`,
  `meta_pixel_id`, `facebook_app_id`, `manual_limits`, `get_lang_url`, plus `t` (translations), `lang`,
  `current_path` per request.

## Commands

```bash
pip install -r requirements.txt
uvicorn main:app --reload                     # web, http://localhost:8000
celery -A celery_app worker --loglevel=info   # worker (needs Redis)
docker compose up -d --build                  # full stack
python -m py_compile *.py                     # quick syntax check
```

`main` refuses to import without `JWT_SECRET_KEY` (32+ chars) and `ENCRYPTION_KEY`.
For local checks export throwaway values, never commit them.

There is no automated test suite yet. A minimal smoke test is
`fastapi.testclient.TestClient(main.app)` requesting `/login`, `/privacy`, `/terms` and,
with an `access_token` cookie from `auth.create_access_token`, `/dashboard`, expecting 200.

## Rules

1. **Never commit secrets or real data**: no `.env`, tokens, ad account IDs, emails,
   analytics IDs, server IPs or customer names. Configuration goes through env vars
   with a safe default or a hard failure, and is documented in `.env.example` and the
   README configuration table.
2. **Never hardcode the domain.** Use `BASE_URL` (Python) or `{{ base_url }}`
   (templates); support email via `SUPPORT_EMAIL` / `{{ support_email }}`.
3. **Meta access stays read-only.** Do not add scopes beyond `ads_read`,
   `public_profile`, `email`, and never call write endpoints of the Marketing API.
4. **Tokens are encrypted** with `security.encrypt_token` before storage and never
   logged.
5. **Tracking loads only after consent.** Any new third-party script goes through
   `templates/cookie_consent.html` and is off when its env ID is empty.
6. **User-facing strings** go into all three translation files with the same keys.
7. This is free code: do not add billing, plans, upsells or links to hosted services.
8. Keep changes focused; update README / `.env.example` when behaviour or config changes.
