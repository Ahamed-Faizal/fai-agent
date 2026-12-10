"""Generate synthetic ERP extracts for Falcon Crest Group subsidiaries (FAI demo)."""
import random
from datetime import date
import calendar
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from pathlib import Path as _P
OUT = _P(__file__).resolve().parent.parent / "data"  # synthetic data folder

FY = 2026
ACT_MONTHS = 10  # actuals closed through October 2026
RUN_TS = "2026-11-05 07:42:18"

# Seasonality (index, avg ~1). Ramadan 2026 ~ 18 Feb - 19 Mar; summer peak for drinks.
SEAS_FOOD = [0.95, 1.25, 1.30, 0.90, 0.92, 0.88, 0.85, 0.90, 0.98, 1.00, 1.02, 1.05]
SEAS_BEV = [0.80, 0.88, 1.00, 1.05, 1.15, 1.25, 1.30, 1.25, 1.05, 0.95, 0.80, 0.82]

FONT = "Arial"
HDR_FILL = PatternFill("solid", start_color="1F3864")


def style_sheet(ws, widths, num_cols=None, int_cols=None):
    for c in ws[1]:
        c.font = Font(name=FONT, bold=True, color="FFFFFF")
        c.fill = HDR_FILL
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.font = Font(name=FONT, size=10)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for col in (num_cols or []):
        for c in ws[col][1:]:
            c.number_format = "#,##0.00;-#,##0.00"
    for col in (int_cols or []):
        for c in ws[col][1:]:
            c.number_format = "#,##0;-#,##0"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def period_end(m):
    return date(FY, m, calendar.monthrange(FY, m)[1]).isoformat()


# ---------------------------------------------------------------- SKU masters
# (code, desc, category, channel, uom, bud_annual_qty, bud_price, bud_unit_cost,
#  act_qty_factor, act_price_factor, act_cost_factor, special)
FOODS_SKUS = [
    ("DDF-1001", "Medjool Dates Premium 1kg", "Dates", "Retail", "BOX", 210000, 42.00, 27.50, 1.12, 1.02, 1.03, None),
    ("DDF-1002", "Khalas Dates 500g", "Dates", "Retail", "BOX", 320000, 18.50, 11.20, 1.08, 0.99, 1.01, None),
    ("DDF-1003", "Stuffed Dates Gift Tray 750g", "Dates", "HoReCa", "TRAY", 60000, 95.00, 52.00, 1.20, 1.00, 1.02, None),
    ("DDF-1004", "Date Paste 5kg Catering", "Dates", "HoReCa", "PAIL", 40000, 65.00, 41.00, 0.92, 0.98, 1.04, None),
    ("DDF-2001", "Basmati Rice Extra Long 5kg", "Rice & Grains", "Retail", "BAG", 380000, 38.00, 29.00, 0.94, 0.97, 1.06, None),
    ("DDF-2002", "Sella Rice 10kg", "Rice & Grains", "HoReCa", "BAG", 150000, 62.00, 48.50, 0.90, 0.98, 1.05, None),
    ("DDF-2003", "Red Lentils 1kg", "Rice & Grains", "Retail", "PKT", 260000, 9.50, 6.40, 1.03, 1.00, 1.02, None),
    ("DDF-3001", "Mixed Nuts Roasted 400g", "Nuts & Snacks", "Retail", "JAR", 180000, 34.00, 21.00, 1.06, 1.01, 0.99, None),
    ("DDF-3002", "Pistachio Salted 250g", "Nuts & Snacks", "Retail", "PKT", 140000, 29.00, 19.50, 0.88, 1.00, 1.08, None),
    ("DDF-3003", "Cashew W320 1kg", "Nuts & Snacks", "HoReCa", "PKT", 50000, 78.00, 58.00, 1.04, 1.02, 1.01, None),
    ("DDF-4001", "Saffron Spanish 2g", "Spices", "Retail", "TIN", 90000, 24.00, 13.00, 1.10, 1.00, 1.00, None),
    ("DDF-4002", "Arabic Mixed Spice 200g", "Spices", "Retail", "JAR", 160000, 12.50, 6.80, 1.01, 1.00, 1.03, None),
    ("DDF-4003", "Cardamom Green 100g", "Spices", "Retail", "PKT", 110000, 16.00, 10.50, 0.95, 1.05, 1.10, None),
    ("DDF-5001", "Durum Pasta Penne 500g", "Pasta", "Retail", "PKT", 240000, 6.50, 4.10, 0.00, 1.00, 1.00, "discontinued_jun"),
    ("DDF-5002", "Organic Quinoa 500g", "Rice & Grains", "Retail", "PKT", 0, 0.00, 0.00, 1.00, 1.00, 1.00, "new_launch"),
    ("DDF-9001", "Date Syrup Bulk 25kg (Industrial)", "Intercompany", "Intercompany", "DRUM", 1200, 450.00, 310.00, 1.00, 1.00, 1.00, "ic"),
]

