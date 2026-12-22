# Study Studio

Self-hosted Research & Study Studio backed by sandboxed `agy` containers on `devbox`.

## Architecture

- **Main Studio app** (`127.0.0.1:8080` → `https://study.cwright.esq`): FastAPI app with Google Identity Services sign-in, email allowlist, SQLite storage, phone-friendly upload pipeline (including HEIC → JPEG auto-conversion and EXIF orientation fix), SSE streaming agent turns, and artifact gallery.
- **Isolated Artifact Preview server** (`127.0.0.1:8081` → `https://artifacts.cwright.esq`): Serves generated interactive HTML study artifacts and topic `uploads/` from a separate origin with HMAC-signed tokens and strict CSP so untrusted JS inside an artifact cannot access the main session cookie or APIs.
- **Sandboxed Agent Runner** (`study-agent:latest` on `study_sandbox_net`): Runs each `agy` turn inside an unprivileged container (`--cap-drop=ALL`, `--security-opt=no-new-privileges`, 2 GiB RAM / 1.5 CPU) whose firewall (`study-sandbox-firewall.service`) blocks GCE metadata (`169.254.0.0/16`) and all RFC1918/host-bridge ranges.
- **Auth split**:
  - `admin` emails mount `~/.gemini-study-admin` for personal Antigravity auth.
  - `member` emails use `GEMINI_API_KEY` (Google AI Studio developer credits) with `"modelProvider": "gemini"` and isolated per-user `~/.gemini` state.
- **Wake Gate (`wake-gate/` + `worker/`)**: Optional Cloud Run + Cloudflare Worker sleep/wake layer so `devbox` can auto-stop after 45 minutes of inactivity and wake cleanly on demand after Google Sign-In allowlist verification.

## Setup on `devbox`

1. Copy `.env.example` to `.env` (`chmod 600 .env`) and fill in `GOOGLE_OAUTH_CLIENT_ID`, `APP_SECRET_KEY`, `ADMIN_EMAILS`, `MEMBER_EMAILS`, `GEMINI_API_KEY`, and verified model slugs.
2. Sign in once to the dedicated admin `agy` profile (`~/.gemini-study-admin`).
3. Enable and start the systemd service:
   ```bash
   sudo systemctl enable --now study-studio.service
   ```
4. Route `study.cwright.esq` → `http://127.0.0.1:8080` and `artifacts.cwright.esq` → `http://127.0.0.1:8081` via Cloudflare Tunnel (see `ops/cloudflared-config.example.yml`).

## Development & Verification

```bash
cd ~/study-studio
.venv/bin/ruff check app tests wake-gate
node --check app/static/markdown.js && node --check app/static/app.js
.venv/bin/pytest -v
```

Rebuild the agent container image after changing `docker/agent.Dockerfile`:

```bash
docker build -f docker/agent.Dockerfile -t study-agent:latest .
```

Deploy after code updates (runs lint + tests, creates & finalizes the Sentry release with commits, restarts `study-studio.service`, and records the production deploy):

```bash
./ops/deploy.sh
```
