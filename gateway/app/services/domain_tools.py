from __future__ import annotations

import csv
import io
import math
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

_TWO = Decimal("0.01")
_FOUR = Decimal("0.0001")
_ZERO = Decimal("0")
_HUNDRED = Decimal("100")

CONTAINER_SPECS: dict[str, dict[str, Decimal]] = {
    "20GP": {"max_cbm": Decimal("33.2"), "max_payload_kg": Decimal("28200")},
    "40GP": {"max_cbm": Decimal("67.7"), "max_payload_kg": Decimal("26700")},
    "40HC": {"max_cbm": Decimal("76.3"), "max_payload_kg": Decimal("26500")},
}


def _d(val: Any, default: str = "0") -> Decimal:
    if val is None or val == "":
        return Decimal(default)
    if isinstance(val, Decimal):
        return val
    cleaned = str(val).strip()
    cleaned = cleaned.replace(",", "").replace("SAR", "").replace("USD", "").replace("ريال", "").replace("ر.س", "").replace("$", "").replace("%", "").strip()
    # Normalize Arabic-Indic digits
    ar_map = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
    cleaned = cleaned.translate(ar_map)
    if not cleaned:
        return Decimal(default)
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return Decimal(default)


def _r2(val: Decimal) -> Decimal:
    return val.quantize(_TWO, rounding=ROUND_HALF_UP)


def _r4(val: Decimal) -> Decimal:
    return val.quantize(_FOUR, rounding=ROUND_HALF_UP)


def calc_income_statement(branches: list[dict[str, Any]]) -> dict[str, Any]:
    """Exact Decimal per-branch and consolidated Income Statement."""
    rows: list[dict[str, Any]] = []
    tot_rev = _ZERO
    tot_cogs = _ZERO
    tot_opex = _ZERO
    tot_payroll = _ZERO
    tot_units = _ZERO

    for br in branches:
        name = str(br.get("branch") or br.get("name") or "Branch").strip()
        rev = _d(br.get("revenue"))
        cogs = _d(br.get("cogs"))
        opex = _d(br.get("opex"))
        payroll = _d(br.get("payroll"))
        units = _d(br.get("units"))
        total_costs = cogs + opex + payroll
        if total_costs == _ZERO and br.get("total_costs") not in (None, ""):
            total_costs = _d(br.get("total_costs"))
        gross_profit = rev - cogs
        net_profit = rev - total_costs
        gross_margin = (gross_profit / rev * _HUNDRED) if rev > _ZERO else _ZERO
        net_margin = (net_profit / rev * _HUNDRED) if rev > _ZERO else _ZERO

        tot_rev += rev
        tot_cogs += cogs
        tot_opex += opex
        tot_payroll += payroll
        tot_units += units

        rows.append(
            {
                "branch": name,
                "revenue": str(_r2(rev)),
                "cogs": str(_r2(cogs)),
                "opex": str(_r2(opex)),
                "payroll": str(_r2(payroll)),
                "total_costs": str(_r2(total_costs)),
                "gross_profit": str(_r2(gross_profit)),
                "net_profit": str(_r2(net_profit)),
                "gross_margin_pct": str(_r2(gross_margin)),
                "net_margin_pct": str(_r2(net_margin)),
                "units": str(int(units)) if units == units.to_integral_value() else str(_r2(units)),
            }
        )

    total_costs = sum((_d(r["total_costs"]) for r in rows), _ZERO)
    gross_profit = tot_rev - tot_cogs
    net_profit = tot_rev - total_costs
    gross_margin = (gross_profit / tot_rev * _HUNDRED) if tot_rev > _ZERO else _ZERO
    net_margin = (net_profit / tot_rev * _HUNDRED) if tot_rev > _ZERO else _ZERO

    top_profit = max(rows, key=lambda r: _d(r["net_profit"])) if rows else None
    top_margin = max(rows, key=lambda r: _d(r["net_margin_pct"])) if rows else None

    return {
        "tool": "income_statement",
        "branches": rows,
        "totals": {
            "revenue": str(_r2(tot_rev)),
            "cogs": str(_r2(tot_cogs)),
            "opex": str(_r2(tot_opex)),
            "payroll": str(_r2(tot_payroll)),
            "total_costs": str(_r2(total_costs)),
            "gross_profit": str(_r2(gross_profit)),
            "net_profit": str(_r2(net_profit)),
            "gross_margin_pct": str(_r2(gross_margin)),
            "net_margin_pct": str(_r2(net_margin)),
            "units": str(int(tot_units)) if tot_units == tot_units.to_integral_value() else str(_r2(tot_units)),
        },
        "top_branch_by_profit": top_profit["branch"] if top_profit else "",
        "top_branch_by_margin": top_margin["branch"] if top_margin else "",
    }


