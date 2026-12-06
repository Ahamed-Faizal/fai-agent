# FAI – Finance AI

An AI agent that automates the month-end FP&A cycle for a multi-entity group: from ERP extract to an approved subsidiary MIS and BRM deck, a group discrepancy review with query emails, and a consolidated group pack. Built for the **Create AI Agents Championship** (Dubai Chamber of Digital Economy), Best Business Agent category.

> **Code calculates, Claude interprets, people approve.**

**All data in this repository is synthetic.** Falcon Crest Group, Dune & Date Foods LLC and Mirage Sips FZE are fictional companies.

**Live app:** https://fai-agent.streamlit.app/ (no install needed; synthetic data; each visitor gets a private sandbox)

## What it does

| Step | Who | What happens |
|---|---|---|
| 1 | FAI Sub. Agent | Validates the ERP extract (7 checks), calculates YTD variances, price/volume/mix and GP bridges, materiality (5% AND AED 50k), top 5 drivers and a Nov–Dec forecast with sensitivity. |
| 2 | Claude + checker | Claude writes the commentary from the calculated numbers only. A code checker rejects any number, direction word or reason not in the data; one rewrite, then a person decides. |
| 3 | Subsidiary FM | Approves, edits or rejects the pack (3 rejections escalate to the Group FM). |
| 4 | FAI Grp. Agent | Checks G1–G6 (approval, consistency, tie-outs, commentary re-check, GL mapping, intercompany at invoice level) and drafts query emails. |
| 5 | Group FM | Approves each query email; consolidation is blocked until data is clean (or overridden with a reason). |
| 6 | FAI Grp. Agent | Consolidates with IC elimination, writes group commentary, and publishes the group MIS (PDF) and BRM deck (PowerPoint). |
| 7 | Ask FAI | The CFO asks questions in plain language ("what if rice costs rise 10%?"). Claude answers by calling FAI's own tools; what-ifs are re-run in code; every number in the answer is traced to the tool results or the answer is withheld. |

## Repository layout

```
app.py                 Streamlit web app (5 screens + execution log)
fai/                   Engine, forecast, checker, workflow, group agent, report and deck builders
fai/fai_llm.py         Live Claude calls with the check-and-rewrite loop and cost logging
fai/fai_ask.py         Ask FAI: 9 tools (look-ups, what-if, goal-seek), tool-use loop and answer checker
fai/fai_pipeline.py    The steps the app calls (no UI code, fully testable)
fai/prompts/           Claude instructions for subsidiary and group commentary
fai/assumptions/       Finance Manager forecast assumptions and reasons (synthetic)
fai/commentary/        Commentary written earlier by Claude, used in Demo mode
data/                  Synthetic ERP extracts and the group GL mapping
tools/                 Scripts that generate the synthetic data
docs/test_logs/        Test and back-test results
```

## Run the tests

```bash
cd fai
python test_fai_sub_engine.py     # 42 tests
python test_fai_grp_agent.py      # 20 tests
python test_fai_forecast.py       # 16 tests
python test_fai_ask.py            # 10 tests
python scenario_month_end.py      # two-round month-end scenario
```

## Deploy (Streamlit Community Cloud)

1. Main file: `app.py`. Python 3.12.
2. In **Advanced settings → Secrets**, add:

   ```toml
   ANTHROPIC_API_KEY = "sk-ant-..."
   # optional: FAI_MODEL = "claude-sonnet-5-5"
   ```

3. `packages.txt` installs Chromium for PDF export. If it ever fails to install, delete `packages.txt`; the app then offers the MIS as HTML (print to PDF from the browser).

Without an API key the app runs in **Demo mode** using commentary Claude wrote earlier for this synthetic data, through the same checker.

## Security

- The API key lives only in the hosting platform's secrets store. `.streamlit/secrets.toml` is git-ignored.
- Only summarised figures are sent to Claude, never raw ledgers.
- Each browser session is a private sandbox; each session is limited to 12 live Claude calls, and the Anthropic workspace has a monthly spend limit.
