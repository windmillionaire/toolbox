from __future__ import annotations

import re
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Any

from pypdf import PdfReader

_RE_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_RE_SSN_LABELED = re.compile(
    r"(?i)\b(ssn|social\s+security(?:\s+number)?|tin|taxpayer\s+id(?:entification)?(?:\s+number)?|employee'?s?\s+ssn)\s*[:#]?\s*(\d{9}|\d{3}[-\s]\d{2}[-\s]\d{4})"
)
_RE_EIN_LABELED = re.compile(
    r"(?i)\b(ein|employer\s+id(?:entification)?(?:\s+number)?|payer'?s?\s+tin|fed(?:eral)?\s+id)\s*[:#]?\s*(\d{2}-\d{7}|\d{9})"
)
_RE_ROUTING = re.compile(r"(?i)\b(routing|aba)\s*(?:number|no\.?|#)?\s*[:#]?\s*\d{9}\b")
_RE_DOB = re.compile(
    r"(?i)\b(dob|date\s+of\s+birth|birth\s+date)\s*[:#]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})"
)
_RE_ACCT_LABELED = re.compile(
    r"(?i)\b(account\s*(?:number|no\.?|#|id)|acct\.?\s*(?:number|no\.?|#)|control\s*(?:number|no\.?))\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{4,24})"
)
_RE_LONG_ACCT_DIGITS = re.compile(
    r"(?<![\d.$%-])(?<!\d,)\b(?:[A-Z]{1,2})?\d{9,16}\b(?![\d.%])(?!,\d)"
)
_RE_PHONE = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_STREET_LINE = re.compile(
    r"(?im)^\s*\d{1,6}\s+[A-Z0-9][A-Za-z0-9.\s'-]{2,45}\s+"
    r"(?:ST|STREET|AVE|AVENUE|RD|ROAD|DR|DRIVE|LN|LANE|BLVD|BOULEVARD|CT|COURT|PL|PLACE|WAY|CIR|CIRCLE|PKWY|TER|TERRACE)\.?"
    r"(?:\s+(?:APT|UNIT|STE|SUITE|#)\s*[A-Z0-9-]+)?\s*$"
)


def mask_account_number(raw: str) -> str:
    alnum = re.sub(r"[^A-Za-z0-9]", "", raw or "")
    if len(alnum) <= 4:
        return f"****{alnum}" if alnum else ""
    return f"****{alnum[-4:]}"


def scrub_pii(text: str) -> tuple[str, dict[str, int]]:
    """Redact SSNs, EINs, DOBs, routing/account numbers (keeping last 4), phones, emails, and addresses."""
    counts: dict[str, int] = {
        "ssn": 0,
        "ein": 0,
        "dob": 0,
        "account_numbers": 0,
        "routing_numbers": 0,
        "phones": 0,
        "emails": 0,
        "addresses": 0,
    }

    def _sub_ssn_labeled(m: re.Match[str]) -> str:
        counts["ssn"] += 1
        return f"{m.group(1)}: [REDACTED-SSN]"

    def _sub_ssn(_: re.Match[str]) -> str:
        counts["ssn"] += 1
        return "[REDACTED-SSN]"

    def _sub_ein_labeled(m: re.Match[str]) -> str:
        counts["ein"] += 1
        return f"{m.group(1)}: [REDACTED-EIN]"

    def _sub_dob(m: re.Match[str]) -> str:
        counts["dob"] += 1
        return f"{m.group(1)}: [REDACTED-DOB]"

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
        counts["account_numbers"] += 1
        return mask_account_number(val)

    def _sub_phone(_: re.Match[str]) -> str:
        counts["phones"] += 1
        return "[REDACTED-PHONE]"

    def _sub_email(_: re.Match[str]) -> str:
        counts["emails"] += 1
        return "[REDACTED-EMAIL]"

    def _sub_street(_: re.Match[str]) -> str:
        counts["addresses"] += 1
        return "[REDACTED-ADDRESS]"

    cleaned = _RE_SSN_LABELED.sub(_sub_ssn_labeled, text or "")
    cleaned = _RE_SSN.sub(_sub_ssn, cleaned)
    cleaned = _RE_EIN_LABELED.sub(_sub_ein_labeled, cleaned)
    cleaned = _RE_DOB.sub(_sub_dob, cleaned)
    cleaned = _RE_ROUTING.sub(_sub_routing, cleaned)
    cleaned = _RE_ACCT_LABELED.sub(_sub_acct_labeled, cleaned)
    cleaned = _RE_PHONE.sub(_sub_phone, cleaned)
    cleaned = _RE_EMAIL.sub(_sub_email, cleaned)
    cleaned = _RE_STREET_LINE.sub(_sub_street, cleaned)
    cleaned = _RE_LONG_ACCT_DIGITS.sub(_sub_long_digits, cleaned)
    return cleaned, {k: v for k, v in counts.items() if v > 0}


