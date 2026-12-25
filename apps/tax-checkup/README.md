# Tax Checkup

Private, self-hosted Federal + California + New York / NYC 1040 tax planning workbench in the Personal Toolbox suite.

## Highlights

- **Deterministic Federal + CA + NY / NYC Tax Engine (`2025`, `2026`, `2027`):** Exact pure-Python calculations for ordinary brackets, LTCG/qualified dividend stacking, NIIT (3.8%), Additional Medicare Tax (0.9%), OBBBA 2026+ SALT cap ($40,400 with $505k MAGI phasedown), 0.5%-of-AGI itemized charitable floor, 35% top-bracket itemized cap, CA `540`/`540NR` (+ 1% Behavioral Health tax, uncapped CA SDI info, CA itemized reduction), and NY `IT-201`/`IT-203` (+ Form `IT-196` clawbacks, NYC resident tax, and NYC Non-Primary Residence / Pied-à-Terre surcharge tracker).
- **CA → NYC Transition & Residency Audit Shield:** Part-year `540NR` + `IT-203` income splitter, CA vs. NY day counter (183-day statutory residency alert), "Clean Break" proof checklist, NYC primary-residence exemption tracker, and split Federal/CA/NY quarterly safe-harbor `.ics` reminders.
- **Itemizer & DAF Bunching Lab:** Connects read-only over localhost to **Giving Planner** (`:8150`), **Portfolio Planner** (`:8100`), and **Spending Tracker** (`:8110`) to compare annual giving vs. bunching 2–3 years of appreciated stock into a DAF pre-move (CA) vs. post-move (NYC).
- **Single-Member Hobby LLC Shield:** Verifies $0 gross LLC inflows against Spending Tracker, keeps a documented federal-exclusion note, and tracks California Form 568 / $800 minimum franchise tax & SOS cancellation deadlines vs. NY `IT-204-LL`.
- **PII-Safe Document Radar & Sandboxed AI Tax Advisor:** Scrubs SSNs, EINs, routing/account numbers, DOBs, and street addresses 100% locally before field extraction, never mounts raw tax PDFs into the sandbox container, and supports zero-leak ```` ```tax-proposal ```` 1-click actions.

## Running Locally

```bash
cd apps/tax-checkup
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
TAX_DEV_BYPASS_EMAIL=demo@example.com .venv/bin/python -m app.run_server
```
