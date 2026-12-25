from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from app.parsers import scrub_text

_PROPOSAL_FENCE_RE = re.compile(
    r"```giving-proposal[ \t]*(?:\r?\n|\s*)(.*?)\s*```",
    re.DOTALL | re.IGNORECASE,
)

VALID_PROPOSAL_TYPES = frozenset(
    {
        "upsert_org_audit",
        "add_candidate_org",
        "propose_grant_slate",
        "update_cause_targets",
        "assign_org_causes",
        "update_giving_thesis",
    }
)


def export_advisor_workspace(
    *,
    workspace_dir: Path,
    overview: dict[str, Any],
    grants: list[dict[str, Any]],
    contributions: list[dict[str, Any]],
    orgs: list[dict[str, Any]],
    causes: list[dict[str, Any]],
    slates: list[dict[str, Any]],
    settings: dict[str, Any],
    org_docs: list[dict[str, Any]],
    portfolio_context: dict[str, Any] | None,
) -> None:
    """Write sanitized JSON/CSV/TXT workspace files for exact Python analysis inside the sandbox."""
    workspace_dir.mkdir(parents=True, exist_ok=True)

    # 1. grants.csv
    with (workspace_dir / "grants.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "id",
                "grant_date",
                "org_id",
                "org_name",
                "ein",
                "cause_slug",
                "cause_name",
                "amount_usd",
                "channel",
                "status",
                "designation",
                "memo",
            ]
        )
        for g in grants:
            w.writerow(
                [
                    g.get("id", ""),
                    g.get("grant_date", ""),
                    g.get("org_id", ""),
                    scrub_text(g.get("org_name", "")),
                    g.get("org_ein", ""),
                    g.get("cause_slug") or "",
                    g.get("cause_name") or "",
                    g.get("amount_usd", 0.0),
                    g.get("channel", "daf"),
                    g.get("status", "approved"),
                    scrub_text(g.get("designation", "")),
                    scrub_text(g.get("memo", "")),
                ]
            )

    # 2. contributions.csv
    with (workspace_dir / "contributions.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "id",
                "contrib_date",
                "date_estimated",
                "asset_kind",
                "symbol",
                "shares",
                "fmv_usd",
                "cost_basis_usd",
                "avoided_gain_usd",
                "status",
                "memo",
            ]
        )
        for c in contributions:
            w.writerow(
                [
                    c.get("id", ""),
                    c.get("contrib_date", ""),
                    "1" if c.get("date_estimated") else "0",
                    c.get("asset_kind", ""),
                    c.get("symbol", ""),
                    c.get("shares") if c.get("shares") is not None else "",
                    c.get("fmv_usd", 0.0),
                    c.get("cost_basis_usd") if c.get("cost_basis_usd") is not None else "",
                    c.get("avoided_gain_usd") if c.get("avoided_gain_usd") is not None else "",
                    c.get("status", ""),
                    scrub_text(c.get("memo", "")),
                ]
            )

    # 3. organizations_990.json
    orgs_slim = []
    for o in orgs:
        orgs_slim.append(
            {
                "id": o["id"],
                "name": o["name"],
                "ein": o.get("ein", ""),
                "ein_formatted": o.get("ein_formatted", ""),
                "cause_slug": o.get("cause_slug") or "",
                "cause_name": o.get("cause_name") or "",
                "status": o.get("status", "active"),
                "verdict": o.get("verdict", "unreviewed"),
                "city": o.get("city", ""),
                "state": o.get("state", ""),
                "ntee_code": o.get("ntee_code", ""),
                "last_reviewed_at": o.get("last_reviewed_at", ""),
                "window_granted_usd": o.get("window_granted_usd", 0.0),
                "trailing_12m_usd": o.get("trailing_12m_usd", 0.0),
                "all_time_granted_usd": o.get("all_time_granted_usd", 0.0),
                "cadence_label": o.get("cadence_label", ""),
                "freshness": o.get("freshness", ""),
                "flags": o.get("flags", []),
                "latest_audit": o.get("latest_audit"),
                "filings_990": o.get("filings_990", []),
            }
        )
    (workspace_dir / "organizations_990.json").write_text(
        json.dumps(orgs_slim, indent=2), encoding="utf-8"
    )

    # 4. giving_state.json
    state_obj = {
        "timeframe_label": overview.get("timeframe_label"),
        "date_from": overview.get("date_from"),
        "date_to": overview.get("date_to"),
        "kpis": overview.get("kpis"),
        "cause_allocation": overview.get("cause_allocation"),
        "monthly_trend": overview.get("monthly_trend"),
        "attention_items": overview.get("attention_items"),
        "causes": [
            {"id": c["id"], "slug": c["slug"], "name": c["name"], "target_pct": c["target_pct"]}
            for c in causes
        ],
        "grant_slates": slates,
        "settings": {
            "daf_provider": settings.get("daf_provider"),
            "annual_giving_target_usd": settings.get("annual_giving_target_usd"),
            "target_pct_of_portfolio": settings.get("target_pct_of_portfolio"),
            "review_cadence_months": settings.get("review_cadence_months"),
            "marginal_fed_state_rate_pct": settings.get("marginal_fed_state_rate_pct"),
            "ltcg_rate_pct": settings.get("ltcg_rate_pct"),
            "thesis_notes": scrub_text(settings.get("thesis_notes", "")),
        },
        "portfolio_context": portfolio_context if (portfolio_context and portfolio_context.get("found")) else None,
    }
    (workspace_dir / "giving_state.json").write_text(json.dumps(state_obj, indent=2), encoding="utf-8")

    # 5. Uploaded org impact reports / 990 PDFs (extracted text)
    docs_dir = workspace_dir / "org_docs"
    docs_dir.mkdir(exist_ok=True)
    for existing in docs_dir.glob("*.txt"):
        existing.unlink(missing_ok=True)
    for doc in org_docs[:25]:
        txt = (doc.get("extracted_text") or "").strip()
        if not txt:
            continue
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{doc.get('org_name', 'org')}_{doc.get('filename', 'doc')}")[:80]
        (docs_dir / f"{safe_stem}_{doc['id']}.txt").write_text(txt, encoding="utf-8")


