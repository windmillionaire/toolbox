from __future__ import annotations

from datetime import date
from typing import Any

# ── Tax-Year-Versioned Deterministic Rules (2025, 2026, 2027 Projected) ──────
#
# All arithmetic is pure Python with explicit per-year parameter tables:
# - Federal: Rev. Proc. 2024-40 (2025), Rev. Proc. 2025-32 + OBBBA (2026),
#   and 2027 projected ~2.5% inflation-indexed parameters.
# - California: FTB Schedule X/Y (2025 & 2026) + 1% Behavioral Health Services
#   Tax over $1M + uncapped CA SDI (1.2% in 2025, 1.3% in 2026+).
# - New York State & NYC: 2025 & 2026 lowered bottom brackets + Form IT-196
#   high-income itemized reduction + NYC resident brackets + NYC Non-Primary
#   Residence Property Surcharge (Pied-a-Terre tax, effective July 1, 2026).

Bracket = tuple[float, float]  # (upper_bound_exclusive_or_inf, rate)

INF = float("inf")

FEDERAL_RULES: dict[int, dict[str, Any]] = {
    2025: {
        "projected": False,
        "standard_deduction": {"single": 15000.0, "mfj": 30000.0, "hoh": 22500.0, "mfs": 15000.0},
        "salt_cap": {"single": 40000.0, "mfj": 40000.0, "hoh": 40000.0, "mfs": 20000.0},
        "salt_floor": {"single": 10000.0, "mfj": 10000.0, "hoh": 10000.0, "mfs": 5000.0},
        "salt_phaseout_start": {"single": 500000.0, "mfj": 500000.0, "hoh": 500000.0, "mfs": 250000.0},
        "salt_phaseout_rate": 0.30,
        "charitable_agi_floor_pct": 0.0,
        "itemized_top_rate_cap": None,
        "non_itemizer_charity_cap": {"single": 0.0, "mfj": 0.0, "hoh": 0.0, "mfs": 0.0},
        "niit_threshold": {"single": 200000.0, "mfj": 250000.0, "hoh": 200000.0, "mfs": 125000.0},
        "ordinary_brackets": {
            "single": [
                (11925.0, 0.10),
                (48475.0, 0.12),
                (103350.0, 0.22),
                (197300.0, 0.24),
                (250525.0, 0.32),
                (626350.0, 0.35),
                (INF, 0.37),
            ],
            "mfj": [
                (23850.0, 0.10),
                (96950.0, 0.12),
                (206700.0, 0.22),
                (394600.0, 0.24),
                (501050.0, 0.32),
                (751600.0, 0.35),
                (INF, 0.37),
            ],
            "hoh": [
                (17000.0, 0.10),
                (64850.0, 0.12),
                (103350.0, 0.22),
                (197300.0, 0.24),
                (250500.0, 0.32),
                (626350.0, 0.35),
                (INF, 0.37),
            ],
            "mfs": [
                (11925.0, 0.10),
                (48475.0, 0.12),
                (103350.0, 0.22),
                (197300.0, 0.24),
                (250525.0, 0.32),
                (375800.0, 0.35),
                (INF, 0.37),
            ],
        },
        "ltcg_brackets": {
            "single": [(48350.0, 0.0), (533400.0, 0.15), (INF, 0.20)],
            "mfj": [(96700.0, 0.0), (600050.0, 0.15), (INF, 0.20)],
            "hoh": [(64750.0, 0.0), (566700.0, 0.15), (INF, 0.20)],
            "mfs": [(48350.0, 0.0), (300000.0, 0.15), (INF, 0.20)],
        },
    },
    2026: {
        "projected": False,
        "standard_deduction": {"single": 16100.0, "mfj": 32200.0, "hoh": 24150.0, "mfs": 16100.0},
        "salt_cap": {"single": 40400.0, "mfj": 40400.0, "hoh": 40400.0, "mfs": 20200.0},
        "salt_floor": {"single": 10000.0, "mfj": 10000.0, "hoh": 10000.0, "mfs": 5000.0},
        "salt_phaseout_start": {"single": 505000.0, "mfj": 505000.0, "hoh": 505000.0, "mfs": 252500.0},
        "salt_phaseout_rate": 0.30,
        "charitable_agi_floor_pct": 0.005,
        "itemized_top_rate_cap": 0.35,
        "non_itemizer_charity_cap": {"single": 1000.0, "mfj": 2000.0, "hoh": 1000.0, "mfs": 1000.0},
        "niit_threshold": {"single": 200000.0, "mfj": 250000.0, "hoh": 200000.0, "mfs": 125000.0},
        "ordinary_brackets": {
            "single": [
                (12400.0, 0.10),
                (50400.0, 0.12),
                (105700.0, 0.22),
                (201775.0, 0.24),
                (256225.0, 0.32),
                (640600.0, 0.35),
                (INF, 0.37),
            ],
            "mfj": [
                (24800.0, 0.10),
                (100800.0, 0.12),
                (211400.0, 0.22),
                (403550.0, 0.24),
                (512450.0, 0.32),
                (768700.0, 0.35),
                (INF, 0.37),
            ],
            "hoh": [
                (17700.0, 0.10),
                (67450.0, 0.12),
                (105700.0, 0.22),
                (201775.0, 0.24),
                (256200.0, 0.32),
                (640600.0, 0.35),
                (INF, 0.37),
            ],
            "mfs": [
                (12400.0, 0.10),
                (50400.0, 0.12),
                (105700.0, 0.22),
                (201775.0, 0.24),
                (256225.0, 0.32),
                (384350.0, 0.35),
                (INF, 0.37),
            ],
        },
        "ltcg_brackets": {
            "single": [(49450.0, 0.0), (545500.0, 0.15), (INF, 0.20)],
            "mfj": [(98900.0, 0.0), (613700.0, 0.15), (INF, 0.20)],
            "hoh": [(66200.0, 0.0), (579600.0, 0.15), (INF, 0.20)],
            "mfs": [(49450.0, 0.0), (306850.0, 0.15), (INF, 0.20)],
        },
    },
    2027: {
        "projected": True,
        "standard_deduction": {"single": 16500.0, "mfj": 33000.0, "hoh": 24750.0, "mfs": 16500.0},
        "salt_cap": {"single": 40804.0, "mfj": 40804.0, "hoh": 40804.0, "mfs": 20402.0},
        "salt_floor": {"single": 10000.0, "mfj": 10000.0, "hoh": 10000.0, "mfs": 5000.0},
        "salt_phaseout_start": {"single": 510050.0, "mfj": 510050.0, "hoh": 510050.0, "mfs": 255025.0},
        "salt_phaseout_rate": 0.30,
        "charitable_agi_floor_pct": 0.005,
        "itemized_top_rate_cap": 0.35,
        "non_itemizer_charity_cap": {"single": 1000.0, "mfj": 2000.0, "hoh": 1000.0, "mfs": 1000.0},
        "niit_threshold": {"single": 200000.0, "mfj": 250000.0, "hoh": 200000.0, "mfs": 125000.0},
        "ordinary_brackets": {
            "single": [
                (12700.0, 0.10),
                (51650.0, 0.12),
                (108350.0, 0.22),
                (206800.0, 0.24),
                (262650.0, 0.32),
                (656600.0, 0.35),
                (INF, 0.37),
            ],
            "mfj": [
                (25400.0, 0.10),
                (103300.0, 0.12),
                (216700.0, 0.22),
                (413600.0, 0.24),
                (525300.0, 0.32),
                (787900.0, 0.35),
                (INF, 0.37),
            ],
            "hoh": [
                (18150.0, 0.10),
                (69150.0, 0.12),
                (108350.0, 0.22),
                (206800.0, 0.24),
                (262600.0, 0.32),
                (656600.0, 0.35),
                (INF, 0.37),
            ],
            "mfs": [
                (12700.0, 0.10),
                (51650.0, 0.12),
                (108350.0, 0.22),
                (206800.0, 0.24),
                (262650.0, 0.32),
                (393950.0, 0.35),
                (INF, 0.37),
            ],
        },
        "ltcg_brackets": {
            "single": [(50700.0, 0.0), (559150.0, 0.15), (INF, 0.20)],
            "mfj": [(101400.0, 0.0), (629050.0, 0.15), (INF, 0.20)],
            "hoh": [(67850.0, 0.0), (594100.0, 0.15), (INF, 0.20)],
            "mfs": [(50700.0, 0.0), (314525.0, 0.15), (INF, 0.20)],
        },
    },
}

