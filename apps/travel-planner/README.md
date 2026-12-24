# Travel Planner

Collaborative, exploratory multi-stage travel workbench & offline pocket itinerary powered by Antigravity (`agy` in sandboxed Docker containers).

## Features
- **Wake Hub & Allowlist Auth:** Google Sign-In with host-only session cookies, live-reloading `ALLOWLIST_FILE` (including monthly token/USD caps and Auto model defaults), and per-trip participant access managed by the admin.
- **Shared Trip Chat & Dual Billing:** One group AI thread per trip. Admin turns use the admin OAuth subscription (`~/.gemini-study-admin`); invited allowlist members use `GEMINI_API_KEY` with monthly usage tracking and live per-member / app-wide caps.
- **4 Flexible Multi-Leg Stages:** Destinations → Flights & Transit → Stays → Schedule, supporting single-city or multi-stop itineraries.
- **7 Structured Native Templates + Confirmed Plans:** Exploratory comparison boards with 3-way voting (**Yes / Maybe / No**), per-option & board-level comments, inline **Ask AI** prompts, Leaflet/OSM maps, and direct confirmed-plan ingestion (`plan_updates.json`, auto-applied for admins and queued for 1-click admin approval for other participants).
- **Offline Pocket Itinerary (`/plan`):** Installable PWA + Service Worker that caches trips and confirmation PDFs/screenshots locally and falls back cleanly when offline or when the host VM is asleep behind Wake Hub.

## Local Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env
# Edit .env with your Google OAuth Client ID, APP_SECRET_KEY, and GEMINI_API_KEY
.venv/bin/python -m app.run_server
```

## Testing & Linting

```bash
.venv/bin/pytest -v
.venv/bin/ruff check app tests
```

## License

MIT — see [LICENSE](LICENSE).
