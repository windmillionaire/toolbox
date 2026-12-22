# Installing Study Studio with an AI Assistant

You can set up your own private, self-hosted Study Studio instance using a local
desktop or IDE AI assistant with tool execution (such as Claude, Codex,
Antigravity, or Cursor) **without pasting API keys, secrets, or OAuth JSON into
chat**.

## How it keeps secrets out of chat and workspace files

When the assistant runs `./setup.sh --agent --answers .setup/answers.json --json`:

1. **Non-secret choices only in chat:** You answer plain-English questions in
   chat (local vs. custom domain, admin/member Google emails, API-key vs.
   Antigravity admin auth, optional Sentry). The installer **rejects** any
   answers file containing secret-like keys or raw API keys (exit code `2`).
2. **One-shot localhost browser vault for credentials:** Whenever credentials
   are missing (`GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, or optional Sentry
   DSNs), the installer starts a temporary `127.0.0.1` web page with a 256-bit
   single-use URL token, per-session CSRF token, and strict `no-store` headers.
   You paste credentials directly into your browser (or upload the downloaded
   Google OAuth JSON), click **Validate & Save to .env**, and the vault
   verifies your Gemini API key live, auto-generates a 64-hex `APP_SECRET_KEY`,
   writes directly to `.env` (`chmod 600`), and immediately shuts down.
3. **Read-only verification:** `./setup.sh --agent doctor --json` checks file
   permissions, Docker image UID/GID alignment, sandbox network readiness, and
   local `/healthz` probes without ever printing secret values.

> **Honest threat-model note:** A local desktop agent running shell commands as
> your OS user could still read `.env` directly if malicious. This workflow
> eliminates **accidental** secret exposure — no API keys or secrets in chat
> transcripts, tool stdout, `answers.json`, or Git commits.

## Prerequisites

Before starting, have (see [HOSTING_AND_COSTS.md](HOSTING_AND_COSTS.md) for home vs. cloud VPS/GCE hosting options and ballpark monthly costs):

- **Linux (recommended for full `iptables` metadata firewall + systemd)**, macOS,
  or Windows WSL2 with **Python 3.12+**, **Git**, and **Docker** installed (4 GB+
  RAM recommended).
- A **Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey)
  (great for putting monthly Google AI Ultra / AI Studio developer credits to
  work).
- A **Google account** for creating a free Google Sign-In OAuth Web Client ID
  (only basic sign-in scopes — no app verification review needed).
- *(Optional, for remote/phone access)* A domain on **Cloudflare** for a free
  Cloudflare Tunnel (or your own reverse proxy serving two subdomains:
  `study.<domain>` and `artifacts.<domain>`).

> **Note on cloud vs. home servers:** `./setup.sh --agent` runs on the target
> machine (a home Linux box/mini PC or a remote VPS/GCE VM you connect to via
> SSH / Remote-SSH). It does not yet create a cloud VM or Cloudflare Tunnel from
> scratch on your behalf — spin up the VM first (or use a home machine), then
> run the assistant playbook there.

## Quick-Start Prompt for Your AI Assistant

Open a fresh conversation in your local desktop or IDE AI assistant and paste:

```text
Help me install and configure Study Studio on this machine. Clone
https://github.com/windmillionaire/study-studio into a local folder, read
documentation/INSTALL_WITH_AI.md, and follow the Assistant Playbook to walk me
through setup. Never ask me to paste API keys, secrets, or OAuth credentials in
chat.
```

## Assistant Playbook (Instructions for the AI)

If the user asked you to install Study Studio using this guide, follow these
safety rules strictly and keep the conversation friendly and paced:

1. **Never handle secrets in chat or files:** NEVER ask the user to paste
   `GEMINI_API_KEY`, `APP_SECRET_KEY`, Sentry DSNs, or OAuth JSON into chat.
   NEVER write secrets into `.setup/answers.json`, shell arguments, or tracked
   files, and NEVER read or print `.env` contents into chat.
2. **Check prerequisites first:** Confirm a clean local folder (or the cloned
   checkout) and check that `git`, Python 3.12+, and `docker` are available. If
   Docker isn't installed or running, share the official link and wait until
   `docker info` succeeds.
3. **Have a natural, paced conversation — don't dump a giant form:**
   Ask one or two related questions at a time:
   - **Local vs. custom HTTPS domain (`hosting_mode`, `base_domain`):** Ask
     whether they want to test locally first (`http://127.0.0.1:8080` + `:8081`)
     or host on their own HTTPS domain (e.g., `example.com` → `study.example.com`
     and `artifacts.example.com`). Explain briefly that Study Studio uses a
     second origin for generated HTML study tools so untrusted JS inside a study
     artifact can never touch the main session cookie.
   - **Allowlisted Google emails (`admin_emails`, `member_emails`):** Ask which
     Google email(s) should be admins (can view monthly token/cost usage) and
     which family/student Google emails (if any) should be members.
   - **Auth mode (`admin_auth_mode`):** Recommend `"api_key"` (simplest — uses
     `GEMINI_API_KEY` from Google AI Studio for everyone, ideal for using
     monthly Google AI Ultra API credits with zero extra CLI sign-in). Mention
     `"antigravity"` only if they specifically want admin turns to use a
     separate Antigravity CLI login while members use `GEMINI_API_KEY`.
   - **Optional extras:** Briefly check if they want a monthly per-member token
     soft cap (`member_monthly_token_limit`, default `0` = unlimited) or their
     own Sentry error reporting (`sentry_enabled`, default `false`).
   - If running locally just to try it out without creating a Google OAuth
     client yet, mention that `"local_dev_bypass": true` is available for
     `127.0.0.1` testing (never for HTTPS / shared access).
4. **Confirm the plan, then run the agent installer:** Recap the non-secret
   choices before modifying anything, write ONLY non-secret fields to
   `.setup/answers.json` (`.setup/` is gitignored), and run:
   ```bash
   ./setup.sh --agent --answers .setup/answers.json --json
   ```
5. **Handle `needs_input` and `needs_action` cleanly (exit code `3`):**
   - If `setup.sh` exits with code `3` and `"status": "needs_input"`, ask the
     user for the listed `missing_fields`, update `.setup/answers.json`, and
     rerun the exact same command.
   - If `setup.sh` exits with code `3` and `"status": "needs_action"`, guide the
     user through the exact step in `instructions` (for example, running the
     single `sudo ./ops/setup-firewall.sh` or systemd install command), apply
     any `resume_answers_hint` fields once confirmed, and rerun `resume_command`.
6. **Guide the localhost browser vault warmly:** When credentials are needed,
   `setup.sh` opens a one-shot `127.0.0.1` vault page in the user's browser and
   prints its URL to `stderr` even under `--json`. Tell the user what they will
   see on the page (Google AI Studio API Key + Google Auth Platform OAuth Web
   Client ID with copy-pasteable Authorized JavaScript origin), remind them to
   pick **External** audience (no app verification or publishing step is needed
   for basic Google Sign-In ID tokens), share the localhost URL if they are
   running over SSH port-forwarding, and wait for the command to finish.
7. **Verify and share next steps:** Confirm `./setup.sh --agent doctor --json`
   reports `"ok": true` (and never read `.env`), then give the user their
   Study Studio URL (and Cloudflare Tunnel instructions using
   `ops/generated/cloudflared-config.yml` if they chose a custom domain).

## Non-Secret `answers.json` Reference

```json
{
  "hosting_mode": "domain",
  "base_domain": "example.com",
  "admin_emails": ["parent@gmail.com"],
  "member_emails": ["student1@gmail.com", "student2@gmail.com"],
  "admin_auth_mode": "api_key",
  "member_monthly_token_limit": 0,
  "sentry_enabled": false,
  "build_image": true
}
```

Other supported optional non-secret fields:

- `"study_origin"` / `"artifact_origin"` — Explicit URLs instead of `"base_domain"`.
- `"wake_origin"` — Optional Cloud Run wake-gate origin (for GCE sleep/wake CORS).
- `"member_default_model"` / `"admin_default_model"` / `"member_default_effort"` / `"admin_default_effort"`.
- `"admin_gemini_dir"` — Host path for dedicated admin `agy` profile (only used when `"admin_auth_mode": "antigravity"`).
- `"local_dev_bypass"` — `true` only with `"hosting_mode": "local"` to bypass Google OAuth during local single-user testing.
- `"setup_firewall"` (`true`), `"install_systemd"` (`true` in `"domain"` mode on Linux), `"rebuild_image"` (`false`), `"open_browser"` (`true`), `"rotate_secrets"` (`false`).
- `"sentry_org"` / `"sentry_environment"` — Non-secret Sentry deploy metadata.

## Post-Install Commands

- **Add, list, or remove family members / students:**
  ```bash
  ./setup.sh --agent users list --json
  ./setup.sh --agent users add kid@gmail.com --json
  ./setup.sh --agent users add parent2@gmail.com --role admin --json
  ./setup.sh --agent users remove kid@gmail.com --json
  ```
  *(You can just ask your AI assistant: `"Add kid@gmail.com to Study Studio"` — it runs `users add`, updates `.env` without touching secrets, restarts `study-studio.service` if active, and prints the exact `gcloud` command if `WAKE_ORIGIN` is configured.)*
- **Health & config check (read-only, secret-free):**
  ```bash
  ./setup.sh --agent doctor --json
  ```
- **Rotate or update API keys / OAuth Client ID via the browser vault:**
  ```bash
  ./setup.sh --agent secrets --json
  ```
- **Rebuild the sandboxed agent container for the current host UID/GID:**
  ```bash
  ./setup.sh --agent build-image --json
  ```

## Optional Add-On: Cloud VM Sleep/Wake (`wake-gate/` + `worker/`)

If you run Study Studio on an always-on home server, mini PC, or VPS, you do not
need `wake-gate/` or `worker/`. If you host it on a GCE VM and want it to
auto-stop after inactivity and wake on demand after allowlisted Google Sign-In,
see:

- `ops/study-idle-shutdown.example.sh` and `ops/study-idle-shutdown.{service,timer}.example`
- `wake-gate/` (tiny Cloud Run service configured via `GOOGLE_OAUTH_CLIENT_ID`, `ALLOWED_EMAILS`, `DEVBOX_PROJECT`, `DEVBOX_ZONE`, `DEVBOX_INSTANCE`, and `STUDY_URL`)
- `worker/` (tiny Cloudflare Worker configured via `STUDY_DOMAIN`, `CLOUDFLARE_ZONE`, and `WAKE_URL` that redirects `530` HTML requests to your wake gate)
