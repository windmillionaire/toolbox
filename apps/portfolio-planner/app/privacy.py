from __future__ import annotations

import calendar
import csv
import importlib.util
import logging
import os
import re
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

from pypdf import PdfReader

_logger = logging.getLogger(__name__)
_CUSTOM_BROKER_CACHE: dict[str, Any] = {"path": None, "mtime": None, "parsers": ()}


def _load_custom_broker_parsers() -> tuple[Any, ...]:
    """Load optional gitignored local brokerage CSV parsers from data/custom_broker_parsers.py."""
    env_override = os.environ.get("PORTFOLIO_CUSTOM_PARSERS_FILE", "").strip()
    path = (
        Path(env_override).expanduser()
        if env_override
        else Path(__file__).resolve().parents[1] / "data" / "custom_broker_parsers.py"
    )
    if not path.is_file():
        _CUSTOM_BROKER_CACHE.update({"path": str(path), "mtime": None, "parsers": ()})
        return ()
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return ()
    if _CUSTOM_BROKER_CACHE["path"] == str(path) and _CUSTOM_BROKER_CACHE["mtime"] == mtime:
        return _CUSTOM_BROKER_CACHE["parsers"]
    loaded: list[Any] = []
    try:
        spec = importlib.util.spec_from_file_location("portfolio_custom_broker_parsers", path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            raw = getattr(mod, "CUSTOM_BROKER_CSV_PARSERS", ()) or ()
            loaded = [fn for fn in raw if callable(fn)]
    except Exception as exc:  # noqa: BLE001
        _logger.warning("Failed to load custom broker parsers from %s: %s", path, exc)
    result = tuple(loaded)
    _CUSTOM_BROKER_CACHE.update({"path": str(path), "mtime": mtime, "parsers": result})
    return result

# ── PII Scrubbing ─────────────────────────────────────────────────────────────

_RE_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_RE_SSN_LABELED = re.compile(
    r"(?i)\b(ssn|social\s+security(?:\s+number)?|tin|taxpayer\s+id(?:entification)?(?:\s+number)?)\s*[:#]?\s*(\d{9}|\d{3}[-\s]\d{2}[-\s]\d{4})"
)
_RE_ROUTING = re.compile(r"(?i)\b(routing|aba)\s*(?:number|no\.?|#)?\s*[:#]?\s*\d{9}\b")
_RE_ACCT_LABELED = re.compile(
    r"(?i)\b(account\s*(?:number|no\.?|#|id)|acct\.?\s*(?:number|no\.?|#))\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{4,20})"
)
_RE_LONG_ACCT_DIGITS = re.compile(r"(?<![\d.$%-])(?<!\d,)\b(?:[A-Z]{1,2})?\d{8,16}\b(?![\d.%])(?!,\d)")
_RE_PHONE = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_STREET_LINE = re.compile(
    r"(?im)^\s*\d{1,6}\s+[A-Z0-9][A-Za-z0-9.\s'-]{2,40}\s+"
    r"(?:ST|STREET|AVE|AVENUE|RD|ROAD|DR|DRIVE|LN|LANE|BLVD|BOULEVARD|CT|COURT|PL|PLACE|WAY|CIR|CIRCLE|PKWY|TER|TERRACE)\.?"
    r"(?:\s+(?:APT|UNIT|STE|SUITE|#)\s*[A-Z0-9-]+)?\s*$"
)


def mask_account_number(raw: str) -> str:
    alnum = re.sub(r"[^A-Za-z0-9]", "", raw or "")
    if len(alnum) <= 4:
        return f"****{alnum}" if alnum else ""
    return f"****{alnum[-4:]}"


def scrub_pii(text: str) -> tuple[str, dict[str, int]]:
    """Redact SSNs, full account numbers (keeping last 4), routing/phones/emails/street addresses."""
    counts: dict[str, int] = {
        "ssn": 0,
        "account_numbers": 0,
        "routing_numbers": 0,
        "phones": 0,
        "emails": 0,
        "addresses": 0,
    }

    def _sub_ssn_labeled(m: re.Match[str]) -> str:
        counts["ssn"] += 1
        return f"{m.group(1)}: [REDACTED-SSN]"

    def _sub_ssn(m: re.Match[str]) -> str:
        counts["ssn"] += 1
        return "[REDACTED-SSN]"

    def _sub_routing(m: re.Match[str]) -> str:
        counts["routing_numbers"] += 1
        return f"{m.group(1)}: [REDACTED-ROUTING]"

    def _sub_acct_labeled(m: re.Match[str]) -> str:
        val = m.group(2)
        if re.search(r"\d{4,}", val):
            counts["account_numbers"] += 1
            return f"{m.group(1)}: {mask_account_number(val)}"
        return m.group(0)

    def _sub_long_digits(m: re.Match[str]) -> str:
        val = m.group(0)
        # Skip obvious YYYYMMDD dates
        if len(val) == 8 and val[:2] in {"19", "20"} and 1 <= int(val[4:6]) <= 12 and 1 <= int(val[6:8]) <= 31:
            return val
        counts["account_numbers"] += 1
        return mask_account_number(val)

    def _sub_phone(m: re.Match[str]) -> str:
        counts["phones"] += 1
        return "[REDACTED-PHONE]"

    def _sub_email(m: re.Match[str]) -> str:
        counts["emails"] += 1
        return "[REDACTED-EMAIL]"

    def _sub_street(m: re.Match[str]) -> str:
        counts["addresses"] += 1
        return "[REDACTED-ADDRESS]"

    cleaned = _RE_SSN_LABELED.sub(_sub_ssn_labeled, text)
    cleaned = _RE_SSN.sub(_sub_ssn, cleaned)
    cleaned = _RE_ROUTING.sub(_sub_routing, cleaned)
    cleaned = _RE_ACCT_LABELED.sub(_sub_acct_labeled, cleaned)
    cleaned = _RE_PHONE.sub(_sub_phone, cleaned)
    cleaned = _RE_EMAIL.sub(_sub_email, cleaned)
    cleaned = _RE_STREET_LINE.sub(_sub_street, cleaned)
    cleaned = _RE_LONG_ACCT_DIGITS.sub(_sub_long_digits, cleaned)
    return cleaned, {k: v for k, v in counts.items() if v > 0}


# ── Local PDF Text Extraction ─────────────────────────────────────────────────


def extract_pdf_text(pdf_path: Path) -> dict[str, Any]:
    """Extract text from a digital PDF locally, detect scanned/image PDFs, and scrub PII."""
    pages_text: list[str] = []
    page_count = 0
    try:
        reader = PdfReader(str(pdf_path))
        page_count = len(reader.pages)
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            pages_text.append(f"--- PAGE {idx} ---\n{txt}")
    except Exception:
        pages_text = []

    raw_text = "\n\n".join(pages_text).strip()

    # Fallback to pdftotext -layout if pypdf extracted very little text
    non_ws = len(re.sub(r"\s+", "", raw_text))
    if non_ws < max(80, page_count * 40):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", str(pdf_path), "-"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and len(re.sub(r"\s+", "", proc.stdout)) > non_ws:
                raw_text = proc.stdout.strip()
                non_ws = len(re.sub(r"\s+", "", raw_text))
        except OSError:
            pass

    is_scanned = non_ws < max(60, max(1, page_count) * 35)
    scrubbed_text, redactions = scrub_pii(raw_text)
    return {
        "page_count": page_count,
        "is_scanned": is_scanned,
        "scrubbed_text": scrubbed_text,
        "pii_redactions": redactions,
    }


# ── Local Deterministic CSV Broker Statement Parser ───────────────────────────

_CASH_SYMBOLS = {
    "SPAXX",
    "FDRXX",
    "FCASH",
    "FZFXX",
    "VMFXX",
    "VMMXX",
    "VUSXX",
    "SWVXX",
    "SNVXX",
    "SNAXX",
    "CORE",
    "CASH",
    "USD",
    "MMF",
    "MONEY MARKET",
    "BANK DEPOSIT",
    "FDIC",
    "SWEEP",
}

_CUSIP_RE = re.compile(r"^[0-9A-Z]{9}$")


def is_cusip_symbol(symbol: str) -> bool:
    """Return True if symbol looks like a 9-character CUSIP (e.g., US Treasury 91282C001)."""
    s = (symbol or "").strip().upper()
    if not _CUSIP_RE.match(s):
        return False
    return any(ch.isdigit() for ch in s)


def parse_bond_metadata(name: str, as_of: date | None = None) -> dict[str, Any]:
    """Parse maturity_date (ISO), maturity_years, and coupon_pct from broker bond descriptions.

    Examples:
      - 'US TREASU NT 4.125%10/31/27' -> maturity_date='2027-10-31', coupon_pct=4.125
      - 'US TREASUR NT 3.5%09/29'     -> maturity_date='2029-09-15', coupon_pct=3.5
      - 'US TREASU II 1.75%01/34'     -> maturity_date='2034-01-15', coupon_pct=1.75
    """
    today = as_of or date.today()
    s = (name or "").strip()
    if not s:
        return {"maturity_date": None, "maturity_years": None, "coupon_pct": None}

    coupon_pct: float | None = None
    m_cpn = re.search(r"(?:^|[\s,(])(\d{1,2}(?:\.\d{1,4})?)%", s)
    if m_cpn:
        try:
            cpn = float(m_cpn.group(1))
            if 0.0 <= cpn <= 20.0:
                coupon_pct = round(cpn, 3)
        except ValueError:
            pass

    mat: date | None = None
    m_iso = re.search(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b", s)
    if m_iso:
        yr, mo, dy = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 2020 <= yr <= 2075:
            mat = date(yr, mo, min(dy, calendar.monthrange(yr, mo)[1]))

    if mat is None:
        m_full = re.search(r"(?:^|[\s%])(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])/(\d{2}|\d{4})\b", s)
        if m_full:
            mo, dy, yr_raw = int(m_full.group(1)), int(m_full.group(2)), m_full.group(3)
            yr = int(yr_raw) + (2000 if len(yr_raw) == 2 else 0)
            if 2020 <= yr <= 2075:
                mat = date(yr, mo, min(dy, calendar.monthrange(yr, mo)[1]))

    if mat is None:
        m_my = re.search(r"(?:^|[\s%])(0?[1-9]|1[0-2])/(\d{2}|\d{4})\b", s)
        if m_my:
            mo, yr_raw = int(m_my.group(1)), m_my.group(2)
            yr = int(yr_raw) + (2000 if len(yr_raw) == 2 else 0)
            if 2020 <= yr <= 2075:
                mat = date(yr, mo, 15)

    return {
        "maturity_date": mat.isoformat() if mat is not None else None,
        "maturity_years": round((mat - today).days / 365.25, 2) if mat is not None else None,
        "coupon_pct": coupon_pct,
    }


def _infer_bond_maturity_years(name: str, as_of: date | None = None) -> float | None:
    """Parse maturity years from broker bond descriptions like 'US TREASU NT 4.125%10/31/27' or 'US TREASUR NT 3.5%09/29'."""
    return parse_bond_metadata(name, as_of=as_of)["maturity_years"]


def parse_money(raw: Any) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in {"--", "n/a", "na", "none", "-", "null"}:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    s = s.replace("$", "").replace(",", "").replace("%", "").replace("+", "").strip()
    if s.startswith("-"):
        neg = True
        s = s[1:].strip()
    try:
        val = float(s)
        return -val if neg else val
    except ValueError:
        return None


def infer_account_classification(name: str, raw_type: str = "") -> tuple[str, str]:
    """Return (account_type, tax_bucket) from an account name or broker label."""
    blob = f"{name} {raw_type}".lower()
    if "roth" in blob and ("401" in blob or "403" in blob):
        return "401k", "tax_free"
    if "roth" in blob:
        return "roth_ira", "tax_free"
    if "hsa" in blob or "health savings" in blob:
        return "hsa", "tax_free"
    if "529" in blob:
        return "529", "tax_free"
    if "401" in blob:
        return "401k", "tax_deferred"
    if "403" in blob:
        return "403b", "tax_deferred"
    if "traditional" in blob or "rollover" in blob or "sep" in blob or "simple ira" in blob or "ira" in blob or "retirement" in blob:
        return "traditional_ira", "tax_deferred"
    if "savings" in blob or "hysa" in blob or "checking" in blob or "treasury" in blob or "money market" in blob:
        return "hysa_cash", "taxable"
    return "taxable_brokerage", "taxable"


def _detect_institution(text: str, filename: str) -> str:
    blob = f"{filename} {text[:1500]}".lower()
    if "fidelity" in blob or "spaxx" in blob or "fskax" in blob:
        return "Fidelity"
    if "vanguard" in blob or "vmfxx" in blob or "vtsax" in blob:
        return "Vanguard"
    if "schwab" in blob or "swvxx" in blob or "swtsx" in blob:
        return "Charles Schwab"
    if "e*trade" in blob or "etrade" in blob or "morgan stanley" in blob:
        return "E*TRADE / Morgan Stanley"
    if "empower" in blob:
        return "Empower"
    if "betterment" in blob:
        return "Betterment"
    if "wealthfront" in blob:
        return "Wealthfront"
    if "robinhood" in blob:
        return "Robinhood"
    if "merrill" in blob:
        return "Merrill"
    return "Brokerage"


def _extract_date_from_text(text: str) -> str:
    # Match YYYY-MM-DD or YYYY/MM/DD (Schwab All-Accounts export uses YYYY/MM/DD)
    m_iso = re.search(r"\b(20\d{2})[-/](0[1-9]|1[0-2])[-/](0[1-9]|[12]\d|3[01])\b", text[:1200])
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    # Match MM/DD/YYYY
    m_us = re.search(r"\b(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])/(20\d{2})\b", text[:1200])
    if m_us:
        return f"{m_us.group(3)}-{int(m_us.group(1)):02d}-{int(m_us.group(2)):02d}"
    return date.today().isoformat()


def _normalize_col(col: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (col or "").strip().lower()).strip()


def _find_col(
    headers: list[str],
    candidates: list[str],
    *,
    exclude: tuple[str, ...] = (),
    exact_only: tuple[str, ...] = (),
) -> int | None:
    raw_low = [(h or "").strip().lower() for h in headers]
    norm = [_normalize_col(h) for h in headers]

    def _allowed(idx: int) -> bool:
        return not any(ex in raw_low[idx] or ex in norm[idx] for ex in exclude)

    for cand in candidates:
        for idx, h in enumerate(norm):
            if h == cand and _allowed(idx):
                return idx
    for cand in candidates:
        if cand in exact_only:
            continue
        for idx, h in enumerate(norm):
            if cand in h and _allowed(idx):
                return idx
    return None


def _is_positions_header_row(cells: list[str]) -> bool:
    if len(cells) < 3:
        return False
    norm_cells = {_normalize_col(c) for c in cells}
    has_id = any(
        k in cell
        for cell in norm_cells
        for k in ("symbol", "ticker", "investment name", "description", "security")
    )
    has_val = any(
        k in cell
        for cell in norm_cells
        for k in ("current value", "market value", "mkt val", "total value", "value", "balance", "shares", "quantity", "qty")
    )
    return has_id and has_val


def _parse_section_account_title(raw_title: str) -> tuple[str, str]:
    """Parse a Schwab-style section title like 'Individual ...1234' or 'Positions for account Roth IRA ...5678'."""
    s = raw_title.strip().strip('"').strip()
    m_pos = re.search(r"(?i)positions\s+for\s+(?:account\s+)?(.+?)(?:\s+as\s+of|\s*$)", s)
    if m_pos:
        s = m_pos.group(1).strip().strip('"')
    mask = ""
    m_dots = re.search(r"(?:\.{2,}|x{2,}|\*{2,})([A-Za-z0-9]{3,6})\b", s)
    if m_dots:
        mask = mask_account_number(m_dots.group(1))
    else:
        m_num = re.search(r"\b([A-Z]?\d{4,16})\b", s)
        if m_num:
            mask = mask_account_number(m_num.group(1))
    clean_name = re.sub(r"(?:\.{2,}|x{2,}|\*{2,})[A-Za-z0-9]{3,6}|\b[A-Z]?\d{5,16}\b", "", s).strip(" -_,:")
    return (clean_name or "Brokerage Account"), mask


def _account_name_from_filename(filename: str) -> str:
    """Derive a clean fallback account label from filenames like 'Retirement-Positions-2026-12-23-150503.csv'."""
    stem = Path(filename or "").stem
    stem = re.sub(r"(?i)[-_ ]*positions(?:[-_ ]*\d{4}[-_]?\d{2}[-_]?\d{2}(?:[-_ ]*\d{4,6})?)?.*$", "", stem)
    stem = re.sub(r"[-_]+", " ", stem).strip()
    if stem.lower() in {"", "all accounts", "portfolio", "statement", "schwab", "fidelity", "vanguard", "export"}:
        return ""
    return stem


def parse_csv_statement(raw_bytes: bytes, filename: str = "statement.csv") -> dict[str, Any]:
    """Deterministically parse brokerage position CSVs (including Schwab All-Accounts multi-section exports) locally."""
    for custom_fn in _load_custom_broker_parsers():
        try:
            custom_result = custom_fn(raw_bytes, filename)
            if isinstance(custom_result, dict) and custom_result.get("accounts") is not None:
                return custom_result
        except Exception as exc:  # noqa: BLE001
            _logger.warning("Custom broker parser %s failed: %s", getattr(custom_fn, "__name__", custom_fn), exc)

    text = ""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text.strip():
        raise ValueError("CSV file is empty.")

    scrubbed_preview, redactions = scrub_pii(text[:2500])
    institution = _detect_institution(text, filename)
    as_of_date = _extract_date_from_text(text)

    lines = text.splitlines()

    def _map_columns(header_row: list[str]) -> dict[str, int | None]:
        return {
            "acct_name": _find_col(
                header_row,
                ["account name", "account title", "account type", "account"],
                exclude=("%", "pct", "percent", "of acct", "of account", "gain", "chng", "change"),
                exact_only=("account",),
            ),
            "acct_num": _find_col(
                header_row,
                ["account number", "account no", "account id", "acct"],
                exclude=("%", "pct", "percent", "of acct", "of account", "gain", "chng", "change"),
                exact_only=("acct",),
            ),
            "symbol": _find_col(header_row, ["symbol", "ticker", "security id"]),
            "desc": _find_col(
                header_row,
                ["description", "investment name", "security description", "security name", "name", "holding"],
            ),
            "shares": _find_col(header_row, ["quantity", "qty", "shares", "units"]),
            "price": _find_col(
                header_row,
                ["last price", "share price", "price", "current price", "nav"],
                exclude=("chng", "change", "gain", "day"),
            ),
            "value": _find_col(
                header_row,
                ["current value", "market value", "mkt val", "total value", "ending value", "value", "balance"],
                exclude=("chng", "change", "gain", "day", "book", "cost"),
            ),
            "basis": _find_col(
                header_row,
                ["cost basis total", "cost basis", "total cost", "basis", "book value"],
            ),
        }

    def _cell(row: list[str], idx: int | None) -> str:
        if idx is None or idx >= len(row):
            return ""
        return row[idx].strip()

    accounts_map: dict[str, dict[str, Any]] = {}
    cols: dict[str, int | None] | None = None
    section_acct_name = ""
    section_acct_mask = ""
    last_acct_key = ""

    rows = list(csv.reader(lines))
    for row in rows:
        non_empty = [c.strip() for c in row if c.strip()]
        if not non_empty:
            continue
        first_cell = row[0].strip()
        first_lower = first_cell.lower()

        if first_lower.startswith(("the data", "brokerage services", "date downloaded", "disclaimer", "pending activity")):
            continue

        # Detect second table inside Vanguard CSVs (Transaction history etc.)
        norm_first = _normalize_col(first_cell)
        if cols is not None and norm_first in {"trade date", "settlement date", "transaction type"}:
            break

        # Detect (or re-detect for Schwab All-Accounts multi-section exports) a positions table header row
        if _is_positions_header_row(row):
            cols = _map_columns(row)
            continue

        # Detect standalone account section banners (e.g. Schwab "Positions for account ..." or "Individual ...1234" / "Roth IRA ...5678")
        if len(non_empty) == 1:
            single = non_empty[0]
            if re.search(r"(?i)^positions\s+for\s+all[- ]accounts", single):
                if institution == "Brokerage":
                    institution = "Charles Schwab"
                continue
            if re.search(r"(?i)positions\s+for\s+", single) or re.search(r"(?:\.{2,}|x{2,}|\*{2,})[A-Za-z0-9]{3,6}", single) or any(
                k in single.lower() for k in ("ira", "retirement", "brokerage", "individual", "joint", "401", "hsa", "trust", "intelligent portfolio", "charitable", "donor")
            ):
                section_acct_name, section_acct_mask = _parse_section_account_title(single)
                if institution == "Brokerage" and ("schwab" in single.lower() or "..." in single or "positions for" in single.lower()):
                    institution = "Charles Schwab"
                continue

        if cols is None:
            continue

        raw_symbol = _cell(row, cols["symbol"]).replace("*", "").strip().upper()
        raw_desc = _cell(row, cols["desc"])
        if raw_desc.strip().lower() in {"--", "n/a", "na", "-"}:
            raw_desc = ""
        raw_acct_name = _cell(row, cols["acct_name"])
        raw_acct_num = _cell(row, cols["acct_num"])
        # Guard against numeric/percentage columns ever being mistaken for an account name/number
        if raw_acct_name and re.match(r"^[+-]?\$?[\d,.]+%?$", raw_acct_name):
            raw_acct_name = ""
        if raw_acct_num and "%" in raw_acct_num:
            raw_acct_num = ""

        combined_label = f"{raw_symbol} {raw_desc} {raw_acct_name}".lower()
        mv = parse_money(_cell(row, cols["value"]))
        shares = parse_money(_cell(row, cols["shares"]))
        price = parse_money(_cell(row, cols["price"]))
        basis = parse_money(_cell(row, cols["basis"]))

        is_grand_total = raw_symbol in {"PORTFOLIO TOTAL", "POSITIONS TOTAL", "GRAND TOTAL"} or "positions total" in combined_label or "portfolio total" in combined_label
        is_account_total = "account total" in combined_label or raw_symbol in {"ACCOUNT TOTAL", "TOTAL"}
        if is_grand_total or is_account_total:
            if is_account_total and last_acct_key and last_acct_key in accounts_map and mv is not None:
                accounts_map[last_acct_key]["reported_total_usd"] = round(mv, 2)
            elif len(accounts_map) == 1 and mv is not None:
                only = next(iter(accounts_map.values()))
                only["reported_total_usd"] = round(mv, 2)
            continue

        if mv is None and shares is not None and price is not None:
            mv = round(shares * price, 2)
        if mv is None:
            continue
        if not raw_symbol and not raw_desc:
            continue

        acct_mask = mask_account_number(raw_acct_num) if raw_acct_num else section_acct_mask
        file_fallback_name = _account_name_from_filename(filename)
        acct_label = (
            raw_acct_name
            or section_acct_name
            or file_fallback_name
            or (f"{institution} {acct_mask}".strip() if acct_mask else f"{institution} Account")
        )
        acct_key = f"{acct_label}|{acct_mask}"
        last_acct_key = acct_key

        if acct_key not in accounts_map:
            acct_type, tax_bucket = infer_account_classification(acct_label)
            lbl_l = acct_label.lower()
            is_daf_like = any(k in lbl_l for k in ("charitable", "donor-advised", "donor advised")) or bool(
                re.search(r"\bdaf\b", lbl_l)
            )
            is_auto = any(k in lbl_l for k in ("intelligent portfolio", "robo", "automated", "managed"))
            accounts_map[acct_key] = {
                "account_name": acct_label,
                "institution": institution,
                "account_mask": acct_mask,
                "account_type": acct_type,
                "tax_bucket": tax_bucket,
                "is_auto_rebalancing": is_auto,
                "include_in_import": not is_daf_like,
                "as_of_date": as_of_date,
                "reported_total_usd": None,
                "holdings": [],
            }

        is_cash = (
            raw_symbol in _CASH_SYMBOLS
            or any(k in raw_desc.lower() for k in ("money market", "cash & cash", "cash and cash", "core position", "settlement fund", "bank sweep"))
            or raw_symbol.startswith("CASH")
        )
        ticker = "" if (is_cash and raw_symbol in {"CASH", "CASH & CASH INVESTMENTS", "CORE"}) else raw_symbol
        if ticker == "CASH & CASH INVESTMENTS":
            ticker = ""
            is_cash = True
        if is_cash and not raw_desc:
            raw_desc = ticker or "Cash & Money Market"

        accounts_map[acct_key]["holdings"].append(
            {
                "ticker": ticker,
                "name": raw_desc or ticker or "Holding",
                "shares": shares,
                "price_usd": price,
                "market_value_usd": round(mv, 2),
                "cost_basis_usd": None if basis is None else round(basis, 2),
                "has_short_term_lots": False,
                "is_cash": is_cash,
            }
        )

    if cols is None:
        raise ValueError(
            "Could not detect a brokerage positions header row (expected columns like Symbol/Description and Market Value/Shares)."
        )

    parsed_accounts = list(accounts_map.values())
    if not parsed_accounts:
        raise ValueError("No holdings rows with market values were found in the CSV.")

    for acct in parsed_accounts:
        computed = round(sum(float(h["market_value_usd"]) for h in acct["holdings"]), 2)
        acct["computed_total_usd"] = computed
        if acct["reported_total_usd"] is None:
            acct["reported_total_usd"] = computed

    return {
        "accounts": parsed_accounts,
        "scrubbed_preview": scrubbed_preview,
        "pii_redactions": redactions,
        "parser_mode": "local_csv",
    }


# ── Built-in Heuristic Look-Through Classifier ────────────────────────────────

_KNOWN_SPLITS: dict[str, tuple[str, list[tuple[str, float]]]] = {
    # Factor, REIT, TIPS & Treasury ETFs (gracefully roll up to coarse buckets if granular ones aren't present)
    "SCHV": ("etf", [("us_large_value", 100.0)]),
    "VTV": ("etf", [("us_large_value", 100.0)]),
    "IVE": ("etf", [("us_large_value", 100.0)]),
    "FNDX": ("etf", [("us_large_value", 100.0)]),
    "DFLV": ("etf", [("us_large_value", 100.0)]),
    "DFAC": ("etf", [("us_large", 100.0)]),
    "DFAU": ("etf", [("us_large", 100.0)]),
    "SCHA": ("etf", [("us_small", 100.0)]),
    "VB": ("etf", [("us_small", 100.0)]),
    "IWM": ("etf", [("us_small", 100.0)]),
    "IJR": ("etf", [("us_small", 100.0)]),
    "DFAS": ("etf", [("us_small", 100.0)]),
    "AVUV": ("etf", [("us_small_value", 100.0)]),
    "VBR": ("etf", [("us_small_value", 100.0)]),
    "DFSV": ("etf", [("us_small_value", 100.0)]),
    "DFAT": ("etf", [("us_small_value", 100.0)]),
    "FNDA": ("etf", [("us_small_value", 100.0)]),
    "IJS": ("etf", [("us_small_value", 100.0)]),
    "DFAI": ("etf", [("intl_large", 100.0)]),
    "DFIC": ("etf", [("intl_large", 100.0)]),
    "SCHC": ("etf", [("intl_small", 100.0)]),
    "VSS": ("etf", [("intl_small", 100.0)]),
    "SCZ": ("etf", [("intl_small", 100.0)]),
    "DFIS": ("etf", [("intl_small", 100.0)]),
    "AVDV": ("etf", [("intl_small_value", 100.0)]),
    "FNDC": ("etf", [("intl_small_value", 100.0)]),
    "DISV": ("etf", [("intl_small_value", 100.0)]),
    "FNDF": ("etf", [("intl_large_value", 100.0)]),
    "EFV": ("etf", [("intl_large_value", 100.0)]),
    "DFIV": ("etf", [("intl_large_value", 100.0)]),
    "IVLU": ("etf", [("intl_large_value", 100.0)]),
    "SCHE": ("etf", [("emerging_markets", 100.0)]),
    "VWO": ("etf", [("emerging_markets", 100.0)]),
    "IEMG": ("etf", [("emerging_markets", 100.0)]),
    "DFEM": ("etf", [("emerging_markets", 100.0)]),
    "DFAE": ("etf", [("emerging_markets", 100.0)]),
    "FNDE": ("etf", [("emerging_markets_value", 100.0)]),
    "AVES": ("etf", [("emerging_markets_value", 100.0)]),
    "DFEV": ("etf", [("emerging_markets_value", 100.0)]),
    "SCHH": ("etf", [("us_reit", 100.0)]),
    "VNQ": ("etf", [("us_reit", 100.0)]),
    "USRT": ("etf", [("us_reit", 100.0)]),
    "DFAR": ("etf", [("us_reit", 100.0)]),
    "VNQI": ("etf", [("global_reit", 100.0)]),
    "REET": ("etf", [("global_reit", 100.0)]),
    "RWO": ("etf", [("global_reit", 100.0)]),
    "DFGR": ("etf", [("global_reit", 100.0)]),
    "SCHP": ("etf", [("tips", 100.0)]),
    "TIP": ("etf", [("tips", 100.0)]),
    "VTIP": ("etf", [("tips", 100.0)]),
    "DFIP": ("etf", [("tips", 100.0)]),
    "SCHR": ("etf", [("intermediate_treasuries", 100.0)]),
    "VGIT": ("etf", [("intermediate_treasuries", 100.0)]),
    "IEF": ("etf", [("intermediate_treasuries", 100.0)]),
    "SCHO": ("etf", [("short_treasuries", 100.0)]),
    "VGSH": ("etf", [("short_treasuries", 100.0)]),
    "SHY": ("etf", [("short_treasuries", 100.0)]),
    # Broad US Equities
    "VTI": ("etf", [("us_equity", 100.0)]),
    "VTSAX": ("mutual_fund", [("us_equity", 100.0)]),
    "VOO": ("etf", [("us_large", 100.0)]),
    "VFIAX": ("mutual_fund", [("us_large", 100.0)]),
    "SPY": ("etf", [("us_large", 100.0)]),
    "IVV": ("etf", [("us_large", 100.0)]),
    "ITOT": ("etf", [("us_equity", 100.0)]),
    "SCHB": ("etf", [("us_equity", 100.0)]),
    "SCHX": ("etf", [("us_large", 100.0)]),
    "SWTSX": ("mutual_fund", [("us_equity", 100.0)]),
    "SWPPX": ("mutual_fund", [("us_large", 100.0)]),
    "FSKAX": ("mutual_fund", [("us_equity", 100.0)]),
    "FZROX": ("mutual_fund", [("us_equity", 100.0)]),
    "FXAIX": ("mutual_fund", [("us_large", 100.0)]),
    "FSMAX": ("mutual_fund", [("us_small", 100.0)]),
    "QQQ": ("etf", [("us_large", 100.0)]),
    "QQQM": ("etf", [("us_large", 100.0)]),
    "VUG": ("etf", [("us_large", 100.0)]),
    "VXF": ("etf", [("us_small", 100.0)]),
    "DFUS": ("etf", [("us_equity", 100.0)]),
    "VIG": ("etf", [("us_large", 100.0)]),
    "SCHD": ("etf", [("us_large_value", 100.0)]),
    # Global multi-region look-through
    "VT": ("etf", [("us_equity", 63.0), ("intl_equity", 37.0)]),
    "VTWAX": ("mutual_fund", [("us_equity", 63.0), ("intl_equity", 37.0)]),
    "ACWI": ("etf", [("us_equity", 64.0), ("intl_equity", 36.0)]),
    "URTH": ("etf", [("us_equity", 71.0), ("intl_equity", 29.0)]),
    # International Equities
    "VXUS": ("etf", [("intl_equity", 100.0)]),
    "VTIAX": ("mutual_fund", [("intl_equity", 100.0)]),
    "IXUS": ("etf", [("intl_equity", 100.0)]),
    "FTIHX": ("mutual_fund", [("intl_equity", 100.0)]),
    "FSPSX": ("mutual_fund", [("intl_large", 100.0)]),
    "FZILX": ("mutual_fund", [("intl_equity", 100.0)]),
    "SWISX": ("mutual_fund", [("intl_large", 100.0)]),
    "SCHF": ("etf", [("intl_large", 100.0)]),
    "VEA": ("etf", [("intl_large", 100.0)]),
    "IEFA": ("etf", [("intl_large", 100.0)]),
    "EFA": ("etf", [("intl_large", 100.0)]),
    # Bonds & Fixed Income
    "BND": ("etf", [("bonds", 100.0)]),
    "VBTLX": ("mutual_fund", [("bonds", 100.0)]),
    "AGG": ("etf", [("bonds", 100.0)]),
    "FXNAX": ("mutual_fund", [("bonds", 100.0)]),
    "SWAGX": ("mutual_fund", [("bonds", 100.0)]),
    "SCHZ": ("etf", [("bonds", 100.0)]),
    "BNDX": ("etf", [("bonds", 100.0)]),
    "TLT": ("etf", [("bonds", 100.0)]),
    "VTEB": ("etf", [("bonds", 100.0)]),
    "MUB": ("etf", [("bonds", 100.0)]),
    # Balanced / Target-Date Look-Throughs
    "VBIAX": ("target_date", [("us_equity", 60.0), ("bonds", 40.0)]),
    "VWELX": ("target_date", [("us_equity", 65.0), ("bonds", 35.0)]),
    "AOA": ("target_date", [("us_equity", 48.0), ("intl_equity", 32.0), ("bonds", 20.0)]),
    "AOR": ("target_date", [("us_equity", 36.0), ("intl_equity", 24.0), ("bonds", 40.0)]),
    "AOM": ("target_date", [("us_equity", 24.0), ("intl_equity", 16.0), ("bonds", 60.0)]),
    "VASGX": ("target_date", [("us_equity", 48.0), ("intl_equity", 32.0), ("bonds", 20.0)]),
    "VSMGX": ("target_date", [("us_equity", 36.0), ("intl_equity", 24.0), ("bonds", 40.0)]),
    "VFIFX": ("target_date", [("us_equity", 54.0), ("intl_equity", 36.0), ("bonds", 10.0)]),
    "VFFVX": ("target_date", [("us_equity", 54.0), ("intl_equity", 36.0), ("bonds", 10.0)]),
    "VFORX": ("target_date", [("us_equity", 46.0), ("intl_equity", 31.0), ("bonds", 23.0)]),
    "VTTHX": ("target_date", [("us_equity", 41.0), ("intl_equity", 27.0), ("bonds", 32.0)]),
    "VTHRX": ("target_date", [("us_equity", 36.0), ("intl_equity", 24.0), ("bonds", 40.0)]),
    # Cash / Short-Term T-Bills
    "SGOV": ("cash", [("cash", 100.0)]),
    "BIL": ("cash", [("cash", 100.0)]),
    "USFR": ("cash", [("cash", 100.0)]),
    "SPAXX": ("cash", [("cash", 100.0)]),
    "VMFXX": ("cash", [("cash", 100.0)]),
    "VUSXX": ("cash", [("cash", 100.0)]),
    "SWVXX": ("cash", [("cash", 100.0)]),
    "FDRXX": ("cash", [("cash", 100.0)]),
    "FZFXX": ("cash", [("cash", 100.0)]),
}


def _find_bucket_id_by_slug(buckets: list[dict[str, Any]], slug: str) -> str | None:
    by_slug = {b["slug"].lower(): b["id"] for b in buckets}
    if slug in by_slug:
        return by_slug[slug]

    # Exact phrase/token matching for granular factor, REIT, and Treasury buckets
    granular_rules: dict[str, tuple[tuple[str, ...], str]] = {
        "us_large_value": (("us", "large", "value"), "us_equity"),
        "us_large": (("us", "large"), "us_equity"),
        "us_small_value": (("us", "small", "value"), "us_equity"),
        "us_small": (("us", "small"), "us_equity"),
        "intl_large_value": (("intl", "large", "value"), "intl_equity"),
        "intl_large": (("intl", "large"), "intl_equity"),
        "intl_small_value": (("intl", "small", "value"), "intl_equity"),
        "intl_small": (("intl", "small"), "intl_equity"),
        "emerging_markets_value": (("emerging", "value"), "intl_equity"),
        "emerging_markets": (("emerging",), "intl_equity"),
        "global_reit": (("global", "reit"), "intl_equity"),
        "us_reit": (("us", "reit"), "us_equity"),
        "tips": (("tips",), "bonds"),
        "intermediate_treasuries": (("intermediate", "treasur"), "bonds"),
        "short_treasuries": (("short", "treasur"), "bonds"),
    }
    if slug in granular_rules:
        req_tokens, fallback_slug = granular_rules[slug]
        for b in buckets:
            hay = f"{b['name']} {b['slug']}".lower().replace("international", "intl")
            if all(tok in hay for tok in req_tokens):
                # Avoid matching 'large cap value' when looking for 'large cap' (without value)
                if "value" not in req_tokens and "value" in hay:
                    continue
                return b["id"]
        slug = fallback_slug
        if slug in by_slug:
            return by_slug[slug]

    # Fuzzy fallbacks when user customized bucket names
    keyword_map = {
        "us_equity": ("us", "domestic", "s&p", "equity", "stock"),
        "intl_equity": ("intl", "international", "foreign", "ex-us", "global"),
        "bonds": ("bond", "fixed", "treasury", "tips", "income"),
        "cash": ("cash", "money market", "short", "liquidity"),
        "flyers": ("flyer", "speculative", "satellite", "individual", "play"),
    }
    if slug == "flyers":
        for b in buckets:
            if b.get("is_flyer_sleeve"):
                return b["id"]
    for kw in keyword_map.get(slug, ()):
        for b in buckets:
            if kw in b["name"].lower() or kw in b["slug"].lower():
                return b["id"]
    return buckets[0]["id"] if buckets else None


def suggest_classification(
    ticker: str,
    name: str,
    is_cash: bool,
    target_buckets: list[dict[str, Any]],
    market_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Suggest asset_kind and weighted look-through splits across the user's target buckets."""
    # Prefer leaf buckets (buckets that have no children)
    parent_ids = {b["parent_id"] for b in target_buckets if b.get("parent_id")}
    leaf_buckets = [b for b in target_buckets if b["id"] not in parent_ids] or target_buckets

    sym = (ticker or "").strip().upper()
    lower_name = (name or "").lower()

    # Check user's explicitly configured proxy_tickers on buckets FIRST
    if sym:
        for b in leaf_buckets:
            if sym in [t.upper() for t in (b.get("proxy_tickers") or [])]:
                return {
                    "asset_kind": "cash" if is_cash else "etf",
                    "splits": [{"bucket_id": b["id"], "weight_pct": 100.0}],
                    "source": "auto",
                }

    if is_cash or sym in _CASH_SYMBOLS or any(k in lower_name for k in ("money market", "settlement fund", "treasury bill", "hysa", "savings", "cash")):
        bid = _find_bucket_id_by_slug(leaf_buckets, "cash")
        return {
            "asset_kind": "cash",
            "splits": [{"bucket_id": bid, "weight_pct": 100.0}] if bid else [],
            "source": "auto",
        }

    # Exact lookup in known fund table
    if sym in _KNOWN_SPLITS:
        kind, slug_splits = _KNOWN_SPLITS[sym]
        splits: list[dict[str, Any]] = []
        merged: dict[str, float] = {}
        for slug, wt in slug_splits:
            bid = _find_bucket_id_by_slug(leaf_buckets, slug)
            if bid:
                merged[bid] = round(merged.get(bid, 0.0) + wt, 2)
        for bid, wt in merged.items():
            splits.append({"bucket_id": bid, "weight_pct": wt})
        return {"asset_kind": kind, "splits": splits, "source": "auto"}

    # Target-date fund heuristic from name (e.g., "Target Retirement 2050")
    m_td = re.search(r"(?:target\s*(?:retirement|date)?|freedom|lifepath)\s*(20[2-7]\d)", lower_name)
    if m_td:
        yr = int(m_td.group(1))
        years_out = max(0, yr - date.today().year)
        equity_pct = min(90.0, max(35.0, 50.0 + years_out * 1.5))
        us_pct = round(equity_pct * 0.62, 1)
        intl_pct = round(equity_pct - us_pct, 1)
        bond_pct = round(100.0 - us_pct - intl_pct, 1)
        raw_splits = [("us_equity", us_pct), ("intl_equity", intl_pct), ("bonds", bond_pct)]
        merged = {}
        for slug, wt in raw_splits:
            bid = _find_bucket_id_by_slug(leaf_buckets, slug)
            if bid and wt > 0:
                merged[bid] = round(merged.get(bid, 0.0) + wt, 2)
        return {
            "asset_kind": "target_date",
            "splits": [{"bucket_id": bid, "weight_pct": wt} for bid, wt in merged.items()],
            "source": "auto",
        }

    # Individual Bonds & CUSIPs (US Treasuries 91279/91281/91282, Schwab truncated 'US TREASU NT' / 'US TREASUR NT', TIPS, Munis, Corporates)
    is_treasury_cusip = sym.startswith(("91279", "91281", "91282")) and is_cusip_symbol(sym)
    is_bond_name = any(
        k in lower_name
        for k in (
            "bond",
            "fixed income",
            "treasu",  # catches Schwab's 'US TREASU NT', 'US TREASUR NT', 'TREASURY'
            "t-bill",
            "t-note",
            "t-bond",
            "ust ",
            "aggregate",
            "municipal",
            "muni ",
            "tips",
            "inflation indexed",
            "infl idx",
        )
    )
    if is_treasury_cusip or is_cusip_symbol(sym) or is_bond_name:
        if any(k in lower_name for k in ("tips", "inflation", "infl ", "infl.", "cpi", " ii ", " tii")):
            target_slug = "tips"
        elif sym.startswith("91279") or "bill" in lower_name or "short" in lower_name:
            target_slug = "short_treasuries"
        elif is_treasury_cusip or "treasu" in lower_name or "t-note" in lower_name or "t-bond" in lower_name:
            mat_yrs = _infer_bond_maturity_years(name)
            if mat_yrs is not None and mat_yrs <= 3.5:
                target_slug = "short_treasuries"
            else:
                target_slug = "intermediate_treasuries"
        else:
            target_slug = "bonds"
        bid = _find_bucket_id_by_slug(leaf_buckets, target_slug) or _find_bucket_id_by_slug(leaf_buckets, "bonds")
        return {"asset_kind": "bond", "splits": [{"bucket_id": bid, "weight_pct": 100.0}] if bid else [], "source": "auto"}

    if any(k in lower_name for k in ("international", "ex-us", "ex us", "emerging", "developed markets", "eafe", "overseas", "foreign")):
        bid = _find_bucket_id_by_slug(leaf_buckets, "intl_equity")
        return {"asset_kind": "etf", "splits": [{"bucket_id": bid, "weight_pct": 100.0}] if bid else [], "source": "auto"}

    if any(k in lower_name for k in ("s&p 500", "500 index", "total stock", "total market", "us equity", "russell", "nasdaq", "mid cap", "small cap", "large cap", "growth index", "value index")):
        bid = _find_bucket_id_by_slug(leaf_buckets, "us_equity")
        return {"asset_kind": "etf", "splits": [{"bucket_id": bid, "weight_pct": 100.0}] if bid else [], "source": "auto"}

    # Market metadata hint (individual equity vs ETF)
    quote_type = str((market_info or {}).get("quote_type") or "").upper()
    if quote_type == "EQUITY" or (sym and 1 <= len(sym) <= 5 and sym.isalpha() and not any(k in lower_name for k in ("etf", "fund", "trust", "index"))):
        bid = _find_bucket_id_by_slug(leaf_buckets, "flyers") or _find_bucket_id_by_slug(leaf_buckets, "us_equity")
        return {"asset_kind": "stock", "splits": [{"bucket_id": bid, "weight_pct": 100.0}] if bid else [], "source": "auto"}

    bid = _find_bucket_id_by_slug(leaf_buckets, "us_equity")
    return {"asset_kind": "etf", "splits": [{"bucket_id": bid, "weight_pct": 100.0}] if bid else [], "source": "auto"}
