# Freyja

Decision-support stock app, growing into a light ERP. Single customer, single SQLite file.
Schema v2: third parties + locations, ready for purchasing (V1 roadmap).

## Run it

```
pip install --break-system-packages fastapi uvicorn
cd backend
py -m uvicorn main:app --reload
```

Open http://localhost:8000

## Installing and running (1.0)

- `launcher.py` is the entry point the installer uses: `open` (start if needed, open
  Edge/Chrome with `--app=`), `serve` (supervisor: runs `launcher.py run` and restarts it
  with a growing pause if it dies; quits if another copy already answers the port),
  `run` (uvicorn in-process), `stop` (stop file + kills the pids in `data/freyja*.pid`),
  `cert`, `info`. Settings: `freyja.ini` next to it (`mode` local|team, `port`, `data`,
  optional `cert_file`/`key_file`), else `FREYJA_INI`, else `%ProgramData%\Freyja\freyja.ini`.
  No ini = local mode, port 8000, `data/` next to the launcher. Logs: `data/logs/freyja.log`.
- Local mode listens on 127.0.0.1 only, plain HTTP. Team mode listens on 0.0.0.0 with
  HTTPS; `certs.py` makes a CA (10 years) and a server certificate signed by it
  (800 days, every hostname and IP of the machine), renewed at start when a name/IP
  changed or < 60 days are left. Laptops trust the CA once
  (`/cert/install-freyja-certificate.cmd` + `/cert/freyja-ca.cer`, public routes).
- `installer/`: `build-installer.cmd` → `build.ps1` downloads the embeddable Python,
  pip-installs `requirements.txt` into it, copies the program (no data, no
  background.jpg), smoke-tests it, then compiles `freyja.iss` (Inno Setup 6, fetched with
  winget if missing). Program in `Program Files\Freyja\{python,freyja}`, data in
  `C:\ProgramData\Freyja\data` (users-modify, never uninstalled). Local mode: a
  Startup-folder shortcut runs `serve` at log-in. Team mode: scheduled task "Freyja"
  ONSTART as SYSTEM, firewall rule (domain/private) on 8443, CA added to the machine
  Root store. The mode is remembered for updates (Inno previous data).
- `firstrun.py`: while `FIRST-ADMIN.txt` exists and ADMIN still has `fchg`, the sign-in
  page shows the setup (ADMIN password ≥ 8, second backup folder). `/api/setup*` only
  accepts 127.0.0.1/::1; afterwards it answers 409.
- `backups.py`: cfg `bak.dir2`. Every `backup_db` copy (startup, 6-hourly, manual) also
  goes to `<dir2>/Freyja backups/` (20 kept) and `data/files` is mirrored to
  `<dir2>/Freyja backups/files/` (new/changed only, nothing deleted). `detect_places()`
  finds OneDrive (env + `~/OneDrive*`), Google Drive (`X:\My Drive`, home folders, macOS
  CloudStorage), Dropbox, iCloud, Box, pCloud, Nextcloud. Routes under SET.
- PWA: `/manifest.webmanifest` and `/sw.js` (no caching, it only makes the browser offer
  "Install as an app"). Icons in `frontend/design/freyja-*.png|.ico|.svg` (placeholder
  "F", to replace with the mascot artwork).
- Rate Freyja (`frontend/js/rating.js`): the browser posts stars/comment/e-mail/version
  to the Netlify form `freyja-rating` on pfb-project.com (no-cors). The site must declare
  that form (hidden `<form name="freyja-rating" data-netlify="true">` with fields stars,
  comment, email, version).
- Look (1.0): default theme `freyja` (`<html data-theme="freyja">`, `applyTheme('')` →
  freyja; the old default is `warm` = the base `:root` values). `fmtDate()` / `utcLocal()` /
  `money()` in core.js; tables.js also turns ISO dates in list cells into dd/mm/yyyy (sorts on
  `data-iso`) and puts the napping Freyja in empty "Nothing…" rows. Long static `.hint`s
  (no id, ≥140 chars) fold behind "? How this works" (freyja.js `foldHints`).
- Freyja the helper (`frontend/js/freyja.js`): mascot bottom-right for signed-in users;
  bubble = first steps (`GET /api/firststeps`, firstrun.py) + `SCREEN_HELP[screen id]` +
  links. Opens by itself once per user/browser (localStorage `freyja-hello-<code>`) when
  steps are left; closes when the screen changes unless a first step took them there.
  Pictures in `frontend/design/`: `freyja-mascot.png` (cut-out from the PFB site),
  `freyja-nap.jpg` / `freyja-oops.jpg` (background blurred, no EXIF), icons
  `freyja-64/192/512.png`, `freyja.ico`.
- Sign-in brake in `auth.py` (`LOCK_FAILS` 5 per code, `LOCK_FAILS_ADDR` 20 per address,
  `LOCK_MINUTES` 15, in memory).

## Getting back in (local admin, no backdoor)

There is no master password and no hidden account: credentials live only in each
database. To recover an installation when nobody can sign in, run `admin_cli.py`
**on the machine that holds the database** (it uses no network):

```
cd backend
py admin_cli.py reset-admin ADMIN           # reset a user, make them full admin
py admin_cli.py support-user SUPPORT --generate   # a named support login you can disable
py admin_cli.py list-admins
```

The password is asked for (hidden), or `--generate`d and printed once. The user
must change it at the first sign-in, every change is written to the change log,
and a support login is a normal user the owner can see and switch off. For
support on a customer's install, create your own account there with their
agreement rather than sharing one.

## Data

`data/stock.db` is the only data source (the Access prototype is retired).
Field meanings, naming rules and code lists: `extracted tables and significations.xlsx`
(the dictionary), and the `cod` table inside the DB.

- **Upgrade a v1 database** (cpy/par/stk/res) to v2 — one shot, already done on the real data:
  `python migrate_v1_to_v2.py` (keeps the v1 file as `data/stock_v1.db`).
- **Load from Excel/CSV**: `python migrate_from_csv.py /path/to/folder --force`
  (TRD, LOC, PAR, STK, RES csv files — see the header of the script for columns).
- **Synthetic test data**: `python seed.py --force`.

Both loaders replace `data/stock.db`, so they refuse to run without `--force`,
and keep a timestamped backup when they do.

Schema upgrades are automatic: at startup the app brings an existing stock.db up
to date (new columns in `UPGRADE_COLUMNS`, new codes in `UPGRADE_CODES`, the mvh
table rebuilt when its allowed types change, views recreated). Each step only runs
when needed and rolls back on error. No manual DB step after an update.

Change stock through the app (Stock Movements), not in DB Browser: the app logs
every change and keeps the average cost right. If you do open the DB in DB Browser,
close and reopen it before writing — a stale DB Browser session can corrupt the file.

## Layout