BEV_SKUS = [
    ("MSB-1001", "Still Water 500ml x24", "Water", "Retail", "CASE", 900000, 9.00, 5.10, 0.93, 0.97, 1.05, None),
    ("MSB-1002", "Still Water 1.5L x12", "Water", "Retail", "CASE", 520000, 11.50, 6.80, 0.95, 0.98, 1.04, None),
    ("MSB-1003", "Sparkling Water 330ml x24", "Water", "HoReCa", "CASE", 140000, 38.00, 21.50, 1.06, 1.00, 1.01, None),
    ("MSB-2001", "Orange Juice NFC 1L", "Juices", "Retail", "BTL", 600000, 8.75, 5.20, 0.88, 0.98, 1.07, None),
    ("MSB-2002", "Mango Nectar 1L", "Juices", "Retail", "BTL", 450000, 7.50, 4.30, 0.91, 1.00, 1.06, None),
    ("MSB-2003", "Date & Milk Shake 250ml x12", "Juices", "Retail", "CASE", 160000, 36.00, 22.00, 1.15, 1.00, 1.09, None),
    ("MSB-2004", "Pomegranate Juice 1L", "Juices", "Retail", "BTL", 210000, 12.00, 7.40, 0.80, 0.95, 1.03, None),
    ("MSB-3001", "Cola Classic 330ml x24", "Carbonates", "Retail", "CASE", 380000, 32.00, 19.80, 0.90, 0.96, 1.02, None),
    ("MSB-3002", "Lemon-Lime Soda 330ml x24", "Carbonates", "Retail", "CASE", 220000, 31.00, 19.20, 0.86, 0.97, 1.02, None),
    ("MSB-3003", "Ginger Ale 330ml x24", "Carbonates", "HoReCa", "CASE", 70000, 42.00, 25.00, 1.02, 1.00, 1.00, None),
    ("MSB-4001", "Energy Drink 250ml x24", "Energy", "Retail", "CASE", 150000, 96.00, 52.00, 1.09, 0.94, 1.01, None),
    ("MSB-4002", "Energy Drink Sugar-Free 250ml x24", "Energy", "Retail", "CASE", 60000, 98.00, 53.00, 0.78, 1.00, 1.00, None),
    ("MSB-5001", "Iced Tea Peach 500ml x12", "Ready-to-Drink Tea & Coffee", "Retail", "CASE", 120000, 30.00, 17.50, 0.96, 1.00, 1.03, None),
    ("MSB-5002", "Cold Brew Coffee 250ml x12", "Ready-to-Drink Tea & Coffee", "HoReCa", "CASE", 45000, 84.00, 46.00, 1.18, 1.00, 1.00, None),
    ("MSB-5003", "Karak Chai 250ml x12", "Ready-to-Drink Tea & Coffee", "Retail", "CASE", 0, 0.00, 0.00, 1.00, 1.00, 1.00, "new_launch"),
]

