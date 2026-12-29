# FAI – Finance AI

An AI agent that runs the month-end FP&A close for a multi-entity group: from the ERP extracts to an approved MIS report and BRM deck for each subsidiary, a group discrepancy review with query emails, and a consolidated group pack – with an Arabic executive summary and a question screen for the CFO. Built for the **Create AI Agents Championship** (Dubai Chamber of Digital Economy), Best Business Agent category.

> **Code calculates, Claude interprets, people approve.**

**All data in this repository is synthetic.** Falcon Crest Group (the head office), Dune & Date Foods LLC and Mirage Sips FZE are fictional companies.

**Live app:** https://fai-agent.streamlit.app/ – no install; each visitor gets a private sandbox.

## Try it in 5 minutes

1. Open the app. On **page 1**, open *Demo files* and download the three synthetic ERP extracts.
2. Optional: in the sidebar, enter your email address and tick *Send me the approval emails* – you then approve from your inbox, as each Finance Manager would.
3. **Drop the Dune & Date Foods and Mirage Sips v1 files** into the upload box. The upload is the trigger: FAI reads which company each file belongs to, calculates the variances and asks each Finance Manager for the reasons and forecast methods (sample answers are filled in). Submit both, and Claude writes both packs at the same time.
4. Approve both packs (email link or page 2). The group review starts by itself, finds 2 discrepancies at Mirage Sips, blocks consolidation and drafts a query email; approve it.
5. **Drop the Mirage Sips v2 file** (the corrected extract), submit the Finance Manager's reasons and approve it. The review re-runs by itself, comes back clean, and FAI consolidates and builds the group MIS and BRM, with no button to press, then emails both to the Group Finance Manager for the records.
6. On **page 5, Ask FAI**, ask the CFO's questions in English or Arabic – for example *"What if rice costs rise another 10% from December?"* or *"لماذا الربح التشغيلي للمجموعة أقل من الموازنة؟"*
7. **Page 6** shows the execution log: every step, approval, email and Claude call with its tokens, cost and time.

## What it does

| Step | Who | What happens |
|---|---|---|
| 1 | Finance team | Drops the month-end ERP extracts into FAI. |
| 2 | FAI Sub. Agent (code) | 22 validation checks (7 P&L, 15 balance sheet); YTD variances, price/volume/mix and GP bridges, materiality (5% AND AED 50k), top 5 drivers; balance sheet, cash flow, working capital days, ageing, stock near expiry; Nov–Dec forecast with a sensitivity; rule-based decision candidates. |
| 2a | Subsidiary FM | Explains each material variance and picks the forecast method for it, on a screen FAI fills from its calculations. Claude waits for these answers. |
| 3 | Claude + checker | Claude writes the commentary from the calculated numbers and the Finance Manager's reasons only, all subsidiaries at once. A driver with no reason is shown as "no reason given by the Finance Manager – to confirm"; the MIS and BRM say who gave the reasons and when. A code checker rejects any number, direction word, unit style or decision not in the data; one rewrite, then a person decides. |
| 4 | Claude + checker | Claude translates the executive summary into Arabic with a fixed glossary; code confirms every number matches the English, or the pack goes ahead in English only. |
| 5 | Subsidiary FM | Approves with one click on the email's Approve button (no second click in the app), or sends back with a comment, or decides in the app; the email carries the MIS report (PDF) and the BRM deck (PowerPoint). 3 send-backs escalate to the Group FM. |
| 6 | FAI Grp. Agent | Starts when the last pack is approved. Checks G1–G6 (approval, consistency, tie-outs, commentary re-check, GL mapping, intercompany at invoice level) and drafts query emails. |
| 7 | Group FM | Approves each query email (from an email link) before it is sent; can override a discrepancy with a reason. |
| 8 | FAI Grp. Agent | On a clean review, automatically consolidates the subsidiaries and the head office (intercompany, dividend and investment eliminations, 5 group balance sheet checks), writes the group commentary and Arabic summary, and publishes the group MIS (PDF) and BRM deck (PowerPoint), which it emails to the Group FM for the records. |
| 9 | Ask FAI | The CFO asks questions in English or Arabic. Claude answers through 12 FAI tools (look-ups, balance sheet, ledgers, stock near expiry, what-ifs from a chosen month, profit targets) that calculate in code; an answer with a number that cannot be traced to FAI's data is withheld. |

