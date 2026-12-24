---
name: toolbox-hosting
description: >-
  Host architecture, app contract, and onboarding runbook for Personal Toolbox
  web apps hosted behind Cloudflare Tunnel (or a reverse proxy) with optional
  Wake Portal (Cloud Run + Cloudflare Worker) and automated WAL-safe backups.
  Use whenever deploying, exposing, updating, backing up, adding a 7th+ app,
  or troubleshooting a Toolbox app, subdomain, systemd service, or idle rule.
---

# Personal Toolbox Hosting & App Contract

Conventions and procedures for hosting multi-user Personal Toolbox web apps on a Linux host (home mini-PC, always-on VPS, or on-demand GCE VM) behind Cloudflare Tunnel and optional Wake Portal (`portal/` + `worker/` + `host/`).

## Host Architecture Overview

- **App processes (`apps/*`):** Each enabled app runs as its own unprivileged FastAPI `systemd` service bound strictly to `127.0.0.1:<port>`, with its own isolated `.venv`, `.env` (`chmod 600`), and SQLite WAL `data/` directory.
- **Shared Sandboxed Agent Runtime (`docker/agent.Dockerfile` + `host/setup-firewall.sh`):**
  - Ephemeral `agy` agent turns run inside unprivileged Docker containers (`study-agent:latest` / `suite-agent:latest`, built matching host `UID:GID`) attached to `study_sandbox_net` with `iptables` blocking cloud metadata (`169.254.0.0/16`) and RFC1918/host-bridge ranges.
- **Cloudflare Tunnel (`cloudflared.service`):**
  - Outbound QUIC tunnel requiring zero open inbound ports (`80`/`443` closed) and surviving ephemeral IP changes.
  - Stick to single-level subdomains under `<base-domain>` (`<app>.<base-domain>`, `artifacts.<base-domain>`) for free Cloudflare Universal SSL.
  - `./setup.sh --agent` renders a unified `ops/generated/cloudflared-config.yml` for all selected apps.
- **Allowlists (Two Modes):**
  - **Local mode (home box / always-on VPS):** `./setup.sh users add/remove` writes atomic `0600` JSON files to `<allowlist_dir>/<app>.json` (default `~/.config/toolbox/allowlists/`), giving every app live-reloading allowlists and the `⊞` Suite Switcher without Cloud Run or GCS.
  - **Wake Portal mode (optional, for on-demand GCE VMs):**
    - `portal/` runs on Cloud Run (`https://wake.<base-domain>`), storing canonical `apps.json` in a private versioned GCS bucket and exposing `/admin` (super-admins only) and `/internal/allowlists` (`ETag` + `SYNC_TOKEN`). Note: Cloud Run reserves `/healthz`; use `/api/health` or `/api/public-config` to probe `wake.<base-domain>`.
    - `worker/` (Cloudflare Worker) routes hostnames in `APP_ROUTES` JSON, passing traffic through when awake and redirecting HTTP `530` HTML `GET` requests to `https://wake.<base-domain>/?next=<app_key>` when asleep (leaving `/healthz` untouched).
    - `host/allowlist_sync.py` (`wake-hub-sync.timer`, every 30s) pulls `/internal/allowlists` and atomically writes `/var/lib/wake-hub/allowlists/<app_key>.json` (`0600`).
    - `host/devbox-idle-shutdown` (`devbox-idle-shutdown.timer`, every 5 min) powers off after 45 min idle unless `/run/*/last-active` was touched in the last 10 min, a Docker container has label `wake-hub.keep-awake=true` or matches `^(study-run-|app-run-)`, SSH is active, a backup lock is active, `agy`/`gcloud`/`pytest`/`make` is running, or 5-min load > 0.30. Optionally triggers a pre-shutdown `--if-changed` backup hook right before `poweroff`.
- **Automated Backups (`suite/backup.py` + `host/suite-backup.{service,timer}`):**
  - Takes WAL-safe `sqlite3.Connection.backup()` snapshots + `PRAGMA integrity_check` + persistent uploads + local custom hooks + `toolbox` non-secret config & git overlay (never `.env` secrets by default), syncing via `gcloud storage rsync` (private versioned GCS bucket), `rclone`, `rsync`, or `local` with optional client-side `age` public-key encryption.

