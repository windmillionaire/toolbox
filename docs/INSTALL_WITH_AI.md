# Installing Personal Toolbox with an AI Assistant

You can install, configure, customize, and back up any subset of the six Personal Toolbox apps using a local desktop or IDE AI assistant with tool execution (Antigravity, Claude Code, Codex, or Cursor) **without pasting API keys, secrets, OAuth JSON, or bank statements into chat**.

## How It Keeps Secrets Out of Chat and Git

When the assistant runs `./setup.sh --agent --answers .setup/answers.json --json`:

1. **Strictly non-secret `answers.json`:** Only non-secret choices (which apps to enable, local vs. custom domain, allowlisted emails, auth mode, backup destination) are written to gitignored `.setup/answers.json`. The installer **rejects** any file containing secret-like keys or raw credentials/DSNs (exit code `2`).
2. **One-shot localhost browser vault (entered ONCE for all apps):** Whenever credentials are missing (`GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, optional `TIINGO_API_KEY`, optional Sentry DSNs), the installer launches a temporary `127.0.0.1` web page with a 256-bit single-use URL token, per-session CSRF token, and strict `no-store` headers. It validates your Gemini API key live, generates a **unique** 64-hex `APP_SECRET_KEY` per app, auto-wires the `portfolio` ↔ `spending` internal bridge token when both are enabled, writes each app's `.env` atomically (`chmod 600`), and shuts down immediately.
3. **Secret-free diagnostics:** `./setup.sh --agent doctor --json` verifies Docker image UID/GID match, sandbox firewall, `.env` permissions, bridge parity, systemd status, `/healthz` probes, and backup status without ever printing secret values.

> **Honest threat-model note:** A local desktop agent running shell commands as your OS user could still read `.env` directly if malicious. This workflow eliminates **accidental** secret exposure — no API keys, OAuth files, or secrets in chat transcripts, tool stdout, `answers.json`, or Git commits.

## Quick-Start Prompt

Open a fresh conversation in your AI assistant on the target machine (home Linux box/mini PC or remote VPS/VM over SSH) and paste:

```text
Clone https://github.com/windmillionaire/toolbox into a local folder, read
AGENTS.md and catalog.json, and tell me what apps and hosting/backup options I
can install and how to set them up. Never ask me to paste API keys, OAuth
credentials, secrets, or raw bank/financial CSV rows into chat.
```

## Assistant Playbook (Instructions for the AI)

Follow these safety rules strictly and keep the conversation friendly and paced (1–2 questions at a time — never dump a giant form):

1. **Never handle secrets in chat or files:** NEVER ask the user to paste `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, `SYNC_TOKEN`, Sentry DSNs, or OAuth JSON into chat. NEVER read `.env` contents into chat.
2. **Present the catalog first:** Run `./setup.sh catalog --json` (or inspect `catalog.json`) and summarize the six apps clearly:
   - **Learning & Planning:** `study` (Study Studio), `travel` (Travel Planner)
   - **Finance:** `portfolio` (Portfolio Planner), `spending` (Spending Tracker — pairs with Portfolio via automatic localhost bridge)
   - **Wellbeing:** `health` (Health Tracker), `focus` (Focus Lab)
   Ask which app(s) they want to install now (they can always add more later!).
3. **Check prerequisites:** Verify `git`, Python 3.12+, and `docker info` (4 GB+ RAM recommended). If Docker isn't running or accessible, share [docs.docker.com/engine/install/](https://docs.docker.com/engine/install/) and wait.
4. **Collect non-secret choices smoothly:**
   - **Hosting mode (`hosting_mode`, `base_domain`, `wake_mode`):**
     - `local`: `http://127.0.0.1:8080`–`:8130` for quick local trial (optional `local_dev_bypass: true` to test without Google OAuth yet).
     - `domain` + `wake_mode: "none"` *(recommended for home mini-PC or always-on VPS)*: Custom domain + free Cloudflare Tunnel + local live-reloading allowlists (gives everyone the unified `⊞` Suite Switcher with zero GCP Cloud Run setup!).
     - `domain` + `wake_mode: "gce"` *(optional for auto-sleeping GCE VMs)*: Pairs with the built-in `portal/` (Cloud Run) + `worker/` (Cloudflare Worker) + `host/allowlist_sync.py`.
   - **Allowlisted Google emails (`admin_emails`, `member_emails`, optional per-app `app_access`):** Ask which Google email(s) should be admins and whether any household members should have access to specific apps (e.g., kids in `study` & `travel`, partner in `spending` & `portfolio`).
   - **AI auth mode (`admin_auth_mode`):** Recommend `"api_key"` (uses `GEMINI_API_KEY` from Google AI Studio for everyone — simplest, ideal for monthly Google AI Ultra developer credits). Mention `"antigravity"` only if they want admin turns to mount a separate Antigravity CLI profile (`~/.gemini-study-admin`).
   - **Backups (`backup`):** Recommend enabling automated WAL-safe backups (`gcs` private versioned bucket on GCE, or `rclone` / `rsync` / `local` on a home server or VPS; optional `age` client-side encryption for zero-knowledge archives).
5. **Confirm the plan, write `.setup/answers.json`, and run:**
   ```bash
   ./setup.sh --agent --answers .setup/answers.json --json
   ```
6. **Handle `needs_input` and `needs_action` (exit code `3`):**
   - `"status": "needs_input"` → ask for `missing_fields`, update `.setup/answers.json`, and rerun.
   - `"status": "needs_action"` → walk the user through the exact command(s) in `instructions` (such as one `sudo` call to install the sandbox firewall and systemd units), merge `resume_answers_hint`, and rerun `resume_command`.
7. **Guide the one-shot localhost browser vault:** When credentials are needed, the installer prints a `http://127.0.0.1:<port>/vault/<token>` URL to `stderr`. Explain the sections shown, remind the user to copy **every listed Authorized JavaScript origin** into Google Auth Platform (**External** audience → **Web application** client — no app review needed for basic sign-in), and note SSH port-forwarding (`ssh -L <PORT>:127.0.0.1:<PORT> ...`) if installing remotely without Remote-SSH auto-forwarding.
8. **Offer immediate app customization:** Once `./setup.sh --agent doctor --json` reports `"ok": true`, if the user enabled `spending` or `portfolio`, offer to tailor their bank/credit-card or brokerage CSV parsers right away following [CUSTOMIZATION.md](CUSTOMIZATION.md)!

## Non-Secret `.setup/answers.json` Reference

```json
{
  "apps": ["study", "travel", "portfolio", "spending", "health", "focus"],
  "hosting_mode": "domain",
  "base_domain": "example.com",
  "wake_mode": "none",
  "admin_emails": ["you@gmail.com"],
  "member_emails": ["partner@gmail.com"],
  "app_access": {
    "study": {
      "admins": ["you@gmail.com"],
      "members": ["partner@gmail.com", "student@gmail.com"]
    },
    "spending": {
      "admins": ["you@gmail.com"],
      "members": ["partner@gmail.com"]
    }
  },
  "admin_auth_mode": "api_key",
  "enable_portfolio_spending_bridge": true,
  "sentry_enabled": false,
  "build_image": true,
  "setup_firewall": true,
  "install_systemd": true,
  "backup": {
    "enabled": true,
    "backend": "gcs",
    "target": "gs://your-project-toolbox-backups",
    "encrypt": "none"
  }
}
```

Additional supported optional non-secret fields:
- `"wake_origin"` — Explicit Wake Portal URL (defaults to `https://wake.<base_domain>` when `wake_mode == "gce"`).
- `"allowlist_dir"` — Override local allowlist directory (default `~/.config/toolbox/allowlists` for `wake_mode: "none"`, `/var/lib/wake-hub/allowlists` for `wake_mode: "gce"`).
- `"admin_gemini_dir"` — Host path for dedicated admin `agy` profile (only when `"admin_auth_mode": "antigravity"`).
- `"member_monthly_token_limit"` — Optional monthly token soft cap per member (`0` = unlimited).
- `"local_dev_bypass"` — `true` only with `"hosting_mode": "local"` to test locally without Google OAuth.
- `"tiingo_enabled"` — `true` to show the optional Tiingo API key field in the vault when `portfolio` is enabled.
- `"open_browser"` (`true`), `"rotate_secrets"` (`false`), `"rebuild_image"` (`false`), `"firewall_configured"` (`false`), `"systemd_installed"` (`false`).

## Post-Install Commands

```bash
./setup.sh catalog --json
./setup.sh --agent doctor --json
./setup.sh --agent users list --json
./setup.sh --agent users add kid@gmail.com --app study --json
./setup.sh --agent users remove kid@gmail.com --app study --json
./setup.sh --agent secrets --json
./setup.sh --agent build-image --json
./setup.sh --agent backup --json
./setup.sh --agent update --json
```
