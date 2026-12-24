from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any


def _parse_iso(d: str) -> date | None:
    try:
        return date.fromisoformat(str(d)[:10])
    except ValueError:
        return None


def resolve_timeframe(
    *,
    timeframe: str = "12m",
    year: int | None = None,
    month: str = "",
    date_from: str = "",
    date_to: str = "",
    all_dates: list[str] | None = None,
) -> tuple[str, str, str]:
    """Return (start_iso, end_iso, human_label) anchored to latest transaction date or today."""
    valid_dates = sorted(d for d in (all_dates or []) if len(d) >= 10)
    anchor = _parse_iso(valid_dates[-1]) if valid_dates else date.today()
    if anchor is None:
        anchor = date.today()

    tf = (timeframe or "12m").strip().lower()
    if tf == "custom" and (date_from or date_to):
        s = date_from or (valid_dates[0] if valid_dates else anchor.replace(day=1).isoformat())
        e = date_to or anchor.isoformat()
        return s, e, f"{s} to {e}"
    if tf == "month" and month and len(month) == 7:
        try:
            y, m = int(month[:4]), int(month[5:7])
            first = date(y, m, 1)
            nxt = date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
            last = nxt - timedelta(days=1)
            return first.isoformat(), last.isoformat(), first.strftime("%b %Y")
        except ValueError:
            pass
    if tf == "full_year":
        target_year = year or anchor.year
        return f"{target_year}-01-01", f"{target_year}-12-31", f"Full Year {target_year}"
    if tf == "ytd":
        target_year = year or anchor.year
        end_d = date(target_year, 12, 31) if target_year < anchor.year else anchor
        return f"{target_year}-01-01", end_d.isoformat(), f"YTD {target_year}"
    if tf == "all":
        s = valid_dates[0] if valid_dates else date(anchor.year, 1, 1).isoformat()
        e = valid_dates[-1] if valid_dates else anchor.isoformat()
        return s, e, "All Time"

    # Default: trailing 12 months ending on anchor
    # Start on first day of the month 11 months before anchor's month (clean 12 full/current months)
    start_month = anchor.month - 11
    start_year = anchor.year
    while start_month <= 0:
        start_month += 12
        start_year -= 1
    start = date(start_year, start_month, 1)
    return start.isoformat(), anchor.isoformat(), "Trailing 12 Months"


