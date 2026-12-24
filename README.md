# Spending Tracker

Lightweight, privacy-first personal & LLC spending tracker and life-planning advisor backed by deterministic Python analytics, local Chase/Schwab CSV parsing, and sandboxed Antigravity (`agy`) containers.

## Features

- **Strict Per-User Isolation & Wake Hub Auth:** Google Sign-In with host-only session cookies, live-reloading `ALLOWLIST_FILE`, and per-user isolated SQLite & advisor workspaces.
- **100% Local CSV Ingestion & Smart Deduplication:**
  - Native parsers for **Chase Personal & Business (LLC) Checking**, **Chase Credit Cards**, **Schwab Checking**, **Schwab Brokerage Cash History**, and generic CSVs.
  - Occurrence-indexed fingerprinting preserves identical same-day charges while cleanly deduplicating overlapping quarterly/monthly downloads. Raw uploaded CSVs are discarded immediately after commit.
- **Clean Cashflow Model (No Quicken Bloat):**
  - Separates **Expenses** (`Personal` vs. a configurable Business/LLC label), **Taxes** (gross paid vs. refunds, excluded from living spend), **Transfers** (CC payments, brokerage draws, Personal ↔ LLC funding, and internal bank moves — auto-matched 1-to-1 across accounts and excluded from spend while reporting deduped **Net Brokerage Draws** and **Net LLC Funding**), **Income**, and **Refunds**.
  - Simple **`One-off / Extraordinary`** flag so dashboards and AI always report **Baseline Spend** alongside **Total Spend (incl. one-offs)**.
  - Interactive **Monthly Spend Trend** chart with clickable month-bar category drill-downs, compact server-sortable **Transactions** ledger, and searchable/sortable/paginated **Merchant Rules**.
- **Parallel Web-Enabled Helium Categorizer + Quick Triage:**
  - Runs saved merchant rules and transfer/tax heuristics on import (treating bank credit-card MCC categories only as hints rather than ground truth).
  - 1-click **AI Categorize Unknowns** fans out a parallel pool of low-thinking web-enabled `gemini-helium-low` workers over scrubbed unique merchant strings, saving persistent review suggestions in SQLite with an exact-match **Inspect rows** modal and keyboard-first searchable category picker.
  - Collapsible **Quick Triage** queue highlights remaining `Uncategorized` items plus opaque items (Checks, Zelle/Venmo, ATM) above a configurable threshold (default `$250`).
- **One-Way Read-Only Portfolio Planner Bridge & AI Finance Advisor:**
  - Pulls live investable net worth, Core vs. Legacy, tax buckets, fixed-income/cash runway, age, outside assets, and IPS notes from a sibling `portfolio-planner` instance over localhost (`GET /internal/context`).
  - Resizable left-side **AI Finance Advisor** with exact Python drill-downs over sanitized `/workspace/transactions.csv`, free-form **Life & Planning Notes**, and 1-click **Apply** proposal cards (`create_category`, `rename_category`, `create_rule`, `recategorize_transactions`, `flag_one_offs`, `update_life_notes`).

## Local Development

```bash
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"
cp .env.example .env
# For local HTTP testing you can set SPENDING_DEV_BYPASS_EMAIL=you@example.com
.venv/bin/python -m app.run_server
```

## Testing & Linting

```bash
.venv/bin/ruff check app tests
node --check app/static/markdown.js && node --check app/static/charts.js && node --check app/static/app.js
.venv/bin/pytest -v
```

## License

MIT — see [LICENSE](LICENSE).
