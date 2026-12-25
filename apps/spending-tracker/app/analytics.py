from __future__ import annotations

import hashlib
import json
import re
import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from app.parsers import is_generic_rule_pattern


def _parse_iso(d: str) -> date | None:
    try:
        return date.fromisoformat(str(d)[:10])
    except ValueError:
        return None


def _shift_month(ym: str, delta_months: int) -> str:
    try:
        y, m = int(ym[:4]), int(ym[5:7])
    except (ValueError, IndexError):
        return ""
    total = (y * 12 + (m - 1)) + delta_months
    ny, nm = divmod(total, 12)
    return f"{ny:04d}-{nm + 1:02d}"


def resolve_timeframe(
    *,
    timeframe: str = "12m",
    year: int | None = None,
    month: str = "",
    date_from: str = "",
    date_to: str = "",
    all_dates: list[str] | None = None,
    today: date | None = None,
) -> tuple[str, str, str]:
    """Return (start_iso, end_iso, human_label) anchored to latest transaction date or today."""
    ref_today = today or date.today()
    valid_dates = sorted(d for d in (all_dates or []) if len(d) >= 10)
    anchor = _parse_iso(valid_dates[-1]) if valid_dates else ref_today
    if anchor is None:
        anchor = ref_today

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


def _detect_recurring_charges(
    *,
    all_transactions: list[dict[str, Any]],
    cat_by_id: dict[str, dict[str, Any]],
    scope: str,
    anchor: date,
) -> dict[str, Any]:
    """Detect recurring monthly, quarterly, and annual expenses plus price creep."""
    groups: dict[tuple[str, str], list[tuple[date, float, dict[str, Any]]]] = defaultdict(list)
    for t in all_transactions:
        if scope in {"personal", "llc"} and t.get("entity_scope") != scope:
            continue
        if (t.get("flow_kind") or "expense") != "expense":
            continue
        if t.get("is_one_off"):
            continue
        amt = float(t.get("amount_usd") or 0.0)
        if amt >= -0.99:
            continue
        mkey = str(t.get("merchant_key") or "").strip().upper()
        if not mkey or mkey == "UNKNOWN":
            continue
        d = _parse_iso(t.get("tx_date", ""))
        if d is None:
            continue
        escope = "llc" if t.get("entity_scope") == "llc" else "personal"
        groups[(mkey, escope)].append((d, round(abs(amt), 2), t))

    items: list[dict[str, Any]] = []
    for (mkey, escope), entries in groups.items():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda e: e[0])
        dates = [e[0] for e in entries]
        amts = [e[1] for e in entries]
        gaps = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]
        if not gaps:
            continue
        med_gap = float(statistics.median(gaps))

        cadence = ""
        monthly_factor = 1.0
        annual_factor = 12.0
        band_lo = 0
        band_hi = 0
        max_stale_days = 65
        if 25 <= med_gap <= 35:
            cadence = "monthly"
            monthly_factor = 1.0
            annual_factor = 12.0
            band_lo, band_hi = 22, 38
            max_stale_days = 65
        elif 80 <= med_gap <= 100:
            cadence = "quarterly"
            monthly_factor = 1.0 / 3.0
            annual_factor = 4.0
            band_lo, band_hi = 72, 110
            max_stale_days = 140
        elif 350 <= med_gap <= 380:
            cadence = "annual"
            monthly_factor = 1.0 / 12.0
            annual_factor = 1.0
            band_lo, band_hi = 340, 390
            max_stale_days = 420
        else:
            continue

        # Must still be active relative to the dataset's latest date
        last_date = dates[-1]
        if (anchor - last_date).days > max_stale_days:
            continue

        # Gap regularity check
        if len(gaps) == 1:
            if cadence == "monthly":
                if not (27 <= gaps[0] <= 33):
                    continue
                if max(amts) > 0 and abs(amts[1] - amts[0]) / max(amts) > 0.15:
                    continue
            else:
                if max(amts) > 0 and abs(amts[1] - amts[0]) / max(amts) > 0.25:
                    continue
        else:
            in_band = sum(1 for g in gaps if band_lo <= g <= band_hi)
            if in_band / len(gaps) < 0.6:
                continue
            med_all = float(statistics.median(amts))
            tol = max(5.0, med_all * 0.30)
            stable = sum(1 for a in amts if abs(a - med_all) <= tol)
            if stable / len(amts) < 0.65:
                continue

        latest_amt = round(amts[-1], 2)
        prior_median = round(float(statistics.median(amts[:-1])), 2)
        delta_usd = round(latest_amt - prior_median, 2)
        delta_pct = round((delta_usd / prior_median) * 100.0, 1) if prior_median > 0 else 0.0
        price_creep = delta_usd >= 1.0 and delta_pct >= 5.0
        price_creep_monthly = round(delta_usd * monthly_factor, 2) if price_creep else 0.0

        latest_tx = entries[-1][2]
        cid = latest_tx.get("category_id")
        c_meta = cat_by_id.get(cid) if cid else None
        cat_name = (c_meta["name"] if c_meta else (latest_tx.get("category_name") or "Uncategorized"))
        cat_color = (c_meta["color"] if c_meta else (latest_tx.get("category_color") or "#94a3b8"))

        next_date = last_date + timedelta(days=max(1, int(round(med_gap))))
        items.append(
            {
                "merchant_key": mkey,
                "merchant_name": latest_tx.get("merchant_name") or latest_tx.get("raw_description") or mkey,
                "category_id": cid,
                "category_name": cat_name,
                "category_color": cat_color,
                "entity_scope": escope,
                "cadence": cadence,
                "median_gap_days": round(med_gap, 1),
                "latest_amount_usd": latest_amt,
                "median_amount_usd": prior_median,
                "monthly_equivalent_usd": round(latest_amt * monthly_factor, 2),
                "annual_equivalent_usd": round(latest_amt * annual_factor, 2),
                "delta_usd": delta_usd,
                "delta_pct": delta_pct,
                "price_creep": price_creep,
                "price_creep_monthly_usd": price_creep_monthly,
                "occurrences": len(entries),
                "last_date": last_date.isoformat(),
                "next_expected_date": next_date.isoformat(),
            }
        )

    items.sort(key=lambda x: (x["monthly_equivalent_usd"], x["latest_amount_usd"]), reverse=True)
    return {
        "items": items[:40],
        "count": len(items),
        "monthly_run_rate_usd": round(sum(x["monthly_equivalent_usd"] for x in items), 2),
        "annual_run_rate_usd": round(sum(x["annual_equivalent_usd"] for x in items), 2),
        "price_creep_count": sum(1 for x in items if x["price_creep"]),
    }