CA_RULES: dict[int, dict[str, Any]] = {
    2025: {
        "standard_deduction": {"single": 5706.0, "mfj": 11412.0, "hoh": 11412.0, "mfs": 5706.0},
        "exemption_credit": {"single": 149.0, "mfj": 298.0, "hoh": 149.0, "mfs": 149.0},
        "itemized_phaseout_start": {"single": 252203.0, "mfj": 504411.0, "hoh": 378310.0, "mfs": 252203.0},
        "sdi_rate": 0.012,
        "brackets": {
            "single": [
                (11079.0, 0.01),
                (26264.0, 0.02),
                (41452.0, 0.04),
                (57542.0, 0.06),
                (72724.0, 0.08),
                (371479.0, 0.093),
                (445771.0, 0.103),
                (742953.0, 0.113),
                (INF, 0.123),
            ],
            "mfj": [
                (22158.0, 0.01),
                (52528.0, 0.02),
                (82904.0, 0.04),
                (115084.0, 0.06),
                (145448.0, 0.08),
                (742958.0, 0.093),
                (891544.0, 0.103),
                (1485906.0, 0.113),
                (INF, 0.123),
            ],
        },
    },
    2026: {
        "standard_deduction": {"single": 5900.0, "mfj": 11800.0, "hoh": 11800.0, "mfs": 5900.0},
        "exemption_credit": {"single": 154.0, "mfj": 308.0, "hoh": 154.0, "mfs": 154.0},
        "itemized_phaseout_start": {"single": 260778.0, "mfj": 521561.0, "hoh": 391172.0, "mfs": 260778.0},
        "sdi_rate": 0.013,
        "brackets": {
            "single": [
                (11456.0, 0.01),
                (27157.0, 0.02),
                (42861.0, 0.04),
                (59498.0, 0.06),
                (75197.0, 0.08),
                (384109.0, 0.093),
                (460927.0, 0.103),
                (768213.0, 0.113),
                (INF, 0.123),
            ],
            "mfj": [
                (22912.0, 0.01),
                (54314.0, 0.02),
                (85722.0, 0.04),
                (118996.0, 0.06),
                (150394.0, 0.08),
                (768218.0, 0.093),
                (921854.0, 0.103),
                (1536426.0, 0.113),
                (INF, 0.123),
            ],
        },
    },
    2027: {
        "standard_deduction": {"single": 6080.0, "mfj": 12160.0, "hoh": 12160.0, "mfs": 6080.0},
        "exemption_credit": {"single": 158.0, "mfj": 316.0, "hoh": 158.0, "mfs": 158.0},
        "itemized_phaseout_start": {"single": 268600.0, "mfj": 537200.0, "hoh": 402900.0, "mfs": 268600.0},
        "sdi_rate": 0.013,
        "brackets": {
            "single": [
                (11800.0, 0.01),
                (27970.0, 0.02),
                (44150.0, 0.04),
                (61280.0, 0.06),
                (77450.0, 0.08),
                (395630.0, 0.093),
                (474750.0, 0.103),
                (791260.0, 0.113),
                (INF, 0.123),
            ],
            "mfj": [
                (23600.0, 0.01),
                (55940.0, 0.02),
                (88300.0, 0.04),
                (122560.0, 0.06),
                (154900.0, 0.08),
                (791260.0, 0.093),
                (949500.0, 0.103),
                (1582520.0, 0.113),
                (INF, 0.123),
            ],
        },
    },
}

NY_RULES: dict[int, dict[str, Any]] = {
    2025: {
        "standard_deduction": {"single": 8000.0, "mfj": 16050.0, "hoh": 11200.0, "mfs": 8000.0},
        "brackets": {
            "single": [
                (8500.0, 0.04),
                (11700.0, 0.045),
                (13900.0, 0.0525),
                (80650.0, 0.055),
                (215400.0, 0.06),
                (1077550.0, 0.0685),
                (5000000.0, 0.0965),
                (25000000.0, 0.103),
                (INF, 0.109),
            ],
            "mfj": [
                (17150.0, 0.04),
                (23600.0, 0.045),
                (27900.0, 0.0525),
                (161550.0, 0.055),
                (323200.0, 0.06),
                (2155350.0, 0.0685),
                (5000000.0, 0.0965),
                (25000000.0, 0.103),
                (INF, 0.109),
            ],
        },
    },
    2026: {
        "standard_deduction": {"single": 8000.0, "mfj": 16050.0, "hoh": 11200.0, "mfs": 8000.0},
        "brackets": {
            "single": [
                (8500.0, 0.039),
                (11700.0, 0.044),
                (13900.0, 0.0515),
                (80650.0, 0.054),
                (215400.0, 0.059),
                (1077550.0, 0.0685),
                (5000000.0, 0.0965),
                (25000000.0, 0.103),
                (INF, 0.109),
            ],
            "mfj": [
                (17150.0, 0.039),
                (23600.0, 0.044),
                (27900.0, 0.0515),
                (161550.0, 0.054),
                (323200.0, 0.059),
                (2155350.0, 0.0685),
                (5000000.0, 0.0965),
                (25000000.0, 0.103),
                (INF, 0.109),
            ],
        },
    },
    2027: {
        "standard_deduction": {"single": 8000.0, "mfj": 16050.0, "hoh": 11200.0, "mfs": 8000.0},
        "brackets": {
            "single": [
                (8500.0, 0.039),
                (11700.0, 0.044),
                (13900.0, 0.0515),
                (80650.0, 0.054),
                (215400.0, 0.059),
                (1077550.0, 0.0685),
                (5000000.0, 0.0965),
                (25000000.0, 0.103),
                (INF, 0.109),
            ],
            "mfj": [
                (17150.0, 0.039),
                (23600.0, 0.044),
                (27900.0, 0.0515),
                (161550.0, 0.054),
                (323200.0, 0.059),
                (2155350.0, 0.0685),
                (5000000.0, 0.0965),
                (25000000.0, 0.103),
                (INF, 0.109),
            ],
        },
    },
}

NYC_RESIDENT_BRACKETS: dict[str, list[Bracket]] = {
    "single": [
        (12000.0, 0.03078),
        (25000.0, 0.03762),
        (50000.0, 0.03819),
        (INF, 0.03876),
    ],
    "mfj": [
        (21600.0, 0.03078),
        (45000.0, 0.03762),
        (90000.0, 0.03819),
        (INF, 0.03876),
    ],
    "hoh": [
        (14400.0, 0.03078),
        (30000.0, 0.03762),
        (60000.0, 0.03819),
        (INF, 0.03876),
    ],
    "mfs": [
        (12000.0, 0.03078),
        (25000.0, 0.03762),
        (50000.0, 0.03819),
        (INF, 0.03876),
    ],
}


def _year_rules(table: dict[int, dict[str, Any]], tax_year: int) -> dict[str, Any]:
    if tax_year in table:
        return table[tax_year]
    if tax_year < min(table):
        return table[min(table)]
    return table[max(table)]


def _norm_status(raw: str | None) -> str:
    s = str(raw or "single").strip().lower()
    return s if s in {"single", "mfj", "hoh", "mfs"} else "single"


def _progressive_tax(taxable: float, brackets: list[Bracket]) -> tuple[float, float, list[dict[str, Any]]]:
    """Return (tax_usd, marginal_rate, per_bracket_breakdown)."""
    inc = max(0.0, float(taxable))
    prev = 0.0
    total = 0.0
    marginal = brackets[0][1] if brackets else 0.0
    slices: list[dict[str, Any]] = []
    for upper, rate in brackets:
        if inc <= prev:
            break
        span = min(inc, upper) - prev
        tax_here = span * rate
        total += tax_here
        marginal = rate
        slices.append(
            {
                "rate": rate,
                "lower": prev,
                "upper": None if upper == INF else upper,
                "taxable_usd": round(span, 2),
                "tax_usd": round(tax_here, 2),
                "headroom_usd": None if upper == INF else round(max(0.0, upper - inc), 2),
            }
        )
        prev = upper
    return round(total, 2), marginal, slices


def _stacked_ltcg_tax(ordinary_taxable: float, pref_taxable: float, ltcg_brackets: list[Bracket]) -> tuple[float, float, list[dict[str, Any]]]:
    """Stack LTCG + qualified dividends directly on top of ordinary taxable income."""
    pref = max(0.0, float(pref_taxable))
    if pref <= 0.0:
        return 0.0, 0.0, []
    cursor = max(0.0, float(ordinary_taxable))
    remaining = pref
    total = 0.0
    marginal = 0.0
    slices: list[dict[str, Any]] = []
    for upper, rate in ltcg_brackets:
        if remaining <= 0.0:
            break
        if cursor >= upper:
            continue
        room = upper - cursor
        used = min(remaining, room)
        tax_here = used * rate
        total += tax_here
        marginal = rate
        slices.append(
            {
                "rate": rate,
                "taxable_usd": round(used, 2),
                "tax_usd": round(tax_here, 2),
            }
        )
        cursor += used
        remaining -= used
    return round(total, 2), marginal, slices


