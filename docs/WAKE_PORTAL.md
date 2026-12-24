# Optional Wake Portal, Cloudflare Worker & VM Host Sync

If you host Personal Toolbox on an **always-on home mini PC or VPS**, you do **not** need this layer — use local allowlists (`./setup.sh users`) and Cloudflare Tunnel directly.

If you host Toolbox on an **on-demand GCE VM** that auto-stops after idle inactivity to minimize cloud costs, deploy the three companion components included in this repository:

- **`portal/` (Cloud Run):** Always-on FastAPI service behind `https://wake.example.com` providing Google Sign-In, a user-filtered app chooser with live `/healthz` probes, zero-friction auto-wake (`/?next=<app>`), super-admin allowlist editor (`/admin` backed by versioned GCS `apps.json`), and pull-only `/internal/allowlists` (`ETag` + `SYNC_TOKEN`).
- **`worker/` (Cloudflare Worker):** Routes all app hostnames in `APP_ROUTES`, passes traffic straight through when awake, and redirects HTTP `530` HTML `GET` requests to `WAKE_URL?next=<appKey>` when asleep.
- **`host/` (GCE VM glue):**
  - `host/allowlist_sync.py` + `wake-hub-sync.{service,timer}`: Pulls `/internal/allowlists` on boot and every 30s, atomically writing `/var/lib/wake-hub/allowlists/<app>.json` (`0600`).
  - `host/devbox-idle-shutdown` + `devbox-idle-shutdown.{service,timer}`: Powers off after 45 min idle (watching `/run/*/last-active`, sandbox Docker containers, SSH, active backups, and load) with an optional pre-shutdown `--if-changed` backup hook.

---

## 1. Create a Private Versioned GCS Bucket for `apps.json`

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

## 2. Deploy `portal/` to Cloud Run

Root `Dockerfile` and `.dockerignore` package **only** `portal/` so source deploys from the monorepo root remain fast and minimal:

```bash
APP_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
SYNC_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(32))')

gcloud run deploy wake-hub \
  --project=YOUR_PROJECT \
  --region=us-central1 \
  --source=. \
  --service-account=YOUR_WAKE_SA@YOUR_PROJECT.iam.gserviceaccount.com \
  --allow-unauthenticated \
  --set-env-vars="PUBLIC_ORIGIN=https://wake.example.com,HUB_TITLE=Toolbox Hub,GOOGLE_OAUTH_CLIENT_ID=YOUR_CLIENT_ID,SUPER_ADMIN_EMAILS=you@gmail.com,GCS_BUCKET=YOUR_PROJECT-wake-hub,GCS_OBJECT=apps.json,VM_PROJECT=YOUR_PROJECT,VM_ZONE=us-central1-a,VM_INSTANCE=devbox,APP_SECRET_KEY=${APP_SECRET_KEY},SYNC_TOKEN=${SYNC_TOKEN}"
```

*(For production, consider storing `APP_SECRET_KEY` and `SYNC_TOKEN` in Secret Manager and passing `--set-secrets`.)*

## 3. Deploy `worker/` to Cloudflare

`./setup.sh --agent` generates `ops/generated/worker-deploy.sh` with the exact `APP_ROUTES` for your enabled apps, or run directly:

```bash
cd worker
npm install
CLOUDFLARE_ZONE=example.com \
WAKE_URL=https://wake.example.com/ \
APP_ROUTES='{"study.example.com":"study","travel.example.com":"travel","portfolio.example.com":"portfolio","spending.example.com":"spending","health.example.com":"health","focus.example.com":"focus"}' \
npm run deploy
```

## 4. Install Allowlist Sync & Idle Auto-Shutdown on the GCE VM

```bash
sudo install -m 0755 host/allowlist_sync.py /usr/local/bin/wake-hub-sync
sudo install -m 0755 host/devbox-idle-shutdown /usr/local/sbin/devbox-idle-shutdown
sudo mkdir -p /etc/wake-hub
sudo tee /etc/wake-hub/sync.env >/dev/null <<'EOF'
WAKE_HUB_URL=https://wake.example.com
SYNC_TOKEN=SAME_SYNC_TOKEN_AS_CLOUD_RUN
EOF
sudo chmod 0600 /etc/wake-hub/sync.env
sudo chown YOUR_USER:YOUR_USER /etc/wake-hub/sync.env

sed "s/YOUR_USER/$(id -un)/g" host/wake-hub-sync.service | sudo tee /etc/systemd/system/wake-hub-sync.service >/dev/null
sudo cp host/wake-hub-sync.timer /etc/systemd/system/wake-hub-sync.timer
sudo cp host/devbox-idle-shutdown.service /etc/systemd/system/devbox-idle-shutdown.service
sudo cp host/devbox-idle-shutdown.timer /etc/systemd/system/devbox-idle-shutdown.timer
sudo systemctl daemon-reload
sudo systemctl enable --now wake-hub-sync.timer devbox-idle-shutdown.timer
sudo systemctl start wake-hub-sync.service
```
