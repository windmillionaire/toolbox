from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.privacy import scrub_text

_PROPOSAL_FENCE_RE = re.compile(
    r"```tax-proposal[ \t]*(?:\r?\n|\s*)(.*?)\s*```",
    re.DOTALL | re.IGNORECASE,
)

VALID_PROPOSAL_TYPES = frozenset(
    {
        "add_income_item",
        "add_deduction_item",
        "add_tax_payment",
        "add_expected_document",
        "update_profile",
        "update_side_entity",
        "save_scenario",
        "update_tax_notes",
    }
)


def export_advisor_workspace(
    *,
    workspace_dir: Path,
    tax_year: int,
    profile: dict[str, Any],
    computation: dict[str, Any],
    income_items: list[dict[str, Any]],
    deduction_items: list[dict[str, Any]],
    tax_payments: list[dict[str, Any]],
    documents: list[dict[str, Any]],
    side_entities: list[dict[str, Any]],
    move_checklist: list[dict[str, Any]],
    bridges: dict[str, dict[str, Any]],
    bunching: dict[str, Any],
) -> None:
    """Write strictly PII-free structured tax JSON to /workspace (NEVER raw PDFs or SSNs)."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    # Remove any stray uploaded files if ever created
    for p in workspace_dir.glob("*.pdf"):
        p.unlink(missing_ok=True)

    state = {
        "tax_year": tax_year,
        "profile": {
            "filing_status": profile.get("filing_status"),
            "residency_mode": profile.get("residency_mode"),
            "nyc_resident": profile.get("nyc_resident"),
            "move_date": profile.get("move_date"),
            "ca_days": profile.get("ca_days"),
            "ny_days": profile.get("ny_days"),
            "prior_year_fed_agi": profile.get("prior_year_fed_agi"),
            "prior_year_fed_tax": profile.get("prior_year_fed_tax"),
            "prior_year_ca_tax": profile.get("prior_year_ca_tax"),
            "prior_year_ny_tax": profile.get("prior_year_ny_tax"),
            "capital_loss_carryforward_usd": profile.get("capital_loss_carryforward_usd"),
            "charitable_carryforward_usd": profile.get("charitable_carryforward_usd"),
            "nyc_pied_a_terre_enabled": profile.get("nyc_pied_a_terre_enabled"),
            "nyc_property_class": profile.get("nyc_property_class"),
            "nyc_dof_market_value_usd": profile.get("nyc_dof_market_value_usd"),
            "nyc_exempt_reason": profile.get("nyc_exempt_reason"),
            "tax_notes": scrub_text(str(profile.get("tax_notes") or "")),
        },
        "computation": computation,
        "income_items": [
            {
                "id": i["id"],
                "category": i["category"],
                "label": scrub_text(i["label"]),
                "payer": scrub_text(i.get("payer", "")),
                "amount_usd": i["amount_usd"],
                "fed_withheld_usd": i["fed_withheld_usd"],
                "ca_withheld_usd": i["ca_withheld_usd"],
                "ny_withheld_usd": i["ny_withheld_usd"],
                "nyc_withheld_usd": i["nyc_withheld_usd"],
                "state_source": i["state_source"],
                "event_date": i.get("event_date", ""),
            }
            for i in income_items
        ],
        "deduction_items": [
            {
                "id": d["id"],
                "category": d["category"],
                "label": scrub_text(d["label"]),
                "recipient": scrub_text(d.get("recipient", "")),
                "amount_usd": d["amount_usd"],
                "cost_basis_usd": d.get("cost_basis_usd"),
                "receipt_verified": d.get("receipt_verified"),
                "source_origin": d.get("source_origin"),
            }
            for d in deduction_items
        ],
        "tax_payments": [
            {
                "id": p["id"],
                "jurisdiction": p["jurisdiction"],
                "payment_type": p["payment_type"],
                "pay_date": p.get("pay_date", ""),
                "amount_usd": p["amount_usd"],
                "memo": scrub_text(p.get("memo", "")),
            }
            for p in tax_payments
        ],
        "documents": [
            {
                "id": d["id"],
                "form_type": d["form_type"],
                "issuer": scrub_text(d["issuer"]),
                "status": d["status"],
                "notes": scrub_text(d.get("notes", "")),
            }
            for d in documents
        ],
        "side_entities": [
            {
                "id": e["id"],
                "name": scrub_text(e["name"]),
                "entity_type": e["entity_type"],
                "formation_state": e["formation_state"],
                "ca_nexus": e["ca_nexus"],
                "ny_nexus": e["ny_nexus"],
                "tax_treatment": e["tax_treatment"],
                "gross_revenue_usd": e["gross_revenue_usd"],
                "expenses_usd": e["expenses_usd"],
                "ca_568_status": e["ca_568_status"],
                "renewal_due_date": e.get("renewal_due_date", ""),
            }
            for e in side_entities
        ],
        "move_checklist": [
            {"step_key": s["step_key"], "title": s["title"], "completed": s["completed"], "completed_date": s.get("completed_date", "")}
            for s in move_checklist
        ],
        "bunching_simulation": bunching,
        "bridges": {
            k: {bk: bv for bk, bv in v.items() if bk != "email"}
            for k, v in (bridges or {}).items()
            if v.get("found")
        },
    }
    (workspace_dir / "tax_state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")


def build_advisor_prompt(
    *,
    user_message: str,
    tax_year: int,
    computation: dict[str, Any],
    profile: dict[str, Any],
    side_entities: list[dict[str, Any]],
    bridges: dict[str, dict[str, Any]],
    client_context: dict[str, Any] | None = None,
) -> str:
    inc = computation["income"]
    ded = computation["deductions"]
    fed = computation["federal"]
    ca = computation["california"]
    ny = computation["new_york"]
    pied = ny["pied_a_terre"]
    summ = computation["summary"]
    sh = computation["safe_harbor"]

    bridge_lines = []
    for key, label in (("portfolio", "Portfolio Planner"), ("giving", "Giving Planner"), ("spending", "Spending Tracker")):
        b = (bridges or {}).get(key) or {}
        if b.get("found"):
            if key == "portfolio":
                bridge_lines.append(
                    f"- {label}: Investable ${b.get('total_investable_usd', 0):,.0f} (Legacy sleeve ${b.get('legacy_value_usd', 0):,.0f}, {len(b.get('accounts') or [])} accounts)"
                )
            elif key == "giving":
                bridge_lines.append(
                    f"- {label} ({tax_year}): Deductible giving ${b.get('total_deductible_giving_usd', 0):,.0f} (DAF stock ${b.get('daf_stock_contributions_fmv_usd', 0):,.0f}, DAF cash ${b.get('daf_cash_contributions_fmv_usd', 0):,.0f}, direct ${b.get('direct_charitable_grants_usd', 0):,.0f})"
                )
            elif key == "spending":
                llc = b.get("llc") or {}
                bridge_lines.append(
                    f"- {label} ({tax_year}): Tax paid ${b.get('tax_paid_usd', 0):,.0f}, property tax ${b.get('property_tax_usd', 0):,.0f}, LLC gross inflows ${llc.get('gross_inflows_usd', 0):,.0f} / expenses ${llc.get('gross_expenses_usd', 0):,.0f}"
                )

    ent_lines = [
        f"- [{e['id']}] {e['name']} ({e['entity_type']}, state={e['formation_state']}, ca_nexus={e['ca_nexus']}, treatment={e['tax_treatment']}, gross=${e['gross_revenue_usd']:,.0f}, expenses=${e['expenses_usd']:,.0f}, ca_568={e['ca_568_status']})"
        for e in side_entities
    ]
    alert_lines = [f"- [{a['severity'].upper()}] {a['title']}: {a['detail']}" for a in computation.get("alerts") or []]
    active_tab = (client_context or {}).get("active_tab", "overview")

    return f"""You are a sharp, candid Personal Tax Planning Advisor inside Tax Checkup.
