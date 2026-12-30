# Administration

## Users, profiles and permissions
Parameters > Users. A **profile** holds a set of permissions; a person follows a
profile and can have their own exceptions. Permissions are set per **area**
(Parts, Purchase, Sales, Manufacturing, Finance…) at a level:

- **0** none · **1** read · **2** create and edit · **3** approve / override ·
  **9** administrator.

The workshop, the claims and the bike passport follow the **deliveries** area. Swapping
parts needs level 2 in Manufacturing, and recording a supplier's credit note from a
claim needs level 2 in supplier invoices.

Nobody can grant more than they hold, or lock themselves out of the Users
screen. Access can be restricted to certain locations per user. Passwords are
hashed; a new user must change theirs at first sign-in.

Recover an install with no usable login: run `py admin_cli.py reset-admin <code>`
on the machine with the database (see the main README).

## The change log
Parameters > Admin: one line per field changed, with who, when, and the old and
new value. Parts and third parties also have a History tab. Set how long the log
is kept (empty = forever).

## Import
Parameters > Import: third parties, locations, contacts, parts, supplier prices,
sales prices, opening stock, reorder rules, replacements, alternatives, part specs, bills of
materials, routings, cost centres and labour types. Each has a template with a
Help sheet; the file is checked first (new / update / unchanged / error) and
only the valid lines are written. Errors come back as a file to fix and re-import.

## Documents
Parameters > Documents: the title, header, footer and terms of each printed
document, per company and language, plus logos. Parameters > Email: the subject
and text of the e-mail drafts, with tags like `%contact%` and `%number%`.

## Backups
The app copies the database into its `backup` folder on startup and every 6
hours, and keeps the 20 most recent copies. **Parameters > General > Backups**
sets a second place (OneDrive, Google Drive, Dropbox, iCloud, Box, a USB disk or
a network share): every copy then also goes there, with the attached documents.
**Back up now** takes one at once. The welcome screen warns until a second place
is set. To restore, stop Freyja and copy a backup over `stock.db`.

## Server for my team
Installed as a server, Freyja answers on `https://<server name>:8443` with a
certificate it made itself. Each laptop trusts it once: the sign-in page has the
download links, or take `install-freyja-certificate.cmd` and `freyja-ca.cer` from
Start menu > Freyja > Certificate for the laptops, put both in one folder,
double-click the `.cmd` and answer Yes. If the server's name or IP address
changes, Freyja renews its own certificate at the next start, and the laptops
need nothing.

## Sending e-mails
Parameters > Email > **Sending**: pick your provider (Gmail, Microsoft 365, OVH…) to fill
the server in, then the sending mailbox's address and password, and **Send a test**.
Gmail and Microsoft 365 want an **app password**, made in the account's security
settings, not the normal password. The password is stored encrypted; the key is the
file `secret.key` next to the database, so keep it with your backups. Then the
**Email** button of any stored document (order, delivery note, invoice) opens a window
with the recipients, subject and text ready: change them if you like, then **Send**.
"Draft for my mail program" still gives the `.eml` file.

## Barcodes and labels
Any USB or Bluetooth scanner works: it types the code and presses Enter. Parts scan by
their own part number, and by any barcode added on the part (Parts info > Barcodes:
scan the manufacturer's EAN into the box). Print labels from the part (**Print labels**)
and for bins from Stock counts (**Bin labels**): A4 sticker sheets of 3 × 8, or one label
at a time for a small label printer. Bin labels read `BIN:` + the bin.