def _compute_deduped_transfer_flows(txs: list[dict[str, Any]]) -> dict[str, float]:
    """
    Compute Net Brokerage Draws and Net LLC Funding without double-counting when both sides
    of an internal transfer (e.g., Schwab CSV + Chase CSV) are imported.

    Direct Brokerage <-> LLC transfers (entity_scope="llc" with transfer_subtype
    "schwab_draw" / "schwab_contribution") count in both Net Brokerage Draw (LLC slice)
    and Net LLC Funding (brokerage slice).
    """
    schwab_legs: list[dict[str, Any]] = []
    llc_personal_legs: list[dict[str, Any]] = []

    for t in txs:
        if t.get("flow_kind") != "transfer":
            continue
        sub = t.get("transfer_subtype") or ""
        if sub in {"schwab_draw", "schwab_contribution"}:
            schwab_legs.append(t)
        elif sub in {"llc_funding", "llc_draw"}:
            llc_personal_legs.append(t)

    def _dedupe_moves(
        legs: list[dict[str, Any]],
        positive_subtypes: set[str],
    ) -> list[tuple[bool, float, bool]]:
        # Pair opposite-account legs with equal abs(amount) within 5 days so each economic move counts once.
        used: set[int] = set()
        moves: list[tuple[bool, float, bool]] = []
        parsed = []
        for idx, leg in enumerate(legs):
            d = _parse_iso(leg["tx_date"]) or date.today()
            parsed.append((idx, d, round(abs(float(leg["amount_usd"])), 2), leg))

        for i, d_i, amt_i, leg_i in parsed:
            if i in used:
                continue
            used.add(i)
            involves_llc = leg_i.get("entity_scope") == "llc"
            # Find a matching counter-leg in a different account
            for j, d_j, amt_j, leg_j in parsed:
                if j in used:
                    continue
                if leg_j["account_id"] == leg_i["account_id"]:
                    continue
                if amt_j == amt_i and abs((d_j - d_i).days) <= 5 and (float(leg_i["amount_usd"]) * float(leg_j["amount_usd"]) < 0):
                    used.add(j)
                    if leg_j.get("entity_scope") == "llc":
                        involves_llc = True
                    break
            is_inflow = leg_i.get("transfer_subtype") in positive_subtypes
            moves.append((is_inflow, amt_i, involves_llc))
        return moves

    schwab_moves = _dedupe_moves(schwab_legs, {"schwab_draw"})
    schwab_in = sum(amt for is_in, amt, _ in schwab_moves if is_in)
    schwab_out = sum(amt for is_in, amt, _ in schwab_moves if not is_in)
    schwab_in_llc = sum(amt for is_in, amt, is_llc in schwab_moves if is_in and is_llc)
    schwab_out_llc = sum(amt for is_in, amt, is_llc in schwab_moves if (not is_in) and is_llc)
    schwab_in_personal = schwab_in - schwab_in_llc

    llc_personal_moves = _dedupe_moves(llc_personal_legs, {"llc_funding"})
    llc_pers_in = sum(amt for is_in, amt, _ in llc_personal_moves if is_in)
    llc_pers_out = sum(amt for is_in, amt, _ in llc_personal_moves if not is_in)

    llc_from_brokerage = schwab_in_llc - schwab_out_llc
    llc_from_personal = llc_pers_in - llc_pers_out
    llc_total_in = llc_pers_in + schwab_in_llc
    llc_total_out = llc_pers_out + schwab_out_llc

    return {
        "schwab_draws_usd": round(schwab_in, 2),
        "schwab_draws_personal_usd": round(schwab_in_personal, 2),
        "schwab_draws_llc_usd": round(schwab_in_llc, 2),
        "schwab_contributions_usd": round(schwab_out, 2),
        "net_schwab_draw_usd": round(schwab_in - schwab_out, 2),
        "llc_funding_in_usd": round(llc_total_in, 2),
        "llc_draws_out_usd": round(llc_total_out, 2),
        "llc_from_brokerage_usd": round(llc_from_brokerage, 2),
        "llc_from_personal_usd": round(llc_from_personal, 2),
        "net_llc_funding_usd": round(llc_total_in - llc_total_out, 2),
    }


_TRANSFER_LIKE_RE = re.compile(
    r"(?i)\b("
    r"electronic\s+(?:withdrawal|deposit|transfer|pmt|payment)|"
    r"ach|wire|transfer|xfer|moneylink|online\s+transfer|"
    r"schwab|chase|jpmorgan|payment\s+thank|autopay|cardmember|"
    r"bank\s+transfer|external\s+transfer|internal\s+transfer|book\s+transfer"
    r")\b"
)


def _is_schwab_account(acc: dict[str, Any]) -> bool:
    inst = str(acc.get("institution") or "").lower()
    name = str(acc.get("name") or "").lower()
    return ("schwab" in inst) or ("schwab" in name) or (acc.get("account_type") == "brokerage_cash")


def _infer_pair_subtype(out_acc: dict[str, Any], in_acc: dict[str, Any]) -> str:
    if in_acc.get("account_type") == "credit_card":
        return "cc_payment"
    # Brokerage Cash account <-> Checking is a true portfolio draw/contribution
    if out_acc.get("account_type") == "brokerage_cash" and in_acc.get("account_type") != "brokerage_cash":
        return "schwab_draw"
    if in_acc.get("account_type") == "brokerage_cash" and out_acc.get("account_type") != "brokerage_cash":
        return "schwab_contribution"
    out_scope = out_acc.get("entity_scope") or "personal"
    in_scope = in_acc.get("entity_scope") or "personal"
    if out_scope == "personal" and in_scope == "llc":
        return "llc_funding"
    if out_scope == "llc" and in_scope == "personal":
        return "llc_draw"
    # Two personal checking accounts (e.g. Schwab Checking <-> Chase Checking) are an internal transfer
    # so Brokerage -> Schwab Checking -> Chase Checking is never double-counted as two brokerage draws!
    return "internal_transfer"