Help the user make high-clarity decisions on their Federal Form 1040, California (`540`/`540NR`), New York (`IT-201`/`IT-203` + NYC resident tax), NYC Non-Primary Residence Property Surcharge (Pied-à-Terre tax), itemized charitable DAF bunching, and single-member hobby LLC state compliance.

## Core Rules
1. **Exact Python Arithmetic:** All structured tax data lives in `/workspace/tax_state.json`. Always run Python when computing multi-year projections, SALT phase-down marginal cliffs, DAF bunching comparisons, or CA vs. NYC timing splits.
2. **State & 2026+ Law Awareness:**
   - Remember 2026+ federal OBBBA rules: $40,400 SALT cap phasing down at 30% above $505k MAGI to $10,000 floor, 0.5%-of-AGI floor on itemized charitable gifts, and 35% marginal value cap on itemized deductions for 37% bracket filers.
   - Remember CA and NY both tax LTCG as ordinary income, both exempt U.S. Treasury interest, CA has a 6% itemized reduction + 1% Behavioral Health tax over $1M + uncapped 1.3% SDI + $800 non-prorated annual LLC tax (Form 568 even at $0 revenue), and NY Form IT-196 claws back itemized deductions (25%/50% + 50% charity cap > $1M) while NYC adds up to 3.876% resident tax.
   - Remember NYC Non-Primary Residence Surcharge (effective July 1, 2026): 4%/5.25%/6.5% on Class 2 condos/co-ops ≥ $1M DOF market value, exempted once the owner establishes NYC primary residency.