def calc_saudi_vat(amount: Any, rate: Any = 15, inclusive: bool = False) -> dict[str, Any]:
    amt = _d(amount)
    r = _d(rate, "15")
    factor = r / _HUNDRED
    if inclusive:
        net = amt / (Decimal("1") + factor)
        vat = amt - net
        gross = amt
    else:
        net = amt
        vat = amt * factor
        gross = amt + vat
    return {
        "tool": "saudi_vat",
        "inclusive": bool(inclusive),
        "rate_pct": str(_r2(r)),
        "net_amount": str(_r2(net)),
        "vat_amount": str(_r2(vat)),
        "gross_total": str(_r2(gross)),
    }


def calc_financial_ratios(
    *,
    current_assets: Any,
    current_liabilities: Any,
    inventory: Any = 0,
    total_debt: Any = 0,
    equity: Any = 0,
    revenue: Any = 0,
    cogs: Any = 0,
    net_income: Any = 0,
    total_assets: Any = None,
) -> dict[str, Any]:
    ca = _d(current_assets)
    cl = _d(current_liabilities)
    inv = _d(inventory)
    debt = _d(total_debt)
    eq = _d(equity)
    rev = _d(revenue)
    c = _d(cogs)
    ni = _d(net_income)
    ta = _d(total_assets) if total_assets is not None else (debt + eq)

    current_ratio = (ca / cl) if cl > _ZERO else _ZERO
    quick_ratio = ((ca - inv) / cl) if cl > _ZERO else _ZERO
    d_to_e = (debt / eq) if eq > _ZERO else _ZERO
    roe = (ni / eq * _HUNDRED) if eq > _ZERO else _ZERO
    roa = (ni / ta * _HUNDRED) if ta > _ZERO else _ZERO
    gross_margin = ((rev - c) / rev * _HUNDRED) if rev > _ZERO else _ZERO
    net_margin = (ni / rev * _HUNDRED) if rev > _ZERO else _ZERO

    return {
        "tool": "financial_ratios",
        "current_ratio": str(_r2(current_ratio)),
        "quick_ratio": str(_r2(quick_ratio)),
        "debt_to_equity": str(_r2(d_to_e)),
        "roe_pct": str(_r2(roe)),
        "roa_pct": str(_r2(roa)),
        "gross_margin_pct": str(_r2(gross_margin)),
        "net_margin_pct": str(_r2(net_margin)),
    }


def calc_variance_analysis(budget: Any, actual: Any) -> dict[str, Any]:
    b = _d(budget)
    a = _d(actual)
    var = a - b
    var_pct = (var / b * _HUNDRED) if b != _ZERO else _ZERO
    status = "favorable" if var > _ZERO else ("unfavorable" if var < _ZERO else "on_budget")
    return {
        "tool": "variance_analysis",
        "budget": str(_r2(b)),
        "actual": str(_r2(a)),
        "variance": str(_r2(var)),
        "variance_pct": str(_r2(var_pct)),
        "status": status,
    }


def calc_break_even(fixed_costs: Any, price_per_unit: Any, variable_cost_per_unit: Any) -> dict[str, Any]:
    fc = _d(fixed_costs)
    p = _d(price_per_unit)
    vc = _d(variable_cost_per_unit)
    cm = p - vc
    if cm <= _ZERO:
        raise ValueError("Contribution margin (price - variable cost) must be positive.")
    units = (fc / cm).to_integral_value(rounding=ROUND_HALF_UP)
    exact_units = fc / cm
    be_rev = exact_units * p
    return {
        "tool": "break_even",
        "contribution_margin": str(_r2(cm)),
        "break_even_units": str(int(units)),
        "break_even_units_exact": str(_r2(exact_units)),
        "break_even_revenue": str(_r2(be_rev)),
    }


def calc_eoq(annual_demand: Any, ordering_cost: Any, holding_cost: Any) -> dict[str, Any]:
    d = _d(annual_demand)
    s = _d(ordering_cost)
    h = _d(holding_cost)
    if d <= _ZERO or s <= _ZERO or h <= _ZERO:
        raise ValueError("Annual demand, ordering cost, and holding cost must all be > 0.")
    eoq = Decimal(str(math.sqrt(float((Decimal("2") * d * s) / h))))
    orders = d / eoq
    return {
        "tool": "eoq",
        "eoq_units": str(_r2(eoq)),
        "orders_per_year": str(_r2(orders)),
    }