def find_cross_account_transfer_matches(
    *,
    all_transactions: list[dict[str, Any]],
    accounts: list[dict[str, Any]],
    max_days: int = 5,
) -> list[dict[str, Any]]:
    """
    Match opaque/unlinked cross-account transfers 1-to-1 across the user's accounts
    (e.g. Schwab 'Electronic Withdrawal' -$12k <-> Chase Checking +$12k or Chase CC Payment +$3.4k).
    """
    acc_by_id = {a["id"]: a for a in accounts}
    outflows: list[tuple[dict[str, Any], date, float]] = []
    inflows: list[tuple[dict[str, Any], date, float]] = []

    for t in all_transactions:
        acc = acc_by_id.get(t["account_id"])
        if not acc:
            continue
        fk = t.get("flow_kind") or "expense"
        if fk == "tax":
            continue
        # Respect explicit manual user categorization as non-transfer
        if t.get("manual_lock") and fk != "transfer":
            continue
        amt = round(float(t.get("amount_usd") or 0.0), 2)
        if abs(amt) < 1.0:
            continue
        d = _parse_iso(t.get("tx_date", ""))
        if d is None:
            continue

        if amt < 0:
            # Credit card outflows are purchases, never bank transfer sources
            if acc.get("account_type") == "credit_card":
                continue
            outflows.append((t, d, abs(amt)))
        else:
            # On a credit card, only payment/transfer credits can be transfer legs (not merchant refunds)
            if acc.get("account_type") == "credit_card":
                src_type_low = str(t.get("source_type") or "").lower()
                if fk != "transfer" and src_type_low != "payment":
                    continue
            inflows.append((t, d, amt))

    inflows_by_amt: dict[float, list[tuple[dict[str, Any], date, float]]] = defaultdict(list)
    for item in inflows:
        inflows_by_amt[item[2]].append(item)

    candidates: list[tuple[int, int, float, dict[str, Any], dict[str, Any], str]] = []
    for out_tx, out_d, amt in outflows:
        out_acc = acc_by_id[out_tx["account_id"]]
        for in_tx, in_d, _ in inflows_by_amt.get(amt, ()):
            if in_tx["account_id"] == out_tx["account_id"]:
                continue
            day_diff = abs((in_d - out_d).days)
            if day_diff > max_days:
                continue
            in_acc = acc_by_id[in_tx["account_id"]]

            out_text = f"{out_tx.get('raw_description', '')} {out_tx.get('source_type', '')}"
            in_text = f"{in_tx.get('raw_description', '')} {in_tx.get('source_type', '')}"
            plausible = (
                out_tx.get("flow_kind") == "transfer"
                or in_tx.get("flow_kind") == "transfer"
                or in_acc.get("account_type") == "credit_card"
                or out_tx.get("category_id") is None
                or bool(_TRANSFER_LIKE_RE.search(out_text))
                or bool(_TRANSFER_LIKE_RE.search(in_text))
            )
            if not plausible:
                continue
            subtype = _infer_pair_subtype(out_acc, in_acc)
            already_paired = 0 if (out_tx.get("flow_kind") == "transfer" and in_tx.get("flow_kind") == "transfer") else 1
            candidates.append((day_diff, already_paired, -amt, out_tx, in_tx, subtype))

    # Closest date first, preserving already-matched transfer pairs
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    used_out: set[str] = set()
    used_in: set[str] = set()
    matches: list[dict[str, Any]] = []

    for day_diff, _, _, out_tx, in_tx, subtype in candidates:
        if out_tx["id"] in used_out or in_tx["id"] in used_in:
            continue
        used_out.add(out_tx["id"])
        used_in.add(in_tx["id"])
        out_acc = acc_by_id[out_tx["account_id"]]
        in_acc = acc_by_id[in_tx["account_id"]]
        matches.append(
            {
                "out_tx": out_tx,
                "in_tx": in_tx,
                "out_account": out_acc,
                "in_account": in_acc,
                "subtype": subtype,
                "day_diff": day_diff,
            }
        )
    return matches


