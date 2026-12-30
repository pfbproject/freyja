"""Freyja — the app: guard, routers, startup upgrade, static files.
The endpoints live in their own modules (one per area of the software)."""
import asyncio
import os
from typing import List, Optional

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import auth  # the guard has to exist before the app is created
import upgrade
from core import APP_VERSION, BACKUP_HOURS, DB_PATH, FRONTEND_DIR, backup_db, get_conn

# guard runs before every route: it signs the caller in and refuses anything
# their permissions do not cover. A route nobody listed is refused too.
app = FastAPI(title="Freyja", version=APP_VERSION,
              dependencies=[Depends(auth.guard)])

# The app serves its own frontend, so it is same-origin and needs no CORS.
# Allow other origins only when SM_ORIGINS is set (comma-separated, e.g. a
# webshop or a separate front end): never a wildcard in the code.
_origins = [o.strip() for o in os.environ.get("SM_ORIGINS", "").split(",") if o.strip()]
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )


# Backup first, so the copy is the database exactly as it was before any upgrade.
_startup_copy = backup_db("startup")
upgrade.run()

import backups  # noqa: E402  (needs the upgraded cfg table to read the second folder)
backups.copy_to_second(_startup_copy)


@app.on_event("startup")
async def _periodic_backup():

    async def loop():
        while True:
            await asyncio.sleep(BACKUP_HOURS * 3600)
            await asyncio.to_thread(backups.backup_both, "auto")

    asyncio.create_task(loop())


@app.on_event("startup")
async def _finance_night_run():
    # the night export (Parameters > Finance > Settings): checked every minute; if the server was off
    # at that time, it runs as soon as it is back the same day (batches go up to yesterday either way)

    async def loop():
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(finance.auto_tick)
            except Exception:
                pass
            try:                                   # the ERPNext connector: every N minutes when switched on
                await asyncio.to_thread(erpnext.tick)
            except Exception:
                pass
            try:                                   # the website's requests: every N minutes when switched on
                await asyncio.to_thread(website.tick)
            except Exception:
                pass

    asyncio.create_task(loop())


import billing  # noqa: E402
import changelog  # noqa: E402
import reports  # noqa: E402
import importer  # noqa: E402
import picking  # noqa: E402
import replacements  # noqa: E402
import codebook  # noqa: E402
import counts  # noqa: E402
import ddmrp  # noqa: E402
import credit  # noqa: E402
import dashboard  # noqa: E402
import files  # noqa: E402
import invoicing  # noqa: E402
import parts  # noqa: E402
import pricing  # noqa: E402
import printing  # noqa: E402
import purchasing  # noqa: E402
import reorder  # noqa: E402
import sales  # noqa: E402
import settings  # noqa: E402
import stock_moves  # noqa: E402
import thirdparties  # noqa: E402
import manufacturing  # noqa: E402
import mo  # noqa: E402
import capacity  # noqa: E402
import mrp  # noqa: E402
import sop  # noqa: E402
import tracking  # noqa: E402
import lists  # noqa: E402
import projects  # noqa: E402
import rental  # noqa: E402
import departments  # noqa: E402
import finance  # noqa: E402
import erpnext  # noqa: E402
import merge  # noqa: E402
import alternatives  # noqa: E402
import lostsales  # noqa: E402
import emergency  # noqa: E402
import pricefile  # noqa: E402
import firstrun  # noqa: E402
import barcodes  # noqa: E402
import mail  # noqa: E402
import partopts  # noqa: E402
import partspecs  # noqa: E402
import swaps  # noqa: E402
import bikes  # noqa: E402
import workshop  # noqa: E402
import website  # noqa: E402

for _module in (purchasing, stock_moves, invoicing, sales, auth, pricing, printing, billing, counts):
    _module.init(get_conn)
for _module in (purchasing, stock_moves, invoicing, sales, auth, pricing, printing, billing,
                codebook, parts, reorder, settings, thirdparties, credit, dashboard, counts, changelog, reports, importer, picking, replacements,
                files, ddmrp, manufacturing, mo, capacity, mrp, sop, tracking, lists, projects, rental, departments, finance, erpnext, merge,
                alternatives, lostsales, emergency, pricefile, backups, firstrun, barcodes, mail, partopts, partspecs, swaps, bikes, workshop, website):
    app.include_router(_module.router)

@app.middleware("http")
async def _store_issued_documents(request, call_next):
    """Documents issued during a request (PO sent, order confirmed, delivery,
    invoice…) get their PDF stored once it has succeeded — in the background."""
    response = await call_next(request)
    if response.status_code < 400 and not os.environ.get("SM_NO_AUTO_PDF"):
        for kind, doc_id, usr in getattr(request.state, "issue", None) or []:
            files.issued(kind, doc_id, usr)
    return response


_missing = auth.check_routes(app)
if _missing:
    raise RuntimeError("These routes have no permission set, refusing to start:\n  "
                       + "\n  ".join(_missing))


# Serve the frontend as static files, with index.html at the root.
# no-cache = the browser re-checks every file (cheap: unchanged files answer
# "not modified"), so after an update nobody runs an old screen.
class _RevalidatedStatic(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/static", _RevalidatedStatic(directory=FRONTEND_DIR), name="static")


# "Install as an app": Edge and Chrome offer to install Freyja as a program with
# its own window and icon when the page has a manifest and a service worker.
# The worker caches nothing (an ERP must always show live data): it only exists
# so the browser offers the install.
MANIFEST = {
    "name": "Freyja", "short_name": "Freyja", "description": "Freyja — a light, hands-on ERP",
    "start_url": "/", "scope": "/", "display": "standalone",
    "background_color": "#ffffff", "theme_color": "#2f5d50",
    "icons": [
        {"src": "/static/design/freyja-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/design/freyja-512.png", "sizes": "512x512", "type": "image/png"},
        {"src": "/static/design/freyja-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
}
SERVICE_WORKER = """// Freyja: no offline cache on purpose, every screen shows live data.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
"""


@app.get("/manifest.webmanifest")
def manifest():
    from fastapi.responses import JSONResponse
    return JSONResponse(MANIFEST, media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    from fastapi.responses import Response
    return Response(SERVICE_WORKER, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/")
def index():
    # no-store: the browser always fetches the current screens after an
    # update, instead of showing an old cached copy.
    return FileResponse(FRONTEND_DIR / "index.html", headers={"Cache-Control": "no-store"})
