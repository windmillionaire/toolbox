from __future__ import annotations

import json
import re
from typing import Any

_PROPOSAL_FENCE_RE = re.compile(
    r"```spending-proposal[ \t]*(?:\r?\n|\s*)(.*?)\s*```",
    re.DOTALL | re.IGNORECASE,
)
_JSON_ARRAY_FENCE_RE = re.compile(r"```(?:json)?\s*\n(\[.*?\])\n```", re.DOTALL)


def build_categorize_chunk_prompt(
    *,
    merchants: list[dict[str, Any]],
    categories: list[dict[str, Any]],
) -> str:
    """Build a crisp, fast prompt for a web-enabled gemini-helium-low categorizer worker."""
    personal_cats = [c for c in categories if c.get("entity_scope") == "personal"]
    llc_cats = [c for c in categories if c.get("entity_scope") == "llc"]

    p_lines = "\n".join(f"- `{c['slug']}`: {c['name']}" for c in personal_cats)
    l_lines = "\n".join(f"- `{c['slug']}`: {c['name']}" for c in llc_cats)
    items_json = json.dumps(merchants, indent=2)

    return f"""You are a fast, pragmatic transaction categorizer. Classify each unique merchant group below into one of the user's broad categories.

## Rules
1. Broad buckets are preferred (e.g. Amazon/Target -> `shopping`, generic restaurants -> `dining`, streaming/SaaS/ebooks/AI subscriptions like Vudu/Kobo/Claude.ai -> `entertainment` for Personal or `llc_software` for LLC). Note: `source_category` comes from noisy bank MCC codes (e.g. Chase tags Vudu as `Bills & Utilities` and Claude.ai as `Shopping`) — judge primarily from the actual merchant name, not `source_category`.
2. Respect `entity_scope` (`personal` uses Personal category slugs; `llc` uses LLC category slugs).
3. If an entry is clearly an internal account transfer, credit card payment, Schwab brokerage transfer, or owner transfer, set `flow_kind` to `"transfer"` and `category_slug` to `""`.
4. If an entry is clearly a federal/state income/estimated/franchise tax payment, set `flow_kind` to `"tax"` and `category_slug` to `""`.
5. If an entry is clearly payroll/salary/interest/client revenue, set `flow_kind` to `"income"` and `category_slug` to `""`.
6. Otherwise set `flow_kind` to `"expense"` (or `"refund"` if all samples are positive credit card returns) and pick the best matching `category_slug`.
7. **Web Search:** For well-known brands or obvious names, classify immediately WITHOUT searching. ONLY use web search for genuinely cryptic vendor/ACH names you do not recognize (e.g. an unfamiliar LLC vendor or cryptic local business name). Keep lookups brief.
8. If an item is completely opaque (like a bare Check #1042 / `CHECK PAID`, generic `ELECTRONIC WITHDRAWAL`, generic Zelle/Venmo to a person's name, wire, or bare ATM withdrawal), pick `"misc"` (or `"llc_other"` for LLC) with `"confidence": "low"`, `"rule_pattern": ""`, and `"save_rule": false` so the user can review it in Quick Triage.
9. Provide a short, clean `rule_pattern` (substring that safely matches ONLY this specific merchant in future monthly CSV imports without false positives — NEVER a generic rail or word like `"CHECK PAID"`, `"ELECTRONIC WITHDRAWAL"`, `"ACH DEBIT"`, `"ZELLE"`, `"WIRE"`, `"PAYMENT"`, or `"PURCHASE"`). Set `"save_rule": true` only when the pattern is specific to a real merchant/payee.

## Personal Category Slugs
{p_lines}

## LLC Category Slugs
{l_lines}

## Merchant Groups to Classify
```json
{items_json}
```

## Required Output Format
Return ONLY a single fenced JSON array (no extra prose outside the fence):
```json
[
  {{
    "merchant_key": "EXACT_KEY_FROM_INPUT",
    "clean_name": "Readable Merchant Name",
    "flow_kind": "expense",
    "category_slug": "dining",
    "rule_pattern": "MERCHANT SUBSTRING",
    "save_rule": true,
    "confidence": "high",
    "reason": "Short 5-10 word rationale"
  }}
]
```
"""


def extract_categorize_json(text: str) -> list[dict[str, Any]]:
    """Extract the classified merchant array from a Helium worker response."""
    if not text:
        return []
    matches = _JSON_ARRAY_FENCE_RE.findall(text)
    candidates = list(reversed(matches))
    # Fallback: try outermost [...] slice
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for raw in candidates:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict) and item.get("merchant_key")]
        except json.JSONDecodeError:
            continue
    return []


