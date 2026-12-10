"""
Builds the head-office books of Falcon Crest Group (company 1000) for the demo - SYNTHETIC DATA.

The head office owns Dune & Date Foods (1100) and Mirage Sips (1200), receives their dividends and runs the
group functions (executive office, group finance, group HR & legal). Its books are kept by Group Finance, so
FAI Grp. Agent reads them directly (no Sub. Agent package).

  data/FCG_1000_HQ_FY2026_P10.xlsx  REPORT_INFO, GA, PAYROLL, BS_BALANCES, CASH_FLOW_ITEMS
  data/FCG_1000_Group_GL_Mapping.xlsx  + mapping rows for company 1000

Balance sheet: investment in subsidiaries at cost = the subsidiaries' share capital (both founded by the
head office, so no goodwill). Closing cash is the balancing figure; opening retained earnings the plug.
Run: python tools/add_head_office.py
"""
from __future__ import annotations

from pathlib import Path

import openpyxl
import pandas as pd
from openpyxl.styles import Font, PatternFill

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = DATA / "FCG_1000_HQ_FY2026_P10.xlsx"
MAPPING = DATA / "FCG_1000_Group_GL_Mapping.xlsx"
OPEN, CLOSE = "BALANCE_2025-12-31", "BALANCE_2026-10-31"

# local account, description, group account, YTD budget, YTD actual, FY budget
GA = [
    ("900100", "Office Rent", "G6100", 450_000, 450_000.00, 540_000),
    ("900200", "Audit & Legal Fees", "G6500", 400_000, 565_400.00, 480_000),   # M&A due diligence, one-off
    ("900300", "Board & Governance Fees", "G6500", 200_000, 200_000.00, 240_000),
    ("900400", "Group IT & Software", "G6900", 150_000, 158_200.00, 180_000),
    ("900500", "Travel", "G6400", 150_000, 171_800.00, 180_000),
    ("900600", "Communications", "G6300", 40_000, 38_600.00, 48_000),
    ("900700", "Bank Charges", "G7000", 30_000, 29_100.00, 36_000),
    ("900800", "Directors' & Officers' Insurance", "G6600", 80_000, 80_000.00, 96_000),
]
GA_REASONS = {"900200": "One-off due diligence fees for a possible acquisition (AED 165k), approved by the Board."}
# cost centre, department, HC actual, HC budget, Emirati, YTD budget, YTD actual, FY budget, EOSB in actual
PAY = [
    ("HQ-EXE", "Group Executive Office", 3, 3, 2, 1_350_000, 1_350_000.00, 1_620_000, 67_500.00),
    ("HQ-FIN", "Group Finance", 5, 6, 2, 1_250_000, 1_152_300.00, 1_500_000, 57_615.00),
    ("HQ-HRL", "Group HR & Legal", 4, 4, 2, 700_000, 712_600.00, 840_000, 35_630.00),
]
PAY_REASONS = {"HQ-FIN": "Group FP&A Manager vacancy since June; the replacement joins in January 2027."}
DIVIDENDS = {1100: 3_000_000.00, 1200: 2_000_000.00}       # received from subsidiaries (paid out of their cash)
SUB_SHARE_CAPITAL = {1100: 5_000_000.00, 1200: 4_000_000.00}
EOSB_PAID = 0.0


