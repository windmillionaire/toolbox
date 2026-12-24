---
name: toolbox-customize
description: >-
  On-the-fly agent customization and extension skill for Personal Toolbox apps:
  adding custom bank/credit-card CSV parsers, categories, and business labels in
  Spending Tracker; adding custom brokerage CSV parsers in Portfolio Planner;
  tailoring Health Tracker / Focus Lab defaults; or scaffolding a 7th+ Toolbox
  app. Use whenever a user wants to adapt an app to their own banks, brokers,
  or personal workflow.
---

# Personal Toolbox — On-the-Fly Customization Skill

Follow [`docs/CUSTOMIZATION.md`](../../../docs/CUSTOMIZATION.md) so customizations stay **privacy-safe, test-backed, backed up automatically, and conflict-free on `git pull`**.

## Hard Privacy Rule for Financial CSVs

- **NEVER ask the user to paste raw bank or brokerage CSV rows into chat.**
- Instead, have the user save a sample CSV locally and run the offline structural inspector:
  ```bash
  ./setup.sh customize inspect-csv /path/to/sample.csv --json
  ```
  `inspect-csv` outputs **only** header column names, row count, preamble count, detected date format, sign convention (`single_signed` vs `split_debit_credit`), low-cardinality enum values (`Status`, `Type`, `Action`), and whether a built-in dialect already matches — zero real merchant names, account numbers, or dollar amounts.

## Upgrade-Safe Customization Hooks

### 1. Spending Tracker (`apps/spending-tracker`)
- **Non-code preferences:** Users can rename the Business/LLC scope (`llc_label` in Settings, e.g. `"Business"`, `"Side Hustle"`, `"Rental"`), customize categories, add merchant rules, and set the opaque review threshold directly in the UI or via SQLite/API without modifying code.
- **Custom Bank & Credit Card CSVs (drop-in hook):**
  - Write custom dialects into gitignored **`apps/spending-tracker/data/custom_parsers.py`** (automatically loaded by `apps/spending-tracker/app/parsers.py` before `generic_csv`, automatically backed up by `./setup.sh backup`, and zero `git pull` conflicts!).
  - Export any of:
    - `CUSTOM_CSV_DIALECTS`: list of `{"name": str, "match": callable(cols: set[str]) -> bool, "parse_row": callable(rec: dict[str, str]) -> dict | None}`
    - `CUSTOM_TRANSFER_PATTERNS`: list of compiled regexes or regex strings
    - `CUSTOM_MERCHANT_HINTS`: dict `{"personal": [(pattern, category_slug)], "llc": [(pattern, category_slug)]}`
    - `CUSTOM_NOISE_PREFIXES`: list of regex strings stripped during merchant normalization
  - Pay special attention to **sign conventions** (e.g., Amex and some cards export charges as *positive* numbers, whereas Spending Tracker expects expenses to be **negative** and payments/refunds **positive**!), pending-row filtering, and check-number extraction.
  - Always verify with synthetic test rows using `./setup.sh customize test-hooks --app spending --json` and `cd apps/spending-tracker && .venv/bin/pytest -v`.

### 2. Portfolio Planner (`apps/portfolio-planner`)
- Built-in parsers cover **Fidelity, Vanguard, Schwab, E\*TRADE**, and generic CSVs.
- For other brokerages (IBKR, Robinhood, Betterment, Wealthfront, Merrill, Empower, TIAA, TSP), inspect the structure with `./setup.sh customize inspect-csv <file> --json` and add a drop-in parser in gitignored **`apps/portfolio-planner/data/custom_broker_parsers.py`** exporting `CUSTOM_BROKER_CSV_PARSERS`.
- Verify with `./setup.sh customize test-hooks --app portfolio --json` and `cd apps/portfolio-planner && .venv/bin/pytest -v`.

### 3. Health Tracker & Focus Lab
- Most tailoring (custom context tags, daily habits, experiment ideas, medication schedules, profile notes) works directly in the UI or via AI Advisor 1-click proposals — no source edits needed.

### 4. Deeper Source Edits or Adding a 7th+ App
- If the user wants custom UI/feature changes beyond drop-in hooks, create a clean local branch (e.g., `git checkout -b custom/my-setup`) so `git pull` / rebase stays clean (and `./setup.sh backup` captures unpushed commits automatically!).
- When building a new 7th+ Toolbox app, pair this skill with **`toolbox-ux`** and **`toolbox-hosting`** and register the app in `catalog.json`, `KNOWN_SUITE_APPS`, and `portal/static/`.