def build_advisor_prompt(
    *,
    user_message: str,
    overview: dict[str, Any],
    all_time_overview: dict[str, Any],
    accounts: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    user_settings: dict[str, Any],
    portfolio_context: dict[str, Any] | None,
    client_context: dict[str, Any] | None,
) -> str:
    """Build a crisp, grounded system+user prompt for the sandboxed AI Finance Advisor."""
    kpis = overview.get("kpis") or {}
    split = overview.get("entity_split") or {}
    p_split = split.get("personal") or {}
    l_split = split.get("llc") or {}
    llc_lbl = (user_settings.get("llc_label") or "LLC").strip() or "LLC"
    llc_desc = f"{llc_lbl} (LLC)" if llc_lbl.upper() != "LLC" else "LLC"

    acct_lines = [
        f"- {a['name']} ({a['institution']}, {a['account_type']}, scope={a['entity_scope']}): "
        f"{a.get('tx_count', 0)} txs ({a.get('first_tx_date') or '—'} to {a.get('last_tx_date') or '—'})"
        for a in accounts
    ]
    cat_lines = [
        f"- {c['name']} ({c['entity_scope']}): ${c['total_usd']:,.0f} "
        f"({c['share_pct']:.1f}%, baseline ${c['baseline_usd']:,.0f}, one-offs ${c['one_off_usd']:,.0f}, {c['tx_count']} txs)"
        for c in (overview.get("categories") or [])[:25]
    ]
    month_lines = [
        f"- {m['month']}: total ${m['total_usd']:,.0f} (baseline ${m['baseline_usd']:,.0f}, one-off ${m['one_off_usd']:,.0f} | personal ${m['personal_usd']:,.0f}, {llc_lbl} ${m['llc_usd']:,.0f} | taxes ${m['tax_usd']:,.0f})"
        for m in (overview.get("monthly_trend") or [])[-18:]
    ]
    merchant_lines = [
        f"- {m['merchant_name']} ({m['category_name']}, {m['entity_scope']}): ${m['total_usd']:,.0f} ({m['tx_count']} txs)"
        for m in (overview.get("top_merchants") or [])[:12]
    ]

    # Portfolio Planner live read-only bridge block + implied withdrawal rates
    portfolio_block = ""
    if portfolio_context and portfolio_context.get("found"):
        tot_inv = float(portfolio_context.get("total_investable_usd") or 0.0)
        core_inv = float(portfolio_context.get("core_investable_usd") or tot_inv)
        leg_inv = float(portfolio_context.get("legacy_value_usd") or 0.0)
        fi_cash = float(portfolio_context.get("fixed_income_and_cash_usd") or 0.0)
        life = portfolio_context.get("life_context") or {}
        other_inc = float(life.get("other_annual_income_usd") or 0.0)

        # Annualized spend metrics from current overview window
        active_m = max(1, int(overview.get("active_months") or 1))
        ann_personal_base = round((float(p_split.get("baseline_usd") or 0.0) / active_m) * 12.0, 2)
        ann_llc_total = round((float(l_split.get("total_usd") or 0.0) / active_m) * 12.0, 2)
        ann_combined_base = round(ann_personal_base + ann_llc_total, 2)
        ann_combined_total = round(
            ((float(p_split.get("total_usd") or 0.0) + float(l_split.get("total_usd") or 0.0)) / active_m) * 12.0,
            2,
        )

        wr_lines = []
        if tot_inv > 0:
            for lbl, spend_yr in (
                ("Personal Baseline only", ann_personal_base),
                (f"Personal Baseline + {llc_lbl}", ann_combined_base),
                ("Combined Total (incl. one-offs)", ann_combined_total),
            ):
                if spend_yr > 0:
                    net_draw = max(0.0, spend_yr - other_inc)
                    wr_tot = net_draw / tot_inv * 100.0
                    wr_core = (net_draw / core_inv * 100.0) if core_inv > 0 else 0.0
                    runway_s = f", FI+Cash runway {fi_cash / net_draw:.1f} yrs" if net_draw > 0 and fi_cash > 0 else ""
                    wr_lines.append(
                        f"  - {lbl} (${spend_yr:,.0f}/yr -> ${net_draw:,.0f}/yr net of ${other_inc:,.0f} other income): "
                        f"{wr_tot:.2f}% of Total Investable ({wr_core:.2f}% of Core){runway_s}"
                    )

        tb_lines = [
            f"  - {tb['label']}: ${tb['value_usd']:,.0f} ({tb['pct']:.1f}%)"
            for tb in (portfolio_context.get("tax_buckets") or [])
        ]
        alloc_lines = [
            f"  - {a['name']}: {a['actual_pct']:.1f}% (${a['actual_usd']:,.0f}, target {a['target_pct']:.1f}%)"
            for a in (portfolio_context.get("leaf_allocations") or [])
        ]
        out_assets = life.get("outside_assets") or []
        out_lines = [
            f"  - {o['name']} ({o.get('category', 'other')}): est. ${float(o.get('estimated_value_usd') or 0):,.0f}, debt ${float(o.get('debt_usd') or 0):,.0f}"
            for o in out_assets
        ]
        sample_warn = " [NOTE: Portfolio Planner currently has SAMPLE demo data loaded]" if portfolio_context.get("is_sample_portfolio") else ""

        portfolio_block = (
            f"\n## Live Portfolio Planner Context (Read-Only, as of {portfolio_context.get('as_of_date') or 'latest'}){sample_warn}\n"
            f"- Total Investable Portfolio: ${tot_inv:,.0f} (Manageable Core: ${core_inv:,.0f}; Legacy/Attrition-Only: ${leg_inv:,.0f})\n"
            f"- Fixed-Income + Cash Sleeve: ${fi_cash:,.0f}\n"
            f"- Combined Net Worth (incl. ${float(life.get('net_outside_equity_usd') or 0):,.0f} net outside equity): ${float(life.get('combined_net_worth_usd') or tot_inv):,.0f}\n"
            + (f"- Current Age: {life['current_age']}\n" if life.get("current_age") is not None else "")
            + (f"- Portfolio Planner Target Annual Spending: ${float(life['annual_spending_usd']):,.0f}/yr\n" if life.get("annual_spending_usd") else "")
            + (f"- Other Annual Income (from Portfolio Planner): ${other_inc:,.0f}/yr\n" if other_inc > 0 else "")
            + (f"- IPS Notes: {life['ips_notes']}\n" if life.get("ips_notes") else "")
            + ("- Tax Buckets:\n" + "\n".join(tb_lines) + "\n" if tb_lines else "")
            + ("- Asset Allocation:\n" + "\n".join(alloc_lines) + "\n" if alloc_lines else "")
            + ("- Outside Assets:\n" + "\n".join(out_lines) + "\n" if out_lines else "")
            + ("- Implied Withdrawal Rates (annualized from active window):\n" + "\n".join(wr_lines) + "\n" if wr_lines else "")
        )
    else:
        portfolio_block = "\n## Portfolio Planner Context\n- Not connected (no live portfolio summary available).\n"

    life_notes = (user_settings.get("life_notes") or "").strip()
    notes_block = f"\n## User's Life & Planning Notes\n{life_notes or '(none set yet)'}\n"

    cat_slug_ref = ", ".join(f"{c['slug']} ({c['entity_scope']})" for c in categories)
    active_tab = (client_context or {}).get("active_tab", "overview")

    return f"""You are a candid, sharp personal Finance & Life-Planning Advisor inside Spending Tracker.
You help the user understand where their money is going (Personal living expenses vs. {llc_desc} vs. Taxes & Transfers) and answer practical life-planning questions with exact arithmetic.
Never guess or hallucinate totals — rely on the verified summary below and run Python against `/workspace/transactions.csv` or `/workspace/spending_state.json` whenever the user asks about specific merchants, date ranges, categories, trends, or custom scenarios! Note briefly that your analysis is personal financial modeling, not licensed tax/legal/investment advice.

## Active Dashboard Window: {overview.get('timeframe_label')} ({overview.get('date_from')} to {overview.get('date_to')}, {overview.get('active_months')} active months, scope={overview.get('scope')})
- Active UI Tab: {active_tab}
- Total Transactions in DB (all-time): {all_time_overview.get('total_all_transactions', 0)} (all-time range: {all_time_overview.get('date_from')} to {all_time_overview.get('date_to')})
- **Baseline Spend (ex one-offs & taxes):** ${kpis.get('baseline_spend_usd', 0):,.2f} (${kpis.get('monthly_baseline_avg_usd', 0):,.0f}/mo · annualized ${kpis.get('annualized_baseline_usd', 0):,.0f}/yr)
- **One-Off / Extraordinary Spend:** ${kpis.get('one_off_spend_usd', 0):,.2f}
- **Total Spend (Baseline + One-offs, ex taxes):** ${kpis.get('total_spend_usd', 0):,.2f} (${kpis.get('monthly_total_avg_usd', 0):,.0f}/mo · annualized ${kpis.get('annualized_total_usd', 0):,.0f}/yr)
- **Taxes Paid (tracked separately):** ${kpis.get('taxes_usd', 0):,.2f} net (gross paid ${kpis.get('taxes_paid_gross_usd', 0):,.0f}, refunds ${kpis.get('tax_refunds_usd', 0):,.0f})
- **Income Recorded:** ${kpis.get('income_usd', 0):,.2f}
- **Net Schwab Draw (deduped transfers):** ${kpis.get('net_schwab_draw_usd', 0):+,.2f} (draws ${kpis.get('schwab_draws_usd', 0):,.0f}: personal ${kpis.get('schwab_draws_personal_usd', 0):,.0f}, {llc_lbl} ${kpis.get('schwab_draws_llc_usd', 0):,.0f} vs contributions ${kpis.get('schwab_contributions_usd', 0):,.0f})
- **Net {llc_lbl} Funding (deduped transfers):** ${kpis.get('net_llc_funding_usd', 0):+,.2f} (from brokerage ${kpis.get('llc_from_brokerage_usd', 0):+,.0f}, from personal ${kpis.get('llc_from_personal_usd', 0):+,.0f})
- **Personal vs. {llc_lbl} Split (same window):**
  - Personal: total ${p_split.get('total_usd', 0):,.0f} (baseline ${p_split.get('baseline_usd', 0):,.0f}, one-offs ${p_split.get('one_off_usd', 0):,.0f}, taxes ${p_split.get('tax_usd', 0):,.0f})
  - {llc_lbl}: total ${l_split.get('total_usd', 0):,.0f} (baseline ${l_split.get('baseline_usd', 0):,.0f}, one-offs ${l_split.get('one_off_usd', 0):,.0f}, taxes ${l_split.get('tax_usd', 0):,.0f})
- **Uncategorized in window:** {kpis.get('uncategorized_count', 0)} txs (${kpis.get('uncategorized_usd', 0):,.0f})

### Accounts
{chr(10).join(acct_lines) if acct_lines else '(No accounts yet)'}

### Spending by Category ({overview.get('scope')}, {overview.get('timeframe_label')})
{chr(10).join(cat_lines) if cat_lines else '(No categorized spend in window)'}

### Monthly Trend
{chr(10).join(month_lines) if month_lines else '(No monthly history yet)'}

### Top Merchants
{chr(10).join(merchant_lines) if merchant_lines else '(None)'}
{portfolio_block}{notes_block}
## Workspace Files for Exact Queries
- `/workspace/transactions.csv`: All user transactions (sanitized — columns: `id,tx_date,account_name,entity_scope,flow_kind,transfer_subtype,amount_usd,merchant_name,merchant_key,category_slug,category_name,is_one_off,is_opaque,memo,raw_description`). Run Python whenever answering "how much did I spend on X?" or filtering across months/merchants!
- `/workspace/spending_state.json`: Full structured summary including accounts, categories, rules, and live Portfolio Planner context.

## Optional 1-Click Apply Proposals
When the user asks you to clean up data, create/rename a category, create a merchant rule, recategorize transactions, flag one-offs, or save a life-planning note, emit one or more fenced `spending-proposal` JSON blocks at the end of your reply. Valid `proposal_type` values:
1. `"create_category"`:
   `{{"proposal_type": "create_category", "title": "...", "summary": "...", "payload": {{"name": "Gifts & Support", "entity_scope": "personal|llc", "color": "#65a30d", "slug": "gifts_support", "tx_ids": ["tx_..."], "merchant_keys": []}}}}`
   (Keep category buckets broad and pragmatic; `tx_ids` / `merchant_keys` are optional and let you create the category AND move matching transactions into it in a single click.)
2. `"rename_category"`:
   `{{"proposal_type": "rename_category", "title": "...", "summary": "...", "payload": {{"category_slug": "giving", "new_name": "Gifts & Personal Support", "color": ""}}}}`
3. `"create_rule"`:
   `{{"proposal_type": "create_rule", "title": "...", "summary": "...", "payload": {{"pattern": "SUBSTRING", "match_type": "contains", "account_scope": "any|personal|llc", "clean_merchant": "Optional Clean Name", "category_slug": "slug", "flow_kind": "expense|tax|transfer|income|refund", "entity_scope": "", "is_one_off": null, "apply_to_existing": true}}}}`
4. `"recategorize_transactions"`:
   `{{"proposal_type": "recategorize_transactions", "title": "...", "summary": "...", "payload": {{"tx_ids": ["tx_..."], "merchant_keys": [], "category_slug": "slug", "flow_kind": "expense", "entity_scope": "", "is_one_off": null, "memo": ""}}}}`
5. `"flag_one_offs"`:
   `{{"proposal_type": "flag_one_offs", "title": "...", "summary": "...", "payload": {{"tx_ids": ["tx_..."], "is_one_off": true, "memo": "Optional note"}}}}`
6. `"update_life_notes"`:
   `{{"proposal_type": "update_life_notes", "title": "...", "summary": "...", "payload": {{"mode": "append|replace", "notes": "Concise bullet(s) to save"}}}}`

Valid category slugs: {cat_slug_ref}

## User Question
{user_message}
"""