def _is_manual_tx(t: dict[str, Any]) -> bool:
    if str(t.get("source_type") or "").upper() == "MANUAL":
        return True
    return str(t.get("tx_fingerprint") or "").startswith("manual:")


def _is_dup_dismissed(t: dict[str, Any]) -> bool:
    if "triage_dismissed" in t:
        return bool(t.get("triage_dismissed"))
    return bool(t.get("triage_reviewed"))


_DUP_DATE_STAMP_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bDESC\s+DATE\s*:\s*\d{4,8}\b", re.IGNORECASE),
    re.compile(r"\bEED\s*:\s*\d{4,8}\b", re.IGNORECASE),
    re.compile(r"\b(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}\b"),
    re.compile(r"\b\d{1,2}[-/]\d{1,2}[-/](?:19|20)?\d{2}\b"),
    re.compile(r"\b(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])\b"),
)
_DUP_TAGGED_ID_RE = re.compile(
    r"\b(TRACE|TRN|IND\s+ID|CONF|REF|TXN|AUTH|SEQ|PMT|PAYMENT|ORDER|INVOICE|INV|TICKET|ORIG\s+ID)"
    r"(?:\s*#\s*:?|\s*:\s*#?|\s+#)\s*"
    r"(?!(?:IND\s+NAME|ORIG\s+CO|ORIG\s+ID|DESC\s+DATE|CO\s+ENTRY|SEC|TRACE|EED|TRN)\b)"
    r"([A-Z0-9][A-Z0-9_-]{1,})(?!\s*:)",
    re.IGNORECASE,
)
_DUP_HASH_NUM_RE = re.compile(r"#(\d{3,})\b")
_DUP_STANDALONE_DIGITS_RE = re.compile(r"(?<![A-Z0-9])\d{4,}(?![A-Z0-9])")
_DUP_ALNUM_TOKEN_RE = re.compile(r"(?<![A-Z0-9])[A-Z0-9]{6,}(?![A-Z0-9])")
_DUP_ACH_LABEL_STOP = frozenset(
    {"IND", "NAME", "ORIG", "DESC", "DATE", "ENTRY", "DESCR", "SEC", "TRACE", "EED", "TRN"}
)