3. **Clear Caveat:** Briefly note that numbers are personal planning estimates and complex cross-state move or entity filings should be confirmed with a CA/NY CPA before filing.

## Active Tax Year: {tax_year} ({profile.get('filing_status', 'single').upper()} | {profile.get('residency_mode')} | NYC Resident={profile.get('nyc_resident')} | Move Date={profile.get('move_date') or 'unset'})
- Active UI Tab: {active_tab}
- **Federal AGI:** ${inc['fed_agi_usd']:,.2f} (W-2 ${inc['w2']:,.0f}, LTCG ${inc['ltcg']:,.0f}, Qual Div ${inc['div_qualified']:,.0f}, U.S. Treasury Interest ${inc['interest_treasury']:,.0f})
- **Deductions:** Fed {'Itemized' if ded['fed_uses_itemized'] else 'Standard'} ${ded['fed_deduction_used_usd']:,.0f} (SALT allowed ${ded['allowed_salt_usd']:,.0f} of ${ded['raw_salt_usd']:,.0f}; Charity ded ${ded['fed_charity_deductible_usd']:,.0f} after ${ded['charity_floor_usd']:,.0f} floor) | CA {'Itemized' if ded['ca_uses_itemized'] else 'Std'} ${ded['ca_itemized_net_usd'] if ded['ca_uses_itemized'] else ded['ca_standard_usd']:,.0f} | NY {'Itemized' if ded['ny_uses_itemized'] else 'Std'} ${ded['ny_itemized_net_usd'] if ded['ny_uses_itemized'] else ded['ny_standard_usd']:,.0f}
- **Taxes:** Federal ${fed['total_tax_usd']:,.0f} (bal ${fed['balance_due_usd']:+,.0f}) | {ca['form']} ${ca['total_tax_usd']:,.0f} (bal ${ca['balance_due_usd']:+,.0f}) | {ny['form']} ${ny['total_tax_usd']:,.0f} (NY ${ny['state_tax_usd']:,.0f} + NYC ${ny['nyc_tax_usd']:,.0f}, bal ${ny['balance_due_usd']:+,.0f})
- **NYC Pied-à-Terre Surcharge:** {'Exempt (' + pied['exempt_reason'] + ', saving $' + f"{pied['annual_avoided_usd']:,.0f}/yr)" if pied['is_exempt'] and pied['applicable'] else f"${pied['annual_owed_usd']:,.0f}/yr (${pied['calendar_year_owed_usd']:,.0f} calendar {tax_year})" if pied['applicable'] else 'Not applicable / disabled'}
- **Combined Income Tax:** ${summ['total_income_tax_usd']:,.0f} ({summ['combined_effective_rate_pct']:.2f}% eff | {summ['combined_marginal_ord_pct']:.2f}% ord marg | {summ['combined_marginal_ltcg_pct']:.2f}% LTCG marg)
- **Safe Harbor:** Fed={'MET' if sh['federal']['met'] else f"SHORT ${sh['federal']['shortfall_usd']:,.0f}"} | CA={'MET' if sh['ca']['met'] else f"SHORT ${sh['ca']['shortfall_usd']:,.0f}"} | NY={'MET' if sh['ny']['met'] else f"SHORT ${sh['ny']['shortfall_usd']:,.0f}"}

