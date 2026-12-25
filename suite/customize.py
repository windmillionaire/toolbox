"""Privacy-safe CSV structural inspection and custom parser hook verification."""

from __future__ import annotations

import csv
import importlib.util
import io
import re
from collections import Counter
from pathlib import Path
from typing import Any

_DATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("YYYY-MM-DD", re.compile(r"^\d{4}-\d{2}-\d{2}$")),
    ("MM/DD/YYYY", re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")),
    ("MM/DD/YY", re.compile(r"^\d{1,2}/\d{1,2}/\d{2}$")),
    ("MM-DD-YYYY", re.compile(r"^\d{1,2}-\d{1,2}-\d{4}$")),
    ("YYYY/MM/DD", re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$")),
)

_ENUM_HEADER_HINTS = frozenset(
    {"type", "status", "action", "details", "category", "transaction type", "account type"}
)
_NUMERIC_RE = re.compile(r"^\(?[+-]?\$?\s*[\d,]+(?:\.\d+)?\)?$")


def _norm_header(h: str | None) -> str:
    return re.sub(r"\s+", " ", str(h or "").lstrip("\ufeff").strip().lower())


def _detect_spending_dialect(cols: set[str]) -> str:
    if {"transaction date", "post date", "description", "amount"}.issubset(cols):
        return "chase_credit_card"
    if {"details", "posting date", "description", "amount"}.issubset(cols):
        return "chase_checking"
    if {"posting date", "description", "debit", "credit"}.issubset(cols):
        return "chase_checking"
    if {"date", "description", "withdrawal", "deposit"}.issubset(cols):
        return "schwab_checking"
    if {"date", "action", "description", "amount"}.issubset(cols) and (
        "symbol" in cols or "fees & comm" in cols
    ):
        return "schwab_brokerage_cash"
    has_date = bool(cols & {"date", "tx date", "transaction date", "posting date", "post date"})
    has_desc = bool(cols & {"description", "merchant", "payee", "name", "memo", "details"})
    has_amt = (
        ("amount" in cols)
        or {"debit", "credit"}.issubset(cols)
        or {"withdrawal", "deposit"}.issubset(cols)
    )
    if has_date and has_desc and has_amt:
        return "generic_csv"
    return "unrecognized"


def _detect_giving_dialect(cols: set[str]) -> str:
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
        return "schwab_daf_grants"
    if "fair market value" in cols or (
        bool(cols & {"contribution date", "date received", "requested date", "date"})
        and bool(cols & {"asset source", "contribution type", "asset description", "asset type"})
        and bool(cols & {"fair market value", "amount", "value", "contribution amount"})
    ):
        return "schwab_daf_contributions"
    if bool(cols & {"symbol", "pool", "investment pool"}) and bool(
        cols & {"mkt val (market value)", "market value", "current value", "total value"}
    ):
        return "schwab_daf_positions"
    if {"date", "action", "description"}.issubset(cols) and ("symbol" in cols or "quantity" in cols):
        return "schwab_brokerage_daf_transfers"
    return "unrecognized"


def _detect_portfolio_match(cols: set[str]) -> bool:
    has_sym = bool(cols & {"symbol", "ticker", "cusip", "security"})
    has_val = bool(
        cols
        & {
            "current value",
            "market value",
            "total value",
            "value",
            "mkt val (market value)",
            "quantity",
            "shares",
        }
    )
    return has_sym and has_val


def _parse_sign(raw: str) -> str | None:
    s = raw.strip()
    if not s or not _NUMERIC_RE.match(s):
        return None
    if s.startswith("(") and s.endswith(")"):
        return "negative_parens"
    if s.startswith("-"):
        return "negative"
    cleaned = re.sub(r"[^0-9.]", "", s)
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val == 0:
        return "zero"
    return "positive"


def inspect_csv_structure(csv_path: Path, *, max_scan_rows: int = 500) -> dict[str, Any]:
    """Inspect a local CSV file and return ONLY structural metadata (zero PII or financial rows).

    Never emits merchant names, descriptions, account numbers, tickers, or dollar figures.
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    raw_bytes = csv_path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    all_rows = [r for r in reader if any(str(c or "").strip() for c in r)]
    if not all_rows:
        return {"ok": False, "error": "CSV file is empty."}

    # Locate the first plausible header row in the first 15 lines
    header_idx = 0
    best_score = -1
    header_keywords = {
        "date",
        "transaction date",
        "post date",
        "posting date",
        "description",
        "merchant",
        "payee",
        "amount",
        "debit",
        "credit",
        "withdrawal",
        "deposit",
        "symbol",
        "ticker",
        "quantity",
        "shares",
        "market value",
        "current value",
        "action",
        "category",
        "requested date",
        "charity name",
        "fair market value",
        "asset source",
        "asset description",
        "mkt val (market value)",
    }
    for idx, row in enumerate(all_rows[:15]):
        norm_cells = [_norm_header(c) for c in row if str(c or "").strip()]
        if len(norm_cells) < 2:
            continue
        score = sum(1 for c in norm_cells if c in header_keywords)
        if score > best_score:
            best_score = score
            header_idx = idx

    raw_headers = [str(c or "").strip() for c in all_rows[header_idx]]
    norm_headers = [_norm_header(c) for c in raw_headers]
    cols_set = {h for h in norm_headers if h}
    data_rows = all_rows[header_idx + 1 :]
    sampled = data_rows[:max_scan_rows]

    trailing_comma_rows = sum(1 for r in sampled if len(r) > len(raw_headers))
    date_formats: Counter[str] = Counter()
    amount_columns: dict[str, dict[str, int]] = {}
    enum_samples: dict[str, list[str]] = {}

    for col_i, h in enumerate(norm_headers):
        if not h:
            continue
        values = [r[col_i].strip() for r in sampled if col_i < len(r) and r[col_i].strip()]
        if not values:
            continue

        # Date format detection
        if "date" in h:
            for v in values:
                matched = False
                for fmt_name, rx in _DATE_PATTERNS:
                    if rx.match(v):
                        date_formats[fmt_name] += 1
                        matched = True
                        break
                if not matched:
                    date_formats["other"] += 1

        # Amount sign/shape detection (counts only — never values!)
        if any(tok in h for tok in ("amount", "debit", "credit", "withdrawal", "deposit", "value", "price", "fee")):
            sign_counts: Counter[str] = Counter()
            for v in values:
                sig = _parse_sign(v)
                if sig:
                    sign_counts[sig] += 1
            if sign_counts:
                amount_columns[h] = dict(sign_counts)

        # Low-cardinality safe enum columns ONLY (e.g., Status, Type, Action, Category)
        if h in _ENUM_HEADER_HINTS:
            distinct = sorted({v[:40] for v in values if len(v) <= 40 and not re.search(r"\d{4,}", v)})
            if 1 <= len(distinct) <= 25:
                enum_samples[h] = distinct

    if {"debit", "credit"}.issubset(cols_set):
        amount_layout = "split_debit_credit"
    elif {"withdrawal", "deposit"}.issubset(cols_set):
        amount_layout = "split_withdrawal_deposit"
    elif "amount" in cols_set:
        amount_layout = "single_signed"
    else:
        amount_layout = "other"

    spending_dialect = _detect_spending_dialect(cols_set)
    portfolio_match = _detect_portfolio_match(cols_set)
    giving_dialect = _detect_giving_dialect(cols_set)

    return {
        "ok": True,
        "has_utf8_bom": has_bom,
        "preamble_row_count": header_idx,
        "header_row_index": header_idx,
        "total_data_rows": len(data_rows),
        "column_count": len(raw_headers),
        "headers": raw_headers,
        "normalized_headers": norm_headers,
        "trailing_comma_rows": trailing_comma_rows,
        "detected_date_formats": dict(date_formats),
        "amount_layout": amount_layout,
        "amount_column_sign_counts": amount_columns,
        "enum_column_values": enum_samples,
        "builtin_matches": {
            "spending_tracker": spending_dialect,
            "portfolio_planner_csv_like": portfolio_match,
            "giving_planner": giving_dialect,
        },
        "needs_custom_spending_parser": spending_dialect in {"generic_csv", "unrecognized"},
    }


def validate_custom_hooks(root_dir: Path, *, app_key: str | None = None) -> dict[str, Any]:
    """Validate optional drop-in custom parser modules under apps/*/data/."""
    root = root_dir.resolve()
    targets: list[tuple[str, Path, tuple[str, ...]]] = [
        (
            "spending",
            root / "apps" / "spending-tracker" / "data" / "custom_parsers.py",
            ("CUSTOM_CSV_DIALECTS", "CUSTOM_TRANSFER_PATTERNS", "CUSTOM_MERCHANT_HINTS", "CUSTOM_NOISE_PREFIXES"),
        ),
        (
            "portfolio",
            root / "apps" / "portfolio-planner" / "data" / "custom_broker_parsers.py",
            ("CUSTOM_BROKER_CSV_PARSERS",),
        ),
        (
            "giving",
            root / "apps" / "giving-planner" / "data" / "custom_parsers.py",
            ("CUSTOM_GIVING_DIALECTS", "CUSTOM_CSV_DIALECTS"),
        ),
    ]
    if app_key:
        targets = [t for t in targets if t[0] == app_key.strip().lower()]

    results: dict[str, Any] = {}
    all_ok = True
    for key, hook_path, allowed_exports in targets:
        if not hook_path.is_file():
            results[key] = {"status": "absent", "path": str(hook_path), "exports": []}
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"toolbox_custom_{key}", hook_path)
            if spec is None or spec.loader is None:
                raise RuntimeError("Could not build import spec.")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            found_exports = [name for name in allowed_exports if hasattr(mod, name)]
            dialects_count = 0
            if hasattr(mod, "CUSTOM_CSV_DIALECTS"):
                dialects = mod.CUSTOM_CSV_DIALECTS
                if not isinstance(dialects, (list, tuple)):
                    raise TypeError("CUSTOM_CSV_DIALECTS must be a list/tuple of dialect dicts.")
                for entry in dialects:
                    if not isinstance(entry, dict) or not callable(entry.get("match")) or not callable(entry.get("parse_row")):
                        raise TypeError("Each CUSTOM_CSV_DIALECTS entry needs 'name', callable 'match', and callable 'parse_row'.")
                dialects_count = len(dialects)
            if hasattr(mod, "CUSTOM_BROKER_CSV_PARSERS"):
                parsers = mod.CUSTOM_BROKER_CSV_PARSERS
                if not isinstance(parsers, (list, tuple)) or not all(callable(fn) for fn in parsers):
                    raise TypeError("CUSTOM_BROKER_CSV_PARSERS must be a list/tuple of callables.")
                dialects_count = len(parsers)
            results[key] = {
                "status": "ok",
                "path": str(hook_path),
                "exports": found_exports,
                "parser_count": dialects_count,
            }
        except Exception as exc:  # noqa: BLE001
            all_ok = False
            results[key] = {"status": "error", "path": str(hook_path), "error": str(exc)}

    return {"ok": all_ok, "status": "ok" if all_ok else "error", "hooks": results}
