# Travel Planner

Collaborative, exploratory multi-stage travel workbench & offline pocket itinerary powered by Antigravity (`agy` in sandboxed Docker containers).

## Features
- **Wake Hub & Allowlist Auth:** Google Sign-In with host-only session cookies, live-reloading `ALLOWLIST_FILE`, and per-trip participant access managed by the admin.
- **Shared Trip Chat & Dual Billing:** One group AI thread per trip. Admin turns use the admin OAuth subscription (`~/.gemini-study-admin`); invited allowlist members use `GEMINI_API_KEY` with monthly usage tracking and optional caps.
- **4 Flexible Multi-Leg Stages:** Destinations → Flights & Transit → Accommodations → Schedule, supporting single-city or multi-stop itineraries.
- **7 Structured Native Templates:** Destination Shortlist, Multi-Leg Route Options, Flights & Transit Matrix, Stay & Neighborhood Board, Activities & Food Shortlist, Day-by-Day Plan Proposal, and Prep & Packing Checklist — with per-option & board-level comments, approvals, in-place AI updates, manual additions, Leaflet/OSM maps, and Admin decision locking.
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
