# Getting started

## Signing in
The first time the software runs it creates an administrator **ADMIN** with a
random password, shown in the window that started it and saved in
`data/FIRST-ADMIN.txt`. Sign in, choose your own password (you must), and delete
that file. After that, create your real people in **Parameters > Users**.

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
The menu on the left groups the screens: Parts, Purchase, Sales, Manufacturing,
Stock, Reports, Parameters. Most lists search as you type, with `*` as a
wildcard (`tube*`, `*CAT*`).

## A demo to practise on
Run `py demo.py` then open the database `data/demo.db` — a fictional company you
can click around without risk. See the main README.
