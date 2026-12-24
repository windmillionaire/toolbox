from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)
_CUSTOM_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": None}


def _load_custom_parsers() -> dict[str, Any]:
    """Load optional gitignored local bank parsers from data/custom_parsers.py (mtime-cached)."""
    env_override = os.environ.get("SPENDING_CUSTOM_PARSERS_FILE", "").strip()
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
        spec = importlib.util.spec_from_file_location("spending_custom_parsers", path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            raw_dialects = getattr(mod, "CUSTOM_CSV_DIALECTS", ()) or ()
            data["dialects"] = [
                d for d in raw_dialects if isinstance(d, dict) and callable(d.get("match")) and callable(d.get("parse_row"))
            ]
            raw_xfers = getattr(mod, "CUSTOM_TRANSFER_PATTERNS", ()) or ()
            data["transfers"] = [
                p if isinstance(p, re.Pattern) else re.compile(str(p), re.IGNORECASE) for p in raw_xfers
            ]
            raw_prefixes = getattr(mod, "CUSTOM_NOISE_PREFIXES", ()) or ()
            data["prefixes"] = [
                p if isinstance(p, re.Pattern) else re.compile(str(p), re.IGNORECASE) for p in raw_prefixes
            ]
            raw_hints = getattr(mod, "CUSTOM_MERCHANT_HINTS", {}) or {}
            hints: dict[str, list[tuple[re.Pattern[str], str]]] = {"personal": [], "llc": []}
            if isinstance(raw_hints, dict):
                for scope in ("personal", "llc"):
                    for pat, slug in raw_hints.get(scope, ()) or ():
                        rx = pat if isinstance(pat, re.Pattern) else re.compile(str(pat), re.IGNORECASE)
                        hints[scope].append((rx, str(slug)))
            data["hints"] = hints
    except Exception as exc:
        _logger.warning("Failed to load custom parsers from %s: %s", path, exc)
        data = {}
    _CUSTOM_CACHE.update({"path": str(path), "mtime": mtime, "data": data})
    return data

# ── PII Scrubbing (before anything ever touches AI) ───────────────────────────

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


# ── Merchant Normalization ────────────────────────────────────────────────────

_NOISE_PREFIXES = (
    r"^ORIG CO NAME:\s*",
    r"^POS\s+DEBIT\s+",
    r"^DEBIT\s+CARD\s+PURCHASE\s+",
    r"^RECURRING\s+CARD\s+PURCHASE\s+\d{1,2}/\d{1,2}\s+",
    r"^CARD\s+PURCHASE\s+\d{1,2}/\d{1,2}\s+",
    r"^PURCHASE\s+AUTHORIZED\s+ON\s+\d{1,2}/\d{1,2}\s+",
    r"^CHECKCARD\s+\d{4}\s+",
    r"^ACH\s+(?:DEBIT|CREDIT)\s+",
    r"^(?:SQ|TST|SP|PP|PAYPAL|IN|FSP)\s*\*\s*",
)
_NOISE_PREFIX_RES = [re.compile(p, re.IGNORECASE) for p in _NOISE_PREFIXES]
_ORIG_CO_RE = re.compile(r"ORIG CO NAME:\s*([^:]+?)(?:\s+ORIG ID:|\s+DESC DATE:|\s+CO ENTRY DESCR:|$)", re.IGNORECASE)
_WEB_ID_RE = re.compile(r"\s+(?:PPD|WEB|CCD|TEL)\s+ID:\s*\S+.*$", re.IGNORECASE)
_REF_SUFFIX_RE = re.compile(r"\*(?=[A-Z0-9]*\d)[A-Z0-9]{4,}.*$", re.IGNORECASE)
_TRAIL_NUM_RE = re.compile(r"\s+#?\d{3,}.*$")
_TRAIL_STATE_RE = re.compile(r"\s+[A-Z]{2}\s+\d{2}/\d{2}$")
_TRAIL_DATE_RE = re.compile(r"\s+\d{2}/\d{2}(?:/\d{2,4})?$")
_CARD_NUM_RE = re.compile(r"\s+CARD\s+\d{4}.*$", re.IGNORECASE)
_TRAIL_CONF_RE = re.compile(
    r"\s+(?:(?:JPM|CONF|REF|TRACE|TXN|TRN|AUTH|SEQ)[#:\s-]*[A-Z0-9]{4,}|(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{6,}).*$",
    re.IGNORECASE,
)
_ZELLE_PAYEE_RE = re.compile(
    r"(?i)^(?:zelle|quickpay(?:\s+with\s+zelle)?)\s+(?:payment|transfer|instant\s+payment)?\s*(?:to|from)\s+(.+)$"
)
_CHECK_DESC_RE = re.compile(r"(?i)^\s*(?:check(?:\s+paid)?|paper\s+check|chk)\s*#?\s*(\d{1,8})\b")

_GENERIC_RULE_PATTERNS = frozenset(
    {
        "CHECK",
        "CHECK PAID",
        "CHECK WITHDRAWAL",
        "PAPER CHECK",
        "CHK",
        "ELECTRONIC",
        "ELECTRONIC WITHDRAWAL",
        "ELECTRONIC DEPOSIT",
        "ELECTRONIC PAYMENT",
        "ELECTRONIC TRANSFER",
        "ACH",
        "ACH DEBIT",
        "ACH CREDIT",
        "ACH WITHDRAWAL",
        "ACH PAYMENT",
        "DIRECT DEBIT",
        "DIRECT DEPOSIT",
        "ATM",
        "ATM WITHDRAWAL",
        "NON CHASE ATM",
        "CASH",
        "CASH WITHDRAWAL",
        "WIRE",
        "WIRE TRANSFER",
        "OUTGOING WIRE",
        "INCOMING WIRE",
        "DOMESTIC WIRE",
        "INTERNATIONAL WIRE",
        "ZELLE",
        "ZELLE PAYMENT",
        "ZELLE TRANSFER",
        "QUICKPAY",
        "VENMO",
        "VENMO PAYMENT",
        "CASH APP",
        "PAYPAL",
        "PAYMENT",
        "PURCHASE",
        "DEBIT",
        "CREDIT",
        "TRANSFER",
        "WITHDRAWAL",
        "DEPOSIT",
        "FEE",
        "MISC",
        "UNKNOWN",
    }
)


def is_generic_rule_pattern(pattern: str) -> bool:
    """Return True if a merchant rule pattern is a generic payment rail or bare check number."""
    norm = re.sub(r"[^A-Z0-9]+", " ", str(pattern or "").upper()).strip()
    if len(norm) < 2:
        return True
    if norm in _GENERIC_RULE_PATTERNS:
        return True
    if re.fullmatch(r"(?:CHECK(?:\s+PAID)?|PAPER\s+CHECK|CHK)\s*\d*", norm):
        return True
    return False


def normalize_merchant(raw_description: str) -> tuple[str, str]:
    """Return (clean_display_name, canonical_merchant_key) from a raw bank/card description."""
    raw = " ".join(str(raw_description or "").strip().split())
    if not raw:
        return "Unknown", "UNKNOWN"

    # Keep check numbers intact so different paper checks never collapse into one "CHECK PAID" key
    m_chk = _CHECK_DESC_RE.match(raw)
    if m_chk:
        num = m_chk.group(1)
        return f"Check #{num}", f"CHECK {num}"

    # Extract ACH ORIG CO NAME if present (very common in Chase Business/Personal Checking!)
    m_orig = _ORIG_CO_RE.search(raw)
    work = m_orig.group(1).strip() if m_orig else raw

    custom = _load_custom_parsers()
    for rx in custom.get("prefixes", ()):
        work = rx.sub("", work).strip()
    for rx in _NOISE_PREFIX_RES:
        work = rx.sub("", work).strip()

    work = _WEB_ID_RE.sub("", work).strip()
    work = _CARD_NUM_RE.sub("", work).strip()
    work = _REF_SUFFIX_RE.sub("", work).strip()
    work = work.replace("*", " ")
    work = _TRAIL_CONF_RE.sub("", work).strip()
    work = _TRAIL_STATE_RE.sub("", work).strip()
    work = _TRAIL_DATE_RE.sub("", work).strip()
    work = _TRAIL_NUM_RE.sub("", work).strip()
    work = re.sub(r"\s{2,}", " ", work).strip(" -*/#:")

    # Group recurring Zelle/QuickPay payments to the same named person cleanly
    m_zelle = _ZELLE_PAYEE_RE.match(work)
    if m_zelle:
        payee = m_zelle.group(1).strip(" -*/#:")
        if len(payee) >= 2:
            key = re.sub(r"[^A-Z0-9]+", " ", f"ZELLE {payee}".upper()).strip()[:64]
            return f"Zelle: {_smart_title(payee[:64])}", key

    if len(work) < 2:
        work = raw[:60]

    # Canonical uppercase key (alnum + single space)
    key = re.sub(r"[^A-Z0-9]+", " ", work.upper()).strip()
    if not key:
        key = re.sub(r"[^A-Z0-9]+", " ", raw.upper()).strip()[:64] or "UNKNOWN"
    else:
        key = key[:64]

    # Readable title-ish display (preserve acronyms like AWS, IRS, LLC, ATM)
    display = _smart_title(work[:80])
    return display, key


def _smart_title(s: str) -> str:
    if not s:
        return ""
    if s != s.upper():
        return s
    keep_upper = {"AWS", "IRS", "LLC", "ATM", "ACH", "UPS", "USPS", "FEDEX", "NYC", "TX", "CA", "NY", "USA", "HEB", "CVS", "REI", "BMW", "ATT", "T-MOBILE", "API", "GCP", "AI"}
    out = []
    for tok in s.split():
        if tok in keep_upper or (len(tok) <= 3 and tok.isalpha() and tok not in {"THE", "AND", "FOR", "INC", "COM", "NET", "ORG", "MKT", "BAR", "PUB", "GAS", "OIL", "TAX", "FEE"}):
            out.append(tok)
        else:
            out.append(tok.capitalize())
    return " ".join(out)


# ── Date & Money Parsing ──────────────────────────────────────────────────────

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%m-%d-%Y",
    "%Y/%m/%d",
    "%b %d, %Y",
    "%d-%b-%Y",
)


