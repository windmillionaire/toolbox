from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import logging
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.db import normalize_ein, normalize_org_key

_logger = logging.getLogger("giving_planner.parsers")
_CUSTOM_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": None}


def _load_custom_parsers() -> dict[str, Any]:
    """Load optional gitignored local DAF/giving parsers from data/custom_parsers.py (mtime-cached)."""
    env_override = os.environ.get("GIVING_CUSTOM_PARSERS_FILE", "").strip()
    path = (
        Path(env_override).expanduser()
        if env_override
        else Path(__file__).resolve().parents[1] / "data" / "custom_parsers.py"
    )
    if not path.is_file():
        _CUSTOM_CACHE.update({"path": str(path), "mtime": None, "data": {}})
        return {}
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    if _CUSTOM_CACHE["path"] == str(path) and _CUSTOM_CACHE["mtime"] == mtime and _CUSTOM_CACHE["data"] is not None:
        return _CUSTOM_CACHE["data"]
    data: dict[str, Any] = {}
    try:
        spec = importlib.util.spec_from_file_location("giving_custom_parsers", path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            raw_dialects = getattr(mod, "CUSTOM_GIVING_DIALECTS", ()) or getattr(mod, "CUSTOM_CSV_DIALECTS", ()) or ()
            data["dialects"] = [
                d
                for d in raw_dialects
                if isinstance(d, dict) and callable(d.get("match")) and callable(d.get("parse_row"))
            ]
    except Exception as exc:
        _logger.warning("Failed to load custom parsers from %s: %s", path, exc)
        data = {}
    _CUSTOM_CACHE.update({"path": str(path), "mtime": mtime, "data": data})
    return data


# ── PII Scrubbing ────────────────────────────────────────────────────────────

_RE_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_RE_ROUTING = re.compile(r"(?i)\b(routing|aba)\s*(?:number|no\.?|#)?\s*[:#]?\s*\d{9}\b")
_RE_LONG_DIGITS = re.compile(r"(?<![\d.$%-])(?<!\d,)\b\d{7,18}\b(?![\d.%])(?!,\d)")
_RE_PHONE = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def scrub_text(text: str) -> str:
    """Scrub SSNs, phones, emails, routing numbers, and long numeric account/trace IDs."""
    s = str(text or "")
    s = _RE_SSN.sub("[REDACTED-SSN]", s)
    s = _RE_ROUTING.sub(r"\1: [REDACTED]", s)
    s = _RE_PHONE.sub("[REDACTED-PHONE]", s)
    s = _RE_EMAIL.sub("[REDACTED-EMAIL]", s)

    def _mask_digits(m: re.Match[str]) -> str:
        val = m.group(0)
        if len(val) == 8 and val[:2] in {"19", "20"} and 1 <= int(val[4:6]) <= 12 and 1 <= int(val[6:8]) <= 31:
            return val
        return f"****{val[-4:]}"

    return _RE_LONG_DIGITS.sub(_mask_digits, s).strip()


# ── Date & Number Parsing ────────────────────────────────────────────────────

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%m-%d-%Y",
    "%b %d, %Y",
    "%d-%b-%Y",
)

_SENTINEL_DATES = frozenset({"2001-01-01", "1970-01-01", "1900-01-01"})


def parse_date(raw: str | None) -> str | None:
    s = str(raw or "").strip()
    if not s:
        return None
    if " as of " in s.lower():
        s = re.split(r"\s+as\s+of\s+", s, flags=re.IGNORECASE)[0].strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    m2 = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m2:
        mo, dy, yr = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        if yr < 100:
            yr += 2000
        try:
            return date(yr, mo, dy).isoformat()
        except ValueError:
            return None
    return None


def parse_money(raw: str | None) -> float | None:
    s = str(raw or "").strip()
    if not s or s in {"-", "--", "N/A", "n/a"}:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    s = s.replace("$", "").replace(",", "").replace(" ", "")
    if s.startswith("+"):
        s = s[1:]
    elif s.startswith("-"):
        neg = not neg
        s = s[1:]
    try:
        val = float(s)
        return round(-val if neg else val, 2)
    except ValueError:
        return None


