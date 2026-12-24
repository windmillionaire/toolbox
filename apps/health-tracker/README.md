# Health Tracker

Privacy-first personal health quick-tracker, screenshot & bloodwork PDF extractor, lag-aware correlation explorer, **Habits & Experiments** tracker, and sandboxed AI Health Advisor (`agy`).

## Features

- **Strict Per-User Isolation & Wake Hub Auth:** Google Sign-In with host-only session cookies, live-reloading `ALLOWLIST_FILE`, and per-user isolated SQLite & advisor workspaces.
- **Hybrid Desktop Workbench + Offline Mobile PWA:**
  - Installable PWA (`manifest.json` + `sw.js`) with an IndexedDB offline/asleep capture queue so you can fire off text logs or pasted phone screenshots even when the host server is asleep behind Wake Hub, syncing automatically once awake.
- **Universal Omni-Log + Screenshot & Lab PDF Extraction:**
  - Dump freeform text (`"French dip sandwich, afternoon latte, half hour walk, BP 128/82"`) and/or drag-and-drop, paste, or attach screenshots and lab PDFs.
  - Scrubs PII (SSN, phone, email, MRN, DOB) before sending PDF text to a lightweight multimodal `gemini-helium-low` worker that extracts qualitative tags, rough editable ballpark estimates (kcal, protein, fiber, sodium, caffeine/alcohol timing, active minutes), vitals, and bloodwork/lab panels (collection date, numeric & qualitative results, reference ranges, flags, and clinical notes) — auto-purging non-lab screenshots immediately after extraction while offering opt-in retention for lab reports.
- **Habits & Experiments (Proven, Active, Archived):**
  - Full lifecycle: run an N-of-1 experiment under **Active**, graduate winners into **Proven** habits with automatic **Regression Watch** drift alerts, and keep dead ends in **Archived** so the AI Advisor won't keep re-suggesting them.
  - Pinned **Daily Habits** strip with 1-tap check-offs and automatic detection from your Omni-Log (`no_caffeine_after_13`, `walk_30m`, `no_alcohol`, etc.).
- **Medications, Labs, Correlations & 90-Day Doctor Summary:**
  - Daily and weekly (specific weekday) medication/supplement schedules with chart change markers and 1-tap check-in ratings.
  - Responsive **Lab Results** table with panel names, reference ranges, clinical notes, qualitative values, and saved PDF links.
  - Sample-size-guarded lag-aware correlations (e.g., late caffeine → sleep, walks/sodium → next-morning BP) and interactive SVG charts.
  - Resizable left-side **AI Health Advisor** running Python over `/workspace` with 1-click **Apply** proposal cards (`start_experiment`, `graduate_intervention`, `add_doctor_question`, `update_health_notes`, `add_med_regimen`), urgent BP safety alerts (`≥180/120`), 1-click **Weekly Reviews**, and a printable **90-Day Doctor Visit Summary**.

## Local Development

```bash
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"
cp .env.example .env
# For local HTTP testing you can set HEALTH_DEV_BYPASS_EMAIL=you@example.com
.venv/bin/python -m app.run_server
```

## Testing & Linting

```bash
.venv/bin/ruff check app tests
node --check app/static/markdown.js && node --check app/static/offline_queue.js && node --check app/static/charts.js && node --check app/static/app.js && node --check app/static/sw.js
.venv/bin/pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
