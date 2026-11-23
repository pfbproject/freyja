# Administration

## Users, profiles and permissions
Parameters > Users. A **profile** holds a set of permissions; a person follows a
profile and can have their own exceptions. Permissions are set per **area**
(Parts, Purchase, Sales, Manufacturing, Finance…) at a level:

- **0** none · **1** read · **2** create and edit · **3** approve / override ·
  **9** administrator.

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
sales prices, opening stock, reorder rules, replacements, alternatives, bills of
materials, routings, cost centres and labour types. Each has a template with a
Help sheet; the file is checked first (new / update / unchanged / error) and
only the valid lines are written. Errors come back as a file to fix and re-import.

## Documents
Parameters > Documents: the title, header, footer and terms of each printed
document, per company and language, plus logos. Parameters > Email: the subject
and text of the e-mail drafts, with tags like `%contact%` and `%number%`.

## Backups
The app copies the database into `data/backup/` on startup and every few hours —
the copy is the database *before* any change. Keep the folder; to restore, close
the app and copy a backup back over `data/stock.db`.
