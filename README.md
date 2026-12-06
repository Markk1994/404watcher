<div align="center">

# 404Watcher

**Free, self-hosted monitor for broken landing pages in Meta (Facebook / Instagram) ads.**
Open source code for freelance social ads specialists and small agencies.

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Docker Compose](https://img.shields.io/badge/docker-compose-2496ED?logo=docker&logoColor=white)

</div>

---

## Why

Meta reviews an ad once, when it is published. If the landing page breaks later
(a deleted product, an expired campaign page, a site migration, a server outage),
the ad keeps running and keeps spending. Nobody notices until the client asks why
conversions dropped.

404Watcher connects to **your own** ad accounts through the official Meta Graph API
(read-only), checks the destination URL of every active ad every hour and emails you
the exact account, campaign and ad as soon as a page breaks.

> **This is source code, not a hosted service.** There is no sign-up, no plan and
> nothing to pay. You run it on your own computer or server, with your own Meta app,
> your own API keys and your own ad accounts. No data leaves your installation except
> the calls to Meta and to the landing pages it checks.

## Features

- **Facebook Login** (OAuth2) with read-only `ads_read`: it can never edit, pause or create ads
- **Hourly automatic scans** of all active ads, plus manual on-demand checks
- Follows redirects and reports landing pages that return **404 Not Found** or
  **503 Service Unavailable** (rules live in `ad_checker.py`)
- **Email alerts** with account, campaign, ad ID and URL (all reports or errors only)
- **Multi-account dashboard** for agencies (up to 200 ad accounts per user, configurable)
- Meta tokens **encrypted at rest** (Fernet), sessions in signed HttpOnly cookies
- **Cookie consent banner** with Google Consent Mode v2 if you enable analytics
- UI in **English, Czech and Slovak**

## How it works

```mermaid
flowchart LR
    U[You] -->|Facebook Login| W[FastAPI web]
    W -->|encrypted long-lived token| DB[(PostgreSQL)]
    S[APScheduler, hourly] -->|enqueue| R[(Redis)]
    R --> C[Celery worker]
    C -->|ads_read| G[Meta Graph API]
    C -->|GET each ad URL| L[Landing pages]
    C -->|results| DB
    C -->|404 / 503 found| M[SMTP alert email]
```

## Set it up with an AI assistant

Open the repository in Claude Code, Cursor, Codex or a similar tool and ask:
*"Help me set up 404watcher following AGENTS.md."* The assistant will ask you for the
things only you can provide (Meta app, SMTP account, where to run it) and generate the
rest. The checklist is in [AGENTS.md](AGENTS.md#helping-a-user-set-this-up).

## Quick start (Docker)

Requirements: Docker with Compose, a Meta app (next section) and any SMTP account
for the alert emails.

```bash
git clone https://github.com/Markk1994/404watcher.git
cd 404watcher
cp .env.example .env          # fill in the values, see "Configuration"
docker compose up -d --build  # web, worker, Redis, PostgreSQL
```

Open http://localhost:8000 and sign in with Facebook. Every user who signs in gets full
access; pick the ad accounts to monitor in the dashboard.

<details>
<summary>Run without Docker (development)</summary>

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload                       # http://localhost:8000
celery -A celery_app worker --loglevel=info     # needs Redis on localhost:6379
```

SQLite is used by default (`DATABASE_URL=sqlite:///./saas_app.db`).
</details>

## Create your Meta app

1. At [developers.facebook.com](https://developers.facebook.com/) create an app
   (type **Business**) and add the **Facebook Login** product.
2. Add your domain (or `localhost`) to **App domains** and to the Facebook Login
   **Valid OAuth Redirect URIs**.
3. The app requests `public_profile,email,ads_read`. In development mode this works
   for app admins, developers and testers, which is enough for a freelancer or a team:
   add your colleagues as testers. Only if you want strangers to sign in do you need
   Meta App Review for `ads_read`.
4. Put the **App ID** and **App Secret** into `.env`.

## Configuration

All configuration lives in `.env` (see [`.env.example`](.env.example)). The app
**refuses to start** without `JWT_SECRET_KEY` and `ENCRYPTION_KEY`, so it never runs on
a guessable default.

| Variable | Required | Description |
|---|---|---|
| `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET` | yes | your Meta app |
| `JWT_SECRET_KEY` | yes | session signing key, 32+ random chars: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ENCRYPTION_KEY` | yes | encrypts stored Meta tokens: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `POSTGRES_PASSWORD` | Docker | database password used by `docker-compose.yml` |
| `BASE_URL` | yes | URL where you run it, e.g. `http://localhost:8000` (used in alert emails) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` | yes | outgoing alert emails |
| `MAX_AD_ACCOUNTS` | no | ad accounts one user can monitor (default 200) |
| `ADMIN_USER_IDS` | no | comma-separated user IDs allowed into `/admin` |
| `COOKIE_SECURE` | behind HTTPS | set `true` when served over HTTPS |
| `SUPPORT_EMAIL`, `SERVICE_OPERATOR` | if others use it | your contact and name on the privacy and terms pages |
| `GA4_ID`, `GOOGLE_ADS_ID`, `META_PIXEL_ID` | no | analytics, loaded only after cookie consent; empty = nothing loads |

## Running it for others

If colleagues or clients sign in to your installation, you are the operator of their
data. Put the app behind HTTPS (any reverse proxy), set `COOKIE_SECURE=true`, fill in
`SUPPORT_EMAIL` and `SERVICE_OPERATOR`, and review the privacy and terms texts in
`translations/*.json` (`privacy_page`, `terms_page`). Language auto-detection sends the
visitor's IP to `api.country.is`; mention it in your privacy text or remove the call in
`i18n.py`. Search engines are blocked via `robots.txt`.

## Project structure

```
main.py             FastAPI app, pages, scheduler jobs, robots.txt
auth.py             Facebook Login, long-lived token exchange, JWT cookie sessions
ad_checker.py       Meta Graph API fetching + landing page checks (detection rules)
services.py         Celery tasks and scheduled jobs (hourly scan, token expiry mails)
api_ads.py          /ads/* JSON API used by the dashboard
crud.py             Data access, account limits
models.py           SQLAlchemy models
security.py         Fernet token encryption
mailer.py           SMTP alert and report emails
admin.py            /admin dashboard
i18n.py             en / cs / sk translations, language detection
templates/          Jinja2 pages (cookie_consent.html = consent banner)
translations/       UI strings
```

## Contributing

Issues and pull requests are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md).
AI coding assistants: start with [AGENTS.md](AGENTS.md).

## Security

Please report vulnerabilities privately, see [SECURITY.md](SECURITY.md).

## License

[GNU AGPL-3.0](LICENSE). Use, modify and run it freely. If you offer a modified version
to others over a network, publish your changes under the same license.
