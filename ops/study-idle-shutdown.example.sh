#!/usr/bin/env bash
# Optional: install to /usr/local/sbin/study-idle-shutdown (chmod 0755)
# with ops/study-idle-shutdown.{service,timer}.example to auto-stop a cloud VM when idle.
set -euo pipefail

STATE_FILE="/run/study-idle-count"
IDLE_LIMIT="${STUDY_IDLE_LIMIT:-9}"          # 9 x 5 min = 45 minutes idle
BOOT_GRACE_SEC="${STUDY_BOOT_GRACE_SEC:-900}" # 15 minutes after boot
DATA_ACTIVITY_FILE="${STUDY_DATA_ACTIVITY_FILE:-}"

uptime_sec=$(awk '{printf "%d", $1}' /proc/uptime)
if [ "$uptime_sec" -lt "$BOOT_GRACE_SEC" ]; then
  echo 0 > "$STATE_FILE"
  exit 0
fi

if [ -e /run/study-no-autostop ] || compgen -G "/home/*/.no-autostop" >/dev/null; then
  echo 0 > "$STATE_FILE"
  exit 0
fi

is_busy() {
  if [ -n "$(ss -Htn state established '( sport = :22 or sport = :80 or sport = :443 )' 2>/dev/null)" ]; then
    return 0
  fi
  if [ -n "$(find /run/study-studio/last-active ${DATA_ACTIVITY_FILE:+"$DATA_ACTIVITY_FILE"} -type f -mmin -10 -print -quit 2>/dev/null)" ]; then
    return 0
  fi
  if docker ps --filter 'name=^study-run-' --format '{{.ID}}' 2>/dev/null | grep -q .; then
    return 0
  fi
  if pgrep -x 'agy|gcloud|pytest|make' >/dev/null 2>&1; then
    return 0
  fi
  if awk '$2 > 0.30 { exit 0 } { exit 1 }' /proc/loadavg; then
    return 0
  fi
  return 1
}

if is_busy; then
  echo 0 > "$STATE_FILE"
  exit 0
fi

count=0
if [ -f "$STATE_FILE" ]; then
  count=$(cat "$STATE_FILE" 2>/dev/null || echo 0)
fi
count=$((count + 1))
echo "$count" > "$STATE_FILE"

if [ "$count" -ge "$IDLE_LIMIT" ]; then
  logger -t study-idle-shutdown "Idle for $((count * 5)) minutes; powering off."
  /usr/bin/systemctl poweroff
fi