# ---------------------------------------------------------------- G&A charts
# (gl_code, description, cost_center, budget_annual, actual_factor, profile)
FOODS_GA = [
    ("610100", "Rent Expense", "CC-ADM", 2_160_000, 1.00, "flat"),
    ("610200", "Utilities - Electricity & Water", "CC-WHS", 540_000, 1.06, "summer"),
    ("610300", "Telephone & Internet", "CC-ADM", 132_000, 0.97, "flat"),
    ("610400", "Travel & Entertainment", "CC-SAL", 360_000, 1.14, "noisy"),
    ("610500", "Professional & Legal Fees", "CC-FIN", 300_000, 1.38, "lumpy_audit"),
    ("610600", "Insurance", "CC-ADM", 216_000, 1.00, "flat"),
    ("610700", "Repairs & Maintenance", "CC-WHS", 240_000, 1.09, "noisy"),
    ("610800", "Printing & Stationery", "CC-ADM", 48_000, 0.82, "noisy"),
    ("610900", "IT Software Subscriptions", "CC-FIN", 180_000, 1.02, "flat"),
    ("611000", "Bank Charges", "CC-FIN", 96_000, 1.11, "noisy"),
    ("611100", "Depreciation - Office Equipment", "CC-ADM", 312_000, 1.00, "flat"),
    ("611200", "Licenses & Government Fees", "CC-ADM", 150_000, 1.05, "lumpy_jan"),
    ("611300", "Marketing & Advertising", "CC-SAL", 900_000, 0.91, "ramadan"),
    ("611400", "Vehicle Running Costs", "CC-LOG", 420_000, 1.07, "noisy"),
]
BEV_GA = [
    ("71010", "Office Rental", "BV-ADMIN", 1_680_000, 1.00, "flat"),
    ("71020", "Electricity, Water & Cooling", "BV-PLANT", 720_000, 1.12, "summer"),
    ("71030", "Communication Costs", "BV-ADMIN", 108_000, 1.03, "flat"),
    ("71040", "Business Travel", "BV-SALES", 240_000, 0.88, "noisy"),
    ("71050", "Audit & Consultancy Fees", "BV-FIN", 210_000, 1.05, "lumpy_audit"),
    ("71060", "Insurance Premiums", "BV-ADMIN", 180_000, 1.00, "flat"),
    ("71070", "Plant & Equipment Maintenance", "BV-PLANT", 360_000, 1.21, "noisy"),
    ("71080", "Office Supplies", "BV-ADMIN", 42_000, 0.95, "noisy"),
    ("71090", "Software & Cloud Services", "BV-FIN", 150_000, 1.00, "flat"),
    ("71100", "Bank & Finance Charges", "BV-FIN", 84_000, 1.04, "noisy"),
    ("71110", "Depreciation - Furniture & IT", "BV-ADMIN", 264_000, 1.00, "flat"),
    ("71120", "Trade Licence & Permits", "BV-ADMIN", 120_000, 1.00, "lumpy_jan"),
    ("71130", "Advertising & Promotions", "BV-SALES", 1_100_000, 1.27, "summer"),
    ("71140", "Fleet Fuel & Maintenance", "BV-LOGS", 480_000, 1.08, "noisy"),
    ("71190", "Sundry Expenses", "BV-ADMIN", 0, None, "sundry"),  # planted: unbudgeted, unmapped
]

# ---------------------------------------------------------------- Payroll
# (cost_center, department, bud_hc, avg_monthly_cost_per_head, act_hc_delta_by_month_fn, act_cost_factor)
FOODS_PAY = [
    ("CC-SAL", "Sales & Marketing", 38, 14500, lambda m: -2 if m >= 3 else 0, 1.01),
    ("CC-WHS", "Warehouse & Operations", 62, 6200, lambda m: -1, 1.00),
    ("CC-LOG", "Logistics & Distribution", 45, 5800, lambda m: 0, 1.03),
    ("CC-FIN", "Finance", 12, 19500, lambda m: -1 if m >= 5 else 0, 1.00),
    ("CC-HR", "Human Resources", 6, 17000, lambda m: 0, 1.00),
    ("CC-ADM", "Administration & IT", 10, 15000, lambda m: 1 if m >= 7 else 0, 1.02),
]
BEV_PAY = [
    ("BV-SALES", "Commercial", 34, 15000, lambda m: 2 if m >= 4 else 0, 1.02),
    ("BV-PLANT", "Production & Bottling", 70, 6500, lambda m: 4 if 5 <= m <= 8 else 1, 1.06),
    ("BV-LOGS", "Logistics", 40, 5900, lambda m: 1, 1.03),
    ("BV-FIN", "Finance", 10, 19000, lambda m: 0, 1.00),
    ("BV-HR", "HR & Admin", 8, 15500, lambda m: 0, 1.00),
    ("BV-QA", "Quality Assurance", 9, 13500, lambda m: 0, 1.01),
]


def r2(x):
    return round(x, 2)