```
backend/
  schema.sql            - v2 table definitions + codebook content
  views.sql             - views (v_po_line, v_qto) — recreated by the app at every startup
  main.py               - FastAPI app: parts, stock, third parties, reorder rules, reorder,
                          startup upgrade; serves the frontend
  purchasing.py         - part suppliers, purchase orders, receipts and returns
  invoicing.py          - supplier invoices, credit notes, cost invoices + allocation, coefficient
  stock_moves.py        - adjustments, transfers, stock history; shared stock / average-cost helpers
  counts.py             - stock counts (legal inventory, quick counts), count sheets print
  migrate_v1_to_v2.py   - one-shot v1 -> v2 upgrade
  migrate_common.py     - shared loader logic (used by migrate_from_csv.py and seed.py)
  migrate_from_csv.py   - load from CSV
  seed.py               - synthetic test data
frontend/
  index.html            - screens markup (no build step)
  css/app.css           - styles
  js/core.js            - API access, screen switching, shared helpers (loaded first)
  js/parts.js           - Parts screen: lookup, stock, info, suppliers, open POs, reorder rules
  js/params.js          - Parameters: third parties and locations
  js/reorder.js         - Stock Reordering and draft POs from reorder lines
  js/purchasing.js      - Purchase Orders screen
  js/receipts.js        - Receipts screen
  js/movements.js       - Stock Movements screen + Parts > Movements tab
  js/counts.js          - Stock counts screen
  js/invoices.js        - Invoices screen + suggested coefficient on the supplier
  js/alternatives.js    - Parts > Alternatives, alternatives offered on sales lines (5.2)
  js/lostsales.js       - Sales > Lost sales, Parts > Lost sales, lost-sale reasons on quotes / short lines (5.2)
  js/emergency.js       - emergency orders from sales lines, PO type, pegged flags (5.2)
  js/pricefile.js       - Purchase > Price files (5.2)
  js/app.js             - startup (loaded last)
data/
  stock.db              - SQLite file
```

## Tables (v2)

par parts · stk stock · res reorder rules · trd third parties · loc locations ·
psu part x supplier · orh/orl orders · mvh/mvl goods movements · inh/inl invoices ·
coa cost allocation · cal working calendar · cod codebook ·
cnh/cns/cnl stock counts (header / sheets / lines) · alt alternatives · lsl lost sales · pfm price file layouts (5.2).
Views: `v_po_line` (PO lines with received / open qty — receipts minus returns, cancelled
lines excluded — and late / overdue / hold flags),
`v_qto` (qty on order per part / location).

## What's built

- **Parts** (was Stock Inquiry): part lookup (number / name / brand / 2nd part number, `*` wildcards),
  stock per company / location (bins collapsed, hover for detail), dead-stock ageing,
  row selection totals per currency, Parts info with editable ABC level.
