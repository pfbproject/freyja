# Changelog

All notable changes to Freyja. Versions follow [Semantic Versioning](https://semver.org):
MAJOR.MINOR.PATCH — a MINOR adds features, a PATCH only fixes.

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