def _strip_dup_date_stamps(raw_description: str) -> str:
    out = str(raw_description or "").upper()
    for rx in _DUP_DATE_STAMP_RES:
        out = rx.sub(" ", out)
    return out


def _extract_reference_ids(raw_description: str) -> set[str]:
    """
    Extract transaction/ticket/trace/reference/account-mask IDs from raw_description so distinct
    airline tickets, Wise transfers, ACH payments, and masked account suffixes are excluded.
    """
    cleaned = _strip_dup_date_stamps(raw_description)
    ids: set[str] = set()
    for m in _DUP_TAGGED_ID_RE.finditer(cleaned):
        tag = re.sub(r"\s+", "_", m.group(1).upper())
        val = m.group(2).upper()
        if val not in _DUP_ACH_LABEL_STOP:
            ids.add(f"{tag}:{val}")
    for m in _DUP_HASH_NUM_RE.finditer(cleaned):
        ids.add(f"#{m.group(1)}")
    for m in _DUP_STANDALONE_DIGITS_RE.finditer(cleaned):
        ids.add(m.group(0))
    for m in _DUP_ALNUM_TOKEN_RE.finditer(cleaned):
        tok = m.group(0)
        if sum(ch.isdigit() for ch in tok) >= 3:
            ids.add(tok)
    return ids


def _normalize_raw_description(raw_description: str) -> str:
    """Uppercase, strip date stamps, and collapse punctuation/whitespace."""
    cleaned = _strip_dup_date_stamps(raw_description)
    return re.sub(r"[^A-Z0-9]+", " ", cleaned).strip()