## Repository layout

```
app.py                 Streamlit web app (6 pages, email approval landing page)
fai/fai_pipeline.py    The steps the app calls (no UI code, fully testable)
fai/fai_sub_engine.py  Subsidiary engine: validation, variances, bridges, materiality, drivers
fai/fai_bs_engine.py   Balance sheet, cash flow, working capital, ageing, stock near expiry; group balance sheet
fai/fai_forecast.py    Nov–Dec forecast, sensitivity and back-test
fai/fai_grp_engine.py  Group review (G1–G6), query emails, consolidation; fai_hq.py reads the head office
fai/fai_commentary_check.py   The guardrail checker for every Claude text
fai/fai_llm.py         Claude calls with the check-and-rewrite loop and cost logging
fai/fai_arabic.py      Arabic executive summary: glossary, translation, number-match check
fai/fai_ask.py         Ask FAI: 12 tools, tool-use loop and answer checker
fai/fai_mail.py        Approval emails (Resend): one-time links, limits, landing page decisions
fai/fai_report.py, fai_grp_report.py   MIS reports (HTML → PDF)
fai/fai_deck.py        BRM decks (PowerPoint, native charts, Arabic slide)
fai/prompts/           Claude instructions for subsidiary and group commentary
fai/assumptions/       Finance Manager forecast assumptions and reasons (synthetic)
fai/commentary/        Commentary and Arabic summaries written earlier by Claude, used in Demo mode
data/                  Synthetic ERP extracts, head-office extract and the group GL mapping
tools/                 Scripts that generate the synthetic data
docs/test_logs/        Test and back-test results
```

## Run the tests

```bash
cd fai
python test_fai_sub_engine.py     # 59 tests – subsidiary engine, checker, workflow, Finance Manager reasons
python test_fai_bs_data.py        #  8 tests – synthetic balance sheet data
python test_fai_bs_engine.py      # 25 tests – balance sheet engine and group balance sheet
python test_fai_forecast.py       # 16 tests – forecast and back-test
python test_fai_grp_agent.py      # 21 tests – group review, query emails, consolidation
python test_fai_ask.py            # 27 tests – Ask FAI tools and answer checks
python test_fai_mail.py           # 12 tests – approval emails (one-click approve) and the group pack for the records
python test_fai_arabic.py         #  7 tests – Arabic summary and Arabic answers
python scenario_month_end.py      # the two-round month-end scenario
```

175 tests, no network needed (Claude and email are mocked).

## Run it yourself

```bash
pip install -r requirements.txt
streamlit run app.py
```

PDF export needs Chromium; Arabic text needs an Arabic font (`packages.txt` installs both on Streamlit Community Cloud). Without them the MIS is offered as HTML.

Secrets (Streamlit **Advanced settings → Secrets**, or `.streamlit/secrets.toml` locally – git-ignored):

```toml
ANTHROPIC_API_KEY = "sk-ant-..."        # without it the app runs in Demo mode
# optional
FAI_MODEL = "claude-sonnet-5-5"
FAI_EFFORT = "medium"
# optional: real approval emails (Resend)
RESEND_API_KEY = "re_..."
FAI_EMAIL_FROM = "FAI <approvals@your-domain>"
FAI_APP_URL = "https://your-app.streamlit.app"
```

**Demo mode** (no API key) uses commentary and Arabic summaries Claude wrote earlier for this synthetic data, through the same checker. Ask FAI needs a live key.

## Security and limits

- API keys live only in the hosting platform's secrets store; nothing secret is in this repository.
- Only summarised figures (totals, variances, drivers, largest accounts) are sent to Claude, never raw ledgers.
- Each browser session is a private sandbox, limited to 12 live commentary calls; the Anthropic workspace has a monthly spend limit.
- Approval emails carry one-time links that expire after 24 hours; at most 12 emails per session and 50 a day.
