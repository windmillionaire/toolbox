# Wake Hub

Multi-app **VM wake gate, personalized app chooser, super-admin allowlist manager, Cloudflare Worker router, and host sync glue** for a single on-demand GCE VM serving multiple apps over Cloudflare Tunnel.

## What's Inside

- **`portal/` (Cloud Run):** Always-on FastAPI service behind `https://wake.example.com`:
  - Google Sign-In with host-only 14-day `wake_hub_session` cookie (strictly isolated from app cookies).
  - **User-filtered Chooser (`/`):** Multi-app users and super admins land on a chooser showing live VM and per-app health status (server-side `/healthz` probes — no CORS needed on hosted apps) without automatically booting the VM. Clicking an app card wakes the VM and redirects once healthy.
  - **Zero-friction auto-wake:** Requests redirected from the Cloudflare Worker (`/?next=<app>`) and single-app non-super-admin users auto-wake the VM and redirect straight into their app.
  - **Allowlist Admin (`/admin`):** Locked strictly to `SUPER_ADMIN_EMAILS`. Edit apps and per-app `admins` / `members` stored in a private versioned GCS bucket (`apps.json`) — even while the VM is asleep.
  - **Pull-only Sync API (`/internal/allowlists`):** Authenticated with a shared `SYNC_TOKEN` and `ETag` (`304 Not Modified`) so the VM never needs write permissions to GCS or Cloud Run.
- **`worker/` (Cloudflare Worker):** Routes any number of app hostnames (configured via `APP_ROUTES`), passes traffic straight through when the tunnel is online, and redirects HTTP `530` HTML navigations to `WAKE_URL?next=<appKey>`.
- **`host/` (GCE VM glue):**
  - `allowlist_sync.py` + `wake-hub-sync.{service,timer}`: Standard-library Python script that pulls `/internal/allowlists` on boot and every 30s and atomically writes `/var/lib/wake-hub/allowlists/<app>.json`.
  - `devbox-idle-shutdown` + systemd timer: Generalized multi-app idle auto-shutdown watching `/run/*/last-active`, sandbox containers, SSH sessions, and system load.
  - `cloudflared-config.example.yml`: Multi-app Cloudflare Tunnel ingress template.

---

## Local Development & Verification

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

.venv/bin/ruff check portal host tests
.venv/bin/pytest -v
node --check portal/static/app.js && node --check portal/static/admin.js

# Worker tests
cd worker && npm install && npm test
```

---

## Deploying to GCP + Cloudflare + GCE VM

### 1. Create a private versioned GCS bucket

```bash
gcloud storage buckets create gs://YOUR_PROJECT-wake-hub \
  --project=YOUR_PROJECT \
  --location=us-central1 \
  --uniform-bucket-level-access

gcloud storage buckets update gs://YOUR_PROJECT-wake-hub --versioning
```

Grant your Cloud Run service account:
- `roles/storage.objectAdmin` on `gs://YOUR_PROJECT-wake-hub`
- `compute.instances.get` + `compute.instances.start` on your GCE VM

### 2. Deploy `portal/` to Cloud Run

```bash
APP_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
SYNC_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(32))')

gcloud run deploy wake-hub \
  --project=YOUR_PROJECT \
  --region=us-central1 \
  --source=. \
  --service-account=YOUR_WAKE_SA@YOUR_PROJECT.iam.gserviceaccount.com \
  --allow-unauthenticated \
  --set-env-vars="PUBLIC_ORIGIN=https://wake.example.com,HUB_TITLE=Wake Hub,GOOGLE_OAUTH_CLIENT_ID=YOUR_CLIENT_ID,SUPER_ADMIN_EMAILS=you@gmail.com,GCS_BUCKET=YOUR_PROJECT-wake-hub,GCS_OBJECT=apps.json,VM_PROJECT=YOUR_PROJECT,VM_ZONE=us-central1-a,VM_INSTANCE=devbox,APP_SECRET_KEY=${APP_SECRET_KEY},SYNC_TOKEN=${SYNC_TOKEN}"
```

*(For production, consider storing `APP_SECRET_KEY` and `SYNC_TOKEN` in Secret Manager and passing `--set-secrets`.)*

### 3. Deploy `worker/` to Cloudflare

```bash
cd worker
npm install
CLOUDFLARE_ZONE=example.com \
WAKE_URL=https://wake.example.com/ \
APP_ROUTES='{"study.example.com":"study","app2.example.com":"app2"}' \
npm run deploy
```

### 4. Install allowlist sync + idle shutdown on the GCE VM

```bash
sudo install -m 0755 host/allowlist_sync.py /usr/local/bin/wake-hub-sync
sudo mkdir -p /etc/wake-hub
sudo tee /etc/wake-hub/sync.env >/dev/null <<'EOF'
WAKE_HUB_URL=https://wake.example.com
SYNC_TOKEN=SAME_SYNC_TOKEN_AS_CLOUD_RUN
EOF
sudo chmod 0600 /etc/wake-hub/sync.env
sudo chown YOUR_USER:YOUR_USER /etc/wake-hub/sync.env

sed "s/YOUR_USER/$(id -un)/g" host/wake-hub-sync.service | sudo tee /etc/systemd/system/wake-hub-sync.service >/dev/null
sudo cp host/wake-hub-sync.timer /etc/systemd/system/wake-hub-sync.timer
sudo systemctl daemon-reload
sudo systemctl enable --now wake-hub-sync.timer
sudo systemctl start wake-hub-sync.service
```

Then point each hosted app at its synced file (e.g. `ALLOWLIST_FILE=/var/lib/wake-hub/allowlists/study.json`).

---

## License

MIT — see [LICENSE](LICENSE).