def calc_safety_stock(
    max_daily_demand: Any,
    avg_daily_demand: Any,
    max_lead_time: Any,
    avg_lead_time: Any,
) -> dict[str, Any]:
    max_d = _d(max_daily_demand)
    avg_d = _d(avg_daily_demand)
    max_lt = _d(max_lead_time)
    avg_lt = _d(avg_lead_time)
    ss = (max_d * max_lt) - (avg_d * avg_lt)
    if ss < _ZERO:
        ss = _ZERO
    rop = (avg_d * avg_lt) + ss
    return {
        "tool": "safety_stock",
        "safety_stock_units": str(_r2(ss)),
        "reorder_point_units": str(_r2(rop)),
    }


def calc_reorder_point(avg_daily_demand: Any, avg_lead_time: Any, safety_stock: Any = 0) -> dict[str, Any]:
    avg_d = _d(avg_daily_demand)
    avg_lt = _d(avg_lead_time)
    ss = _d(safety_stock)
    rop = (avg_d * avg_lt) + ss
    return {
        "tool": "reorder_point",
        "reorder_point_units": str(_r2(rop)),
    }


def calc_freight_chargeable_weight(
    length_cm: Any,
    width_cm: Any,
    height_cm: Any,
    gross_weight_kg: Any,
    mode: str = "air",
) -> dict[str, Any]:
    l_cm = _d(length_cm)
    w_cm = _d(width_cm)
    h_cm = _d(height_cm)
    gross = _d(gross_weight_kg)
    cbm = (l_cm * w_cm * h_cm) / Decimal("1000000")
    m = mode.lower().strip()
    if m == "courier":
        divisor = Decimal("5000")
        vol_wt = (l_cm * w_cm * h_cm) / divisor
    elif m == "road":
        divisor = Decimal("3000")
        vol_wt = (l_cm * w_cm * h_cm) / divisor
    elif m == "sea":
        divisor = Decimal("1000")  # W/M 1 CBM = 1,000 kg
        vol_wt = cbm * Decimal("1000")
    else:
        m = "air"
        divisor = Decimal("6000")
        vol_wt = (l_cm * w_cm * h_cm) / divisor
    chargeable = max(gross, vol_wt)
    return {
        "tool": "freight_chargeable_weight",
        "mode": m,
        "cbm": str(_r4(cbm)),
        "divisor": str(divisor),
        "volumetric_weight_kg": str(_r2(vol_wt)),
        "gross_weight_kg": str(_r2(gross)),
        "chargeable_weight_kg": str(_r2(chargeable)),
    }


def calc_container_utilization(
    cargo_cbm: Any,
    cargo_weight_kg: Any,
    container_type: str = "20GP",
) -> dict[str, Any]:
    ctype = container_type.upper().strip()
    spec = CONTAINER_SPECS.get(ctype)
    if not spec:
        raise ValueError(f"Unsupported container type '{ctype}'. Use 20GP, 40GP, or 40HC.")
    cbm = _d(cargo_cbm)
    wt = _d(cargo_weight_kg)
    vol_pct = (cbm / spec["max_cbm"]) * _HUNDRED
    wt_pct = (wt / spec["max_payload_kg"]) * _HUNDRED
    return {
        "tool": "container_utilization",
        "container_type": ctype,
        "max_cbm": str(spec["max_cbm"]),
        "max_payload_kg": str(spec["max_payload_kg"]),
        "volume_utilization_pct": str(_r2(vol_pct)),
        "weight_utilization_pct": str(_r2(wt_pct)),
        "fits": bool(vol_pct <= _HUNDRED and wt_pct <= _HUNDRED),
    }


def calc_landed_cost(
    *,
    fob_value: Any,
    freight: Any,
    insurance: Any = 0,
    customs_duty_pct: Any = 5,
    clearance_fees: Any = 0,
    vat_pct: Any = 15,
    units: Any = 1,
) -> dict[str, Any]:
    fob = _d(fob_value)
    fr = _d(freight)
    ins = _d(insurance)
    duty_rate = _d(customs_duty_pct) / _HUNDRED
    fees = _d(clearance_fees)
    vat_rate = _d(vat_pct) / _HUNDRED
    qty = _d(units, "1")
    if qty <= _ZERO:
        qty = Decimal("1")

    cif = fob + fr + ins
    customs_duty = cif * duty_rate
    vat_base = cif + customs_duty + fees
    vat_amt = vat_base * vat_rate
    total = cif + customs_duty + fees + vat_amt
    unit_cost = total / qty
    return {
        "tool": "landed_cost",
        "cif_value": str(_r2(cif)),
        "customs_duty": str(_r2(customs_duty)),
        "clearance_fees": str(_r2(fees)),
        "vat_amount": str(_r2(vat_amt)),
        "total_landed_cost": str(_r2(total)),
        "unit_landed_cost": str(_r2(unit_cost)),
        "units": str(int(qty)) if qty == qty.to_integral_value() else str(_r2(qty)),
    }


