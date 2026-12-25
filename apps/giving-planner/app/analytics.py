from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any


def resolve_timeframe(
    timeframe: str = "12m",
    *,
    year: int | None = None,
    custom_from: str = "",
    custom_to: str = "",
    reference_date: date | None = None,
    all_dates: list[str] | None = None,
) -> tuple[str, str, str]:
    """Return (date_from, date_to, label) for active dashboard timeframe."""
    today = reference_date or date.today()
    tf = (timeframe or "12m").strip().lower()

    if tf == "ytd":
        return date(today.year, 1, 1).isoformat(), today.isoformat(), f"{today.year} YTD"
    if tf == "full_year":
        yr = year or today.year
        return f"{yr}-01-01", f"{yr}-12-31", f"Year {yr}"
    if tf == "3y":
        start = today - timedelta(days=365 * 3)
        return start.isoformat(), today.isoformat(), "Trailing 3 Years"
    if tf == "custom" and custom_from and custom_to:
        d1, d2 = sorted([custom_from[:10], custom_to[:10]])
        return d1, d2, f"{d1} to {d2}"
    if tf == "all":
        valid = sorted(d for d in (all_dates or []) if d)
        if valid:
            return valid[0], max(valid[-1], today.isoformat()), "All Time"
        return (today - timedelta(days=365)).isoformat(), today.isoformat(), "All Time"

    # Default: Trailing 12 months
    start = today - timedelta(days=365)
    return start.isoformat(), today.isoformat(), "Trailing 12M"


def _months_between(d_from: str, d_to: str) -> int:
    try:
        a = date.fromisoformat(d_from[:10])
        b = date.fromisoformat(d_to[:10])
    except ValueError:
        return 12
    days = max(1, (b - a).days + 1)
    return max(1, int(round(days / 30.4375)))


