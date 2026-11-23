<!-- TODO before publishing: fill the GitHub URL and add a screenshot. -->

# Freyja — a light, hands-on ERP

Freyja is a practical ERP for small manufacturers and distributors: stock,
purchasing, sales, manufacturing and a clean hand-off to accounting — in one
small program you can actually read and run yourself. It started as a
decision-support stock tool and grew into a full light ERP, built step by step
around one idea: **the software adapts to how people work, not the other way
round.**

It runs as a single Python service with a SQLite database and a plain
HTML/JavaScript front end. No build step, no cloud account, no heavy stack —
clone it, run one command, open a browser.

<!-- ![Freyja](docs/screenshot.png) -->

## What it does

- **Parts & stock** — multi-company, multi-warehouse, bins, stock statuses,
  units with conversions, weighted-average landed cost, lot & serial
  traceability, cycle counts and a full movement history. Stock only ever
  changes through movements, never by editing the database.
- **Purchasing** — suppliers and packs (buy by the box), reorder proposals,
  purchase orders, goods receipt, supplier and cost invoices with a three-way
  match, and landed-cost allocation.
- **Sales** — quotations, orders, deliveries, picking, customer invoices and
  credit notes, customer price lists and quantity breaks, kits, interventions
  for services.
- **Reordering** — classic min/max and safety-stock rules **and DDMRP** buffers
  with the traffic-light priority.
- **Manufacturing** — bills of materials with revisions, routings, cost centres
  and labour, manufacturing orders with real costing, MRP, capacity planning,
  S&OP, equipment rentals, multi-level orders, and **subcontracting** (send
  components out, invoice the difference onto the order).
- **Finance** — balanced, locked journal entries from the documents, account
  determination, VAT, departments and projects, CSV export and a pull API; an
  optional ERPNext connector. Freyja does not keep the books — it hands the
  accountant clean entries.
- **Throughout** — users, profiles and fine-grained permissions; a full change
  log; Excel import for every kind of master data; printed PDF documents and
  e-mail drafts.

## Status — what is not built yet

Checked against the code (not the notes) in November 2026. 139 automated tests pass.

**Needed before customers use it in Belgium or France**
- **Structured e-invoices.** Invoices are PDFs only. Peppol IDs and French
  routing codes are stored on third parties, but no UBL / Peppol BIS or
  Factur-X file is produced and nothing connects to Peppol or a French
  approved platform. Belgium requires this for domestic B2B since
  1 January 2026; France for SME issuing from 1 September 2027.
- **French counter sales to consumers.** If the counter takes payments from
  private customers in France, the anti-fraud VAT rules apply to that part
  (tamper-proof, secured, kept, archived records + a publisher attestation or
  certificate). Not built.

**Needed before running it on a network**
- **HTTPS / installation.** The app serves plain HTTP. On a network it needs
  a reverse proxy with a certificate, and a Windows service (or equivalent)
  so it starts with the server.
- **Volume test.** SQLite runs in WAL mode with a 15 s wait on locks; it has
  not been tested with several people posting at the same time on a large
  database.
- **Webshop access.** The API only accepts a signed-in user's token: there are
  no API keys for a shop or other system yet.

**Functional gaps (on the to-do list)**
- Barcodes and scanning · wave picking · shop-floor screen
- SMTP sending (e-mails are `.eml` drafts today)
- Pro-forma invoices and down payments · EU OSS VAT
- Warranty claims against a manufacturer
- Quality (inspection, non-conformities) · maintenance · forecasting ·
  manufacturing KPIs
- DDMRP rules 61 / 62 (Poisson variants) — listed in the rules but not
  calculated; parts on them are left out of reordering
- Screens are in English only (printed documents and e-mails already follow
  the recipient's language)

## Requirements

- Python 3.11+ (developed on 3.13)
- About 50 MB of disk. That's it — the database is a single file.
- A Chromium-based browser (Edge/Chrome/Chromium) is used, if present, to turn
  printed documents into stored PDFs. Without one, the HTML is stored instead.

## Run it

```bash
pip install -r requirements.txt
cd backend
python -m uvicorn main:app --reload      # on Windows: py -m uvicorn main:app --reload
```

Open <http://localhost:8000>.

The first time, Freyja creates an administrator **ADMIN** with a random password.
It is printed in the window that started the app and written to
`data/FIRST-ADMIN.txt`. Sign in with it, choose your own password (you must),
then delete that file. Create your real users from Parameters > Users.

### A demo to try first

```bash
cd backend
python demo.py                           # builds data/demo.db (a fictional company)
SM_DB=data/demo.db python -m uvicorn main:app --reload
```

Sign in as **DEMO / demo1234**. The demo has parts, stock, orders, a
manufacturing order and posted accounts, so you can click around without real
data. (On Windows PowerShell, set the database with `$env:SM_DB = "data/demo.db"`
on its own line before the uvicorn command.)

## Configuration (environment variables)

| Variable         | What it does                                                        |
|------------------|---------------------------------------------------------------------|
| `SM_DB`          | Path to the database file (default `data/stock.db`).                |
| `SM_ORIGINS`     | Comma-separated origins allowed to call the API (e.g. a webshop). Empty = same-origin only, which is the safe default. |
| `SM_BROWSER`     | Path to a Chromium browser for PDF rendering, if auto-detection fails. |
| `SM_NO_AUTO_PDF` | Set to `1` to skip storing PDFs of issued documents (used by the tests). |

## Getting back in (no master password)

There is no backdoor and no shared account. To recover an install when nobody
can sign in, run **on the machine that holds the database**:

```bash
cd backend
python admin_cli.py reset-admin ADMIN      # reset a user, make them full admin
python admin_cli.py support-user SUPPORT --generate   # a named support login the owner can disable
python admin_cli.py list-admins            # who has full Users access
```

The user must change the password at the first sign-in, and every change is in
the change log.

After 5 wrong passwords for one user code (or 20 on any codes) from the same
computer within 15 minutes, sign-in from there is refused for 15 minutes.
Restarting the app clears it.

## Backups

On startup and every 6 hours the app copies the database into the `backup`
folder next to it (`data/backup/` by default) and keeps the 20 most recent
copies of that database. They sit on the same disk as the database,
so also copy that folder somewhere else (another machine, a NAS, the cloud) —
a dead disk takes the backups with it.

## Tests

```bash
pip install pytest httpx
cd freyja                    # the project folder
py -m pytest
```

Each test runs on a fresh temporary database; your real data is never touched.

## Documentation

- **User guide** — [`docs/guide/`](docs/guide/): a short page per area.
- **Developer notes** — [`docs/DEVNOTES.md`](docs/DEVNOTES.md): how each module
  works, the tables, and the API.

## Licence

GNU General Public License v3.0 — see [`LICENSE`](LICENSE). You may use, study,
change and share it; if you distribute a modified version you must share your
changes under the same licence.

Copyright (C) 2026 PFB Project LTD — see [`COPYRIGHT`](COPYRIGHT).