def calc_demurrage(free_days: Any, actual_days: Any, daily_rate: Any, quantity: Any = 1) -> dict[str, Any]:
    fd = _d(free_days)
    ad = _d(actual_days)
    rate = _d(daily_rate)
    qty = _d(quantity, "1")
    chargeable = max(_ZERO, ad - fd)
    total = chargeable * rate * qty
    return {
        "tool": "demurrage",
        "free_days": str(fd),
        "actual_days": str(ad),
        "chargeable_days": str(chargeable),
        "daily_rate": str(_r2(rate)),
        "total_demurrage": str(_r2(total)),
    }


def dispatch_tool(tool_name: str, params: dict[str, Any]) -> dict[str, Any]:
    key = tool_name.lower().strip()
    if key == "income_statement":
        return calc_income_statement(params.get("branches") or [])
    if key == "saudi_vat":
        return calc_saudi_vat(params["amount"], params.get("rate", 15), bool(params.get("inclusive", False)))
    if key == "financial_ratios":
        return calc_financial_ratios(**params)
    if key == "variance_analysis":
        return calc_variance_analysis(params["budget"], params["actual"])
    if key == "break_even":
        return calc_break_even(params["fixed_costs"], params["price_per_unit"], params["variable_cost_per_unit"])
    if key == "eoq":
        return calc_eoq(params["annual_demand"], params["ordering_cost"], params["holding_cost"])
    if key == "safety_stock":
        return calc_safety_stock(
            params["max_daily_demand"],
            params["avg_daily_demand"],
            params["max_lead_time"],
            params["avg_lead_time"],
        )
    if key == "reorder_point":
        return calc_reorder_point(
            params["avg_daily_demand"], params["avg_lead_time"], params.get("safety_stock", 0)
        )
    if key == "freight_chargeable_weight":
        return calc_freight_chargeable_weight(
            params["length_cm"],
            params["width_cm"],
            params["height_cm"],
            params["gross_weight_kg"],
            str(params.get("mode", "air")),
        )
    if key == "container_utilization":
        return calc_container_utilization(
            params["cargo_cbm"], params["cargo_weight_kg"], str(params.get("container_type", "20GP"))
        )
    if key == "landed_cost":
        return calc_landed_cost(**params)
    if key == "demurrage":
        return calc_demurrage(
            params["free_days"], params["actual_days"], params["daily_rate"], params.get("quantity", 1)
        )
    raise ValueError(f"Unknown calculation tool: '{tool_name}'")


def _parse_header_role(header: str) -> str | None:
    h = header.lower().strip()
    if any(k in h for k in ("الجهة المتعاقدة", "entity", "company", "الشركة", "الجهة", "جهه")):
        return "entity"
    if any(k in h for k in ("السجل التجاري", "سجل تجاري", "c.r", "cr")):
        return "cr"
    if any(k in h for k in ("الرقم الضريبي", "الرقم الضريبى", "ضريبي", "vat", "tax id", "tax number")):
        return "vat_id"
    if any(k in h for k in ("الآيبان", "الايبان", "iban")):
        return "iban"
    if any(k in h for k in ("اسم الفرع", "الفرع", "فرع", "المشروع", "branch", "region", "city", "منطقة", "المدينة")):
        return "branch"
    if any(k in h for k in ("إجمالي التكاليف", "اجمالي التكاليف", "التكاليف الكلية", "التكاليف الكليه", "total cost", "total costs")):
        return "total_costs"
    if any(k in h for k in ("opex", "operating exp", "operating", "مصروفات تشغيل", "تشغيلية", "تشغيليه", "مصاريف تشغيل", "مصروفات", "مصاريف")):
        return "opex"
    if any(k in h for k in ("payroll", "salary", "salaries", "wages", "مسير الرواتب", "مسير", "الرواتب", "رواتب", "أجور", "اجور")):
        return "payroll"
    if any(k in h for k in ("revenue", "sales", "ايراد", "إيراد", "مبيعات")):
        return "revenue"
    if any(k in h for k in ("cogs", "cost of goods", "تكلفة البضاعة", "تكلفه البضاعه", "تكلفة المبيعات", "تكلفة", "تكلفه", "مباشرة", "مباشره")):
        return "cogs"
    if any(k in h for k in ("unit", "qty", "quantity", "وحدات", "كمية", "كميه")):
        return "units"
    return None


