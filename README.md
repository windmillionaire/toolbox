# Study Studio

Self-hosted Research & Study Studio backed by sandboxed `agy` containers.

## Architecture

- **Main Studio app** (`127.0.0.1:8080` → `https://study.example.com`): FastAPI app with Google Identity Services sign-in, email allowlist, SQLite storage, phone-friendly upload pipeline (including HEIC → JPEG auto-conversion and EXIF orientation fix), SSE streaming agent turns, first-class practice tests, per-topic study levels, and artifact gallery.
- **Isolated Artifact Preview server** (`127.0.0.1:8081` → `https://artifacts.example.com`): Serves generated interactive HTML study artifacts and topic `uploads/` from a separate origin with HMAC-signed tokens and strict CSP so untrusted JS inside an artifact cannot access the main session cookie or APIs.
- **Sandboxed Agent Runner** (`study-agent:latest` on `study_sandbox_net`): Runs each `agy` turn inside an unprivileged container (`--cap-drop=ALL`, `--security-opt=no-new-privileges`, 2 GiB RAM / 1.5 CPU) whose firewall (`ops/setup-firewall.sh`) blocks cloud metadata (`169.254.0.0/16`) and all RFC1918/host-bridge ranges.
- **Auth modes**:
  - `ADMIN_AUTH_MODE=api_key` (simplest): both `admin` and `member` sessions use `GEMINI_API_KEY` (e.g. Google AI Studio / Ultra developer credits) with `"modelProvider": "gemini"` and isolated per-user `~/.gemini` state.
  - `ADMIN_AUTH_MODE=antigravity`: `admin` emails mount `ADMIN_GEMINI_DIR` (default `~/.gemini-study-admin`) for a dedicated Antigravity CLI login, while `member` emails use `GEMINI_API_KEY`.
- **Wake Gate (`wake-gate/` + `worker/`)**: Optional Cloud Run + Cloudflare Worker sleep/wake layer so a cloud VM can auto-stop after inactivity and wake cleanly on demand after Google Sign-In allowlist verification.

## Quick Setup

1. Copy `.env.example` to `.env` (`chmod 600 .env`) and fill in `STUDY_ORIGIN`, `ARTIFACT_ORIGIN`, `GOOGLE_OAUTH_CLIENT_ID`, `APP_SECRET_KEY`, `ADMIN_EMAILS`, `MEMBER_EMAILS`, and `GEMINI_API_KEY`.
2. Build the sandboxed agent container matching your host user's UID/GID:
   ```bash
   docker build \
     --build-arg HOST_UID=$(id -u) \
     --build-arg HOST_GID=$(id -g) \
     -f docker/agent.Dockerfile \
     -t study-agent:latest .
   ```
3. Install and enable the sandbox firewall and app systemd services using `ops/study-sandbox-firewall.service.example` and `ops/study-studio.service.example`:
   ```bash
   sudo systemctl enable --now study-sandbox-firewall.service study-studio.service
   ```
4. Route `study.example.com` → `http://127.0.0.1:8080` and `artifacts.example.com` → `http://127.0.0.1:8081` via Cloudflare Tunnel (see `ops/cloudflared-config.example.yml`) or another reverse proxy.

## Development & Verification

```bash
.venv/bin/ruff check app tests wake-gate
node --check app/static/markdown.js && node --check app/static/app.js
.venv/bin/pytest -v
```

Rebuild the agent container image after changing `docker/agent.Dockerfile`:

```bash
docker build \
  --build-arg HOST_UID=$(id -u) \
  --build-arg HOST_GID=$(id -g) \
  -f docker/agent.Dockerfile \
  -t study-agent:latest .
```

Deploy after code updates (runs lint + tests, restarts `study-studio.service`, and optionally records a Sentry release/deploy when `SENTRY_ORG` is set):

```bash
./ops/deploy.sh
```

## License

MIT License — see [LICENSE](LICENSE).