def build_revenue(company, skus, seas, rng, scale=1.0):
    rows = []
    for (code, desc, cat, chan, uom, bq, bp, bc, qf, pf, cf, special) in skus:
        if special != 'ic':
            bq = bq * scale
        for m in range(1, 13):
            s = seas[m - 1] if special != "ic" else 1.0
            # ---- budget
            if bq > 0:
                q = round(bq / 12 * s)
                rows.append([company, FY, m, period_end(m), "BUD", "BUD2026_V1", code, desc, cat, chan, uom,
                             q, r2(q * bp), r2(q * bc)])
            # ---- actual
            if m > ACT_MONTHS:
                continue
            if special == "discontinued_jun" and m >= 6:
                continue
            if special == "new_launch":
                if m < 6:
                    continue
                launch_q = {"DDF-5002": 6500, "MSB-5003": 9000}[code]
                price = {"DDF-5002": 21.00, "MSB-5003": 33.00}[code]
                cost = {"DDF-5002": 13.80, "MSB-5003": 19.00}[code]
                q = round(launch_q * scale * (1 + 0.12 * (m - 6)) * rng.uniform(0.92, 1.08))
                rows.append([company, FY, m, period_end(m), "ACT", "ACTUAL", code, desc, cat, chan, uom,
                             q, r2(q * price * rng.uniform(0.99, 1.01)), r2(q * cost)])
                continue
            if special == "ic":
                continue  # IC rows handled separately for exact control
            noise_q = rng.uniform(0.93, 1.07)
            q = round(bq / 12 * s * qf * noise_q)
            if special == "discontinued_jun":
                q = round(bq / 12 * s * rng.uniform(0.70, 0.85))  # run-down before delisting
            price = bp * pf * rng.uniform(0.985, 1.015)
            cost = bc * cf * rng.uniform(0.99, 1.01)
            rows.append([company, FY, m, period_end(m), "ACT", "ACTUAL", code, desc, cat, chan, uom,
                         q, r2(q * price), r2(q * cost)])
    return rows


def ic_sales_foods():
    """Foods' IC invoices to Mirage Sips. Total YTD = 450,000 AED (1,000 drums @ 450)."""
    drums = {1: 90, 2: 110, 3: 120, 4: 100, 5: 100, 6: 110, 7: 100, 8: 90, 9: 80, 10: 100}
    assert sum(drums.values()) == 1000
    return drums


def build_payroll(company, pay, rng):
    rows = []
    for (cc, dept, bhc, cph, delta, acf) in pay:
        for m in range(1, 13):
            bud_basic = bhc * cph * 0.60
            bud_allow = bhc * cph * 0.32
            bud_eosb = bhc * cph * 0.08
            rows.append([company, FY, m, period_end(m), "BUD", cc, dept, bhc, r2(bud_basic), r2(bud_allow),
                         0.00, r2(bud_eosb), r2(bud_basic + bud_allow + bud_eosb)])
            if m > ACT_MONTHS:
                continue
            ahc = bhc + delta(m)
            per = cph * acf * rng.uniform(0.985, 1.015)
            basic = ahc * per * 0.60
            allow = ahc * per * 0.32
            eosb = ahc * per * 0.08
            ot = 0.0
            if company == 1200 and cc == "BV-PLANT" and 5 <= m <= 8:
                ot = ahc * per * rng.uniform(0.10, 0.14)  # summer overtime
            if company == 1100 and cc == "CC-WHS" and m in (2, 3):
                ot = ahc * per * 0.08  # Ramadan peak
            rows.append([company, FY, m, period_end(m), "ACT", cc, dept, ahc, r2(basic), r2(allow),
                         r2(ot), r2(eosb), r2(basic + allow + ot + eosb)])
    return rows


def ga_profile(profile, m, rng):
    if profile == "flat":
        return 1.0
    if profile == "summer":
        return [0.75, 0.75, 0.85, 1.0, 1.15, 1.30, 1.35, 1.35, 1.20, 0.95, 0.70, 0.65][m - 1]
    if profile == "ramadan":
        return [0.9, 1.8, 1.8, 0.7, 0.8, 0.8, 0.7, 0.8, 0.9, 1.0, 1.1, 0.7][m - 1]
    if profile == "lumpy_audit":
        return [0.5, 0.6, 3.0, 2.0, 0.6, 0.6, 0.6, 0.6, 0.6, 0.7, 0.6, 1.6][m - 1]
    if profile == "lumpy_jan":
        return [6.0, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5][m - 1]
    return 1.0  # noisy handled by random


