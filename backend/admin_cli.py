"""Freyja — local administration from the command line.

Run ON the machine where the database file lives. It talks to no network and
opens no port: it is the way the owner (or you, giving support with their
agreement) can get back into an installation when nobody can sign in — without
any master password or hidden account in the code.

What it does, on the database that core.py points at (data/stock.db, or the
SM_DB file):

  reset-admin <CODE>     set a fresh password on a user (created if missing) and
                         give them every permission at the top level, so they
                         can get back in and fix the rest. The user MUST change
                         the password at the first sign-in (fchg).
  support-user <CODE>    the same, meant for a named support account you make
                         with the owner's agreement — e.g. a login of your own
                         on their install, which they can see and disable like
                         any other user.
  list-admins            show the users who currently have full Users access.

The password is asked for (hidden), or set with --password, or made for you
with --generate (and printed once). Every change is written to the change log,
so the owner sees exactly what was done and when.

Examples
  py admin_cli.py reset-admin ADMIN
  py admin_cli.py support-user SUPPORT --generate
  SM_DB=/path/to/stock.db py admin_cli.py list-admins
"""
import argparse
import getpass
import secrets
import sys

import audit
import auth
from core import DB_PATH, get_conn

# Every permission area, at the top level — a full administrator.
AREAS = ["PAR", "PSU", "RES", "REO", "PO", "RCV", "MOV", "INV", "TRD", "SAL",
         "DEL", "USR", "SET", "CNT", "LOG", "RPT", "MFG", "SOP", "FIN"]
TOP = 9


def _password(args):
    """The new password: --password, or --generate (printed once), or asked twice."""
    if args.password:
        return args.password
    if args.generate:
        pw = secrets.token_urlsafe(12)
        print(f"\n  Generated password: {pw}\n  (write it down — it is shown only now)\n")
        return pw
    pw = getpass.getpass("New password: ")
    if len(pw) < 8:
        sys.exit("The password must be at least 8 characters.")
    if getpass.getpass("Repeat it: ") != pw:
        sys.exit("The two passwords are not the same.")
    return pw


def _grant_full(conn, uid):
    """Give the user every area at the top level (their own rows, not a profile)."""
    known = {r["code"] for r in conn.execute("SELECT code FROM cod WHERE dom = 'prm.dom'")}
    trk = audit.person(conn, uid=uid).start()
    for dom in AREAS:
        if dom not in known:
            continue
        if conn.execute("SELECT 1 FROM prm WHERE usr = ? AND dom = ?", (uid, dom)).fetchone():
            conn.execute("UPDATE prm SET lvl = ? WHERE usr = ? AND dom = ?", (TOP, uid, dom))
        else:
            conn.execute("INSERT INTO prm (usr, dom, lvl) VALUES (?, ?, ?)", (uid, dom, TOP))
    conn.commit()
    trk.done()


def _set_user(args, label):
    code = args.code.strip()
    if not code:
        sys.exit("Give the user code.")
    pw = _password(args)
    conn = get_conn()
    try:
        u = conn.execute("SELECT id, code, fprf FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
        if u and u["fprf"]:
            sys.exit(f"{code} is a profile, not a person — pick a user code.")
        trk = audit.track(conn, "usr", "code = ? COLLATE NOCASE", (code,)).start()
        if u:
            uid = u["id"]
            conn.execute("UPDATE usr SET pwd = ?, fchg = 1, fact = 1 WHERE id = ?", (auth.hash_password(pw), uid))
            what = f"reset the password of {u['code']}"
        else:
            uid = conn.execute(
                "INSERT INTO usr (code, name, fprf, pwd, fact, fchg) VALUES (?, ?, 0, ?, 1, 1)",
                (code, label, auth.hash_password(pw))).lastrowid
            what = f"created {code}"
        conn.commit()
        trk.done()
        _grant_full(conn, uid)
    finally:
        conn.close()
    print(f"\n  Done — {what} on {DB_PATH}.")
    print("  Full administrator; they must change the password at the first sign-in.\n")


def list_admins():
    conn = get_conn()
    try:
        rows = conn.execute(
            """SELECT u.code, u.name, u.fact,
                      COALESCE(p.lvl, (SELECT lvl FROM prm WHERE usr = u.prf AND dom = 'USR')) AS usr_lvl
               FROM usr u LEFT JOIN prm p ON p.usr = u.id AND p.dom = 'USR'
               WHERE u.fprf = 0 ORDER BY u.code""").fetchall()
    finally:
        conn.close()
    admins = [r for r in rows if (r["usr_lvl"] or 0) >= TOP]
    if not admins:
        print("  No full administrator found. Use reset-admin to make one.")
        return
    print(f"  Full administrators on {DB_PATH}:")
    for r in admins:
        print(f"    {r['code']:<12} {r['name'] or ''}" + ("" if r["fact"] else "  (inactive)"))


def main():
    p = argparse.ArgumentParser(description="Local admin for Freyja (no network).")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, help_ in (("reset-admin", "reset a user's password and make them a full admin"),
                        ("support-user", "create a named support account (full admin)")):
        s = sub.add_parser(name, help=help_)
        s.add_argument("code", help="the user code")
        s.add_argument("--password", help="set this password (otherwise you are asked)")
        s.add_argument("--generate", action="store_true", help="make a strong password and print it once")
    sub.add_parser("list-admins", help="show who has full Users access")
    args = p.parse_args()
    if args.cmd == "reset-admin":
        _set_user(args, "Administrator")
    elif args.cmd == "support-user":
        _set_user(args, "Support")
    elif args.cmd == "list-admins":
        list_admins()


if __name__ == "__main__":
    main()
