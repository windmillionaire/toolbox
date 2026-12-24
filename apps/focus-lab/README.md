# Focus Lab

Personal notebook for logging timestamped focus, mood, energy, activity, and medication observations, running 7-day habit experiments, and analyzing patterns with a resizable AI Advisor sidebar.

## Features

- **Health-Tracker Tabbed Workbench (`Log`, `Experiments & Playbook`, `Patterns`, `Meds, Tags & Profile`, `Doctor Summary`):**
  - **Log:** Pinned active 7-day experiment + inline **Log now** capture (`Focus`, `Mood`, `Energy`, `Medication`, editable context tags, `Doing right now`, `Quick note`) with automatic server timestamps and daily timeline.
  - **Experiments & Playbook:** Manage active, proven Playbook, shelved, and archived interventions; pick from the 30-idea deck (`Effort: Low / Medium / High`) or save custom / Advisor-proposed ideas.
  - **Patterns:** Med vs. No-Med comparison (including per-medication rows, hours to wearing-off/crash, and protein/caffeine splits), 14-day SVG trend chart, time-of-day averages, activity breakdown, and context tag correlations.
  - **Meds, Tags & Profile:** Edit/restore context chips, promote recurring note/activity suggestions with 1 tap, manage medications/supplements, and save profile notes.
  - **Doctor Summary:** Printable/copyable clinical summary synced with the top-bar timeframe selector.
- **Collapsible Resizable AI Advisor Sidebar:**
  - Runs Python over `/workspace/focus_snapshot.json` (raw timestamped entries, activities, medications, tags, and experiments) and emits 1-click proposals to add context tags, add Lab deck ideas, or start/update experiments.

## Local Development & Tests

```bash
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"
cp .env.example .env
.venv/bin/ruff check app tests
node --check app/static/markdown.js && node --check app/static/offline_queue.js && node --check app/static/charts.js && node --check app/static/app.js && node --check app/static/sw.js
.venv/bin/pytest -v
```
