"""Freyja — currency codes.

Data and screens use the ISO code (EUR, GBP, USD): it is unambiguous ('$' is
a dozen currencies), it sorts, and it is what banks and suppliers print. The
symbol is only a display detail, kept on the cur row (cur.sym) and used on
printed documents.

Its own module because main, purchasing and invoicing all need it and main
imports the other two.
"""
import re

from fastapi import HTTPException

# What a symbol typed in the old days means, and the usual symbol of a code.
KNOWN = {
    "EUR": ("Euro", "€"),
    "GBP": ("Pound sterling", "£"),
    "USD": ("US dollar", "$"),
    "CHF": ("Swiss franc", "CHF"),
    "JPY": ("Japanese yen", "¥"),
    "CNY": ("Chinese yuan", "¥"),
    "CAD": ("Canadian dollar", "C$"),
    "AUD": ("Australian dollar", "A$"),
    "SEK": ("Swedish krona", "kr"),
    "NOK": ("Norwegian krone", "kr"),
    "DKK": ("Danish krone", "kr"),
    "PLN": ("Polish zloty", "zł"),
}
SYMBOL_TO_ISO = {"€": "EUR", "£": "GBP", "$": "USD", "US$": "USD", "¥": "JPY",
                 "EURO": "EUR", "EUROS": "EUR", "POUND": "GBP", "DOLLAR": "USD"}

ISO_RE = re.compile(r"^[A-Z]{3}$")


def to_iso(raw):
    """'€' -> 'EUR', ' gbp ' -> 'GBP', '' -> None. Unknown text comes back as typed, upper-cased."""
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    return SYMBOL_TO_ISO.get(s.upper(), SYMBOL_TO_ISO.get(s, s.upper()))


def symbol_of(conn, code):
    """What to print in front of an amount: the symbol when there is one, else the code."""
    if not code:
        return ""
    r = conn.execute("SELECT sym FROM cur WHERE code = ?", (code,)).fetchone()
    if r and r[0]:
        return r[0]
    return KNOWN.get(code, (None, code))[1]


def check(conn, raw, what="Currency"):
    """The ISO code for a value typed on a screen, refused unless it is one of
    the currencies set up in Parameters > General — so a typo can never create
    a currency nobody has a rate for."""
    code = to_iso(raw)
    if code is None:
        return None
    if not conn.execute("SELECT 1 FROM cur WHERE code = ?", (code,)).fetchone():
        raise HTTPException(400, f"{what} {code} is not set up — add it in Parameters > General > Currencies first")
    return code


def upgrade_codes(conn):
    """One-off: databases from before this change hold symbols (€, £) instead of
    codes. Rename them everywhere in one transaction; does nothing once done."""
    rows = conn.execute("SELECT code, name, sym FROM cur").fetchall()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    with_cur = [t for t in tables if t != "cur"
                and "cur" in [c[1] for c in conn.execute(f"PRAGMA table_info({t})")]]
    todo = {}
    for r in rows:
        iso = to_iso(r[0])
        if iso != r[0] and ISO_RE.match(iso or ""):
            todo[r[0]] = iso
    # Symbols typed on locations / suppliers / documents but missing from cur
    for t in with_cur:
        for (v,) in conn.execute(f"SELECT DISTINCT cur FROM {t} WHERE cur IS NOT NULL"):
            iso = to_iso(v)
            if iso != v and ISO_RE.match(iso or ""):
                todo[v] = iso
    fill_sym = [r for r in rows if not r[2] and (r[0] in KNOWN or r[0] in todo)]
    if not todo and not fill_sym:
        return
    conn.execute("BEGIN")
    try:
        for old, iso in todo.items():
            have = conn.execute("SELECT 1 FROM cur WHERE code = ?", (iso,)).fetchone()
            if have:
                conn.execute("DELETE FROM cur WHERE code = ?", (old,))
            else:
                name, sym = KNOWN.get(iso, (iso, old))
                conn.execute("UPDATE cur SET code = ?, sym = COALESCE(sym, ?), "
                             "name = CASE WHEN name = ? OR name = '' THEN ? ELSE name END WHERE code = ?",
                             (iso, sym if iso in KNOWN else old, old, name, old))
            for t in with_cur:
                conn.execute(f"UPDATE {t} SET cur = ? WHERE cur = ?", (iso, old))
        for code, (name, sym) in KNOWN.items():
            conn.execute("UPDATE cur SET sym = ? WHERE code = ? AND (sym IS NULL OR sym = '')", (sym, code))
            conn.execute("UPDATE cur SET name = ? WHERE code = ? AND name = code", (name, code))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def rate_between(conn, src, dst):
    """1 src = ? dst, worked out from the two rows against the base currency.
    None when either currency is unknown, so the screen asks for the rate."""
    if not src or not dst or src == dst:
        return 1.0
    a = conn.execute("SELECT rate, fbase, ddat FROM cur WHERE code = ?", (src,)).fetchone()
    b = conn.execute("SELECT rate, fbase, ddat FROM cur WHERE code = ?", (dst,)).fetchone()
    if not a or not b or not b[0]:
        return None
    # A currency nobody has given a rate to yet would quietly pass 1.00 around,
    # so it is treated as unknown and the screen asks instead.
    for r in (a, b):
        if not r[1] and not r[2]:
            return None
    return round(a[0] / b[0], 6)


def to_base(conn, amount, code):
    """An amount in `code` expressed in the base currency (today's rate).
    Unknown currency: returned unchanged."""
    if amount is None or not code:
        return amount
    r = conn.execute("SELECT rate FROM cur WHERE code = ?", (code,)).fetchone()
    return amount * r[0] if r and r[0] else amount


def base_code(conn):
    r = conn.execute("SELECT code FROM cur WHERE fbase = 1").fetchone()
    return r[0] if r else None