def scrub_text(text: str) -> str:
    cleaned, _ = scrub_pii(text or "")
    return cleaned.strip()


def extract_pdf_text_bytes(raw_bytes: bytes, *, max_pages: int = 30) -> dict[str, Any]:
    """Extract text from a digital tax PDF 100% locally and scrub PII before any model sees it."""
    pages_text: list[str] = []
    page_count = 0
    try:
        reader = PdfReader(BytesIO(raw_bytes))
        page_count = len(reader.pages)
        for idx, page in enumerate(reader.pages[:max_pages], start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages_text.append(f"--- PAGE {idx} ---\n{txt}")
    except Exception:
        pages_text = []

    raw_text = "\n\n".join(pages_text).strip()
    non_ws = len(re.sub(r"\s+", "", raw_text))
    if non_ws < max(60, min(page_count, 5) * 35):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", "-", "-"],
                input=raw_bytes,
                capture_output=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0:
                alt = proc.stdout.decode("utf-8", errors="replace").strip()
                if len(re.sub(r"\s+", "", alt)) > non_ws:
                    raw_text = alt
                    non_ws = len(re.sub(r"\s+", "", alt))
        except OSError:
            pass

    is_scanned = non_ws < max(50, max(1, min(page_count, 5)) * 30)
    scrubbed, redactions = scrub_pii(raw_text)
    return {
        "page_count": page_count,
        "is_scanned": is_scanned,
        "scrubbed_text": scrubbed[:60_000],
        "pii_redactions": redactions,
    }


def _find_money_near(text: str, patterns: list[str]) -> float | None:
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            raw = m.group(1).replace("$", "").replace(",", "").strip()
            neg = raw.startswith("(") and raw.endswith(")")
            raw = raw.strip("()")
            try:
                val = float(raw)
                return round(-val if neg else val, 2)
            except ValueError:
                continue
    return None


def parse_tax_text_locally(scrubbed_text: str, filename: str = "") -> dict[str, Any]:
    """Deterministic local regex extraction from PII-scrubbed tax-form text (no LLM required)."""
    haystack = f"{filename}\n{scrubbed_text}"
    low = haystack.lower()

    form_type = "Other"
    if re.search(r"\b(form\s*w-?2|wage\s+and\s+tax\s+statement)\b", low):
        form_type = "W-2"
    elif re.search(r"\b1099-?div\b|dividends\s+and\s+distributions", low):
        form_type = "1099-DIV"
    elif re.search(r"\b1099-?int\b|interest\s+income", low):
        form_type = "1099-INT"
    elif re.search(r"\b1099-?b\b|proceeds\s+from\s+broker", low):
        form_type = "1099-B"
    elif re.search(r"\b1099-?r\b|distributions\s+from\s+pensions", low):
        form_type = "1099-R"
    elif re.search(r"\bform\s*1098\b|mortgage\s+interest\s+statement", low):
        form_type = "1098"
    elif re.search(r"\b(donor[- ]advised|daf|schwab\s+charitable|fidelity\s+charitable)\b", low):
        form_type = "DAF-Receipt"
    elif re.search(r"\b(501\(c\)\(3\)|charitable\s+contribution|no\s+goods\s+or\s+services)\b", low):
        form_type = "Charity-Receipt"
    elif re.search(r"\b(non-primary\s+residence|pied[- ]a[- ]terre|nyc\s+department\s+of\s+finance|notice\s+of\s+property\s+value)\b", low):
        form_type = "NYC-DOF-Notice"
    elif re.search(r"\b(form\s*568|form\s*3522|llc\s+return\s+of\s+income)\b", low):
        form_type = "CA-568"
    elif re.search(r"\b(form\s*1040|u\.?s\.?\s+individual\s+income\s+tax\s+return)\b", low):
        form_type = "Prior-1040"

    yr_m = re.search(r"\b(202[3-9])\b", haystack[:1500])
    tax_year = int(yr_m.group(1)) if yr_m else None

    issuer = Path(filename or "Tax Document").stem.replace("_", " ").replace("-", " ").strip()[:80]
    m_issuer = re.search(r"(?i)(?:employer'?s?\s+name|payer'?s?\s+name|recipient'?s?\s+institution|organization)\s*[:#]\s*([^\n]{3,70})", scrubbed_text)
    if m_issuer:
        issuer = scrub_text(m_issuer.group(1))[:80]

    suggested_income: list[dict[str, Any]] = []
    suggested_deductions: list[dict[str, Any]] = []
    notes: list[str] = []

    money_re = r"(\$?\(?-?[\d,]+\.\d{2}\)?|\$?[\d,]{3,})"

    if form_type == "W-2":
        wages = _find_money_near(
            scrubbed_text,
            [
                rf"(?:box\s*1\b|wages,\s*tips,\s*other\s*comp(?:ensation)?\.?)[^\d$\n]{{0,30}}{money_re}",
            ],
        )
        fed_wh = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*2\b|federal\s+income\s+tax\s+withheld)[^\d$\n]{{0,30}}{money_re}"],
        )
        state_wh = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*17\b|state\s+income\s+tax)[^\d$\n]{{0,30}}{money_re}"],
        )
        local_wh = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*19\b|local\s+income\s+tax)[^\d$\n]{{0,30}}{money_re}"],
        )
        is_ny = bool(re.search(r"\b(NY|NYC|New York)\b", scrubbed_text))
        if wages:
            suggested_income.append(
                {
                    "category": "w2",
                    "label": f"W-2 Wages ({issuer})",
                    "payer": issuer,
                    "amount_usd": abs(wages),
                    "fed_withheld_usd": abs(fed_wh or 0.0),
                    "ca_withheld_usd": 0.0 if is_ny else abs(state_wh or 0.0),
                    "ny_withheld_usd": abs(state_wh or 0.0) if is_ny else 0.0,
                    "nyc_withheld_usd": abs(local_wh or 0.0) if is_ny else 0.0,
                }
            )
    elif form_type == "1099-INT":
        bank_int = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1\b|interest\s+income)[^\d$\n]{{0,30}}{money_re}"],
        )
        us_treas = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*3\b|u\.?s\.?\s+savings\s+bonds\s+and\s+treasury|treasury\s+obligations)[^\d$\n]{{0,30}}{money_re}"],
        )
        if bank_int:
            suggested_income.append(
                {"category": "interest_bank", "label": f"1099-INT Bank Interest ({issuer})", "payer": issuer, "amount_usd": abs(bank_int)}
            )
        if us_treas:
            suggested_income.append(
                {"category": "interest_treasury", "label": f"1099-INT U.S. Treasury ({issuer})", "payer": issuer, "amount_usd": abs(us_treas)}
            )
    elif form_type == "1099-DIV":
        ord_div = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1a\b|total\s+ordinary\s+dividends)[^\d$\n]{{0,30}}{money_re}"],
        )
        qual_div = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1b\b|qualified\s+dividends)[^\d$\n]{{0,30}}{money_re}"],
        )
        if qual_div:
            suggested_income.append(
                {"category": "div_qualified", "label": f"1099-DIV Qualified Dividends ({issuer})", "payer": issuer, "amount_usd": abs(qual_div)}
            )
        if ord_div and ord_div > (qual_div or 0.0):
            non_qual = round(abs(ord_div) - abs(qual_div or 0.0), 2)
            if non_qual > 0:
                suggested_income.append(
                    {"category": "div_ordinary", "label": f"1099-DIV Non-Qualified Dividends ({issuer})", "payer": issuer, "amount_usd": non_qual}
                )
    elif form_type == "1098":
        mort = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1\b|mortgage\s+interest\s+received)[^\d$\n]{{0,30}}{money_re}"],
        )
        prop_tax = _find_money_near(
            scrubbed_text,
            [rf"(?:real\s+estate\s+tax|property\s+tax)[^\d$\n]{{0,30}}{money_re}"],
        )
        if mort:
            suggested_deductions.append(
                {"category": "mortgage_interest", "label": f"1098 Mortgage Interest ({issuer})", "recipient": issuer, "amount_usd": abs(mort), "receipt_verified": True}
            )
        if prop_tax:
            suggested_deductions.append(
                {"category": "property_tax", "label": f"Property Tax ({issuer})", "recipient": issuer, "amount_usd": abs(prop_tax), "receipt_verified": True}
            )
    elif form_type in {"DAF-Receipt", "Charity-Receipt"}:
        amt = _find_money_near(
            scrubbed_text,
            [rf"(?:fair\s+market\s+value|total\s+(?:contribution|gift|donation)|amount)[^\d$\n]{{0,30}}{money_re}"],
        )
        if amt:
            cat = "charity_stock" if re.search(r"\b(shares|securities|stock|fmv)\b", low) else "charity_cash"
            suggested_deductions.append(
                {"category": cat, "label": f"Charitable Gift ({issuer})", "recipient": issuer, "amount_usd": abs(amt), "receipt_verified": True}
            )
    elif form_type == "NYC-DOF-Notice":
        dof_val = _find_money_near(
            scrubbed_text,
            [rf"(?:market\s+value|estimated\s+market\s+value|dof\s+value)[^\d$\n]{{0,30}}{money_re}"],
        )
        if dof_val:
            notes.append(f"Detected NYC DOF Market Value: ${dof_val:,.0f}")

    return {
        "form_type": form_type,
        "tax_year": tax_year,
        "issuer": issuer or "Tax Document",
        "suggested_income": suggested_income,
        "suggested_deductions": suggested_deductions,
        "notes": "; ".join(notes),
        "extractor_mode": "local_regex",
    }
