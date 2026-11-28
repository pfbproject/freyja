"""Freyja — sending documents by e-mail (SMTP).

Until 1.0 Freyja only prepared .eml drafts for the mail program. Now it can send
them itself through any mail provider's SMTP server: Gmail, Outlook /
Microsoft 365, OVH, IONOS, the company's own server…

Settings (Parameters > Email > Sending), kept in cfg:
  mail.host, mail.port, mail.sec (starttls | ssl | none), mail.user,
  mail.pwd (encrypted, see below), mail.from, mail.fname, mail.bcc (1 = a copy
  to the sender address, so the sent document is in their own mailbox too).

The password is encrypted (Fernet) with a key kept in <data>/secret.key, a file
the database never contains: a copied or exported database does not give the
mail password away. It is never sent back to the screens.

Every e-mail sent is logged (mls): document, recipients, subject, who, when,
and the error if the server refused it.
"""
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import audit
import auth
import core
import files

router = APIRouter()
KEYS = ("host", "port", "sec", "user", "from", "fname", "bcc")
TIMEOUT = 30


# ─── The password, encrypted ───

def _fernet():
    from cryptography.fernet import Fernet
    kf = Path(core.DB_PATH).resolve().parent / "secret.key"
    if not kf.exists():
        kf.write_bytes(Fernet.generate_key())
        try:
            kf.chmod(0o600)
        except OSError:
            pass
    return Fernet(kf.read_bytes().strip())


def _enc(pwd: str) -> str:
    return _fernet().encrypt(pwd.encode("utf-8")).decode("ascii")