def _parse_vat_header_role(header: str) -> str | None:
    h = header.lower().strip()
    if any(k in h for k in ("رقم الفاتورة", "invoice no", "invoice #", "invoice id", "inv-", "فاتورة")):
        if "قيمة" in h or "قيمه" in h or "مبلغ" in h or "amount" in h or "value" in h:
            return "subtotal"
        return "invoice_id"
    if any(k in h for k in ("الرقم الضريبي", "الرقم الضريبى", "vat number", "vat id", "tax id", "tax number")):
        return "vat_id"
    if any(k in h for k in ("قبل الضريبة", "قبل الضريبه", "subtotal", "pre-tax", "pre tax", "net amount", "المبلغ قبل", "قيمة الفاتورة", "قيمه الفاتوره", "قيمة", "قيمه")):
        return "subtotal"
    if any(k in h for k in ("قيمة الضريبة", "مبلغ الضريبة", "الضريبة", "ضريبة", "vat", "tax")):
        return "vat"
    if any(k in h for k in ("شامل الضريبة", "بعد الضريبة", "الإجمالي", "الاجمالي", "gross total", "total")):
        return "total"
    if any(k in h for k in ("المورد", "vendor", "supplier")):
        return "vendor"
    if any(k in h for k in ("الحالة", "الحاله", "status")):
        return "status"
    if any(k in h for k in ("المبلغ", "amount")):
        return "subtotal"
    return None