def build_ga(company, ga, rng):
    rows = []
    for (gl, desc, cc, bud, af, prof) in ga:
        for m in range(1, 13):
            if prof == "sundry":
                if m <= ACT_MONTHS:
                    amt = rng.uniform(9_000, 26_000)
                    rows.append([company, FY, m, period_end(m), "ACT", gl, desc, cc, r2(amt)])
                continue
            shape = ga_profile(prof, m, rng)
            b = bud / 12 * shape
            rows.append([company, FY, m, period_end(m), "BUD", gl, desc, cc, r2(b)])
            if m > ACT_MONTHS:
                continue
            noise = rng.uniform(0.85, 1.15) if prof == "noisy" else rng.uniform(0.98, 1.02)
            if prof == "flat" and ("Rent" in desc or "Rental" in desc or "Depreciation" in desc or "Insurance" in desc):
                noise = 1.0
            rows.append([company, FY, m, period_end(m), "ACT", gl, desc, cc, r2(b * af * noise)])
    return rows


def write_info(ws, company, name, gl_hint):
    info = [
        ("Report ID", "FIN_AVB_EXTRACT_01"),
        ("Report Name", "Actual vs Budget - Detailed Extract"),
        ("Company Code", company),
        ("Company Name", name),
        ("Parent Company", "1000 - Falcon Crest Group"),
        ("Fiscal Year", "2026"),
        ("Periods Extracted", "001-012 (Actuals closed through Period 010, Oct-2026)"),
        ("Budget Version", "BUD2026_V1 (Board approved Dec-2025)"),
        ("Currency", "AED"),
        ("Extract Run Date/Time", RUN_TS),
        ("Run By", "SVC_FIN_EXTRACT"),
        ("Data Classification", "CONFIDENTIAL - SYNTHETIC DEMO DATA (fictional company)"),
        ("", ""),
        ("Sheet", "Contents"),
        ("REV_COGS_SKU", "Monthly sales quantity, net revenue and COGS by SKU, ACT and BUD rows"),
        ("GA_EXP_NATURE", f"Monthly G&A expenses by GL account (local chart of accounts: {gl_hint})"),
        ("PAYROLL_DEPT", "Monthly headcount and payroll cost by department, ACT and BUD rows"),
        ("IC_TRANSACTIONS", "Intercompany invoices with partner company, YTD"),
        ("IC_BALANCES", "Intercompany open balances as at period end 31-Oct-2026"),
        ("", ""),
        ("Field Notes", ""),
        ("VERSION", "ACT = posted actuals; BUD = approved budget"),
        ("PERIOD", "Fiscal period 1-12 (Jan-Dec)"),
        ("Amounts", "AED, positive = revenue/expense in natural sign"),
        ("EOSB_ACCRUAL", "End-of-service benefit (gratuity) accrual per UAE Labour Law"),
    ]
    for r, (k, v) in enumerate(info, 1):
        ws.cell(r, 1, k)
        ws.cell(r, 2, v)
        ws.cell(r, 1).font = Font(name=FONT, bold=True)
        ws.cell(r, 2).font = Font(name=FONT)
    for r in (14, 21):
        ws.cell(r, 1).font = Font(name=FONT, bold=True, color="FFFFFF")
        ws.cell(r, 2).font = Font(name=FONT, bold=True, color="FFFFFF")
        ws.cell(r, 1).fill = HDR_FILL
        ws.cell(r, 2).fill = HDR_FILL
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 85


REV_HDR = ["COMPANY_CODE", "FISCAL_YEAR", "PERIOD", "PERIOD_END_DATE", "VERSION", "VERSION_DESC", "SKU_CODE",
           "SKU_DESCRIPTION", "PRODUCT_CATEGORY", "SALES_CHANNEL", "UOM", "SALES_QTY", "NET_REVENUE_AED", "COGS_AED"]
GA_HDR = ["COMPANY_CODE", "FISCAL_YEAR", "PERIOD", "PERIOD_END_DATE", "VERSION", "GL_ACCOUNT", "GL_DESCRIPTION",
          "COST_CENTER", "AMOUNT_AED"]
PAY_HDR = ["COMPANY_CODE", "FISCAL_YEAR", "PERIOD", "PERIOD_END_DATE", "VERSION", "COST_CENTER", "DEPARTMENT",
           "HEADCOUNT", "BASIC_SALARY_AED", "ALLOWANCES_AED", "OVERTIME_AED", "EOSB_ACCRUAL_AED", "TOTAL_PAYROLL_AED"]
