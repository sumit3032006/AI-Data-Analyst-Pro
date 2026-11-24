# AI Data Analyst Pro

A standalone, local-first data analysis app that replaces an n8n "AI Data Analyst" workflow.
Upload files, clean them, explore an auto-generated dashboard, ask questions in plain language, export reports and email them.
**All application logic lives in one file: `ai_data_analyst_pro.py`.** It is fully usable **without any API key**.

## Install (Windows, PowerShell or Command Prompt)

Requires **Python 3.11, 3.12 or 3.13** (python.org). Python 3.14+ is not yet supported.

```bat
cd path\to\AI_Data_Analyst_Pro
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Run

```bat
streamlit run ai_data_analyst_pro.py --server.maxUploadSize 1024 --browser.gatherUsageStats false
```
or just double-click **`run.bat`** (creates the venv, installs requirements on first run, starts the app).
The app opens at http://localhost:8501. The folder structure (`data/`, `exports/`, `storage/`, `logs/`, ...) is created automatically at start-up and re-created if you delete it.

## Run with Docker
```bat
docker compose up --build
```
The container exposes port 8501 and includes a healthcheck on `/_stcore/health`. Persisted data lives in named volumes. Set `AI_API_KEY`, `SMTP_PASSWORD` and `ADAP_APP_PASSWORD` in the environment or an `.env` file.

## Optional access gate
Set `ADAP_APP_PASSWORD` to a long random value to require a password before using the app. The gate uses `hmac.compare_digest` with a 5-attempt / 60-second lockout. For internet-facing use, also serve over HTTPS and put the app behind an identity-aware proxy.

First steps: **Overview → Load sample** (sales sample = customers, orders, products with relationships) or **Data Workspace → Upload**.

## Workflow

Upload → Process → Review → Analyze → Dashboard → Ask AI → Export → Email

| Page | What it does |
|---|---|
| Overview | Workflow tracker, headline KPIs, top insights, data health, recent reports |
| Data Workspace | Upload, files, tables, schema, preview (search/sort/filter/paginate), cleaning with preview + undo, relationship explorer, quality |
| AI Analyst | Chat. Built-in analytics without a key; optional OpenAI-compatible provider. Shows tables/columns used, SQL, plan, calculation, result table/chart |
| Dashboard Studio | Domain-aware KPIs and charts (sales / HR / finance / generic), filters, edit/add/remove charts, drill-down, downloads, save/load, advanced analytics |
| Reports & Exports | Excel, PDF, interactive HTML, CSV, Power BI/Tableau bundles; each file is re-opened and validated |
| Email Center | Compose, preview, attach, test email, send only after explicit confirmation |
| Profile & Settings | Profile, theme, performance, AI provider, SMTP, encrypted vault, sessions/history, cleanup tool, privacy notice, diagnostics |

## Supported input formats
`xlsx, xls (needs xlrd), xlsm, csv, tsv, json (incl. JSON Lines), parquet, pdf (table extraction), txt, docx (tables + text), xml, html (tables), zip, png/jpg (OCR, needs Tesseract)`.
Extension **and** content are validated, filenames are sanitised, size is limited (default 200 MB, configurable), ZIP files are extracted safely (path traversal, symlinks, nested archives, zip bombs and file-count limits are blocked). Not every file is treated as data: a PDF or text file with no tables is kept as text only. Excel sheets and PDF tables are selectable before import.

## Export formats
* **Excel (.xlsx)**: Executive Summary, KPIs, Raw Data, Cleaned Data, Pivot Summaries, Analysis, Chart Data, Charts (native Excel charts), Insights, Data Dictionary, Data Quality. Excel tables, freeze panes, filters, number/date formats, conditional formatting. Large sheets are capped at 200,000 rows (use CSV for the full data).
* **PDF**: title, dataset summary, executive summary, KPI cards, charts, findings, recommendations, data-quality notes, header/footer. Charts use Kaleido if installed, otherwise matplotlib (no browser needed).
* **Interactive HTML**: one offline file with Plotly embedded, KPI cards, insights and live category/date filters (recomputed in the browser). Above 100,000 rows the live filters use a random sample (stated in the file).
* **CSV**: original, cleaned, filtered, analysis tables, insights.
* **Power BI / Tableau bundle (.zip)**: per-table CSVs, structured Excel, data dictionary, suggested relationships, metric definitions with starter DAX / Tableau calculations. **This is NOT a native .pbix, .twb or .twbx file; those formats are not generated.**

## AI provider setup (optional)
Profile & Settings → **Security**: create the vault (master password, 8+ characters). Then **AI provider**: enter name, base URL (with version path), model, temperature, max tokens, timeout and API key → *Save* → *Test connection* (sends only a short test prompt; shows connectivity, model availability, latency).

| Provider | Base URL |
|---|---|
| OpenAI | `https://api.openai.com/v1` |
| Local Ollama | `http://localhost:11434/v1` (no key needed) |
| LM Studio | `http://localhost:1234/v1` |
| Any OpenAI-compatible gateway | its `/v1` URL |

**Safety design:** the model never runs code. It receives schema, relationships and aggregates and returns a JSON plan (Pydantic-validated; allowlisted operations: aggregate, group_by, top_n, trend, mom_growth, correlation, compare, outliers, forecast, or a validated read-only SELECT). A validator checks tables/columns/operators; DuckDB (external access disabled) runs it; real results go back to the model to write the explanation. SQL validation allows a single SELECT only and blocks DDL/DML/PRAGMA/ATTACH/COPY/file and network functions and unknown tables. Numbers in the explanation are cross-checked against the computed results and flagged if unmatched. **External providers require your consent each session** and receive no full datasets (see Privacy page). If a provider fails or returns an invalid plan, the built-in planner answers instead.

