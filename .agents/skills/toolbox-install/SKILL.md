---
name: toolbox-install
description: >-
  Guided AI-assisted installation, configuration, user management, diagnostics,
  and updates for Personal Toolbox (`./setup.sh --agent`). Activate whenever
  the user asks what they can install/set up in Toolbox, asks to install one or
  more apps, rotate credentials, add/remove family users, check health, or set
  up automated backups.
---

# Personal Toolbox — Guided Agent Installer Skill

Follow [`docs/INSTALL_WITH_AI.md`](../../../docs/INSTALL_WITH_AI.md) and keep the conversation friendly, paced, and strictly secret-free.

## Hard Safety Rules

1. **Zero secrets in chat or workspace files:** NEVER ask the user to paste `GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID` JSON, `TIINGO_API_KEY`, `APP_SECRET_KEY`, `SYNC_TOKEN`, or Sentry DSNs into chat. NEVER write secrets into `.setup/answers.json`, shell flags, or tracked files. NEVER print `.env` contents.
2. **Always use the one-shot browser vault:** `./setup.sh --agent` automatically opens a temporary `127.0.0.1:<port>/vault/<token>` page for any missing credentials, validates the Gemini API key live, writes directly to each selected app's `.env` (`chmod 600`), and shuts down immediately.

## Workflow

1. **Discover & pitch the catalog:** Run `./setup.sh catalog --json` (or read `catalog.json`) and summarize the six apps cleanly (Learning & Planning: Study Studio, Travel Planner; Finance: Portfolio Planner + Spending Tracker with optional live bridge; Wellbeing: Health Tracker, Focus Lab). Ask which ones the user wants to enable.
2. **Check host prerequisites:** Verify Python 3.12+, `git`, and `docker info`. If Docker isn't installed or running, share the install link and wait.
3. **Gather non-secret choices in 2–3 short exchanges (don't dump a giant form):**
   - **Hosting mode:** `local` (`127.0.0.1` trial, optional `local_dev_bypass`), `domain` on an always-on home mini-PC/VPS (Cloudflare Tunnel + local allowlists with `⊞` Suite Switcher), or `domain` + `wake_mode: "gce"` (auto-sleeping GCE VM + optional Cloud Run Wake Portal).
   - **Allowlisted Google emails:** Admin email(s) and optional member email(s) (shared or per-app via `app_access`).
   - **AI auth mode:** Recommend `api_key` (`GEMINI_API_KEY` from Google AI Studio — ideal for putting Google AI Ultra developer credits to work); mention `antigravity` only if they want a separate admin CLI login.
   - **Backups:** Ask whether they want automated WAL-safe backups (`gcs`, `rclone`, `rsync`, or `local`; IAM-locked plaintext sync by default, optional client-side `age` encryption).
4. **Run the resumable agent installer:**
   Write strictly non-secret fields to `.setup/answers.json` and run:
   ```bash
   ./setup.sh --agent --answers .setup/answers.json --json
   ```
   - On exit code `3` (`needs_input`), ask for `missing_fields`, update `.setup/answers.json`, and rerun.
   - On exit code `3` (`needs_action`), guide the user through the exact host/sudo commands in `instructions`, apply `resume_answers_hint`, and rerun `resume_command`.
   - When the browser vault prints its `127.0.0.1` URL to `stderr`, explain what they'll enter (and remind them to copy all displayed Authorized JS Origins into Google Auth Platform → External → Web application).
5. **Offer immediate customization:** If `spending` or `portfolio` (or `health`/`focus`) were enabled, transition smoothly to the `toolbox-customize` skill (*"Which banks, credit cards, or brokerages do you use? Want me to tailor Spending Tracker for them right now?"*).
6. **Verify:** Run `./setup.sh --agent doctor --json`, confirm `"ok": true`, and share URLs plus day-to-day commands (`users`, `backup`, `update`, `secrets`).
