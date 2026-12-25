from __future__ import annotations

from app.tax_engine import (
    compute_nyc_pied_a_terre,
    compute_tax_return,
    run_what_if_scenario,
    simulate_daf_bunching,
)


def test_2026_obbba_salt_cap_phasedown_and_charity_floor() -> None:
    # Single filer at $555,000 AGI -> $50,000 above $505,000 SALT phaseout start -> loses 30% ($15,000) of $40,400 cap -> $25,400
    profile = {"tax_year": 2026, "filing_status": "single", "residency_mode": "ca_full", "nyc_resident": False}
    income = [
        {"category": "w2", "label": "Salary", "amount_usd": 535_000.0, "fed_withheld_usd": 130_000.0, "ca_withheld_usd": 48_000.0},
        {"category": "interest_treasury", "label": "T-Bills", "amount_usd": 20_000.0},
    ]
    deductions = [
        {"category": "property_tax", "label": "Property Tax", "amount_usd": 15_000.0, "receipt_verified": True},
        {"category": "mortgage_interest", "label": "Mortgage", "amount_usd": 20_000.0, "receipt_verified": True},
        {"category": "charity_stock", "label": "DAF Stock", "amount_usd": 30_000.0, "cost_basis_usd": 7_500.0, "receipt_verified": True},
    ]
    res = compute_tax_return(profile=profile, income_items=income, deduction_items=deductions, tax_payments=[])

    assert res["income"]["fed_agi_usd"] == 555_000.0
    # SALT cap phased down from $40,400 by 30% * $50,000 = $15,000 -> $25,400
    assert res["deductions"]["effective_salt_cap_usd"] == 25_400.0
    assert res["deductions"]["allowed_salt_usd"] == 25_400.0
    assert res["deductions"]["salt_in_phaseout_zone"] is True
    # 0.5% AGI charitable floor = $2,775 -> $30,000 - $2,775 = $27,225
    assert res["deductions"]["charity_floor_usd"] == 2_775.0
    assert res["deductions"]["fed_charity_deductible_usd"] == 27_225.0
    # U.S. Treasury interest is excluded from CA AGI!
    assert res["california"]["agi_worldwide_usd"] == 535_000.0
    assert res["income"]["treasury_state_tax_saved_usd"] > 2_000.0
    # CA uncapped 1.3% SDI on CA wages
    assert res["california"]["sdi_payroll_info_usd"] == round(535_000.0 * 0.013, 2)


def test_2026_35_percent_top_bracket_itemized_cap() -> None:
    profile = {"tax_year": 2026, "filing_status": "single", "residency_mode": "ca_full"}
    income = [{"category": "w2", "label": "Exec Comp", "amount_usd": 750_000.0}]
    deductions = [
        {"category": "state_income_tax", "label": "CA Tax", "amount_usd": 70_000.0},
        {"category": "mortgage_interest", "label": "Mortgage", "amount_usd": 25_000.0},
        {"category": "charity_cash", "label": "Charity", "amount_usd": 40_000.0, "receipt_verified": True},
    ]
    res = compute_tax_return(profile=profile, income_items=income, deduction_items=deductions, tax_payments=[])
    assert res["deductions"]["fed_uses_itemized"] is True
    assert res["deductions"]["fed_itemized_35_cap_cut_usd"] > 0.0
    assert res["deductions"]["fed_itemized_final_usd"] < res["deductions"]["fed_itemized_pre_cap_usd"]