def compute_nyc_pied_a_terre(
    *,
    tax_year: int,
    enabled: bool,
    property_class: str,
    dof_market_value_usd: float,
    exempt_reason: str,
) -> dict[str, Any]:
    """
    Compute the NYC Non-Primary Residence Property Surcharge (Pied-a-Terre Tax,
    effective July 1, 2026) on NYC DOF market value.
    """
    val = max(0.0, float(dof_market_value_usd or 0.0))
    prop_class = property_class if property_class in {"class2_condo_coop", "class1_home"} else "class2_condo_coop"
    exempt = exempt_reason if exempt_reason in {"none", "nyc_primary_resident", "family_primary", "long_term_lease"} else "none"

    rate = 0.0
    threshold = 1_000_000.0 if prop_class == "class2_condo_coop" else 5_000_000.0
    if prop_class == "class2_condo_coop":
        if val > 5_000_000.0:
            rate = 0.065
        elif val > 3_000_000.0:
            rate = 0.0525
        elif val >= 1_000_000.0:
            rate = 0.04
    else:
        if val > 25_000_000.0:
            rate = 0.013
        elif val > 15_000_000.0:
            rate = 0.0105
        elif val >= 5_000_000.0:
            rate = 0.008

    full_annual_if_taxable = round(val * rate, 2) if (enabled and tax_year >= 2026) else 0.0
    # Effective July 1, 2026 (NYC fiscal year FY2027 begins July 1, 2026 -> 6 months in calendar 2026)
    calendar_year_factor = 0.5 if tax_year == 2026 else (1.0 if tax_year >= 2027 else 0.0)
    applicable = enabled and tax_year >= 2026 and val >= threshold
    is_exempt = exempt != "none"
    annual_owed = 0.0 if (not applicable or is_exempt) else full_annual_if_taxable
    calendar_year_owed = round(annual_owed * calendar_year_factor, 2)
    annual_avoided = full_annual_if_taxable if (applicable and is_exempt) else 0.0

    return {
        "enabled": bool(enabled),
        "applicable": bool(applicable),
        "tax_year": tax_year,
        "property_class": prop_class,
        "dof_market_value_usd": round(val, 2),
        "threshold_usd": threshold,
        "rate_pct": round(rate * 100.0, 2),
        "exempt_reason": exempt,
        "is_exempt": bool(is_exempt),
        "full_annual_surcharge_usd": full_annual_if_taxable,
        "calendar_year_factor": calendar_year_factor,
        "calendar_year_owed_usd": calendar_year_owed,
        "annual_owed_usd": annual_owed,
        "annual_avoided_usd": annual_avoided,
    }


def _compute_day_split(move_date_str: str, tax_year: int, ca_days: int, ny_days: int) -> tuple[float, float, int, int]:
    """Derive clean (ca_ratio, ny_ratio, eff_ca_days, eff_ny_days) for part-year CA -> NY."""
    days_in_year = 366 if (tax_year % 4 == 0 and (tax_year % 100 != 0 or tax_year % 400 == 0)) else 365
    if ca_days > 0 or ny_days > 0:
        c = max(0, min(days_in_year, int(ca_days)))
        n = max(0, min(days_in_year, int(ny_days)))
        tot = max(1, c + n)
        return c / tot, n / tot, c, n

    if move_date_str:
        try:
            mv = date.fromisoformat(move_date_str[:10])
            if mv.year == tax_year:
                c = max(0, (mv - date(tax_year, 1, 1)).days)
                n = max(0, days_in_year - c)
                return c / days_in_year, n / days_in_year, c, n
        except ValueError:
            pass
    c = days_in_year // 2
    n = days_in_year - c
    return c / days_in_year, n / days_in_year, c, n


