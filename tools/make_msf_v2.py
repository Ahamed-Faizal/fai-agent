"""Simulates Mirage Sips' ERP corrections after the group query (round 2)."""
import shutil
from openpyxl import load_workbook
from pathlib import Path as _P
OUT = _P(__file__).resolve().parent.parent / "data"  # synthetic data folder
src = str(OUT / "MSF_1200_ERP_Extract_FY2026_P10.xlsx")
dst = str(OUT / "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx")
shutil.copy(src, dst)
wb = load_workbook(dst)
info = wb["REPORT_INFO"]
for r in info.iter_rows():
    if r[0].value == "Extract Run Date/Time":
        r[1].value = "2026-11-08 10:15:42"
info.append([])
info.append(["Revision", "v2 - corrections after group review: IC invoice SI-1100-2610017 recorded; 71190 Sundry Expenses reclassified to 71070 Plant & Equipment Maintenance"])
ga = wb["GA_EXP_NATURE"]
hdr = [c.value for c in ga[1]]
ix = {h: i for i, h in enumerate(hdr)}
rows = list(ga.iter_rows(min_row=2))
maint = {(r[ix["PERIOD"]].value): r for r in rows if r[ix["GL_ACCOUNT"]].value == "71070" and r[ix["VERSION"]].value == "ACT"}
to_delete = []
moved = 0
for r in rows:
    if r[ix["GL_ACCOUNT"]].value == "71190":
        p = r[ix["PERIOD"]].value
        m = maint[p]
        m[ix["AMOUNT_AED"]].value = round(m[ix["AMOUNT_AED"]].value + r[ix["AMOUNT_AED"]].value, 2)
        moved += r[ix["AMOUNT_AED"]].value
        to_delete.append(r[0].row)
for rn in sorted(to_delete, reverse=True):
    ga.delete_rows(rn)
ic = wb["IC_TRANSACTIONS"]
style_src = ic[ic.max_row]
ic.append([1200, 1100, "PI-1200-2610058", "2026-11-03", 10, "IC_BILL", "SI-1100-2610017",
           "Purchase of date syrup from DDF - 100 drums (recorded late, Oct accrual)", 45000.00, "OPEN"])
for c_new, c_old in zip(ic[ic.max_row], style_src):
    c_new._style = c_old._style
bal = wb["IC_BALANCES"]
bal.cell(2, 7).value = 166500.00
wb.save(dst)
print("moved", round(moved, 2), "deleted rows", len(to_delete))