## Email setup (SMTP)
Profile & Settings → **Email (SMTP)**: pick a preset (Gmail, Outlook, Yahoo, Custom), enter username, From address and password, save. Security modes: STARTTLS (587), SSL (465); unencrypted SMTP is only allowed for `localhost` test servers.

**Gmail app password (never use your normal Gmail password):**
1. Turn on 2-Step Verification in your Google Account (Security).
2. Open https://myaccount.google.com/apppasswords and create an app password.
3. Paste the 16-character code as the SMTP password; host `smtp.gmail.com`, port 587 + STARTTLS (or 465 + SSL), username = full Gmail address.

OAuth2 (XOAUTH2) is **not implemented**; app passwords are the supported method. Sending flow: *Review & send* → confirmation screen (recipients, BCC, attachments) → tick the confirmation → *Send*. Nothing is sent without it. BCC addresses are in the SMTP envelope only, never in headers. Only files from the app's export folders can be attached.

## Security
* API keys and the SMTP password are encrypted with **Fernet**; the key comes from your master password via **PBKDF2-HMAC-SHA256 (480,000 iterations, random salt)**; stored in `storage/credentials.enc`. Secrets are never shown, logged (a redacting log filter masks key/password patterns) or placed in exports.
* Optional `.env` (copy `.env.example`) provides `AI_API_KEY` / `SMTP_PASSWORD` in memory only.
* Raw data is never modified; cleaning actions need preview + confirmation, are logged and reversible. Datasets are not written to the workspace unless you enable it (Settings → Data & performance).

## Folder structure
```
AI_Data_Analyst_Pro/
  ai_data_analyst_pro.py  requirements.txt  README.md  .env.example  .gitignore  run.bat
  config/app_config.json         non-secret settings
  data/uploads | processed | workspace | sample_data
  exports/excel | pdf | html | csv | powerbi_tableau
  reports/history  storage/app.db  storage/credentials.enc  logs/app.log  temp/  assets/icons|images|styles
```
Deleting generated files is always your choice: Settings → **Storage & cleanup** (per category, with confirmation).

## Tested (actual results from the build)
All run against the final file on Windows / Python 3.11.9 (venv) plus external regression suites.
| Suite | Result |
|---|---|
| Ingestion & robustness (49): csv/tsv/xlsx/xlsm/xls/json/jsonl/parquet/xml/html/docx/pdf/txt/png, multi-sheet, header offset, encodings, ZIP incl. path-traversal / zip-bomb / nested / too many files, fake / truncated / corrupt files, size limit, 500k-row CSV | 49/49 |
| AI provider with a mock OpenAI-compatible server (29): diagnostics, wrong key, plan execution, hallucinated columns, injection plans (DROP, multi-statement, `read_csv`, bad aggregation), consent gate, fabricated-number detection, built-in planner, tiny-data warnings; plus 16 direct SQL-validator attack strings, all blocked | 29/29 |
| Exports (30): Excel reload with openpyxl + LibreOffice conversion, native charts, conditional formats, PDF (pages, chart images, sections), HTML (offline, JS filter executed in Node), BI bundle, no secrets in any export or log | 30/30 |
| Email + workspace (18): local SMTP debug server, attachments, BCC, confirmation gate, validation, header injection, sessions, cleanup safety | 18/18 |
| Streamlit AppTest (50): every page/tab/section, sample data, relationships, dashboards, AI chat, UI SQL box, exports from the UI, email confirm gate, vault | 50/50 |
| Real browser (Chromium) against `streamlit run`: dir creation, real file upload, all pages, no error boxes or JS errors | passed |

500k-row CSV (33 MB) on this machine: ingest 0.4 s, profile 0.9 s, dashboard (7 charts) 1.6 s, DuckDB group-by 0.02 s, HTML 1.3 s, PDF 2.0 s, Excel ~20 s, peak memory ~2 GB.
Bugs found by this testing and fixed are listed in the build report.

## Limitations (please read)
* **Not tested on Windows.** Development and tests ran on Linux. `run.bat` and the install commands follow standard Windows practice but have not been executed on Windows.
* The AI path was tested against a **mock** OpenAI-compatible server, not a live provider.
* OCR needs the Tesseract program installed (https://github.com/UB-Mannheim/tesseract/wiki) plus `pytesseract`; without it images show a clear message. OCR was not exercised with a real Tesseract.
* `.xls` needs `xlrd`. PDF table extraction works for ruled/structured tables; scanned PDFs need OCR (not automatic).
* PBIX / TWB / TWBX are **not** produced; BI bundles are CSV/Excel + metadata.
* Streamlit does not support drag-to-resize dashboard layouts; charts sit in a 2-column grid you edit with *Edit / Add / Remove*.
* Dark theme styles the app shell; data grids follow Streamlit's own theme.
* Forecasts are simple trend (+ seasonality when 2 full years) extrapolations, shown only with 12+ regular periods and always with a backtest-based reliability warning.
* PDF charts without Kaleido are drawn with matplotlib and look simpler than the interactive ones.
* Peak memory is ~4 bytes per cell of working copies; very large files (several million rows) on 8 GB laptops may be slow. The CSV loader stops at 3,000,000 rows with a warning.
* Excel export caps raw/cleaned sheets at 200,000 rows each.