def parse_float(raw: str | None) -> float | None:
    s = str(raw or "").strip().replace(",", "")
    if not s or s in {"-", "--", "N/A", "n/a"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _norm_header(h: str | None) -> str:
    return re.sub(r"\s+", " ", str(h or "").lstrip("\ufeff").strip().lower())


def _extract_as_of_date(all_rows: list[list[str]]) -> str | None:
    """Extract an 'as of <date>' timestamp from Schwab preamble or footer lines."""
    candidates = all_rows[:5] + all_rows[-5:]
    for row in candidates:
        joined = " ".join(str(c or "").strip() for c in row if str(c or "").strip())
        if not joined:
            continue
        low = joined.lower()
        if "as of" not in low:
            continue
        after = re.split(r"as\s+of", joined, maxsplit=1, flags=re.IGNORECASE)[1]
        dt = parse_date(after)
        if dt:
            return dt
    return None


def _norm_grant_status(raw: str) -> str:
    low = str(raw or "").strip().lower()
    if not low:
        return "approved"
    if "cancel" in low or "void" in low or "reject" in low or "declin" in low:
        return "cancelled"
    if "paid" in low or "sent" in low or "complete" in low or "disburs" in low or "clear" in low:
        return "paid"
    if "pend" in low or "sched" in low or "review" in low or "process" in low:
        return "pending"
    return "approved"


def _norm_asset_kind(asset_type: str, symbol: str, desc: str) -> str:
    low = f"{asset_type} {desc}".lower()
    if "cash" in low or "money market" in low or "check" in low or "ach" in low or "wire" in low:
        return "cash"
    if "etf" in low or "mutual" in low or "index" in low or "fund" in low:
        return "etf_fund"
    if symbol or "securit" in low or "stock" in low or "equity" in low or "share" in low:
        return "stock"
    return "other"


def _first_present(rec: dict[str, str], keys: tuple[str, ...]) -> str:
    for k in keys:
        val = rec.get(k, "")
        if val:
            return val
    return ""


# ── Header / Dialect Detection ───────────────────────────────────────────────

def _find_header_index(rows: list[list[str]]) -> tuple[int, str, dict[str, Any] | None]:
    """Scan first 15 rows to locate header row and identify Schwab DAF / giving CSV dialect."""
    custom_dialects = _load_custom_parsers().get("dialects", ())
    for idx, row in enumerate(rows[:15]):
        cols = {_norm_header(c) for c in row if str(c or "").strip()}
        if len(cols) < 2:
            continue

        for dialect in custom_dialects:
            try:
                if dialect["match"](cols):
                    return idx, f"custom:{dialect.get('name', 'custom')}", dialect
            except Exception:
                continue

        # 1. Schwab Charitable / DAFgiving360 Grant History
        # Exact export: Requested Date,Status,Charity Name,Amount,Submitted By
        # Variants: Date Recommended / Paid Date / Grantee / Organization Name / EIN / Designation
        has_grant_org = bool(
            cols
            & {
                "charity name",
                "charity",
                "grantee",
                "grantee name",
                "grantee organization",
                "grantee organization name",
                "organization",
                "organization name",
                "recipient",
                "recipient name",
            }
        )
        has_grant_date = bool(
            cols
            & {
                "requested date",
                "date recommended",
                "grant date",
                "paid date",
                "date paid",
                "recommendation date",
                "date",
            }
        )
        has_grant_amt = bool(cols & {"amount", "grant amount", "total amount"})
        if has_grant_org and has_grant_date and has_grant_amt and "fair market value" not in cols:
            return idx, "schwab_daf_grants", None

        # 2. Schwab Charitable / DAFgiving360 Contribution History
        # Exact export: Requested Date,Status,Asset Source,Quantity,Symbol,Asset Description,Asset Type,Fair Market Value,Attributed to
        if (
            "fair market value" in cols
            or (
                bool(cols & {"contribution date", "date received", "requested date", "date"})
                and bool(cols & {"asset source", "contribution type", "asset description", "asset type"})
                and bool(cols & {"fair market value", "amount", "value", "contribution amount"})
            )
        ):
            return idx, "schwab_daf_contributions", None

        # 3. Schwab DAF Positions Snapshot
        # Exact export: Symbol,Description,Mkt Val (Market Value),Price,Qty (Quantity),Day Chng % ...,Asset Type
        has_pos_sym = bool(cols & {"symbol", "pool", "investment pool"})
        has_pos_val = bool(cols & {"mkt val (market value)", "market value", "current value", "total value"})
        if has_pos_sym and has_pos_val:
            return idx, "schwab_daf_positions", None

        # 4. Schwab Brokerage Transactions CSV (outgoing charitable share transfers)
        if {"date", "action", "description"}.issubset(cols) and (
            "symbol" in cols or "fees & comm" in cols or "quantity" in cols
        ):
            return idx, "schwab_brokerage_daf_transfers", None

        # 5. Combined DAF Activity CSV (grants + contributions + investment activity)
        if (
            bool(cols & {"activity", "activity type", "transaction type", "type"})
            and bool(cols & {"date", "transaction date", "activity date", "requested date"})
            and bool(cols & {"amount", "value", "fair market value"})
        ):
            return idx, "schwab_daf_activity", None

        # 6. Generic giving CSV fallback
        if (
            bool(cols & {"date", "grant date", "donation date", "requested date", "contrib date"})
            and bool(cols & {"amount", "amount_usd", "value", "fmv", "fair market value"})
            and bool(cols & {"organization", "charity", "grantee", "recipient", "payee", "description", "name"})
        ):
            return idx, "generic_giving_csv", None

    return -1, "", None


_CHARITABLE_BROKERAGE_RE = re.compile(
    r"(?i)\b(charit|daf|dafgiving|donor\s*advised|schwab\s*charit|fidelity\s*charit|vanguard\s*charit|gift|donat)\b"
)
_BROKERAGE_TRANSFER_ACTIONS = frozenset(
    {
        "journaled shares",
        "security transfer",
        "journal",
        "deliver shares",
        "charitable contribution",
        "gift",
    }
)


def parse_giving_csv(
    csv_text: str,
    *,
    filename: str = "",
    column_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Parse Schwab Charitable / DAFgiving360 Grants, Contributions, Positions, Combined Activity,
    Schwab Brokerage charitable transfers, or Generic Giving CSV 100% locally.

    Handles:
    - Trailing footer lines (e.g. 'Grant History for account ... as of 12/24/2026 ...')
    - Schwab's trailing comma on Positions exports
    - Schwab's '01/01/2001' placeholder Requested Date on journaled security contributions
    - Occurrence-indexed SHA-256 fingerprints for idempotent re-imports
    - Automatic PII scrubbing (strips Submitted By / Attributed to / account numbers)
    """
    clean_text = csv_text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(clean_text))
    all_rows = [r for r in reader if any(str(cell or "").strip() for cell in r)]
    if not all_rows:
        raise ValueError("CSV file is empty.")

    as_of_date = _extract_as_of_date(all_rows)
    hdr_idx, fmt, custom_dialect = _find_header_index(all_rows)

    if column_map and hdr_idx < 0:
        # Allow explicit user column mapping on any header row
        hdr_idx = 0
        fmt = "mapped_csv"
    elif hdr_idx < 0:
        # Return unrecognized structure so UI can offer column mapping
        first_headers = [str(c or "").strip() for c in all_rows[0] if str(c or "").strip()]
        return {
            "detected_format": "unrecognized",
            "needs_mapping": True,
            "headers": first_headers,
            "as_of_date": as_of_date or "",
            "rows_total": max(0, len(all_rows) - 1),
            "rows_skipped": 0,
            "grants": [],
            "contributions": [],
            "checkpoint": None,
            "warnings": [
                "Could not auto-detect CSV dialect. Map columns below or add a custom parser in data/custom_parsers.py."
            ],
        }

    raw_headers = [str(h or "").strip() for h in all_rows[hdr_idx]]
    headers = [_norm_header(h) for h in raw_headers]
    data_rows = all_rows[hdr_idx + 1 :]

    grants_raw: list[dict[str, Any]] = []
    contribs_raw: list[dict[str, Any]] = []
    checkpoint: dict[str, Any] | None = None
    warnings: list[str] = []
    rows_skipped = 0
    estimated_date_count = 0

    # Special case: Schwab DAF Positions CSV
    if fmt == "schwab_daf_positions":
        holdings: list[dict[str, Any]] = []
        total_val: float | None = None
        for row in data_rows:
            rec = {headers[i]: (row[i].strip() if i < len(row) else "") for i in range(len(headers)) if headers[i]}
            sym = _first_present(rec, ("symbol", "pool", "investment pool"))
            desc = _first_present(rec, ("description", "pool name", "investment"))
            val = parse_money(_first_present(rec, ("mkt val (market value)", "market value", "current value", "total value")))
            if not sym and not desc:
                rows_skipped += 1
                continue
            low_sym = sym.lower()
            if "positions total" in low_sym or "account total" in low_sym or low_sym == "total":
                if val is not None:
                    total_val = round(val, 2)
                continue
            if val is None:
                rows_skipped += 1
                continue
            price = parse_money(rec.get("price"))
            qty = parse_float(_first_present(rec, ("qty (quantity)", "quantity", "shares")))
            atype = _first_present(rec, ("asset type", "type"))
            is_cash = "cash" in low_sym or "cash" in atype.lower()
            holdings.append(
                {
                    "symbol": "CASH" if is_cash else sym.upper()[:24],
                    "description": scrub_text(desc or sym)[:160],
                    "market_value_usd": round(val, 2),
                    "price_usd": price,
                    "quantity": qty,
                    "asset_type": atype[:60] or ("Cash" if is_cash else "Fund"),
                }
            )
        if total_val is None and holdings:
            total_val = round(sum(float(h["market_value_usd"]) for h in holdings), 2)
        if total_val is not None:
            ckpt_date = as_of_date or date.today().isoformat()
            checkpoint = {
                "as_of_date": ckpt_date,
                "balance_usd": total_val,
                "source": "csv",
                "holdings": holdings,
                "notes": f"Imported from {Path(filename).name if filename else 'Schwab DAF Positions CSV'}",
            }
        else:
            warnings.append("No valid balance total found in Positions CSV.")
        return {
            "detected_format": fmt,
            "needs_mapping": False,
            "headers": [h for h in raw_headers if h],
            "as_of_date": as_of_date or "",
            "rows_total": len(data_rows),
            "rows_skipped": rows_skipped,
            "grants": [],
            "contributions": [],
            "checkpoint": checkpoint,
            "warnings": warnings,
        }

    # Row-oriented dialects
    cmap = {k: _norm_header(v) for k, v in (column_map or {}).items() if v}

    for row in data_rows:
        rec = {headers[i]: (row[i].strip() if i < len(row) else "") for i in range(len(headers)) if headers[i]}
        if not any(rec.values()):
            continue

        # Skip trailing Schwab footer rows ("Grant History for account ...", "Contribution History for account ...")
        first_cell = next((v for v in row if str(v or "").strip()), "").strip()
        if re.match(r"(?i)^(grant|contribution|transaction|activity)\s+history\s+for\s+account", first_cell):
            rows_skipped += 1
            continue

        if custom_dialect is not None:
            parsed = custom_dialect["parse_row"](rec)
            if not parsed:
                rows_skipped += 1
                continue
            kind = str(parsed.get("kind") or "grant").lower()
            if kind == "contribution":
                contribs_raw.append(parsed)
            else:
                grants_raw.append(parsed)
            continue

        if fmt == "mapped_csv" and cmap:
            entry_kind = str((column_map or {}).get("entry_kind") or "grant").lower()
            dt = parse_date(rec.get(cmap.get("date", ""), ""))
            amt = parse_money(rec.get(cmap.get("amount", ""), ""))
            if not dt or amt is None or amt == 0:
                rows_skipped += 1
                continue
            if entry_kind == "contribution":
                contribs_raw.append(
                    {
                        "contrib_date": dt,
                        "raw_date": dt,
                        "date_estimated": False,
                        "asset_kind": _norm_asset_kind(
                            rec.get(cmap.get("asset_type", ""), ""),
                            rec.get(cmap.get("symbol", ""), ""),
                            rec.get(cmap.get("description", ""), ""),
                        ),
                        "asset_source": rec.get(cmap.get("asset_source", ""), ""),
                        "symbol": rec.get(cmap.get("symbol", ""), "").upper()[:20],
                        "asset_description": scrub_text(rec.get(cmap.get("description", ""), ""))[:160],
                        "shares": parse_float(rec.get(cmap.get("shares", ""), "")),
                        "fmv_usd": round(abs(amt), 2),
                        "cost_basis_usd": parse_money(rec.get(cmap.get("cost_basis", ""), "")),
                        "status": rec.get(cmap.get("status", ""), "complete").lower() or "complete",
                        "external_ref": "",
                        "memo": scrub_text(rec.get(cmap.get("memo", ""), ""))[:300],
                    }
                )
            else:
                org_name = rec.get(cmap.get("organization", ""), "")
                if not org_name:
                    rows_skipped += 1
                    continue
                grants_raw.append(
                    {
                        "grant_date": dt,
                        "paid_date": "",
                        "org_name": " ".join(org_name.split())[:160],
                        "ein": normalize_ein(rec.get(cmap.get("ein", ""), "")),
                        "amount_usd": round(abs(amt), 2),
                        "channel": "daf",
                        "status": _norm_grant_status(rec.get(cmap.get("status", ""), "")),
                        "designation": scrub_text(rec.get(cmap.get("designation", ""), ""))[:300],
                        "external_ref": "",
                        "memo": scrub_text(rec.get(cmap.get("memo", ""), ""))[:300],
                    }
                )
            continue

        if fmt == "schwab_daf_grants":
            gdate = parse_date(
                _first_present(
                    rec,
                    (
                        "requested date",
                        "date recommended",
                        "grant date",
                        "recommendation date",
                        "paid date",
                        "date paid",
                        "date",
                    ),
                )
            )
            paid_dt = parse_date(_first_present(rec, ("paid date", "date paid"))) or ""
            org_name = _first_present(
                rec,
                (
                    "charity name",
                    "charity",
                    "grantee organization name",
                    "grantee organization",
                    "grantee name",
                    "grantee",
                    "organization name",
                    "organization",
                    "recipient name",
                    "recipient",
                ),
            )
            amt = parse_money(_first_present(rec, ("amount", "grant amount", "total amount")))
            status = _norm_grant_status(rec.get("status", ""))
            if not gdate or not org_name or amt is None or amt == 0:
                rows_skipped += 1
                continue
            if status == "cancelled":
                rows_skipped += 1
                continue
            grants_raw.append(
                {
                    "grant_date": gdate,
                    "paid_date": paid_dt,
                    "org_name": " ".join(org_name.split())[:160],
                    "ein": normalize_ein(_first_present(rec, ("ein", "tax id", "grantee tax id", "charity ein"))),
                    "amount_usd": round(abs(amt), 2),
                    "channel": "daf",
                    "status": status,
                    "designation": scrub_text(
                        _first_present(rec, ("designation", "purpose", "grant purpose", "special instructions"))
                    )[:300],
                    "external_ref": _first_present(rec, ("grant id", "reference id", "reference number", "confirmation #"))[:80],
                    "memo": "",
                }
            )
            continue

        if fmt == "schwab_daf_contributions":
            raw_dt_str = _first_present(rec, ("requested date", "contribution date", "date received", "date"))
            parsed_dt = parse_date(raw_dt_str)
            fmv = parse_money(_first_present(rec, ("fair market value", "amount", "value", "contribution amount")))
            if fmv is None or fmv == 0:
                rows_skipped += 1
                continue
            status = (rec.get("status", "") or "complete").strip().lower()
            if "cancel" in status or "void" in status or "reject" in status:
                rows_skipped += 1
                continue

            # Handle Schwab's infamous 01/01/2001 sentinel date for journaled stock contributions
            date_estimated = False
            fallback_dt = as_of_date or date.today().isoformat()
            if not parsed_dt or parsed_dt in _SENTINEL_DATES:
                date_estimated = True
                estimated_date_count += 1
                contrib_dt = fallback_dt
                raw_date_val = parsed_dt or "2001-01-01"
            else:
                contrib_dt = parsed_dt
                raw_date_val = parsed_dt

            symbol = _first_present(rec, ("symbol", "ticker")).upper()[:20]
            asset_desc = scrub_text(_first_present(rec, ("asset description", "description", "security", "asset name")))[:160]
            asset_type = _first_present(rec, ("asset type", "contribution type"))
            asset_source = _first_present(rec, ("asset source", "source"))[:60]
            shares = parse_float(_first_present(rec, ("quantity", "shares")))
            cost_basis = parse_money(_first_present(rec, ("cost basis", "basis")))

            contribs_raw.append(
                {
                    "contrib_date": contrib_dt,
                    "raw_date": raw_date_val,
                    "date_estimated": date_estimated,
                    "asset_kind": _norm_asset_kind(asset_type, symbol, asset_desc),
                    "asset_source": asset_source,
                    "symbol": symbol,
                    "asset_description": asset_desc,
                    "shares": shares,
                    "fmv_usd": round(abs(fmv), 2),
                    "cost_basis_usd": abs(cost_basis) if cost_basis is not None else None,
                    "status": status[:40] or "complete",
                    "external_ref": _first_present(rec, ("contribution id", "reference id"))[:80],
                    "memo": "",
                }
            )
            continue

        if fmt == "schwab_brokerage_daf_transfers":
            action = rec.get("action", "")
            desc = rec.get("description", "")
            sym = rec.get("symbol", "").upper()[:20]
            qty = parse_float(rec.get("quantity"))
            amt = parse_money(rec.get("amount"))
            raw_price = (rec.get("price") or "").replace("$", "").strip()
            price = parse_float(raw_price)
            tx_dt = parse_date(rec.get("date"))
            if not tx_dt:
                rows_skipped += 1
                continue
            action_low = action.strip().lower()
            is_charitable = bool(_CHARITABLE_BROKERAGE_RE.search(f"{action} {desc}"))
            is_outgoing_shares = action_low in _BROKERAGE_TRANSFER_ACTIONS and qty is not None and qty < 0 and bool(sym)
            if not (is_charitable or is_outgoing_shares):
                rows_skipped += 1
                continue
            shares_abs = abs(qty) if qty is not None else None
            fmv_est = abs(amt) if (amt is not None and amt != 0) else (
                round(shares_abs * abs(price), 2) if (shares_abs and price) else None
            )
            if fmv_est is None or fmv_est <= 0:
                # Still allow date-backfill-only brokerage transfers when shares & symbol are known
                if shares_abs and sym:
                    fmv_est = 0.0
                else:
                    rows_skipped += 1
                    continue
            contribs_raw.append(
                {
                    "contrib_date": tx_dt,
                    "raw_date": tx_dt,
                    "date_estimated": False,
                    "asset_kind": "stock" if sym else "cash",
                    "asset_source": action[:60] or "Brokerage Transfer",
                    "symbol": sym,
                    "asset_description": scrub_text(desc)[:160],
                    "shares": shares_abs,
                    "fmv_usd": round(fmv_est, 2),
                    "cost_basis_usd": None,
                    "status": "complete",
                    "external_ref": "",
                    "memo": "Imported from Schwab Brokerage transfer history",
                    "backfill_only": fmv_est == 0.0,
                }
            )
            continue

        if fmt == "schwab_daf_activity":
            atype = _first_present(rec, ("activity type", "transaction type", "activity", "type")).lower()
            dt = parse_date(_first_present(rec, ("date", "transaction date", "activity date", "requested date")))
            amt = parse_money(_first_present(rec, ("amount", "value", "fair market value")))
            desc = _first_present(rec, ("description", "charity name", "organization", "grantee", "details"))
            if not dt or amt is None or amt == 0:
                rows_skipped += 1
                continue
            if "grant" in atype:
                grants_raw.append(
                    {
                        "grant_date": dt,
                        "paid_date": dt,
                        "org_name": " ".join(desc.split())[:160] or "Unknown Charity",
                        "ein": normalize_ein(rec.get("ein", "")),
                        "amount_usd": round(abs(amt), 2),
                        "channel": "daf",
                        "status": _norm_grant_status(rec.get("status", "paid")),
                        "designation": scrub_text(rec.get("designation", "") or rec.get("purpose", ""))[:300],
                        "external_ref": "",
                        "memo": "",
                    }
                )
            elif "contrib" in atype or "gift" in atype or "deposit" in atype:
                sym = rec.get("symbol", "").upper()[:20]
                contribs_raw.append(
                    {
                        "contrib_date": dt,
                        "raw_date": dt,
                        "date_estimated": dt in _SENTINEL_DATES,
                        "asset_kind": _norm_asset_kind(atype, sym, desc),
                        "asset_source": atype[:60],
                        "symbol": sym,
                        "asset_description": scrub_text(desc)[:160],
                        "shares": parse_float(rec.get("quantity") or rec.get("shares")),
                        "fmv_usd": round(abs(amt), 2),
                        "cost_basis_usd": parse_money(rec.get("cost basis")),
                        "status": "complete",
                        "external_ref": "",
                        "memo": "",
                    }
                )
            else:
                rows_skipped += 1
            continue

        # Generic giving CSV fallback
        gdate = parse_date(_first_present(rec, ("date", "grant date", "donation date", "requested date", "contrib date")))
        amt = parse_money(_first_present(rec, ("amount", "amount_usd", "value", "fmv", "fair market value")))
        org_name = _first_present(rec, ("organization", "charity", "grantee", "recipient", "payee", "description", "name"))
        if not gdate or amt is None or amt == 0 or not org_name:
            rows_skipped += 1
            continue
        ch_raw = rec.get("channel", "").lower()
        channel = "direct" if "direct" in ch_raw or "card" in ch_raw else ("employer_match" if "match" in ch_raw else "daf")
        grants_raw.append(
            {
                "grant_date": gdate,
                "paid_date": "",
                "org_name": " ".join(org_name.split())[:160],
                "ein": normalize_ein(_first_present(rec, ("ein", "tax id"))),
                "amount_usd": round(abs(amt), 2),
                "channel": channel,
                "status": _norm_grant_status(rec.get("status", "approved")),
                "designation": scrub_text(_first_present(rec, ("designation", "purpose", "memo", "notes")))[:300],
                "external_ref": "",
                "memo": "",
            }
        )

    # Occurrence-indexed deterministic dedup fingerprints for grants
    grants_raw.sort(key=lambda g: (g["grant_date"], g["amount_usd"], normalize_org_key(g["org_name"]), g.get("external_ref", "")))
    g_occ: dict[tuple[str, float, str, str], int] = {}
    for g in grants_raw:
        ckey = normalize_org_key(g["org_name"])
        k = (g["grant_date"], g["amount_usd"], ckey, g.get("external_ref", ""))
        occ = g_occ.get(k, 0)
        g_occ[k] = occ + 1
        fp_src = f"grant|{g['grant_date']}|{g['amount_usd']:.2f}|{ckey}|{g.get('external_ref', '')}|{occ}"
        g["fingerprint"] = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:32]
        g["canonical_key"] = ckey

    # Occurrence-indexed deterministic dedup fingerprints for contributions
    # Uses raw_date so editing an estimated '01/01/2001' date later does NOT cause duplicates on re-import!
    contribs_raw.sort(
        key=lambda c: (
            c.get("raw_date", c["contrib_date"]),
            c.get("symbol", ""),
            float(c.get("shares") or 0.0),
            c["fmv_usd"],
            c.get("external_ref", ""),
        )
    )
    c_occ: dict[tuple[str, str, float, float, str], int] = {}
    for c in contribs_raw:
        k = (
            c.get("raw_date", c["contrib_date"]),
            c.get("symbol", ""),
            round(float(c.get("shares") or 0.0), 4),
            c["fmv_usd"],
            c.get("external_ref", ""),
        )
        occ = c_occ.get(k, 0)
        c_occ[k] = occ + 1
        fp_src = f"contrib|{k[0]}|{k[1]}|{k[2]:.4f}|{k[3]:.2f}|{k[4]}|{occ}"
        c["fingerprint"] = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:32]

    if estimated_date_count > 0:
        warnings.append(
            f"Schwab exported placeholder date 01/01/2001 on {estimated_date_count} contribution(s). "
            f"Assigned export date ({as_of_date or date.today().isoformat()}) with an 'Estimated Date' flag so YTD totals work immediately — "
            "you can edit dates inline or drop a Schwab Brokerage transfer CSV to backfill exact dates automatically."
        )

    return {
        "detected_format": fmt,
        "needs_mapping": False,
        "headers": [h for h in raw_headers if h],
        "as_of_date": as_of_date or "",
        "rows_total": len(data_rows),
        "rows_skipped": rows_skipped,
        "estimated_date_count": estimated_date_count,
        "grants": grants_raw,
        "contributions": contribs_raw,
        "checkpoint": checkpoint,
        "warnings": warnings,
    }