def extract_proposals_from_response(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip ```spending-proposal``` fenced blocks from assistant markdown and return parsed proposals."""
    proposals: list[dict[str, Any]] = []
    valid_types = {
        "create_category",
        "rename_category",
        "create_rule",
        "recategorize_transactions",
        "flag_one_offs",
        "update_life_notes",
    }

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(1).strip()
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return match.group(0)
        items = obj if isinstance(obj, list) else [obj]
        kept_any = False
        for item in items:
            if not isinstance(item, dict):
                continue
            ptype = str(item.get("proposal_type") or "").strip()
            if ptype not in valid_types:
                continue
            payload = item.get("payload")
            if not isinstance(payload, dict):
                continue
            proposals.append(
                {
                    "proposal_type": ptype,
                    "title": str(item.get("title") or ptype.replace("_", " ").title()).strip()[:140],
                    "summary": str(item.get("summary") or "").strip()[:400],
                    "payload": payload,
                }
            )
            kept_any = True
        return "" if kept_any else match.group(0)

    cleaned = _PROPOSAL_FENCE_RE.sub(_replace, text or "").strip()
    return cleaned, proposals


class StreamingProposalSanitizer:
    """Strips ```<fence_tag> ... ``` blocks and partial opening fences from live SSE streams."""

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str) -> None:
        self.fence_tag = fence_tag.strip().lower()
        self._marker = f"```{self.fence_tag}"
        escaped = re.escape(self.fence_tag)
        self._complete_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{))[\s\S]*?```",
            re.IGNORECASE,
        )
        self._open_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{|$))",
            re.IGNORECASE,
        )
        self._raw = ""
        self._emitted_len = 0
        self._last_event: tuple[bool, int, tuple[str, ...]] = (False, 0, ())

    @classmethod
    def _peek_title(cls, block: str) -> str:
        m = cls._TITLE_RE.search(block)
        if not m:
            return ""
        try:
            return str(json.loads(f'"{m.group(1)}"')).strip()
        except json.JSONDecodeError:
            return m.group(1).strip()

    def _sanitize(self, *, is_final: bool = False) -> tuple[str, dict[str, Any] | None]:
        titles: list[str] = []
        pending = 0
        building = False

        def _strip_complete(match: re.Match[str]) -> str:
            nonlocal pending
            pending += 1
            t = self._peek_title(match.group(0))
            if t:
                titles.append(t)
            return ""

        cleaned = self._complete_re.sub(_strip_complete, self._raw)
        open_m = self._open_re.search(cleaned)
        if open_m:
            tail = cleaned[open_m.start():]
            t = self._peek_title(tail)
            if t:
                titles.append(t)
            cleaned = cleaned[: open_m.start()]
            building = True
            pending += 1
        elif not is_final:
            lower = cleaned.lower()
            max_len = min(len(self._marker), len(cleaned))
            for k in range(max_len, 0, -1):
                if self._marker.startswith(lower[-k:]):
                    cleaned = cleaned[: len(cleaned) - k]
                    if k >= min(6, len(self._marker)):
                        building = True
                    break

        ev_sig = (building or pending > 0, pending, tuple(titles))
        proposal_event: dict[str, Any] | None = None
        if ev_sig[0] and ev_sig != self._last_event:
            self._last_event = ev_sig
            proposal_event = {
                "building": True,
                "count": max(1, pending),
                "titles": list(titles),
            }
        return cleaned, proposal_event

    def feed_chunk(self, chunk: str) -> tuple[str, dict[str, Any] | None]:
        """Incremental mode: returns (safe_delta_text, proposal_building_event_or_None)."""
        if not chunk:
            return "", None
        self._raw += chunk
        safe, event = self._sanitize(is_final=False)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta, event

    def flush_chunk(self) -> str:
        """Incremental mode end-of-stream flush for any non-proposal held-back backticks."""
        safe, _ = self._sanitize(is_final=True)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta

    def feed_snapshot(self, accumulated: str) -> tuple[str, dict[str, Any] | None]:
        """Cumulative mode: returns (safe_accumulated_text, event_or_None)."""
        self._raw = accumulated or ""
        return self._sanitize(is_final=False)