### Side Entities / Hobby LLC
{chr(10).join(ent_lines) if ent_lines else '(None configured)'}

### Connected Sibling Bridges
{chr(10).join(bridge_lines) if bridge_lines else '(No bridges connected)'}

### Active Alerts
{chr(10).join(alert_lines) if alert_lines else '(No active alerts)'}

### User Tax Notes
{scrub_text(str(profile.get('tax_notes') or '')) or '(none set yet)'}

## Optional 1-Click Apply Proposals
When your advice naturally translates into updating the user's tax plan, emit one or more fenced `tax-proposal` JSON blocks at the very end of your reply. Valid `proposal_type` values:
1. `"add_income_item"`: `{{"proposal_type": "add_income_item", "title": "...", "summary": "...", "payload": {{"category": "w2|interest_bank|interest_treasury|div_ordinary|div_qualified|stcg|ltcg|ira_dist|other", "label": "...", "payer": "...", "amount_usd": 10000, "state_source": "auto|ca|ny|split|trailing_ca"}}}}`
2. `"add_deduction_item"`: `{{"proposal_type": "add_deduction_item", "title": "...", "summary": "...", "payload": {{"category": "property_tax|mortgage_interest|charity_cash|charity_stock|hsa|state_income_tax|other_itemized", "label": "...", "recipient": "...", "amount_usd": 25000, "cost_basis_usd": 6000, "receipt_verified": true}}}}`
3. `"add_tax_payment"`: `{{"proposal_type": "add_tax_payment", "title": "...", "summary": "...", "payload": {{"jurisdiction": "federal|ca|ny|nyc", "payment_type": "estimated_q1|estimated_q2|estimated_q3|estimated_q4|extension", "pay_date": "2027-01-15", "amount_usd": 8000, "memo": "..."}}}}`
4. `"add_expected_document"`: `{{"proposal_type": "add_expected_document", "title": "...", "summary": "...", "payload": {{"form_type": "W-2|1099-INT|1099-DIV|1099-B|1098|DAF-Receipt|Charity-Receipt|NYC-DOF-Notice|CA-568", "issuer": "...", "notes": "..."}}}}`
5. `"update_profile"`: `{{"proposal_type": "update_profile", "title": "...", "summary": "...", "payload": {{"residency_mode": "part_year_ca_to_ny", "move_date": "2027-06-01", "nyc_resident": true, "nyc_exempt_reason": "nyc_primary_resident"}}}}`
6. `"update_side_entity"`: `{{"proposal_type": "update_side_entity", "title": "...", "summary": "...", "payload": {{"entity_id": "ent_...", "ca_568_status": "final_filed|cancelled|paid|pending", "notes": "..."}}}}`
7. `"save_scenario"`: `{{"proposal_type": "save_scenario", "title": "...", "summary": "...", "payload": {{"name": "Scenario name", "params": {{"extra_daf_stock_usd": 50000, "extra_ltcg_usd": 0, "residency_mode": "ca_full"}}, "notes": "..."}}}}`
8. `"update_tax_notes"`: `{{"proposal_type": "update_tax_notes", "title": "...", "summary": "...", "payload": {{"mode": "append|replace", "tax_notes": "..."}}}}`

## User Question
{user_message}
"""


def extract_proposals_from_response(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip ```tax-proposal``` fenced blocks from assistant markdown and return parsed proposals."""
    proposals: list[dict[str, Any]] = []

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
            if ptype not in VALID_PROPOSAL_TYPES:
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
    """Strips ```tax-proposal ... ``` blocks and partial opening fences from live SSE streams."""

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str = "tax-proposal") -> None:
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

    def feed_snapshot(self, accumulated: str) -> tuple[str, dict[str, Any] | None]:
        self._raw = accumulated or ""
        return self._sanitize(is_final=False)
