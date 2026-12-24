from __future__ import annotations

from gateway.app.services.domain_tools import (
    calc_break_even,
    calc_container_utilization,
    calc_demurrage,
    calc_eoq,
    calc_financial_ratios,
    calc_freight_chargeable_weight,
    calc_income_statement,
    calc_landed_cost,
    calc_safety_stock,
    calc_saudi_vat,
    calc_variance_analysis,
    detect_and_run_verified_calculations,
)


def test_four_branch_income_statement_exact_decimal():
    branches = [
        {"branch": "Jeddah", "revenue": "4,000,000", "cogs": "1,600,000", "opex": "600,000", "payroll": "800,000", "units": "1200"},
        {"branch": "Riyadh", "revenue": "3,000,000", "cogs": "1,200,000", "opex": "450,000", "payroll": "600,000", "units": "850"},
        {"branch": "Dammam", "revenue": "2,000,000", "cogs": "800,000", "opex": "300,000", "payroll": "400,000", "units": "600"},
        {"branch": "Yanbu", "revenue": "1,000,000", "cogs": "400,000", "opex": "150,000", "payroll": "200,000", "units": "350"},
    ]
    res = calc_income_statement(branches)
    t = res["totals"]
    assert t["revenue"] == "10000000.00"
    assert t["total_costs"] == "7500000.00"
    assert t["net_profit"] == "2500000.00"
    assert t["net_margin_pct"] == "25.00"
    assert t["units"] == "3000"
    assert res["top_branch_by_profit"] == "Jeddah"


def test_saudi_vat_ratios_variance_and_breakeven():
    vat_ex = calc_saudi_vat(1000, 15, inclusive=False)
    assert vat_ex["vat_amount"] == "150.00"
    assert vat_ex["gross_total"] == "1150.00"

    vat_in = calc_saudi_vat(1150, 15, inclusive=True)
    assert vat_in["net_amount"] == "1000.00"
    assert vat_in["vat_amount"] == "150.00"

    ratios = calc_financial_ratios(
        current_assets=500000,
        current_liabilities=250000,
        inventory=100000,
        total_debt=300000,
        equity=600000,
        revenue=1000000,
        cogs=600000,
        net_income=150000,
    )
    assert ratios["current_ratio"] == "2.00"
    assert ratios["quick_ratio"] == "1.60"
    assert ratios["debt_to_equity"] == "0.50"
    assert ratios["roe_pct"] == "25.00"
    assert ratios["net_margin_pct"] == "15.00"

    var = calc_variance_analysis(budget=100000, actual=110000)
    assert var["variance"] == "10000.00"
    assert var["variance_pct"] == "10.00"
    assert var["status"] == "favorable"

    be = calc_break_even(fixed_costs=100000, price_per_unit=50, variable_cost_per_unit=30)
    assert be["break_even_units"] == "5000"
    assert be["break_even_revenue"] == "250000.00"


def test_logistics_and_supply_chain_tools():
    eoq = calc_eoq(annual_demand=10000, ordering_cost=200, holding_cost=4)
    assert eoq["eoq_units"] == "1000.00"
    assert eoq["orders_per_year"] == "10.00"

    ss = calc_safety_stock(max_daily_demand=120, avg_daily_demand=80, max_lead_time=10, avg_lead_time=7)
    assert ss["safety_stock_units"] == "640.00"
    assert ss["reorder_point_units"] == "1200.00"

    air = calc_freight_chargeable_weight(120, 100, 100, 150, mode="air")
    assert air["cbm"] == "1.2000"
    assert air["volumetric_weight_kg"] == "200.00"
    assert air["chargeable_weight_kg"] == "200.00"

    sea = calc_freight_chargeable_weight(120, 100, 100, 150, mode="sea")
    assert sea["volumetric_weight_kg"] == "1200.00"
    assert sea["chargeable_weight_kg"] == "1200.00"

    cont = calc_container_utilization(cargo_cbm=30, cargo_weight_kg=14100, container_type="20GP")
    assert cont["volume_utilization_pct"] == "90.36"
    assert cont["weight_utilization_pct"] == "50.00"
    assert cont["fits"] is True

    lc = calc_landed_cost(
        fob_value=100000, freight=10000, insurance=2000, customs_duty_pct=5, clearance_fees=2400, vat_pct=15, units=1000
    )
    assert lc["cif_value"] == "112000.00"
    assert lc["customs_duty"] == "5600.00"
    assert lc["vat_amount"] == "18000.00"
    assert lc["total_landed_cost"] == "138000.00"
    assert lc["unit_landed_cost"] == "138.00"

    dem = calc_demurrage(free_days=7, actual_days=12, daily_rate=350, quantity=2)
    assert dem["chargeable_days"] == "5"
    assert dem["total_demurrage"] == "3500.00"


def test_table_auto_detection_injects_verified_xml():
    table_text = (
        "Branch | Revenue | COGS | OpEx | Payroll | Units\n"
        "Jeddah | 4,000,000 | 1,600,000 | 600,000 | 800,000 | 1200\n"
        "Riyadh | 3,000,000 | 1,200,000 | 450,000 | 600,000 | 850\n"
    )
    tools, results, xml = detect_and_run_verified_calculations(table_text)
    assert "income_statement" in tools
    assert "<VERIFIED_CALCULATIONS" in xml
    assert "7,000,000.00" in xml
    assert results["income_statement"]["totals"]["net_profit"] == "1750000.00"