ICT_HDR = ["COMPANY_CODE", "PARTNER_COMPANY", "DOCUMENT_NO", "POSTING_DATE", "PERIOD", "DOC_TYPE", "REFERENCE",
           "DESCRIPTION", "AMOUNT_AED", "STATUS"]
ICB_HDR = ["COMPANY_CODE", "PARTNER_COMPANY", "BALANCE_TYPE", "GL_ACCOUNT", "GL_DESCRIPTION", "AS_AT_DATE",
           "BALANCE_AED"]


def save_company(path, company, name, rev, ga, pay, ict, icb, gl_hint):
    wb = Workbook()
    info = wb.active
    info.title = "REPORT_INFO"
    write_info(info, company, name, gl_hint)

    ws = wb.create_sheet("REV_COGS_SKU")
    ws.append(REV_HDR)
    for r in rev:
        ws.append(r)
    style_sheet(ws, [14, 12, 9, 16, 10, 14, 12, 36, 18, 15, 7, 12, 18, 16], ["M", "N"], ["L"])

    ws = wb.create_sheet("GA_EXP_NATURE")
    ws.append(GA_HDR)
    for r in ga:
        ws.append(r)
    style_sheet(ws, [14, 12, 9, 16, 10, 12, 34, 13, 16], ["I"])

    ws = wb.create_sheet("PAYROLL_DEPT")
    ws.append(PAY_HDR)
    for r in pay:
        ws.append(r)
    style_sheet(ws, [14, 12, 9, 16, 10, 13, 26, 11, 17, 16, 15, 17, 18], ["I", "J", "K", "L", "M"], ["H"])

    ws = wb.create_sheet("IC_TRANSACTIONS")
    ws.append(ICT_HDR)
    for r in ict:
        ws.append(r)
    style_sheet(ws, [14, 16, 14, 14, 9, 11, 16, 44, 15, 10], ["I"])

    ws = wb.create_sheet("IC_BALANCES")
    ws.append(ICB_HDR)
    for r in icb:
        ws.append(r)
    style_sheet(ws, [14, 16, 16, 12, 34, 13, 16], ["G"])
    wb.save(path)