def _duplicate_content_hash(tx_a: dict[str, Any], tx_b: dict[str, Any]) -> str:
    """Deterministic short SHA-256 of both rows' duplicate-relevant fields."""
    def _row_fields(tx: dict[str, Any]) -> dict[str, Any]:
        return {
            "tx_date": str(tx.get("tx_date") or ""),
            "amount_usd": round(float(tx.get("amount_usd") or 0.0), 2),
            "account_id": str(tx.get("account_id") or ""),
            "raw_description": str(tx.get("raw_description") or "").strip(),
            "merchant_name": str(tx.get("merchant_name") or "").strip(),
            "memo": str(tx.get("memo") or "").strip(),
            "check_number": str(tx.get("check_number") or "").strip(),
        }

    payload = json.dumps([_row_fields(tx_a), _row_fields(tx_b)], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _is_opaque_or_generic_merchant(tx: dict[str, Any], mkey: str) -> bool:
    if tx.get("is_opaque"):
        return True
    if not mkey or mkey == "UNKNOWN":
        return True
    return is_generic_rule_pattern(mkey)


def _detect_duplicate_candidates(all_transactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Stage-1 high-precision deterministic duplicate pre-filter:
      (a) Manual-vs-CSV collisions: MANUAL rows matching an imported row with equal ABS(amount_usd),
          same sign, within ±5 days (excluding transfers), requiring same_acct OR same_merch.
      (b) Double-charges: imported vs imported expense pairs on the SAME account within <=1 day,
          amount >= $10, excluding distinct check_numbers, distinct reference/ticket/trace/mask IDs,
          distinct normalized raw_descriptions, habitual repeat-amount items (>= 4 occurrences),
          and refund-offset pairs within 14 days.
    """
    parsed: list[tuple[dict[str, Any], date, float, int]] = []
    merchant_tx_counts: dict[str, int] = defaultdict(int)
    same_amount_counts: dict[tuple[str, str, float], int] = defaultdict(int)

    for t in all_transactions:
        d = _parse_iso(t.get("tx_date", ""))
        if d is None:
            continue
        amt = round(float(t.get("amount_usd") or 0.0), 2)
        if abs(amt) < 0.01:
            continue
        sign = 1 if amt > 0 else -1
        abs_amt = round(abs(amt), 2)
        parsed.append((t, d, abs_amt, sign))

        mkey = str(t.get("merchant_key") or "").strip().upper()
        if mkey and mkey != "UNKNOWN":
            merchant_tx_counts[mkey] += 1
            if (t.get("flow_kind") or "expense") == "expense" and sign < 0:
                same_amount_counts[(str(t.get("account_id") or ""), mkey, abs_amt)] += 1

    duplicates: list[dict[str, Any]] = []
    paired_ids: set[str] = set()

    # (a) Manual-vs-CSV collision detection
    manual_rows = [item for item in parsed if _is_manual_tx(item[0]) and (item[0].get("flow_kind") or "expense") != "transfer"]
    imported_rows = [item for item in parsed if not _is_manual_tx(item[0]) and (item[0].get("flow_kind") or "expense") != "transfer"]

    imported_by_key: dict[tuple[float, int], list[tuple[dict[str, Any], date, float, int]]] = defaultdict(list)
    for item in imported_rows:
        imported_by_key[(item[2], item[3])].append(item)

    manual_candidates: list[tuple[int, int, int, dict[str, Any], dict[str, Any]]] = []
    for m_tx, m_d, amt, sign in manual_rows:
        if m_tx.get("triage_dismissed"):
            continue
        m_key = str(m_tx.get("merchant_key") or "").strip().upper()
        m_generic = _is_opaque_or_generic_merchant(m_tx, m_key)
        for i_tx, i_d, _, _ in imported_by_key.get((amt, sign), ()):
            if _is_dup_dismissed(i_tx):
                continue
            day_diff = abs((i_d - m_d).days)
            if day_diff > 5:
                continue
            same_acct_bool = m_tx.get("account_id") == i_tx.get("account_id")
            i_key = str(i_tx.get("merchant_key") or "").strip().upper()
            i_generic = _is_opaque_or_generic_merchant(i_tx, i_key)
            same_merch_bool = (
                m_generic
                or i_generic
                or bool(m_key and i_key and (m_key == i_key or m_key in i_key or i_key in m_key))
            )
            if not (same_acct_bool or same_merch_bool):
                continue
            same_acct = 0 if same_acct_bool else 1
            same_merch = 0 if same_merch_bool else 1
            manual_candidates.append((same_acct, same_merch, day_diff, m_tx, i_tx))

    manual_candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    used_manual: set[str] = set()
    used_imported: set[str] = set()
    for _, _, day_diff, m_tx, i_tx in manual_candidates:
        if m_tx["id"] in used_manual or i_tx["id"] in used_imported:
            continue
        used_manual.add(m_tx["id"])
        used_imported.add(i_tx["id"])
        paired_ids.add(m_tx["id"])
        paired_ids.add(i_tx["id"])
        pair_key = f"manual_vs_csv:{m_tx['id']}:{i_tx['id']}"
        i_key = str(i_tx.get("merchant_key") or m_tx.get("merchant_key") or "").strip().upper()
        abs_amt = round(abs(float(m_tx["amount_usd"])), 2)
        duplicates.append(
            {
                "id": pair_key,
                "pair_key": pair_key,
                "content_hash": _duplicate_content_hash(m_tx, i_tx),
                "kind": "manual_vs_csv",
                "amount_usd": abs_amt,
                "day_diff": day_diff,
                "manual_tx": m_tx,
                "imported_tx": i_tx,
                "tx_ids": [m_tx["id"], i_tx["id"]],
                "merchant_name": i_tx.get("merchant_name") or m_tx.get("merchant_name") or "",
                "merchant_tx_count": merchant_tx_counts.get(i_key, 0),
                "same_amount_count": same_amount_counts.get((str(i_tx.get("account_id") or ""), i_key, abs_amt), 0),
                "reason": f"Manual entry ({m_tx['tx_date']}) matches imported row ({i_tx['tx_date']})",
            }
        )

    # (b) High-precision imported vs imported double-charge detection
    refunds_by_key: dict[tuple[str, float], list[tuple[str, date]]] = defaultdict(list)
    expenses_by_key: dict[tuple[str, str, float], list[tuple[dict[str, Any], date, str, str, frozenset[str]]]] = defaultdict(list)

    for t, d, amt, sign in parsed:
        mkey = str(t.get("merchant_key") or "").strip().upper()
        if not mkey or mkey == "UNKNOWN" or t.get("is_opaque"):
            continue
        fk = t.get("flow_kind") or "expense"
        if fk == "refund" or (sign > 0 and fk in {"expense", "refund"}):
            refunds_by_key[(mkey, amt)].append((t["id"], d))
        elif fk == "expense" and sign < 0 and amt >= 10.0 and not _is_manual_tx(t) and t["id"] not in paired_ids:
            raw_desc = str(t.get("raw_description") or "")
            norm_desc = _normalize_raw_description(raw_desc)
            chk_num = str(t.get("check_number") or "").strip()
            ref_ids = frozenset(_extract_reference_ids(raw_desc))
            expenses_by_key[(str(t.get("account_id") or ""), mkey, amt)].append((t, d, norm_desc, chk_num, ref_ids))

    used_refund_ids: set[str] = set()
    for (acct_id, mkey, amt), rows in expenses_by_key.items():
        if len(rows) < 2:
            continue
        hist_same_amt = same_amount_counts.get((acct_id, mkey, amt), len(rows))
        # High-frequency repeat-amount habit suppression (tolls, daily markets, rentals)
        if hist_same_amt >= 4:
            continue

        # Sort identical (norm_desc, check_number, ref_ids) rows adjacent and chronological
        rows.sort(key=lambda r: (r[2], r[3], tuple(sorted(r[4])), r[1], r[0]["id"]))
        i = 0
        while i < len(rows) - 1:
            tx_a, d_a, norm_a, chk_a, ids_a = rows[i]
            tx_b, d_b, norm_b, chk_b, ids_b = rows[i + 1]

            # Distinct check_number -> exclude
            if (chk_a or chk_b) and chk_a != chk_b:
                i += 1
                continue
            # Distinct extracted reference / ticket / trace / mask IDs -> exclude
            if (ids_a or ids_b) and ids_a != ids_b:
                i += 1
                continue
            # Distinct normalized raw_description -> exclude
            if norm_a and norm_b and norm_a != norm_b:
                i += 1
                continue

            # Ensure chronological order (first_tx <= second_tx)
            if (d_b, tx_b["id"]) < (d_a, tx_a["id"]):
                tx_a, d_a, tx_b, d_b = tx_b, d_b, tx_a, d_a
            day_diff = (d_b - d_a).days
            if day_diff > 1:
                i += 1
                continue
            # Skip if both rows are already dismissed / reviewed
            if _is_dup_dismissed(tx_a) and _is_dup_dismissed(tx_b):
                i += 1
                continue
            # Check if offset by a matching refund within [d_a, d_b + 14 days]
            offset_ref_id = None
            for ref_id, ref_d in refunds_by_key.get((mkey, amt), ()):
                if ref_id in used_refund_ids:
                    continue
                if d_a <= ref_d <= d_b + timedelta(days=14):
                    offset_ref_id = ref_id
                    break
            if offset_ref_id:
                used_refund_ids.add(offset_ref_id)
                i += 2
                continue

            lo_id, hi_id = (tx_a["id"], tx_b["id"]) if tx_a["id"] <= tx_b["id"] else (tx_b["id"], tx_a["id"])
            pair_key = f"double_charge:{lo_id}:{hi_id}"
            hash_a, hash_b = (tx_a, tx_b) if tx_a["id"] <= tx_b["id"] else (tx_b, tx_a)
            duplicates.append(
                {
                    "id": pair_key,
                    "pair_key": pair_key,
                    "content_hash": _duplicate_content_hash(hash_a, hash_b),
                    "kind": "double_charge",
                    "amount_usd": amt,
                    "day_diff": day_diff,
                    "first_tx": tx_a,
                    "second_tx": tx_b,
                    "tx_ids": [tx_a["id"], tx_b["id"]],
                    "merchant_name": tx_a.get("merchant_name") or tx_b.get("merchant_name") or mkey,
                    "merchant_tx_count": merchant_tx_counts.get(mkey, 0),
                    "same_amount_count": hist_same_amt,
                    "reason": f"Possible double-charge ({tx_a['tx_date']} & {tx_b['tx_date']})",
                }
            )
            i += 2

    duplicates.sort(key=lambda x: (0 if x["kind"] == "manual_vs_csv" else 1, -x["amount_usd"], x["day_diff"]))
    return duplicates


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
    duplicate_reviews: dict[str, dict[str, Any]] | None = None,
    require_ai_review: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    ref_today = today or date.today()
    all_dates = [t["tx_date"] for t in all_transactions if t.get("tx_date")]
    start_iso, end_iso, tf_label = resolve_timeframe(
        timeframe=timeframe,
        year=year,
        month=month,
        date_from=date_from,
        date_to=date_to,
        all_dates=all_dates,
        today=ref_today,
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

    # Full-history per-month category spend (scoped only, not window-clipped) for prior 3M drift baseline
    all_monthly_cat_spend: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    all_active_months_set: set[str] = set()
    for t in all_transactions:
        if scope in {"personal", "llc"} and t.get("entity_scope") != scope:
            continue
        fk = t.get("flow_kind") or "expense"
        if fk not in {"expense", "refund"}:
            continue
        ym = str(t.get("tx_date") or "")[:7]
        if len(ym) != 7:
            continue
        cid = t.get("category_id") or "__uncategorized__"
        all_monthly_cat_spend[ym][cid] += -float(t.get("amount_usd") or 0.0)
        all_active_months_set.add(ym)

    def _compute_drift(cid: str, recent_yms: list[str], prior_anchor_ym: str) -> tuple[float | None, float | None, float | None]:
        if not recent_yms or not prior_anchor_ym:
            return None, None, None
        prev_3 = [_shift_month(prior_anchor_ym, -k) for k in (1, 2, 3)]
        valid_prior = [m for m in prev_3 if m and m in all_active_months_set]
        if len(valid_prior) < 2:
            return None, None, None
        recent_avg = sum(all_monthly_cat_spend[m].get(cid, 0.0) for m in recent_yms) / len(recent_yms)
        prior_avg = sum(all_monthly_cat_spend[m].get(cid, 0.0) for m in valid_prior) / len(valid_prior)
        prior_r = round(prior_avg, 2)
        recent_r = round(recent_avg, 2)
        if prior_avg < 25.0:
            return prior_r, recent_r, None
        delta_pct = round(((recent_avg - prior_avg) / prior_avg) * 100.0, 1)
        return prior_r, recent_r, delta_pct

    # Monthly series sorted chronologically
    sorted_window_yms = sorted(monthly_agg.keys())
    monthly_series = []
    for ym in sorted_window_yms:
        m = monthly_agg[ym]
        m_total = round(m["total_usd"], 2)
        m_cats = []
        for item in monthly_cat_agg.get(ym, {}).values():
            c_tot = round(item["total_usd"], 2)
            base_3m, rec_pace, d_pct = _compute_drift(item["category_id"], [ym], ym)
            m_cats.append(
                {
                    **item,
                    "baseline_usd": round(item["baseline_usd"], 2),
                    "one_off_usd": round(item["one_off_usd"], 2),
                    "total_usd": c_tot,
                    "share_pct": round((c_tot / m_total * 100.0), 1) if m_total > 0 else 0.0,
                    "baseline_3m_avg_usd": base_3m,
                    "recent_pace_usd": rec_pace,
                    "delta_pct": d_pct,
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

    # Category list sorted by total spend descending (with rolling 3M drift vs prior 3 months)
    if len(sorted_window_yms) <= 3:
        cat_recent_yms = sorted_window_yms
    else:
        recent_count = min(3, len(sorted_window_yms) - 3)
        cat_recent_yms = sorted_window_yms[-recent_count:]
    cat_prior_anchor = cat_recent_yms[0] if cat_recent_yms else ""

    cat_list = []
    for item in cat_agg.values():
        item["baseline_usd"] = round(item["baseline_usd"], 2)
        item["one_off_usd"] = round(item["one_off_usd"], 2)
        item["total_usd"] = round(item["total_usd"], 2)
        item["share_pct"] = round((item["total_usd"] / total_spend_usd * 100.0), 1) if total_spend_usd > 0 else 0.0
        base_3m, rec_pace, d_pct = _compute_drift(item["category_id"], cat_recent_yms, cat_prior_anchor)
        item["baseline_3m_avg_usd"] = base_3m
        item["recent_pace_usd"] = rec_pace
        item["delta_pct"] = d_pct
        cat_list.append(item)
    cat_list.sort(key=lambda x: x["total_usd"], reverse=True)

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
    raw_duplicate_candidates = _detect_duplicate_candidates(all_transactions)

    # Stage-2 cached Gemini Helium screening gate
    reviews_map = duplicate_reviews or {}
    visible_duplicates: list[dict[str, Any]] = []
    unreviewed_duplicates: list[dict[str, Any]] = []
    for cand in raw_duplicate_candidates:
        rev = reviews_map.get(cand["pair_key"])
        if rev and str(rev.get("verdict") or "").lower() == "dismissed":
            continue
        if rev and str(rev.get("content_hash") or "") == cand["content_hash"]:
            verdict = str(rev.get("verdict") or "").lower()
            confidence = str(rev.get("confidence") or "").lower()
            if verdict == "likely_duplicate" and confidence in {"high", "medium"}:
                visible_duplicates.append(
                    {
                        **cand,
                        "ai_reviewed": True,
                        "ai_confidence": confidence,
                        "ai_reason": str(rev.get("reason") or "").strip(),
                        "ai_model": str(rev.get("model") or "").strip(),
                    }
                )
            continue
        # No matching cached review yet
        if require_ai_review:
            unreviewed_duplicates.append(cand)
        else:
            visible_duplicates.append({**cand, "ai_reviewed": False})

    anchor_date = _parse_iso(max(all_dates)) if all_dates else ref_today
    if anchor_date is None:
        anchor_date = ref_today
    recurring_summary = _detect_recurring_charges(
        all_transactions=all_transactions,
        cat_by_id=cat_by_id,
        scope=scope,
        anchor=anchor_date,
    )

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
        "recurring": recurring_summary,
        "triage": {
            "opaque_threshold_usd": opaque_thresh,
            "uncategorized_total_count": global_uncategorized,
            "opaque_pending_count": global_opaque_pending,
            "duplicate_count": len(visible_duplicates),
            "duplicates_pending_review": len(unreviewed_duplicates) if require_ai_review else 0,
            "duplicates_scanning": False,
            "total_count": len(triage_items) + len(visible_duplicates),
            "items": triage_items[:500],
            "duplicates": visible_duplicates[:100],
        },
        "unreviewed_duplicate_candidates": unreviewed_duplicates if require_ai_review else [],
        "available_years": available_years,
        "available_months": available_months,
    }