def parse_date(raw: str) -> str | None:
    s = str(raw or "").strip()
    if not s:
        return None
    # Strip Schwab " as of ..." suffixes
    if " as of " in s.lower():
        s = re.split(r"\s+as\s+of\s+", s, flags=re.IGNORECASE)[0].strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    m2 = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m2:
        mo, dy, yr = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        if yr < 100:
            yr += 2000
        try:
            return datetime(yr, mo, dy).date().isoformat()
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


# ── CSV Format Detection & Parsing ────────────────────────────────────────────


def _norm_header(h: str | None) -> str:
    return re.sub(r"\s+", " ", str(h or "").lstrip("\ufeff").strip().lower())


def _find_header_index(rows: list[list[str]]) -> tuple[int, str, dict[str, Any] | None]:
    """Scan first 15 rows to locate header row and identify CSV dialect."""
    custom_dialects = _load_custom_parsers().get("dialects", ())
    for idx, row in enumerate(rows[:15]):
        cols = {_norm_header(c) for c in row if str(c or "").strip()}
        if not cols:
            continue
        # Custom drop-in dialects (e.g. Amex, BofA, Capital One in data/custom_parsers.py)
        for dialect in custom_dialects:
            try:
                if dialect["match"](cols):
                    return idx, f"custom:{dialect.get('name', 'custom')}", dialect
            except Exception:
                continue
        # Chase Credit Card
        if {"transaction date", "post date", "description", "amount"}.issubset(cols):
            return idx, "chase_credit_card", None
        # Chase Checking (Personal or Business)
        if {"details", "posting date", "description", "amount"}.issubset(cols):
            return idx, "chase_checking", None
        if {"posting date", "description", "debit", "credit"}.issubset(cols):
            return idx, "chase_checking", None
        # Schwab Bank Investor Checking
        if {"date", "description", "withdrawal", "deposit"}.issubset(cols):
            return idx, "schwab_checking", None
        # Schwab Brokerage Cash / History
        if {"date", "action", "description", "amount"}.issubset(cols) and ("symbol" in cols or "fees & comm" in cols):
            return idx, "schwab_brokerage_cash", None
        # Generic fallback
        has_date = bool(cols & {"date", "tx date", "transaction date", "posting date", "post date"})
        has_desc = bool(cols & {"description", "merchant", "payee", "name", "memo", "details"})
        has_amt = ("amount" in cols) or ({"debit", "credit"}.issubset(cols)) or ({"withdrawal", "deposit"}.issubset(cols))
        if has_date and has_desc and has_amt:
            return idx, "generic_csv", None
    return -1, "", None


