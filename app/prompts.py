from __future__ import annotations

import json
import re
from typing import Any

from app.privacy import is_cusip_symbol

_PROPOSAL_FENCE_RE = re.compile(r"```portfolio-proposal\s*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*\n(\{.*?\})\n```", re.DOTALL)


class StreamingProposalSanitizer:
    """Strips ```<fence_tag> ... ``` blocks and partial opening fences from live SSE streams."""

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str = "portfolio-proposal") -> None:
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
            tail = cleaned[open_m.start() :]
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
        """Incremental mode (Portfolio): returns (safe_delta_text, proposal_building_event_or_None)."""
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


def build_advisor_prompt(
    *,
    user_message: str,
    overview: dict[str, Any],
    policy: dict[str, Any],
    target_buckets: list[dict[str, Any]],
    active_plan: dict[str, Any] | None,
    client_context: dict[str, Any] | None,
    attachments: list[dict[str, Any]] | None = None,
    treasury_curve: dict[str, Any] | None = None,
) -> str:
    """Build a crisp, grounded prompt giving the sandboxed advisor exact deterministic portfolio numbers."""
    alloc_lines = []
    for b in overview.get("leaf_allocations", []):
        flag = f" [{b['status'].upper()}]" if b.get("breached") else ""
        alloc_lines.append(
            f"- {b['name']} (slug={b['slug']}, id={b['id']}): "
            f"actual {b['actual_pct']:.2f}% (${b['actual_usd']:,.0f}) vs target {b['target_pct']:.1f}% "
            f"(drift {b['drift_pct']:+.2f}% / ${b['drift_usd']:+,.0f}){flag}"
        )

    tax_lines = [
        f"- {tb['label']}: ${tb['value_usd']:,.0f} ({tb['pct']:.1f}%)"
        for tb in overview.get("tax_buckets", [])
    ]

    all_holdings = overview.get("holdings", [])
    holdings_by_acct: dict[str, list[dict[str, Any]]] = {}
    for h in all_holdings:
        key = str(h.get("account_id") or h.get("account_name") or "Account")
        holdings_by_acct.setdefault(key, []).append(h)

    acct_lines = []
    holding_sections: list[str] = []
    total_listed = 0
    max_inline_holdings = 150

    for a in overview.get("accounts", []):
        auto_tag = " [AUTO-REBALANCING — included in totals/drift, excluded from manual buys/sells]" if a.get("is_auto_rebalancing") else ""
        acct_lines.append(
            f"- {a['name']} ({a['institution']}, {a['tax_bucket']}, id={a['id']}): "
            f"${a['total_value_usd']:,.0f}, as-of {a['as_of_date'] or 'none'}, {a['holdings_count']} holdings{auto_tag}"
        )
        acct_h = sorted(
            holdings_by_acct.pop(a["id"], a.get("holdings") or []),
            key=lambda h: float(h.get("effective_value_usd") or 0.0),
            reverse=True,
        )
        if acct_h:
            sec_lines = [f"#### {a['name']} ({a['tax_bucket']}, id={a['id']}{', AUTO-REBALANCING' if a.get('is_auto_rebalancing') else ''})"]
            for h in acct_h:
                if total_listed >= max_inline_holdings:
                    sec_lines.append("- _(Additional smaller holdings available in `/workspace/portfolio_state.json`)_")
                    break
                total_listed += 1
                gain_txt = ""
                if h.get("unrealized_gain_usd") is not None:
                    gain_txt = f", G/L {h['unrealized_gain_usd']:+,.0f} ({h['tax_lot_assumption']})"
                splits_txt = ", ".join(f"{s['bucket_name']} {s['weight_pct']:.0f}%" for s in h.get("splits", []))
                legacy_tag = ""
                if h.get("rebalance_policy") == "attrition_only":
                    legacy_tag = " [LEGACY/ATTRITION-ONLY" + (" · DAF PRIORITY]" if h.get("daf_priority") else "]")
                elif h.get("daf_priority"):
                    legacy_tag = " [DAF PRIORITY]"
                is_ind_bond = is_cusip_symbol(h.get("ticker", ""))
                bond_tag = " [INDIVIDUAL BOND]" if is_ind_bond else ""
                label = (
                    f"{h['ticker']} ({h['name']})"
                    if (is_ind_bond and h.get("name"))
                    else (h["ticker"] or h["name"])
                )
                sec_lines.append(
                    f"- {label}: ${float(h.get('effective_value_usd') or 0):,.0f}{gain_txt} [{splits_txt}]{bond_tag}{legacy_tag}"
                )
            holding_sections.append("\n".join(sec_lines))

    # Fallback if overview["holdings"] had entries without matching overview["accounts"]
    for leftovers in holdings_by_acct.values():
        for h in sorted(leftovers, key=lambda x: float(x.get("effective_value_usd") or 0.0), reverse=True):
            if total_listed >= max_inline_holdings:
                break
            total_listed += 1
            holding_sections.append(
                f"- {h.get('ticker') or h.get('name')} in {h.get('account_name', 'Account')}: ${float(h.get('effective_value_usd') or 0):,.0f}"
            )

    guardrail_lines = [
        f"- {g['label']}: {g['status'].upper()} ({g['detail']})" for g in overview.get("guardrails", [])
    ]

    whatif_block = ""
    if client_context and client_context.get("whatif"):
        whatif_block = (
            "\n## Active What-If Lab State (Live UI)\n"
            + json.dumps(client_context["whatif"], indent=2)[:2800]
        )

    plan_block = ""
    if active_plan:
        plan_actions = active_plan.get("actions") or []
        done = sum(1 for a in plan_actions if a.get("is_completed"))
        total = len(plan_actions)
        item_lines = []
        for a in plan_actions:
            st = "DONE" if a.get("is_completed") else "OPEN"
            side = str(a.get("action") or "buy").upper()
            acct_lbl = f"{a.get('institution') or ''} {a.get('account_name') or ''}".strip() or "Account"
            note_part = f" | user note: {a['notes']}" if a.get("notes") else ""
            item_lines.append(
                f"- [{st}] id={a['id']} | {side} {a.get('ticker')} ${float(a.get('amount_usd') or 0):,.2f} "
                f"in {acct_lbl} ({a.get('tax_bucket')}) — {a.get('rationale') or ''} "
                f"[{a.get('tax_note') or 'no tax note'}]{note_part}"
            )
        plan_block = (
            f"\n## Active Execution To-Do Checklist: {active_plan['title']} "
            f"({active_plan['mode']}, {done}/{total} completed, plan_id={active_plan['id']})\n"
            + ("\n".join(item_lines) if item_lines else "(Checklist currently empty)")
            + "\n"
        )

    attach_block = ""
    if attachments:
        files_list = "\n".join(
            f"- `/workspace/{att['relpath']}` (uploaded as `{att.get('filename', att['relpath'])}`)"
            for att in attachments
            if att.get("relpath")
        )
        if files_list:
            attach_block = (
                "\n## User-Attached Files for This Message\n"
                "Inspect these files directly before replying:\n" + files_list + "\n"
            )

    curve_block = ""
    if treasury_curve and treasury_curve.get("available"):
        nom = treasury_curve.get("nominal_par_yields_pct") or {}
        real = treasury_curve.get("tips_real_yields_pct") or {}
        be = treasury_curve.get("breakeven_inflation_pct") or {}
        nom_s = ", ".join(f"{k}: {v:.2f}%" for k, v in nom.items())
        real_s = ", ".join(f"{k}: {v:.2f}%" for k, v in real.items())
        be_s = ", ".join(f"{k}: {v:.2f}%" for k, v in be.items())
        curve_block = (
            f"\n### Official U.S. Treasury Benchmark Yields (as of {treasury_curve.get('as_of_date') or 'latest'}, home.treasury.gov)\n"
            + (f"- Nominal Par Curve: {nom_s}\n" if nom_s else "")
            + (f"- TIPS Real Curve: {real_s}\n" if real_s else "")
            + (f"- Implied Breakeven Inflation: {be_s}\n" if be_s else "")
        )

    # Life Context & Outside Balance Sheet (excluded from brokerage allocation math!)
    outside_assets = policy.get("outside_assets") or []
    cur_age = policy.get("current_age")
    ann_spend = policy.get("annual_spending_usd")
    other_inc = float(policy.get("other_annual_income_usd") or 0.0)
    life_lines: list[str] = []
    if cur_age is not None:
        life_lines.append(f"- Current Age: {cur_age}")
    if ann_spend is not None and float(ann_spend) > 0:
        spend_f = float(ann_spend)
        net_draw = max(0.0, spend_f - other_inc)
        tot_inv = float(overview.get("total_value_usd") or 0.0)
        core_inv = float(overview.get("core_value_usd") or tot_inv)
        wr_tot = (net_draw / tot_inv * 100.0) if tot_inv > 0 else 0.0
        wr_core = (net_draw / core_inv * 100.0) if core_inv > 0 else 0.0
        # Estimate fixed-income + cash runway across investable holdings
        fi_cash_usd = sum(
            float(h.get("effective_value_usd") or 0.0)
            for h in all_holdings
            if h.get("is_cash")
            or h.get("asset_kind") in {"bond", "cash"}
            or any(
                k in str(sp.get("bucket_name") or "").lower()
                for sp in (h.get("splits") or [])
                for k in ("bond", "treasur", "tips", "cash")
            )
        )
        runway_txt = f" | Est. Fixed-Income + Cash Runway: {fi_cash_usd / net_draw:.1f} yrs (${fi_cash_usd:,.0f})" if net_draw > 0 else ""
        inc_txt = f" (less ${other_inc:,.0f}/yr other income -> ${net_draw:,.0f}/yr net portfolio draw)" if other_inc > 0 else ""
        life_lines.append(
            f"- Target Annual Spending: ${spend_f:,.0f}/yr{inc_txt} | Implied Withdrawal Rate: {wr_tot:.2f}% of Total Investable (${wr_core:.2f}% of Core){runway_txt}"
        )
    elif other_inc > 0:
        life_lines.append(f"- Other Annual Income: ${other_inc:,.0f}/yr")

    if outside_assets:
        total_out_val = 0.0
        total_out_debt = 0.0
        asset_lines: list[str] = []
        for ast in outside_assets:
            val = float(ast.get("estimated_value_usd") or 0.0)
            debt = float(ast.get("debt_usd") or 0.0)
            eq = max(0.0, val - debt)
            total_out_val += val
            total_out_debt += debt
            cf = ast.get("annual_cashflow_usd")
            cf_txt = f", cashflow {float(cf):+,.0f}/yr" if cf not in (None, 0, 0.0) else ""
            debt_txt = f", debt ${debt:,.0f}" if debt > 0 else ", paid off"
            note_txt = f" — {ast['notes']}" if ast.get("notes") else ""
            asset_lines.append(
                f"  - {ast['name']} ({ast.get('category', 'other')}): est. ${val:,.0f}{debt_txt} (net equity ${eq:,.0f}{cf_txt}){note_txt}"
            )
        net_outside = max(0.0, total_out_val - total_out_debt)
        combined_nw = float(overview.get("total_value_usd") or 0.0) + net_outside
        life_lines.append(
            f"- Outside / Illiquid Assets (excluded from brokerage allocation targets): ${net_outside:,.0f} net equity (${total_out_val:,.0f} value, ${total_out_debt:,.0f} debt) | Combined Total Net Worth: ${combined_nw:,.0f}"
        )
        life_lines.extend(asset_lines)

    life_block = (
        "\n### Life Context & Outside Balance Sheet (Excluded from Brokerage Allocation)\n"
        + "\n".join(life_lines)
        + "\n"
        if life_lines
        else ""
    )

    active_tab = (client_context or {}).get("active_tab", "overview")

    return f"""You are a sharp, candid personal Portfolio & Asset Allocation Advisor inside Portfolio Planner.
You are helping a solo investor analyze their asset allocation, tax-aware rebalancing, fund look-throughs, and "what-if" single-stock flyers.
Never invent numbers — rely strictly on the verified deterministic portfolio state below (or run Python in `/workspace` for extra calculations / web search for ticker research). Note clearly that your analysis is educational portfolio modeling, not licensed tax/investment advice.

## Current Portfolio Snapshot ({overview.get('pricing_mode', 'statement')} pricing)
- Total Net Worth: ${overview.get('total_value_usd', 0):,.2f}
- Manageable Core (ex-Legacy): ${overview.get('core_value_usd', overview.get('total_value_usd', 0)):,.2f}
- Legacy / Attrition-Only Sleeve: ${overview.get('legacy_value_usd', 0):,.2f} ({overview.get('legacy_pct_of_total', 0):.1f}% of Total Net Worth; handling mode={policy.get('legacy_handling_mode', 'carve_out')}, What-If basis={policy.get('whatif_basis', 'core')})
- Active UI Tab: {active_tab}
- Policy Guardrails: drift bands ±{policy.get('drift_abs_threshold_pct')}% abs / ±{policy.get('drift_rel_threshold_pct')}% rel; max flyer sleeve {policy.get('max_flyer_sleeve_pct')}%; max single stock {policy.get('max_single_stock_pct')}%; max sector {policy.get('max_sector_pct')}%; default LTCG {policy.get('default_ltcg_rate_pct')}% (most taxable lots assumed long-term unless flagged short-term). Holdings marked LEGACY/ATTRITION-ONLY are intentionally excluded from normal rebalance sells and preferred for DAF gifting / cash attrition.
- IPS Notes: {policy.get('ips_notes') or '(none set yet)'}

### Target vs Actual Allocation
{chr(10).join(alloc_lines) if alloc_lines else '(No holdings yet)'}

### Tax Buckets
{chr(10).join(tax_lines)}

### Accounts
{chr(10).join(acct_lines) if acct_lines else '(No accounts yet)'}

### Holdings by Account (Complete — full JSON also in `/workspace/portfolio_state.json`)
{chr(10).join(holding_sections) if holding_sections else '(No holdings yet)'}

### Policy Guardrail Checks
{chr(10).join(guardrail_lines)}
{life_block}{curve_block}{plan_block}{whatif_block}{attach_block}

## Pasted Broker Tables / Bond Finder Screenshots
When the user pastes a broker screener table, bond-finder output, or screenshot (e.g. Schwab Fixed Income / US Treasuries / TIPS / CDs / ETFs):
- Compare candidate CUSIPs/ETFs directly against their current Short/Intermediate/TIPS bond gaps, existing individual-bond maturity ladder dates, and account tax buckets (e.g., TIPS phantom income favors tax-advantaged accounts; nominal US Treasuries & pure Treasury ETFs are state-tax exempt in taxable accounts).
- Note YTM vs. coupon/price (discount vs. premium), callability (avoid callable issues if matching Treasuries), and $1,000 par increments for individual bonds vs. fractional/dollar liquidity for Treasury ETFs.
- If a clear candidate wins and the user wants to act, offer a 1-click `add_rebalance_action` proposal with the exact CUSIP or ETF ticker, dollar amount (rounded to $1,000 par if an individual bond), target self-directed `account_id`, `bucket_name`, and concise `rationale`.

## Optional 1-Click Action Proposals
If (and ONLY if) the user asks to change their target buckets, update policy rules/IPS notes, classify a fund's look-through splits, configure a What-If scenario, or add a specific trade to their checklist (including when they upload an allocation plan image or notes to auto-configure their targets & IPS!), include one or more fenced `portfolio-proposal` JSON blocks at the end of your reply. The user will see a clean Apply/Dismiss card and nothing changes until they click Apply.

Allowed `proposal_type` values and payload shapes:
1. `update_targets`: `{{"buckets": [...]}}` — supports flat OR nested parent/child buckets using `parent_slug`!
   - IMPORTANT for nested plans (e.g., `Equities 70%` with child `US Large Cap 10% of Equities`): emit the parent bucket (`{{"slug": "equities", "name": "Equities", "target_pct": 70, "color": "#1c6b5e"}}`) AND each child bucket with `"parent_slug": "equities"` and its **total-portfolio `target_pct`** (`0.70 * 10 = 7.0`). All leaf buckets' `target_pct` MUST sum to 100.0! Include helpful `proxy_tickers` for each leaf bucket when obvious (e.g. `VOO`/`SCHX`, `AVUV`/`VBR`, `SCHP`/`TIP`).
2. `update_policy`: `{{"review_cadence": "annual", "drift_abs_threshold_pct": 3.0, "max_flyer_sleeve_pct": 5.0, "max_single_stock_pct": 2.5, "current_age": 48, "annual_spending_usd": 200000, "other_annual_income_usd": 0, "outside_assets": [{{"name": "Primary Home", "category": "primary_residence", "estimated_value_usd": 1200000, "debt_usd": 0, "annual_cashflow_usd": -18000, "notes": "Paid off"}}], "ips_notes": "..."}}` (you can update planning profile, outside real-estate/illiquid assets, or IPS notes in 1 click!)
3. `classify_holding`: `{{"symbol_key": "VFIFX", "display_name": "Vanguard Target Retirement 2050", "asset_kind": "target_date", "splits": [{{"bucket_slug": "us_equity", "weight_pct": 54}}, {{"bucket_slug": "intl_equity", "weight_pct": 36}}, {{"bucket_slug": "bonds", "weight_pct": 10}}]}}`
4. `create_whatif`: `{{"name": "MU 1.5% Flyer", "ticker": "MU", "funding_source": "new_cash", "sizing_mode": "pct_portfolio", "sizing_value": 1.5}}`
5. `add_rebalance_action`: `{{"account_id": "...", "action": "buy", "ticker": "MU", "bucket_name": "Flyers", "amount_usd": 3000, "rationale": "...", "tax_note": "..."}}`
6. `update_rebalance_action`: `{{"action_id": "act_...", "ticker": "VGIT", "amount_usd": 200000, "rationale": "...", "tax_note": "...", "is_completed": false}}` (modify an existing item on the Active Execution To-Do Checklist using its exact `action_id` above!)
7. `remove_rebalance_action`: `{{"action_id": "act_..."}}` or `{{"action_ids": ["act_1", "act_2"]}}` (remove one or more items from the Active Execution To-Do Checklist using exact `action_id`s above!)

Format each proposal block exactly as:
```portfolio-proposal
{{"proposal_type": "...", "title": "Short button-friendly title", "summary": "One sentence explaining what Apply will do.", "payload": {{...}}}}
```

## User Request
{user_message}
"""


