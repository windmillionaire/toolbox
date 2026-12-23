# Portfolio Planner

Private, self-hosted asset allocation, tax-aware rebalancing, and What-If / flyer sizing workbench backed by deterministic Python analytics and sandboxed Antigravity (`agy`) containers.

## Features

- **Strict Per-User Isolation & Wake Hub Auth:** Google Sign-In with host-only session cookies, live-reloading `ALLOWLIST_FILE`, and per-user isolated SQLite & statement workspaces (matching `study-studio`).
- **Privacy-First Statement Ingestion & Dated Snapshots:**
  - Drag-and-drop brokerage CSVs (Fidelity, Vanguard, Schwab, E*TRADE, generic) parse **100% locally** without touching an LLM.
  - Digital brokerage PDFs extract text locally and automatically scrub SSNs, routing numbers, phones, emails, street addresses, and full account numbers (keeping last 4 digits as `****1234`) before passing to sandboxed `agy`.
  - Every import lands in a staged **Review & Confirm** table with automatic total-balance reconciliation and an optional one-click **purge raw file** toggle, committing to dated per-account snapshots.
- **Customizable Targets, Look-Through Splits & Guardrails:**
  - Flat or nested asset-class buckets (including an optional capped **Flyers / Individual Stocks** sleeve).
  - Weighted look-through splits per holding (e.g., Target Retirement / balanced funds split across US Equity / Intl Equity / Bonds; equivalent broker funds roll up cleanly).
  - Configurable drift bands (absolute ±% / relative ±%), flyer sleeve cap, single-stock cap, sector cap, and Investment Policy Statement (IPS) notes.
- **Statement-First + On-Demand Live Market Data & Treasury Yields:** Reconciles to broker statements by default, with a one-click **Refresh Prices** toggle (pluggable `TIINGO_API_KEY` primary provider with automatic `yfinance` fallback for delayed quotes, 3-year weekly return/volatility/drawdown analytics, and ETF overlap), plus free official U.S. Treasury nominal & TIPS daily yield curves (`home.treasury.gov`).
- **Legacy / Attrition-Only Holdings, DAF Gifting & Auto-Rebalancing Accounts:**
  - Tag low-basis concentrated holdings as **Legacy / Attrition-Only** (carved out of Manageable Core targets & flyer caps by default, never auto-sold, preferred for tax-free **DAF** charitable gifting + Cash-Swap rebalancing and cash withdrawals, with automatic carry-forward across future statement snapshots).
  - Mark managed/robo accounts as **Auto-Rebalancing** so they count toward total allocation and drift without receiving manual buy/sell actions.
  - Auto-classifies individual US Treasury CUSIPs by maturity into Short-Term / Intermediate-Term / TIPS sleeves and prefers trimming liquid bond ETFs before individual CUSIPs.
- **Tax-Aware Rebalance Planner & Persistent Execution To-Do List:**
  - Toggle **Buy-Only (Cash Flow)**, **Tax-Advantaged-Only**, and **Full Tax-Aware** modes (Cash → IRA/401k/Roth → Taxable loss harvesting / lowest-gain LTCG lots, with per-holding short-term `<1 yr` overrides and 30-day wash-sale callouts).
  - Broker-grouped checklist with estimated shares, per-item remove/edit controls, multi-day check-off tracking, execution notes, and one-click **Apply Completed Trades as Interim Snapshot**.
- **What-If / Flyer Sizing Lab + Resizable AI Advisor Sidebar:**
  - Interactive sizing slider for speculative ideas, funding-source selection, indirect ETF & sector overlap breakdown, historical portfolio volatility/correlation impact, concrete upside/downside dollar stress tests, and one-click **Add to Action To-Do List**.
  - Drag-resizable left-side **AI Portfolio Advisor** with saved thread history, screenshot/file attachments, clipboard table-to-Markdown pasting from brokerage web UIs, live tool-step activity feedback, and 1-click **Apply** proposals for targets, policy/IPS notes, classifications, What-If setups, and checklist additions/edits/removals.
- **Review Cadence & `.ics` Calendar Reminders:** Quarterly / Semi-Annual / Annual cadence tracker with stale-statement badges and downloadable recurring `.ics` calendar reminders pointing directly to the app URL.

## Local Development

```bash
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"
cp .env.example .env
# Edit .env (for local HTTP testing you can set PORTFOLIO_DEV_BYPASS_EMAIL=you@example.com)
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
