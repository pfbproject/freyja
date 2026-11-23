"""Freyja — the same company never twice (5.1).

While a third party is typed, the screen lists the ones that look like it; on save:
  * the same VAT number as another third party  -> refused (almost always the same company);
  * the same name (once legal forms, case, accents and punctuation are set aside),
    the same email domain (not a public mailbox) or the same IBAN -> a warning to confirm.
A company with several roles is ONE third party: a supplier that becomes a subcontractor
gets the role ticked on its existing record, not a second record.
"""
import difflib
import re
import unicodedata

LEGAL = {"ltd", "limited", "plc", "dac", "clg", "uc", "ulc", "teo", "teoranta", "cpt", "llp", "lp",
         "sarl", "sas", "sasu", "sa", "eurl", "sci", "snc", "scop",
         "gmbh", "ag", "kg", "ohg", "ug", "bv", "nv", "bvba", "vof", "srl", "spa", "sl", "slu",
         "inc", "llc", "corp", "corporation", "co", "company", "the", "and", "et", "und", "de", "of"}
PUBLIC_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "hotmail.fr", "hotmail.co.uk", "live.com",
               "live.ie", "live.fr", "msn.com", "yahoo.com", "yahoo.ie", "yahoo.fr", "yahoo.co.uk", "icloud.com", "me.com",
               "mac.com", "aol.com", "eircom.net", "gmx.com", "gmx.de", "gmx.fr", "orange.fr", "wanadoo.fr", "free.fr",
               "sfr.fr", "laposte.net", "proton.me", "protonmail.com", "skynet.be", "telenet.be", "btinternet.com"}
GROUPS = {"C": "CP", "P": "CP", "S": "SMT", "M": "SMT", "T": "SMT", "O": "O"}


def norm_name(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().replace("&", " and ")
    words = re.findall(r"[a-z0-9]+", s)
    return " ".join(w for w in words if w not in LEGAL)


def norm_vat(v):
    v = re.sub(r"[^A-Za-z0-9]", "", v or "").upper()
    return v[2:] if len(v) > 4 and v[:2].isalpha() else v      # IE1234567X = 1234567X


def mail_domain(m):
    m = (m or "").strip().lower()
    d = m.rsplit("@", 1)[1] if "@" in m else ""
    return d if d and d not in PUBLIC_MAIL else ""


def norm_iban(v):
    return re.sub(r"\s", "", v or "").upper()


def _city(conn, trd_id):
    r = conn.execute("SELECT city FROM loc WHERE trd = ? AND COALESCE(city, '') <> '' ORDER BY id LIMIT 1", (trd_id,)).fetchone()
    return r["city"] if r else None


def find(conn, name=None, vatn=None, mail=None, iban=None, exclude=None, fuzzy=True, limit=12):
    """Third parties that look like this one: [{code, name, role, fact, city, vatn, why: [...], strong}],
    the most likely first. strong = same VAT number. fuzzy: close names too (the type-ahead list),
    else only the same name once normalised (what a save checks)."""
    n, v, d, i = norm_name(name), norm_vat(vatn), mail_domain(mail), norm_iban(iban)
    if not any((n, v, d, i)):
        return []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(trd)")}
    out = []
    merged = " WHERE mrg IS NULL" if "mrg" in cols else ""             # a merged one is not a candidate any more
    for t in conn.execute(f"SELECT id, code, name, role, fact, vatn, mail{', iban' if 'iban' in cols else ''} FROM trd{merged}").fetchall():
        if exclude is not None and t["id"] == exclude:
            continue
        why, score = [], 0.0
        if v and t["vatn"] and norm_vat(t["vatn"]) == v:
            why.append("same VAT number"); score += 10
        if i and "iban" in cols and t["iban"] and norm_iban(t["iban"]) == i:
            why.append("same IBAN"); score += 5
        if d and mail_domain(t["mail"]) == d:
            why.append(f"same email domain @{d}"); score += 3
        tn = norm_name(t["name"])
        if n and tn:
            if tn == n:
                why.append("same name"); score += 4
            elif fuzzy:
                r = difflib.SequenceMatcher(None, n, tn).ratio()
                if r >= 0.82 or (len(n) >= 4 and (tn.startswith(n) or n in tn.split() or (len(tn) >= 4 and n.startswith(tn)))):
                    why.append("similar name"); score += 1 + r
        if why:
            out.append({"code": t["code"], "name": t["name"], "role": t["role"], "fact": t["fact"], "vatn": t["vatn"],
                        "city": _city(conn, t["id"]), "why": why, "strong": "same VAT number" in why, "_s": score})
    out.sort(key=lambda x: (-x["_s"], x["name"]))
    for x in out:
        x.pop("_s")
    return out[:limit]


def same_group(role_a, role_b):
    """Do two role sets share a family (customer-prospect / supplier-subcontractor-carrier / own)?"""
    ga = {GROUPS.get(c, c) for c in role_a or ""}
    gb = {GROUPS.get(c, c) for c in role_b or ""}
    return bool(ga & gb)
