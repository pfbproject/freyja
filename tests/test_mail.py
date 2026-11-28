"""Sending documents by e-mail over SMTP (a real little SMTP server in the test)."""
import email
import socket

import pytest
from test_flows import so_with


@pytest.fixture
def smtp_server():
    from aiosmtpd.controller import Controller

    class Box:
        def __init__(self):
            self.got = []

        async def handle_DATA(self, server, session, envelope):
            self.got.append((envelope.rcpt_tos, envelope.content))
            return "250 OK"

    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    box = Box()
    c = Controller(box, hostname="127.0.0.1", port=port)
    c.start()
    yield port, box
    c.stop()


def test_settings_keep_the_password_secret(api, smtp_server):
    port, _ = smtp_server
    st = api.put("/mail/settings", {"host": "127.0.0.1", "port": port, "sec": "none", "user": "",
                                    "password": "s3cret!", "sender": "shop@freyja.test", "fname": "Shop", "bcc": True})
    assert st["ready"] and st["has_pwd"] and "password" not in st and "pwd" not in st
    import core
    conn = core.get_conn()
    raw = conn.execute("SELECT val FROM cfg WHERE key = 'mail.pwd'").fetchone()["val"]
    conn.close()
    assert "s3cret" not in raw                                     # encrypted in the database
    st = api.put("/mail/settings", {"host": "127.0.0.1", "port": port, "sec": "none", "sender": "shop@freyja.test"})
    assert st["has_pwd"]                                           # None = kept
    assert "sender address" in api.fails("PUT", "/mail/settings", {"host": "x", "sender": "nope"})


def test_send_test_and_a_document(api, smtp_server):
    port, box = smtp_server
    api.put("/mail/settings", {"host": "", "sender": ""})
    assert "not set up" in api.fails("POST", "/mail/test", {"to": "me@x.test"})
    api.put("/mail/settings", {"host": "127.0.0.1", "port": port, "sec": "none", "sender": "shop@freyja.test",
                               "fname": "Shop", "bcc": True})
    api.post("/mail/test", {"to": "me@x.test"})
    assert box.got[-1][0] == ["me@x.test"]
    so = so_with(api, "CUS", [{"sku": "P100", "qty": 1}])
    api.post("/files/pdf", {"kind": "SO", "id": so["id"]})
    att = api.get(f"/files/SAL/{so['num']}")[0]["id"]
    api.post("/third-parties/CUS/contacts", {"name": "Ann Buyer", "mail": "ann@cus.test", "docs": "SO", "fdef": 0})
    m = api.get(f"/mail/doc/{att}")
    assert m["to"] == "ann@cus.test" and m["ready"] and so["num"] in m["subject"]
    api.post(f"/mail/doc/{att}/send", {"to": m["to"], "cc": "boss@cus.test", "subject": m["subject"], "body": m["body"]})
    rcpt, raw = box.got[-1]
    assert set(rcpt) == {"ann@cus.test", "boss@cus.test", "shop@freyja.test"}      # bcc to the sender
    msg = email.message_from_bytes(raw)
    assert msg["From"] == "Shop <shop@freyja.test>" and "shop@freyja.test" not in (msg["To"] + (msg["Cc"] or ""))
    assert any(p.get_content_type() == "application/pdf" for p in msg.walk())
    log = api.get(f"/mail/log?num={so['num']}")
    assert log[0]["rcpt"] == "ann@cus.test, boss@cus.test" and not log[0]["err"]
    assert "Not an e-mail address" in api.fails("POST", f"/mail/doc/{att}/send",
                                                {"to": "ann", "subject": "x", "body": "y"})