def _dec(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except Exception:
        raise HTTPException(400, "The saved mail password cannot be read (the key file changed) — type it again "
                                 "in Parameters > Email > Sending")


# ─── Settings ───

def _cfg(conn):
    rows = conn.execute("SELECT key, val FROM cfg WHERE key LIKE 'mail.%'").fetchall()
    return {r["key"][5:]: r["val"] for r in rows}


def settings_of(conn):
    c = _cfg(conn)
    return {
        "host": c.get("host") or "", "port": int(c.get("port") or 587), "sec": c.get("sec") or "starttls",
        "user": c.get("user") or "", "from": c.get("from") or "", "fname": c.get("fname") or "",
        "bcc": c.get("bcc") == "1", "has_pwd": bool(c.get("pwd")),
        "ready": bool(c.get("host") and c.get("from")),
    }


@router.get("/api/mail/settings")
def get_settings():
    conn = core.get_conn()
    try:
        return settings_of(conn)
    finally:
        conn.close()


class MailSettingsIn(BaseModel):
    host: str = ""
    port: int = 587
    sec: str = "starttls"
    user: str = ""
    password: Optional[str] = None     # None = keep the saved one, "" = remove it
    sender: str = ""
    fname: str = ""
    bcc: bool = False


@router.put("/api/mail/settings")
def put_settings(body: MailSettingsIn):
    if body.sec not in ("starttls", "ssl", "none"):
        raise HTTPException(400, "Security: STARTTLS, SSL/TLS or none")
    if body.host and "@" not in (body.sender or ""):
        raise HTTPException(400, "Give the sender address (the From: of the e-mails)")
    vals = {"host": body.host.strip(), "port": str(int(body.port or 587)), "sec": body.sec,
            "user": body.user.strip(), "from": body.sender.strip(), "fname": body.fname.strip(),
            "bcc": "1" if body.bcc else "0"}
    conn = core.get_conn()
    try:
        trk = audit.track(conn, "cfg", key=["key"]).start()
        for k, v in vals.items():
            conn.execute("INSERT INTO cfg (key, val) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                         (f"mail.{k}", v))
        if body.password is not None:
            conn.execute("INSERT INTO cfg (key, val) VALUES ('mail.pwd', ?) "
                         "ON CONFLICT(key) DO UPDATE SET val = excluded.val",
                         (_enc(body.password) if body.password else "",))
        trk.done()
        conn.commit()
        return settings_of(conn)
    finally:
        conn.close()


# ─── Sending ───

def _send(conn, msg: EmailMessage, rcpts: List[str]):
    c = _cfg(conn)
    host, port, sec = c.get("host"), int(c.get("port") or 587), c.get("sec") or "starttls"
    if not host or not c.get("from"):
        raise HTTPException(409, "Sending is not set up yet: Parameters > Email > Sending")
    pwd = _dec(c["pwd"]) if c.get("pwd") else None
    ctx = ssl.create_default_context()
    try:
        if sec == "ssl":
            server = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=ctx)
        else:
            server = smtplib.SMTP(host, port, timeout=TIMEOUT)
        with server:
            server.ehlo()
            if sec == "starttls":
                server.starttls(context=ctx)
                server.ehlo()
            if c.get("user") and pwd:
                server.login(c["user"], pwd)
            server.send_message(msg, to_addrs=rcpts)
    except smtplib.SMTPAuthenticationError:
        raise HTTPException(502, "The mail server refused the user name or password. With Gmail or Microsoft 365, "
                                 "use an app password (see the user guide).")
    except smtplib.SMTPRecipientsRefused as e:
        raise HTTPException(502, f"The mail server refused the recipient(s): {', '.join(e.recipients)}")
    except (smtplib.SMTPException, OSError) as e:
        raise HTTPException(502, f"Sending failed: {type(e).__name__}: {e}")


def _from(conn):
    c = _cfg(conn)
    return formataddr((c.get("fname") or "", c.get("from"))), c.get("from"), c.get("bcc") == "1"


def _split(v: str) -> List[str]:
    out = [x.strip() for x in (v or "").replace(";", ",").split(",") if x.strip()]
    for a in out:
        if "@" not in a or " " in a.split("<")[-1].strip(">"):
            raise HTTPException(400, f"Not an e-mail address: {a}")
    return out


def _log(conn, att, num, dtyp, to, subject, usr, err=None):
    conn.execute("INSERT INTO mls (att, num, dtyp, rcpt, subj, usr, err) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (att, num, dtyp, to, subject, usr, err))
    conn.commit()


class TestIn(BaseModel):
    to: str


@router.post("/api/mail/test")
def test_mail(body: TestIn, request: Request):
    conn = core.get_conn()
    try:
        rc = _split(body.to)
        if not rc:
            raise HTTPException(400, "Give an address to send the test to")
        sender, _, _ = _from(conn) if _cfg(conn).get("from") else ("", "", False)
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = sender, ", ".join(rc), "Freyja — test e-mail"
        msg["Message-ID"] = make_msgid(domain="freyja.local")
        msg.set_content("This is a test from Freyja. If you can read it, sending documents by e-mail works. 🐾")
        _send(conn, msg, rc)
        return {"ok": True}
    finally:
        conn.close()


@router.get("/api/mail/doc/{att_id}")
def prepare(att_id: int, request: Request):
    """The e-mail as it would be sent, for the Send window (the user can change it)."""
    conn = core.get_conn()
    try:
        m = files.compose(conn, att_id, request)
        s = settings_of(conn)
        last = conn.execute("SELECT dsnt, rcpt, err FROM mls WHERE att = ? ORDER BY id DESC LIMIT 1",
                            (att_id,)).fetchone()
        to = list(dict.fromkeys(t["mail"].strip() for t in m["to"] if t.get("mail")))   # each address once
        return {"to": ", ".join(to), "subject": m["subject"],
                "body": m["body"], "file": m["att"]["name"], "num": m["att"]["num"],
                "ready": s["ready"], "sender": s["from"], "bcc": s["bcc"],
                "last": dict(last) if last else None}
    finally:
        conn.close()


class SendIn(BaseModel):
    to: str
    cc: str = ""
    subject: str
    body: str


@router.post("/api/mail/doc/{att_id}/send")
def send_document(att_id: int, body: SendIn, request: Request):
    conn = core.get_conn()
    u = auth.user_of(request)
    usr = (u["code"] if isinstance(u, dict) else getattr(u, "code", None)) if u else None
    try:
        m = files.compose(conn, att_id, request)
        a = m["att"]
        to, cc = _split(body.to), _split(body.cc)
        if not to:
            raise HTTPException(400, "Who is it for? Give at least one address")
        if not body.subject.strip():
            raise HTTPException(400, "The subject is empty")
        sender, sender_addr, bcc_self = _from(conn) if _cfg(conn).get("from") else ("", "", False)
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = ", ".join(to)
        if cc:
            msg["Cc"] = ", ".join(cc)
        msg["Subject"] = body.subject.strip()
        msg["Date"] = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
        msg["Message-ID"] = make_msgid(domain=(sender_addr.split("@")[-1] if sender_addr else "freyja.local"))
        msg.set_content(body.body)
        mt, _, st = (a["mime"] or "application/octet-stream").partition("/")
        msg.add_attachment(m["file"].read_bytes(), maintype=mt, subtype=st or "octet-stream", filename=a["name"])
        rcpts = to + cc + ([sender_addr] if bcc_self and sender_addr else [])
        try:
            _send(conn, msg, rcpts)
        except HTTPException as e:
            _log(conn, att_id, a["num"], a["dtyp"], ", ".join(to + cc), body.subject, usr, str(e.detail))
            raise
        _log(conn, att_id, a["num"], a["dtyp"], ", ".join(to + cc), body.subject, usr)
        return {"ok": True, "to": to + cc}
    finally:
        conn.close()


@router.get("/api/mail/log")
def mail_log(num: Optional[str] = None, limit: int = 200):
    conn = core.get_conn()
    try:
        sql, args = "SELECT dsnt, num, dtyp, rcpt, subj, usr, err FROM mls", []
        if num:
            sql += " WHERE num = ?"
            args.append(num)
        return [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", args + [max(1, min(limit, 1000))])]
    finally:
        conn.close()
