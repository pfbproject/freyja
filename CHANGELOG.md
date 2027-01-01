# Changelog

All notable changes to Freyja. Versions follow [Semantic Versioning](https://semver.org):
MAJOR.MINOR.PATCH — a MINOR adds features, a PATCH only fixes.

## [Unreleased]

- **Website in Safari**: the bike builder and the Hollin demo site stayed empty in Safari 16. If you already pasted
  `freyja-block.html` into your website, paste the new one over it.

## [1.1.0] — 2026-12-30

New tables and columns, added on their own at the first start (a backup is taken before).

- **Options on a made part** (Parts > Options): size, colour, wheels… An option is a
  parameter; each choice says which parts it adds, uses instead of another, or leaves
  out of the bill of materials, and what it adds to the price. A change can depend on a
  second choice (a frame bought painted is one part per size and colour).
- **Specs** (Parts > Specs): what a part is (rim depth 60) and what it accepts from the others
  (rim depth 40 at most). Freyja compares the parts of a build, so nobody writes rules
  between two parts. What does not fit is greyed out on the website with the reason, refused
  on a quotation or an order, and checked again when a quotation is accepted, before the
  part number and bill of materials are made. A spec nobody filled in blocks nothing: the
  quotation says it could not be checked. The names are yours: Parameters > Codes > Specs.
- **A line of its own for what is configured** (a bike): pick the model by its picture, then its
  choices. A part with options is one, whatever it is; any other part stays a part line. Your
  name for it is in Parameters > General > Configured parts (Bike, Table, Door…).
- **Bikes in stock**: pick a model and the finished ones nobody ordered come first, with their picture, options and serial
  number: *Sell this one*. A bike on any sales order, even a draft, is not offered. If the choices made are those of a
  finished bike, Freyja says so.
- **Parts swap**: a customer wants the bike in the workshop, with other wheels. Tick on an option that it *can be changed on a
  finished one* and how many minutes it takes (Parts > Options). While you choose, Freyja says which bike can become it; on
  the confirmed order, *Swap parts* makes the job and its one-page sheet for the mechanic. *Swap done* takes the new parts out,
  puts the old ones back into stock at their value, and gives the bike its new reference with the same serial number. Its
  cost is bike + new parts + labour − old parts; the sale price does not move. Several at once, or for your own stock without
  an order (Parts > Options > Try it).
- **Workshop** (new menu): a bike of any brand comes in, with what is wrong, a day and a mechanic. Parts and labour are noted, and
  each line says who pays: the **customer**, the **warranty** or **you** (goodwill). *Finished* takes the parts out of stock, makes
  the sales order of what the customer pays, ready to invoice, and prints a report. The planning shows the minutes booked per
  mechanic and day against the minutes they have.
- **Warranty**: months on a bike and on any part (Parts > Parts info), counted from the delivery. Freyja proposes who pays.
- **Warranty claims on suppliers**: one opens for each part changed under warranty, when the job is finished, or before with *Claim
  now* when the supplier has to agree first or sends the part. Refused, or accepted: a replacement part (it comes into stock), a
  credit and money for the labour, in any mix. The money becomes the supplier's credit note, with its VAT, and goes to the accounts.
  The job shows what it really cost you.
- **Bike passport**: type a serial number and see what is on that bike today, each part's serial number and warranty, who has it,
  and its history: made, swapped, delivered, repaired. Note the number of a motor or a crankset by hand if it was not tracked.
- **A spare for a bike on the same quotation** (a second wheelset): say which line it goes with and Freyja checks that it fits.
- **Bikes in stock on the website**: a tick in Sales > Website shows the finished ones as *Ready now*. Off unless you tick it.
- **Specs from Excel** (Parameters > Import) and **bikes only** when you run a report.
- **Edit a line** of a quotation or a draft order: the options of a bike (quotation), quantity,
  price, discount, date needed and description, in one place under the line. The boxes that
  could already be changed in the table now look like boxes.
- **Builds.** On a sales order the choices give a **build** with its own bill of materials,
  routing, stock and cost, numbered model, size, counter: `TITRACK-M001` (a counter per
  size; tick which option goes into the number). The same choices give the same build
  again. Changing an option never changes a build already sold.
- **Names stay short**: a build is called model, size and what you tick *in the name*
  ("Hollin G1 Medium, Harbour blue"); its description holds the whole configuration, which
  is printed small under the name on quotations and orders, and written on invoices.
- **Quotations keep only the choices**, with their estimated cost and margin; the build is
  made when the quotation is accepted, at the price agreed.
- **Choices that do not go together** (rear rack, carbon wheels) are refused, with the reason.
- **Website** (Sales > Website): tick *Sold on the website* on a part, publish, and a plain
  HTML block in any page lets visitors build it, see the price and ask for a quote.
  Requests are collected by Freyja and become a quotation in one click. Between the two:
  one small PHP file on your own hosting. Components, costs and suppliers are
  never published, stock only if you tick it, and never how many. Pictures: one per product, per colour, or see-through layers per choice.
  A choice can also move layers (a longer stem carries the handlebar further).
- **The customer's bike on the documents**: a line with options shows its picture on the quotation, the order,
  their PDF and the manufacturing order. It is kept as it was when the quotation was sent.
- **Quotations on their own**: a tick in Sales > Website turns each request into a draft quotation. You check it
  and send it. A changed price or a choice no longer offered waits for you, with the reason.
- **Quotations for prospects**: somebody new from the website is a prospect, and a customer once they accept.
- **Five bikes in the demo**: road, long weekend, gravel, MTB and city, each with serial numbers,
  its bill of materials and its own options; the website shows them as tabs.
- **Bike demo**: `start-bike-demo.bat` opens Freyja with a fictional bike maker, and its
  website next to it, on this computer only.

## [1.0.1] — included in 1.1.0

Fixes only, no change to the database.

- **Credit notes, fixed discount**: goods coming back take their share of a fixed
  order discount with them. A full return used to be credited without it (invoiced
  80, credited 100).
- **Invoices and credit notes in kg, m, l**: quantities keep their 3 decimals
  (1.125 kg was credited as 1.12; a very small return got no credit note).
- **Crediting an invoice after a partial return** credits only what was left of it.
- **Two people saving at the same instant** can no longer deliver, invoice or
  receive the same thing twice, or collide on a document number.
- **Returns**: the return and its credit note are saved together, or not at all.
- **Deliveries**: the total per order line is checked when a line comes twice; the
  customer and the warehouse must be those of the order.
- **Quotations**: an accepted quotation can no longer be rejected, cancelled or
  accepted again. A sales order is confirmed, never "sent" past its checks.
- **Order lines**: closing a line short can no longer change the price of
  something already delivered.
- **Dates** that are not YYYY-MM-DD are refused with a clear message.
- Capacity, load and S&OP comparison no longer fail on a wrong date or scenario.

## [1.0.0] — 2026-12-01

First public release. Internal builds up to 5.3 came before it; their history is
in `docs/DEVNOTES.md`.

### What is in it
- **Parts & stock**: multi-company, multi-warehouse, bins, stock statuses, units,
  weighted-average landed cost, lots and serial numbers, cycle counts, full
  movement history. Stock only ever changes through movements.
- **Purchasing**: suppliers and packs, reorder proposals, purchase orders, goods
  receipt, supplier and cost invoices with a three-way match, landed costs.
- **Sales**: quotations, orders, picking, deliveries, interventions, invoices and
  credit notes, customer prices and quantity breaks, kits.
- **Reordering**: min/max, reorder point, periodic and **DDMRP** (rules 60, 61, 62)
  with frozen zones and the traffic-light priority.
- **Manufacturing**: BOMs with revisions, routings, cost centres, manufacturing
  orders at actual cost, MRP, capacity, S&OP, equipment rental, multi-level
  orders, subcontracting.
- **Finance hand-off**: balanced journal entries, CSV export, pull API, optional
  ERPNext connector.
- **Throughout**: users, profiles and permissions, change log, Excel imports,
  PDF documents and e-mail drafts.

### New for the release
- **Windows installer** `Freyja-Setup-1.0.0.exe` with Python inside: *Just this
  computer* (default) or *Server for my team*. Desktop icon, own window, start
  with Windows.
- **Microsoft Store package (MSIX)** for "Just this computer": signed by the Store, data in
  `%USERPROFILE%\Freyja` (kept when the app is uninstalled), starts with Windows.
- Finance night export now goes to `data\exports` next to the database, not inside the
  program folder (an installed Freyja could not write there).
- **First-start page**: choose the administrator password and the second backup
  place. Works only from the computer Freyja runs on.
- **HTTPS for *Server for my team***: Freyja makes its own certificate authority
  and server certificate, renews the server certificate on its own, and gives the
  laptops a one-click installer to trust it.
- **Backups to a second place**: OneDrive, Google Drive, Dropbox, iCloud, Box, a
  USB disk or a share, found automatically; documents included; warning on the
  welcome screen until set.
- **Barcodes**: any USB or Bluetooth scanner. Scan boxes on goods receipt, picking
  (scan to check, the row turns green when complete, a wrong part is refused),
  stock counts (scan the bin, then the parts), the sales counter (one scan = one
  more on the order) and the part lookup. Parts keep their manufacturers' EAN /
  UPC codes. Code 128 labels for parts and bins, on A4 sticker sheets (3 × 8) or
  small label printers.
- **E-mail sending**: Freyja sends orders, delivery notes and invoices itself
  through any SMTP provider (Gmail, Microsoft 365, OVH, IONOS…), with a test
  button, a copy to the sender, the PDF attached, and a log of what was sent.
  The password is stored encrypted. The `.eml` draft stays available.
- **Install as an app** in Edge and Chrome (manifest, icon).
- **Freyja the helper**: the dog in the corner. Click her for the **first steps**
  (company → warehouse → supplier → part → opening stock → backups → users, ticked
  as the data comes in) and two lines about the screen in use. She opens on her
  own only once, at a person's first sign-in on a new install. "Hide me" folds
  her into a paw tab.
- **A calmer look**: the new default theme is white, grey and Freyja green (the
  original is still there as *Warm* in My account). Screen names are the titles,
  Freyja's logo sits at the top of the menu, read-only fields look read-only, form
  drop-downs match the text boxes, and tabs stay on one line.
- **Lighter screens**: the long explanations are folded behind *? How this works*.
- **Freyja the dog** naps on empty lists and when everything is clear, and turns
  upside down on errors or when the server cannot be reached.
- **One date format** everywhere (27/11/2026), and amounts with their currency in
  the main lists.
- **Rate Freyja**: 5 stars and a comment, sent to PFB Project to steer the next
  versions.
- **Sign-in brake**: 5 wrong passwords for one user code (20 on any codes) from
  one computer within 15 minutes → refused for 15 minutes.
- No shared starter password: every new database gets its own random one.
- Licensed under **GPL-3.0**, copyright PFB Project ltd.

### Known gaps
See *Status — what is not built yet* in the README: structured e-invoices
(Peppol, Factur-X), French consumer counter sales, the
multi-user volume test and English-only screens.
