# Backup & Restore Guide (WAL-Safe SQLite + Uploads + Toolbox State)

All six Personal Toolbox apps store structured state in **SQLite using WAL mode** (`PRAGMA journal_mode = WAL`) plus persistent uploaded files (`lab-files/`, `statements/`, `topics/`, `trips/`) and any local drop-in parser hooks (`data/custom_*.py`).

Copying live SQLite WAL files with raw `rsync` can produce a torn or corrupt database if a write happens mid-copy. `./setup.sh backup` solves this safely with zero downtime.

## What Gets Backed Up

1. **Every enabled app's SQLite database (WAL-safe):** Snapshotted online via Python's `sqlite3.Connection.backup()`, verified with `PRAGMA integrity_check`, and hashed with SHA-256.
2. **Persistent user files & custom hooks:**
   - `study`: `data/users/*/topics/**`
   - `travel`: `data/trips/**`
   - `portfolio`: `data/users/*/statements/**`, `data/custom_*.py`
   - `spending`: `data/custom_*.py`
   - `health`: `data/users/*/lab-files/**`
   - `focus`: SQLite DB only (all persistent data is in SQLite)
   - Ephemeral directories (`workspace/`, `parse-jobs/`, `categorize-jobs/`, `gemini-state/`, `*.db-wal`, `*.db-shm`) are excluded automatically.
3. **Toolbox configuration & local repo overlay:**
   - Non-secret `.setup/` config, local allowlist JSONs (if using local allowlist mode), and `ops/generated/`.
   - `toolbox-git-overlay/`: current commit SHA, branch, `git diff` patch, and (when ahead of `origin`) a `git bundle` of any unpushed local commits.
4. **Secrets hygiene:** `.env` files (API keys, `APP_SECRET_KEY`s, bridge tokens) are **excluded by default**. Keep your API keys and OAuth client ID in your password manager (or export a passphrase-encrypted `.env` backup separately when needed).

---

## Recommended Setup on GCE: Private IAM-Locked Versioned GCS Bucket

Create a **dedicated private versioned bucket** (separate from any Wake Portal config bucket) from your GCP admin machine:

```bash
PROJECT_ID="YOUR_GCP_PROJECT"
BUCKET="gs://${PROJECT_ID}-toolbox-backups"
VM_SA="YOUR_VM_SERVICE_ACCOUNT@${PROJECT_ID}.iam.gserviceaccount.com"

# 1. Create a private, uniform-access bucket with object versioning enabled
gcloud storage buckets create "$BUCKET" \
  --project="$PROJECT_ID" \
  --location=us-central1 \
  --uniform-bucket-level-access \
  --public-access-prevention

gcloud storage buckets update "$BUCKET" --versioning

# 2. Keep 90 days of noncurrent object versions (protects against accidental deletes/corruption)
cat <<'EOF' > /tmp/toolbox-backup-lifecycle.json
{
  "rule": [
    {
      "action": {"type": "Delete"},
      "condition": {"daysSinceNoncurrentTime": 90, "isLive": false}
    }
  ]
}
EOF
gcloud storage buckets update "$BUCKET" --lifecycle-file=/tmp/toolbox-backup-lifecycle.json
rm -f /tmp/toolbox-backup-lifecycle.json

# 3. Grant the VM service account least-privilege object access on THIS bucket only
gcloud storage buckets add-iam-policy-binding "$BUCKET" \
  --member="serviceAccount:${VM_SA}" \
  --role="roles/storage.objectUser"
```

Then configure `.setup/backup.json` (or via `.setup/answers.json`):

```json
{
  "enabled": true,
  "backend": "gcs",
  "target": "gs://YOUR_GCP_PROJECT-toolbox-backups",
  "gcloud_account": "YOUR_VM_SERVICE_ACCOUNT@YOUR_GCP_PROJECT.iam.gserviceaccount.com",
  "encrypt": "none"
}
```

### Optional Client-Side Zero-Knowledge Encryption (`age`)

If you want financial and health backups encrypted **before** leaving your host (so not even bucket IAM admins can read them):

1. Install [`age`](https://github.com/FiloSottile/age) and generate a keypair on your personal laptop/password manager (do **not** store the private key on the server):
   ```bash
   age-keygen -o toolbox-backup-key.txt
   # Save toolbox-backup-key.txt in your password manager!
   # Copy ONLY the public key line (`age1...`) into .setup/backup.json:
   ```
2. Set `"encrypt": "age"` and `"age_recipient": "age1..."` in `.setup/backup.json`.
3. Every backup creates a timestamped `toolbox-backup-YYYYMMDDTHHMMSSZ.tar.gz.age` snapshot encrypted strictly with your public key.

---

## Alternative Backends (Home Server / VPS)

- **`rclone`** (Google Drive, Backblaze B2, Cloudflare R2, S3): `"backend": "rclone"`, `"target": "gdrive:toolbox-backups"`.
- **`rsync`** (SSH NAS / second Linux box): `"backend": "rsync"`, `"target": "backup@nas.local:/volume1/toolbox-backups"`.
- **`local`** (attached USB drive / local snapshot dir): `"backend": "local"`, `"target": "/mnt/backup/toolbox"`.

---

## Automated Scheduling (Including Auto-Sleeping VMs)

On an auto-sleeping GCE VM, a regular 3 AM cron job rarely runs because the VM is asleep overnight. Toolbox solves this two ways:

1. **`suite-backup.timer` (`Persistent=true`):** Runs daily and automatically catches up shortly after boot if a scheduled run was missed while asleep.
2. **Pre-shutdown backup hook in `host/devbox-idle-shutdown`:** Right before powering off after 45 min idle, `devbox-idle-shutdown` calls `/usr/local/bin/toolbox-pre-shutdown-backup` (`--if-changed`). If no DB or file changed since the last backup, it exits in <1 second; if you logged transactions, labs, or notes, it snapshots and syncs to GCS right before sleeping.

---

## Commands: Run, Check Status, and Restore

```bash
# Run an immediate backup now
./setup.sh backup --json

# Only upload if DBs/files changed since last successful run
./setup.sh backup --if-changed --json

# Inspect last backup timestamp, sizes, and integrity status
./setup.sh backup status --json

# Dry-run restore (verifies manifest SHA-256 checksums & SQLite integrity without touching live data)
./setup.sh restore --from gs://YOUR_GCP_PROJECT-toolbox-backups --dry-run

# Restore a single app (stops service, saves .pre-restore-<ts> copy, restores DB + files, restarts)
./setup.sh restore --from gs://YOUR_GCP_PROJECT-toolbox-backups --app spending

# Restore an age-encrypted archive
./setup.sh restore --from /path/to/toolbox-backup-*.tar.gz.age --age-identity /path/to/toolbox-backup-key.txt
```