_SCHWAB_INVESTMENT_ACTIONS = {
    "buy",
    "sell",
    "reinvest shares",
    "reinvest dividend",
    "qualified dividend",
    "cash dividend",
    "short term cap gain",
    "long term cap gain",
    "cap gain",
    "stock split",
    "journaled shares",
    "security transfer",
    "bond interest",
    "treasury interest",
    "margin interest",
    "adr mgmt fee",
    "foreign tax paid",
    "misc cash entry",
}


def parse_transactions_csv(
    csv_text: str,
    *,
    account: dict[str, Any],
    categories: list[dict[str, Any]],
    rules: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Parse Chase Checking/Business, Chase CC, Schwab Checking/Brokerage Cash, or Generic CSV 100% locally.
    Assigns occurrence-indexed dedup fingerprints and runs deterministic rules + heuristics.
    """
    clean_text = csv_text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(clean_text))
    all_rows = [r for r in reader if any(str(cell or "").strip() for cell in r)]
    if not all_rows:
        raise ValueError("CSV file is empty.")

    hdr_idx, fmt, custom_dialect = _find_header_index(all_rows)
    if hdr_idx < 0:
        raise ValueError(
            "Could not recognize CSV headers. Expected Chase Checking, Chase Credit Card, Schwab Checking/History, or standard Date/Description/Amount columns."
        )

    headers = [_norm_header(h) for h in all_rows[hdr_idx]]
    data_rows = all_rows[hdr_idx + 1 :]
    raw_items: list[dict[str, Any]] = []
    rows_skipped = 0

    for row in data_rows:
        # Handle Chase's famous trailing comma safely by zipping up to len(headers)
        rec = {headers[i]: (row[i].strip() if i < len(row) else "") for i in range(len(headers)) if headers[i]}

        if custom_dialect is not None:
            parsed_custom = custom_dialect["parse_row"](rec)
            if not parsed_custom:
                rows_skipped += 1
                continue
            tx_date = parsed_custom.get("tx_date")
            posted_date = parsed_custom.get("posted_date") or tx_date
            desc = str(parsed_custom.get("raw_description") or "")
            amt = parsed_custom.get("amount_usd")
            src_cat = str(parsed_custom.get("source_category") or "")
            src_type = str(parsed_custom.get("source_type") or "")
            memo = str(parsed_custom.get("memo") or "")
            check_no = str(parsed_custom.get("check_number") or "")
        elif fmt == "chase_credit_card":
            tx_date = parse_date(rec.get("transaction date", "")) or parse_date(rec.get("post date", ""))
            posted_date = parse_date(rec.get("post date", "")) or tx_date
            desc = rec.get("description", "")
            amt = parse_money(rec.get("amount"))
            src_cat = rec.get("category", "")
            src_type = rec.get("type", "")
            memo = rec.get("memo", "")
            check_no = ""
        elif fmt == "chase_checking":
            posted_date = parse_date(rec.get("posting date", "")) or parse_date(rec.get("date", ""))
            tx_date = posted_date
            desc = rec.get("description", "")
            amt = parse_money(rec.get("amount"))
            if amt is None and ("debit" in rec or "credit" in rec):
                deb = parse_money(rec.get("debit"))
                cred = parse_money(rec.get("credit"))
                if deb is not None and deb != 0:
                    amt = -abs(deb)
                elif cred is not None and cred != 0:
                    amt = abs(cred)
            src_cat = ""
            src_type = rec.get("type", "") or rec.get("details", "")
            memo = ""
            check_no = rec.get("check or slip #", "") or rec.get("check number", "")
        elif fmt == "schwab_checking":
            tx_date = parse_date(rec.get("date", ""))
            posted_date = tx_date
            status = rec.get("status", "").lower()
            if status == "pending":
                rows_skipped += 1
                continue
            desc = rec.get("description", "")
            wd = parse_money(rec.get("withdrawal"))
            dep = parse_money(rec.get("deposit"))
            if wd is not None and wd != 0:
                amt = -abs(wd)
            elif dep is not None and dep != 0:
                amt = abs(dep)
            else:
                amt = parse_money(rec.get("amount"))
            src_cat = ""
            src_type = rec.get("type", "")
            memo = ""
            check_no = rec.get("checknumber", "") or rec.get("check number", "")
        elif fmt == "schwab_brokerage_cash":
            action = rec.get("action", "")
            symbol = rec.get("symbol", "")
            # Skip non-cash investment trades & internal investment dividends
            if action.lower() in _SCHWAB_INVESTMENT_ACTIONS or (symbol and action.lower() not in {"journal", "moneylink transfer", "wire sent", "wire received"}):
                rows_skipped += 1
                continue
            tx_date = parse_date(rec.get("date", ""))
            posted_date = tx_date
            desc = rec.get("description", "") or action
            amt = parse_money(rec.get("amount"))
            src_cat = ""
            src_type = action
            memo = ""
            check_no = ""
        else:
            tx_date = (
                parse_date(rec.get("transaction date", ""))
                or parse_date(rec.get("posting date", ""))
                or parse_date(rec.get("post date", ""))
                or parse_date(rec.get("tx date", ""))
                or parse_date(rec.get("date", ""))
            )
            posted_date = parse_date(rec.get("post date", "")) or parse_date(rec.get("posting date", "")) or tx_date
            desc = rec.get("description") or rec.get("merchant") or rec.get("payee") or rec.get("name") or rec.get("details") or ""
            amt = parse_money(rec.get("amount"))
            if amt is None:
                deb = parse_money(rec.get("debit") or rec.get("withdrawal"))
                cred = parse_money(rec.get("credit") or rec.get("deposit"))
                if deb is not None and deb != 0:
                    amt = -abs(deb)
                elif cred is not None and cred != 0:
                    amt = abs(cred)
            src_cat = rec.get("category", "")
            src_type = rec.get("type", "")
            memo = rec.get("memo", "")
            check_no = rec.get("check number", "") or rec.get("check or slip #", "")

        if not tx_date or amt is None or not desc:
            rows_skipped += 1
            continue

        raw_items.append(
            {
                "tx_date": tx_date,
                "posted_date": posted_date or tx_date,
                "raw_description": " ".join(desc.split())[:300],
                "amount_usd": round(amt, 2),
                "source_category": src_cat[:80],
                "source_type": src_type[:60],
                "memo": memo[:300],
                "check_number": check_no[:32],
            }
        )

    # Occurrence-indexed deduplication fingerprint: handles duplicate identical same-day charges
    # inside one CSV while still deduplicating overlapping exports cleanly.
    occ_counts: dict[tuple[str, float, str, str], int] = {}
    parsed_rows: list[dict[str, Any]] = []
    cat_by_slug = {c["slug"]: c for c in categories}
    cat_by_id = {c["id"]: c for c in categories}

    # Sort deterministically before indexing occurrences so reversed CSV order produces identical fingerprints
    raw_items.sort(key=lambda r: (r["tx_date"], r["amount_usd"], r["raw_description"].upper(), r["check_number"]))

    for item in raw_items:
        norm_desc_fp = re.sub(r"\s+", " ", item["raw_description"].upper()).strip()
        occ_key = (item["tx_date"], item["amount_usd"], norm_desc_fp, item["check_number"])
        occ = occ_counts.get(occ_key, 0)
        occ_counts[occ_key] = occ + 1
        fp_src = f"{account['id']}|{item['tx_date']}|{item['amount_usd']:.2f}|{norm_desc_fp}|{item['check_number']}|{occ}"
        tx_fingerprint = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:32]

        merchant_name, merchant_key = normalize_merchant(item["raw_description"])
        classified = classify_transaction(
            raw_description=item["raw_description"],
            merchant_name=merchant_name,
            merchant_key=merchant_key,
            amount_usd=item["amount_usd"],
            source_category=item["source_category"],
            source_type=item["source_type"],
            check_number=item["check_number"],
            account=account,
            rules=rules,
            cat_by_slug=cat_by_slug,
            cat_by_id=cat_by_id,
        )
        parsed_rows.append(
            {
                **item,
                "tx_fingerprint": tx_fingerprint,
                "merchant_name": classified["merchant_name"],
                "merchant_key": merchant_key,
                "flow_kind": classified["flow_kind"],
                "transfer_subtype": classified["transfer_subtype"],
                "entity_scope": classified["entity_scope"],
                "category_id": classified["category_id"],
                "is_one_off": classified["is_one_off"],
                "is_opaque": classified["is_opaque"],
                "triage_reviewed": classified["triage_reviewed"],
                "categorized_by": classified["categorized_by"],
            }
        )

    return {
        "detected_format": fmt,
        "rows_total": len(data_rows),
        "rows_skipped": rows_skipped,
        "parsed_rows": parsed_rows,
    }


# ── Deterministic Rules + Transfer/Tax/Category Heuristics ───────────────────

_CC_PAYMENT_RE = re.compile(
    r"(?i)\b("
    r"payment\s+thank\s+you|automatic\s+payment\s*-\s*thank|"
    r"chase\s+credit\s+crd|cardmember\s+serv|payment\s+to\s+chase\s+card|"
    r"amex\s+epayment|american\s+express\s+ach|citi\s+card\s+online|"
    r"capital\s+one\s+(?:mobile\s+)?pmt|discover\s+e-?payment|applecard\s+gsbank"
    r")\b"
)

_BROKERAGE_XFER_RE = re.compile(
    r"(?i)\b("
    r"funds\s+transfer\s+(?:from|to)\s+brokerage|"
    r"transfer\s+(?:from|to)\s+brokerage|"
    r"brokerage\s+transfer|"
    r"(?:from|to)\s+brokerage|"
    r"schwab\s+(?:brokerage|one)|fidelity\s+brokerage|vanguard\s+brokerage"
    r")\b"
)
_SCHWAB_RE = re.compile(r"(?i)\b(charles\s+schwab|schwab\s+bank|moneylink\s+transfer)\b")
_INTERNAL_XFER_RE = re.compile(
    r"(?i)\b("
    r"online\s+transfer\s+(?:to|from)|funds\s+transfer\s+(?:to|from)|acct_xfer|account\s+transfer|"
    r"internal\s+transfer|electronic\s+transfer|transfer\s+(?:to|from)\s+(?:chk|sav|checking|savings|business)|"
    r"book\s+transfer|chase\s+checking\s+transfer|owner\s+(?:draw|contribution|transfer)"
    r")\b"
)
_TAX_RE = re.compile(
    r"(?i)\b("
    r"irs\s+usataxpymt|usataxpymt|eftps|internal\s+revenue|"
    r"irs\s+treas(?:\s|\.)*310|irs\s+treas|tax\s+ref(?:und)?|casttaxrfd|"
    r"franchise\s+tax|state\s+tax\s+(?:pmt|ref(?:und)?)|dept\s+of\s+revenue|"
    r"comptroller\s+of\s+public|tax\s+commission|estimated\s+tax|"
    r"nys?\s+dtf|ca\s+ftb"
    r")\b"
)
_OPAQUE_RE = re.compile(
    r"(?i)\b("
    r"check\s*#?\s*\d+|check_paid|zelle|quickpay|venmo|cash\s*app|"
    r"atm\s+withdrawal|non-?chase\s+atm|cash\s+withdrawal|wire\s+(?:outgoing|transfer)"
    r")\b"
)
_INCOME_RE = re.compile(
    r"(?i)\b("
    r"payroll|direct\s+dep(?:osit)?|salary|adp\s+pay|gusto\s+pay|rippling|"
    r"interest\s+payment|bank\s+interest|dividend|stripe\s+payout|square\s+payout"
    r")\b"
)

_CHASE_CATEGORY_MAP: dict[str, str] = {
    "food & drink": "dining",
    "restaurants": "dining",
    "groceries": "groceries",
    "travel": "travel",
    "shopping": "shopping",
    "bills & utilities": "housing",
    "home": "home",
    "health & wellness": "health",
    "gas": "transport",
    "automotive": "transport",
    "entertainment": "entertainment",
    "gifts & donations": "giving",
    "professional services": "misc",
    "personal": "misc",
    "education": "misc",
    "fees & adjustments": "misc",
}

# Small, ultra-high-precision universal merchant heuristics (broad buckets only)
_PERSONAL_MERCHANT_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b(amazon|amzn\s*mktp|amzn\.com|target|walmart|best\s*buy|apple\s+store|nordstrom|ikea|ebay|etsy)\b"), "shopping"),
    (re.compile(r"(?i)\b(whole\s*foods|wholefds|trader\s*joe|costco|kroger|safeway|publix|wegmans|h-?e-?b|sprouts|aldi|instacart|central\s+market)\b"), "groceries"),
    (re.compile(r"(?i)\b(starbucks|chipotle|sweetgreen|doordash|ubereats|uber\s*eats|grubhub|caviar|panera|shake\s*shack|chick-?fil-?a|mcdonald)\b"), "dining"),
    (re.compile(r"(?i)\b(delta\s+air|united\s+air|american\s+air|southwest\s+air|alaska\s+air|jetblue|airbnb|marriott|hilton|hyatt|expedia|vrbo|hertz|avis|national\s+car|tsa\s+pre)\b"), "travel"),
    (re.compile(r"(?i)\b(netflix|spotify|hulu|disney\+|hbo|max\.com|youtube\s+prem|apple\.com/bill|nytimes|wsj|audible|kindle|substack|patreon|steam)\b"), "entertainment"),
    (re.compile(r"(?i)\b(shell\s+oil|chevron|exxon|mobil|bp\s+oil|texaco|uber\s*trip|lyft|waymo|ez-?pass|fastrak|parking|jiffy\s+lube|tesla\s+supercharger)\b"), "transport"),
    (re.compile(r"(?i)\b(cvs|walgreens|rite\s+aid|quest\s+diag|labcorp|kaiser|one\s+medical|dental|optometry|pharmacy|equinox|peloton)\b"), "health"),
    (re.compile(r"(?i)\b(home\s+depot|lowe'?s|ace\s+hardware|sherwin\s+williams|wayfair)\b"), "home"),
    (re.compile(r"(?i)\b(comcast|xfinity|at&t|verizon|t-?mobile|pg&e|con\s+ed|duke\s+energy|water\s+utility|electric\s+co|gas\s+co|spectrum|google\s+fiber|mortgage|rent)\b"), "housing"),
    (re.compile(r"(?i)\b(geico|state\s+farm|progressive|allstate|usaa\s+ins|lemonade\s+ins|chubb|amica|liberty\s+mutual)\b"), "insurance"),
    (re.compile(r"(?i)\b(charity|foundation|red\s+cross|wikipedia|npr|pbs|donor|daf|fidelity\s+charitable|schwab\s+charitable|gofundme)\b"), "giving"),
]

_LLC_MERCHANT_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\b(github|aws|amazon\s+web\s+serv|google\s+cloud|gcp|openai|anthropic|vercel|cloudflare|supabase|heroku|digitalocean|linode|figma|notion|slack|linear|sentry|datadog|namecheap|godaddy|apple\s+developer|microsoft\s+365|adobe|jetbrains|zoom|twilio|sendgrid|stripe)\b"), "llc_software"),
    (re.compile(r"(?i)\b(upwork|fiverr|toptal|gusto|deel|contractor)\b"), "llc_contractors"),
    (re.compile(r"(?i)\b(delaware\s+corp|registered\s+agent|northwest\s+reg|legalzoom|secretary\s+of\s+state|cpa|accounting|wire\s+fee|monthly\s+service\s+fee|bank\s+fee)\b"), "llc_fees"),
    (re.compile(r"(?i)\b(b&h\s+photo|digikey|mouser|mcmaster|uline|grainger|micro\s+center|apple\s+store|amazon|amzn|best\s*buy|home\s+depot)\b"), "llc_equipment"),
    (re.compile(r"(?i)\b(delta\s+air|united\s+air|american\s+air|marriott|hilton|hyatt|airbnb|uber|lyft)\b"), "llc_travel"),
]


def rule_matches(rule: dict[str, Any], *, raw_description: str, merchant_name: str, merchant_key: str, account_scope: str) -> bool:
    r_scope = rule.get("account_scope") or "any"
    if r_scope != "any" and r_scope != account_scope:
        return False
    pat = str(rule.get("pattern") or "").strip()
    if not pat:
        return False
    mtype = rule.get("match_type") or "contains"
    haystacks = (raw_description, merchant_name, merchant_key)
    if mtype == "exact":
        low = pat.lower()
        return any(h.lower() == low for h in haystacks)
    if mtype == "regex":
        try:
            rx = re.compile(pat, re.IGNORECASE)
            return any(bool(rx.search(h)) for h in haystacks)
        except re.error:
            return False
    low = pat.lower()
    return any(low in h.lower() for h in haystacks)


def classify_transaction(
    *,
    raw_description: str,
    merchant_name: str,
    merchant_key: str,
    amount_usd: float,
    source_category: str,
    source_type: str,
    check_number: str,
    account: dict[str, Any],
    rules: list[dict[str, Any]],
    cat_by_slug: dict[str, dict[str, Any]],
    cat_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    account_scope = "llc" if account.get("entity_scope") == "llc" else "personal"
    account_type = account.get("account_type") or "checking"
    institution_low = str(account.get("institution") or "").lower()
    src_type_low = str(source_type or "").lower()
    combined_text = f"{raw_description} {source_type}".strip()

    is_opaque = bool(
        check_number
        or src_type_low in {"check_paid", "check", "quickpay_debit", "quickpay_credit", "atm"}
        or _OPAQUE_RE.search(combined_text)
    )

    # 1. Explicit user/AI rules always win first
    for rule in rules:
        if rule_matches(
            rule,
            raw_description=raw_description,
            merchant_name=merchant_name,
            merchant_key=merchant_key,
            account_scope=account_scope,
        ):
            out_scope = rule.get("entity_scope") or account_scope
            out_flow = rule.get("flow_kind") or ("refund" if (amount_usd > 0 and account_type == "credit_card") else ("income" if amount_usd > 0 else "expense"))
            cat_id = rule.get("category_id") if rule.get("category_id") in cat_by_id else None
            if out_flow in {"transfer", "tax", "income"}:
                cat_id = None
            return {
                "merchant_name": rule.get("clean_merchant") or merchant_name,
                "flow_kind": out_flow,
                "transfer_subtype": "internal_transfer" if out_flow == "transfer" else "",
                "entity_scope": out_scope,
                "category_id": cat_id,
                "is_one_off": bool(rule["is_one_off"]) if rule.get("is_one_off") is not None else False,
                "is_opaque": is_opaque,
                "triage_reviewed": not is_opaque,
                "categorized_by": "rule",
            }

    # 2. Credit card payment detection (on both CC and Checking)
    if (account_type == "credit_card" and src_type_low == "payment") or _CC_PAYMENT_RE.search(raw_description):
        return {
            "merchant_name": merchant_name,
            "flow_kind": "transfer",
            "transfer_subtype": "cc_payment",
            "entity_scope": account_scope,
            "category_id": None,
            "is_one_off": False,
            "is_opaque": False,
            "triage_reviewed": True,
            "categorized_by": "heuristic",
        }

    # 3a. Brokerage ↔ Checking transfers (e.g. "Funds Transfer from Brokerage ...465")
    if _BROKERAGE_XFER_RE.search(combined_text):
        if account_type == "brokerage_cash":
            subtype = "schwab_draw" if amount_usd < 0 else "schwab_contribution"
        else:
            subtype = "schwab_draw" if amount_usd > 0 else "schwab_contribution"
        return {
            "merchant_name": merchant_name,
            "flow_kind": "transfer",
            "transfer_subtype": subtype,
            "entity_scope": account_scope,
            "category_id": None,
            "is_one_off": False,
            "is_opaque": False,
            "triage_reviewed": True,
            "categorized_by": "heuristic",
        }

    # 3b. Schwab ↔ Chase transfers & internal bank transfers
    is_schwab_acct = "schwab" in institution_low or account_type == "brokerage_cash"
    if _SCHWAB_RE.search(combined_text) or (is_schwab_acct and re.search(r"(?i)\b(chase|jpmorgan|moneylink|external\s+transfer)\b", combined_text)):
        if is_schwab_acct:
            subtype = "schwab_draw" if amount_usd < 0 else "schwab_contribution"
        else:
            subtype = "schwab_draw" if amount_usd > 0 else "schwab_contribution"
        return {
            "merchant_name": merchant_name,
            "flow_kind": "transfer",
            "transfer_subtype": subtype,
            "entity_scope": account_scope,
            "category_id": None,
            "is_one_off": False,
            "is_opaque": False,
            "triage_reviewed": True,
            "categorized_by": "heuristic",
        }

    custom_transfers = _load_custom_parsers().get("transfers", ())
    if (
        src_type_low == "acct_xfer"
        or _INTERNAL_XFER_RE.search(combined_text)
        or any(rx.search(combined_text) for rx in custom_transfers)
    ):
        subtype = "internal_transfer"
        if account_scope == "llc":
            subtype = "llc_funding" if amount_usd > 0 else "llc_draw"
        elif re.search(r"(?i)\b(llc|business)\b", raw_description):
            subtype = "llc_funding" if amount_usd < 0 else "llc_draw"
        return {
            "merchant_name": merchant_name,
            "flow_kind": "transfer",
            "transfer_subtype": subtype,
            "entity_scope": account_scope,
            "category_id": None,
            "is_one_off": False,
            "is_opaque": False,
            "triage_reviewed": True,
            "categorized_by": "heuristic",
        }

    # 4. Tax payments (Federal / State IRS / EFTPS)
    if _TAX_RE.search(raw_description):
        return {
            "merchant_name": merchant_name,
            "flow_kind": "tax",
            "transfer_subtype": "",
            "entity_scope": account_scope,
            "category_id": None,
            "is_one_off": False,
            "is_opaque": False,
            "triage_reviewed": True,
            "categorized_by": "heuristic",
        }

    # 5. Positive amounts: CC returns -> refund; Checking deposits -> income (unless refund-like)
    if amount_usd > 0:
        if account_type == "credit_card" or src_type_low in {"return", "adjustment", "credit"}:
            cat_id = None
            cat_by = "uncategorized"
            hint_slug = _match_merchant_hint(raw_description, account_scope)
            if hint_slug and hint_slug in cat_by_slug:
                cat_id = cat_by_slug[hint_slug]["id"]
                cat_by = "heuristic"
            return {
                "merchant_name": merchant_name,
                "flow_kind": "refund",
                "transfer_subtype": "",
                "entity_scope": account_scope,
                "category_id": cat_id,
                "is_one_off": False,
                "is_opaque": False,
                "triage_reviewed": cat_id is not None,
                "categorized_by": cat_by,
            }
        # Checking deposit / income
        is_inc_obvious = bool(_INCOME_RE.search(combined_text)) or src_type_low in {"ach_credit", "dep", "deposit"}
        return {
            "merchant_name": merchant_name,
            "flow_kind": "income",
            "transfer_subtype": "",
            "entity_scope": account_scope,
            "category_id": None,
            "is_one_off": False,
            "is_opaque": is_opaque and not is_inc_obvious,
            "triage_reviewed": not (is_opaque and not is_inc_obvious),
            "categorized_by": "heuristic",
        }

    # 6. High-precision merchant hints only (do NOT blindly trust noisy bank/CC MCC categories —
    #    source_category is preserved as a weak hint for the parallel Helium categorizer instead!)
    if not is_opaque:
        hint_slug = _match_merchant_hint(raw_description, account_scope)
        if hint_slug and hint_slug in cat_by_slug:
            return {
                "merchant_name": merchant_name,
                "flow_kind": "expense",
                "transfer_subtype": "",
                "entity_scope": account_scope,
                "category_id": cat_by_slug[hint_slug]["id"],
                "is_one_off": False,
                "is_opaque": False,
                "triage_reviewed": True,
                "categorized_by": "heuristic",
            }

    # 8. Uncategorized -> queued for parallel Helium categorizer / Quick Triage
    return {
        "merchant_name": merchant_name,
        "flow_kind": "expense",
        "transfer_subtype": "",
        "entity_scope": account_scope,
        "category_id": None,
        "is_one_off": False,
        "is_opaque": is_opaque,
        "triage_reviewed": False,
        "categorized_by": "uncategorized",
    }


def _match_merchant_hint(raw_description: str, entity_scope: str) -> str:
    custom_hints = (_load_custom_parsers().get("hints") or {}).get(entity_scope, ())
    for rx, slug in custom_hints:
        if rx.search(raw_description):
            return slug
    hints = _LLC_MERCHANT_HINTS if entity_scope == "llc" else _PERSONAL_MERCHANT_HINTS
    for rx, slug in hints:
        if rx.search(raw_description):
            return slug
    return ""
