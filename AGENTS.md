# Personal Toolbox — Agent Entrypoint

Welcome! This monorepo contains the **Personal Toolbox**: six private, self-hosted AI web apps (`apps/*`), a shared Docker sandbox runtime (`docker/`, `host/`), a unified secret-safe installer and backup CLI (`./setup.sh`), an optional Cloud Run Wake Portal & Cloudflare Worker (`portal/`, `worker/`), and bundled agent skills (`.agents/skills/`).

## Quick Orientation for AI Assistants

1. **If the user asks what they can install or asks you to set up Toolbox:**
   - Read [`catalog.json`](catalog.json) (or run `./setup.sh catalog --json`) and follow [`.agents/skills/toolbox-install/SKILL.md`](.agents/skills/toolbox-install/SKILL.md) and [`docs/INSTALL_WITH_AI.md`](docs/INSTALL_WITH_AI.md).
2. **If the user wants to customize an app** (for example, adding custom bank/credit-card CSV parsers in Spending Tracker, custom brokerages in Portfolio Planner, or tweaking categories/business labels):
   - Follow [`.agents/skills/toolbox-customize/SKILL.md`](.agents/skills/toolbox-customize/SKILL.md) and [`docs/CUSTOMIZATION.md`](docs/CUSTOMIZATION.md).
   - Always run `./setup.sh customize inspect-csv <file> --json` locally before touching a user's CSV so private financial rows never enter chat transcripts.
3. **If the user wants to style, refactor, or build a 7th+ app:**
   - Follow [`.agents/skills/toolbox-ux/SKILL.md`](.agents/skills/toolbox-ux/SKILL.md) and [`.agents/skills/toolbox-hosting/SKILL.md`](.agents/skills/toolbox-hosting/SKILL.md).
4. **If the user wants to configure, run, verify, or restore backups:**
   - Read [`docs/BACKUPS.md`](docs/BACKUPS.md) and use `./setup.sh backup` / `./setup.sh restore`.

## Mandatory Safety & Hygiene Rules

- **Never handle secrets in chat or tracked files:** NEVER ask the user to paste `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, Sentry DSNs, `SYNC_TOKEN`, or Google OAuth JSON into chat. NEVER write secrets into `.setup/answers.json`, shell arguments, or tracked files, and NEVER print `.env` contents into chat. Always use the one-shot `127.0.0.1` browser vault via `./setup.sh --agent`.
- **Autofill suppression:** Set `autocomplete="off"` on all non-auth `<form>` elements, and `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"` on all static and dynamically created non-auth `<input>` and `<textarea>` elements.
- **Dark-mode Google Sign-In:** Style Google Identity Services container iframes with `color-scheme: light; background: transparent;` and live-switch `filled_black` vs `outline` on `prefers-color-scheme: dark`.
- **Public-repo hygiene:** Keep personal domains, personal emails, GCP project IDs, tunnel UUIDs, and credentials strictly in `.env`, `.setup/`, or `/etc/` — never in committed files.