- **Stock Reordering**: location picker (own companies' warehouses and plants), ABC filter,
  rules 11/12/21/22/31/32/40 evaluated on stock + qty on order, rule labels from `cod`.
- **Parameters > Third parties**: code, name, roles (own company, customer, supplier,
  subcontractor, carrier & services, prospect — stored as one letter code in trd.role, e.g. CS),
  lead time, email, coefficient, minimum order value; active flag (inactive = kept in its
  history, not offered on new documents); delete only while nothing references it;
  locations with type (from `cod`) and currency. Full location code = third party
  code + location code, unique.

- **Parts > Suppliers**: suppliers of the part (ref, price, currency, lead time,
  minimum order quantity, order multiple, default), landed cost = price x supplier
  coefficient, cheapest flagged.
- **Order multiple / minimum order quantity** (psu.moq, psu.mult): what the supplier
  actually sells. The reorder proposal is rounded up to it and says so ("Rounded up to
  50 (multiple of 50)"); switching supplier on a reorder line re-rounds from the rule's
  own proposal; a new PO line is rounded up too; a quantity typed on a draft that does
  not fit is flagged "not a sellable qty" (never blocked).
- **Parts > Open POs**: open and draft PO lines of the part, late / overdue / on-hold flags.
- **Parts > Reorder rules**: the rule (res) of the part per own warehouse / plant —
  pick the rule, its parameters are labelled for it, save or remove.
- **Stock Reordering > Create draft POs**: tick lines, pick the supplier per line (default
  first, "cheaper" flag), type the qty for manual rules 11/12 -> one draft PO per
  supplier + company. Stock position = stock + on order + draft POs.
- **Minimum order value**: a PO below the supplier's minimum cannot be sent; it stays a
  draft, flagged in the list and on the PO. "Send anyway" needs a typed reason, which is
  kept on the order (`orh.fovr` + `orh.note`) — this is where a user permission will sit.
- **Purchase Orders**: list (status / supplier filter), manual PO, draft editing
  (qty, price, location, dates), mark as sent, back to draft, cancel, close line short,
  put a line on hold with a reason / release it (held = still on order, not receivable,
  no overdue flag), printable PO (browser Print > Save as PDF). Once sent only expected
  dates change.
- **Receipts**: two modes on one screen.
  - *Receipt*: supplier + location -> open PO lines (several POs), partial receipts, bin,
    exchange rate when currencies differ (stored). Updates stock, weighted average cost
    (all bins of the part at the location) and PO status.
  - *Return to supplier*: the lines already received there; a reason is required. Stock
    leaves at the landed cost it came in at and the PO line reopens.
  - A line can be **cancelled** afterwards: it stays visible marked cancelled with no effect
    on stock, the stock and average cost go back, the PO line reopens and `finv` is cleared.
    Refused once the line is invoiced or carries allocated costs.
  - Receipt status (To invoice / Partly invoiced / Invoiced / Cancelled) is **computed from
    the lines, never stored**, so it cannot drift.
- **Stock Movements**: adjustment in / out (reason required; in at the average cost or an
  entered cost; out cannot take a bin below zero) and transfers location -> location
  and / or bin -> bin (same owner, exchange rate stored when currencies differ,
  destination average recalculated). Recent movements list with detail.
- **Parts > Movements**: the stock history of the part (receipts, adjustments,
  transfers on both sides), signed quantities, unit cost in the location's currency.
- Part numbers are found whatever the case typed (1r1808 -> 1R1808).

- **Invoices**: one screen, three documents.
  - *Supplier invoice* (SI): the supplier's invoice for goods received. Load the receipt
    lines still waiting, tick them, adjust qty / price if the supplier billed differently;
    the screen shows the lines' total against the invoice total and the difference. A
    received line can be invoiced once and only once.
  - *Credit note* (CN): the same against return lines.
  - *Cost invoice* (CI): freight, customs, insurance, fees, from anyone, with or without
    an order. Several cost lines; the amount is spread over the receipt lines it belongs
    to (by goods value with "Spread by value", editable), and every cent must be allocated.
    Each cost line is split in the same proportions, so `coa` stays exact. A rate converts
    the invoice currency into the receipts' currency, so allocations are always stored in
    the stock currency.
  - Deleting an invoice puts its lines back to "to invoice" and releases its allocations.
- **Supplier coefficient from real costs**: Parameters > a supplier shows what the
  coefficient should be — (goods + costs actually allocated) / goods over that supplier's
  receipts that carry costs — with a button to apply it. Stock is not revalued (V1):
  the coefficient is what carries the correction into the next receipts.

- **Date + time on documents (v4.0)**: movements, orders and invoices carry `dcre`, the
  moment they were created (UTC, stamped by a database trigger so no module can forget it;
  the screens show local time). Older documents got midnight of their date.

- **Stock counts (v4.0)** — Stock > Stock counts. Full process: dictionary tab
  "stock count process".
  - Two types: *Legal inventory* (whole locations, no part filter; rolling option by ABC
    levels / not counted for N days, with a Coverage view) and *Quick count* (bins or parts).
  - The book qty of every line is taken at creation (the cut-off). No freeze: a line whose
    part moved after its cut-off is flagged (hover = which movement, when); "Refresh" takes
    its book qty again, now. Open purchase orders on the part are flagged too.
  - Sheets: one per location, per bin or every N lines, a team per sheet; printed by bin or
    part number, blind or with the book qty, unit on every line, blank lines for found
    parts. Counts typed on screen (Enter = next line); "+ Add to the sheet" for a found part.
  - Recount over a tolerance (% or value), printable recount sheet; a reason per variance
    (codes `cnl.rsn`, Wrong bin is a logic code).
  - Post: Wrong bin pairs become bin -> bin transfers, everything else adjustments in / out
    at the average cost, all linked to the count (`mvh.cnh`); `stk.dcnt` = last counted.
    Locked once posted.
  - Permission area CNT: 1 read, 2 create and enter, posting level (2 or 3) in Parameters >
    General, 9 = "Fill all lines" for testing.

- **Units of measure (v4.1)** — full process: dictionary tab "units of measure".
  - The part's unit is the stock unit: stock, sales, counts, reorder and costs stay in it.
    It is locked once the part has stock movements.
  - Standard units (kg, g, m, cm, l, ml, u, dz...) and their conversions are fixed in
    `units.py`; any other unit (BOX, REEL...) is a pack, sized per part x supplier.
  - Parts > Suppliers: *Buys in* + *Factor*; price, min qty and multiple per that unit;
    landed cost per stock unit. Changing the unit converts price and quantities.
  - Reorder rounds to whole purchase units; PO lines show and take boxes (unit, factor
    and box price frozen on the line: `orl.puni / pfac / pprc`); printed PO in boxes;
    receipt typed in stock units with "= 2 BOX of 12 u" under it.

- **Picking** — switched on per own warehouse / plant: Parameters > Third parties > the
  location's *Picking* tick (own companies only). Such a warehouse never delivers directly.
  Two ways to run it, same picking list underneath:
  - *Counter*: the confirmed order has **Print picking list** (bins held, PDF opens); the
    picker brings the parts; **At the counter → deliver** on the order posts the delivery
    and prints the delivery note.
  - *Warehouse*: Sales > Picking — orders to pick (oldest promised first), Picking list,
    Print, Picking done (what was taken) posts the delivery.
  - Order lines show a status: To pick / Picking / Part delivered / Delivered / Closed short.
    A short pick leaves the rest to pick.

- **Three-way match (v4.6)** — supplier invoices: each line is checked against its receipt
  (qty invoiced, with earlier invoices, never more than received) and its PO (unit price in
  the supplier's unit, tolerance % in Parameters > General); plus a price-variance amount
  tolerance per invoice, which absorbs rounding. Line amounts are never compared.
  Status Matched / Blocked / Approved (`inh.mst`, variance `inh.mvar`). Blocked = recorded but
  not payable until INV level 3 approves with a reason. Matched / approved prices go into the
  landed cost (`landed.price_variance`). A receipt line can be invoiced in parts; what is
  left stays to invoice. Invoices from before 4.6 have no match status.

- **Invoice to receive (v4.6)** — `inh` SI with `mst = 'W'`, numbered EI: what the supplier
  should bill for goods received, at PO prices. Made at each receipt (setting `inv.auto`,
  Parameters > General) or saved by hand ("Save — invoice to receive"). It reserves its
  receipt lines, can be corrected (qty, price, remove a line), printed ("Invoice to receive —
  NOT AN INVOICE", `/print/expected/{id}`), has no effect on stock value and cannot be paid.
  When their invoice arrives: "Post as their invoice" with their number and total — or enter
  it on the normal screen; posting any supplier invoice on those lines takes the qty off the
  invoices to receive. Receipt status "Waiting for supplier invoice" while everything left is
  expected.

- **Full third party (v4.7)** — every extra field is described once in `backend/partyspec.py`
  (label, kind, tab, code list): the upgrade adds the columns from it, the API checks values
  with it, the screen (Parameters > Third parties, tabs Identity / Payment / Sales /
  Purchasing / E-invoicing / Own company / Notes) draws itself from it, and the Excel import
  reads its template from it. Code lists (Parameters > Codes): countries, languages, legal
  forms, segments, payment methods, payment terms (Number = days, Text = rule NET / EOMA /
  EOMB / ADV — they work out invoice due dates), Incoterms, invoice channels, contact roles,
  documents sent, GDPR bases. Addresses on the locations (type HO head office added);
  contacts in `ctc` (several per third party, what documents each receives, GDPR basis,
  export and erase). IBAN checked by checksum.
- **Documents program (v4.7)** — Parameters > Documents: per document, own company and
  language (empty = all; the most specific wins, field by field) a title, a text above the
  lines, terms and a footer (`dcs`); the own company's logo. Every printout shows the logo,
  our legal identity and head-office address, the recipient's address (bill-to / ship-to /
  head office), payment method and terms on invoices, and a legal footer (legal name, form,
  capital, company no., VAT, IBAN on sales documents). French and Dutch standard titles
  follow the recipient's language.

- **Third party codes (v4.7)** — roles come first on the screen and decide the code and the
  fields shown. Customers and prospects take the customer counter (CU-00001), suppliers,
  subcontractors and carriers the supplier counter (SU-00001) — Parameters > General >
  Document numbers (TC / TS). The code is shown on the form but handed out only when it is
  saved. An own company has no counter (typed code). A customer's warehouses are its locations:
  full code = customer code + location code (CU-00001 + A = CU-00001A), so `CU-00001*`
  finds them all.

- **Third party screen (v4.7)** — the top holds only what every third party has: roles,
  code, name, general email (used when no contact receives a document), active. Everything
  else is in its tab: VAT number and regime in Identity (the regime is proposed from the
  country: ours = DOM, EU = EU, elsewhere = EXP), discount in Sales, lead time / coefficient /
  minimum order / coefficient window (+ suggested coefficient) in Purchasing, payment terms,
  credit limit and the customer status together in Payment. Payment days are gone: they
  became payment terms codes (30 -> N30 "30 days net", created if missing) — at upgrade, in
  the API and in the Excel import ("Payment days" column still accepted).

- **Documents and attachments (v4.7)** — `backend/files.py`. Files live next to the database
  in `data/files`: `third/<code>`, `parts/<part no>`, `purchase/<PO no>`, `sales/<order no>`,
  and `archive/<year>/<type>` — a copy of every issued document, never deleted nor
  overwritten (legal archiving; SHA-256 kept in `att.sha`). Folders are named by code; a
  third party's folder is created with it. Every file is listed in `att`. A Documents block
  on the third party (tab), the part (tab), the PO and the sales document: add / open /
  delete, by the permissions of the area (TRD, PAR, PO, SAL: 1 see, 2 add, 3 delete).
  Issued documents are stored as PDF automatically (in the background, once the action has
  succeeded): PO sent, quotation sent, order confirmed, delivery / customer return posted,
  customer invoice and credit note made; "Store the PDF now" files a new version.
  PDFs are printed by the server with a headless browser (`backend/pdf.py`: Edge on Windows,
  Chrome / Chromium elsewhere, `SM_BROWSER` to point at another); without one the HTML is
  stored. Back up `data/files` with the database.
- **Kits / standard jobs (4.9)** (`backend/kits.py`): a part of type **K**. Its content is its
  bill of materials, its labour its routing (sold at the labour type's selling rate,
  `lab.srate`), its flat rate its price in the price table (list price or customer price).
  On a quotation / order a kit is one kit line (`orl.ltyp` K) heading its lines (`orl.kit`):
  components (P, picked and delivered as usual) and labour (F, fee LAB). The money is on those
  lines, never on the K line: **flat rate** = the kit price x qty spread over them in proportion
  to their normal price; **sum** = each at its normal price. Changing the kit's qty scales its
  lines; its price is the flat rate. A line added to a kit later is **charged on top** or
  **included in the flat rate** (`orl.kx` C / I — price 0, its cost counts in the job margin).
  Printing per kit (`par.kprt`): kit line only / kit + components (no prices) / components only,
  on quotations, orders and invoices. A kit ticked **made** (`par.kmake`) is an ordinary part line
  made to order on a manufacturing order. On a PO a kit is bought as its components.
- **List import (4.9)** (`backend/lists.py`, "Import list…" on quotations, orders, POs and BOMs):
  paste from Excel / an email or upload xlsx / csv; check first (part found by its number, the
  number without spaces / dashes, or its secondary number; replaced parts proposed as their
  successor; unit decimals rounded up; kits flagged; duplicates merged; availability for sales),
  then add the ticked lines with the screen's own rules. For a BOM the lines go into the editor.
- **Projects (4.9)** (`backend/projects.py`, Sales > Projects): PR26-00001, put on **lines** —
  sales / quotation / PO lines (`orl.prj`) and manufacturing orders (`orh.prj`); an MO made for a
  project sales line takes its project, its subcontract PO lines follow it, a kit's lines follow
  the kit. Budget = confirmed sales lines, pipeline = quotations and drafts, estimate typed.
  Each cost counted once, where consumed: MO actual as booked (planned rest committed); PO
  service (part type **S**, never in stock) actual when received; PO fee actual once goods
  arrived; PO stock part only committed until received, then counted when delivered on the
  project; a part made by one of its own MOs is not counted again when delivered, nor when
  another project MO consumes it (multi-level: the frame counts on its own MO, not on the
  bike's); a draft MO is not committed (noted with its planned cost). Forecast =
  actual + max(committed, estimate - actual); margin = budget - forecast.
- **Sub-MOs (4.9)** (`orh.mpar`): "with the sub-MOs" when planning an MO (or "Plan the sub-MOs"
  on it) makes one linked MO per made, non-phantom component, level by level — same plant and
  project, due on the parent's start. The project follows the parent; cancelling a parent cancels
  its draft sub-MOs. A linked sub-MO's cost is counted on it and taken out of its parent.
- **Full BOM export**: on the BOM tree tab, Excel (`/api/boms/explode/xlsx`), PDF
  (`/api/boms/explode/pdf`, printed by the server) and Print (`/print/bom`) — every sub-BOM opened
  under its made part, indented by level, with the cost summary.
- **Equipment rentals (4.9)** (`backend/rental.py`, Manufacturing > Equipment rentals): rented equipment is a
  cost centre ticked **Rented** (`ccn.frent`) — it only has hours while a rental runs, so the capacity board and
  the rentals list show work planned on it with no rental. Book RN26-0001 (equipment, supplier, from, days, hours
  a day, day rate) → a draft PO with fee lines **RNT** (days); extend (+ days on the same PO), incidents (**RNX**,
  charged to one MO), return (kept longer adds days, back early trims unused extension days). **Settle** shares
  the cost (`rna`): booked days by hours used, extra days by the reason (`cod rnt.rsn`, Text MO / ALL / SUP),
  fees to their MO; each MO's machine cost is corrected by the difference (a closed MO: onto its stock and close
  variance). The reason is proposed (an absence in the labour calendar, else the MO that ran past the booking).
  Printable follow-up `/print/rental/{num}`; "Why rentals run over" = extra days by reason.
- **Departments (4.9)** (`backend/departments.py`, Parameters > Departments): a flat list per own company (or
  shared). Every header and line (`orh/orl`, `mvh/mvl`, `inh/inl`, `rnt`) carries `dep`, set by **database
  triggers**: the creator's home department (`usr.dep`), a line its header's, a movement / invoice line its order
  line's, an MO its sales line's / parent's. Changed on a header (lines with the old one follow) or a line.
  **Required** per own company (`trd.dreq`): no SO confirm / PO send / MO release without one on the header and
  every line. In the reports (movements, PO / SO lines, invoices) and a new source **Invoice lines** with the
  standard report "Net invoiced by department and month".
- **Material issue print**: "Picking done" on a production picking posts an MI, printed as a
  material issue note (`/print/move/{id}` routes MI there; title in Parameters > Documents, type MI).
- **Services (4.9)**: part type S — received and delivered like a part (the movement is the
  proof), never in stock (`stock_moves.is_service`).
- **Interventions (4.9)**: delivering an order, its service lines (outside a kit) go on an
  **intervention** — a delivery (DC, `mvh.fitv` = 1) numbered IV26-0001 and printed as an
  intervention report (technician, hours worked, work done, signature boxes) — and its parts
  on a delivery note (DL): one post, two documents. The technician's labour type (`mvh.lab`)
  x the hours worked (`mvl.hrs`, empty = the quantity) is its cost (margin, projects). A kit
  is delivered whole on the DL. Invoiced like a delivery; a service is never returned.
- **Finance (4.10)** (`backend/finance.py`, Parameters > Finance, permission domain **FIN**: 1 look, 2 post /
  export, 3 close a period, 9 set up). The software posts its own documents as balanced journal entries
  (`jeh/jel`, JE26-000001): invoices (CU/CC sales, SI/CN supplier invoices, CI cost invoices) and — in
  **perpetual** mode — every stock movement, MO cost, MO close, landed-cost correction and rental settlement.
  Each line has a **flow** (`cod acc.flow`: SALE, COGS, STOCK, GRNI, LANDED, WIP…); its account comes from the
  **rules** (`gld`), the most precise one winning: VAT regime 8, department 4, **account family** 2, company 1.
  The family (`cod acc.fam`: GOODS, MADE, KIT, SERVICE, FEE, SUBCON, RENTAL, FREIGHT) is on the part card
  (`par.afam`, empty = from the part type), the fee / cost types (`cod.afam`) and labour types (`lab.afam`).
  VAT codes per side / regime / rate (`gtx`); EU purchases self-assessed (input and output). Chart of accounts
  `gla` — an Irish starting chart, rules and VAT codes are seeded on an empty database ("Add missing Irish
  defaults" adds what is missing). Lines carry party (control account + party code), department, project,
  location, part, currency amount. Nothing posted is edited: a changed document gets a **correction** entry
  (the difference). A document with no account / no VAT code is listed as blocked and posts once the rule is
  there. **Exports** (`jex`, EX26-0001): posts first, then every entry of that company not exported yet up to a
  day → CSV (separator and analytic columns set in Finance > Settings); optional **close** (`trd.fclo`): later
  changes dated in the closed period post on the next open day. **Night export** (Finance > Settings, cfg
  `fin.auto*`): every night at the set time the server posts, makes one batch per own company up to yesterday and
  writes its CSV in a folder (empty = `data/exports`); blocked documents wait and go out in a later batch; it
  runs on start-up if the server was off at that time; "Run it now" = `POST /api/finance/auto/run`. Pull API: `/api/finance/api/entries?after=EX…`
  and `/api/finance/api/parties`. Supplier invoices carry the VAT typed from their document (5.1).

- **ERPNext connector (5.1)** (`backend/erpnext.py`, Parameters > Finance > ERPNext, FIN 1 look / 2 run / 9 set up).
  Finance only, agreed scope: Freyja -> ERPNext = the journal entries of the **invoices** (CU / CC receivable,
  SI / CN / CI payable) as ERPNext Journal Entries; ERPNext -> Freyja = the **paid tick**, read from the Payment Ledger
  (ticked only when nothing is left to pay; a tick the connector set is taken back if the payment is cancelled; a tick
  set by hand — cash at the counter — is never undone, it is listed "ticked in Freyja, still open in ERPNext").
  Nothing about stock (only works with Finance in **Periodic**; going back to perpetual is refused while it is on).
  Customer status (traffic light) and credit limit are NOT synchronised: finance sets them by hand on each side.
  Once only: the SM entry number is the ERPNext Reference Number (`cheque_no`), looked up before creating.
  Names: `erm` (kind CO company, CC default cost centre, ACC account, DEP department -> cost centre);
  parties linked on `trd.erpc / erps` (same name found = linked, none = created, two = linked by hand).
  `jeh.erp / erpd / erpe` (sent as / when / why not), `inh.perp` (ticked by ERPNext), `inh.eout / echk` (still due in
  ERPNext / read at). Runs every N minutes (cfg `fin.erp.*`, the secret is never in the change log) + "Run it now".
  Tested against a fake Frappe API (`tests/test_sync_erpnext.py`), never against a live ERPNext.

- **Supplier VAT as on their invoice (5.1)** — SI / CN / CI: the VAT printed on their document is required (`inh.vat`,
  0 if none; an invoice to receive needs none until it is posted as their invoice). The screen shows the VAT the software
  calculates (part VAT class / cost type x the supplier's VAT regime, `finance.purchase_vat`, `POST /api/invoices/vat-calc`);
  a gap over 0.05 is refused until confirmed (post again, `vat_ok`). The calculation is kept (`inh.vatc`). Finance posts the
  typed VAT (a gap goes on the rate with the biggest base); creditor = net + typed VAT; reverse charge still self-assessed.
  Invoices from before 5.1 (vat empty) keep posting the calculated VAT.

- **Never the same company twice (5.1)** (`backend/lookalike.py`). While a new third party's name / email is typed, the
  ones that look like it are listed under the name (`GET /api/third-parties/lookalikes`): same name once case, accents,
  punctuation and legal forms (Ltd, Limited, SARL, GmbH…) are set aside, close spellings, same VAT number (IE prefix and
  spaces ignored), same email domain (public mailboxes ignored), same IBAN. Same family of roles first; another family
  greyed with "Open it and tick <role>" — a company with several roles is ONE third party (the role is ticked on it,
  the code does not change). On save: same VAT number = refused (create and PATCH); same name / email domain / IBAN =
  409 "LOOKALIKE:" until confirmed (`not_duplicate`). Import (TRD): same VAT (in the DB or twice in the file) and same
  name for a new code = error lines.

- **Merge two third parties (5.1)** (`backend/merge.py`, Parameters > Third parties > **Merge…** next to New, TRD level 3).
  "122 into 1001": preview first (`GET /api/third-parties/merge/preview`) — roles after (both), fields where both differ
  (pick one, the kept one's by default), fields filled from the other, what moves, location codes renamed, warnings
  (ERPNext links on both, a part on both as supplier line). Then (`POST /api/third-parties/merge`, backup first): roles
  union, locations (clashing code -> A2, full code follows), contacts, orders, movements, invoices, projects, rentals,
  prices, supplier lines (a part on both keeps the kept one's), subcontracted operations, brand suppliers, documents
  (folder third/122 -> third/1001). The one that goes: inactive, `trd.mrg` = the kept one, out of the look-alike list,
  refused as a merge source again. Posted journal entries and the change log keep the old code. Own companies refused.

- **Quote priced from the cost of a made part (5.1)** — `pricing.made_cost` / `price_for(..., qty, quote=True)`. On a
  quotation a made part (released BOM) is proposed at its cost x the coefficient of its pricing rule (any non-FIX rule,
  e.g. part type M, base MC, 1.5): the cost is its WAP where it has one, else the estimate of BOM + routing for the
  quoted quantity (set-up spread). The proposal shows in grey in the price field (+ "margin x %" in the line hint);
  Tab / Enter on the empty field takes it; a typed price (more margin, a discount) wins. A line added with no price
  takes the proposal. `/api/pricing/price?quote=true&qty=`. Sales orders keep the usual rules. Also fixed: a line
  added without a price now gets the customer's rules (the server used to price it without the customer).

- **Alternatives (5.2)** (`backend/alternatives.py`, Parts > Alternatives, table `alt`). An equivalent part (another
  brand, aftermarket): B can be sold for A — both ways by default (`alt.ftwo` 1), or one way (only B for A). Unlike a
  replacement, both parts stay active: each is bought, stocked and reordered on its own, stock is never added together.
  Typing the pair the other way round makes it both ways (never a second row). The tab shows what is available of each
  (on hand less customer orders). On a sales line asking more than is available, the alternatives in stock at that
  warehouse are offered as buttons. Import kind **ALT** (Part / Alternative / Both ways / Note). Deleting a part with
  no history takes its alternatives with it.
- **Lost sales (5.2)** (`backend/lostsales.py`, Sales > Lost sales + Parts > Lost sales, table `lsl`). What a customer
  asked for and did not get: typed (M), a quotation **rejected / expired** with a reason (Q, one per part line, at the
  quoted net price), an order line **closed short** with a reason (S, what was still owed). A number we do not carry is
  kept as asked (`lsl.ask`, no part). Reasons: code list `lsl.rsn` — Number 1 = real demand (no stock, too long, not
  stocked, alternative refused), 0 = not (price, expired). An own company ticking **Lost sales count as demand**
  (`trd.flsd`, Own company tab) gets the real-demand ones added to the usage of its warehouses (DDMRP ADU,
  `lostsales.demand_usage`). **What to stock**: per part (or number asked) and warehouse over N days — times, qty,
  customers, value, stocked or not; "stock it?" when lost at least N times with no rule and no stock there.
  Permissions: SAL 1 see, 2 record, 3 delete.
- **Stock vs emergency orders (5.2)** (`backend/emergency.py`). A PO is a stock order (`orh.otyp` S, empty = S) or an
  emergency order (E). The reorder only makes stock orders. On a confirmed sales order line still owed: **Emergency
  order** → the shortage (what it owes less the stock it can have, less what is already coming for it), the part's
  supplier (or another), added to that supplier's **draft emergency PO** (one per supplier + company) at its
  **emergency lead time** (`trd.elead`, empty = normal) and **surcharge** (`trd.esur` %, on the price — it goes into
  the landed cost). The PO line is **pegged** (`orl.peg`) to the sales line. When it arrives the goods are **held** for
  that line (arrived on its pegged lines, less what was delivered on it since the first arrival, never more than it
  owes): picking leaves them out for other orders and lists the waiting order first ("emergency arrived"); a direct
  delivery that would take them is refused (`PEGGED:`) unless "deliver anyway" (`peg_ok`). An emergency order is never
  held up by the supplier's minimum order value. A draft PO can change type (`POST /api/purchase-orders/{id}/type`).
  Receipts show who the line is for; the sales line shows its emergency POs and what is held.
- **Manufacturer price files (5.2)** (`backend/pricefile.py`, Purchase > Price files, table `pfm`). The supplier's own
  file: map its columns once (part number, price required; description, their reference, currency, list price,
  replaced by, minimum, multiple), the layout is kept per supplier and re-matched by header name next time; the header
  row can be any row. Check → first price / up / down / unchanged / **held** (moves more than ± tolerance %, default
  20 — only imported when ticked) / new part (only with "create the parts we do not have", needs a description) /
  error. Part found by our number, their reference on the part's supplier line, the number without spaces / dashes /
  dots, the secondary number. Import: one transaction, prices from the "valid from" date (the old one closed the day
  before), supplier line created if missing (default if the part has none), list prices optional, "Replaced by" makes
  one-way replacements (a loop is skipped and reported). Errors + held lines download as their file with a Reason
  column. PSU 2 (PAR 2 to create parts).

- **Printed PO v3 (5.3)** (`printing.po_print_data`). Deliver-to box with the warehouse address, phone and delivery
  instructions (`loc.dins`) — one box per warehouse when the lines go to several (then a Deliver to column on the
  lines); a subcontracting PO (fee lines only) delivers to the MO's plant. Invoice-to box (own company BT, else HO
  address, VAT no.). Attn. = the supplier contact who receives POs (`ctc.docs` PO, else the main contact). Terms line:
  payment terms and method, Incoterm + place, carrier we use (`trd.pcar`), buyer (the PO creator).
- **Part picture (5.3)** (`files.picture_of`, `GET /api/parts/{sku}/picture`, PAR 1). No field: the image filed in the
  part's Documents named by its part number (P100.jpg / .png / .gif / .webp, any case; the latest wins). Thumbnail top
  right of Parts info, click = full size. The webshop will read the same file.
- **Customer prices and quantity breaks (5.3)** (`pricing.py`, `prc.qmin`). Any sales line of the price table can carry
  a quantity break (from qty): it only applies when the line asks at least that much; between lines just as specific,
  the highest break reached wins. List price with breaks, one customer's own prices with breaks, rules on criteria with
  breaks (Parameters > Pricing, From qty column). A customer with their own price never pays more than the list price
  for the same quantity (`best_line`). Set on Parts > Suppliers (New sales price: customer empty = list, from qty,
  price, from / to; Remove) — SAL 3; import kind **CPR** "Sales prices". Sales lines price at their quantity; the
  line hint shows the next breaks ("10+: 9.00"). `fixed_line` / `set_price` only touch lines without a break.
  **Customer price list**: `GET /api/price-list/{customer}`, print `/print/price-list/{customer}` (document type PL,
  button "Price list" on a customer in Parameters > Third parties): what they pay at each step.
- **Subcontracting: components out, invoice differences (5.3)** (`mo.py`, `invoicing.py`). *Send parts* on a
  subcontracted operation = a transfer (TR, `mvh.mor` = the MO) of its components still to issue to OUR consignment
  location at the subcontractor (type CS, created on first use, e.g. SC5CS) — still our stock, no longer to pick
  (`to_issue` less `at_sub`). Reporting the operation issues (MI) the quantity used from there (`mcf.msub`; cancelling
  the report puts it back there); a sent component is not backflushed again. *Bring back* = transfer of what is left.
  The subcontractor's invoice: Supplier invoice screen lists their open subcontracting PO lines (`GET
  /api/invoices/subcontract-lines`); the SI line points at the PO fee line (`inl.orl`, `ltyp` F, no receipt). Invoiced
  − absorbed (routing price × qty, base) = `inl.sdif`: onto the MO's machine / subcontract actual cost while it is open
  (`spst` WIP → the close puts it on the stock), else to the manufacturing variance (VAR). Finance: Dr subcontracting
  absorbed (cleared) + Dr WIP / manufacturing variance for the difference, Cr creditors. Not on an invoice to receive.
  Fixed on the way: a transfer to a location held by a third party (consignment) no longer posts through
  intercompany — only a location of another own company does.
- **Manufacturing imports (5.3)** (`importer.py`). **CCN** cost centres and **LAB** labour types (by code: created or
  updated, empty cell = unchanged), **RTG** routings (one line per operation, a second line of the same operation adds a
  labour type; draft created or its operations replaced, released never touched; subcontractor + price + lead),
  **BOM** gets an Operation column, **STK** opening stock gets *Lot / serial numbers* and *Expiry* (checked like a
  receipt: serial count = qty, not already in stock nor twice in the file; lots add up to the line).

## Next (agreed order)

Done since the list was written: no shared starter password (first admin ADMIN gets a random one, printed + data/FIRST-ADMIN.txt; SM_FIRST_PASSWORD for scripts), backups kept next to their own database (tests no longer prune real backups), sign-in throttling (auth.py, 5 wrong passwords per code + address or 20 per address in 15 min → 429 for 15 min), demo database (`demo.py`), user guides (`docs/guide/`), product name (Freyja).
Also missing (Nov 2026 review): structured e-invoices (UBL / Peppol BIS, Factur-X), French till rules for counter
cash sales, HTTPS / Windows-service install, warranty claims, French screens.

See "rest of free ERP - v5.3.xlsx" (the to-do sheet). Open after 5.3: REST API keys + CORS lock-down, webshop options
(pack, drop-ship), barcodes, wave picking, shop-floor screen, quality (inspection, NCR), manufacturing KPIs,
maintenance, forecasting, proforma / down payments, EU OSS VAT, SMTP sending, volume test,
hosting and open-source release.

## API

- `GET /api/parts/search?sku=tube*` (or `name`, `brand`, `secsku`) · `GET/PATCH /api/parts/{sku}`
- `GET /api/stock/{sku}` — stock rows with owner, location, holder, `tval` computed
- `GET /api/codes/{dom}` — code list from `cod`, e.g. `loc.type`, `res.res`
- `GET /api/third-parties[?role=O|C|S|M|T|P]` · `GET /api/third-parties/search?q=`
- `GET/PATCH /api/third-parties/{code}` · `POST /api/third-parties`
- `POST /api/third-parties/{code}/locations` · `PATCH /api/third-parties/{code}/locations/{lcode}`
- `GET /api/locations-tree` · `GET /api/abc-levels` · `GET /api/reorder?scope=ALL|1,2&levels=A,B`
- `GET /api/parts/{sku}/rules` · `PUT/DELETE /api/parts/{sku}/rules/{loc_id}`
- `GET/POST /api/parts/{sku}/suppliers` · `PATCH/DELETE /api/parts/{sku}/suppliers/{code}` · `GET /api/parts/{sku}/po-lines`
- `GET/POST /api/purchase-orders` · `POST /api/purchase-orders/from-reorder` · `GET /api/purchase-orders/{id}`
- `POST /api/purchase-orders/{id}/action` (send / reopen / cancel) · `POST/PATCH/DELETE /api/purchase-orders/{id}/lines[/{line}]`
- `GET /po/{id}/print` — printable PO
- 5.3: `GET /api/parts/{sku}/picture` · `POST /api/parts/{sku}/sales-prices` · `DELETE /api/sales-prices/{id}` ·
  `GET /api/price-list/{customer}` · `GET /print/price-list/{customer}` · `POST /api/mo/{id}/subcontract/send`
  (opr, lines, back) · `GET /api/invoices/subcontract-lines?supplier=`
- `GET /api/receipts/open-lines?supplier=&loc_id=&type=RS|RT` · `GET/POST /api/receipts` · `GET /api/receipts/{id}`
- `POST /api/receipts/{id}/lines/{line}/cancel` — cancel one receipt / return line
- `DELETE /api/third-parties/{code}` — only while nothing references it
- `GET/POST /api/movements` · `GET /api/movements/{id}` · `GET /api/parts/{sku}/movements` · `GET /api/locations`
- `GET /api/invoices/pending?supplier=&type=SI|CN` · `GET /api/invoices/allocation-candidates?supplier=&loc_id=&dfrom=&dto=`
- `GET/POST /api/invoices` · `GET/DELETE /api/invoices/{id}` · `GET /api/suppliers/{code}/coefficient`
- `GET /api/units` — units with their dimension (standard) or none (pack)
- `GET/POST /api/counts` · `GET /api/counts/coverage` · `GET /api/counts/{id}` · `POST /api/counts/{id}/action`
  (fill / refresh-moved / post / cancel) · `PATCH/DELETE /api/counts/{id}/lines/{line}` ·
  `POST /api/counts/{id}/lines/{line}/refresh` · `PATCH /api/counts/{id}/sheets/{sht}` ·
  `POST /api/counts/{id}/sheets/{sht}/lines` (found part) · `GET /print/count/{id}?sheet=&recount=&book=&sort=`
- Finance: `GET /api/finance/setup` · `PUT /api/finance/settings|accounts|rules|taxes|families` · `POST /api/finance/seed` ·
  `GET /api/finance/resolve?flow=&fam=&dep=&vreg=&own=` · `GET /api/finance/pending` · `POST /api/finance/post` ·
  `GET /api/finance/journal?own=&dfrom=&dto=&acc=&jnl=&q=&batch=` · `GET /api/finance/balance?own=&dto=` ·
  `GET/POST /api/finance/exports` · `GET /api/finance/exports/{num}/csv` · pull: `GET /api/finance/api/entries?after=&batch=&own=`,
  `GET /api/finance/api/parties?role=C|S`

## Emailing a document (4.8)

Every PDF the software issued (order, delivery note, invoice, credit note, purchase order, quotation) has an **Email** button in its Documents block. It downloads an `.eml` draft: recipient taken from the contacts who receive that document type (else the main contact, else the third party's email), subject, a short text and the PDF attached. It opens in Outlook, Apple Mail or Thunderbird as a draft, ready to read and send. Direct SMTP sending is the next step.

Email texts are set in **Parameters > Email** (subject and text, with clickable tags), per document, company and language like the titles (the language is the recipient's). Tags between percent signs are replaced when the draft is made: `%contact%` `%number%` `%document%` `%company%` `%party%` `%date%` `%amount%` (total incl. VAT; purchase order excl. VAT) `%due%` (invoice due date, quotation validity). An unknown tag stays as typed; empty fields use the standard text. The draft can still be edited in your mail program before sending.

## DDMRP buffers — reorder rule 60 (4.9)

A part at a location gets a **buffer** when its reorder rule is **60 — DDMRP** (Parts > Reorder rules): *Buffer profile no.* and, optionally, an *ADU* and a *lead time* typed by hand (0 = calculated / the supplier's).

- **Parameters > DDMRP**: the usage window (days), the spike threshold and horizon, and the **buffer profiles** (lead time factor %, variability factor %, order cycle days). Three profiles are provided; each rule points to one by its number.
- **ADU** = customer deliveries less customer returns at that location over the window, divided by the window. **Lead time** = the default supplier's (part-supplier line, else the third party, else the brand's supplier). The supplier's minimum order quantity feeds the green zone.
- **Zones**: yellow = ADU × lead time; red = ADU × lead time × lead time factor × (1 + variability factor); green = the largest of ADU × lead time × lead time factor, the minimum order quantity, ADU × order cycle.
- **Net flow position** = on hand + in transit + on order + draft orders − qualified demand (customer orders past due or due today, plus spikes: lines of at least the spike threshold — a share of the red zone — due within the horizon).
- When it is at or below the top of yellow, the rule fires in **Stock reordering** and proposes the top of green less the net flow position (rounded to whole units and to the supplier's minimum and multiple like every other rule).
- **Purchase > DDMRP buffers** shows every buffer: zones bar with the net flow marker, red / yellow / green status, priority (net flow as % of the top of green), and the quantity to order. A buffer that cannot be calculated says why (no lead time, no usage, unknown profile).
- Rules 61 and 62 (Poisson variants) are still stubs.

## Part options (1.1)

- `partopts.py` / `options.js`. Tables `opt` (option of a model), `opv` (choice), `opl` (part change: A add,
  R instead of, X leave out; `wth` 'SIZE=L' = only together with that choice). `par.mdl/opts/optp` on a build.
- `build()` makes or finds the build for a set of choices, on the caller's transaction. Same choices + same BOM +
  same routing = same build. Number: model - choice of the `opt.fsku` option + counter (`_new_sku`); a choice
  ending in a digit gets a second dash (`TITRACK-54-001`).
- Quotation line: stays on the model, choices in `orl.opts`, names in `orl.txt`; `for_quote()` tries the build in a
  savepoint to price it. `sales._quote_to_order` builds it. Sales order line: built at once.
- `opv.nogo` = choices it does not go with (checked both ways in `resolve`).
- Why a part per build and not options on the order line: average cost, stock, delivery and MRP all work per SKU.
- Not built: option-dependent routing time, Excel import of options, deleting pictures no longer used.

## Part specs (1.1)

- `partspecs.py` / `specs.js`, table `psp` (sku, act IS / IN / MAX / MIN, spc = cod `par.spc`, val). Codes with `fact` = 0
  are not compared. Values are normalised on save (`values()`: upper case, `;` between values, decimal comma to point).
- One place refuses: `partopts.resolve()` (preview, quotation, order line, website request, acceptance). It compares the
  model itself and the final direct components, once per SKU; a sub-assembly says itself what it is.
- `gaps()` = allowed but said: a limit nobody can check. `fit_of()` puts it on open quotation lines (`line.fit`, screen only).
- Website: `fit` in the catalogue (`website._fit`), parts without number or name. `clashes()` in the block does the same
  comparison as `problems()`; `tests/test_specs.py` asks both every combination (needs node). Change one, change both.
- `opv.nogo` stays for what is not a measurement (two colours nobody wants together).
- Excel import: `importer.SpcKind`, one line per spec; specs that are not in the file stay.
- Sales line **B** (configured part): a way in, not a line type. The line stays `ltyp` P. Has options = B (`GET /api/models`,
  picked by picture), no options = P; specs do not decide it. Its name is `cfg opt.name` (Parameters > General).
- `PATCH /api/sales/{id}/lines/{n}` takes `options` on a quotation line; the build is still only made on acceptance.

## Bikes in stock and parts swaps (1.1)

- `swaps.py`; tests `test_swaps.py`. A swap is an MO (`orh` type MO) with `sws` = the finished build taken, `swn` = its serial, `swm` =
  minutes; quantity always 1, no routing, made released. Parts taken off are in `swr`. `opt.fswp` / `opt.wmin` = the tick and the minutes.
- `free()` is stricter than availability: draft sales orders and open MOs count too.
- `compare()`: every differing option is ticked, and the two **bills of materials** differ only by parts those options name. A build
  made from an older BOM is therefore not offered when something else changed since.
- `swap_done()` is the only way to finish one (report, close, plan are refused): MI, then one MR with the build and the parts taken off,
  then CLOSED with no variance. So an MR can hold other parts than `orh.msku`: anything that counts "received on an MO" must filter
  `mvl.sku = orh.msku`. Cancelling after the issue puts the parts back (`undo_issue`).
- Labour rate: first labour type of the build's routing, else the first one in Resources.
- `POST /api/swaps`: for an order line, or `model` + `choices` + `loc_id` for our own stock; `qty` = that many orders, all or none.
- Not built: the serial number of a removed tracked part (it gets a new one).
- Website: `cfg web.stock`; `ready` in the catalogue = the choices of the free builds, no number, no quantity. `web.base` is the hash
  without `ready`: when only the stock moved, `tick()` publishes on its own; anything else still waits for a person.
- `orl.goes` = the line NUMBER of the bike a spare goes with (copied from quotation to order). `partopts.goes_with()` says, never refuses.

## Workshop, warranty and passport (1.1)

- `workshop.py` / `workshop.js`, tables `wsj` (job), `wsl` (lines, payer C / W / G), `wcl` (claims); `bikes.py`, table `bfe`; permission
  DEL. Tests `test_workshop.py`.
- Nothing moves before `done()`. Customer lines: one confirmed SO, delivered through `sales.post_delivery` (FROM_PICKING set: the mechanic
  took them). Warranty and goodwill parts: one AO, so no zero lines on the customer's papers. Labour on the SO is one fee line per
  job line at its total (20 min is not 0.333 h). The job, not the SO, holds the real result (own labour, warranty, what came back).
- Everything but the delivery is one transaction. If the delivery is refused afterwards the job is done and says so (`to_deliver`).
- Passport = worked out: MI lines of the MO that made the serial, minus / plus swaps, then `bfe` events (FIT / OFF from jobs, NUM noted by
  hand). An MO of several pieces cannot say which piece got which serial: the numbers stay empty and can be noted.
- Warranty: `par.wmon`; build -> its model; a part without one -> the bike's; 0 = none. From the delivery (DC), a part fitted later from that day.
- `POST .../lines/{n}/claim` opens a claim before the repair and puts the job in WAIT; `done()` skips lines that have one, refused or not.
- Accepted claims: `rqty` comes in by an AI at average cost. `rpart` / `rlab` make a CN (`wcl.cn`) whose lines have no `mvl`: finance books
  them on ADJ (perpetual), where the AO of the warranty parts went. Needs INV level 2. Deleting that CN takes the money off the claim.
- Not built: loan bikes, photos on a job (use Files on the order), reminders to customers, time slots.

## Website (1.1)

- `website.py` / `website.js`, table `web` (requests; personal details cleared once handled), cfg `web.*`.
- Freyja always calls, never the website: `website/freyja-mailbox.php` (real hosting) and `website/site_server.py`
  (this computer) speak the same protocol; `tests/test_website.py` runs the same tests on both. Change one, change both.
- The key is made by Freyja, stored encrypted (mail.py `_enc`); the PHP file only holds its SHA-256.
- `catalogue()` lists every published field by hand. Never publish `SELECT *`.
- `website/freyja-block.html` is the block a maker pastes. `website/demo/index.html` holds a copy of it: change both.
- Demo data: `backend/demo_bikes.py`, pictures in `website/demo-pictures/`, state in `data/website-demo/`.
- Picture: `opv.pics` (file, layer, only with) and `opv.moves` (layers first..last shifted by x %, y %). The block paints
  `#freyja-picture` and every `[data-freyja-picture]`, marks a new image `data-new` for the website's own animation, and
  offers `freyjaBuild.set(choices)`. The demo page's ready-made builds are only lists of choices.
- `freyjaBuild.model(code, choices)` and `.models`: a website draws its own tabs. The demo page does (`HERE`: title,
  landscape and first build per bike; the rest comes from the catalogue; tab pictures in `website/demo/bikes/`).
- Demo bikes: `BIKES` in `demo_bikes.py` (bill of materials = always there, options = the rest). `--refresh` adds what an
  older demo lacks and gives the gravel bike's untouched BOM a revision B.
- Build name = `name_of()` (size + `opt.fname` options), description = `label_of()`; `rename_builds()` converts older ones.
- Picture on documents: `partopts.picture()` gives the layers (same rules as `paint()` in the block: change one, change
  both). `orl.pic` is empty on a draft (drawn live) and set by `freeze_pictures()` at send / accept / confirm. It holds file
  names, so files in `data/files/website` must never be deleted while a document uses them.
- `web.quote = 1`: `quote_waiting()` after each collection. `_doubt()` says why a request waits (`web.why`); at most
  `PER_DAY` a day. Always a DRAFT, always a prospect (role P -> C in `sale_action` accept). Nothing is ever sent alone.