def test_part_year_ca_to_nyc_split_and_pied_a_terre_exemption() -> None:
    # 2026 CA resident with NYC condo ($1.25M DOF -> 4% = $50,000/yr; 2026 half-year = $25,000)
    pied_2026 = compute_nyc_pied_a_terre(
        tax_year=2026,
        enabled=True,
        property_class="class2_condo_coop",
        dof_market_value_usd=1_250_000.0,
        exempt_reason="none",
    )
    assert pied_2026["applicable"] is True
    assert pied_2026["rate_pct"] == 4.0
    assert pied_2026["annual_owed_usd"] == 50_000.0
    assert pied_2026["calendar_year_owed_usd"] == 25_000.0

    # 2027 NYC primary resident -> exempt ($0 owed, $50,000/yr avoided!)
    pied_2027 = compute_nyc_pied_a_terre(
        tax_year=2027,
        enabled=True,
        property_class="class2_condo_coop",
        dof_market_value_usd=1_250_000.0,
        exempt_reason="nyc_primary_resident",
    )
    assert pied_2027["is_exempt"] is True
    assert pied_2027["annual_owed_usd"] == 0.0
    assert pied_2027["annual_avoided_usd"] == 50_000.0

    # Part-year CA -> NYC split
    profile = {
        "tax_year": 2027,
        "filing_status": "single",
        "residency_mode": "part_year_ca_to_ny",
        "nyc_resident": True,
        "move_date": "2027-07-01",
        "nyc_pied_a_terre_enabled": True,
        "nyc_property_class": "class2_condo_coop",
        "nyc_dof_market_value_usd": 1_250_000.0,
        "nyc_exempt_reason": "nyc_primary_resident",
    }
    income = [
        {"category": "w2", "label": "CA Wages", "amount_usd": 180_000.0, "state_source": "ca"},
        {"category": "w2", "label": "NYC Wages", "amount_usd": 180_000.0, "state_source": "ny"},
    ]
    res = compute_tax_return(profile=profile, income_items=income, deduction_items=[], tax_payments=[])
    assert res["california"]["form"] == "CA Form 540NR (Part-Year)"
    assert res["new_york"]["form"] == "NY Form IT-203 (Part-Year) + NYC"
    assert abs(res["california"]["source_ratio"] - 0.5) < 0.01
    assert abs(res["new_york"]["source_ratio"] - 0.5) < 0.01
    assert res["california"]["total_tax_usd"] > 0
    assert res["new_york"]["state_tax_usd"] > 0
    assert res["new_york"]["nyc_tax_usd"] > 0
    assert res["new_york"]["pied_a_terre"]["calendar_year_owed_usd"] == 0.0


def test_hobby_llc_guardrails_and_daf_bunching_and_what_if() -> None:
    profile = {"tax_year": 2026, "filing_status": "single", "residency_mode": "ca_full", "nyc_resident": False}
    income = [
        {"category": "w2", "label": "Salary", "amount_usd": 380_000.0},
        {"category": "ltcg", "label": "LTCG", "amount_usd": 60_000.0},
    ]
    deductions = [
        {"category": "property_tax", "label": "Property", "amount_usd": 18_000.0},
        {"category": "mortgage_interest", "label": "Mortgage", "amount_usd": 22_000.0},
    ]
    entities = [
        {
            "name": "Hobby Studio LLC",
            "entity_type": "single_member_llc",
            "ca_nexus": True,
            "tax_treatment": "hobby_unreported",
            "gross_revenue_usd": 0.0,
            "ca_568_status": "pending",
        }
    ]
    res = compute_tax_return(
        profile=profile,
        income_items=income,
        deduction_items=deductions,
        tax_payments=[],
        side_entities=entities,
    )
    codes = {a["code"] for a in res["alerts"]}
    assert "ca_llc_800" in codes
    assert "hobby_gross_receipts" not in codes

    # Bunching appreciated stock into DAF beats annual cash giving
    bunch = simulate_daf_bunching(
        profile=profile,
        income_items=income,
        deduction_items=deductions,
        tax_payments=[],
        annual_giving_usd=25_000.0,
        bunch_years=3,
        stock_basis_ratio=0.25,
    )
    assert bunch["bunch_vs_annual_gain_usd"] > 10_000.0
    assert bunch["recommended_key"] in {"bunch_ca", "bunch_nyc"}

    # What-If DAF stock gift reduces tax
    wi = run_what_if_scenario(
        profile=profile,
        income_items=income,
        deduction_items=deductions,
        tax_payments=[],
        params={"extra_daf_stock_usd": 40_000.0},
    )
    assert wi["deltas"]["total_tax_usd"] < -10_000.0