def compute_overview(
    *,
    all_transactions: list[dict[str, Any]],
    accounts: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    user_settings: dict[str, Any],
    scope: str = "combined",
    timeframe: str = "12m",
    year: int | None = None,
    month: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    all_dates = [t["tx_date"] for t in all_transactions if t.get("tx_date")]
    start_iso, end_iso, tf_label = resolve_timeframe(
        timeframe=timeframe,
        year=year,
        month=month,
        date_from=date_from,
        date_to=date_to,
        all_dates=all_dates,
    )

    in_window_all = [t for t in all_transactions if start_iso <= t["tx_date"] <= end_iso]
    scoped_txs = (
        [t for t in in_window_all if t.get("entity_scope") == scope]
        if scope in {"personal", "llc"}
        else in_window_all
    )

    cat_by_id = {c["id"]: c for c in categories}
    opaque_thresh = float(user_settings.get("opaque_threshold_usd") or 250.0)

    baseline_usd = 0.0
    one_off_usd = 0.0
    tax_usd = 0.0
    taxes_paid_gross_usd = 0.0
    tax_refunds_usd = 0.0
    income_usd = 0.0
    uncategorized_count = 0
    uncategorized_usd = 0.0

    # Personal vs LLC totals (always computed over full time window for side-by-side context)
    split_totals = {
        "personal": {"baseline_usd": 0.0, "one_off_usd": 0.0, "total_usd": 0.0, "tax_usd": 0.0, "income_usd": 0.0},
        "llc": {"baseline_usd": 0.0, "one_off_usd": 0.0, "total_usd": 0.0, "tax_usd": 0.0, "income_usd": 0.0},
    }
    for t in in_window_all:
        s_key = "llc" if t.get("entity_scope") == "llc" else "personal"
        fk = t.get("flow_kind") or "expense"
        amt = float(t.get("amount_usd") or 0.0)
        if fk in {"expense", "refund"}:
            spend_delta = -amt  # negative outflow becomes positive spend; positive refund nets down
            if t.get("is_one_off"):
                split_totals[s_key]["one_off_usd"] += spend_delta
            else:
                split_totals[s_key]["baseline_usd"] += spend_delta
            split_totals[s_key]["total_usd"] += spend_delta
        elif fk == "tax":
            split_totals[s_key]["tax_usd"] += -amt
        elif fk == "income":
            split_totals[s_key]["income_usd"] += amt

    for s_key in split_totals:
        for k in split_totals[s_key]:
            split_totals[s_key][k] = round(split_totals[s_key][k], 2)

    cat_agg: dict[str, dict[str, Any]] = {}
    monthly_cat_agg: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    monthly_agg: dict[str, dict[str, float]] = defaultdict(
        lambda: {
            "baseline_usd": 0.0,
            "one_off_usd": 0.0,
            "total_usd": 0.0,
            "tax_usd": 0.0,
            "income_usd": 0.0,
            "personal_usd": 0.0,
            "llc_usd": 0.0,
        }
    )
    merchant_agg: dict[str, dict[str, Any]] = {}

    for t in scoped_txs:
        fk = t.get("flow_kind") or "expense"
        amt = float(t.get("amount_usd") or 0.0)
        ym = t["tx_date"][:7]
        if fk in {"expense", "refund"}:
            spend = -amt
            if t.get("is_one_off"):
                one_off_usd += spend
                monthly_agg[ym]["one_off_usd"] += spend
            else:
                baseline_usd += spend
                monthly_agg[ym]["baseline_usd"] += spend
            monthly_agg[ym]["total_usd"] += spend
            if t.get("entity_scope") == "llc":
                monthly_agg[ym]["llc_usd"] += spend
            else:
                monthly_agg[ym]["personal_usd"] += spend

            cid = t.get("category_id") or "__uncategorized__"
            if cid == "__uncategorized__":
                uncategorized_count += 1
                uncategorized_usd += spend
                c_meta = {"id": "__uncategorized__", "slug": "uncategorized", "name": "Uncategorized", "color": "#94a3b8", "entity_scope": t.get("entity_scope") or "personal"}
            else:
                c_meta = cat_by_id.get(cid) or {"id": cid, "slug": "other", "name": t.get("category_name") or "Other", "color": t.get("category_color") or "#64748b", "entity_scope": t.get("entity_scope") or "personal"}

            entry = cat_agg.setdefault(
                cid,
                {
                    "category_id": c_meta["id"],
                    "slug": c_meta["slug"],
                    "name": c_meta["name"],
                    "color": c_meta["color"],
                    "entity_scope": c_meta["entity_scope"],
                    "baseline_usd": 0.0,
                    "one_off_usd": 0.0,
                    "total_usd": 0.0,
                    "tx_count": 0,
                },
            )
            if t.get("is_one_off"):
                entry["one_off_usd"] += spend
            else:
                entry["baseline_usd"] += spend
            entry["total_usd"] += spend
            entry["tx_count"] += 1

            m_cat = monthly_cat_agg[ym].setdefault(
                cid,
                {
                    "category_id": c_meta["id"],
                    "slug": c_meta["slug"],
                    "name": c_meta["name"],
                    "color": c_meta["color"],
                    "entity_scope": c_meta["entity_scope"],
                    "baseline_usd": 0.0,
                    "one_off_usd": 0.0,
                    "total_usd": 0.0,
                    "tx_count": 0,
                },
            )
            if t.get("is_one_off"):
                m_cat["one_off_usd"] += spend
            else:
                m_cat["baseline_usd"] += spend
            m_cat["total_usd"] += spend
            m_cat["tx_count"] += 1

            mkey = t.get("merchant_key") or t.get("merchant_name") or "UNKNOWN"
            mentry = merchant_agg.setdefault(
                mkey,
                {
                    "merchant_key": mkey,
                    "merchant_name": t.get("merchant_name") or t.get("raw_description") or "Unknown",
                    "category_name": c_meta["name"],
                    "entity_scope": t.get("entity_scope") or "personal",
                    "total_usd": 0.0,
                    "tx_count": 0,
                },
            )
            mentry["total_usd"] += spend
            mentry["tx_count"] += 1
        elif fk == "tax":
            tax_usd += -amt
            if amt < 0:
                taxes_paid_gross_usd += -amt
            elif amt > 0:
                tax_refunds_usd += amt
            monthly_agg[ym]["tax_usd"] += -amt
        elif fk == "income":
            income_usd += amt
            monthly_agg[ym]["income_usd"] += amt

    total_spend_usd = round(baseline_usd + one_off_usd, 2)
    baseline_usd = round(baseline_usd, 2)
    one_off_usd = round(one_off_usd, 2)
    tax_usd = round(tax_usd, 2)
    taxes_paid_gross_usd = round(taxes_paid_gross_usd, 2)
    tax_refunds_usd = round(tax_refunds_usd, 2)
    income_usd = round(income_usd, 2)
    uncategorized_usd = round(uncategorized_usd, 2)

    # Category list sorted by total spend descending
    cat_list = []
    for item in cat_agg.values():
        item["baseline_usd"] = round(item["baseline_usd"], 2)
        item["one_off_usd"] = round(item["one_off_usd"], 2)
        item["total_usd"] = round(item["total_usd"], 2)
        item["share_pct"] = round((item["total_usd"] / total_spend_usd * 100.0), 1) if total_spend_usd > 0 else 0.0
        cat_list.append(item)
    cat_list.sort(key=lambda x: x["total_usd"], reverse=True)

    # Monthly series sorted chronologically
    monthly_series = []
    for ym in sorted(monthly_agg.keys()):
        m = monthly_agg[ym]
        m_total = round(m["total_usd"], 2)
        m_cats = []
        for item in monthly_cat_agg.get(ym, {}).values():
            c_tot = round(item["total_usd"], 2)
            m_cats.append(
                {
                    **item,
                    "baseline_usd": round(item["baseline_usd"], 2),
                    "one_off_usd": round(item["one_off_usd"], 2),
                    "total_usd": c_tot,
                    "share_pct": round((c_tot / m_total * 100.0), 1) if m_total > 0 else 0.0,
                }
            )
        m_cats.sort(key=lambda x: x["total_usd"], reverse=True)
        monthly_series.append(
            {
                "month": ym,
                "baseline_usd": round(m["baseline_usd"], 2),
                "one_off_usd": round(m["one_off_usd"], 2),
                "total_usd": m_total,
                "tax_usd": round(m["tax_usd"], 2),
                "income_usd": round(m["income_usd"], 2),
                "personal_usd": round(m["personal_usd"], 2),
                "llc_usd": round(m["llc_usd"], 2),
                "top_categories": m_cats,
            }
        )

    active_months = max(1, len(monthly_series))
    monthly_baseline_avg = round(baseline_usd / active_months, 2) if scoped_txs else 0.0
    monthly_total_avg = round(total_spend_usd / active_months, 2) if scoped_txs else 0.0
    annualized_baseline = round(monthly_baseline_avg * 12.0, 2)
    annualized_total = round(monthly_total_avg * 12.0, 2)

    top_merchants = sorted(
        (
            {**m, "total_usd": round(m["total_usd"], 2)}
            for m in merchant_agg.values()
            if m["total_usd"] > 0
        ),
        key=lambda x: x["total_usd"],
        reverse=True,
    )[:15]

    # Quick Triage queue (computed over ALL transactions so nothing gets missed outside current date filter)
    triage_items = []
    global_uncategorized = 0
    global_opaque_pending = 0
    for t in all_transactions:
        fk = t.get("flow_kind") or "expense"
        is_uncat = (fk in {"expense", "refund"}) and not t.get("category_id")
        is_big_opaque = bool(t.get("is_opaque")) and not t.get("triage_reviewed") and abs(float(t.get("amount_usd") or 0.0)) >= opaque_thresh
        if is_uncat:
            global_uncategorized += 1
        if is_big_opaque:
            global_opaque_pending += 1
        if is_uncat or is_big_opaque:
            reason = "uncategorized_opaque" if (is_uncat and is_big_opaque) else ("uncategorized" if is_uncat else "opaque_large")
            triage_items.append({**t, "triage_reason": reason})

    triage_items.sort(key=lambda x: (abs(float(x.get("amount_usd") or 0.0)), x.get("tx_date", "")), reverse=True)

    transfer_flows = _compute_deduped_transfer_flows(in_window_all)
    available_years = sorted({int(d[:4]) for d in all_dates if len(d) >= 4}, reverse=True)
    available_months = sorted({d[:7] for d in all_dates if len(d) >= 7}, reverse=True)

    is_sample = bool(accounts) and all(a.get("notes") == "[sample]" for a in accounts)

    return {
        "scope": scope,
        "timeframe": timeframe,
        "timeframe_label": tf_label,
        "date_from": start_iso,
        "date_to": end_iso,
        "active_months": active_months,
        "transaction_count": len(scoped_txs),
        "total_all_transactions": len(all_transactions),
        "is_sample_data": is_sample,
        "kpis": {
            "baseline_spend_usd": baseline_usd,
            "one_off_spend_usd": one_off_usd,
            "total_spend_usd": total_spend_usd,
            "monthly_baseline_avg_usd": monthly_baseline_avg,
            "monthly_total_avg_usd": monthly_total_avg,
            "annualized_baseline_usd": annualized_baseline,
            "annualized_total_usd": annualized_total,
            "taxes_usd": tax_usd,
            "taxes_paid_gross_usd": taxes_paid_gross_usd,
            "tax_refunds_usd": tax_refunds_usd,
            "income_usd": income_usd,
            "uncategorized_count": uncategorized_count,
            "uncategorized_usd": uncategorized_usd,
            **transfer_flows,
        },
        "entity_split": split_totals,
        "categories": cat_list,
        "monthly_trend": monthly_series,
        "top_merchants": top_merchants,
        "triage": {
            "opaque_threshold_usd": opaque_thresh,
            "uncategorized_total_count": global_uncategorized,
            "opaque_pending_count": global_opaque_pending,
            "total_count": len(triage_items),
            "items": triage_items[:500],
        },
        "available_years": available_years,
        "available_months": available_months,
    }
