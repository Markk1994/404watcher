# Contributing

Thanks for helping make broken ad links a thing of the past. This is free code for
social ads specialists: please keep it that way (no billing, plans or upsells).

## Good first contributions

- Automated tests (there is no test suite yet: pytest + `fastapi.testclient` is welcome)
- Configurable detection rules (which status codes count as broken)
- Alert channels: Slack, webhooks
- New UI languages (`translations/*.json`)
- Setup guides and screenshots for creating the Meta app

## Workflow

1. Open an issue first for anything bigger than a small fix, so we can agree on the approach.
2. Fork, create a branch, keep the change focused.
3. Run locally (see README) and make sure the pages you touched still render.
4. Update `README.md` and `.env.example` if you change configuration or behaviour.
5. Open a pull request describing what changed and how you tested it.

## Ground rules

- No secrets, real ad account IDs, emails or customer data in commits, screenshots or issues.
- Meta access stays read-only (`ads_read`).
- User-facing text goes into all three translation files (en, cs, sk). If you don't
  speak Czech or Slovak, add English and say so in the PR.
- AI-assisted contributions are fine. Read [AGENTS.md](AGENTS.md) and review what you submit.

By contributing you agree that your contribution is licensed under AGPL-3.0.