def main():
    rng = random.Random(20261124)

    # ---------------- Dune & Date Foods (1100)
    f_rev = build_revenue(1100, FOODS_SKUS, SEAS_FOOD, rng, scale=1.6)
    drums = ic_sales_foods()
    f_ict = []
    m_ict = []
    paid_months = range(1, 7)  # invoices Jan-Jun settled; Jul-Oct open
    for m, d in drums.items():
        rev = d * 450.00
        cogs = d * 312.40
        f_rev.append([1100, FY, m, period_end(m), "ACT", "ACTUAL", "DDF-9001", "Date Syrup Bulk 25kg (Industrial)",
                      "Intercompany", "Intercompany", "DRUM", d, r2(rev), r2(cogs)])
        doc = f"SI-1100-26{m:02d}{17:03d}"
        post = date(FY, m, 24).isoformat()
        status = "CLEARED" if m in paid_months else "OPEN"
        f_ict.append([1100, 1200, doc, post, m, "IC_INV", f"PO-1200-{m:02d}-88", f"Date syrup bulk supply - {d} drums",
                      r2(rev), status])
        # Mirage Sips records the same invoice as a purchase, EXCEPT October (planted: unrecorded 45,000)
        if m != 10:
            m_ict.append([1200, 1100, f"PI-1200-26{m:02d}{41:03d}", date(FY, m, 27).isoformat(), m, "IC_BILL", doc,
                          f"Purchase of date syrup from DDF - {d} drums", r2(rev), status])
    # Budget rows for IC SKU are already created by build_revenue (special='ic' gives BUD rows)
    f_rev.sort(key=lambda r: (r[4] != "ACT", r[6], r[2]))

    open_foods = sum(r[8] for r in f_ict if r[9] == "OPEN")
    open_bev = sum(r[8] for r in m_ict if r[9] == "OPEN")
    f_icb = [[1100, 1200, "IC RECEIVABLE", "130500", "Intercompany Receivable - MSB", "2026-10-31", r2(open_foods)]]
    m_icb = [[1200, 1100, "IC PAYABLE", "21550", "Due to Related Party - DDF", "2026-10-31", r2(open_bev)]]

    f_ga = build_ga(1100, FOODS_GA, rng)
    f_pay = build_payroll(1100, FOODS_PAY, rng)
    save_company(str(OUT / "DDF_1100_ERP_Extract_FY2026_P10.xlsx"), 1100, "Dune & Date Foods LLC",
                 f_rev, f_ga, f_pay, f_ict, f_icb, "6xxxxx series")

    # ---------------- Mirage Sips (1200)
    m_rev = build_revenue(1200, BEV_SKUS, SEAS_BEV, rng)
    m_rev.sort(key=lambda r: (r[4] != "ACT", r[6], r[2]))
    m_ga = build_ga(1200, BEV_GA, rng)
    m_pay = build_payroll(1200, BEV_PAY, rng)
    save_company(str(OUT / "MSF_1200_ERP_Extract_FY2026_P10.xlsx"), 1200, "Mirage Sips FZE",
                 m_rev, m_ga, m_pay, m_ict, m_icb, "71xxx series")

    # ---------------- Group mapping table
    wb = Workbook()
    ws = wb.active
    ws.title = "GL_MAPPING"
    ws.append(["COMPANY_CODE", "LOCAL_GL_ACCOUNT", "LOCAL_GL_DESCRIPTION", "GROUP_ACCOUNT", "GROUP_ACCOUNT_NAME",
               "FS_LINE"])
    group = [
        ("G6100", "Rent", "Rent Expense", "Office Rental"),
        ("G6200", "Utilities", "Utilities - Electricity & Water", "Electricity, Water & Cooling"),
        ("G6300", "Communications", "Telephone & Internet", "Communication Costs"),
        ("G6400", "Travel", "Travel & Entertainment", "Business Travel"),
        ("G6500", "Professional Fees", "Professional & Legal Fees", "Audit & Consultancy Fees"),
        ("G6600", "Insurance", "Insurance", "Insurance Premiums"),
        ("G6700", "Repairs & Maintenance", "Repairs & Maintenance", "Plant & Equipment Maintenance"),
        ("G6800", "Stationery & Supplies", "Printing & Stationery", "Office Supplies"),
        ("G6900", "IT & Software", "IT Software Subscriptions", "Software & Cloud Services"),
        ("G7000", "Bank Charges", "Bank Charges", "Bank & Finance Charges"),
        ("G7100", "Depreciation", "Depreciation - Office Equipment", "Depreciation - Furniture & IT"),
        ("G7200", "Licences & Government Fees", "Licenses & Government Fees", "Trade Licence & Permits"),
        ("G7300", "Marketing & Advertising", "Marketing & Advertising", "Advertising & Promotions"),
        ("G7400", "Vehicle & Fleet", "Vehicle Running Costs", "Fleet Fuel & Maintenance"),
    ]
    fmap = {d: gl for (gl, d, *_ ) in FOODS_GA}
    bmap = {d: gl for (gl, d, *_ ) in BEV_GA}
    for (ga_code, gname, fdesc, bdesc) in group:
        ws.append([1100, fmap[fdesc], fdesc, ga_code, gname, "General & Administrative"])
    for (ga_code, gname, fdesc, bdesc) in group:
        ws.append([1200, bmap[bdesc], bdesc, ga_code, gname, "General & Administrative"])
    # NOTE: 71190 Sundry Expenses intentionally NOT mapped (planted issue)
    style_sheet(ws, [14, 18, 34, 15, 28, 26])
    ws2 = wb.create_sheet("NOTES")
    for r in [["Group Chart of Accounts mapping - Falcon Crest Group (1000)"],
              ["Maintained by Group Finance. Each local G&A GL account must map to exactly one group account."],
              ["Revenue, COGS and payroll are reported on standard lines and need no GL mapping."],
              ["SYNTHETIC DEMO DATA - fictional companies."]]:
        ws2.append(r)
    for row in ws2.iter_rows():
        for c in row:
            c.font = Font(name=FONT)
    ws2["A1"].font = Font(name=FONT, bold=True)
    ws2.column_dimensions["A"].width = 100
    wb.save(str(OUT / "FCG_1000_Group_GL_Mapping.xlsx"))


if __name__ == "__main__":
    main()