def _extract_executive_payroll(text: str) -> dict[str, Any] | None:
    """Detect Executive Payroll table (Monthly Salary + Annual Bonus) and sum exact Decimal totals."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        cells = _split_row_cells(line)
        if len(cells) < 3:
            continue
        name_col = monthly_col = bonus_col = None
        for idx, c in enumerate(cells):
            cl = c.lower()
            if any(k in cl for k in ("الاسم", "اسم الموظف", "full name", "employee", "name")):
                name_col = idx
            elif any(k in cl for k in ("الراتب الشهري", "monthly salary", "راتب شهري")):
                monthly_col = idx
            elif any(k in cl for k in ("المكافأة السنوية", "المكافأه السنويه", "annual bonus", "مكافأة")):
                bonus_col = idx
        if monthly_col is None or bonus_col is None:
            continue
        rows: list[dict[str, str]] = []
        tot_monthly = _ZERO
        tot_bonus = _ZERO
        for j in range(i + 1, min(len(lines), i + 40)):
            rline = lines[j].strip()
            if not rline:
                if rows:
                    break
                continue
            if re.match(r"^[\s|:\-]+$", rline) or re.match(r"^\[Page\s+\d+\]$", rline, re.IGNORECASE):
                continue
            if rline.startswith("[Extracted Table") or rline.startswith("</ATTACHED_DOCUMENT"):
                break
            rcells = _split_row_cells(rline)
            if len(rcells) <= max(monthly_col, bonus_col):
                if rows:
                    break
                continue
            m_val = _d(rcells[monthly_col])
            b_val = _d(rcells[bonus_col])
            if m_val > _ZERO or b_val > _ZERO:
                emp_name = rcells[name_col].strip() if name_col is not None and name_col < len(rcells) else ""
                rows.append({"name": emp_name, "monthly": str(_r2(m_val)), "bonus": str(_r2(b_val))})
                tot_monthly += m_val
                tot_bonus += b_val
        if rows:
            annual_base = tot_monthly * Decimal("12")
            return {
                "count": len(rows),
                "rows": rows,
                "monthly_total": str(_r2(tot_monthly)),
                "annual_base_total": str(_r2(annual_base)),
                "annual_bonus_total": str(_r2(tot_bonus)),
                "annual_grand_total": str(_r2(annual_base + tot_bonus)),
            }
    return None


def _extract_vat_invoices(text: str) -> list[dict[str, Any]]:
    """Detect Markdown/tabular VAT invoice tables (including multi-page splits) and compute exact 15% Saudi VAT."""
    lines = text.splitlines()
    invoices: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    active_role_map: dict[int, str] | None = None
    blanks_seen = 0

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            blanks_seen += 1
            if blanks_seen > 4 and active_role_map is not None:
                active_role_map = None
            continue
        blanks_seen = 0

        if re.match(r"^[\s|:\-]+$", stripped) or re.match(r"^\[Page\s+\d+\]$", stripped, re.IGNORECASE) or re.match(r"^\[Extracted Table\s+\d+\]$", stripped, re.IGNORECASE):
            continue
        if stripped.startswith("</ATTACHED_DOCUMENT") or stripped.startswith("#"):
            active_role_map = None
            continue

        cells = _split_row_cells(stripped)
        if len(cells) < 2:
            if active_role_map is not None and invoices:
                active_role_map = None
            continue

        # Detect a VAT header row (either first time or repeated on page 2)
        role_map: dict[int, str] = {}
        for idx, cell in enumerate(cells):
            role = _parse_vat_header_role(cell)
            if role and role not in role_map.values():
                role_map[idx] = role
        is_vat_header = (
            "subtotal" in role_map.values()
            and ("vat" in role_map.values() or "invoice_id" in role_map.values())
            and not re.search(r"\d,\d{3}", stripped)
        )
        if is_vat_header:
            active_role_map = role_map
            continue

        if active_role_map is None:
            continue

        # If a non-VAT table header appears, close the active VAT table
        if not re.search(r"\d", stripped):
            branch_hits = sum(1 for c in cells if _parse_header_role(c) is not None)
            if branch_hits >= 2:
                active_role_map = None
            continue

        row_dict: dict[str, Any] = {}
        for col_idx, role in active_role_map.items():
            if col_idx < len(cells):
                row_dict[role] = cells[col_idx]
        inv_id = str(row_dict.get("invoice_id") or cells[0]).strip()
        label = inv_id.lower()
        if label in ("total", "totals", "sum", "الإجمالي", "الاجمالي", "المجموع", "الإجمالي الكلي", "الاجمالي الكلي"):
            continue
        sub_val = _d(row_dict.get("subtotal"))
        if sub_val > _ZERO:
            dedup_key = f"{inv_id}:{sub_val}"
            if dedup_key in seen_ids:
                continue
            seen_ids.add(dedup_key)
            calc = calc_saudi_vat(sub_val, rate=15, inclusive=False)
            invoices.append(
                {
                    "invoice_id": inv_id,
                    "net_amount": calc["net_amount"],
                    "vat_amount": calc["vat_amount"],
                    "gross_total": calc["gross_total"],
                }
            )
    return invoices


def _split_row_cells(line: str) -> list[str]:
    if "|" in line:
        return [c.strip() for c in line.strip().strip("|").split("|")]
    if "\t" in line:
        return [c.strip() for c in line.strip().split("\t")]
    if line.count(",") >= 2 and not re.search(r"\d,\d{3}", line):
        try:
            return [c.strip() for c in next(csv.reader(io.StringIO(line)))]
        except Exception:
            pass
    if re.search(r"[ ]{2,}", line):
        return [c.strip() for c in re.split(r"[ ]{2,}", line.strip())]
    stripped = line.strip()
    if stripped and not stripped.endswith((".", "؟", "!")) and ":" not in stripped:
        parts = stripped.split()
        if len(parts) >= 3:
            return parts
    return []


def _extract_branch_tables(text: str) -> list[dict[str, Any]]:
    lines = text.splitlines()

    def _scan(structured_only: bool) -> list[dict[str, Any]]:
        for i, line in enumerate(lines):
            stripped_hdr = line.strip()
            if structured_only and not ("|" in stripped_hdr or "\t" in stripped_hdr or stripped_hdr.count(",") >= 2):
                continue
            if not structured_only and (
                stripped_hdr.startswith("(")
                or re.search(r"\.\d+$", stripped_hdr)
            ):
                continue
            cells = _split_row_cells(line)
            if len(cells) < 3:
                continue
            role_map: dict[int, str] = {}
            for idx, cell in enumerate(cells):
                role = _parse_header_role(cell)
                if role and role not in role_map.values():
                    role_map[idx] = role
            if "revenue" not in role_map.values() or not any(
                r in role_map.values() for r in ("cogs", "opex", "payroll", "total_costs")
            ):
                continue

            table_is_pipe = "|" in line
            # Parse ordered numeric roles for trailing fallback on ragged PDF rows
            numeric_roles_ordered = [
                role_map[idx]
                for idx in sorted(role_map.keys())
                if role_map[idx] in ("revenue", "cogs", "opex", "payroll", "total_costs", "units")
            ]

            branches: list[dict[str, Any]] = []
            blanks_seen = 0
            for j in range(i + 1, min(len(lines), i + 120)):
                rline = lines[j].strip()
                if not rline:
                    blanks_seen += 1
                    if blanks_seen > 4 and branches:
                        break
                    continue
                blanks_seen = 0
                if (
                    re.match(r"^[\s|:\-]+$", rline)
                    or re.match(r"^\[Page\s+\d+\]$", rline, re.IGNORECASE)
                    or re.match(r"^\[Extracted Table\s+\d+\]$", rline, re.IGNORECASE)
                ):
                    continue
                if rline.startswith("</ATTACHED_DOCUMENT") or rline.startswith("<ATTACHED_DOCUMENT") or rline.startswith("#"):
                    break
                # Strict header-to-data adjacency: a pipe-delimited table header MUST stay on pipe rows
                # (prevents a user prompt's output-template line from matching PDF rows further down).
                if table_is_pipe and "|" not in rline:
                    break
                rcells = _split_row_cells(rline)
                if len(rcells) < 2:
                    break
                if branches:
                    has_large_amount = bool(re.search(r"\d,\d{3}|\b\d{4,}\b", rline))
                    if not has_large_amount:
                        same_branch_hits = sum(1 for c in rcells if _parse_header_role(c) in ("revenue", "cogs", "opex"))
                        if same_branch_hits >= 2:
                            continue
                        vat_header_hits = sum(1 for c in rcells if _parse_vat_header_role(c) is not None)
                        if vat_header_hits >= 2:
                            break
                        if not re.search(r"\d", rline):
                            header_hits = sum(
                                1 for c in rcells if _parse_header_role(c) is not None or _parse_vat_header_role(c) is not None
                            )
                            if header_hits >= 1 or len(rcells) >= 3:
                                break
                # Strict column-count match for pipe tables so a 9-col PDF row can NEVER map onto a 7-col header
                if table_is_pipe and len(rcells) != len(cells):
                    if branches:
                        break
                    break
                row_dict: dict[str, Any] = {}
                if len(rcells) >= len(cells):
                    for col_idx, role in role_map.items():
                        if role in ("cr", "vat_id", "iban"):
                            continue
                        if col_idx < len(rcells):
                            row_dict[role] = rcells[col_idx]
                else:
                    row_dict["branch"] = rcells[0]
                    nums = [c for c in rcells[1:] if re.search(r"\d", c) and not re.match(r"^SA\d{2}", c.strip(), re.IGNORECASE)]
                    if len(nums) >= len(numeric_roles_ordered):
                        tail = nums[-len(numeric_roles_ordered) :]
                        for role, val in zip(numeric_roles_ordered, tail):
                            row_dict[role] = val
                    else:
                        for col_idx, role in role_map.items():
                            if role in ("cr", "vat_id", "iban"):
                                continue
                            if col_idx < len(rcells):
                                row_dict[role] = rcells[col_idx]
                # Defensive guard: never accept an unformatted 10-digit CR/ID or IBAN as revenue
                raw_rev = str(row_dict.get("revenue") or "").strip()
                if re.match(r"^\d{10}$", raw_rev) or re.match(r"^SA\d{2}", raw_rev, re.IGNORECASE):
                    continue
                label = str(row_dict.get("branch") or "").strip().lower()
                if label in ("total", "totals", "sum", "الإجمالي", "الاجمالي", "المجموع", "الإجمالي الكلي", "الاجمالي الكلي"):
                    continue
                if (
                    _d(row_dict.get("revenue")) > _ZERO
                    or _d(row_dict.get("cogs")) > _ZERO
                    or _d(row_dict.get("total_costs")) > _ZERO
                ):
                    branches.append(row_dict)
            if branches:
                return branches
        return []

    # Pass 1: Prefer structured Markdown pipe / tab / CSV tables so prose headings never hijack parsing
    found = _scan(structured_only=True)
    if found:
        return found
    return _scan(structured_only=False)


def _fmt_money(val_str: str, k_factor: float | None = None) -> str:
    dval = _d(val_str)
    if k_factor and k_factor > 0:
        scaled = float(dval) * k_factor
        inner = f"{scaled:.6f}".rstrip("0").rstrip(".") or "0"
        return f"[AMT:{inner}]"
    return f"{dval:,.2f}"


def format_verified_calculations_xml(
    results: dict[str, Any],
    *,
    tools_used: list[str],
    k_factor: float | None = None,
) -> str:
    """Format exact Decimal calculations as XML block (scaling money via k_factor for Cloud Proxy)."""
    lines = [f'<VERIFIED_CALCULATIONS tools="{",".join(tools_used)}">']
    stmt = results.get("income_statement")
    if stmt:
        lines.append("Branch | Revenue | COGS | OpEx | Payroll | Total Costs | Net Profit | Net Margin % | Units")
        for b in stmt["branches"]:
            lines.append(
                f"{b['branch']} | {_fmt_money(b['revenue'], k_factor)} | {_fmt_money(b['cogs'], k_factor)} | "
                f"{_fmt_money(b['opex'], k_factor)} | {_fmt_money(b['payroll'], k_factor)} | "
                f"{_fmt_money(b['total_costs'], k_factor)} | {_fmt_money(b['net_profit'], k_factor)} | "
                f"{b['net_margin_pct']}% | {b['units']}"
            )
        t = stmt["totals"]
        lines.append(
            f"CONSOLIDATED_TOTAL | {_fmt_money(t['revenue'], k_factor)} | {_fmt_money(t['cogs'], k_factor)} | "
            f"{_fmt_money(t['opex'], k_factor)} | {_fmt_money(t['payroll'], k_factor)} | "
            f"{_fmt_money(t['total_costs'], k_factor)} | {_fmt_money(t['net_profit'], k_factor)} | "
            f"{t['net_margin_pct']}% | {t['units']}"
        )
        lines.append(f"GROSS_PROFIT: {_fmt_money(t['gross_profit'], k_factor)} ({t['gross_margin_pct']}%)")
        top_profit_row = max(stmt["branches"], key=lambda r: _d(r["net_profit"])) if stmt["branches"] else None
        top_margin_row = max(stmt["branches"], key=lambda r: _d(r["net_margin_pct"])) if stmt["branches"] else None
        if top_profit_row:
            lines.append(
                f"TOP_BRANCH_BY_PROFIT: {top_profit_row['branch']} ({_fmt_money(top_profit_row['net_profit'], k_factor)})"
            )
        else:
            lines.append(f"TOP_BRANCH_BY_PROFIT: {stmt['top_branch_by_profit']}")
        if top_margin_row:
            lines.append(f"TOP_BRANCH_BY_MARGIN: {top_margin_row['branch']} ({top_margin_row['net_margin_pct']}%)")
        else:
            lines.append(f"TOP_BRANCH_BY_MARGIN: {stmt['top_branch_by_margin']}")
    vat_block = results.get("vat_invoices")
    if vat_block:
        lines.append("VAT_INVOICES (15% Saudi VAT):")
        lines.append("Invoice | Pre-Tax Subtotal | VAT 15% | Gross Total")
        for inv in vat_block["invoices"]:
            lines.append(
                f"{inv['invoice_id']} | {_fmt_money(inv['net_amount'], k_factor)} | "
                f"{_fmt_money(inv['vat_amount'], k_factor)} | {_fmt_money(inv['gross_total'], k_factor)}"
            )
        vt = vat_block["totals"]
        lines.append(
            f"VAT_INVOICES_TOTAL | {_fmt_money(vt['net_amount'], k_factor)} | "
            f"{_fmt_money(vt['vat_amount'], k_factor)} | {_fmt_money(vt['gross_total'], k_factor)}"
        )
    ep = results.get("executive_payroll")
    if ep:
        lines.append("EXECUTIVE_PAYROLL:")
        lines.append(
            f"EXECUTIVES_COUNT: {ep['count']} | MONTHLY_TOTAL: {_fmt_money(ep['monthly_total'], k_factor)} | "
            f"ANNUAL_BASE_TOTAL: {_fmt_money(ep['annual_base_total'], k_factor)} | "
            f"ANNUAL_BONUS_TOTAL: {_fmt_money(ep['annual_bonus_total'], k_factor)} | "
            f"ANNUAL_GRAND_TOTAL: {_fmt_money(ep['annual_grand_total'], k_factor)}"
        )
    lines.append("</VERIFIED_CALCULATIONS>")
    return "\n".join(lines)


def detect_and_run_verified_calculations(text: str) -> tuple[list[str], dict[str, Any], str]:
    """Automatically detect tabular financial statements, VAT invoices, & executive payroll and compute exact Decimal totals."""
    tools_used: list[str] = []
    results: dict[str, Any] = {}
    branches = _extract_branch_tables(text)
    if branches:
        stmt = calc_income_statement(branches)
        tools_used.append("income_statement")
        results["income_statement"] = stmt
    invoices = _extract_vat_invoices(text)
    if invoices:
        tot_net = sum((_d(inv["net_amount"]) for inv in invoices), _ZERO)
        tot_vat = sum((_d(inv["vat_amount"]) for inv in invoices), _ZERO)
        tot_gross = sum((_d(inv["gross_total"]) for inv in invoices), _ZERO)
        tools_used.append("saudi_vat")
        results["vat_invoices"] = {
            "invoices": invoices,
            "totals": {
                "net_amount": str(_r2(tot_net)),
                "vat_amount": str(_r2(tot_vat)),
                "gross_total": str(_r2(tot_gross)),
            },
        }
    exec_pay = _extract_executive_payroll(text)
    if exec_pay:
        tools_used.append("executive_payroll")
        results["executive_payroll"] = exec_pay
    if not tools_used:
        return [], {}, ""
    return tools_used, results, format_verified_calculations_xml(results, tools_used=tools_used)
