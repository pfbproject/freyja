"""A small website for this computer only, to try the connection without any hosting.

    py website/site_server.py            then open http://localhost:8090

It shows the page in website/demo and answers /freyja/freyja-mailbox.php the way
the PHP file does on a real website. What it keeps (catalogue, pictures, waiting
requests) is in data/website-demo. It never listens to the network."""
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

HERE = Path(__file__).resolve().parent
PAGE = HERE / "demo"
KEEP = Path(os.environ.get("FREYJA_SITE_DATA") or HERE.parent / "data" / "website-demo")
PORT = int(os.environ.get("FREYJA_SITE_PORT") or 8090)
CODE = re.compile(r"^[A-Z0-9_.]{1,12}$")


def text(v, n):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v).strip()[:n] if isinstance(v, str) else ""


class Site(BaseHTTPRequestHandler):
    def out(self, code, data, kind="application/json; charset=utf-8"):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print("  website:", fmt % args)

    def file(self, root, rel):
        root = root.resolve()
        p = (root / rel).resolve()
        if not p.is_relative_to(root) or not p.is_file():
            return self.out(404, b"Not found", "text/plain")
        kind = {".js": "text/javascript; charset=utf-8", ".html": "text/html; charset=utf-8", ".webp": "image/webp"}.get(
            p.suffix, mimetypes.guess_type(p.name)[0] or "application/octet-stream")
        self.out(200, p.read_bytes(), kind)

    def do_GET(self):
        u = urlsplit(self.path)
        path = unquote(u.path)
        if path == "/freyja/freyja-mailbox.php":
            return self.mailbox(parse_qs(u.query), b"")
        if path == "/freyja/freyja-catalogue.js" or re.match(r"^/freyja/pics/[0-9a-f]{20}\.(png|webp|jpg)$", path):
            return self.file(KEEP, path[len("/freyja/"):])
        self.file(PAGE, path.lstrip("/") or "index.html")

    def do_POST(self):
        u = urlsplit(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        if u.path != "/freyja/freyja-mailbox.php" or n > 4 * 1024 * 1024:
            return self.out(404, {"error": "unknown"})
        self.mailbox(parse_qs(u.query), self.rfile.read(n))

    def mailbox(self, q, body):
        do, post, box = (q.get("do") or [""])[0], self.command == "POST", KEEP / "requests"
        box.mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(body) if body and do != "pic" else {}
        except ValueError:
            return self.out(400, {"error": "not understood"})
        if do == "send" and post:
            if not isinstance(data, dict) or len(body) > 8192:
                return self.out(400, {"error": "not understood"})
            if data.get("website"):
                return self.out(200, {"ok": True})
            name, mail, model = text(data.get("name"), 120), text(data.get("email"), 200), text(data.get("model"), 40)
            if not name or not model or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", mail):
                return self.out(400, {"error": "name and email are needed"})
            ch = data.get("choices") if isinstance(data.get("choices"), dict) else {}
            now, price = datetime.now(timezone.utc), data.get("price_shown")
            rid = f"{now:%Y%m%d%H%M%S}-{secrets.token_hex(8)}"
            (box / f"r-{rid}.json").write_text(json.dumps({
                "id": rid, "at": f"{now:%Y-%m-%d %H:%M:%S}", "model": model,
                "choices": {k: v for k, v in list(ch.items())[:60] if CODE.match(k) and isinstance(v, str) and CODE.match(v)},
                "price": price if isinstance(price, (int, float)) else None, "cur": text(data.get("cur"), 3),
                "name": name, "email": mail, "note": text(data.get("note"), 2000)}, ensure_ascii=False), encoding="utf-8")
            return self.out(200, {"ok": True})
        kf = KEEP / "key.sha256"
        if not kf.exists() or not hmac.compare_digest(kf.read_text().strip(),
                                                      hashlib.sha256((self.headers.get("X-Freyja-Key") or "").encode()).hexdigest()):
            return self.out(403, {"error": "key"})
        if do == "ping":
            return self.out(200, {"ok": True, "mailbox": 1, "writable": True})
        if do == "pics":
            return self.out(200, {"pics": [p.name for p in (KEEP / "pics").glob("*")]})
        if do == "pic" and post:
            n = (q.get("name") or [""])[0]
            if not re.match(r"^[0-9a-f]{20}\.(png|webp|jpg)$", n):
                return self.out(400, {"error": "name"})
            (KEEP / "pics").mkdir(exist_ok=True)
            (KEEP / "pics" / n).write_bytes(body)
            return self.out(200, {"ok": True})
        if do == "catalogue" and post:
            js = json.dumps(data, ensure_ascii=False).replace("<", "\\u003C").replace(">", "\\u003E")
            (KEEP / "freyja-catalogue.js").write_text(f"window.FREYJA_CATALOGUE = {js};\n", encoding="utf-8")
            return self.out(200, {"ok": True})
        if do == "list":
            return self.out(200, {"requests": [json.loads(p.read_text(encoding="utf-8")) for p in sorted(box.glob("r-*.json"))[:200]]})
        if do == "done" and post:
            for i in data.get("ids") or []:
                if isinstance(i, str) and re.match(r"^\d{14}-[0-9a-f]{16}$", i):
                    (box / f"r-{i}.json").unlink(missing_ok=True)
            return self.out(200, {"ok": True})
        self.out(404, {"error": "unknown"})


if __name__ == "__main__":
    KEEP.mkdir(parents=True, exist_ok=True)
    print(f"  The website: http://localhost:{PORT}   (Ctrl+C stops it)")
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Site).serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)