def build():
    ga_act = sum(x[4] for x in GA)
    pay_act = sum(x[6] for x in PAY)
    eosb_charge = sum(x[8] for x in PAY)
    profit = sum(DIVIDENDS.values()) - ga_act - pay_act
    o = dict(cash=3_400_000.00, prepay=150_000.00, inv=sum(SUB_SHARE_CAPITAL.values()), accr=420_000.00,
             eosb=1_100_000.00, sc=10_000_000.00)
    o["re"] = o["cash"] + o["prepay"] + o["inv"] - o["accr"] - o["eosb"] - o["sc"]
    c = dict(prepay=180_000.00, inv=o["inv"], accr=510_000.00, eosb=o["eosb"] + eosb_charge - EOSB_PAID,
             sc=o["sc"], re=o["re"], pfp=profit)
    c["cash"] = round(c["accr"] + c["eosb"] + c["sc"] + c["re"] + c["pfp"] - c["prepay"] - c["inv"], 2)
    # trial-balance style: debit +, credit -
    bs = [
        ("1000-1010", "Assets", "Cash and bank", o["cash"], c["cash"]),
        ("1000-1300", "Assets", "Prepayments and other receivables", o["prepay"], c["prepay"]),
        ("1000-1700", "Assets", "Investment in subsidiaries", o["inv"], c["inv"]),
        ("1000-2200", "Liabilities", "Accruals and other payables", -o["accr"], -c["accr"]),
        ("1000-2500", "Liabilities", "End-of-service benefits", -o["eosb"], -c["eosb"]),
        ("1000-3000", "Equity", "Share capital", -o["sc"], -c["sc"]),
        ("1000-3100", "Equity", "Retained earnings", -o["re"], -c["re"]),
        ("1000-3900", "Equity", "Profit for the period", 0.0, -c["pfp"]),
    ]
    assert abs(sum(x[3] for x in bs)) < 0.01 and abs(sum(x[4] for x in bs)) < 0.01
    cash_items = [("DIVIDEND_RECEIVED_1100", "Dividend received from Dune & Date Foods", DIVIDENDS[1100]),
                  ("DIVIDEND_RECEIVED_1200", "Dividend received from Mirage Sips", DIVIDENDS[1200]),
                  ("EOSB_PAID", "End-of-service benefits paid", -EOSB_PAID),
                  ("DIVIDEND_PAID", "Dividend paid to shareholders", 0.0)]

    sheets = {
        "REPORT_INFO": pd.DataFrame([
            ["COMPANY_CODE", 1000], ["COMPANY_NAME", "Falcon Crest Group (head office)"], ["FISCAL_YEAR", 2026],
            ["PERIOD_TO", 10], ["CURRENCY", "AED"], ["BUDGET_VERSION", "BUD2026_V1 (Board approved Dec-2025)"],
            ["PREPARED_BY", "Group Finance"], ["FORECAST_METHOD", "Nov-Dec head-office costs at budget"],
            ["DATA_NOTICE", "SYNTHETIC DEMO DATA - fictional company"]], columns=["FIELD", "VALUE"]),
        "GA": pd.DataFrame([[x[0], x[1], x[2], x[4], x[3], x[5], GA_REASONS.get(x[0], "")] for x in GA],
                           columns=["GL_ACCOUNT", "GL_DESCRIPTION", "GROUP_ACCOUNT", "YTD_ACTUAL_AED",
                                    "YTD_BUDGET_AED", "FY_BUDGET_AED", "REASON"]),
        "PAYROLL": pd.DataFrame([[x[0], x[1], x[2], x[3], x[4], x[2] - x[4], x[6], x[5], x[7], x[8],
                                  PAY_REASONS.get(x[0], "")] for x in PAY],
                                columns=["COST_CENTER", "DEPARTMENT", "HEADCOUNT_ACTUAL", "HEADCOUNT_BUDGET",
                                         "EMIRATI", "EXPATRIATE", "YTD_ACTUAL_AED", "YTD_BUDGET_AED",
                                         "FY_BUDGET_AED", "EOSB_ACCRUAL_AED", "REASON"]),
        "BS_BALANCES": pd.DataFrame(bs, columns=["GL_ACCOUNT", "BS_SECTION", "BS_LINE", OPEN, CLOSE]),
        "CASH_FLOW_ITEMS": pd.DataFrame(cash_items, columns=["ITEM", "DESCRIPTION", "AMOUNT_AED"]),
    }
    with pd.ExcelWriter(OUT, engine="openpyxl") as xw:
        for n, df in sheets.items():
            df.to_excel(xw, sheet_name=n, index=False)
    wb = openpyxl.load_workbook(OUT)
    for ws in wb.worksheets:
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="DDEBF7")
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = max(12, min(48, max(len(str(c.value or ""))
                                                                                      for c in col) + 2))
    wb.save(OUT)

    # group mapping rows for the head office's local accounts
    m = pd.read_excel(MAPPING, sheet_name=None, dtype={"LOCAL_GL_ACCOUNT": str})
    gm = m["GL_MAPPING"]
    gm = gm[gm.COMPANY_CODE != 1000]
    names = gm.drop_duplicates("GROUP_ACCOUNT").set_index("GROUP_ACCOUNT").GROUP_ACCOUNT_NAME
    cols = list(gm.columns)
    rows = []
    for x in GA:
        row = {k: None for k in cols}
        row.update({"COMPANY_CODE": 1000, "LOCAL_GL_ACCOUNT": x[0], "GROUP_ACCOUNT": x[2],
                    "GROUP_ACCOUNT_NAME": names[x[2]], "FS_LINE": "General & Administrative"})
        for k in cols:
            if k.startswith("LOCAL") and "DESC" in k:
                row[k] = x[1]
        rows.append(row)
    gm = pd.concat([gm, pd.DataFrame(rows, columns=cols)], ignore_index=True)
    with pd.ExcelWriter(MAPPING, engine="openpyxl") as xw:
        gm.to_excel(xw, sheet_name="GL_MAPPING", index=False)
        for n, df in m.items():
            if n != "GL_MAPPING":
                df.to_excel(xw, sheet_name=n, index=False)
    print(f"{OUT.name}: cash {o['cash']:,.0f} -> {c['cash']:,.0f}; profit for the period {profit:,.0f} "
          f"(dividends {sum(DIVIDENDS.values()):,.0f} less costs {ga_act + pay_act:,.0f}); mapping rows {len(rows)}")


if __name__ == "__main__":
    build()