def compute_tax_return(
    *,
    profile: dict[str, Any],
    income_items: list[dict[str, Any]],
    deduction_items: list[dict[str, Any]],
    tax_payments: list[dict[str, Any]],
    giving_bridge: dict[str, Any] | None = None,
    spending_bridge: dict[str, Any] | None = None,
    side_entities: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Pure deterministic Federal + California + New York State + NYC 1040 calculator.
    """
    tax_year = int(profile.get("tax_year") or 2026)
    status = _norm_status(profile.get("filing_status"))
    residency_mode = str(profile.get("residency_mode") or "ca_full").strip().lower()
    if residency_mode not in {"ca_full", "ny_full", "part_year_ca_to_ny"}:
        residency_mode = "ca_full"
    nyc_resident = bool(profile.get("nyc_resident", True))
    move_date_str = str(profile.get("move_date") or "").strip()

    fed_r = _year_rules(FEDERAL_RULES, tax_year)
    ca_r = _year_rules(CA_RULES, tax_year)
    ny_r = _year_rules(NY_RULES, tax_year)

    # ── 1. Aggregate Income & State Sourcing ──────────────────────────────────
    ca_default_share, ny_default_share, eff_ca_days, eff_ny_days = (
        (1.0, 0.0, 365, 0)
        if residency_mode == "ca_full"
        else (0.0, 1.0, 0, 365)
        if residency_mode == "ny_full"
        else _compute_day_split(
            move_date_str,
            tax_year,
            int(profile.get("ca_days") or 0),
            int(profile.get("ny_days") or 0),
        )
    )

    inc_by_cat: dict[str, float] = {
        "w2": 0.0,
        "interest_bank": 0.0,
        "interest_treasury": 0.0,
        "div_ordinary": 0.0,
        "div_qualified": 0.0,
        "stcg": 0.0,
        "ltcg": 0.0,
        "ira_dist": 0.0,
        "other": 0.0,
    }
    fed_wh = 0.0
    ca_wh = 0.0
    ny_wh = 0.0
    nyc_wh = 0.0
    ca_w2_wages = 0.0
    ca_sourced_income = 0.0
    ny_sourced_income = 0.0
    trailing_ca_income = 0.0

    for item in income_items:
        cat = str(item.get("category") or "other")
        if cat not in inc_by_cat:
            cat = "other"
        amt = float(item.get("amount_usd") or 0.0)
        inc_by_cat[cat] += amt
        fed_wh += max(0.0, float(item.get("fed_withheld_usd") or 0.0))
        ca_wh += max(0.0, float(item.get("ca_withheld_usd") or 0.0))
        ny_wh += max(0.0, float(item.get("ny_withheld_usd") or 0.0))
        nyc_wh += max(0.0, float(item.get("nyc_withheld_usd") or 0.0))

        # State-taxable portion (U.S. Treasury interest is exempt from both CA and NY!)
        state_amt = 0.0 if cat == "interest_treasury" else amt
        src = str(item.get("state_source") or "auto").strip().lower()
        ev_dt = str(item.get("event_date") or "").strip()

        if residency_mode == "ca_full":
            c_frac, n_frac = 1.0, 0.0
        elif residency_mode == "ny_full":
            if src == "trailing_ca":
                c_frac, n_frac = 1.0, 1.0  # Taxed by CA as CA-source & NY as resident (credit applies)
                trailing_ca_income += max(0.0, state_amt)
            else:
                c_frac, n_frac = 0.0, 1.0
        else:
            if src == "ca":
                c_frac, n_frac = 1.0, 0.0
            elif src == "ny":
                c_frac, n_frac = 0.0, 1.0
            elif src == "trailing_ca":
                c_frac, n_frac = 1.0, 1.0
                trailing_ca_income += max(0.0, state_amt)
            elif src == "auto" and move_date_str and ev_dt and len(ev_dt) >= 10:
                if ev_dt[:10] < move_date_str[:10]:
                    c_frac, n_frac = 1.0, 0.0
                else:
                    c_frac, n_frac = 0.0, 1.0
            else:
                c_frac, n_frac = ca_default_share, ny_default_share

        ca_sourced_income += state_amt * c_frac
        ny_sourced_income += state_amt * n_frac
        if cat == "w2":
            ca_w2_wages += max(0.0, amt) * c_frac

    # Capital gains / loss carryforward ($3,000 single/MFJ cap; $1,500 MFS)
    cap_loss_cf_in = max(0.0, float(profile.get("capital_loss_carryforward_usd") or 0.0))
    net_stcg = inc_by_cat["stcg"]
    net_ltcg = inc_by_cat["ltcg"]
    raw_net_cap = net_stcg + net_ltcg - cap_loss_cf_in
    cap_loss_limit = 1500.0 if status == "mfs" else 3000.0

    if raw_net_cap < 0.0:
        taxable_cap_net = max(raw_net_cap, -cap_loss_limit)
        next_cap_loss_cf = round(max(0.0, abs(raw_net_cap) - cap_loss_limit), 2)
        taxable_ltcg_pref = 0.0
        taxable_stcg_ord = taxable_cap_net  # negative offset against ordinary income
    else:
        taxable_cap_net = raw_net_cap
        next_cap_loss_cf = 0.0
        # Carryforward & short-term loss offset LTCG cleanly
        if net_stcg - cap_loss_cf_in >= 0.0:
            taxable_stcg_ord = net_stcg - cap_loss_cf_in
            taxable_ltcg_pref = max(0.0, net_ltcg)
        else:
            rem_loss = abs(net_stcg - cap_loss_cf_in)
            taxable_stcg_ord = 0.0
            taxable_ltcg_pref = max(0.0, net_ltcg - rem_loss)

    total_ordinary_gross = (
        inc_by_cat["w2"]
        + inc_by_cat["interest_bank"]
        + inc_by_cat["interest_treasury"]
        + inc_by_cat["div_ordinary"]
        + inc_by_cat["ira_dist"]
        + inc_by_cat["other"]
        + taxable_stcg_ord
    )
    pref_income = max(0.0, inc_by_cat["div_qualified"]) + max(0.0, taxable_ltcg_pref)
    gross_income = round(total_ordinary_gross + pref_income, 2)

    # ── 2. Deductions (Above-the-Line & Itemized) ─────────────────────────────
    ded_by_cat: dict[str, float] = {
        "state_income_tax": 0.0,
        "property_tax": 0.0,
        "mortgage_interest": 0.0,
        "charity_cash": 0.0,
        "charity_stock": 0.0,
        "hsa": 0.0,
        "other_above_line": 0.0,
        "other_itemized": 0.0,
    }
    charity_stock_basis = 0.0
    unverified_large_gifts: list[dict[str, Any]] = []

    for d in deduction_items:
        cat = str(d.get("category") or "other_itemized")
        if cat not in ded_by_cat:
            cat = "other_itemized"
        amt = max(0.0, float(d.get("amount_usd") or 0.0))
        ded_by_cat[cat] += amt
        if cat == "charity_stock" and d.get("cost_basis_usd") not in (None, ""):
            charity_stock_basis += max(0.0, float(d["cost_basis_usd"]))
        if cat in {"charity_cash", "charity_stock"} and amt >= 250.0 and not bool(d.get("receipt_verified")):
            unverified_large_gifts.append(
                {
                    "id": d.get("id"),
                    "label": d.get("label") or d.get("recipient") or "Charitable gift",
                    "amount_usd": round(amt, 2),
                }
            )

    above_the_line = round(ded_by_cat["hsa"] + ded_by_cat["other_above_line"], 2)
    fed_agi = round(max(0.0, gross_income - above_the_line), 2)

    # ── 3. Tax Payments (Estimated + Withholding) ─────────────────────────────
    est_paid = {"federal": 0.0, "ca": 0.0, "ny": 0.0, "nyc": 0.0}
    refunds = {"federal": 0.0, "ca": 0.0, "ny": 0.0, "nyc": 0.0}
    for p in tax_payments:
        jur = str(p.get("jurisdiction") or "federal").lower()
        if jur not in est_paid:
            jur = "federal"
        ptype = str(p.get("payment_type") or "estimated_q1").lower()
        amt = max(0.0, float(p.get("amount_usd") or 0.0))
        if ptype == "refund":
            refunds[jur] += amt
        else:
            est_paid[jur] += amt

    # State/local income taxes paid in tax year count toward Federal SALT deduction
    state_income_tax_paid = ded_by_cat["state_income_tax"]
    if state_income_tax_paid <= 0.0:
        # Auto-derive from state/NYC withholding + estimated payments if user didn't add a manual SALT row
        state_income_tax_paid = ca_wh + ny_wh + nyc_wh + est_paid["ca"] + est_paid["ny"] + est_paid["nyc"]
    raw_salt = round(state_income_tax_paid + ded_by_cat["property_tax"], 2)

    # 2025/2026+ SALT cap with MAGI phasedown
    salt_base_cap = fed_r["salt_cap"][status]
    salt_floor = fed_r["salt_floor"][status]
    salt_phase_start = fed_r["salt_phaseout_start"][status]
    salt_phase_rate = fed_r["salt_phaseout_rate"]
    salt_excess = max(0.0, fed_agi - salt_phase_start)
    effective_salt_cap = round(max(salt_floor, salt_base_cap - salt_phase_rate * salt_excess), 2)
    allowed_salt = round(min(raw_salt, effective_salt_cap), 2)
    salt_in_phaseout_zone = salt_excess > 0.0 and effective_salt_cap > salt_floor

    # Federal Charitable Deduction (with 2026+ OBBBA 0.5% AGI floor + 30%/60% AGI limits + carryforward)
    charity_cf_in = max(0.0, float(profile.get("charitable_carryforward_usd") or 0.0))
    total_charity_raw = round(ded_by_cat["charity_cash"] + ded_by_cat["charity_stock"] + charity_cf_in, 2)
    charity_floor_pct = float(fed_r["charitable_agi_floor_pct"] or 0.0)
    charity_floor_usd = round(fed_agi * charity_floor_pct, 2)
    charity_after_floor = max(0.0, total_charity_raw - charity_floor_usd)

    # Enforce 30% AGI cap on appreciated stock gifts and 60% AGI overall cap
    stock_cap = round(fed_agi * 0.30, 2)
    overall_cap = round(fed_agi * 0.60, 2)
    stock_allowed = min(ded_by_cat["charity_stock"], stock_cap)
    stock_excess_cf = max(0.0, ded_by_cat["charity_stock"] - stock_allowed)
    cash_plus_cf = ded_by_cat["charity_cash"] + charity_cf_in
    charity_before_floor_capped = min(overall_cap, stock_allowed + cash_plus_cf)
    overall_excess_cf = max(0.0, (stock_allowed + cash_plus_cf) - charity_before_floor_capped)
    fed_charity_deductible = round(min(charity_after_floor, max(0.0, charity_before_floor_capped - charity_floor_usd)), 2)
    next_charity_cf = round(stock_excess_cf + overall_excess_cf, 2)

    fed_itemized_pre_cap = round(
        allowed_salt + ded_by_cat["mortgage_interest"] + fed_charity_deductible + ded_by_cat["other_itemized"],
        2,
    )
    fed_std_ded = float(fed_r["standard_deduction"][status])

    # Non-itemizer cash charity deduction (2026+ OBBBA: $1,000 single / $2,000 MFJ)
    non_itemizer_charity = round(
        min(ded_by_cat["charity_cash"], float(fed_r["non_itemizer_charity_cap"][status])),
        2,
    )
    effective_std_plus = round(fed_std_ded + non_itemizer_charity, 2)

    # 2026+ OBBBA 35% marginal benefit cap on itemized deductions for 37% bracket filers
    ord_brackets = fed_r["ordinary_brackets"][status]
    bracket_37_start = ord_brackets[-2][0]  # 35% upper bound = start of 37% bracket
    itemized_cap_reduction = 0.0
    if fed_r["itemized_top_rate_cap"] is not None and fed_itemized_pre_cap > effective_std_plus:
        excess_over_37 = max(0.0, fed_agi - bracket_37_start)
        if excess_over_37 > 0.0:
            itemized_cap_reduction = round((2.0 / 37.0) * min(fed_itemized_pre_cap, excess_over_37), 2)

    fed_itemized_final = round(max(0.0, fed_itemized_pre_cap - itemized_cap_reduction), 2)
    fed_uses_itemized = fed_itemized_final > effective_std_plus
    fed_deduction_used = fed_itemized_final if fed_uses_itemized else effective_std_plus

    # ── 4. Federal Income Tax + NIIT + Additional Medicare ────────────────────
    fed_taxable = round(max(0.0, fed_agi - fed_deduction_used), 2)
    ord_taxable = round(max(0.0, fed_taxable - pref_income), 2)
    pref_taxable = round(max(0.0, fed_taxable - ord_taxable), 2)

    ord_tax, fed_marginal_ord, ord_slices = _progressive_tax(ord_taxable, ord_brackets)
    ltcg_tax, fed_marginal_ltcg, ltcg_slices = _stacked_ltcg_tax(
        ord_taxable, pref_taxable, fed_r["ltcg_brackets"][status]
    )

    niit_thresh = float(fed_r["niit_threshold"][status])
    net_investment_income = max(
        0.0,
        inc_by_cat["interest_bank"]
        + inc_by_cat["interest_treasury"]
        + inc_by_cat["div_ordinary"]
        + inc_by_cat["div_qualified"]
        + max(0.0, taxable_cap_net),
    )
    niit_base = min(net_investment_income, max(0.0, fed_agi - niit_thresh))
    niit_tax = round(niit_base * 0.038, 2)
    addl_medicare_tax = round(max(0.0, inc_by_cat["w2"] - niit_thresh) * 0.009, 2)

    fed_total_tax = round(ord_tax + ltcg_tax + niit_tax + addl_medicare_tax, 2)
    fed_effective_rate = round((fed_total_tax / fed_agi) * 100.0, 2) if fed_agi > 0 else 0.0

    # Headroom to next ordinary bracket
    next_bracket_headroom = None
    for s in ord_slices:
        if s["headroom_usd"] is not None:
            next_bracket_headroom = s["headroom_usd"]
    if not ord_slices:
        next_bracket_headroom = ord_brackets[0][0]

    # ── 5. California Tax (Form 540 / 540NR) ──────────────────────────────────
    ca_agi_worldwide = round(max(0.0, fed_agi - inc_by_cat["interest_treasury"]), 2)
    ca_std_ded = float(ca_r["standard_deduction"][status])
    # CA allows 50% AGI cash charity, 30% appreciated, NO federal 0.5% floor, NO SALT income tax, uncapped property tax
    ca_charity_allowed = round(
        min(ca_agi_worldwide * 0.50, ded_by_cat["charity_cash"] + charity_cf_in + min(ca_agi_worldwide * 0.30, ded_by_cat["charity_stock"])),
        2,
    )
    ca_itemized_raw = round(
        ded_by_cat["property_tax"] + ded_by_cat["mortgage_interest"] + ca_charity_allowed + ded_by_cat["other_itemized"],
        2,
    )
    ca_phase_start = float(ca_r["itemized_phaseout_start"][status])
    ca_itemized_cut = (
        round(min(0.80 * ca_itemized_raw, 0.06 * max(0.0, ca_agi_worldwide - ca_phase_start)), 2)
        if ca_agi_worldwide > ca_phase_start
        else 0.0
    )
    ca_itemized_net = round(max(0.0, ca_itemized_raw - ca_itemized_cut), 2)
    ca_uses_itemized = ca_itemized_net > ca_std_ded
    ca_ded_used = ca_itemized_net if ca_uses_itemized else ca_std_ded
    ca_taxable_worldwide = round(max(0.0, ca_agi_worldwide - ca_ded_used), 2)

    ca_bracket_key = "mfj" if status == "mfj" else "single"
    ca_base_tax_wy, ca_marginal, _ = _progressive_tax(ca_taxable_worldwide, ca_r["brackets"][ca_bracket_key])
    ca_mhst_wy = round(max(0.0, ca_taxable_worldwide - 1_000_000.0) * 0.01, 2)
    if ca_taxable_worldwide > 1_000_000.0:
        ca_marginal += 0.01
    ca_exemp_raw = float(ca_r["exemption_credit"][status])
    ca_exemp_steps = max(0, int((ca_agi_worldwide - ca_phase_start) // 2500)) if ca_agi_worldwide > ca_phase_start else 0
    ca_exemp_credit = round(max(0.0, ca_exemp_raw - ca_exemp_steps * 6.0), 2)
    ca_full_year_tax = round(max(0.0, ca_base_tax_wy + ca_mhst_wy - ca_exemp_credit), 2)

    if residency_mode == "ca_full":
        ca_source_ratio = 1.0
        ca_total_tax = ca_full_year_tax
        ca_form = "CA Form 540"
    elif residency_mode == "part_year_ca_to_ny":
        ca_source_ratio = (
            max(0.0, min(1.0, (ca_sourced_income - above_the_line * ca_default_share) / ca_agi_worldwide))
            if ca_agi_worldwide > 0
            else 0.0
        )
        ca_total_tax = round(ca_full_year_tax * ca_source_ratio, 2)
        ca_form = "CA Form 540NR (Part-Year)"
    else:
        ca_source_ratio = (
            max(0.0, min(1.0, trailing_ca_income / ca_agi_worldwide))
            if (trailing_ca_income > 0 and ca_agi_worldwide > 0)
            else 0.0
        )
        ca_total_tax = round(ca_full_year_tax * ca_source_ratio, 2)
        ca_form = "CA Form 540NR (Nonresident)" if ca_total_tax > 0 else "None"

    ca_sdi_info = round(ca_w2_wages * float(ca_r["sdi_rate"]), 2)

    # ── 6. New York State (IT-201 / IT-203) & NYC Resident Tax ────────────────
    ny_agi_worldwide = round(max(0.0, fed_agi - inc_by_cat["interest_treasury"]), 2)
    ny_std_ded = float(ny_r["standard_deduction"][status])
    ny_charity_base = round(ded_by_cat["charity_cash"] + ded_by_cat["charity_stock"] + charity_cf_in, 2)
    ny_non_charity_base = round(ded_by_cat["property_tax"] + ded_by_cat["mortgage_interest"] + ded_by_cat["other_itemized"], 2)
    ny_itemized_raw = round(ny_charity_base + ny_non_charity_base, 2)

    # NY Form IT-196 High-Income Itemized Deduction Limitation
    ny_tier1 = 200_000.0 if status == "mfj" else 100_000.0
    if ny_agi_worldwide > 10_000_000.0:
        ny_itemized_net = round(ny_charity_base * 0.25, 2)
    elif ny_agi_worldwide > 1_000_000.0:
        ny_itemized_net = round(ny_charity_base * 0.50, 2)
    elif ny_agi_worldwide > 525_000.0:
        ny_itemized_net = round(ny_itemized_raw * 0.50, 2)
    elif ny_agi_worldwide > 475_000.0:
        # Smooth phase between 25% cut and 50% cut
        extra_pct = 0.25 + 0.25 * ((ny_agi_worldwide - 475_000.0) / 50_000.0)
        ny_itemized_net = round(ny_itemized_raw * (1.0 - extra_pct), 2)
    elif ny_agi_worldwide > ny_tier1:
        frac = min(1.0, (ny_agi_worldwide - ny_tier1) / 50_000.0)
        ny_itemized_net = round(ny_itemized_raw * (1.0 - 0.25 * frac), 2)
    else:
        ny_itemized_net = ny_itemized_raw
    ny_itemized_cut = round(max(0.0, ny_itemized_raw - ny_itemized_net), 2)

    ny_uses_itemized = ny_itemized_net > ny_std_ded
    ny_ded_used = ny_itemized_net if ny_uses_itemized else ny_std_ded
    ny_taxable_worldwide = round(max(0.0, ny_agi_worldwide - ny_ded_used), 2)

    ny_bracket_key = "mfj" if status == "mfj" else "single"
    ny_base_tax_wy, ny_marginal, _ = _progressive_tax(ny_taxable_worldwide, ny_r["brackets"][ny_bracket_key])
    # NY Supplemental Tax Recapture for NYAGI > $107,650 (smoothly recaptures lower-bracket benefit)
    ny_recapture_wy = 0.0
    if ny_agi_worldwide > 107_650.0 and ny_taxable_worldwide > 0.0:
        flat_at_top = ny_taxable_worldwide * ny_marginal
        recap_frac = min(1.0, (ny_agi_worldwide - 107_650.0) / 50_000.0)
        ny_recapture_wy = round(max(0.0, (flat_at_top - ny_base_tax_wy) * recap_frac * 0.5), 2)
    ny_full_year_tax = round(ny_base_tax_wy + ny_recapture_wy, 2)

    nyc_full_year_tax, nyc_marginal, _ = _progressive_tax(ny_taxable_worldwide, NYC_RESIDENT_BRACKETS[status])

    if residency_mode == "ny_full":
        ny_source_ratio = 1.0
        ny_state_tax_gross = ny_full_year_tax
        nyc_tax = nyc_full_year_tax if nyc_resident else 0.0
        ny_form = "NY Form IT-201" + (" + NYC" if nyc_resident else "")
    elif residency_mode == "part_year_ca_to_ny":
        ny_source_ratio = (
            max(0.0, min(1.0, (ny_sourced_income - above_the_line * ny_default_share) / ny_agi_worldwide))
            if ny_agi_worldwide > 0
            else 0.0
        )
        ny_state_tax_gross = round(ny_full_year_tax * ny_source_ratio, 2)
        nyc_tax = round(nyc_full_year_tax * ny_source_ratio, 2) if nyc_resident else 0.0
        ny_form = "NY Form IT-203 (Part-Year)" + (" + NYC" if nyc_resident else "")
    else:
        ny_source_ratio = 0.0
        ny_state_tax_gross = 0.0
        nyc_tax = 0.0
        ny_form = "None"

    # Resident tax credit for any trailing CA-sourced income double-taxed during NY residency
    ny_resident_credit = 0.0
    if trailing_ca_income > 0.0 and ny_state_tax_gross > 0.0 and ny_agi_worldwide > 0.0:
        ny_on_trailing = round(ny_full_year_tax * (trailing_ca_income / ny_agi_worldwide), 2)
        ca_on_trailing = round(ca_full_year_tax * (trailing_ca_income / max(1.0, ca_agi_worldwide)), 2)
        ny_resident_credit = round(min(ny_on_trailing, ca_on_trailing, ny_state_tax_gross), 2)
    ny_state_tax = round(max(0.0, ny_state_tax_gross - ny_resident_credit), 2)

    # NYC Non-Primary Residence Property Surcharge (Pied-a-Terre Tax, effective July 1, 2026)
    nyc_pied = compute_nyc_pied_a_terre(
        tax_year=tax_year,
        enabled=bool(profile.get("nyc_pied_a_terre_enabled")),
        property_class=str(profile.get("nyc_property_class") or "class2_condo_coop"),
        dof_market_value_usd=float(profile.get("nyc_dof_market_value_usd") or 0.0),
        exempt_reason=str(profile.get("nyc_exempt_reason") or "none"),
    )

    # ── 7. Combined Totals, Payments & Safe Harbor ────────────────────────────
    state_income_tax_total = round(ca_total_tax + ny_state_tax + nyc_tax, 2)
    combined_income_tax = round(fed_total_tax + state_income_tax_total, 2)
    combined_effective_rate = round((combined_income_tax / fed_agi) * 100.0, 2) if fed_agi > 0 else 0.0

    # Active marginal state rate for current residency context
    active_state_marginal = (
        ca_marginal
        if residency_mode == "ca_full"
        else (ny_marginal + (nyc_marginal if nyc_resident else 0.0))
        if residency_mode == "ny_full"
        else round(ca_marginal * ca_default_share + (ny_marginal + (nyc_marginal if nyc_resident else 0.0)) * ny_default_share, 4)
    )
    combined_marginal_ord = round((fed_marginal_ord + active_state_marginal) * 100.0, 2)
    combined_marginal_ltcg = round(
        (fed_marginal_ltcg + (0.038 if fed_agi > niit_thresh else 0.0) + active_state_marginal) * 100.0,
        2,
    )

    fed_paid = round(fed_wh + est_paid["federal"] - refunds["federal"], 2)
    ca_paid = round(ca_wh + est_paid["ca"] - refunds["ca"], 2)
    ny_paid = round(ny_wh + nyc_wh + est_paid["ny"] + est_paid["nyc"] - refunds["ny"] - refunds["nyc"], 2)

    fed_balance_due = round(fed_total_tax - fed_paid, 2)
    ca_balance_due = round(ca_total_tax - ca_paid, 2)
    ny_total_tax = round(ny_state_tax + nyc_tax, 2)
    ny_balance_due = round(ny_total_tax - ny_paid, 2)
    total_balance_due = round(fed_balance_due + ca_balance_due + ny_balance_due, 2)

    prior_agi = max(0.0, float(profile.get("prior_year_fed_agi") or 0.0))
    prior_fed_tax = max(0.0, float(profile.get("prior_year_fed_tax") or 0.0))
    prior_ca_tax = max(0.0, float(profile.get("prior_year_ca_tax") or 0.0))
    prior_ny_tax = max(0.0, float(profile.get("prior_year_ny_tax") or 0.0))
    prior_mult = 1.10 if prior_agi > 150_000.0 else 1.00

    def _safe_harbor(curr_tax: float, prior_tax: float, paid: float, *, no_prior_over_1m: bool = False) -> dict[str, Any]:
        c90 = round(curr_tax * 0.90, 2)
        p_target = round(prior_tax * prior_mult, 2) if (prior_tax > 0 and not no_prior_over_1m) else None
        target = min(c90, p_target) if p_target is not None else c90
        shortfall = round(max(0.0, target - paid), 2)
        met = shortfall <= 1.0 or (curr_tax - paid) < 1000.0
        return {
            "current_90_usd": c90,
            "prior_target_usd": p_target,
            "required_usd": round(target, 2),
            "paid_usd": round(paid, 2),
            "shortfall_usd": shortfall,
            "met": met,
            "no_prior_rule_active": bool(no_prior_over_1m and prior_tax > 0),
        }

    safe_harbor = {
        "federal": _safe_harbor(fed_total_tax, prior_fed_tax, fed_paid),
        "ca": _safe_harbor(
            ca_total_tax,
            prior_ca_tax,
            ca_paid,
            no_prior_over_1m=(ca_agi_worldwide >= 1_000_000.0),
        ),
        "ny": _safe_harbor(ny_total_tax, prior_ny_tax, ny_paid),
    }

    # ── 8. Actionable Tax Alerts & Guardrails ─────────────────────────────────
    alerts: list[dict[str, str]] = []
    if salt_in_phaseout_zone:
        alerts.append(
            {
                "severity": "warn",
                "code": "salt_phaseout",
                "title": "Inside 2026+ SALT Cap Phase-Down Zone",
                "detail": (
                    f"MAGI (${fed_agi:,.0f}) exceeds ${salt_phase_start:,.0f}, reducing your federal SALT cap "
                    f"from ${salt_base_cap:,.0f} to ${effective_salt_cap:,.0f} (30¢ lost per extra $1 of income)."
                ),
            }
        )
    if charity_floor_usd > 0 and total_charity_raw > 0:
        alerts.append(
            {
                "severity": "info",
                "code": "charity_floor",
                "title": f"0.5% AGI Charitable Floor (${charity_floor_usd:,.0f})",
                "detail": (
                    f"Under {tax_year} rules, the first ${charity_floor_usd:,.0f} of itemized giving is non-deductible federally. "
                    "Multi-year DAF bunching avoids paying this haircut every year."
                ),
            }
        )
    if nyc_pied["applicable"] and not nyc_pied["is_exempt"]:
        alerts.append(
            {
                "severity": "warn",
                "code": "nyc_pied_a_terre",
                "title": f"NYC Non-Primary Residence Surcharge Active (${nyc_pied['annual_owed_usd']:,.0f}/yr)",
                "detail": (
                    f"At ${nyc_pied['dof_market_value_usd']:,.0f} DOF market value ({nyc_pied['rate_pct']:.2f}%), "
                    "establishing NYC primary residency exempts you going forward — file the NYC DOF primary-residence exemption once moved."
                ),
            }
        )
    if residency_mode == "part_year_ca_to_ny" and (eff_ca_days >= 175 or eff_ny_days >= 175):
        alerts.append(
            {
                "severity": "info",
                "code": "residency_183",
                "title": f"Part-Year Day Split: {eff_ca_days}d CA / {eff_ny_days}d NY",
                "detail": "Watch the 183-day statutory residency rule if you retain a permanent place of abode in either state after your domicile change.",
            }
        )
    if unverified_large_gifts:
        alerts.append(
            {
                "severity": "warn",
                "code": "missing_charity_receipt",
                "title": f"{len(unverified_large_gifts)} Gift(s) ≥ $250 Missing Written Receipt Check",
                "detail": "IRS requires a contemporaneous written acknowledgment for any single donation of $250 or more.",
            }
        )
    for ent in side_entities or []:
        etype = str(ent.get("entity_type") or "single_member_llc")
        gross_rev = float(ent.get("gross_revenue_usd") or 0.0)
        sp_inflows = float(((spending_bridge or {}).get("llc") or {}).get("gross_inflows_usd") or 0.0)
        eff_rev = max(gross_rev, sp_inflows)
        if etype == "multi_member_llc" and ent.get("tax_treatment") == "hobby_unreported":
            alerts.append(
                {
                    "severity": "danger",
                    "code": "multi_member_llc",
                    "title": f"{ent.get('name')}: Multi-Member LLC Penalty Risk",
                    "detail": "Multi-member LLCs default to Form 1065 partnership filings; review with a CPA.",
                }
            )
        elif eff_rev > 0.0 and ent.get("tax_treatment") == "hobby_unreported":
            alerts.append(
                {
                    "severity": "warn",
                    "code": "hobby_gross_receipts",
                    "title": f"{ent.get('name')}: Gross Receipts Detected (${eff_rev:,.2f})",
                    "detail": "Even if the LLC lost money overall, gross hobby receipts > $0 are reportable on Schedule 1 Line 8j.",
                }
            )
        if bool(ent.get("ca_nexus")) and str(ent.get("ca_568_status") or "pending") not in {"cancelled", "na"}:
            alerts.append(
                {
                    "severity": "warn",
                    "code": "ca_llc_800",
                    "title": f"{ent.get('name')}: CA $800 LLC Tax / Form 568 Applies Even at $0 Revenue",
                    "detail": "California does not prorate the $800 annual LLC tax. Formally cancel with CA SOS before Dec 31 to stop next year's bill.",
                }
            )
    if not safe_harbor["federal"]["met"]:
        alerts.append(
            {
                "severity": "warn",
                "code": "fed_safe_harbor",
                "title": f"Federal Safe-Harbor Shortfall: ${safe_harbor['federal']['shortfall_usd']:,.0f}",
                "detail": "Increase W-2 withholding or make an estimated tax payment to avoid underpayment penalties.",
            }
        )
    if ca_total_tax > 0 and not safe_harbor["ca"]["met"]:
        alerts.append(
            {
                "severity": "warn",
                "code": "ca_safe_harbor",
                "title": f"California Safe-Harbor Shortfall: ${safe_harbor['ca']['shortfall_usd']:,.0f}",
                "detail": "CA FTB uses a 30% / 40% / 0% / 30% quarterly schedule (and disallows prior-year safe harbor if CA AGI ≥ $1M).",
            }
        )
    if ny_total_tax > 0 and not safe_harbor["ny"]["met"]:
        alerts.append(
            {
                "severity": "warn",
                "code": "ny_safe_harbor",
                "title": f"NY / NYC Safe-Harbor Shortfall: ${safe_harbor['ny']['shortfall_usd']:,.0f}",
                "detail": "Split quarterly estimated payments to NY DTF for post-move income so you avoid NY underpayment penalties.",
            }
        )

    # ── 9. Bridge Reconciliation Notes ────────────────────────────────────────
    giving_bridge_delta = None
    if giving_bridge and giving_bridge.get("found"):
        gb_total = float(giving_bridge.get("total_deductible_giving_usd") or 0.0)
        giving_bridge_delta = round(gb_total - (ded_by_cat["charity_cash"] + ded_by_cat["charity_stock"]), 2)

    treasury_state_tax_saved = round(
        inc_by_cat["interest_treasury"] * active_state_marginal,
        2,
    )

    return {
        "tax_year": tax_year,
        "rules_projected": bool(fed_r["projected"]),
        "filing_status": status,
        "residency_mode": residency_mode,
        "nyc_resident": nyc_resident,
        "move_date": move_date_str,
        "day_split": {
            "ca_days": eff_ca_days,
            "ny_days": eff_ny_days,
            "ca_ratio": round(ca_source_ratio, 4),
            "ny_ratio": round(ny_source_ratio, 4),
        },
        "income": {
            **{k: round(v, 2) for k, v in inc_by_cat.items()},
            "gross_income_usd": gross_income,
            "above_the_line_usd": above_the_line,
            "fed_agi_usd": fed_agi,
            "ordinary_gross_usd": round(total_ordinary_gross, 2),
            "preferential_income_usd": round(pref_income, 2),
            "net_capital_gain_or_loss_usd": round(taxable_cap_net, 2),
            "capital_loss_cf_used_usd": round(cap_loss_cf_in, 2),
            "next_capital_loss_cf_usd": next_cap_loss_cf,
            "trailing_ca_income_usd": round(trailing_ca_income, 2),
            "treasury_state_tax_saved_usd": treasury_state_tax_saved,
        },
        "deductions": {
            **{k: round(v, 2) for k, v in ded_by_cat.items()},
            "state_income_tax_for_salt_usd": round(state_income_tax_paid, 2),
            "raw_salt_usd": raw_salt,
            "salt_base_cap_usd": salt_base_cap,
            "salt_phaseout_start_usd": salt_phase_start,
            "effective_salt_cap_usd": effective_salt_cap,
            "allowed_salt_usd": allowed_salt,
            "salt_in_phaseout_zone": salt_in_phaseout_zone,
            "total_charity_raw_usd": total_charity_raw,
            "charity_stock_basis_usd": round(charity_stock_basis, 2),
            "charity_floor_pct": round(charity_floor_pct * 100.0, 2),
            "charity_floor_usd": charity_floor_usd,
            "fed_charity_deductible_usd": fed_charity_deductible,
            "next_charity_cf_usd": next_charity_cf,
            "fed_standard_usd": fed_std_ded,
            "non_itemizer_charity_usd": non_itemizer_charity,
            "fed_itemized_pre_cap_usd": fed_itemized_pre_cap,
            "fed_itemized_35_cap_cut_usd": itemized_cap_reduction,
            "fed_itemized_final_usd": fed_itemized_final,
            "fed_uses_itemized": fed_uses_itemized,
            "fed_deduction_used_usd": fed_deduction_used,
            "fed_itemized_advantage_usd": round(fed_itemized_final - effective_std_plus, 2),
            "ca_standard_usd": ca_std_ded,
            "ca_itemized_raw_usd": ca_itemized_raw,
            "ca_itemized_cut_usd": ca_itemized_cut,
            "ca_itemized_net_usd": ca_itemized_net,
            "ca_uses_itemized": ca_uses_itemized,
            "ny_standard_usd": ny_std_ded,
            "ny_itemized_raw_usd": ny_itemized_raw,
            "ny_itemized_cut_usd": ny_itemized_cut,
            "ny_itemized_net_usd": ny_itemized_net,
            "ny_uses_itemized": ny_uses_itemized,
            "unverified_large_gifts": unverified_large_gifts,
            "giving_bridge_delta_usd": giving_bridge_delta,
        },
        "federal": {
            "taxable_income_usd": fed_taxable,
            "ordinary_taxable_usd": ord_taxable,
            "pref_taxable_usd": pref_taxable,
            "ordinary_tax_usd": ord_tax,
            "ltcg_tax_usd": ltcg_tax,
            "niit_tax_usd": niit_tax,
            "niit_threshold_usd": niit_thresh,
            "addl_medicare_tax_usd": addl_medicare_tax,
            "total_tax_usd": fed_total_tax,
            "withheld_usd": round(fed_wh, 2),
            "estimated_paid_usd": round(est_paid["federal"], 2),
            "paid_total_usd": fed_paid,
            "balance_due_usd": fed_balance_due,
            "marginal_ord_pct": round(fed_marginal_ord * 100.0, 2),
            "marginal_ltcg_pct": round((fed_marginal_ltcg + (0.038 if fed_agi > niit_thresh else 0.0)) * 100.0, 2),
            "effective_rate_pct": fed_effective_rate,
            "next_bracket_headroom_usd": round(next_bracket_headroom, 2) if next_bracket_headroom is not None else None,
            "ordinary_slices": ord_slices,
            "ltcg_slices": ltcg_slices,
        },
        "california": {
            "form": ca_form,
            "agi_worldwide_usd": ca_agi_worldwide,
            "taxable_worldwide_usd": ca_taxable_worldwide,
            "source_ratio": round(ca_source_ratio, 4),
            "base_tax_worldwide_usd": ca_base_tax_wy,
            "mhst_worldwide_usd": ca_mhst_wy,
            "exemption_credit_usd": ca_exemp_credit,
            "full_year_tax_usd": ca_full_year_tax,
            "total_tax_usd": ca_total_tax,
            "sdi_payroll_info_usd": ca_sdi_info,
            "withheld_usd": round(ca_wh, 2),
            "estimated_paid_usd": round(est_paid["ca"], 2),
            "paid_total_usd": ca_paid,
            "balance_due_usd": ca_balance_due,
            "marginal_rate_pct": round(ca_marginal * 100.0, 2),
        },
        "new_york": {
            "form": ny_form,
            "agi_worldwide_usd": ny_agi_worldwide,
            "taxable_worldwide_usd": ny_taxable_worldwide,
            "source_ratio": round(ny_source_ratio, 4),
            "state_full_year_tax_usd": ny_full_year_tax,
            "state_tax_gross_usd": ny_state_tax_gross,
            "resident_tax_credit_usd": ny_resident_credit,
            "state_tax_usd": ny_state_tax,
            "nyc_full_year_tax_usd": nyc_full_year_tax,
            "nyc_tax_usd": nyc_tax,
            "total_tax_usd": ny_total_tax,
            "withheld_usd": round(ny_wh + nyc_wh, 2),
            "estimated_paid_usd": round(est_paid["ny"] + est_paid["nyc"], 2),
            "paid_total_usd": ny_paid,
            "balance_due_usd": ny_balance_due,
            "state_marginal_pct": round(ny_marginal * 100.0, 2),
            "nyc_marginal_pct": round((nyc_marginal if nyc_resident else 0.0) * 100.0, 2),
            "combined_marginal_pct": round((ny_marginal + (nyc_marginal if nyc_resident else 0.0)) * 100.0, 2),
            "pied_a_terre": nyc_pied,
        },
        "summary": {
            "total_income_tax_usd": combined_income_tax,
            "total_state_income_tax_usd": state_income_tax_total,
            "total_paid_usd": round(fed_paid + ca_paid + ny_paid, 2),
            "total_balance_due_usd": total_balance_due,
            "nyc_pied_a_terre_calendar_usd": nyc_pied["calendar_year_owed_usd"],
            "grand_total_tax_incl_pied_usd": round(combined_income_tax + nyc_pied["calendar_year_owed_usd"], 2),
            "combined_effective_rate_pct": combined_effective_rate,
            "combined_marginal_ord_pct": combined_marginal_ord,
            "combined_marginal_ltcg_pct": combined_marginal_ltcg,
        },
        "safe_harbor": safe_harbor,
        "alerts": alerts,
    }


def simulate_daf_bunching(
    *,
    profile: dict[str, Any],
    income_items: list[dict[str, Any]],
    deduction_items: list[dict[str, Any]],
    tax_payments: list[dict[str, Any]],
    annual_giving_usd: float,
    bunch_years: int = 3,
    stock_basis_ratio: float = 0.25,
) -> dict[str, Any]:
    """
    Compare 3 multi-year charitable strategies deterministically:
      1. Even annual cash giving (paying the 0.5%-of-AGI floor every year).
      2. Bunch N years of appreciated stock into a DAF while a California resident.
      3. Bunch N years of appreciated stock into a DAF as an NYC resident.
    """
    n_years = max(2, min(5, int(bunch_years or 3)))
    ann = max(0.0, float(annual_giving_usd or 0.0))
    basis_pct = max(0.0, min(1.0, float(stock_basis_ratio)))
    total_gift = round(ann * n_years, 2)

    non_charity_deds = [
        d for d in deduction_items if d.get("category") not in {"charity_cash", "charity_stock"}
    ]

    def _run_case(residency: str, nyc_flag: bool, charity_cat: str, charity_amt: float) -> dict[str, Any]:
        p = {**profile, "residency_mode": residency, "nyc_resident": nyc_flag}
        deds = list(non_charity_deds)
        if charity_amt > 0:
            deds.append(
                {
                    "category": charity_cat,
                    "label": "Simulated Giving",
                    "amount_usd": charity_amt,
                    "cost_basis_usd": round(charity_amt * basis_pct, 2) if charity_cat == "charity_stock" else None,
                    "receipt_verified": True,
                }
            )
        return compute_tax_return(
            profile=p,
            income_items=income_items,
            deduction_items=deds,
            tax_payments=tax_payments,
        )

    # Zero-giving baseline for each residency so we measure exact incremental tax reduction
    zero_ca = _run_case("ca_full", False, "charity_cash", 0.0)
    zero_nyc = _run_case("ny_full", True, "charity_cash", 0.0)

    # Strategy 1: Annual cash giving (1 year in CA + remaining N-1 years in NYC, or current residency)
    even_ca_1y = _run_case("ca_full", False, "charity_cash", ann)
    even_nyc_1y = _run_case("ny_full", True, "charity_cash", ann)
    even_tax_saved = round(
        (zero_ca["summary"]["total_income_tax_usd"] - even_ca_1y["summary"]["total_income_tax_usd"])
        + (n_years - 1) * (zero_nyc["summary"]["total_income_tax_usd"] - even_nyc_1y["summary"]["total_income_tax_usd"]),
        2,
    )

    # Strategy 2: Bunch N years of appreciated stock into DAF in California
    bunch_ca = _run_case("ca_full", False, "charity_stock", total_gift)
    ca_ded_savings = round(zero_ca["summary"]["total_income_tax_usd"] - bunch_ca["summary"]["total_income_tax_usd"], 2)
    avoided_gain = round(total_gift * (1.0 - basis_pct), 2)
    ca_ltcg_rate = bunch_ca["summary"]["combined_marginal_ltcg_pct"] / 100.0
    ca_cap_gains_avoided = round(avoided_gain * ca_ltcg_rate, 2)
    ca_total_benefit = round(ca_ded_savings + ca_cap_gains_avoided, 2)

    # Strategy 3: Bunch N years of appreciated stock into DAF in NYC
    bunch_nyc = _run_case("ny_full", True, "charity_stock", total_gift)
    nyc_ded_savings = round(zero_nyc["summary"]["total_income_tax_usd"] - bunch_nyc["summary"]["total_income_tax_usd"], 2)
    nyc_ltcg_rate = bunch_nyc["summary"]["combined_marginal_ltcg_pct"] / 100.0
    nyc_cap_gains_avoided = round(avoided_gain * nyc_ltcg_rate, 2)
    nyc_total_benefit = round(nyc_ded_savings + nyc_cap_gains_avoided, 2)

    best = "bunch_ca" if ca_total_benefit >= nyc_total_benefit else "bunch_nyc"
    if even_tax_saved > max(ca_total_benefit, nyc_total_benefit):
        best = "annual_even"

    return {
        "annual_giving_usd": round(ann, 2),
        "bunch_years": n_years,
        "total_bunched_gift_usd": total_gift,
        "stock_basis_ratio": basis_pct,
        "embedded_gain_avoided_usd": avoided_gain,
        "strategies": [
            {
                "key": "annual_even",
                "label": f"Annual Cash Giving ({n_years} yrs)",
                "deduction_tax_saved_usd": even_tax_saved,
                "cap_gains_tax_avoided_usd": 0.0,
                "total_tax_benefit_usd": even_tax_saved,
                "charity_carryforward_usd": 0.0,
                "notes": "Pays the 0.5%-of-AGI federal floor every year and forfeits LTCG avoidance.",
            },
            {
                "key": "bunch_ca",
                "label": f"Bunch {n_years}x DAF Stock in California (Pre-Move)",
                "deduction_tax_saved_usd": ca_ded_savings,
                "cap_gains_tax_avoided_usd": ca_cap_gains_avoided,
                "total_tax_benefit_usd": ca_total_benefit,
                "charity_carryforward_usd": bunch_ca["deductions"]["next_charity_cf_usd"],
                "notes": (
                    f"Single 0.5% floor + CA itemized deduction (no NY IT-196 50% clawback); "
                    f"avoids ~{ca_ltcg_rate * 100:.1f}% Fed+CA LTCG on ${avoided_gain:,.0f} gain."
                ),
            },
            {
                "key": "bunch_nyc",
                "label": f"Bunch {n_years}x DAF Stock in NYC (Post-Move)",
                "deduction_tax_saved_usd": nyc_ded_savings,
                "cap_gains_tax_avoided_usd": nyc_cap_gains_avoided,
                "total_tax_benefit_usd": nyc_total_benefit,
                "charity_carryforward_usd": bunch_nyc["deductions"]["next_charity_cf_usd"],
                "notes": (
                    f"Single 0.5% floor + NY/NYC deduction (subject to NY IT-196 clawback); "
                    f"avoids ~{nyc_ltcg_rate * 100:.1f}% Fed+NY+NYC LTCG on ${avoided_gain:,.0f} gain."
                ),
            },
        ],
        "recommended_key": best,
        "ca_vs_nyc_delta_usd": round(ca_total_benefit - nyc_total_benefit, 2),
        "bunch_vs_annual_gain_usd": round(max(ca_total_benefit, nyc_total_benefit) - even_tax_saved, 2),
    }


def run_what_if_scenario(
    *,
    profile: dict[str, Any],
    income_items: list[dict[str, Any]],
    deduction_items: list[dict[str, Any]],
    tax_payments: list[dict[str, Any]],
    params: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic side-by-side comparison of baseline vs. custom What-If levers."""
    baseline = compute_tax_return(
        profile=profile,
        income_items=income_items,
        deduction_items=deduction_items,
        tax_payments=tax_payments,
    )

    p2 = dict(profile)
    if params.get("residency_mode") in {"ca_full", "ny_full", "part_year_ca_to_ny"}:
        p2["residency_mode"] = params["residency_mode"]
    if params.get("nyc_resident") is not None:
        p2["nyc_resident"] = bool(params["nyc_resident"])
    if params.get("move_date"):
        p2["move_date"] = str(params["move_date"])[:10]
        p2["ca_days"] = 0
        p2["ny_days"] = 0
    if params.get("nyc_exempt_reason") in {"none", "nyc_primary_resident", "family_primary", "long_term_lease"}:
        p2["nyc_exempt_reason"] = params["nyc_exempt_reason"]

    inc2 = list(income_items)
    ded2 = list(deduction_items)

    extra_ltcg = float(params.get("extra_ltcg_usd") or 0.0)
    extra_ltcg_source = str(params.get("extra_ltcg_source") or "auto")
    if extra_ltcg != 0.0:
        inc2.append(
            {
                "category": "ltcg",
                "label": "What-If Legacy Stock Sale",
                "amount_usd": extra_ltcg,
                "state_source": extra_ltcg_source,
            }
        )

    roth_conv = max(0.0, float(params.get("roth_conversion_usd") or 0.0))
    roth_source = str(params.get("roth_source") or "auto")
    if roth_conv > 0.0:
        inc2.append(
            {
                "category": "ira_dist",
                "label": "What-If Roth Conversion",
                "amount_usd": roth_conv,
                "state_source": roth_source,
            }
        )

    extra_daf_stock = max(0.0, float(params.get("extra_daf_stock_usd") or 0.0))
    if extra_daf_stock > 0.0:
        ded2.append(
            {
                "category": "charity_stock",
                "label": "What-If DAF Stock Gift",
                "amount_usd": extra_daf_stock,
                "receipt_verified": True,
            }
        )

    extra_charity_cash = max(0.0, float(params.get("extra_charity_cash_usd") or 0.0))
    if extra_charity_cash > 0.0:
        ded2.append(
            {
                "category": "charity_cash",
                "label": "What-If Cash Gift",
                "amount_usd": extra_charity_cash,
                "receipt_verified": True,
            }
        )

    scenario = compute_tax_return(
        profile=p2,
        income_items=inc2,
        deduction_items=ded2,
        tax_payments=tax_payments,
    )

    delta_fed = round(scenario["federal"]["total_tax_usd"] - baseline["federal"]["total_tax_usd"], 2)
    delta_ca = round(scenario["california"]["total_tax_usd"] - baseline["california"]["total_tax_usd"], 2)
    delta_ny = round(scenario["new_york"]["total_tax_usd"] - baseline["new_york"]["total_tax_usd"], 2)
    delta_pied = round(
        scenario["new_york"]["pied_a_terre"]["calendar_year_owed_usd"]
        - baseline["new_york"]["pied_a_terre"]["calendar_year_owed_usd"],
        2,
    )
    delta_total = round(
        scenario["summary"]["grand_total_tax_incl_pied_usd"]
        - baseline["summary"]["grand_total_tax_incl_pied_usd"],
        2,
    )
    delta_agi = round(scenario["income"]["fed_agi_usd"] - baseline["income"]["fed_agi_usd"], 2)
    incremental_eff = round((delta_total / delta_agi) * 100.0, 2) if delta_agi > 0 else None

    return {
        "baseline": baseline,
        "scenario": scenario,
        "deltas": {
            "fed_agi_usd": delta_agi,
            "federal_tax_usd": delta_fed,
            "ca_tax_usd": delta_ca,
            "ny_nyc_tax_usd": delta_ny,
            "nyc_pied_a_terre_usd": delta_pied,
            "total_tax_usd": delta_total,
            "incremental_effective_rate_pct": incremental_eff,
        },
    }