## Allocated Local Ports

Keep all app servers bound strictly to `127.0.0.1`:

| Port(s) | Subdomain(s) | App Key | Path & Service |
| :--- | :--- | :--- | :--- |
| `127.0.0.1:8080` / `:8081` | `study.*` / `artifacts.*` | `study` | `apps/study-studio` (`study-studio.service`) |
| `127.0.0.1:8090` | `travel.*` | `travel` | `apps/travel-planner` (`travel-planner.service`) |
| `127.0.0.1:8100` | `portfolio.*` | `portfolio` | `apps/portfolio-planner` (`portfolio-planner.service`) |
| `127.0.0.1:8110` | `spending.*` | `spending` | `apps/spending-tracker` (`spending-tracker.service`) |
| `127.0.0.1:8120` | `health.*` | `health` | `apps/health-tracker` (`health-tracker.service`) |
| `127.0.0.1:8130` | `focus.*` | `focus` | `apps/focus-lab` (`focus.service`) |
| `127.0.0.1:8140+` | `<app>.*` | 7th+ app | Assign next free `:8140`+ block (step by 10) |

## Standard Contract for Every Toolbox App

1. **Localhost binding:** Bind strictly to `127.0.0.1:<port>` (plus a second port & `<app>-artifacts.<domain>` origin if serving untrusted/AI-generated HTML).
2. **Auth & cookie isolation:**
   - Reuse the shared Google Identity Services Web OAuth Client ID (add `https://<app>.<domain>` to Authorized JavaScript Origins).
   - Issue **strictly host-only** session cookies (`HttpOnly`, `Secure` on HTTPS, `SameSite=Lax`, **no** wildcard `Domain=.<domain>` cookie) signed with a **distinct** 64-hex `APP_SECRET_KEY` per app.
   - Enforce per-app roles (`admin`/`member`) on every authenticated request.
3. **Live-reloading allowlist (`ALLOWLIST_FILE`):**
   - Support `ALLOWLIST_FILE` pointing at `<allowlist_dir>/<app_key>.json` with `mtime`-cached JSON reload, falling back safely to last-known-good or `.env` `ADMIN_EMAILS`/`MEMBER_EMAILS`.
4. **Health endpoint:** Expose unauthenticated `GET /healthz` returning `200 {"ok": true}` (note Cloudflare often blocks default `curl` UA; test remote URLs with `-A "wake-hub-health-probe/1.0"`).
5. **Activity & idle shutdown:**
   - Run under `systemd` with `RuntimeDirectory=<runtime_dir>` and touch `/run/<runtime_dir>/last-active` on authenticated activity.
   - Attach `--label wake-hub.keep-awake=true` to ephemeral sandbox Docker containers.
6. **Public-repo hygiene:** Keep all personal domains, emails, GCP project IDs, tunnel UUIDs, and secrets strictly in `.env` / `.setup/` / `/etc/` — never in committed files.

## Onboarding Checklist for Adding a 7th+ App (`<app_key>`)

1. Register `<app_key>` in root `catalog.json` (port block `:8140+`, backup globs, jewel accent) and sync `KNOWN_SUITE_APPS` + `portal/static/{styles.css,app.js,admin.js}` (per `toolbox-ux`).
2. Add the app under `apps/<dir>/` with `pyproject.toml`, `.env.example`, `tests/test_autofill_hygiene.py`, and app tests.
3. Run `./setup.sh --agent --answers .setup/answers.json --json` to generate its `.env`, systemd unit, updated `ops/generated/cloudflared-config.yml`, and allowlist entry.
4. Install/reload the systemd unit, add the ingress rule + DNS route in `cloudflared`, and (if using Wake Portal) redeploy `worker/` with the updated `APP_ROUTES` and add `<app_key>` in `/admin`.
5. Add `https://<app_key>.<domain>` to Authorized JavaScript Origins on the Google OAuth Web Client ID and verify `./setup.sh --agent doctor --json`.
