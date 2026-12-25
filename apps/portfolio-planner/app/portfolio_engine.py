from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any

import numpy as np

from app.db import Database
from app.market_data import FALLBACK_ETF_PROFILES
from app.privacy import is_cusip_symbol, parse_bond_metadata, suggest_classification

# Institution-aware preferred index ETFs/mutual funds when suggesting a buy proxy
INSTITUTION_PROXY_PREFS: dict[str, dict[str, list[str]]] = {
    "fidelity": {
        "us_equity": ["FSKAX", "FXAIX", "VTI"],
        "intl_equity": ["FTIHX", "FSPSX", "VXUS"],
        "bonds": ["FXNAX", "BND"],
        "cash": ["SPAXX", "SGOV"],
    },
    "vanguard": {
        "us_equity": ["VTI", "VOO", "VTSAX"],
        "intl_equity": ["VXUS", "VTIAX"],
        "bonds": ["BND", "VBTLX"],
        "cash": ["VMFXX", "VUSXX", "SGOV"],
    },
    "schwab": {
        "us_equity": ["SWTSX", "SCHB", "VTI"],
        "us_large": ["SCHX", "SWPPX"],
        "us_large_value": ["SCHV", "FNDX"],
        "us_small": ["SCHA"],
        "us_small_value": ["AVUV", "FNDA"],
        "intl_equity": ["SWISX", "SCHF", "VXUS"],
        "intl_large": ["SCHF", "SWISX"],
        "intl_small": ["SCHC"],
        "emerging_markets": ["SCHE"],
        "us_reit": ["SCHH"],
        "bonds": ["SWAGX", "SCHZ", "BND"],
        "tips": ["SCHP"],
        "intermediate_treasuries": ["SCHR", "VGIT"],
        "short_treasuries": ["SCHO", "VGSH"],
        "short_term_treasuries": ["SCHO", "VGSH"],
        "cash": ["SWVXX", "SGOV"],
    },
}


def _days_since(iso_date: str, today: date | None = None) -> int | None:
    if not iso_date:
        return None
    try:
        d = date.fromisoformat(iso_date[:10])
        return max(0, ((today or date.today()) - d).days)
    except ValueError:
        return None