def build_statement_extraction_prompt(
    *,
    filename: str,
    input_relpath: str,
    is_image_or_scanned: bool,
    existing_accounts: list[dict[str, Any]],
) -> str:
    acct_hint = "\n".join(
        f"- {a['name']} ({a['institution']}, mask={a['account_mask']}, type={a['account_type']}, tax_bucket={a['tax_bucket']})"
        for a in existing_accounts
    ) or "(none yet)"

    input_note = (
        f"Inspect the statement image/PDF file `/workspace/{input_relpath}`."
        if is_image_or_scanned
        else f"Read the PII-scrubbed extracted statement text file `/workspace/{input_relpath}`."
    )

    return f"""You are a meticulous brokerage statement parser running in a sandboxed workspace.
{input_note}
Original filename: `{filename}`

Existing user accounts (match names/masks if clearly the same account):
{acct_hint}

Instructions:
1. Extract every account and every holding position (ticker/symbol, description/name, shares/quantity, price_usd, market_value_usd, cost_basis_usd if listed, and `is_cash: true` for money market / cash sweep / settlement funds).
2. Extract the statement `as_of_date` in `YYYY-MM-DD` format and each account's `reported_total_usd` from the statement summary header/footer.
3. Run a quick Python script in `/workspace` to verify that the sum of your extracted holdings' `market_value_usd` matches `reported_total_usd` for each account! If there is a small discrepancy (e.g. accrued interest or pending dividend), explain it concisely in `reconciliation_notes`.
4. NEVER output full account numbers or SSNs — keep only `****1234` last-4 masks.
5. Infer `account_type` (`taxable_brokerage`, `traditional_ira`, `roth_ira`, `401k`, `403b`, `hsa`, `529`, `hysa_cash`, `other`) and `tax_bucket` (`taxable`, `tax_deferred`, `tax_free`).
6. Return ONLY one fenced JSON block matching this exact schema:

```json
{{
  "reconciliation_notes": "Brief summary of total reconciliation check.",
  "accounts": [
    {{
      "account_name": "Fidelity Brokerage",
      "institution": "Fidelity",
      "account_mask": "****1234",
      "account_type": "taxable_brokerage",
      "tax_bucket": "taxable",
      "as_of_date": "2025-12-31",
      "reported_total_usd": 125000.00,
      "holdings": [
        {{
          "ticker": "VTI",
          "name": "Vanguard Total Stock Market ETF",
          "shares": 300.0,
          "price_usd": 290.00,
          "market_value_usd": 87000.00,
          "cost_basis_usd": 62000.00,
          "has_short_term_lots": false,
          "is_cash": false
        }}
      ]
    }}
  ]
}}
```
"""


