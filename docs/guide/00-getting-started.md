# Getting started

## The first start
Installed with `Freyja-Setup.exe`, Freyja opens on a **Welcome** page that asks
for two things:

1. **The administrator password**, for the user **ADMIN** (8 characters or more).
2. **A second place for the backups**: a OneDrive, Google Drive or Dropbox folder,
   a USB disk… (buttons offer the ones found on the computer). You can leave it
   empty and set it later in Parameters > General, but do it: it is what saves the
   business when a computer is stolen or breaks.

That page only works on the computer where Freyja is installed. Then create your
real people in **Parameters > Users**.

Forgotten the only admin password? On the computer that holds the database, run
`py admin_cli.py reset-admin <code>` from the `backend` folder.

## The first things to set up
1. **Your company** — Parameters > Third parties, tick the **Own company** role.
   Add its warehouses and plants as locations, with their currency.
2. **Currencies** — Parameters, if you buy or sell in more than one.
3. **Parts** — Parts > New part. A part has a stock unit that never changes once
   it has moved.
4. **Suppliers on the parts** — Parts > Suppliers: price, pack and lead time.
5. **Opening stock** — Parameters > Import > Opening stock, or Stock movements >
   Adjustment in. This is the only time you type stock directly; after that it
   only moves through documents.

## Finding your way
The menu on the left groups the screens: Parts, Purchase, Sales, Workshop,
Manufacturing, Stock, Reports, Parameters. Most lists search as you type, with `*` as a
wildcard (`tube*`, `*ACM*`).

## A demo to practise on
Run `py demo.py` then open the database `data/demo.db` — a fictional company you
can click around without risk. See the main README.

For bike makers: double-click `start-bike-demo.bat` (in the source code from
GitHub, not in the installed program; it needs Python). It opens Freyja with Hollin,
a fictional bike maker, and its website next to it. Sign in with **DEMO** /
`demo1234`. `reset-bike-demo.bat` puts it back to its first day.