def _detect_cadence(grant_dates: list[str], amounts: list[float]) -> dict[str, Any]:
    """Detect whether an organization receives recurring monthly/quarterly/annual grants."""
    if len(grant_dates) < 2:
        return {"cadence": "one_off", "label": "One-off", "typical_amount_usd": amounts[0] if amounts else 0.0}
    parsed = sorted({date.fromisoformat(d[:10]) for d in grant_dates if len(d) >= 10})
    if len(parsed) < 2:
        return {"cadence": "one_off", "label": "One-off", "typical_amount_usd": amounts[0] if amounts else 0.0}
    gaps = [(parsed[i] - parsed[i - 1]).days for i in range(1, len(parsed))]
    gaps.sort()
    median_gap = gaps[len(gaps) // 2]
    sorted_amts = sorted(amounts)
    median_amt = sorted_amts[len(sorted_amts) // 2]
    if 22 <= median_gap <= 40 and len(parsed) >= 3:
        return {"cadence": "monthly", "label": f"Monthly ~${median_amt:,.0f}", "typical_amount_usd": round(median_amt, 2)}
    if 75 <= median_gap <= 110 and len(parsed) >= 2:
        return {"cadence": "quarterly", "label": f"Quarterly ~${median_amt:,.0f}", "typical_amount_usd": round(median_amt, 2)}
    if 330 <= median_gap <= 400 and len(parsed) >= 2:
        return {"cadence": "annual", "label": f"Annual ~${median_amt:,.0f}", "typical_amount_usd": round(median_amt, 2)}
    return {"cadence": "periodic", "label": f"{len(parsed)} grants", "typical_amount_usd": round(median_amt, 2)}


def _days_since(iso_date: str, today: date) -> int | None:
    if not iso_date:
        return None
    try:
        return (today - date.fromisoformat(iso_date[:10])).days
    except ValueError:
        return None


def _compute_org_audit_status(
    org: dict[str, Any],
    *,
    cadence_months: int,
    has_recent_grants: bool,
    today: date,
) -> dict[str, Any]:
    last_rev = org.get("last_reviewed_at") or ""
    days = _days_since(last_rev, today)
    threshold_days = max(30, cadence_months * 30)
    warn_days = max(30, int(threshold_days * 0.8))

    if org.get("status") == "sunset":
        freshness = "sunset"
    elif not last_rev:
        freshness = "unreviewed" if has_recent_grants or org.get("status") == "active" else "candidate"
    elif days is not None and days > threshold_days:
        freshness = "overdue"
    elif days is not None and days > warn_days:
        freshness = "due_soon"
    else:
        freshness = "fresh"

    latest_audit = org.get("latest_audit")
    avg_score: float | None = None
    if latest_audit:
        vals = [
            latest_audit.get(k)
            for k in (
                "score_evidence",
                "score_cost_effectiveness",
                "score_room_for_funding",
                "score_transparency",
                "score_alignment",
            )
            if latest_audit.get(k) is not None
        ]
        if vals:
            avg_score = round(sum(float(v) for v in vals) / len(vals), 2)

    latest_990 = org.get("latest_990") or {}
    mo_reserves = latest_990.get("months_reserves")
    flags: list[str] = []
    if freshness == "overdue":
        flags.append(f"Overdue ({days // 30} mo since review)")
    elif freshness == "unreviewed" and has_recent_grants:
        flags.append("Active recipient never audited")
    if mo_reserves is not None and float(mo_reserves) >= 36.0:
        flags.append(f"High reserves ({float(mo_reserves):.0f} mo)")
    if not org.get("ein") and org.get("status") != "sunset":
        flags.append("Missing EIN / 990")
    if org.get("verdict") in {"watch", "trim", "sunset"} and has_recent_grants:
        flags.append(f"Verdict: {org['verdict'].title()}")

    # YoY revenue drop check if >=2 filings exist
    filings = org.get("filings_990") or []
    if len(filings) >= 2:
        r0 = filings[0].get("total_revenue_usd")
        r1 = filings[1].get("total_revenue_usd")
        if r0 is not None and r1 is not None and float(r1) > 0:
            pct_chg = (float(r0) - float(r1)) / float(r1) * 100.0
            if pct_chg <= -25.0:
                flags.append(f"990 revenue {pct_chg:.0f}% YoY")

    return {
        "freshness": freshness,
        "days_since_review": days,
        "avg_score": avg_score,
        "flags": flags,
    }


def compute_overview(
    *,
    orgs: list[dict[str, Any]],
    causes: list[dict[str, Any]],
    all_grants: list[dict[str, Any]],
    all_contributions: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    slates: list[dict[str, Any]],
    settings: dict[str, Any],
    portfolio_context: dict[str, Any] | None = None,
    timeframe: str = "12m",
    year: int | None = None,
    channel: str = "all",
    custom_from: str = "",
    custom_to: str = "",
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Compute complete Giving Planner analytics snapshot."""
    today = reference_date or date.today()
    all_dates = [g["grant_date"] for g in all_grants] + [c["contrib_date"] for c in all_contributions]
    date_from, date_to, tf_label = resolve_timeframe(
        timeframe,
        year=year,
        custom_from=custom_from,
        custom_to=custom_to,
        reference_date=today,
        all_dates=all_dates,
    )
    active_months = _months_between(date_from, date_to)

    # Filter grants by window & channel
    valid_grants = [
        g
        for g in all_grants
        if g.get("status") != "cancelled"
        and date_from <= g["grant_date"] <= date_to
        and (channel == "all" or g.get("channel") == channel)
    ]
    all_active_grants = [g for g in all_grants if g.get("status") != "cancelled"]

    # Filter contributions by window
    win_contribs = [
        c
        for c in all_contributions
        if "cancel" not in str(c.get("status") or "").lower()
        and date_from <= c["contrib_date"] <= date_to
    ]

    # Per-org grant stats (windowed + all-time)
    org_win_grants: dict[str, list[dict[str, Any]]] = defaultdict(list)
    org_all_grants: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for g in valid_grants:
        org_win_grants[g["org_id"]].append(g)
    for g in all_active_grants:
        org_all_grants[g["org_id"]].append(g)

    cadence_months = int(settings.get("review_cadence_months") or 12)
    trailing_12m_cutoff = (today - timedelta(days=365)).isoformat()

    enriched_orgs: list[dict[str, Any]] = []
    attention_items: list[dict[str, Any]] = []
    overdue_count = 0
    unreviewed_active_count = 0
    reviewed_active_count = 0

    for org in orgs:
        oid = org["id"]
        w_list = org_win_grants.get(oid, [])
        a_list = org_all_grants.get(oid, [])
        t12_list = [g for g in a_list if g["grant_date"] >= trailing_12m_cutoff]

        win_total = round(sum(float(g["amount_usd"]) for g in w_list), 2)
        all_total = round(sum(float(g["amount_usd"]) for g in a_list), 2)
        t12_total = round(sum(float(g["amount_usd"]) for g in t12_list), 2)
        last_grant_date = max((g["grant_date"] for g in a_list), default="")
        cadence_info = _detect_cadence(
            [g["grant_date"] for g in a_list],
            [float(g["amount_usd"]) for g in a_list],
        )

        has_recent = len(t12_list) > 0
        audit_meta = _compute_org_audit_status(
            org,
            cadence_months=cadence_months,
            has_recent_grants=has_recent,
            today=today,
        )
        if has_recent or org.get("status") == "active":
            if audit_meta["freshness"] == "overdue":
                overdue_count += 1
            elif audit_meta["freshness"] == "unreviewed":
                unreviewed_active_count += 1
            elif audit_meta["freshness"] in {"fresh", "due_soon"}:
                reviewed_active_count += 1

        if audit_meta["flags"] and (has_recent or org.get("status") == "active"):
            severity = (
                "danger"
                if org.get("verdict") in {"trim", "sunset"} or audit_meta["freshness"] == "overdue"
                else "warn"
            )
            attention_items.append(
                {
                    "kind": "org_audit",
                    "severity": severity,
                    "org_id": oid,
                    "org_name": org["name"],
                    "trailing_12m_usd": t12_total,
                    "flags": audit_meta["flags"],
                }
            )

        latest_990 = org.get("latest_990")
        prog_pct = None
        off_pct = None
        if latest_990 and latest_990.get("total_expenses_usd") and float(latest_990["total_expenses_usd"]) > 0:
            exp_v = float(latest_990["total_expenses_usd"])
            if latest_990.get("program_expenses_usd") is not None:
                prog_pct = round(float(latest_990["program_expenses_usd"]) / exp_v * 100.0, 1)
            if latest_990.get("officer_comp_usd") is not None:
                off_pct = round(float(latest_990["officer_comp_usd"]) / exp_v * 100.0, 2)

        enriched_orgs.append(
            {
                **org,
                "window_granted_usd": win_total,
                "window_grant_count": len(w_list),
                "trailing_12m_usd": t12_total,
                "all_time_granted_usd": all_total,
                "all_time_grant_count": len(a_list),
                "last_grant_date": last_grant_date,
                "cadence": cadence_info["cadence"],
                "cadence_label": cadence_info["label"],
                "typical_grant_usd": cadence_info["typical_amount_usd"],
                "freshness": audit_meta["freshness"],
                "days_since_review": audit_meta["days_since_review"],
                "avg_score": audit_meta["avg_score"],
                "flags": audit_meta["flags"],
                "program_expense_pct": prog_pct,
                "officer_comp_pct": off_pct,
            }
        )

    enriched_orgs.sort(key=lambda o: (-float(o["window_granted_usd"]), -float(o["all_time_granted_usd"]), o["name"].lower()))
    attention_items.sort(key=lambda a: (0 if a["severity"] == "danger" else 1, -float(a.get("trailing_12m_usd") or 0.0)))

    # Grant KPIs
    total_granted = round(sum(float(g["amount_usd"]) for g in valid_grants), 2)
    daf_granted = round(sum(float(g["amount_usd"]) for g in valid_grants if g.get("channel") == "daf"), 2)
    direct_granted = round(sum(float(g["amount_usd"]) for g in valid_grants if g.get("channel") != "daf"), 2)
    unique_orgs_granted = len({g["org_id"] for g in valid_grants})
    annualized_granted = round((total_granted / active_months) * 12.0, 2) if total_granted > 0 else 0.0

    # Top-3 concentration
    by_org_tot = sorted(
        (sum(float(g["amount_usd"]) for g in lst) for lst in org_win_grants.values()),
        reverse=True,
    )
    top3_share_pct = round(sum(by_org_tot[:3]) / total_granted * 100.0, 1) if total_granted > 0 else 0.0

    # Contribution & Tax Leverage KPIs
    total_contrib_fmv = round(sum(float(c["fmv_usd"]) for c in win_contribs), 2)
    stock_contrib_fmv = round(sum(float(c["fmv_usd"]) for c in win_contribs if c.get("asset_kind") in {"stock", "etf_fund"}), 2)
    cash_contrib_fmv = round(total_contrib_fmv - stock_contrib_fmv, 2)
    contribs_with_basis = [c for c in win_contribs if c.get("cost_basis_usd") is not None]
    known_basis_fmv = round(sum(float(c["fmv_usd"]) for c in contribs_with_basis), 2)
    known_basis_total = round(sum(float(c["cost_basis_usd"]) for c in contribs_with_basis), 2)
    avoided_gain_usd = round(max(0.0, known_basis_fmv - known_basis_total), 2)
    estimated_date_contribs = sum(1 for c in win_contribs if c.get("date_estimated"))
    estimated_date_contribs_usd = round(
        sum(float(c["fmv_usd"]) for c in win_contribs if c.get("date_estimated")), 2
    )
    all_estimated_date_contribs = sum(1 for c in all_contributions if c.get("date_estimated"))

    marg_rate = float(settings.get("marginal_fed_state_rate_pct") or 37.0) / 100.0
    ltcg_rate = float(settings.get("ltcg_rate_pct") or 23.8) / 100.0
    est_deduction_savings = round(total_contrib_fmv * marg_rate, 2)
    est_ltcg_avoided_tax = round(avoided_gain_usd * ltcg_rate, 2)
    est_total_tax_leverage = round(est_deduction_savings + est_ltcg_avoided_tax, 2)

    # DAF Balance & Payout Pacing
    latest_ckpt = checkpoints[0] if checkpoints else None
    daf_balance_usd: float | None = None
    daf_balance_as_of = ""
    daf_balance_source = "none"
    daf_holdings: list[dict[str, Any]] = []
    if latest_ckpt:
        base_bal = float(latest_ckpt["balance_usd"])
        base_dt = latest_ckpt["as_of_date"]
        subsequent_in = sum(
            float(c["fmv_usd"])
            for c in all_contributions
            if c["contrib_date"] > base_dt and not c.get("date_estimated")
        )
        subsequent_out = sum(
            float(g["amount_usd"])
            for g in all_active_grants
            if g.get("channel") == "daf" and g["grant_date"] > base_dt
        )
        daf_balance_usd = round(max(0.0, base_bal + subsequent_in - subsequent_out), 2)
        daf_balance_as_of = base_dt
        daf_balance_source = latest_ckpt.get("source", "manual")
        daf_holdings = latest_ckpt.get("holdings") or []
    elif all_contributions:
        tot_in_all = sum(float(c["fmv_usd"]) for c in all_contributions)
        tot_out_all = sum(float(g["amount_usd"]) for g in all_active_grants if g.get("channel") == "daf")
        daf_balance_usd = round(max(0.0, tot_in_all - tot_out_all), 2)
        daf_balance_source = "estimated_net_flows"

    payout_ratio_pct = round((daf_granted / total_contrib_fmv) * 100.0, 1) if total_contrib_fmv > 0 else None
    net_daf_accumulation = round(total_contrib_fmv - daf_granted, 2)

    if all_estimated_date_contribs > 0:
        attention_items.append(
            {
                "kind": "estimated_dates",
                "severity": "warn",
                "org_id": "",
                "org_name": "Contribution Dates",
                "trailing_12m_usd": 0.0,
                "flags": [
                    f"{all_estimated_date_contribs} Schwab contribution(s) had 01/01/2001 placeholder date — edit inline or drop Brokerage CSV"
                ],
            }
        )
    if daf_balance_usd is not None and daf_balance_usd >= 10000 and (payout_ratio_pct is not None and payout_ratio_pct < 75.0):
        attention_items.append(
            {
                "kind": "daf_pacing",
                "severity": "warn",
                "org_id": "",
                "org_name": "DAF Payout Pacing",
                "trailing_12m_usd": daf_balance_usd,
                "flags": [
                    f"DAF balance ${daf_balance_usd:,.0f} · payout ratio {payout_ratio_pct:.0f}% (accumulated +${net_daf_accumulation:,.0f} in window)"
                ],
            }
        )

    # Cause Allocation (Target vs Actual)
    org_cause_map = {o["id"]: o.get("cause_bucket_id") for o in orgs}
    cause_totals: dict[str | None, float] = defaultdict(float)
    cause_grant_counts: dict[str | None, int] = defaultdict(int)
    cause_org_sets: dict[str | None, set[str]] = defaultdict(set)
    for g in valid_grants:
        cid = org_cause_map.get(g["org_id"])
        cause_totals[cid] += float(g["amount_usd"])
        cause_grant_counts[cid] += 1
        cause_org_sets[cid].add(g["org_id"])

    cause_allocation: list[dict[str, Any]] = []
    target_pct_sum = round(sum(float(c.get("target_pct") or 0.0) for c in causes), 1)
    for c in causes:
        cid = c["id"]
        actual_usd = round(cause_totals.get(cid, 0.0), 2)
        actual_pct = round(actual_usd / total_granted * 100.0, 1) if total_granted > 0 else 0.0
        target_pct = round(float(c.get("target_pct") or 0.0), 1)
        drift_pct = round(actual_pct - target_pct, 1)
        cause_allocation.append(
            {
                "id": cid,
                "slug": c["slug"],
                "name": c["name"],
                "color": c.get("color") or "#4a6318",
                "description": c.get("description") or "",
                "target_pct": target_pct,
                "actual_usd": actual_usd,
                "actual_pct": actual_pct,
                "drift_pct": drift_pct,
                "grant_count": cause_grant_counts.get(cid, 0),
                "org_count": len(cause_org_sets.get(cid, set())),
            }
        )

    unassigned_usd = round(cause_totals.get(None, 0.0), 2)
    if unassigned_usd > 0:
        actual_pct = round(unassigned_usd / total_granted * 100.0, 1) if total_granted > 0 else 0.0
        cause_allocation.append(
            {
                "id": None,
                "slug": "unassigned",
                "name": "Unassigned Orgs",
                "color": "#747b86",
                "description": "Organizations not yet assigned to a cause bucket.",
                "target_pct": 0.0,
                "actual_usd": unassigned_usd,
                "actual_pct": actual_pct,
                "drift_pct": actual_pct,
                "grant_count": cause_grant_counts.get(None, 0),
                "org_count": len(cause_org_sets.get(None, set())),
            }
        )

    # Monthly trend (Dated Contributions vs Grants — excludes 01/01/2001 placeholder rows so they never spike one month)
    month_grants: dict[str, float] = defaultdict(float)
    month_contribs: dict[str, float] = defaultdict(float)
    for g in valid_grants:
        month_grants[g["grant_date"][:7]] += float(g["amount_usd"])
    for c in win_contribs:
        if c.get("date_estimated"):
            continue
        month_contribs[c["contrib_date"][:7]] += float(c["fmv_usd"])

    all_months = sorted(set(month_grants.keys()) | set(month_contribs.keys()))
    monthly_trend = [
        {
            "month": mk,
            "granted_usd": round(month_grants.get(mk, 0.0), 2),
            "contributed_usd": round(month_contribs.get(mk, 0.0), 2),
        }
        for mk in all_months[-24:]
    ]

    # Portfolio Planner optional bridge metrics
    portfolio_summary: dict[str, Any] = {"connected": False, "found": False}
    if portfolio_context and portfolio_context.get("found"):
        tot_inv = float(portfolio_context.get("total_investable_usd") or 0.0)
        leg_inv = float(portfolio_context.get("legacy_value_usd") or 0.0)
        life = portfolio_context.get("life_context") or {}
        ann_spend = float(life.get("annual_spending_usd") or 0.0)
        taxable_usd = sum(
            float(tb.get("value_usd") or 0.0)
            for tb in (portfolio_context.get("tax_buckets") or [])
            if str(tb.get("key") or "").lower() == "taxable"
        )
        portfolio_summary = {
            "connected": True,
            "found": True,
            "as_of_date": portfolio_context.get("as_of_date") or "",
            "is_sample_portfolio": bool(portfolio_context.get("is_sample_portfolio")),
            "total_investable_usd": round(tot_inv, 2),
            "legacy_value_usd": round(leg_inv, 2),
            "taxable_usd": round(taxable_usd, 2),
            "annual_spending_usd": round(ann_spend, 2),
            "giving_pct_of_portfolio": round((annualized_granted / tot_inv) * 100.0, 2) if tot_inv > 0 else None,
            "giving_pct_of_spending": round((annualized_granted / ann_spend) * 100.0, 1) if ann_spend > 0 else None,
        }

    # Available calendar years for selector
    avail_years = sorted(
        {int(d[:4]) for d in all_dates if len(d) >= 4 and d[:4].isdigit()},
        reverse=True,
    )
    if today.year not in avail_years:
        avail_years.insert(0, today.year)

    draft_slates = [s for s in slates if s.get("status") == "draft"]
    draft_slate_total = round(sum(float(s.get("total_planned_usd") or 0.0) for s in draft_slates), 2)

    return {
        "timeframe": timeframe,
        "timeframe_label": tf_label,
        "date_from": date_from,
        "date_to": date_to,
        "active_months": active_months,
        "channel": channel,
        "available_years": avail_years,
        "is_sample_data": bool(settings.get("is_sample_data")),
        "kpis": {
            "total_granted_usd": total_granted,
            "daf_granted_usd": daf_granted,
            "direct_granted_usd": direct_granted,
            "annualized_granted_usd": annualized_granted,
            "grant_count": len(valid_grants),
            "org_count_granted": unique_orgs_granted,
            "top3_concentration_pct": top3_share_pct,
            "annual_target_usd": float(settings.get("annual_giving_target_usd") or 0.0),
            "total_contributed_usd": total_contrib_fmv,
            "stock_contributed_usd": stock_contrib_fmv,
            "cash_contributed_usd": cash_contrib_fmv,
            "contrib_count": len(win_contribs),
            "estimated_date_contribs": estimated_date_contribs,
            "estimated_date_contribs_usd": estimated_date_contribs_usd,
            "all_estimated_date_contribs": all_estimated_date_contribs,
            "avoided_gain_usd": avoided_gain_usd,
            "est_deduction_savings_usd": est_deduction_savings,
            "est_ltcg_avoided_tax_usd": est_ltcg_avoided_tax,
            "est_total_tax_leverage_usd": est_total_tax_leverage,
            "daf_balance_usd": daf_balance_usd,
            "daf_balance_as_of": daf_balance_as_of,
            "daf_balance_source": daf_balance_source,
            "daf_holdings": daf_holdings,
            "payout_ratio_pct": payout_ratio_pct,
            "net_daf_accumulation_usd": net_daf_accumulation,
            "overdue_orgs_count": overdue_count,
            "unreviewed_active_count": unreviewed_active_count,
            "reviewed_active_count": reviewed_active_count,
            "total_active_orgs": overdue_count + unreviewed_active_count + reviewed_active_count,
            "draft_slate_total_usd": draft_slate_total,
        },
        "cause_allocation": cause_allocation,
        "target_pct_sum": target_pct_sum,
        "monthly_trend": monthly_trend,
        "attention_items": attention_items[:12],
        "organizations": enriched_orgs,
        "portfolio_bridge": portfolio_summary,
    }