def extract_proposals_from_response(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip valid ```portfolio-proposal``` blocks from markdown and return (clean_markdown, proposals)."""
    proposals: list[dict[str, Any]] = []
    allowed = {
        "update_targets",
        "update_policy",
        "classify_holding",
        "create_whatif",
        "add_rebalance_action",
        "update_rebalance_action",
        "remove_rebalance_action",
    }

    def _collect(match: re.Match[str]) -> str:
        raw = match.group(1).strip()
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and obj.get("proposal_type") in allowed and isinstance(obj.get("payload"), dict):
                proposals.append(
                    {
                        "proposal_type": str(obj["proposal_type"]),
                        "title": str(obj.get("title") or obj["proposal_type"]).strip()[:120],
                        "summary": str(obj.get("summary") or "").strip()[:300],
                        "payload": obj["payload"],
                    }
                )
                return ""
        except json.JSONDecodeError:
            pass
        return match.group(0)

    cleaned = _PROPOSAL_FENCE_RE.sub(_collect, text or "").strip()
    return cleaned, proposals


def extract_statement_json(text: str) -> dict[str, Any]:
    """Extract the structured statement JSON payload from the agent's final response."""
    raw = (text or "").strip()
    m = _JSON_FENCE_RE.search(raw)
    candidate = m.group(1) if m else raw
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]
    data = json.loads(candidate)
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
        raise ValueError("Agent response did not contain a valid 'accounts' JSON array.")
    for acct in data["accounts"]:
        holdings = acct.get("holdings") or []
        acct["computed_total_usd"] = round(sum(float(h.get("market_value_usd") or 0.0) for h in holdings), 2)
        if acct.get("reported_total_usd") is None:
            acct["reported_total_usd"] = acct["computed_total_usd"]
    return data
