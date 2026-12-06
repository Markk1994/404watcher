# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Use GitHub's
[private vulnerability reporting](https://github.com/Markk1994/404watcher/security/advisories/new) (Security tab,
"Report a vulnerability"). Include steps to reproduce and the affected version or
commit. You will get a reply within a few days.

## Scope

- This repository's code (authentication, token storage, webhooks, admin, scanning).
- Installations are run by whoever deployed them. Report issues with a specific
  installation to its operator.

## Security design notes

- Meta access is read-only (`ads_read`). The app cannot change, pause or create ads.
- Long-lived Meta tokens are encrypted at rest with Fernet (`ENCRYPTION_KEY`).
- Sessions are signed JWT cookies (`JWT_SECRET_KEY`); the app refuses to start
  without a strong key.
- Operators: keep `.env` out of version control, set `COOKIE_SECURE=true` behind HTTPS
  and restrict `ADMIN_USER_IDS`.