def _leaf_buckets(target_buckets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parent_ids = {b["parent_id"] for b in target_buckets if b.get("parent_id")}
    return [b for b in target_buckets if b["id"] not in parent_ids] or list(target_buckets)


def _flyer_bucket(target_buckets: list[dict[str, Any]]) -> dict[str, Any] | None:
    leaves = _leaf_buckets(target_buckets)
    for b in leaves:
        if b.get("is_flyer_sleeve"):
            return b
    for b in leaves:
        if any(k in b["slug"].lower() or k in b["name"].lower() for k in ("flyer", "speculative", "individual", "satellite")):
            return b
    return None


def _resolve_splits(
    holding: dict[str, Any],
    classifications: dict[str, dict[str, Any]],
    target_buckets: list[dict[str, Any]],
    market_info: dict[str, Any] | None,
) -> tuple[str, list[dict[str, Any]], str]:
    """Return (asset_kind, normalized_splits, classification_source)."""
    leaves = _leaf_buckets(target_buckets)
    valid_ids = {b["id"] for b in (leaves or target_buckets)}
    sym_key = holding["symbol_key"]
    saved = classifications.get(sym_key)
    if saved and saved.get("splits"):
        splits = [s for s in saved["splits"] if s.get("bucket_id") in valid_ids and float(s.get("weight_pct") or 0) > 0]
        if splits:
            tot = sum(float(s["weight_pct"]) for s in splits)
            norm = [{"bucket_id": s["bucket_id"], "weight_pct": round(float(s["weight_pct"]) / tot * 100.0, 2)} for s in splits]
            return str(saved.get("asset_kind") or "etf"), norm, str(saved.get("source") or "user")

    suggested = suggest_classification(
        holding.get("ticker", ""),
        holding.get("name", ""),
        bool(holding.get("is_cash")),
        target_buckets,
        market_info=market_info,
    )
    splits = [s for s in suggested["splits"] if s.get("bucket_id") in valid_ids and float(s.get("weight_pct") or 0) > 0]
    if not splits and target_buckets:
        leaves = _leaf_buckets(target_buckets)
        splits = [{"bucket_id": leaves[0]["id"], "weight_pct": 100.0}]
    tot = sum(float(s["weight_pct"]) for s in splits) or 100.0
    norm = [{"bucket_id": s["bucket_id"], "weight_pct": round(float(s["weight_pct"]) / tot * 100.0, 2)} for s in splits]
    return suggested["asset_kind"], norm, "auto"


def _effective_sector_weights(
    ticker: str,
    asset_kind: str,
    saved_cls: dict[str, Any] | None,
    market_info: dict[str, Any] | None,
) -> dict[str, float]:
    sym = (ticker or "").strip().upper()
    if asset_kind in {"cash", "bond"}:
        return {}
    if market_info and market_info.get("sector_weights"):
        return dict(market_info["sector_weights"])
    if sym in FALLBACK_ETF_PROFILES:
        return dict(FALLBACK_ETF_PROFILES[sym]["sector_weights"])
    sector = (saved_cls or {}).get("sector") or (market_info or {}).get("sector") or ""
    if sector:
        return {str(sector): 100.0}
    return {}


def compute_portfolio_overview(
    *,
    latest_account_snaps: list[dict[str, Any]],
    all_snapshots: list[dict[str, Any]],
    target_buckets: list[dict[str, Any]],
    classifications: dict[str, dict[str, Any]],
    policy: dict[str, Any],
    market_cache: dict[str, dict[str, Any]],
    pricing_mode: str = "statement",
    today: date | None = None,
) -> dict[str, Any]:
    """Deterministically compute complete portfolio rollups, drift bands, guardrails, and timeline."""
    use_live = pricing_mode == "live"
    legacy_mode = str(policy.get("legacy_handling_mode") or "carve_out")
    if legacy_mode not in {"carve_out", "include_no_sell"}:
        legacy_mode = "carve_out"
    bucket_by_id = {b["id"]: b for b in target_buckets}
    leaves = _leaf_buckets(target_buckets)
    leaf_ids = {b["id"] for b in leaves}

    enriched_accounts: list[dict[str, Any]] = []
    enriched_holdings: list[dict[str, Any]] = []
    tax_bucket_totals: dict[str, float] = {"taxable": 0.0, "tax_deferred": 0.0, "tax_free": 0.0}
    leaf_actual_usd: dict[str, float] = {b["id"]: 0.0 for b in leaves}
    leaf_tax_breakdown: dict[str, dict[str, float]] = {
        b["id"]: {"taxable": 0.0, "tax_deferred": 0.0, "tax_free": 0.0} for b in leaves
    }
    core_sector_usd: dict[str, float] = {}
    total_sector_usd: dict[str, float] = {}
    core_single_stock_totals: dict[str, dict[str, Any]] = {}
    legacy_totals_by_sym: dict[str, dict[str, Any]] = {}

    total_value_usd = 0.0
    core_value_usd = 0.0
    legacy_value_usd = 0.0
    statement_total_usd = 0.0
    total_cost_basis_usd = 0.0
    cost_basis_covered_usd = 0.0
    live_priced_count = 0
    total_quoted_eligible = 0
    latest_quote_ts = ""

    cadence_days = {"quarterly": 95, "semi_annual": 185, "annual": 370}.get(
        str(policy.get("review_cadence") or "quarterly"), 95
    )

    for entry in latest_account_snaps:
        acc = entry["account"]
        snap = entry["snapshot"]
        raw_holdings = entry["holdings"]
        tax_bucket = acc.get("tax_bucket") or "taxable"

        acc_value = 0.0
        acc_stmt_value = 0.0
        acc_holdings_out: list[dict[str, Any]] = []

        for h in raw_holdings:
            sym = (h.get("ticker") or "").strip().upper()
            m_info = market_cache.get(sym) if sym else None
            stmt_val = float(h.get("market_value_usd") or 0.0)
            shares = h.get("shares")
            stmt_price = h.get("price_usd")

            eff_val = stmt_val
            eff_price = stmt_price
            price_source = "statement"

            if not h.get("is_cash") and sym and not is_cusip_symbol(sym) and shares is not None and float(shares) > 0:
                total_quoted_eligible += 1
                if use_live and m_info and m_info.get("quote_price"):
                    eff_price = float(m_info["quote_price"])
                    eff_val = round(float(shares) * eff_price, 2)
                    price_source = "live"
                    live_priced_count += 1
                    q_ts = str(m_info.get("quote_as_of") or m_info.get("updated_at") or "")
                    if q_ts > latest_quote_ts:
                        latest_quote_ts = q_ts
                elif use_live:
                    price_source = "statement_fallback"
            elif m_info and m_info.get("quote_price") and eff_price is None:
                eff_price = float(m_info["quote_price"])

            asset_kind, splits, cls_source = _resolve_splits(h, classifications, target_buckets, m_info)
            saved_cls = classifications.get(h["symbol_key"])

            cost_basis = h.get("cost_basis_usd")
            unrealized_gain_usd: float | None = None
            unrealized_gain_pct: float | None = None
            if cost_basis is not None:
                unrealized_gain_usd = round(eff_val - float(cost_basis), 2)
                if float(cost_basis) > 0:
                    unrealized_gain_pct = round(unrealized_gain_usd / float(cost_basis) * 100.0, 2)
                total_cost_basis_usd += float(cost_basis)
                cost_basis_covered_usd += eff_val

            is_legacy = str(h.get("rebalance_policy") or "normal") == "attrition_only"
            daf_priority = bool(h.get("daf_priority"))
            acc_value += eff_val
            acc_stmt_value += stmt_val
            total_value_usd += eff_val
            if is_legacy:
                legacy_value_usd += eff_val
            else:
                core_value_usd += eff_val
            statement_total_usd += stmt_val
            tax_bucket_totals[tax_bucket] = tax_bucket_totals.get(tax_bucket, 0.0) + eff_val

            include_in_alloc = (not is_legacy) or (legacy_mode == "include_no_sell")

            # Distribute value across leaf buckets via look-through weights
            split_details = []
            for sp in splits:
                bid = sp["bucket_id"]
                wt = float(sp["weight_pct"])
                portion = eff_val * (wt / 100.0)
                if include_in_alloc:
                    if bid in leaf_actual_usd:
                        leaf_actual_usd[bid] += portion
                        leaf_tax_breakdown[bid][tax_bucket] = leaf_tax_breakdown[bid].get(tax_bucket, 0.0) + portion
                    else:
                        children = [b for b in leaves if b.get("parent_id") == bid]
                        c_sum = sum(float(c["target_pct"]) for c in children) or len(children) or 1.0
                        for c in children:
                            cw = (float(c["target_pct"]) / c_sum) if sum(float(x["target_pct"]) for x in children) > 0 else (1.0 / len(children))
                            leaf_actual_usd[c["id"]] += portion * cw
                            leaf_tax_breakdown[c["id"]][tax_bucket] = leaf_tax_breakdown[c["id"]].get(tax_bucket, 0.0) + portion * cw
                b_obj = bucket_by_id.get(bid)
                split_details.append(
                    {
                        "bucket_id": bid,
                        "bucket_name": b_obj["name"] if b_obj else "Unknown",
                        "weight_pct": wt,
                        "value_usd": round(portion, 2),
                    }
                )

            # Sector aggregation (always track Total including legacy, plus Core ex-legacy)
            s_weights = _effective_sector_weights(sym, asset_kind, saved_cls, m_info)
            for sec_name, sec_pct in s_weights.items():
                amt_sec = eff_val * (float(sec_pct) / 100.0)
                total_sector_usd[sec_name] = total_sector_usd.get(sec_name, 0.0) + amt_sec
                if not is_legacy:
                    core_sector_usd[sec_name] = core_sector_usd.get(sec_name, 0.0) + amt_sec

            if is_legacy:
                l_key = sym or h["symbol_key"]
                l_rec = legacy_totals_by_sym.setdefault(
                    l_key,
                    {
                        "ticker": sym or h.get("name") or "Legacy",
                        "name": h.get("name") or sym or "Legacy Holding",
                        "value_usd": 0.0,
                        "cost_basis_usd": 0.0,
                        "has_cost_basis": False,
                        "unrealized_gain_usd": 0.0,
                        "daf_priority": False,
                        "accounts": [],
                    },
                )
                l_rec["value_usd"] += eff_val
                if cost_basis is not None:
                    l_rec["has_cost_basis"] = True
                    l_rec["cost_basis_usd"] += float(cost_basis)
                    l_rec["unrealized_gain_usd"] += float(unrealized_gain_usd or 0.0)
                if daf_priority:
                    l_rec["daf_priority"] = True
                if acc["name"] not in l_rec["accounts"]:
                    l_rec["accounts"].append(acc["name"])
            elif asset_kind == "stock" and sym:
                # Track non-legacy single-stock concentration across Core accounts
                rec = core_single_stock_totals.setdefault(
                    sym,
                    {"ticker": sym, "name": h.get("name") or sym, "value_usd": 0.0, "accounts": []},
                )
                rec["value_usd"] += eff_val
                if acc["name"] not in rec["accounts"]:
                    rec["accounts"].append(acc["name"])

            is_cusip = is_cusip_symbol(sym)
            lower_h_name = (h.get("name") or "").lower()
            is_bond_like = (
                asset_kind == "bond"
                or is_cusip
                or any(
                    k in lower_h_name
                    for k in ("treasury bill", "t-bill", "t-note", "t-bond", "treasu", "cd ", "cert of dep")
                )
            )
            bond_meta = (
                parse_bond_metadata(h.get("name") or "")
                if is_bond_like
                else {"maturity_date": None, "maturity_years": None, "coupon_pct": None}
            )

            h_out = {
                **h,
                "account_name": acc["name"],
                "institution": acc["institution"],
                "tax_bucket": tax_bucket,
                "account_type": acc["account_type"],
                "effective_value_usd": round(eff_val, 2),
                "statement_value_usd": round(stmt_val, 2),
                "live_delta_usd": round(eff_val - stmt_val, 2),
                "effective_price_usd": eff_price,
                "price_source": price_source,
                "unrealized_gain_usd": unrealized_gain_usd,
                "unrealized_gain_pct": unrealized_gain_pct,
                "tax_lot_assumption": (
                    "tax_advantaged"
                    if tax_bucket != "taxable"
                    else ("short_term_override" if h.get("has_short_term_lots") else "long_term_default")
                ),
                "asset_kind": asset_kind,
                "classification_source": cls_source,
                "splits": split_details,
                "is_cusip": is_cusip,
                "maturity_date": bond_meta["maturity_date"],
                "maturity_years": bond_meta["maturity_years"],
                "coupon_pct": bond_meta["coupon_pct"],
                "sector": (saved_cls or {}).get("sector") or (m_info or {}).get("sector") or "",
                "expense_ratio_pct": (saved_cls or {}).get("expense_ratio_pct")
                if (saved_cls or {}).get("expense_ratio_pct") is not None
                else (m_info or {}).get("expense_ratio_pct"),
            }
            acc_holdings_out.append(h_out)
            enriched_holdings.append(h_out)

        days_old = _days_since(snap["as_of_date"], today=today) if snap else None
        is_stale = days_old is not None and days_old > cadence_days
        enriched_accounts.append(
            {
                **acc,
                "latest_snapshot": snap,
                "as_of_date": snap["as_of_date"] if snap else "",
                "days_old": days_old,
                "is_stale": is_stale,
                "total_value_usd": round(acc_value, 2),
                "statement_total_usd": round(acc_stmt_value, 2),
                "holdings_count": len(acc_holdings_out),
                "holdings": acc_holdings_out,
            }
        )

    total_value_usd = round(total_value_usd, 2)
    core_value_usd = round(core_value_usd, 2)
    legacy_value_usd = round(legacy_value_usd, 2)
    legacy_pct_of_total = round((legacy_value_usd / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0
    allocation_base_usd = core_value_usd if legacy_mode == "carve_out" else total_value_usd
    statement_total_usd = round(statement_total_usd, 2)

    # Flag staggered statement dates (if one account is >45 days older than the newest account)
    dated_accounts = [a for a in enriched_accounts if a["days_old"] is not None]
    min_days_old = min((a["days_old"] for a in dated_accounts), default=None)
    for a in enriched_accounts:
        if min_days_old is not None and a["days_old"] is not None and (a["days_old"] - min_days_old) > 45:
            a["is_stale"] = True

    # Build Allocation Breakdown (leaves + parent rollups) against allocation_base_usd (Core under carve_out)
    abs_band = float(policy.get("drift_abs_threshold_pct") or 3.0)
    rel_band = float(policy.get("drift_rel_threshold_pct") or 25.0)

    def _eval_bucket(b: dict[str, Any], actual_usd: float, target_pct: float, is_leaf: bool) -> dict[str, Any]:
        actual_pct = (actual_usd / allocation_base_usd * 100.0) if allocation_base_usd > 0 else 0.0
        target_usd = allocation_base_usd * (target_pct / 100.0)
        drift_pct = actual_pct - target_pct
        drift_usd = actual_usd - target_usd
        rel_drift_pct = (abs(drift_pct) / target_pct * 100.0) if target_pct > 0 else (100.0 if actual_pct > 0 else 0.0)
        breached = allocation_base_usd > 0 and (
            abs(drift_pct) >= abs_band or (target_pct > 0 and rel_drift_pct >= rel_band)
        )
        status = "on_target"
        if breached:
            status = "overweight" if drift_pct > 0 else "underweight"
        return {
            "id": b["id"],
            "parent_id": b.get("parent_id"),
            "slug": b["slug"],
            "name": b["name"],
            "color": b.get("color") or "#1c6b5e",
            "is_leaf": is_leaf,
            "is_flyer_sleeve": bool(b.get("is_flyer_sleeve")),
            "preferred_tax_bucket": b.get("preferred_tax_bucket") or "any",
            "proxy_tickers": b.get("proxy_tickers") or [],
            "target_pct": round(target_pct, 2),
            "target_usd": round(target_usd, 2),
            "actual_usd": round(actual_usd, 2),
            "actual_pct": round(actual_pct, 2),
            "drift_pct": round(drift_pct, 2),
            "drift_usd": round(drift_usd, 2),
            "relative_drift_pct": round(rel_drift_pct, 1),
            "breached": breached,
            "status": status,
            "tax_breakdown": {
                k: round(v, 2) for k, v in leaf_tax_breakdown.get(b["id"], {}).items()
            }
            if is_leaf
            else {},
        }

    allocation_rows: list[dict[str, Any]] = []
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for b in target_buckets:
        if b.get("parent_id"):
            children_by_parent.setdefault(b["parent_id"], []).append(b)

    for b in target_buckets:
        if b["id"] in leaf_ids:
            allocation_rows.append(_eval_bucket(b, leaf_actual_usd.get(b["id"], 0.0), float(b["target_pct"]), True))
        else:
            kids = children_by_parent.get(b["id"], [])
            sum_actual = sum(leaf_actual_usd.get(k["id"], 0.0) for k in kids)
            sum_target = sum(float(k["target_pct"]) for k in kids) if kids else float(b["target_pct"])
            allocation_rows.append(_eval_bucket(b, sum_actual, sum_target, False))

    leaf_allocations = [r for r in allocation_rows if r["is_leaf"]]
    target_sum_pct = round(sum(r["target_pct"] for r in leaf_allocations), 2)

    # Tax Bucket Summary
    tax_buckets_summary = [
        {
            "key": key,
            "label": {"taxable": "Taxable", "tax_deferred": "Tax-Deferred (IRA / 401k)", "tax_free": "Tax-Free (Roth / HSA)"}[key],
            "value_usd": round(tax_bucket_totals.get(key, 0.0), 2),
            "pct": round((tax_bucket_totals.get(key, 0.0) / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0,
        }
        for key in ("taxable", "tax_deferred", "tax_free")
    ]

    # Sector Exposure: Core (ex-Legacy when carved out) AND True Total Net Worth (incl. Legacy)
    sector_map_for_core = core_sector_usd if legacy_mode == "carve_out" else total_sector_usd
    sector_denom_for_core = allocation_base_usd if allocation_base_usd > 0 else total_value_usd
    sector_exposure = [
        {
            "sector": sec,
            "value_usd": round(val, 2),
            "pct": round((val / sector_denom_for_core * 100.0), 2) if sector_denom_for_core > 0 else 0.0,
        }
        for sec, val in sorted(sector_map_for_core.items(), key=lambda kv: kv[1], reverse=True)
        if val > 0
    ]
    total_sector_exposure = [
        {
            "sector": sec,
            "value_usd": round(val, 2),
            "pct": round((val / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0,
        }
        for sec, val in sorted(total_sector_usd.items(), key=lambda kv: kv[1], reverse=True)
        if val > 0
    ]

    # Single Stocks (Core / non-legacy — measured against allocation_base_usd so Legacy doesn't trigger false breaches)
    single_stocks = sorted(
        [
            {
                **rec,
                "value_usd": round(rec["value_usd"], 2),
                "pct": round((rec["value_usd"] / allocation_base_usd * 100.0), 2) if allocation_base_usd > 0 else 0.0,
            }
            for rec in core_single_stock_totals.values()
        ],
        key=lambda x: x["value_usd"],
        reverse=True,
    )

    legacy_holdings_summary = sorted(
        [
            {
                "ticker": rec["ticker"],
                "name": rec["name"],
                "value_usd": round(rec["value_usd"], 2),
                "pct_of_total": round((rec["value_usd"] / total_value_usd * 100.0), 2) if total_value_usd > 0 else 0.0,
                "cost_basis_usd": round(rec["cost_basis_usd"], 2) if rec["has_cost_basis"] else None,
                "unrealized_gain_usd": round(rec["unrealized_gain_usd"], 2) if rec["has_cost_basis"] else None,
                "daf_priority": rec["daf_priority"],
                "accounts": rec["accounts"],
            }
            for rec in legacy_totals_by_sym.values()
        ],
        key=lambda x: x["value_usd"],
        reverse=True,
    )

    # Policy Guardrails (evaluated on Manageable Core when carved out)
    flyer_rows = [r for r in leaf_allocations if r["is_flyer_sleeve"]]
    flyer_actual_pct = round(sum(r["actual_pct"] for r in flyer_rows), 2)
    flyer_actual_usd = round(sum(r["actual_usd"] for r in flyer_rows), 2)
    max_flyer_pct = float(policy.get("max_flyer_sleeve_pct") or 5.0)
    max_single_pct = float(policy.get("max_single_stock_pct") or 2.5)
    max_sector_pct = float(policy.get("max_sector_pct") or 30.0)

    top_single = single_stocks[0] if single_stocks else None
    top_sector = sector_exposure[0] if sector_exposure else None
    basis_tag = " (Core)" if (legacy_value_usd > 0 and legacy_mode == "carve_out") else ""

    guardrails = [
        {
            "key": "flyer_sleeve",
            "label": f"Flyers / Individual Stocks Sleeve{basis_tag}",
            "current_pct": flyer_actual_pct,
            "limit_pct": max_flyer_pct,
            "status": "breach" if flyer_actual_pct > max_flyer_pct else ("warn" if flyer_actual_pct >= max_flyer_pct * 0.85 else "pass"),
            "detail": f"{flyer_actual_pct:.2f}% (${flyer_actual_usd:,.0f}) vs {max_flyer_pct:.1f}% cap",
        },
        {
            "key": "single_stock",
            "label": f"Largest Single Stock{basis_tag}",
            "current_pct": top_single["pct"] if top_single else 0.0,
            "limit_pct": max_single_pct,
            "status": (
                "breach"
                if (top_single and top_single["pct"] > max_single_pct)
                else ("warn" if (top_single and top_single["pct"] >= max_single_pct * 0.85) else "pass")
            ),
            "detail": (
                f"{top_single['ticker']} at {top_single['pct']:.2f}% (${top_single['value_usd']:,.0f}) vs {max_single_pct:.1f}% cap"
                if top_single
                else f"No direct Core single stocks held (cap {max_single_pct:.1f}%)"
            ),
        },
        {
            "key": "sector_cap",
            "label": f"Top Sector Exposure{basis_tag}",
            "current_pct": top_sector["pct"] if top_sector else 0.0,
            "limit_pct": max_sector_pct,
            "status": (
                "breach"
                if (top_sector and top_sector["pct"] > max_sector_pct)
                else ("warn" if (top_sector and top_sector["pct"] >= max_sector_pct * 0.9) else "pass")
            ),
            "detail": (
                f"{top_sector['sector']} at {top_sector['pct']:.1f}% vs {max_sector_pct:.1f}% cap"
                if top_sector
                else f"No sector exposure mapped (cap {max_sector_pct:.1f}%)"
            ),
        },
    ]
    if legacy_value_usd > 0:
        top_total_sec = total_sector_exposure[0] if total_sector_exposure else None
        sec_note = f" · Total top sector incl. legacy: {top_total_sec['sector']} {top_total_sec['pct']:.1f}%" if top_total_sec else ""
        guardrails.append(
            {
                "key": "legacy_attrition",
                "label": "Legacy / Attrition-Only Sleeve",
                "current_pct": legacy_pct_of_total,
                "limit_pct": 100.0,
                "status": "pass",
                "detail": f"${legacy_value_usd:,.0f} ({legacy_pct_of_total:.1f}% of Total Net Worth; exempt from auto-rebalance){sec_note}",
            }
        )

    # Plain-English Drift & Asset Location Callouts
    callouts: list[dict[str, str]] = []
    breached_over = sorted([r for r in leaf_allocations if r["status"] == "overweight"], key=lambda r: r["drift_pct"], reverse=True)
    breached_under = sorted([r for r in leaf_allocations if r["status"] == "underweight"], key=lambda r: r["drift_pct"])
    if breached_over or breached_under:
        parts = []
        if breached_over:
            o = breached_over[0]
            parts.append(f"{o['name']} is +{o['drift_pct']:.1f}% (+${o['drift_usd']:,.0f}) overweight")
        if breached_under:
            u = breached_under[0]
            parts.append(f"{u['name']} is {u['drift_pct']:.1f}% (-${abs(u['drift_usd']):,.0f}) underweight")
        callouts.append(
            {
                "severity": "warn",
                "title": "Rebalance Recommended",
                "body": f"{'; '.join(parts)} — outside your ±{abs_band:.1f}% / {rel_band:.0f}% relative drift band.",
            }
        )
    elif total_value_usd > 0:
        callouts.append(
            {
                "severity": "ok",
                "title": "Within Drift Bands",
                "body": f"All target buckets are within your ±{abs_band:.1f}% absolute / {rel_band:.0f}% relative tolerance bands.",
            }
        )

    # Asset location hint (e.g. Bonds sitting in Taxable when Tax-Deferred exists)
    bond_rows = [r for r in leaf_allocations if "bond" in r["slug"].lower() or "fixed" in r["name"].lower()]
    if bond_rows and tax_bucket_totals["tax_deferred"] > 0:
        taxable_bonds = sum(r["tax_breakdown"].get("taxable", 0.0) for r in bond_rows)
        if taxable_bonds > 2000 and total_value_usd > 0 and taxable_bonds / total_value_usd > 0.03:
            callouts.append(
                {
                    "severity": "info",
                    "title": "Asset Location Tip",
                    "body": f"You hold ${taxable_bonds:,.0f} of bonds in Taxable accounts; shifting bond weight into Tax-Deferred accounts during rebalances reduces annual ordinary-income tax drag.",
                }
            )

    stale_accounts = [a["name"] for a in enriched_accounts if a["is_stale"]]
    if stale_accounts:
        callouts.append(
            {
                "severity": "info",
                "title": "Stale Account Snapshots",
                "body": f"Consider dropping in fresh statements for: {', '.join(stale_accounts)}.",
            }
        )

    if abs(target_sum_pct - 100.0) > 0.05:
        callouts.append(
            {
                "severity": "warn",
                "title": "Target Weights Do Not Sum to 100%",
                "body": f"Your leaf target buckets currently sum to {target_sum_pct:.2f}%. Adjust them in Targets & Policy so rebalancing math is exact.",
            }
        )

    # Historical Net-Worth & Legacy Attrition Timeline across snapshots
    timeline = _build_snapshot_timeline(all_snapshots)
    attrition_delta_pct: float | None = None
    dated_legacy_pts = [pt for pt in timeline if pt.get("legacy_value_usd", 0.0) > 0]
    if len(dated_legacy_pts) >= 2:
        attrition_delta_pct = round(dated_legacy_pts[-1]["legacy_pct"] - dated_legacy_pts[0]["legacy_pct"], 2)

    return {
        "pricing_mode": "live" if use_live else "statement",
        "legacy_handling_mode": legacy_mode,
        "total_value_usd": total_value_usd,
        "core_value_usd": core_value_usd,
        "legacy_value_usd": legacy_value_usd,
        "legacy_pct_of_total": legacy_pct_of_total,
        "allocation_base_usd": round(allocation_base_usd, 2),
        "statement_total_usd": statement_total_usd,
        "live_delta_usd": round(total_value_usd - statement_total_usd, 2),
        "live_priced_count": live_priced_count,
        "total_quoted_eligible": total_quoted_eligible,
        "latest_quote_as_of": latest_quote_ts,
        "total_cost_basis_usd": round(total_cost_basis_usd, 2) if cost_basis_covered_usd > 0 else None,
        "total_unrealized_gain_usd": round(cost_basis_covered_usd - total_cost_basis_usd, 2)
        if cost_basis_covered_usd > 0
        else None,
        "target_sum_pct": target_sum_pct,
        "accounts": enriched_accounts,
        "holdings": enriched_holdings,
        "allocations": allocation_rows,
        "leaf_allocations": leaf_allocations,
        "tax_buckets": tax_buckets_summary,
        "sector_exposure": sector_exposure[:12],
        "total_sector_exposure": total_sector_exposure[:12],
        "single_stocks": single_stocks,
        "legacy_summary": {
            "total_value_usd": legacy_value_usd,
            "pct_of_total": legacy_pct_of_total,
            "attrition_delta_pct": attrition_delta_pct,
            "holdings": legacy_holdings_summary,
        },
        "guardrails": guardrails,
        "callouts": callouts,
        "timeline": timeline,
        "drift_count": sum(1 for r in leaf_allocations if r["breached"]),
    }


def _build_snapshot_timeline(all_snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Carry forward each account's latest total and legacy values across distinct snapshot dates."""
    if not all_snapshots:
        return []
    ordered = sorted(all_snapshots, key=lambda s: (s["as_of_date"], s["created_at"]))
    distinct_dates = sorted({s["as_of_date"] for s in ordered})
    latest_by_acct: dict[str, tuple[float, float]] = {}
    idx = 0
    points: list[dict[str, Any]] = []
    for dt in distinct_dates:
        while idx < len(ordered) and ordered[idx]["as_of_date"] <= dt:
            s = ordered[idx]
            latest_by_acct[s["account_id"]] = (
                float(s["computed_total_usd"] or 0.0),
                float(s.get("legacy_total_usd") or 0.0),
            )
            idx += 1
        tot = round(sum(v[0] for v in latest_by_acct.values()), 2)
        leg = round(sum(v[1] for v in latest_by_acct.values()), 2)
        points.append(
            {
                "date": dt,
                "total_value_usd": tot,
                "core_value_usd": round(max(0.0, tot - leg), 2),
                "legacy_value_usd": leg,
                "legacy_pct": round((leg / tot * 100.0), 2) if tot > 0 else 0.0,
                "accounts_included": len(latest_by_acct),
            }
        )
    return points


# ── Tax-Aware Rebalance Planner ───────────────────────────────────────────────


def _pick_buy_ticker(
    account: dict[str, Any],
    bucket: dict[str, Any],
    account_holdings: list[dict[str, Any]],
) -> str:
    # 1. Prefer an existing liquid ETF/fund holding in this account primarily mapped to this bucket (skip individual bond CUSIPs!)
    for h in account_holdings:
        if h.get("is_cash") and bucket["slug"] != "cash":
            continue
        tkr = (h.get("ticker") or "").strip().upper()
        if tkr and not is_cusip_symbol(tkr):
            primary = max(h.get("splits") or [], key=lambda s: s["weight_pct"], default=None)
            if primary and primary["bucket_id"] == bucket["id"] and primary["weight_pct"] >= 80.0:
                return tkr
    # 2. Prefer institution-native index proxy
    inst_l = (account.get("institution") or "").lower()
    slug_l = bucket["slug"].lower()
    for inst_key, mapping in INSTITUTION_PROXY_PREFS.items():
        if inst_key in inst_l and slug_l in mapping:
            return mapping[slug_l][0]
    # 3. Bucket's configured proxy tickers
    proxies = bucket.get("proxy_tickers") or []
    if proxies:
        return str(proxies[0]).upper()
    return bucket["name"][:12].upper()


def _estimate_price(ticker: str, holdings: list[dict[str, Any]], market_cache: dict[str, dict[str, Any]]) -> float | None:
    sym = (ticker or "").strip().upper()
    if sym and sym in market_cache and market_cache[sym].get("quote_price"):
        return float(market_cache[sym]["quote_price"])
    for h in holdings:
        if (h.get("ticker") or "").upper() == sym and h.get("effective_price_usd"):
            return float(h["effective_price_usd"])
    return None


def generate_rebalance_plan(
    *,
    overview: dict[str, Any],
    target_buckets: list[dict[str, Any]],
    policy: dict[str, Any],
    market_cache: dict[str, dict[str, Any]],
    mode: str = "full_tax_aware",
    new_cash_usd: float = 0.0,
    daf_gift_usd: float = 0.0,
    daf_swap_cash: bool = False,
    cash_withdraw_usd: float = 0.0,
    min_trade_usd: float | None = None,
) -> dict[str, Any]:
    """Generate a concrete, tax-aware, broker-grouped rebalancing, DAF gifting, and attrition plan."""
    min_trade = float(min_trade_usd if min_trade_usd is not None else (policy.get("min_trade_usd") or 250.0))
    new_cash = max(0.0, round(float(new_cash_usd or 0.0), 2))
    daf_gift = max(0.0, round(float(daf_gift_usd or 0.0), 2))
    cash_withdraw = max(0.0, round(float(cash_withdraw_usd or 0.0), 2))
    ltcg_rate = float(policy.get("default_ltcg_rate_pct") or 15.0) / 100.0
    stcg_rate = float(policy.get("default_stcg_rate_pct") or 32.0) / 100.0
    legacy_mode = str(overview.get("legacy_handling_mode") or policy.get("legacy_handling_mode") or "carve_out")

    leaf_allocs = overview["leaf_allocations"]
    accounts = [a for a in overview["accounts"] if a.get("latest_snapshot") is not None]
    manual_accounts = [a for a in accounts if not a.get("is_auto_rebalancing")]
    auto_accounts = [a for a in accounts if a.get("is_auto_rebalancing")]
    all_holdings = overview["holdings"]
    total_net_worth = float(overview["total_value_usd"] or 0.0)
    legacy_before_usd = float(overview.get("legacy_value_usd") or 0.0)

    if total_net_worth <= 0 or not leaf_allocs:
        return {
            "mode": mode,
            "new_cash_usd": new_cash,
            "daf_gift_usd": daf_gift,
            "cash_withdraw_usd": cash_withdraw,
            "min_trade_usd": min_trade,
            "actions": [],
            "summary": {
                "total_buy_usd": 0.0,
                "total_sell_usd": 0.0,
                "total_daf_gift_usd": 0.0,
                "total_cash_raised_usd": 0.0,
                "est_total_tax_usd": 0.0,
                "est_tax_avoided_usd": 0.0,
                "wash_sale_warnings": 0,
                "post_total_usd": 0.0,
                "post_allocations": leaf_allocs,
                "notes": ["Add at least one account snapshot with holdings to generate a rebalancing plan."],
            },
        }

    bucket_by_id = {b["id"]: b for b in leaf_allocs}
    actions: list[dict[str, Any]] = []
    notes: list[str] = []
    sold_at_loss_tickers: set[str] = set()
    sold_at_loss_buckets: set[str] = set()
    bought_tickers: set[str] = set()
    bought_buckets: set[str] = set()

    remaining_holding_usd: dict[str, float] = {h["id"]: float(h["effective_value_usd"]) for h in all_holdings}
    actual_after: dict[str, float] = {b["id"]: float(b["actual_usd"]) for b in leaf_allocs}
    est_tax_avoided_usd = 0.0
    total_daf_gifted = 0.0
    total_cash_raised = 0.0
    legacy_after_usd = legacy_before_usd
    core_reductions_usd = 0.0

    def _primary_bucket_id(h: dict[str, Any]) -> str | None:
        splits = h.get("splits") or []
        if not splits:
            return None
        top = max(splits, key=lambda s: float(s["weight_pct"]))
        return top["bucket_id"] if float(top["weight_pct"]) >= 65.0 else None

    def _deduct_holding_from_alloc(h: dict[str, Any], amt: float) -> None:
        nonlocal legacy_after_usd, core_reductions_usd
        is_leg = h.get("rebalance_policy") == "attrition_only"
        if is_leg:
            legacy_after_usd = max(0.0, round(legacy_after_usd - amt, 2))
        else:
            core_reductions_usd += amt
        if (not is_leg) or legacy_mode == "include_no_sell":
            for sp in h.get("splits") or []:
                bid = sp["bucket_id"]
                if bid in actual_after:
                    actual_after[bid] = max(0.0, actual_after[bid] - amt * float(sp["weight_pct"]) / 100.0)

    if auto_accounts:
        auto_names = ", ".join(a["name"] for a in auto_accounts)
        notes.append(
            f"Auto-rebalancing account(s) included in allocation math but excluded from manual buy/sell actions: {auto_names}."
        )

    # ── Phase 0A: Planned DAF / Charitable Gift (Donate appreciated LTCG shares in-kind) ──
    if daf_gift >= min_trade:
        daf_candidates: list[tuple[int, int, float, dict[str, Any], dict[str, Any]]] = []
        for acc in manual_accounts:
            if acc["tax_bucket"] != "taxable" or acc["account_type"] == "hysa_cash":
                continue
            for h in acc["holdings"]:
                if h.get("is_cash") or remaining_holding_usd.get(h["id"], 0.0) < min_trade:
                    continue
                val = float(h["effective_value_usd"] or 0.0)
                gain = h.get("unrealized_gain_usd")
                # Only donate appreciated positions (or unknown basis if user flagged DAF priority)
                if gain is not None and float(gain) <= 0:
                    continue
                gain_ratio = (float(gain) / val) if (gain is not None and val > 0) else 0.5
                st_penalty = 1 if h.get("has_short_term_lots") else 0  # Must be >1 yr for FMV deduction
                prio_tier = 0 if h.get("daf_priority") else (1 if h.get("rebalance_policy") == "attrition_only" else 2)
                daf_candidates.append((st_penalty, prio_tier, -gain_ratio, acc, h))

        daf_candidates.sort(key=lambda t: (t[0], t[1], t[2]))
        rem_daf = daf_gift
        for st_pen, _tier, _neg_gr, acc, h in daf_candidates:
            if rem_daf < min_trade:
                break
            amt = round(min(rem_daf, remaining_holding_usd[h["id"]]), 2)
            if amt < min_trade:
                continue
            sym = h["ticker"] or h["name"]
            px = _estimate_price(sym, all_holdings, market_cache)
            est_gain = 0.0
            avoided = 0.0
            if h.get("unrealized_gain_usd") is not None and h["effective_value_usd"] > 0:
                est_gain = float(h["unrealized_gain_usd"]) * (amt / float(h["effective_value_usd"]))
                avoided = round(max(0.0, est_gain) * ltcg_rate, 2)
            est_tax_avoided_usd = round(est_tax_avoided_usd + avoided, 2)
            st_warn = (
                " Verify lot age > 1 year (short-term flag set; IRS requires long-term lots for FMV deduction)."
                if st_pen
                else " Select your lowest-basis long-term lots (>1 yr) when initiating the in-kind DAF transfer."
            )
            tag_lbl = "DAF-priority legacy shares" if (h.get("daf_priority") or h.get("rebalance_policy") == "attrition_only") else "highest-embedded-gain shares"
            actions.append(
                {
                    "account_id": acc["id"],
                    "account_name": acc["name"],
                    "institution": acc["institution"],
                    "tax_bucket": "taxable",
                    "action": "donate_daf",
                    "ticker": sym,
                    "target_ticker": "DAF",
                    "bucket_id": "",
                    "bucket_name": "Legacy / DAF Gift" if h.get("rebalance_policy") == "attrition_only" else "Charitable DAF Gift",
                    "amount_usd": amt,
                    "est_shares": round(amt / px, 4) if px and px > 0 else None,
                    "est_price_usd": px,
                    "rationale": f"Donate ${amt:,.0f} of {tag_lbl} ({sym}) in-kind to your DAF to reduce concentration tax-free.",
                    "tax_note": (
                        f"$0 capital gains tax — permanently avoids ~${avoided:,.0f} LTCG tax on ~+${est_gain:,.0f} gain.{st_warn}"
                        if avoided > 0
                        else f"$0 capital gains tax on in-kind charitable transfer.{st_warn}"
                    ),
                    "est_tax_usd": 0.0,
                    "wash_sale_warning": False,
                }
            )
            remaining_holding_usd[h["id"]] = round(remaining_holding_usd[h["id"]] - amt, 2)
            _deduct_holding_from_alloc(h, amt)
            total_daf_gifted = round(total_daf_gifted + amt, 2)
            rem_daf = round(rem_daf - amt, 2)

        if daf_swap_cash and total_daf_gifted > 0:
            notes.append(
                f"Cash-Swap DAF Rebalance: donating ${total_daf_gifted:,.0f} of appreciated shares (~${est_tax_avoided_usd:,.0f} LTCG avoided) and investing ${total_daf_gifted:,.0f} of cash into your most underweight Core buckets."
            )
        elif total_daf_gifted < daf_gift:
            notes.append(
                f"Only ${total_daf_gifted:,.0f} of appreciated taxable shares was available for your ${daf_gift:,.0f} DAF gift."
            )

    # ── Phase 0B: Cash to Raise / Withdraw (Prefer Legacy / Attrition-Only shares first!) ──
    if cash_withdraw >= min_trade:
        withdraw_candidates: list[tuple[int, int, float, dict[str, Any], dict[str, Any]]] = []
        for acc in manual_accounts:
            if acc["tax_bucket"] != "taxable" or acc["account_type"] == "hysa_cash":
                continue
            for h in acc["holdings"]:
                if h.get("is_cash") or remaining_holding_usd.get(h["id"], 0.0) < min_trade:
                    continue
                val = float(h["effective_value_usd"] or 0.0)
                gain = h.get("unrealized_gain_usd")
                gain_ratio = (float(gain) / val) if (gain is not None and val > 0) else 0.25
                # Prefer Legacy / Attrition-Only first (so cash needs naturally attrit concentrated stock!)
                is_leg = h.get("rebalance_policy") == "attrition_only"
                leg_tier = 0 if is_leg else 1
                st_tier = 1 if h.get("has_short_term_lots") else 0
                withdraw_candidates.append((leg_tier, st_tier, gain_ratio, acc, h))

        withdraw_candidates.sort(key=lambda t: (t[0], t[1], t[2]))
        rem_wd = cash_withdraw
        for leg_tier, _st, _gr, acc, h in withdraw_candidates:
            if rem_wd < min_trade:
                break
            amt = round(min(rem_wd, remaining_holding_usd[h["id"]]), 2)
            if amt < min_trade:
                continue
            sym = h["ticker"] or h["name"]
            px = _estimate_price(sym, all_holdings, market_cache)
            est_gain = 0.0
            est_tax = 0.0
            if h.get("unrealized_gain_usd") is not None and h["effective_value_usd"] > 0:
                est_gain = float(h["unrealized_gain_usd"]) * (amt / float(h["effective_value_usd"]))
                if est_gain < 0:
                    tax_note = f"Cash withdrawal via unrealized loss (~-${abs(est_gain):,.0f}; $0 tax)."
                    sold_at_loss_tickers.add(sym.upper())
                elif h.get("has_short_term_lots"):
                    est_tax = round(est_gain * stcg_rate, 2)
                    tax_note = f"SHORT-TERM flag active: est. +${est_gain:,.0f} gain (~${est_tax:,.0f} STCG). Pick highest-basis LTCG lots if available."
                else:
                    est_tax = round(est_gain * ltcg_rate, 2)
                    tax_note = f"Est. +${est_gain:,.0f} LTCG (~${est_tax:,.0f} at {ltcg_rate*100:.0f}% LTCG). Use SpecID highest-basis lots (save lowest-basis lots for DAF)."
            else:
                tax_note = "Taxable cash sale — choose highest-basis LTCG lots at broker (save lowest-basis lots for DAF)."

            actions.append(
                {
                    "account_id": acc["id"],
                    "account_name": acc["name"],
                    "institution": acc["institution"],
                    "tax_bucket": "taxable",
                    "action": "sell",
                    "ticker": sym,
                    "target_ticker": "CASH",
                    "bucket_id": "",
                    "bucket_name": "Legacy Attrition (Cash Raise)" if leg_tier == 0 else "Cash Raise",
                    "amount_usd": amt,
                    "est_shares": round(amt / px, 4) if px and px > 0 else None,
                    "est_price_usd": px,
                    "rationale": (
                        f"Raise ${amt:,.0f} cash by trimming Legacy / Attrition-Only {sym} first (leaves Core balanced)."
                        if leg_tier == 0
                        else f"Sell ${amt:,.0f} of {sym} to meet remaining cash withdrawal need."
                    ),
                    "tax_note": tax_note,
                    "est_tax_usd": est_tax,
                    "wash_sale_warning": False,
                }
            )
            remaining_holding_usd[h["id"]] = round(remaining_holding_usd[h["id"]] - amt, 2)
            _deduct_holding_from_alloc(h, amt)
            total_cash_raised = round(total_cash_raised + amt, 2)
            rem_wd = round(rem_wd - amt, 2)

    # Effective new cash to deploy into underweight Core buckets (includes DAF Cash-Swap if toggled!)
    effective_new_cash = round(new_cash + (total_daf_gifted if daf_swap_cash else 0.0), 2)
    post_alloc_base = round(sum(actual_after.values()) + effective_new_cash, 2)
    post_total_net_worth = round(total_net_worth - total_daf_gifted - total_cash_raised + effective_new_cash, 2)

    # Positive gap => underweight (want to BUY); negative gap => overweight (want to SELL)
    gaps: dict[str, float] = {}
    for b in leaf_allocs:
        target_usd = post_alloc_base * (float(b["target_pct"]) / 100.0)
        gaps[b["id"]] = round(target_usd - actual_after[b["id"]], 2)

    # Helper to pick preferred self-directed account for deploying cash into a bucket
    def _pick_account_for_buy(bucket: dict[str, Any]) -> dict[str, Any] | None:
        pool = manual_accounts or accounts
        if not pool:
            return None
        pref_tb = bucket.get("preferred_tax_bucket") or "any"
        scored = []
        for a in pool:
            score = 0
            if pref_tb != "any" and a["tax_bucket"] == pref_tb:
                score += 10
            if a["account_type"] in {"taxable_brokerage", "roth_ira", "traditional_ira"}:
                score += 5
            if a["account_type"] in {"401k", "403b"}:
                score -= 4
            if a["account_type"] == "hysa_cash" and bucket["slug"] != "cash":
                score -= 10
            scored.append((score, a["total_value_usd"], a))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return scored[0][2]

    # ── Phase 1: Deploy New Cash (+ DAF Cash-Swap cash + excess cash inside accounts) ──
    remaining_new_cash = effective_new_cash
    if remaining_new_cash >= min_trade:
        underweight = sorted(
            [bid for bid, g in gaps.items() if g >= min_trade and not bucket_by_id[bid]["is_flyer_sleeve"]],
            key=lambda bid: gaps[bid],
            reverse=True,
        )
        if not underweight:
            underweight = sorted([bid for bid, g in gaps.items() if g >= min_trade], key=lambda bid: gaps[bid], reverse=True)
        for bid in underweight:
            if remaining_new_cash < min_trade:
                break
            amt = round(min(remaining_new_cash, gaps[bid]), 2)
            if amt < min_trade:
                continue
            b = bucket_by_id[bid]
            acc = _pick_account_for_buy(b)
            ticker = _pick_buy_ticker(acc, b, acc["holdings"]) if acc else (b["proxy_tickers"][0] if b["proxy_tickers"] else b["name"])
            px = _estimate_price(ticker, all_holdings, market_cache)
            swap_label = "DAF cash-swap / new cash" if (daf_swap_cash and total_daf_gifted > 0) else "new cash"
            actions.append(
                {
                    "account_id": acc["id"] if acc else None,
                    "account_name": acc["name"] if acc else "Brokerage (New Cash)",
                    "institution": acc["institution"] if acc else "New Cash",
                    "tax_bucket": acc["tax_bucket"] if acc else "taxable",
                    "action": "buy",
                    "ticker": ticker,
                    "target_ticker": "",
                    "bucket_id": bid,
                    "bucket_name": b["name"],
                    "amount_usd": amt,
                    "est_shares": round(amt / px, 4) if px and px > 0 else None,
                    "est_price_usd": px,
                    "rationale": f"Deploy {swap_label} into underweight {b['name']} (short ${gaps[bid]:,.0f} vs {b['target_pct']:.1f}% target).",
                    "tax_note": "Buy-only deployment — $0 capital gains tax (fresh stepped-up cost basis).",
                    "est_tax_usd": 0.0,
                    "wash_sale_warning": False,
                }
            )
            bought_tickers.add(ticker.upper())
            bought_buckets.add(bid)
            gaps[bid] = round(gaps[bid] - amt, 2)
            actual_after[bid] += amt
            remaining_new_cash = round(remaining_new_cash - amt, 2)

    # Deploy excess existing cash sitting inside self-directed accounts if Cash bucket is overweight
    cash_buckets = [b for b in leaf_allocs if b["slug"] == "cash" or "cash" in b["name"].lower()]
    excess_cash_pool = sum(max(0.0, -gaps[cb["id"]]) for cb in cash_buckets)
    if excess_cash_pool >= min_trade:
        for acc in manual_accounts:
            if acc["account_type"] == "hysa_cash":
                continue
            acct_cash_holdings = [
                h for h in acc["holdings"]
                if h.get("is_cash") and h.get("rebalance_policy") != "attrition_only" and h["effective_value_usd"] >= min_trade
            ]
            avail_in_acct = min(excess_cash_pool, sum(h["effective_value_usd"] for h in acct_cash_holdings))
            if avail_in_acct < min_trade:
                continue
            underweight = sorted(
                [bid for bid, g in gaps.items() if g >= min_trade and not bucket_by_id[bid]["is_flyer_sleeve"]],
                key=lambda bid: gaps[bid],
                reverse=True,
            )
            for bid in underweight:
                if avail_in_acct < min_trade or excess_cash_pool < min_trade:
                    break
                amt = round(min(avail_in_acct, excess_cash_pool, gaps[bid]), 2)
                if amt < min_trade:
                    continue
                b = bucket_by_id[bid]
                ticker = _pick_buy_ticker(acc, b, acc["holdings"])
                px = _estimate_price(ticker, all_holdings, market_cache)
                actions.append(
                    {
                        "account_id": acc["id"],
                        "account_name": acc["name"],
                        "institution": acc["institution"],
                        "tax_bucket": acc["tax_bucket"],
                        "action": "buy",
                        "ticker": ticker,
                        "target_ticker": "",
                        "bucket_id": bid,
                        "bucket_name": b["name"],
                        "amount_usd": amt,
                        "est_shares": round(amt / px, 4) if px and px > 0 else None,
                        "est_price_usd": px,
                        "rationale": f"Put excess {acc['name']} cash to work into underweight {b['name']}.",
                        "tax_note": "Cash deployment — $0 capital gains tax.",
                        "est_tax_usd": 0.0,
                        "wash_sale_warning": False,
                    }
                )
                bought_tickers.add(ticker.upper())
                bought_buckets.add(bid)
                gaps[bid] = round(gaps[bid] - amt, 2)
                actual_after[bid] += amt
                if cash_buckets:
                    cb_id = cash_buckets[0]["id"]
                    gaps[cb_id] = round(gaps[cb_id] + amt, 2)
                    actual_after[cb_id] = max(0.0, actual_after[cb_id] - amt)
                avail_in_acct = round(avail_in_acct - amt, 2)
                excess_cash_pool = round(excess_cash_pool - amt, 2)

    def _finish() -> dict[str, Any]:
        return _finalize_rebalance_output(
            mode=mode,
            new_cash=new_cash,
            daf_gift=daf_gift,
            cash_withdraw=cash_withdraw,
            min_trade=min_trade,
            post_alloc_base=post_alloc_base,
            post_total_net_worth=post_total_net_worth,
            legacy_before_usd=legacy_before_usd,
            legacy_after_usd=legacy_after_usd,
            total_net_worth_before=total_net_worth,
            total_daf_gifted=total_daf_gifted,
            total_cash_raised=total_cash_raised,
            est_tax_avoided_usd=est_tax_avoided_usd,
            leaf_allocs=leaf_allocs,
            actual_after=actual_after,
            actions=actions,
            notes=notes,
            sold_at_loss_tickers=sold_at_loss_tickers,
            sold_at_loss_buckets=sold_at_loss_buckets,
            bought_tickers=bought_tickers,
            bought_buckets=bought_buckets,
        )

    if mode == "buy_only":
        if any(g >= min_trade for g in gaps.values()) and effective_new_cash == 0:
            notes.append("Buy-only mode: enter New Cash to Deploy (or a Cash-Swap DAF Gift) to close remaining gaps without selling.")
        return _finish()

    # ── Phase 2: Tax-Advantaged Internal Rebalancing (self-directed accounts only, skipping attrition_only!) ──
    tax_adv_accounts = [a for a in manual_accounts if a["tax_bucket"] in {"tax_deferred", "tax_free"}]
    for acc in tax_adv_accounts:
        overweight_holdings = []
        for h in acc["holdings"]:
            if h.get("is_cash") or h.get("rebalance_policy") == "attrition_only":
                continue
            bid = _primary_bucket_id(h)
            if bid and gaps.get(bid, 0.0) <= -min_trade and remaining_holding_usd.get(h["id"], 0.0) >= min_trade:
                cusip_pen = 1 if is_cusip_symbol(h.get("ticker", "")) else 0
                overweight_holdings.append((cusip_pen, -abs(gaps[bid]), h, bid))
        overweight_holdings.sort(key=lambda t: (t[0], t[1]))

        for cusip_pen, _neg_gap, h, over_bid in overweight_holdings:
            avail_to_sell = min(remaining_holding_usd[h["id"]], max(0.0, -gaps[over_bid]))
            if avail_to_sell < min_trade:
                continue
            under_bids = sorted(
                [bid for bid, g in gaps.items() if g >= min_trade and bid != over_bid and not bucket_by_id[bid]["is_flyer_sleeve"]],
                key=lambda bid: gaps[bid],
                reverse=True,
            )
            for under_bid in under_bids:
                if avail_to_sell < min_trade:
                    break
                trade_amt = round(min(avail_to_sell, gaps[under_bid]), 2)
                if trade_amt < min_trade:
                    continue
                over_b = bucket_by_id[over_bid]
                under_b = bucket_by_id[under_bid]
                sell_ticker = h["ticker"] or h["name"]
                buy_ticker = _pick_buy_ticker(acc, under_b, acc["holdings"])
                sell_px = None if cusip_pen else _estimate_price(sell_ticker, all_holdings, market_cache)
                buy_px = _estimate_price(buy_ticker, all_holdings, market_cache)
                tb_label = "Tax-Free (Roth/HSA)" if acc["tax_bucket"] == "tax_free" else "Tax-Deferred (IRA/401k)"
                bond_note = (
                    " Individual bond CUSIP trades in $1,000 par increments with secondary-market spread — consider holding to maturity if near-dated."
                    if cusip_pen
                    else ""
                )

                actions.append(
                    {
                        "account_id": acc["id"],
                        "account_name": acc["name"],
                        "institution": acc["institution"],
                        "tax_bucket": acc["tax_bucket"],
                        "action": "sell",
                        "ticker": sell_ticker,
                        "target_ticker": buy_ticker,
                        "bucket_id": over_bid,
                        "bucket_name": over_b["name"],
                        "amount_usd": trade_amt,
                        "est_shares": round(trade_amt / sell_px, 4) if sell_px and sell_px > 0 else None,
                        "est_price_usd": sell_px,
                        "rationale": f"Trim overweight {over_b['name']} inside {acc['name']} to fund underweight {under_b['name']}.",
                        "tax_note": f"Tax-free inside {tb_label} — $0 tax event.{bond_note}",
                        "est_tax_usd": 0.0,
                        "wash_sale_warning": False,
                    }
                )
                actions.append(
                    {
                        "account_id": acc["id"],
                        "account_name": acc["name"],
                        "institution": acc["institution"],
                        "tax_bucket": acc["tax_bucket"],
                        "action": "buy",
                        "ticker": buy_ticker,
                        "target_ticker": "",
                        "bucket_id": under_bid,
                        "bucket_name": under_b["name"],
                        "amount_usd": trade_amt,
                        "est_shares": round(trade_amt / buy_px, 4) if buy_px and buy_px > 0 else None,
                        "est_price_usd": buy_px,
                        "rationale": f"Reinvest proceeds from {sell_ticker} into underweight {under_b['name']}.",
                        "tax_note": f"Tax-free inside {tb_label}.",
                        "est_tax_usd": 0.0,
                        "wash_sale_warning": False,
                    }
                )
                bought_tickers.add(buy_ticker.upper())
                bought_buckets.add(under_bid)
                remaining_holding_usd[h["id"]] = round(remaining_holding_usd[h["id"]] - trade_amt, 2)
                avail_to_sell = round(avail_to_sell - trade_amt, 2)
                gaps[over_bid] = round(gaps[over_bid] + trade_amt, 2)
                gaps[under_bid] = round(gaps[under_bid] - trade_amt, 2)
                actual_after[over_bid] = max(0.0, actual_after[over_bid] - trade_amt)
                actual_after[under_bid] += trade_amt

    if mode == "tax_advantaged_only":
        remaining_drift = [bucket_by_id[bid]["name"] for bid, g in gaps.items() if abs(g) >= min_trade]
        if remaining_drift:
            notes.append(
                f"Tax-Advantaged-Only mode left remaining gaps in {', '.join(remaining_drift)}; switch to Full Tax-Aware or add new cash to close them."
            )
        return _finish()

    # ── Phase 3: Taxable Account Rebalancing (self-directed only; NEVER auto-sells attrition_only holdings!) ──
    taxable_accounts = [a for a in manual_accounts if a["tax_bucket"] == "taxable" and a["account_type"] != "hysa_cash"]
    taxable_candidates: list[tuple[int, int, float, dict[str, Any], dict[str, Any], str]] = []
    for acc in taxable_accounts:
        for h in acc["holdings"]:
            if h.get("is_cash") or h.get("rebalance_policy") == "attrition_only":
                continue
            bid = _primary_bucket_id(h)
            if not bid or gaps.get(bid, 0.0) > -min_trade or remaining_holding_usd.get(h["id"], 0.0) < min_trade:
                continue
            val = float(h["effective_value_usd"] or 0.0)
            gain = h.get("unrealized_gain_usd")
            gain_ratio = (float(gain) / val) if (gain is not None and val > 0) else 0.15
            if gain is not None and float(gain) < 0:
                priority = 0
            elif not h.get("has_short_term_lots"):
                priority = 1
            else:
                priority = 2
            # Prefer trimming liquid ETFs/funds ahead of individual bond CUSIPs (which trade in $1k par blocks)
            cusip_pen = 1 if is_cusip_symbol(h.get("ticker", "")) else 0
            taxable_candidates.append((cusip_pen, priority, gain_ratio, acc, h, bid))

    taxable_candidates.sort(key=lambda t: (t[0], t[1], t[2]))

    for cusip_pen, _priority, _gain_ratio, acc, h, over_bid in taxable_candidates:
        if gaps.get(over_bid, 0.0) > -min_trade:
            continue
        avail_to_sell = min(remaining_holding_usd[h["id"]], max(0.0, -gaps[over_bid]))
        if avail_to_sell < min_trade:
            continue
        under_bids = sorted(
            [bid for bid, g in gaps.items() if g >= min_trade and bid != over_bid and not bucket_by_id[bid]["is_flyer_sleeve"]],
            key=lambda bid: gaps[bid],
            reverse=True,
        )
        for under_bid in under_bids:
            if avail_to_sell < min_trade:
                break
            trade_amt = round(min(avail_to_sell, gaps[under_bid]), 2)
            if trade_amt < min_trade:
                continue
            over_b = bucket_by_id[over_bid]
            under_b = bucket_by_id[under_bid]
            sell_ticker = h["ticker"] or h["name"]
            buy_ticker = _pick_buy_ticker(acc, under_b, acc["holdings"])
            sell_px = None if cusip_pen else _estimate_price(sell_ticker, all_holdings, market_cache)
            buy_px = _estimate_price(buy_ticker, all_holdings, market_cache)

            est_gain = 0.0
            est_tax = 0.0
            if h.get("unrealized_gain_usd") is not None and h["effective_value_usd"] > 0:
                est_gain = float(h["unrealized_gain_usd"]) * (trade_amt / float(h["effective_value_usd"]))
                if est_gain < 0:
                    tax_note = f"Taxable loss harvest (~-${abs(est_gain):,.0f} unrealized loss; $0 tax, potential loss offset)."
                    sold_at_loss_tickers.add(sell_ticker.upper())
                    sold_at_loss_buckets.add(over_bid)
                elif h.get("has_short_term_lots"):
                    est_tax = round(est_gain * stcg_rate, 2)
                    tax_note = (
                        f"SHORT-TERM flag active: est. +${est_gain:,.0f} gain (~${est_tax:,.0f} at {stcg_rate*100:.0f}% STCG). "
                        "Verify lot dates before selling or consider waiting for >1 yr."
                    )
                else:
                    est_tax = round(est_gain * ltcg_rate, 2)
                    tax_note = (
                        f"Est. +${est_gain:,.0f} LTCG (~${est_tax:,.0f} at {ltcg_rate*100:.0f}% LTCG default). "
                        "Use SpecID highest-basis lots at broker."
                    )
            else:
                tax_note = "Taxable sale — cost basis unknown; check unrealized gain/loss lots at broker before executing."
            if cusip_pen:
                tax_note += " Individual bond CUSIP trades in $1,000 par increments with secondary-market spread — consider holding to maturity if near-dated."

            actions.append(
                {
                    "account_id": acc["id"],
                    "account_name": acc["name"],
                    "institution": acc["institution"],
                    "tax_bucket": "taxable",
                    "action": "sell",
                    "ticker": sell_ticker,
                    "target_ticker": buy_ticker,
                    "bucket_id": over_bid,
                    "bucket_name": over_b["name"],
                    "amount_usd": trade_amt,
                    "est_shares": round(trade_amt / sell_px, 4) if sell_px and sell_px > 0 else None,
                    "est_price_usd": sell_px,
                    "rationale": f"Trim overweight {over_b['name']} in taxable {acc['name']} after exhausting cash & tax-advantaged capacity.",
                    "tax_note": tax_note,
                    "est_tax_usd": est_tax,
                    "wash_sale_warning": False,
                }
            )
            actions.append(
                {
                    "account_id": acc["id"],
                    "account_name": acc["name"],
                    "institution": acc["institution"],
                    "tax_bucket": "taxable",
                    "action": "buy",
                    "ticker": buy_ticker,
                    "target_ticker": "",
                    "bucket_id": under_bid,
                    "bucket_name": under_b["name"],
                    "amount_usd": trade_amt,
                    "est_shares": round(trade_amt / buy_px, 4) if buy_px and buy_px > 0 else None,
                    "est_price_usd": buy_px,
                    "rationale": f"Reinvest taxable proceeds into underweight {under_b['name']}.",
                    "tax_note": "New taxable lot (starts 1-year LTCG clock).",
                    "est_tax_usd": 0.0,
                    "wash_sale_warning": False,
                }
            )
            bought_tickers.add(buy_ticker.upper())
            bought_buckets.add(under_bid)
            remaining_holding_usd[h["id"]] = round(remaining_holding_usd[h["id"]] - trade_amt, 2)
            avail_to_sell = round(avail_to_sell - trade_amt, 2)
            gaps[over_bid] = round(gaps[over_bid] + trade_amt, 2)
            gaps[under_bid] = round(gaps[under_bid] - trade_amt, 2)
            actual_after[over_bid] = max(0.0, actual_after[over_bid] - trade_amt)
            actual_after[under_bid] += trade_amt

    return _finish()


def _finalize_rebalance_output(
    *,
    mode: str,
    new_cash: float,
    daf_gift: float,
    cash_withdraw: float,
    min_trade: float,
    post_alloc_base: float,
    post_total_net_worth: float,
    legacy_before_usd: float,
    legacy_after_usd: float,
    total_net_worth_before: float,
    total_daf_gifted: float,
    total_cash_raised: float,
    est_tax_avoided_usd: float,
    leaf_allocs: list[dict[str, Any]],
    actual_after: dict[str, float],
    actions: list[dict[str, Any]],
    notes: list[str],
    sold_at_loss_tickers: set[str],
    sold_at_loss_buckets: set[str],
    bought_tickers: set[str],
    bought_buckets: set[str],
) -> dict[str, Any]:
    wash_warnings = 0
    for act in actions:
        t = act["ticker"].upper()
        if act["action"] == "sell" and t in sold_at_loss_tickers:
            if t in bought_tickers or (act["bucket_id"] and act["bucket_id"] in bought_buckets):
                act["wash_sale_warning"] = True
                act["tax_note"] += " WASH SALE WARNING: Avoid buying the same or substantially identical fund within ±30 days across all accounts (including IRAs)."
                wash_warnings += 1
        elif act["action"] == "buy" and (t in sold_at_loss_tickers or act["bucket_id"] in sold_at_loss_buckets):
            act["wash_sale_warning"] = True
            act["tax_note"] += " WASH SALE WARNING: Matches a taxable loss sale in this plan; wait 31 days or choose a non-identical index."
            wash_warnings += 1

    post_allocs = []
    for b in leaf_allocs:
        after_usd = round(actual_after.get(b["id"], b["actual_usd"]), 2)
        after_pct = round((after_usd / post_alloc_base * 100.0), 2) if post_alloc_base > 0 else 0.0
        post_allocs.append(
            {
                "id": b["id"],
                "name": b["name"],
                "color": b["color"],
                "target_pct": b["target_pct"],
                "before_pct": b["actual_pct"],
                "after_pct": after_pct,
                "after_usd": after_usd,
                "after_drift_pct": round(after_pct - b["target_pct"], 2),
            }
        )

    total_buy = round(sum(a["amount_usd"] for a in actions if a["action"] == "buy"), 2)
    total_sell = round(sum(a["amount_usd"] for a in actions if a["action"] == "sell"), 2)
    est_tax = round(sum(float(a.get("est_tax_usd") or 0.0) for a in actions), 2)

    if not actions and not notes:
        notes.append("Portfolio is already well aligned within your minimum trade size — no trades needed.")

    legacy_pct_before = round((legacy_before_usd / total_net_worth_before * 100.0), 2) if total_net_worth_before > 0 else 0.0
    legacy_pct_after = round((legacy_after_usd / post_total_net_worth * 100.0), 2) if post_total_net_worth > 0 else 0.0

    return {
        "mode": mode,
        "new_cash_usd": new_cash,
        "daf_gift_usd": daf_gift,
        "cash_withdraw_usd": cash_withdraw,
        "min_trade_usd": min_trade,
        "actions": actions,
        "summary": {
            "total_buy_usd": total_buy,
            "total_sell_usd": total_sell,
            "total_daf_gift_usd": total_daf_gifted,
            "total_cash_raised_usd": total_cash_raised,
            "est_total_tax_usd": est_tax,
            "est_tax_avoided_usd": est_tax_avoided_usd,
            "wash_sale_warnings": wash_warnings,
            "post_total_usd": round(post_alloc_base, 2),
            "post_total_net_worth_usd": round(post_total_net_worth, 2),
            "legacy_pct_before": legacy_pct_before,
            "legacy_pct_after": legacy_pct_after,
            "post_allocations": post_allocs,
            "notes": notes,
        },
    }


def apply_completed_plan_as_interim_snapshots(
    db: Database, user_id: str, plan_id: str, *, today: date | None = None
) -> list[dict[str, Any]]:
    """Create interim_rebalance snapshots for accounts that have completed checklist actions."""
    plan = db.get_rebalance_plan(user_id, plan_id)
    if not plan:
        raise ValueError("Rebalance plan not found")
    completed = [a for a in plan["actions"] if a["is_completed"] and a.get("account_id")]
    if not completed:
        raise ValueError("Check off at least one account-linked trade before applying as an interim snapshot.")

    latest_by_acct = {
        entry["account"]["id"]: entry for entry in db.get_latest_snapshots_per_account(user_id)
    }
    by_acct: dict[str, list[dict[str, Any]]] = {}
    for act in completed:
        by_acct.setdefault(act["account_id"], []).append(act)

    today_str = (today or date.today()).isoformat()
    created_snaps: list[dict[str, Any]] = []

    for acc_id, acts in by_acct.items():
        entry = latest_by_acct.get(acc_id)
        if not entry:
            continue
        holdings_copy = [
            {
                "ticker": h["ticker"],
                "name": h["name"],
                "shares": h["shares"],
                "price_usd": h["price_usd"],
                "market_value_usd": float(h["market_value_usd"]),
                "cost_basis_usd": h["cost_basis_usd"],
                "has_short_term_lots": h["has_short_term_lots"],
                "is_cash": h["is_cash"],
                "rebalance_policy": h.get("rebalance_policy", "normal"),
                "daf_priority": h.get("daf_priority", False),
                "notes": h["notes"],
            }
            for h in entry["holdings"]
        ]

        for act in acts:
            amt = float(act["executed_amount_usd"] if act.get("executed_amount_usd") is not None else act["amount_usd"])
            sym = (act.get("ticker") or "").strip().upper()
            px = act.get("est_price_usd")
            if act["action"] == "donate_daf":
                match = next((h for h in holdings_copy if h["ticker"].upper() == sym and not h["is_cash"]), None)
                if match:
                    old_val = match["market_value_usd"]
                    new_val = max(0.0, round(old_val - amt, 2))
                    ratio = (new_val / old_val) if old_val > 0 else 0.0
                    match["market_value_usd"] = new_val
                    if match["shares"] is not None:
                        match["shares"] = round(float(match["shares"]) * ratio, 6)
                    if match["cost_basis_usd"] is not None:
                        match["cost_basis_usd"] = round(float(match["cost_basis_usd"]) * ratio, 2)
            elif act["action"] == "sell":
                match = next((h for h in holdings_copy if h["ticker"].upper() == sym and not h["is_cash"]), None)
                if match:
                    old_val = match["market_value_usd"]
                    new_val = max(0.0, round(old_val - amt, 2))
                    ratio = (new_val / old_val) if old_val > 0 else 0.0
                    match["market_value_usd"] = new_val
                    if match["shares"] is not None:
                        match["shares"] = round(float(match["shares"]) * ratio, 6)
                    if match["cost_basis_usd"] is not None:
                        match["cost_basis_usd"] = round(float(match["cost_basis_usd"]) * ratio, 2)
                # Credit proceeds to account cash unless raised specifically for external withdrawal
                if act.get("target_ticker") != "CASH":
                    cash_h = next((h for h in holdings_copy if h["is_cash"]), None)
                    if cash_h:
                        cash_h["market_value_usd"] = round(cash_h["market_value_usd"] + amt, 2)
                    else:
                        holdings_copy.append(
                            {
                                "ticker": "CASH",
                                "name": "Account Cash",
                                "shares": None,
                                "price_usd": 1.0,
                                "market_value_usd": round(amt, 2),
                                "cost_basis_usd": round(amt, 2),
                                "has_short_term_lots": False,
                                "is_cash": True,
                                "rebalance_policy": "normal",
                                "daf_priority": False,
                                "notes": "Rebalance cash proceeds",
                            }
                        )
            elif act["action"] == "buy":
                cash_h = next((h for h in holdings_copy if h["is_cash"] and h["market_value_usd"] > 0), None)
                rationale_l = (act.get("rationale") or "").lower()
                if cash_h and "new cash" not in rationale_l and "cash-swap" not in rationale_l:
                    cash_h["market_value_usd"] = max(0.0, round(cash_h["market_value_usd"] - amt, 2))
                match = next((h for h in holdings_copy if h["ticker"].upper() == sym and not h["is_cash"]), None)
                add_shares = (amt / float(px)) if (px and float(px) > 0) else None
                if match:
                    match["market_value_usd"] = round(match["market_value_usd"] + amt, 2)
                    if match["shares"] is not None and add_shares is not None:
                        match["shares"] = round(float(match["shares"]) + add_shares, 6)
                    if match["cost_basis_usd"] is not None:
                        match["cost_basis_usd"] = round(float(match["cost_basis_usd"]) + amt, 2)
                    if entry["account"]["tax_bucket"] == "taxable":
                        match["has_short_term_lots"] = True
                else:
                    holdings_copy.append(
                        {
                            "ticker": sym,
                            "name": sym,
                            "shares": round(add_shares, 6) if add_shares is not None else None,
                            "price_usd": float(px) if px else None,
                            "market_value_usd": round(amt, 2),
                            "cost_basis_usd": round(amt, 2),
                            "has_short_term_lots": entry["account"]["tax_bucket"] == "taxable",
                            "is_cash": False,
                            "notes": f"Added via rebalance plan {plan['title']}",
                        }
                    )

        cleaned_holdings = [h for h in holdings_copy if h["market_value_usd"] > 0.01]
        snap = db.create_snapshot(
            user_id,
            account_id=acc_id,
            as_of_date=today_str,
            holdings=cleaned_holdings,
            source_type="interim_rebalance",
            source_filename=f"Rebalance: {plan['title']}",
            notes=f"Interim snapshot generated from {len(acts)} completed rebalance action(s).",
        )
        created_snaps.append(snap)

    db.mark_plan_interim_applied(user_id, plan_id)
    return created_snaps


# ── What-If / Flyer Sizing Analyzer ───────────────────────────────────────────


def _compute_portfolio_risk_metrics(
    *,
    holdings: list[dict[str, Any]],
    candidate_ticker: str,
    trade_usd: float,
    trim_holding_id: str,
    post_total_usd: float,
    market_cache: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compute historical volatility, correlation, beta, and risk delta using aligned weekly returns."""
    cand_sym = candidate_ticker.strip().upper()
    cand_info = market_cache.get(cand_sym) or {}
    cand_returns = {r["d"]: float(r["r"]) for r in (cand_info.get("returns") or [])}

    # Aggregate portfolio weights by symbol for holdings with return series
    before_by_sym: dict[str, float] = {}
    after_by_sym: dict[str, float] = {}
    total_before = sum(float(h["effective_value_usd"]) for h in holdings)

    for h in holdings:
        sym = (h.get("ticker") or "").strip().upper()
        val = float(h["effective_value_usd"])
        if not sym:
            continue
        before_by_sym[sym] = before_by_sym.get(sym, 0.0) + val
        adj_val = max(0.0, val - trade_usd) if h["id"] == trim_holding_id else val
        after_by_sym[sym] = after_by_sym.get(sym, 0.0) + adj_val

    after_by_sym[cand_sym] = after_by_sym.get(cand_sym, 0.0) + trade_usd

    # Find symbols that have cached return series
    series_map: dict[str, dict[str, float]] = {}
    for sym in set(before_by_sym) | set(after_by_sym) | {cand_sym}:
        rec = market_cache.get(sym)
        if rec and rec.get("returns"):
            series_map[sym] = {r["d"]: float(r["r"]) for r in rec["returns"]}

    covered_before_usd = sum(v for s, v in before_by_sym.items() if s in series_map)
    coverage_pct = round((covered_before_usd / total_before * 100.0), 1) if total_before > 0 else 0.0

    # Align on dates shared by candidate and at least half of covered holdings
    cand_vol = cand_info.get("annual_vol_pct")
    cand_dd = cand_info.get("max_drawdown_pct")
    cand_beta = cand_info.get("beta")

    if not cand_returns or not series_map or total_before <= 0 or post_total_usd <= 0:
        return {
            "available": False,
            "coverage_pct": coverage_pct,
            "candidate_annual_vol_pct": cand_vol,
            "candidate_max_drawdown_pct": cand_dd,
            "candidate_beta": cand_beta,
            "portfolio_vol_before_pct": None,
            "portfolio_vol_after_pct": None,
            "portfolio_vol_delta_pct": None,
            "correlation_to_portfolio": None,
            "note": "Click Refresh Prices / Analytics to fetch 3-year historical return series for volatility & correlation modeling.",
        }

    # Build aligned date index across candidate + top covered portfolio symbols
    active_syms = [s for s in before_by_sym if s in series_map and before_by_sym[s] > 0]
    common_dates = set(cand_returns.keys())
    for s in active_syms:
        if len(common_dates & set(series_map[s].keys())) >= 24:
            common_dates &= set(series_map[s].keys())
    ordered_dates = sorted(common_dates)

    if len(ordered_dates) < 20:
        return {
            "available": False,
            "coverage_pct": coverage_pct,
            "candidate_annual_vol_pct": cand_vol,
            "candidate_max_drawdown_pct": cand_dd,
            "candidate_beta": cand_beta,
            "portfolio_vol_before_pct": None,
            "portfolio_vol_after_pct": None,
            "portfolio_vol_delta_pct": None,
            "correlation_to_portfolio": None,
            "note": "Not enough overlapping return history yet to compute portfolio correlation.",
        }

    # Uncovered / cash portion modeled as 0-vol cash so weights sum cleanly to total portfolio
    port_before = np.zeros(len(ordered_dates), dtype=float)
    port_after = np.zeros(len(ordered_dates), dtype=float)
    cand_vec = np.array([cand_returns[d] for d in ordered_dates], dtype=float)

    for s, val in before_by_sym.items():
        if s in series_map and all(d in series_map[s] for d in ordered_dates):
            w = val / total_before
            port_before += w * np.array([series_map[s][d] for d in ordered_dates], dtype=float)

    for s, val in after_by_sym.items():
        if s in series_map and all(d in series_map[s] for d in ordered_dates):
            w = val / post_total_usd
            port_after += w * np.array([series_map[s][d] for d in ordered_dates], dtype=float)

    vol_before = float(np.std(port_before, ddof=1) * math.sqrt(52.0) * 100.0)
    vol_after = float(np.std(port_after, ddof=1) * math.sqrt(52.0) * 100.0)
    cand_vol_calc = float(np.std(cand_vec, ddof=1) * math.sqrt(52.0) * 100.0)

    corr: float | None = None
    if np.std(port_before, ddof=1) > 1e-9 and np.std(cand_vec, ddof=1) > 1e-9:
        c = float(np.corrcoef(port_before, cand_vec)[0, 1])
        if math.isfinite(c):
            corr = round(c, 3)

    return {
        "available": True,
        "weeks_analyzed": len(ordered_dates),
        "coverage_pct": coverage_pct,
        "candidate_annual_vol_pct": round(cand_vol if cand_vol is not None else cand_vol_calc, 2),
        "candidate_max_drawdown_pct": cand_dd,
        "candidate_beta": cand_beta,
        "portfolio_vol_before_pct": round(vol_before, 2),
        "portfolio_vol_after_pct": round(vol_after, 2),
        "portfolio_vol_delta_pct": round(vol_after - vol_before, 2),
        "correlation_to_portfolio": corr,
        "note": f"Based on {len(ordered_dates)} aligned weekly returns covering {coverage_pct:.0f}% of existing holdings.",
    }


def analyze_whatif_scenario(
    *,
    overview: dict[str, Any],
    target_buckets: list[dict[str, Any]],
    policy: dict[str, Any],
    market_cache: dict[str, dict[str, Any]],
    ticker: str,
    funding_source: str = "new_cash",
    target_account_id: str = "",
    trim_holding_id: str = "",
    sizing_mode: str = "pct_portfolio",
    sizing_value: float = 1.5,
) -> dict[str, Any]:
    """Quantify allocation drift, policy caps, indirect ETF/sector overlap, risk, and stress tests for a flyer."""
    cand_sym = (ticker or "").strip().upper()
    if not cand_sym:
        raise ValueError("Ticker is required for What-If analysis.")

    whatif_basis = str(policy.get("whatif_basis") or "core")
    if whatif_basis not in {"core", "total"}:
        whatif_basis = "core"
    total_net_worth = float(overview["total_value_usd"] or 0.0)
    core_value = float(overview.get("core_value_usd") if overview.get("core_value_usd") is not None else total_net_worth)
    legacy_value = float(overview.get("legacy_value_usd") or 0.0)
    use_core_basis = (whatif_basis == "core") and (core_value > 0)
    current_total = core_value if use_core_basis else total_net_worth
    holdings = overview["holdings"]
    basis_holdings = [h for h in holdings if h.get("rebalance_policy") != "attrition_only"] if use_core_basis else holdings
    accounts = overview["accounts"]
    leaf_allocs = overview["leaf_allocations"]
    flyer_b = _flyer_bucket(target_buckets) or (leaf_allocs[-1] if leaf_allocs else None)
    flyer_bid = flyer_b["id"] if flyer_b else ""

    cand_info = market_cache.get(cand_sym) or {}
    cand_price = cand_info.get("quote_price")
    cand_name = cand_info.get("name") or cand_sym
    cand_sector = cand_info.get("sector") or "Technology" if cand_sym in {"MU", "NVDA", "AMD", "AVGO", "INTC", "TSM"} else (cand_info.get("sector") or "")
    cand_industry = cand_info.get("industry") or ("Semiconductors" if cand_sym in {"MU", "NVDA", "AMD", "AVGO", "INTC", "TSM"} else "")

    max_flyer_pct = float(policy.get("max_flyer_sleeve_pct") or 5.0)
    max_single_pct = float(policy.get("max_single_stock_pct") or 2.5)
    max_sector_pct = float(policy.get("max_sector_pct") or 30.0)

    # Resolve trade dollar size from sizing_mode
    val = max(0.0, float(sizing_value or 0.0))
    if sizing_mode == "usd":
        trade_usd = round(val, 2)
    elif sizing_mode == "pct_flyer_sleeve":
        flyer_cap_usd = current_total * (max_flyer_pct / 100.0)
        trade_usd = round(flyer_cap_usd * (val / 100.0), 2)
    else:  # pct_portfolio
        if funding_source == "new_cash" and val < 95.0:
            # Exact algebra so trade_usd / (current_total + trade_usd) == val/100
            trade_usd = round(current_total * (val / 100.0) / max(0.01, 1.0 - val / 100.0), 2) if current_total > 0 else 0.0
        else:
            trade_usd = round(current_total * (val / 100.0), 2)

    # Funding source details & taxable trim estimate
    trim_holding = next((h for h in holdings if h["id"] == trim_holding_id), None) if funding_source == "trim_holding" else None
    target_account = next((a for a in accounts if a["id"] == target_account_id), None)
    if target_account is None and trim_holding is not None:
        target_account = next((a for a in accounts if a["id"] == trim_holding["account_id"]), None)
    if target_account is None and accounts:
        # Prefer Roth/Tax-Free for asymmetric upside flyers if available, else Taxable
        target_account = next((a for a in accounts if a["tax_bucket"] == "tax_free"), accounts[0])

    funding_note = ""
    est_funding_tax_usd = 0.0
    if funding_source == "new_cash":
        post_total = round(current_total + trade_usd, 2)
        funding_note = f"Funded with ${trade_usd:,.0f} new cash into {target_account['name'] if target_account else 'selected account'} ($0 tax impact)."
    elif funding_source == "account_cash":
        post_total = current_total
        acct_cash = sum(h["effective_value_usd"] for h in holdings if h.get("is_cash") and (not target_account or h["account_id"] == target_account["id"]))
        funding_note = (
            f"Funded from existing cash (${acct_cash:,.0f} available in {target_account['name'] if target_account else 'portfolio'})."
        )
        if trade_usd > acct_cash:
            funding_note += f" Note: exceeds available account cash by ${trade_usd - acct_cash:,.0f}."
    elif funding_source == "trim_holding" and trim_holding:
        post_total = current_total
        trade_usd = min(trade_usd, float(trim_holding["effective_value_usd"]))
        if trim_holding["tax_bucket"] == "taxable" and trim_holding.get("unrealized_gain_usd") is not None and trim_holding["effective_value_usd"] > 0:
            prop_gain = float(trim_holding["unrealized_gain_usd"]) * (trade_amt_ratio := trade_usd / float(trim_holding["effective_value_usd"]))
            _ = trade_amt_ratio
            rate = float(policy.get("default_stcg_rate_pct" if trim_holding.get("has_short_term_lots") else "default_ltcg_rate_pct") or 15.0) / 100.0
            if prop_gain > 0:
                est_funding_tax_usd = round(prop_gain * rate, 2)
                funding_note = (
                    f"Trimming ${trade_usd:,.0f} of {trim_holding['ticker'] or trim_holding['name']} in Taxable {trim_holding['account_name']} "
                    f"(est. +${prop_gain:,.0f} gain, ~${est_funding_tax_usd:,.0f} tax)."
                )
            else:
                funding_note = f"Trimming ${trade_usd:,.0f} of {trim_holding['ticker'] or trim_holding['name']} at an unrealized loss (~-${abs(prop_gain):,.0f}; $0 tax)."
        else:
            funding_note = f"Trimming ${trade_usd:,.0f} of {trim_holding['ticker'] or trim_holding['name']} inside {trim_holding['account_name']} ($0 tax)."
    else:
        post_total = current_total
        funding_note = "Select a holding to trim or switch funding to New Cash."

    trade_pct_portfolio = round((trade_usd / post_total * 100.0), 2) if post_total > 0 else 0.0
    post_net_worth = round(total_net_worth + trade_usd, 2) if funding_source == "new_cash" else total_net_worth
    trade_pct_total_net_worth = round((trade_usd / post_net_worth * 100.0), 2) if post_net_worth > 0 else 0.0
    est_shares = round(trade_usd / float(cand_price), 4) if cand_price and float(cand_price) > 0 else None

    # Before vs. After Allocation Impact
    after_bucket_usd = {b["id"]: float(b["actual_usd"]) for b in leaf_allocs}
    if flyer_bid in after_bucket_usd:
        after_bucket_usd[flyer_bid] += trade_usd
    if funding_source == "account_cash":
        cash_b = next((b for b in leaf_allocs if b["slug"] == "cash" or "cash" in b["name"].lower()), None)
        if cash_b:
            after_bucket_usd[cash_b["id"]] = max(0.0, after_bucket_usd[cash_b["id"]] - trade_usd)
    elif funding_source == "trim_holding" and trim_holding:
        for sp in trim_holding.get("splits") or []:
            bid = sp["bucket_id"]
            if bid in after_bucket_usd:
                after_bucket_usd[bid] = max(0.0, after_bucket_usd[bid] - trade_usd * float(sp["weight_pct"]) / 100.0)

    allocation_impact = []
    for b in leaf_allocs:
        after_usd = round(after_bucket_usd[b["id"]], 2)
        after_pct = round((after_usd / post_total * 100.0), 2) if post_total > 0 else 0.0
        allocation_impact.append(
            {
                "id": b["id"],
                "name": b["name"],
                "color": b["color"],
                "is_flyer_sleeve": b["is_flyer_sleeve"],
                "target_pct": b["target_pct"],
                "before_pct": b["actual_pct"],
                "after_pct": after_pct,
                "delta_pct": round(after_pct - b["actual_pct"], 2),
                "after_drift_pct": round(after_pct - b["target_pct"], 2),
            }
        )

    # Direct + Indirect ETF Overlap for this exact ticker & its sector!
    direct_existing_usd = round(
        sum(float(h["effective_value_usd"]) for h in holdings if (h.get("ticker") or "").upper() == cand_sym), 2
    )
    indirect_sources: list[dict[str, Any]] = []
    indirect_total_usd = 0.0
    for h in holdings:
        h_sym = (h.get("ticker") or "").upper()
        if not h_sym or h_sym == cand_sym:
            continue
        m = market_cache.get(h_sym) or {}
        top_h = m.get("top_holdings") or FALLBACK_ETF_PROFILES.get(h_sym, {}).get("top_holdings") or []
        match = next((item for item in top_h if str(item.get("symbol") or "").upper() == cand_sym), None)
        if match:
            wt_pct = float(match["weight_pct"])
            eff_usd = round(float(h["effective_value_usd"]) * wt_pct / 100.0, 2)
            if eff_usd > 0:
                indirect_total_usd += eff_usd
                indirect_sources.append(
                    {
                        "fund_ticker": h_sym,
                        "account_name": h["account_name"],
                        "fund_weight_pct": wt_pct,
                        "indirect_usd": eff_usd,
                    }
                )
    indirect_total_usd = round(indirect_total_usd, 2)
    total_effective_ticker_usd = round(direct_existing_usd + indirect_total_usd + trade_usd, 2)
    total_effective_ticker_pct = round((total_effective_ticker_usd / post_total * 100.0), 2) if post_total > 0 else 0.0
    direct_after_usd = round(direct_existing_usd + trade_usd, 2)
    direct_after_pct = round((direct_after_usd / post_total * 100.0), 2) if post_total > 0 else 0.0

    # Sector exposure before vs after
    sector_before_entry = next((s for s in overview["sector_exposure"] if s["sector"].lower() == cand_sector.lower()), None) if cand_sector else None
    sector_before_usd = float(sector_before_entry["value_usd"]) if sector_before_entry else 0.0
    sector_before_pct = float(sector_before_entry["pct"]) if sector_before_entry else 0.0
    sector_after_usd = round(sector_before_usd + trade_usd, 2)
    sector_after_pct = round((sector_after_usd / post_total * 100.0), 2) if post_total > 0 else 0.0

    # Flyer sleeve before vs after
    flyer_after_row = next((r for r in allocation_impact if r["id"] == flyer_bid), None)
    flyer_after_pct = flyer_after_row["after_pct"] if flyer_after_row else trade_pct_portfolio
    flyer_before_pct = flyer_after_row["before_pct"] if flyer_after_row else 0.0
    flyer_room_usd = max(0.0, round(post_total * (max_flyer_pct / 100.0) - (after_bucket_usd.get(flyer_bid, 0.0) - trade_usd), 2))
    single_room_usd = max(0.0, round(post_total * (max_single_pct / 100.0) - direct_existing_usd, 2))
    recommended_max_usd = round(min(flyer_room_usd, single_room_usd), 2)

    guardrail_checks = [
        {
            "key": "single_stock_cap",
            "label": f"{cand_sym} Single-Stock Cap (Direct)",
            "before_pct": round((direct_existing_usd / current_total * 100.0), 2) if current_total > 0 else 0.0,
            "after_pct": direct_after_pct,
            "limit_pct": max_single_pct,
            "status": "breach" if direct_after_pct > max_single_pct else ("warn" if direct_after_pct >= max_single_pct * 0.85 else "pass"),
            "detail": f"Direct {direct_after_pct:.2f}% (effective w/ ETFs: {total_effective_ticker_pct:.2f}%) vs {max_single_pct:.1f}% cap.",
        },
        {
            "key": "flyer_sleeve_cap",
            "label": "Total Flyers Sleeve Cap",
            "before_pct": flyer_before_pct,
            "after_pct": flyer_after_pct,
            "limit_pct": max_flyer_pct,
            "status": "breach" if flyer_after_pct > max_flyer_pct else ("warn" if flyer_after_pct >= max_flyer_pct * 0.85 else "pass"),
            "detail": f"Flyers sleeve moves {flyer_before_pct:.2f}% → {flyer_after_pct:.2f}% (cap {max_flyer_pct:.1f}%).",
        },
    ]
    if cand_sector:
        guardrail_checks.append(
            {
                "key": "sector_cap",
                "label": f"{cand_sector} Sector Exposure",
                "before_pct": sector_before_pct,
                "after_pct": sector_after_pct,
                "limit_pct": max_sector_pct,
                "status": "breach" if sector_after_pct > max_sector_pct else ("warn" if sector_after_pct >= max_sector_pct * 0.9 else "pass"),
                "detail": f"{cand_sector} moves {sector_before_pct:.1f}% → {sector_after_pct:.1f}% (cap {max_sector_pct:.1f}%).",
            }
        )

    # Risk & Correlation Math (computed against Manageable Core when whatif_basis == "core")
    risk_metrics = _compute_portfolio_risk_metrics(
        holdings=basis_holdings,
        candidate_ticker=cand_sym,
        trade_usd=trade_usd,
        trim_holding_id=trim_holding["id"] if trim_holding else "",
        post_total_usd=post_total,
        market_cache=market_cache,
    )

    # Concrete Dollar & Portfolio-Pct Stress Tests (include historical worst drawdown if known!)
    shock_specs = [
        ("Severe Crash (-60%)", -60.0),
        ("Sharp Drawdown (-50%)", -50.0),
        ("Pullback (-30%)", -30.0),
        ("Strong Rally (+50%)", 50.0),
        ("Doubles (+100%)", 100.0),
    ]
    hist_dd = risk_metrics.get("candidate_max_drawdown_pct")
    if hist_dd is not None and hist_dd < -10.0:
        shock_specs.insert(0, (f"3-Yr Historical Max Drawdown ({hist_dd:.0f}%)", float(hist_dd)))

    stress_tests = []
    for label, move_pct in shock_specs:
        # Include direct position + indirect overlap for total impact, and highlight flyer-only impact
        flyer_delta_usd = round(trade_usd * (move_pct / 100.0), 2)
        total_delta_usd = round(total_effective_ticker_usd * (move_pct / 100.0), 2)
        stress_tests.append(
            {
                "label": label,
                "move_pct": round(move_pct, 1),
                "flyer_delta_usd": flyer_delta_usd,
                "flyer_portfolio_pct": round((flyer_delta_usd / post_total * 100.0), 2) if post_total > 0 else 0.0,
                "total_exposure_delta_usd": total_delta_usd,
                "total_exposure_portfolio_pct": round((total_delta_usd / post_total * 100.0), 2) if post_total > 0 else 0.0,
            }
        )

    # Sizing Ladder Comparison (Starter 0.5%, Moderate 1.0%, Policy Max, Aggressive 4.0%)
    ladder_pcts = sorted({0.5, 1.0, round(max_single_pct, 2), min(5.0, round(max_single_pct * 1.5, 2))})
    sizing_ladder = []
    for lp in ladder_pcts:
        l_usd = round(current_total * (lp / 100.0), 2)
        l_total = current_total + l_usd if funding_source == "new_cash" else current_total
        l_port_pct = round((l_usd / l_total * 100.0), 2) if l_total > 0 else lp
        l_50_loss = round(l_usd * -0.5, 2)
        l_100_gain = round(l_usd * 1.0, 2)
        status = "pass"
        if (direct_existing_usd + l_usd) / max(1.0, l_total) * 100.0 > max_single_pct or l_usd > flyer_room_usd:
            status = "breach"
        sizing_ladder.append(
            {
                "pct_of_portfolio": l_port_pct,
                "amount_usd": l_usd,
                "est_shares": round(l_usd / float(cand_price), 2) if cand_price and float(cand_price) > 0 else None,
                "down_50_usd": l_50_loss,
                "up_100_usd": l_100_gain,
                "policy_status": status,
            }
        )

    # Account placement tip
    account_tip = (
        "Tax-Free (Roth IRA / HSA) shields big asymmetric upside from capital gains tax, though you cannot harvest losses if the flyer drops. "
        "Taxable lets you deduct capital losses against gains if it goes south, but taxes big winners."
    )

    return {
        "ticker": cand_sym,
        "name": cand_name,
        "sector": cand_sector,
        "industry": cand_industry,
        "quote_price": cand_price,
        "whatif_basis": "core" if use_core_basis else "total",
        "has_legacy_carveout": legacy_value > 0 and use_core_basis,
        "trade_usd": round(trade_usd, 2),
        "trade_pct_portfolio": trade_pct_portfolio,
        "trade_pct_total_net_worth": trade_pct_total_net_worth,
        "est_shares": est_shares,
        "post_total_usd": post_total,
        "post_net_worth_usd": post_net_worth,
        "funding_source": funding_source,
        "target_account": {
            "id": target_account["id"],
            "name": target_account["name"],
            "institution": target_account["institution"],
            "tax_bucket": target_account["tax_bucket"],
        }
        if target_account
        else None,
        "funding_note": funding_note,
        "est_funding_tax_usd": est_funding_tax_usd,
        "recommended_max_usd": recommended_max_usd,
        "recommended_max_pct": round((recommended_max_usd / max(1.0, post_total) * 100.0), 2),
        "overlap": {
            "direct_existing_usd": direct_existing_usd,
            "indirect_etf_usd": indirect_total_usd,
            "indirect_sources": indirect_sources,
            "total_effective_usd": total_effective_ticker_usd,
            "total_effective_pct": total_effective_ticker_pct,
            "sector_before_pct": sector_before_pct,
            "sector_after_pct": sector_after_pct,
        },
        "guardrails": guardrail_checks,
        "allocation_impact": allocation_impact,
        "risk_metrics": risk_metrics,
        "stress_tests": stress_tests,
        "sizing_ladder": sizing_ladder,
        "account_placement_tip": account_tip,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
