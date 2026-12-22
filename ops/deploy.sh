#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ -f .env ]; then
  # Read optional Sentry deploy settings without exporting full .env
  SENTRY_ENVIRONMENT="${SENTRY_ENVIRONMENT:-$(grep -E '^SENTRY_ENVIRONMENT=' .env | tail -n1 | cut -d= -f2- || true)}"
  SENTRY_ORG="${SENTRY_ORG:-$(grep -E '^SENTRY_ORG=' .env | tail -n1 | cut -d= -f2- || true)}"
fi

ENV_NAME="${SENTRY_ENVIRONMENT:-production}"
ORG="${SENTRY_ORG:-}"
VERSION="study-studio@$(git rev-parse --short HEAD)"

echo "==> Running checks for ${VERSION}..."
.venv/bin/ruff check app installer tests wake-gate
node --check app/static/markdown.js
node --check app/static/app.js
.venv/bin/pytest -q

if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "WARNING: uncommitted changes exist in working tree; release ${VERSION} references HEAD." >&2
fi

if [ -n "${ORG}" ] && command -v sentry >/dev/null 2>&1; then
  echo "==> Creating Sentry release ${VERSION}..."
  sentry release create "${ORG}/${VERSION}" \
    --project study-studio-backend \
    --project study-studio-frontend

  echo "==> Associating commits from git history..."
  sentry release set-commits "${ORG}/${VERSION}" --local

  echo "==> Finalizing release..."
  sentry release finalize "${ORG}/${VERSION}"
elif [ -n "${ORG}" ]; then
  echo "WARNING: sentry CLI not found; skipping release creation." >&2
fi

echo "==> Restarting study-studio.service..."
sudo systemctl restart study-studio.service
sleep 2
systemctl is-active study-studio.service
curl -fsS http://127.0.0.1:8080/healthz >/dev/null
curl -fsS http://127.0.0.1:8081/healthz >/dev/null

if [ -n "${ORG}" ] && command -v sentry >/dev/null 2>&1; then
  echo "==> Recording ${ENV_NAME} deploy for ${VERSION}..."
  sentry release deploy "${ORG}/${VERSION}" "${ENV_NAME}"
fi

echo "==> Deploy complete: ${VERSION} (${ENV_NAME})"
