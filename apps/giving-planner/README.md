# Giving Planner

Private, self-hosted Donor-Advised Fund (DAF) & charitable giving planner in the Personal Toolbox suite.

## Highlights

- **Drop-In Schwab Charitable / DAFgiving360 & Brokerage CSV Import:** Multi-file local import for Grant History CSVs, Contribution History CSVs (automatically handling placeholder `01/01/2001` dates on journaled securities), DAF Positions CSVs (auto-creating balance checkpoints & pool allocations), Schwab Brokerage charitable share transfers, generic CSVs with interactive column mapping, and optional gitignored `data/custom_parsers.py` hooks.
- **Live IRS Form 990 Lookup (Keyless):** Searches and caches multi-year filings from ProPublica Nonprofit Explorer API v2 (revenue, functional expenses, officer compensation, net assets, and months of operating reserves).
- **Effectiveness Audits Beyond Overhead %:** Structured 5-axis rubric (Evidence & Outcomes, Cost-Effectiveness, Room for More Funding, Financial Health & Transparency, Personal Alignment), staleness radar for unreviewed legacy orgs, and local annual report / 990 PDF uploads.
- **Cause Allocation & Grant Slate Planner:** Target vs. Actual allocation bars across custom cause buckets, DAF inflow-vs-grant payout pacing, appreciated-stock capital gains avoided estimates, and interactive Grant Slate drafting.
- **Optional Portfolio Planner Bridge & Sandboxed AI Giving Advisor:** Optional read-only localhost bridge to `portfolio-planner` (`GET /internal/context`), plus a sandboxed `agy` AI Giving Advisor with live web research, exact Python arithmetic, and zero-leak ```` ```giving-proposal ```` 1-click actions.

## Running Locally

```bash
cd apps/giving-planner
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
GIVING_DEV_BYPASS_EMAIL=demo@example.com .venv/bin/python -m app.run_server
```
