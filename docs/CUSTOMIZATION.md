# Customizing Personal Toolbox On the Fly (With Your AI Agent)

Personal Toolbox is intentionally built to be **tailored to your life by an AI coding assistant** — without leaking private financial data into chat transcripts and without creating painful `git pull` merge conflicts later.

## The Two Customization Layers

1. **Zero-code preferences (UI / Settings / AI Advisor proposals):**
   - Business/LLC label (`llc_label` in Spending Tracker Settings — rename `"LLC"` to `"Business"`, `"Freelance"`, `"Rental"`, etc.), categories, merchant rules, opaque review threshold, Portfolio asset targets & IPS notes, Health daily habits & med schedules, Focus context tags & experiment ideas.
2. **Upgrade-safe drop-in Python hooks (gitignored under `apps/<app>/data/`):**
   - Custom bank & credit card CSV parsers for Spending Tracker (`apps/spending-tracker/data/custom_parsers.py`)
   - Custom brokerage CSV parsers for Portfolio Planner (`apps/portfolio-planner/data/custom_broker_parsers.py`)
   - Because these live inside gitignored `data/`, **`git pull` never conflicts** and **`./setup.sh backup` backs them up automatically** alongside your SQLite databases!

---

## Step 1: Privacy-Safe CSV Structure Inspection (Never Paste Statements into Chat)

When adding a bank, credit card, or brokerage CSV that isn't built in (e.g., Amex, Capital One, Bank of America, Wells Fargo, Citi, Apple Card, Discover, Mercury, Ramp, IBKR, Robinhood, Betterment, TIAA, TSP):

1. Download a CSV export to a local path on your machine.
2. Have your AI assistant run the **offline structural inspector**:
   ```bash
   ./setup.sh customize inspect-csv /path/to/export.csv --json
   ```
3. `inspect-csv` prints **only** structural metadata — zero merchant names, zero account numbers, zero dollar amounts:
   - Header row index, preamble line count, and exact normalized column names
   - Detected date format(s) (`MM/DD/YYYY`, `YYYY-MM-DD`, `DD/MM/YYYY`, etc.)
   - Amount layout (`single_signed`, `split_debit_credit`, `split_withdrawal_deposit`) and positive/negative sign counts
   - Low-cardinality enum column values (`Status`, `Type`, `Action`, `Category`)
   - Whether a built-in Spending Tracker or Portfolio Planner dialect already matches

---

## Step 2: Customizing Spending Tracker (`apps/spending-tracker/data/custom_parsers.py`)

Built-in dialects already handle **Chase Credit Card**, **Chase Personal/Business Checking**, **Schwab Checking**, **Schwab Brokerage Cash**, and a **generic fallback**.

To add native support for your own banks or credit cards, your assistant creates `apps/spending-tracker/data/custom_parsers.py` exporting any of these optional symbols:

```python
"""Local custom bank/card CSV parsers for Spending Tracker (gitignored & backed up)."""
from __future__ import annotations

import re
from app.parsers import parse_date, parse_money


def _match_amex(cols: set[str]) -> bool:
    return {"date", "description", "amount"}.issubset(cols) and (
        "card member" in cols or "extended details" in cols
    )


def _parse_amex_row(rec: dict[str, str]) -> dict | None:
    tx_date = parse_date(rec.get("date", ""))
    raw_amt = parse_money(rec.get("amount"))
    if not tx_date or raw_amt is None:
        return None
    # Amex exports charges as POSITIVE and payments/credits as NEGATIVE;
    # Spending Tracker expects expenses NEGATIVE and inflows POSITIVE:
    return {
        "tx_date": tx_date,
        "posted_date": tx_date,
        "raw_description": rec.get("description", ""),
        "amount_usd": round(-raw_amt, 2),
        "source_category": rec.get("category", ""),
        "source_type": "",
        "memo": rec.get("extended details", ""),
        "check_number": "",
    }


CUSTOM_CSV_DIALECTS = [
    {"name": "amex_card", "match": _match_amex, "parse_row": _parse_amex_row},
]

# Optional extra bank-specific transfer/CC-payment keywords
CUSTOM_TRANSFER_PATTERNS = [
    re.compile(r"(?i)\b(amex\s+epayment|autopay\s+payment\s*-\s*thank\s+you)\b"),
]

# Optional extra merchant prefixes to strip before normalization
CUSTOM_NOISE_PREFIXES = [
    r"^APLPAY\s+",
]

# Optional extra deterministic merchant -> category hints
CUSTOM_MERCHANT_HINTS = {
    "personal": [
        (re.compile(r"(?i)\b(local\s+co-?op)\b"), "groceries"),
    ],
    "llc": [],
}
```

Validate your custom hooks and run Spending Tracker's tests:

```bash
./setup.sh customize test-hooks --app spending --json
(cd apps/spending-tracker && .venv/bin/pytest -v)
```

---

## Step 3: Customizing Portfolio Planner (`apps/portfolio-planner/data/custom_broker_parsers.py`)

Built-in parsers handle **Fidelity**, **Vanguard**, **Schwab**, **E\*TRADE**, and generic CSVs. To add another brokerage (e.g. Interactive Brokers, Robinhood, Betterment, Merrill, Empower, TIAA, TSP), create `apps/portfolio-planner/data/custom_broker_parsers.py` exporting `CUSTOM_BROKER_CSV_PARSERS`:

```python
"""Local custom brokerage CSV parsers for Portfolio Planner (gitignored & backed up)."""
from __future__ import annotations

from typing import Any


def parse_my_broker(raw_bytes: bytes, filename: str) -> dict[str, Any] | None:
    """Return a parsed statement dict matching parse_csv_statement(), or None if not this broker."""
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    if "MyBroker Header Marker" not in text[:500]:
        return None
    # Return {"institution": "MyBroker", "statement_date": ..., "accounts": [...], "warnings": [...]}
    ...


CUSTOM_BROKER_CSV_PARSERS = [parse_my_broker]
```

Validate with:
```bash
./setup.sh customize test-hooks --app portfolio --json
(cd apps/portfolio-planner && .venv/bin/pytest -v)
```

---

## Step 4: Deeper Source Customizations & Adding a 7th+ App

If you want to customize UI views, charts, prompts, or build a brand-new 7th app:
1. Create a local git branch (`git checkout -b custom/my-toolbox`) so upstream updates rebase cleanly — `./setup.sh backup` automatically snapshots any unpushed local commits/diffs in `toolbox-git-overlay/`.
2. Have your AI assistant follow `.agents/skills/toolbox-ux/SKILL.md` and `.agents/skills/toolbox-hosting/SKILL.md` so your customizations stay 100% consistent with Editorial Jewel styling, the `⊞` Suite Switcher, autofill suppression, and localhost-only cookie isolation.