def build_advisor_prompt(
    *,
    user_message: str,
    overview: dict[str, Any],
    causes: list[dict[str, Any]],
    settings: dict[str, Any],
    portfolio_context: dict[str, Any] | None,
    client_context: dict[str, Any] | None,
) -> str:
    """Build a crisp, evidence-grounded prompt for the sandboxed AI Giving Advisor."""
    kpis = overview.get("kpis") or {}
    orgs = overview.get("organizations") or []
    alloc = overview.get("cause_allocation") or []
    attention = overview.get("attention_items") or []

    cause_lines = [
        f"- `{c['slug']}` ({c['name']}): target {c['target_pct']:.1f}%, actual {c['actual_pct']:.1f}% (${c['actual_usd']:,.0f}, drift {c['drift_pct']:+.1f} pp)"
        for c in alloc
    ]
    org_lines = []
    for o in orgs[:25]:
        f990 = o.get("latest_990") or {}
        res_s = f", reserves={f990['months_reserves']} mo" if f990.get("months_reserves") is not None else ""
        rev_s = f", FY{f990['tax_year']} rev=${float(f990['total_revenue_usd']):,.0f}" if f990.get("total_revenue_usd") else ""
        flag_s = f" | FLAGS: {'; '.join(o.get('flags') or [])}" if o.get("flags") else ""
        org_lines.append(
            f"- [{o['id']}] {o['name']} (EIN {o.get('ein_formatted') or 'unset'}, cause={o.get('cause_slug') or 'unassigned'}, "
            f"status={o.get('status')}, verdict={o.get('verdict')}, last_review={o.get('last_reviewed_at') or 'never'}, "
            f"12M=${float(o.get('trailing_12m_usd') or 0):,.0f}, cadence={o.get('cadence_label')}{rev_s}{res_s}){flag_s}"
        )

    attn_lines = [
        f"- [{a['severity'].upper()}] {a['org_name']}: {'; '.join(a.get('flags') or [])}"
        for a in attention[:10]
    ]

    pb = overview.get("portfolio_bridge") or {}
    if pb.get("found"):
        pct_p = f"{pb['giving_pct_of_portfolio']:.2f}%" if pb.get("giving_pct_of_portfolio") is not None else "—"
        pct_s = f"{pb['giving_pct_of_spending']:.1f}%" if pb.get("giving_pct_of_spending") is not None else "—"
        portfolio_block = (
            f"\n## Optional Portfolio Planner Bridge (Read-Only, as of {pb.get('as_of_date') or 'latest'})\n"
            f"- Total Investable Portfolio: ${pb.get('total_investable_usd', 0):,.0f} "
            f"(Taxable sleeve: ${pb.get('taxable_usd', 0):,.0f}; Legacy/Concentrated sleeve: ${pb.get('legacy_value_usd', 0):,.0f})\n"
            f"- Annualized Giving Pace: {pct_p} of investable portfolio; {pct_s} of target annual spending\n"
        )
    else:
        portfolio_block = "\n## Portfolio Planner Bridge\n- Not connected.\n"

    daf_bal_s = (
        f"${float(kpis['daf_balance_usd']):,.2f} (as of {kpis.get('daf_balance_as_of') or 'latest'}, source={kpis.get('daf_balance_source')})"
        if kpis.get("daf_balance_usd") is not None
        else "Not recorded yet"
    )
    payout_s = f"{kpis['payout_ratio_pct']:.1f}%" if kpis.get("payout_ratio_pct") is not None else "—"
    cause_slugs = ", ".join(f"`{c['slug']}` ({c['name']})" for c in causes)
    active_tab = (client_context or {}).get("active_tab", "overview")
    selected_org = (client_context or {}).get("selected_org_id", "")

    return f"""You are a rigorous, candid Philanthropy & Effective Giving Advisor inside Giving Planner.
Your job is to help the donor allocate charitable dollars where they do the most good, audit legacy recipients critically, discover higher-leverage alternatives, and manage DAF funding/payout pacing with exact arithmetic.

## Core Evaluation Principles (CRITICAL)
1. **Never rely on the naive "overhead ratio myth":** A low admin/fundraising % does NOT prove a charity is effective—and strong organizations often invest in measurement, engineering, advocacy, or staff. Evaluate every organization across FIVE real dimensions:
   - **Evidence & Outcomes (1–5):** Independent evaluations, RCTs, GiveWell / Giving What We Can / Founders Pledge / ImpactMatters reviews, or measurable real-world outcomes.
   - **Cost-Effectiveness / Leverage (1–5):** Marginal impact per dollar compared to top benchmarks in the same cause area.
   - **Room for More Funding (1–5):** Is the org genuinely funding-constrained, or sitting on 3+ years of unspent net assets/reserves?
   - **Financial Health & Transparency (1–5):** Multi-year Form 990 trends, reasonable executive comp relative to scale, honest impact reporting (including failures).
   - **Personal / Values Alignment (1–5):** Fit with the donor's stated Giving Thesis and cause goals.
2. **Use Live Research & Exact Data:** You have outbound web access and Python in `/workspace`. When auditing an org or comparing alternatives, actively research recent GiveWell / Giving What We Can / Charity Navigator / Candid reviews, recent leadership or governance news, and the org's latest annual impact reports—AND cross-check the cached IRS Form 990 numbers in `/workspace/organizations_990.json`. Note that "Clear Fund" is GiveWell's legal 501(c)(3) entity, "Doctors Without Borders" files as MSF-USA, etc.
3. **Exact Arithmetic Only:** Run Python against `/workspace/grants.csv`, `/workspace/contributions.csv`, `/workspace/organizations_990.json`, and `/workspace/giving_state.json` whenever computing totals, historical pacing, avoided capital gains, or grant-slate rebalancing. Note briefly that tax/deduction figures are personal planning estimates, not licensed tax advice.

## Active Dashboard Window: {overview.get('timeframe_label')} ({overview.get('date_from')} to {overview.get('date_to')}, channel={overview.get('channel')})
- Active UI Tab: {active_tab}{f' (focused org_id={selected_org})' if selected_org else ''}
- **Total Granted:** ${kpis.get('total_granted_usd', 0):,.2f} across {kpis.get('org_count_granted', 0)} orgs ({kpis.get('grant_count', 0)} grants; annualized ${kpis.get('annualized_granted_usd', 0):,.0f}/yr; annual target ${kpis.get('annual_target_usd', 0):,.0f}/yr)
- **DAF Contributed (FMV):** ${kpis.get('total_contributed_usd', 0):,.2f} (stock/securities ${kpis.get('stock_contributed_usd', 0):,.2f}, cash ${kpis.get('cash_contributed_usd', 0):,.2f}; {kpis.get('estimated_date_contribs', 0)} with estimated Schwab placeholder date)
- **Est. Tax Leverage (deduction + avoided LTCG on known basis):** ${kpis.get('est_total_tax_leverage_usd', 0):,.0f} (avoided gain tracked: ${kpis.get('avoided_gain_usd', 0):,.0f})
- **DAF Balance:** {daf_bal_s} | **Payout Ratio (DAF Grants / Contributions):** {payout_s}
- **Audit Freshness:** {kpis.get('overdue_orgs_count', 0)} overdue, {kpis.get('unreviewed_active_count', 0)} unreviewed active, {kpis.get('reviewed_active_count', 0)} fresh

### Cause Allocation (Target vs. Actual)
{chr(10).join(cause_lines) if cause_lines else '(No causes configured)'}

### Organizations Roster
{chr(10).join(org_lines) if org_lines else '(No organizations yet)'}

### Attention Flags
{chr(10).join(attn_lines) if attn_lines else '(No urgent flags)'}
{portfolio_block}
### User's Giving Thesis
{scrub_text(settings.get('thesis_notes') or '') or '(none set yet)'}

## Workspace Files
- `/workspace/giving_state.json` — full summary, causes, grant slates, DAF holdings, Portfolio bridge
- `/workspace/organizations_990.json` — all orgs with multi-year Form 990 filings & prior audits
- `/workspace/grants.csv` & `/workspace/contributions.csv` — full sanitized grant & DAF contribution history
- `/workspace/org_docs/` — extracted text from any uploaded charity Annual Impact Reports or 990 PDFs

## Optional 1-Click Apply Proposals
Whenever your recommendation naturally translates into saving an audit scorecard, adding a vetted alternative charity, drafting a grant slate, assigning causes, updating cause targets, or updating the Giving Thesis, emit one or more fenced `giving-proposal` JSON blocks at the very end of your reply. Valid `proposal_type` values:
1. `"upsert_org_audit"`:
   `{{"proposal_type": "upsert_org_audit", "title": "Save Audit: Org Name (Keep)", "summary": "Concise 1-line verdict summary", "payload": {{"org_id": "org_...", "org_name": "Org Name", "ein": "123456789", "cause_slug": "global_health", "verdict": "core|keep|watch|trim|sunset", "score_evidence": 5, "score_cost_effectiveness": 5, "score_room_for_funding": 4, "score_transparency": 5, "score_alignment": 5, "external_ratings": {{"givewell": "...", "charity_navigator": "..."}}, "rationale_md": "Concise markdown summary of findings & key risks"}}}}`
2. `"add_candidate_org"`:
   `{{"proposal_type": "add_candidate_org", "title": "Add Candidate: Org Name", "summary": "Why this org is a compelling alternative", "payload": {{"name": "Org Name", "ein": "123456789", "cause_slug": "climate_env", "status": "candidate", "verdict": "unreviewed", "website": "https://...", "summary_notes": "Evidence base & fit rationale"}}}}`
3. `"propose_grant_slate"`:
   `{{"proposal_type": "propose_grant_slate", "title": "Draft Grant Slate: Q4 Rebalance ($10,000)", "summary": "Closes underweight cause gaps and deploys DAF cash", "payload": {{"title": "Q4 Rebalance Slate", "target_budget_usd": 10000, "notes": "...", "items": [{{"org_id": "org_...", "org_name": "Org Name", "amount_usd": 5000, "designation": "Where needed most", "rationale": "..."}}]}}}}`
4. `"update_cause_targets"`:
   `{{"proposal_type": "update_cause_targets", "title": "Tailor Cause Buckets & Assign Orgs", "summary": "...", "payload": {{"causes": [{{"slug": "global_health", "name": "Global Health & Poverty", "target_pct": 65.0}}], "delete_slugs": ["animal_welfare"], "assignments": [{{"org_id": "org_...", "org_name": "Org Name", "cause_slug": "global_health"}}]}}}}`
   *(Can rename/reweight existing buckets, create new buckets tailored to the user's actual donations, prune unused defaults via optional `delete_slugs`, AND assign organizations atomically via optional `assignments` in one click!)*
5. `"assign_org_causes"`:
   `{{"proposal_type": "assign_org_causes", "title": "Assign Cause Buckets", "summary": "...", "payload": {{"assignments": [{{"org_id": "org_...", "org_name": "Org Name", "cause_slug": "global_health"}}]}}}}`
6. `"update_giving_thesis"`:
   `{{"proposal_type": "update_giving_thesis", "title": "Update Giving Thesis", "summary": "...", "payload": {{"mode": "append|replace", "thesis_notes": "...", "annual_giving_target_usd": null}}}}`

Valid cause slugs: {cause_slugs}

## User Question
{user_message}
"""


def extract_proposals_from_response(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip ```giving-proposal``` fenced blocks from assistant markdown and return parsed proposals."""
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
    """Strips ```<fence_tag> ... ``` blocks and partial opening fences from live SSE streams."""

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str = "giving-proposal") -> None:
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
        if not chunk:
            return "", None
        self._raw += chunk
        safe, event = self._sanitize(is_final=False)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta, event

    def flush_chunk(self) -> str:
        safe, _ = self._sanitize(is_final=True)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta

    def feed_snapshot(self, accumulated: str) -> tuple[str, dict[str, Any] | None]:
        self._raw = accumulated or ""
        return self._sanitize(is_final=False)
