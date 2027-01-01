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
- **Options** — size, colour, wheels on a made part: each choice swaps or adds
  parts, and an order gets its own build with its own cost.
- **Workshop** — repairs on any brand, warranty per bike and per part, claims on
  suppliers, and a passport with everything that happened to a bike.
- **Website** — a plain configurator block for your own site; quote requests come
  back into Freyja, which never has to be reachable from the internet.
- **Finance** — balanced, locked journal entries from the documents, account
  determination, VAT, departments and projects, CSV export and a pull API; an
  optional ERPNext connector. Freyja does not keep the books — it hands the
  accountant clean entries.
- **Throughout** — users, profiles and fine-grained permissions; a full change
  log; Excel import for every kind of master data; printed PDF documents and
  e-mail drafts.

## Status — what is not built yet

Checked against the code (not the notes) in December 2026. 220 automated tests pass.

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
- **Volume test.** SQLite runs in WAL mode with a 15 s wait on locks; it has
  not been tested yet with several people posting at the same time on a large
  database.
- **Webshop access.** The website block asks for quotes; there is no online payment
  and no API key for other systems yet.

**Functional gaps (on the to-do list)**
- Wave picking · shop-floor screen · scanning from a phone camera
- Pro-forma invoices and down payments · EU OSS VAT
- Quality (inspection, non-conformities) · maintenance · forecasting ·
  manufacturing KPIs
- Screens are in English only (printed documents and e-mails already follow
  the recipient's language)

## Install it (Windows)

Download **`Freyja-Setup-1.1.0.exe`** from the
[Releases](https://github.com/pfbproject/freyja/releases) page and run it. Nothing
else is needed: Python and everything Freyja uses come inside the installer.

> Windows may show **"Windows protected your PC — unknown publisher"** the first
> time: the installer is not signed yet. Click **More info → Run anyway**.

The installer asks one question:

- **Just this computer** (recommended for one person) — Freyja runs on this PC
  only and opens from the desktop icon in its own window. It starts quietly when
  you log in to Windows. Nothing is shared on the network.
- **Server for my team** — this computer stays on and the other laptops use
  Freyja through the network at `https://<computer name>:8443`. Freyja starts
  with Windows (before anybody logs in), makes its own HTTPS certificate and
  opens the Windows firewall for the office network.

The first time Freyja opens, it asks for the **administrator password** (user
**ADMIN**) and a **second place for the backups** (see Backups). Your data lives
in `C:\ProgramData\Freyja\data` and is never removed by an update or an uninstall.
To update, run the newer installer: it keeps your choice and your data.

### The laptops in "Server for my team"

Each laptop opens `https://<server name>:8443` in Edge or Chrome. The first time,
the browser warns that the connection is not private, because the certificate
was made by your own server rather than bought. Once per laptop:

1. On the sign-in page, download the **certificate installer** and **the
   certificate** (or copy both from the server: Start menu → Freyja →
   *Certificate for the laptops*), into the same folder.
2. Double-click `install-freyja-certificate` and answer **Yes**. No
   administrator rights needed.
3. Restart the browser. The warning is gone for good, and the connection is
   encrypted.

A company with its own domain and certificate can use it instead: add
`cert_file = …` and `key_file = …` to `freyja.ini` in the program folder.

Edge and Chrome also offer **Install as an app** (the icon in the address bar,
or the link under the sign-in box), so Freyja gets its own window and icon on
each laptop.

## Run it from the source (developers, any system)

- Python 3.11+ (developed on 3.13), about 50 MB of disk.
- A Chromium-based browser (Edge/Chrome/Chromium) is used, if present, to turn
  printed documents into stored PDFs. Without one, the HTML is stored instead.

On Windows, double-click **`start.bat`**: it creates a Python environment the
first time and opens Freyja. Or by hand:

```bash
pip install -r requirements.txt
cd backend
python -m uvicorn main:app --reload      # on Windows: py -m uvicorn main:app --reload
```

Open <http://localhost:8000>.

The first time, Freyja asks for the administrator password on the sign-in page
(only from the computer it runs on). The random first password is also written to
`data/FIRST-ADMIN.txt` and printed in the window that started the app; that file
disappears once the setup is done.

`launcher.py` is what the installer uses: `py launcher.py open` (start and open
the window), `serve` (keep it running), `stop`, `cert`, `info`. Settings come
from `freyja.ini` next to it; without one it runs like the commands above.

To build the installer yourself: `installer\build-installer.cmd` (Windows; it
downloads Python and Inno Setup the first time).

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

### The bike demo

Double-click `start-bike-demo.bat`: Freyja on <http://localhost:8010> with Hollin, a
fictional bike maker (**DEMO / demo1234**), and its website on <http://localhost:8090>.
Starting it again also brings in newer options and pictures; quotes and orders stay.
`reset-bike-demo.bat` puts it back to its first day.
Build a bike on the website and ask for a quote, then in Freyja **Sales > Website > Collect now**.
Tick *Make the quotation automatically* there to skip the click.

On a Mac (not tested much yet): install Python 3.11 or newer from
[python.org](https://www.python.org/downloads/), open Terminal, type `bash` and a space,
drag `start-bike-demo.command` into the window and press Enter.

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

On startup and every 6 hours Freyja copies the database into the `backup`
folder next to it and keeps the 20 most recent copies. Those sit on the same
disk, so a stolen or broken computer takes them too. Set a **second place** in
**Parameters > General > Backups** (or on the first-start screen): every copy then
also goes there, into a sub-folder `Freyja backups`, with the attached documents.

Choose a folder that **OneDrive, Google Drive, Dropbox, iCloud Drive or Box**
keeps in sync. Freyja finds the usual ones on the computer and offers them as
buttons. A USB disk or a network share works too. Freyja signs in to nothing:
the cloud app on the computer does the upload. Until a second place is set, the
welcome screen warns the people who can change settings.

To restore: stop Freyja, copy a backup over `stock.db` in the data folder,
start Freyja again.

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

## Code signing

The installers are **not signed yet**. The plan is free code signing by
[SignPath.io](https://about.signpath.io/), with a certificate from the
[SignPath Foundation](https://signpath.org/).

**Code signing policy, once it is in place.** Only installers built from this
repository, by its automated build
([.github/workflows/build.yml](.github/workflows/build.yml), on GitHub's own
machines), will be signed — never a file built on a personal computer.

- Committers and reviewers: [members of the pfbproject organisation](https://github.com/orgs/pfbproject/people)
- Approver of each signed release: Clément (PFB Project ltd)

**Privacy.** Freyja will not transfer any information to other networked systems
unless specifically requested by the person using it. See [PRIVACY.md](PRIVACY.md).

Until signing is in place, Windows may show "Windows protected your PC — unknown
publisher" when you run the installer: click **More info → Run anyway**.

## Licence

GNU General Public License v3.0 — see [`LICENSE`](LICENSE). You may use, study,
change and share it; if you distribute a modified version you must share your
changes under the same licence.

Copyright (C) 2026 PFB Project ltd — see [`COPYRIGHT`](COPYRIGHT).
