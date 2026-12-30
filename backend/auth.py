"""Freyja — users, profiles, permissions and sessions.

One table (usr) holds people and profiles, told apart by fprf:
  a profile is a permission template (Master, Managing, User, or any the client
  invents); a person follows one profile and can have their own exceptions.

Permissions are domain + level, both code lists in cod, so they can be renamed
without touching code:
  0 none · 1 read · 2 create and edit · 3 approve and override · 9 admin
A person's level for a domain = their own if set, else their profile's, else 0.
Every API route is mapped to (domain, level) in ROUTE_PERMS below; a route with
no entry is refused, so a new endpoint is closed until it is listed.

Passwords are hashed with PBKDF2-SHA256 (Python standard library, no extra
package to install), a fresh salt each time. They cannot be read back: a
forgotten password is reset, never recovered.

Sessions live in ses: the browser sends its token in the X-Token header. The
table doubles as the login log; rows older than SESSION_KEEP_DAYS are purged at
startup.
"""
import hashlib
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

import audit

router = APIRouter()
_get_conn = None

SESSION_HOURS = 12        # idle time before a session expires
SESSION_KEEP_DAYS = 30    # how long the login log is kept
PBKDF2_ROUNDS = 600_000

LEVELS = {0: "None", 1: "Read", 2: "Create and edit", 3: "Approve and override", 9: "Administrator"}
DOMAINS = [
    ("PAR", "Parts and stock", "Look up parts, see stock and part details", 1),
    ("PSU", "Part suppliers", "Supplier references, prices, packaging", 2),
    ("RES", "Reorder rules", "The restocking rule of a part at a location", 3),
    ("REO", "Reordering", "Run the reorder and turn it into draft orders", 4),
    ("PO", "Purchase orders", "Orders to suppliers (level 3 = send below the minimum)", 5),
    ("RCV", "Receipts and returns", "Receive and return goods (level 3 = cancel a line)", 6),
    ("MOV", "Stock movements", "Adjustments and transfers", 7),
    ("INV", "Invoices", "Supplier, credit and cost invoices (level 3 = delete)", 8),
    ("TRD", "Third parties", "Companies, suppliers, customers and their locations (level 3 = delete)", 9),
    ("SAL", "Sales", "Quotations and sales orders (level 3 = cancel)", 8),
    ("DEL", "Deliveries", "Deliver goods and take customer returns", 9),
    ("USR", "Users", "Users, profiles and permissions", 10),
    ("SET", "Settings", "Codebook and general settings", 11),
    ("CNT", "Stock counts", "Legal and quick counts (level 2 = create and enter; posting level set in "
     "Parameters > General; level 9 = fill every line for testing)", 12),
    ("LOG", "Change log", "Who changed what: Parameters > Admin and the History tabs (level 1 = read, "
     "level 3 = set how long the log is kept)", 13),
    ("RPT", "Reports", "Run reports (1), create and edit your own (2), edit or delete anyone's (3); each report "
     "also needs the permission of the data it reads", 14),
    ("MFG", "Manufacturing", "Bills of materials, routings and manufacturing orders (level 3 = release and "
     "make obsolete)", 15),
    ("SOP", "S&OP", "Sales and operations planning: demand and supply plans, scenarios, decisions (level 3 = choose "
     "the official plan)", 16),
    ("FIN", "Finance", "Accounts, posting rules, journal and exports to the accounting (level 2 = post and export, "
     "3 = close a period, 9 = the chart and rules)", 17),
]

# Every route the API serves, with what it takes to call it.
# "*" = any signed-in user. Anything not listed is refused (see check_route).
ROUTE_PERMS = {
    # reference data every screen needs
    ("GET", "/api/codes/{dom}"): ("*", 0),
    ("GET", "/api/abc-levels"): ("*", 0),
    ("GET", "/api/locations"): ("*", 0),
    ("GET", "/api/locations-tree"): ("*", 0),
    ("GET", "/api/exchange-rate"): ("*", 0),
    ("GET", "/api/currencies"): ("*", 0),
    ("PUT", "/api/currencies"): ("SET", 2),
    # change log (Parameters > Admin, History tabs)
    ("GET", "/api/log"): ("LOG", 1),
    ("GET", "/api/log/tables"): ("LOG", 1),
    ("GET", "/api/log/settings"): ("LOG", 1),
    ("PUT", "/api/log/settings"): ("LOG", 3),
    # imports (each kind checks its own area at level 2)
    ("GET", "/api/import/kinds"): ("*", 0),
    ("GET", "/api/import/{code}/template"): ("*", 0),
    ("POST", "/api/import/{code}/check"): ("*", 0),
    ("POST", "/api/import/{code}/run"): ("*", 0),
    ("POST", "/api/import/{code}/errors"): ("*", 0),
    # reports (each source also checks its own area)
    ("GET", "/api/reports/sources"): ("RPT", 1),
    ("GET", "/api/reports"): ("RPT", 1),
    ("POST", "/api/reports"): ("RPT", 2),
    ("PATCH", "/api/reports/{rid}"): ("RPT", 2),
    ("DELETE", "/api/reports/{rid}"): ("RPT", 2),
    ("POST", "/api/reports/{rid}/copy"): ("RPT", 2),
    ("POST", "/api/reports/run"): ("RPT", 1),
    ("POST", "/api/reports/xlsx"): ("RPT", 1),
    # parts and stock
    ("GET", "/api/parts/search"): ("PAR", 1),
    ("GET", "/api/parts/{sku}"): ("PAR", 1),
    ("POST", "/api/parts"): ("PAR", 2),
    ("PATCH", "/api/parts/{sku}"): ("PAR", 2),
    ("DELETE", "/api/parts/{sku}"): ("PAR", 3),
    ("GET", "/api/stock/{sku}"): ("PAR", 1),
    ("GET", "/api/parts/{sku}/supplier"): ("PAR", 1),
    # codebook
    ("GET", "/api/code-domains"): ("*", 0),
    ("GET", "/api/units"): ("*", 0),
    ("POST", "/api/codes"): ("SET", 2),
    ("PATCH", "/api/codes/{dom}/{code}"): ("SET", 2),
    ("DELETE", "/api/codes/{dom}/{code}"): ("SET", 3),
    # brand suppliers
    ("GET", "/api/third-parties/{code}/brands"): ("PSU", 1),
    ("POST", "/api/third-parties/{code}/brands"): ("PSU", 2),
    ("GET", "/api/brands/{brd}/suppliers"): ("PSU", 1),
    ("PATCH", "/api/third-parties/{code}/brands/{brd}"): ("PSU", 2),
    ("DELETE", "/api/third-parties/{code}/brands/{brd}"): ("PSU", 2),
    # part suppliers
    ("GET", "/api/parts/{sku}/prices"): ("PSU", 1),
    ("GET", "/api/parts/{sku}/suppliers"): ("PSU", 1),
    ("POST", "/api/parts/{sku}/suppliers"): ("PSU", 2),
    ("PATCH", "/api/parts/{sku}/suppliers/{code}"): ("PSU", 2),
    ("DELETE", "/api/parts/{sku}/suppliers/{code}"): ("PSU", 3),
    ("GET", "/api/suppliers/{code}/coefficient"): ("PSU", 1),
    # reorder rules and the reorder itself
    ("GET", "/api/parts/{sku}/rules"): ("RES", 1),
    ("PUT", "/api/parts/{sku}/rules/{loc_id}"): ("RES", 2),
    ("DELETE", "/api/parts/{sku}/rules/{loc_id}"): ("RES", 2),
    ("GET", "/api/reorder"): ("REO", 1),
    ("GET", "/api/ddmrp/buffers"): ("REO", 1),
    ("GET", "/api/ddmrp/setup"): ("REO", 1),
    ("PUT", "/api/ddmrp/setup"): ("SET", 2),
    ("GET", "/api/ddmrp/alerts"): ("REO", 1),
    # manufacturing: bills of materials
    ("GET", "/api/boms"): ("MFG", 1),
    ("POST", "/api/boms"): ("MFG", 2),
    ("GET", "/api/boms/explode"): ("MFG", 1),
    ("GET", "/api/boms/{bom_id}"): ("MFG", 1),
    ("PATCH", "/api/boms/{bom_id}"): ("MFG", 2),
    ("DELETE", "/api/boms/{bom_id}"): ("MFG", 2),
    ("PUT", "/api/boms/{bom_id}/lines"): ("MFG", 2),
    ("POST", "/api/boms/{bom_id}/copy"): ("MFG", 2),
    ("POST", "/api/boms/{bom_id}/action"): ("MFG", 3),
    ("GET", "/api/parts/{sku}/where-used"): ("MFG", 1),
    # manufacturing: cost centres, labour, calendar, capacity, routings
    ("GET", "/api/mfg/resources"): ("MFG", 1),
    ("PUT", "/api/mfg/cost-centres"): ("MFG", 3),
    ("PUT", "/api/mfg/labour"): ("MFG", 3),
    ("PUT", "/api/mfg/calendar"): ("MFG", 2),
    ("GET", "/api/mfg/capacity"): ("MFG", 1),
    ("GET", "/api/routings"): ("MFG", 1),
    ("POST", "/api/routings"): ("MFG", 2),
    ("GET", "/api/routings/cost"): ("MFG", 1),
    ("GET", "/api/routings/{rtg_id}"): ("MFG", 1),
    ("PATCH", "/api/routings/{rtg_id}"): ("MFG", 2),
    ("DELETE", "/api/routings/{rtg_id}"): ("MFG", 2),
    ("PUT", "/api/routings/{rtg_id}/ops"): ("MFG", 2),
    ("POST", "/api/routings/{rtg_id}/copy"): ("MFG", 2),
    ("POST", "/api/routings/{rtg_id}/action"): ("MFG", 3),
    ("GET", "/api/mo"): ("MFG", 1),
    ("POST", "/api/mo"): ("MFG", 2),
    ("GET", "/api/mo/{mo_id}"): ("MFG", 1),
    ("PATCH", "/api/mo/{mo_id}"): ("MFG", 2),
    ("POST", "/api/mo/{mo_id}/action"): ("MFG", 2),
    ("POST", "/api/mo/{mo_id}/issue"): ("MFG", 2),
    ("POST", "/api/mo/{mo_id}/picking"): ("DEL", 2),
    ("POST", "/api/mo/{mo_id}/subcontract"): ("PO", 2),     # the storeman makes the list
    ("GET", "/api/mo/to-pick"): ("DEL", 1),
    ("GET", "/api/mo/costs"): ("MFG", 1),
    ("POST", "/api/mo/from-reorder"): ("MFG", 2),
    ("GET", "/api/mfg/load"): ("MFG", 1),
    ("GET", "/api/mrp"): ("MFG", 1),
    ("GET", "/api/parts/{sku}/lots"): ("PAR", 1),
    ("GET", "/api/trace"): ("PAR", 1),
    ("GET", "/api/trace/search"): ("PAR", 1),
    ("GET", "/api/sop/families"): ("SOP", 1),
    ("GET", "/api/sop/review"): ("SOP", 1),
    ("GET", "/api/sop/rccp"): ("SOP", 1),
    ("GET", "/api/sop/compare"): ("SOP", 1),
    ("PUT", "/api/sop/plan"): ("SOP", 2),
    ("GET", "/api/sop/scenarios"): ("SOP", 1),
    ("POST", "/api/sop/scenarios"): ("SOP", 2),
    ("PATCH", "/api/sop/scenarios/{sid}"): ("SOP", 2),
    ("DELETE", "/api/sop/scenarios/{sid}"): ("SOP", 2),
    ("GET", "/api/sop/decisions"): ("SOP", 1),
    ("POST", "/api/sop/decisions"): ("SOP", 2),
    ("PATCH", "/api/sop/decisions/{did}"): ("SOP", 2),
    ("POST", "/api/mo/{mo_id}/report"): ("MFG", 2),
    ("POST", "/api/mo/{mo_id}/report/{mcf_id}/cancel"): ("MFG", 2),
    ("GET", "/api/ddmrp/history"): ("REO", 1),
    ("GET", "/api/ddmrp/recalc"): ("REO", 1),
    ("POST", "/api/ddmrp/recalc"): ("SET", 2),
    ("POST", "/api/ddmrp/recalc/validate"): ("SET", 2),
    ("POST", "/api/ddmrp/recalc/discard"): ("SET", 2),
    # purchase orders
    ("GET", "/api/purchase-orders"): ("PO", 1),
    ("GET", "/api/purchase-orders/{po_id}"): ("PO", 1),
    ("GET", "/api/parts/{sku}/po-lines"): ("PO", 1),
    ("GET", "/api/parts/{sku}/so-lines"): ("*", 0),
    ("GET", "/print/po/{po_id}"): ("PO", 1),
    ("GET", "/print/sale/{doc_id}"): ("SAL", 1),
    ("GET", "/print/move/{mvh_id}"): ("DEL", 1),
    ("GET", "/print/picking/{pkh_id}"): ("DEL", 1),
    # part replacements
    ("GET", "/api/parts/{sku}/replacements"): ("PAR", 1),
    ("POST", "/api/parts/{sku}/replacements"): ("PAR", 2),
    ("POST", "/api/parts/{sku}/replacements/undo"): ("PAR", 2),
    # part options — 1.1
    ("GET", "/api/parts/{sku}/options"): ("PAR", 1),
    ("PUT", "/api/parts/{sku}/options"): ("PAR", 2),
    ("POST", "/api/parts/{sku}/options/copy"): ("PAR", 2),
    ("POST", "/api/parts/{sku}/configure"): ("SAL", 1),
    ("GET", "/api/models"): ("SAL", 1),
    ("GET", "/api/models/{sku}/stock"): ("SAL", 1),
    ("POST", "/api/swaps"): ("MFG", 2),
    ("GET", "/api/bikes"): ("DEL", 1),
    ("GET", "/api/bikes/passport"): ("DEL", 1),
    ("POST", "/api/bikes/passport/number"): ("DEL", 2),
    ("GET", "/api/workshop"): ("DEL", 1),
    ("GET", "/api/workshop/setup"): ("DEL", 1),
    ("GET", "/api/workshop/plan"): ("DEL", 1),
    ("GET", "/api/workshop/{job_id}"): ("DEL", 1),
    ("POST", "/api/workshop"): ("DEL", 2),
    ("PATCH", "/api/workshop/{job_id}"): ("DEL", 2),
    ("POST", "/api/workshop/{job_id}/lines"): ("DEL", 2),
    ("PATCH", "/api/workshop/{job_id}/lines/{line}"): ("DEL", 2),
    ("DELETE", "/api/workshop/{job_id}/lines/{line}"): ("DEL", 2),
    ("POST", "/api/workshop/{job_id}/action"): ("DEL", 2),
    ("POST", "/api/workshop/{job_id}/lines/{line}/claim"): ("DEL", 2),
    ("GET", "/api/claims"): ("DEL", 1),
    ("PATCH", "/api/claims/{cid}"): ("DEL", 2),
    ("GET", "/print/workshop/{job_id}"): ("DEL", 1),
    ("GET", "/print/passport"): ("DEL", 1),
    ("POST", "/api/mo/{mo_id}/swap-done"): ("MFG", 2),
    ("GET", "/print/swap/{mo_id}"): ("MFG", 1),
    ("PUT", "/api/parts/{sku}/website"): ("PAR", 2),
    # part specs — 1.1
    ("GET", "/api/parts/{sku}/specs"): ("PAR", 1),
    ("PUT", "/api/parts/{sku}/specs"): ("PAR", 2),
    # website: catalogue out, requests in — 1.1
    ("GET", "/api/website"): ("SAL", 1),
    ("PUT", "/api/website"): ("SET", 3),
    ("PUT", "/api/website/auto-quote"): ("SET", 3),
    ("POST", "/api/website/key"): ("SET", 3),
    ("GET", "/api/website/kit"): ("SET", 3),
    ("POST", "/api/website/test"): ("SET", 3),
    ("POST", "/api/website/publish"): ("SAL", 2),
    ("POST", "/api/website/collect"): ("SAL", 2),
    ("POST", "/api/website/requests/{req_id}/quote"): ("SAL", 2),
    ("POST", "/api/website/requests/{req_id}/dismiss"): ("SAL", 2),
    ("POST", "/api/website/pictures"): ("PAR", 2),
    ("GET", "/api/website/pictures/{name}"): ("PAR", 1),
    # alternatives (cross-references) — 5.2
    ("GET", "/api/parts/{sku}/alternatives"): ("PAR", 1),
    ("POST", "/api/parts/{sku}/alternatives"): ("PAR", 2),
    ("DELETE", "/api/parts/{sku}/alternatives/{other}"): ("PAR", 2),
    # lost sales — 5.2
    ("GET", "/api/lost-sales"): ("SAL", 1),
    ("GET", "/api/lost-sales/summary"): ("SAL", 1),
    ("POST", "/api/lost-sales"): ("SAL", 2),
    ("DELETE", "/api/lost-sales/{lid}"): ("SAL", 3),
    ("GET", "/api/parts/{sku}/lost-sales"): ("PAR", 1),
    # stock vs emergency purchase orders — 5.2
    ("GET", "/api/sales/{doc_id}/lines/{line}/emergency"): ("PO", 1),
    ("POST", "/api/sales/{doc_id}/lines/{line}/emergency"): ("PO", 2),
    ("POST", "/api/purchase-orders/{po_id}/type"): ("PO", 2),
    # manufacturer price files — 5.2 (PSU 2 checked inside, PAR 2 to create parts)
    ("GET", "/api/price-files/fields"): ("PSU", 1),
    ("GET", "/api/price-files/layout/{supplier}"): ("PSU", 1),
    ("POST", "/api/price-files/headers"): ("PSU", 2),
    ("POST", "/api/price-files/check"): ("PSU", 2),
    ("POST", "/api/price-files/run"): ("PSU", 2),
    ("POST", "/api/price-files/errors"): ("PSU", 2),
    # picking (warehouses that use it)
    ("GET", "/api/picking/locations"): ("DEL", 1),
    ("PUT", "/api/picking/locations"): ("SET", 2),
    ("GET", "/api/picking/to-pick"): ("DEL", 1),
    ("GET", "/api/picking"): ("DEL", 1),
    ("GET", "/api/picking/{pkh_id}"): ("DEL", 1),
    ("POST", "/api/picking"): ("DEL", 2),
    ("POST", "/api/picking/{pkh_id}/done"): ("DEL", 2),
    ("POST", "/api/picking/{pkh_id}/cancel"): ("DEL", 2),
    # pricing and settings
    ("GET", "/api/pricing/rules"): ("SAL", 1),
    ("PUT", "/api/pricing/rules"): ("SET", 2),
    ("GET", "/api/pricing/price"): ("SAL", 1),
    ("POST", "/api/parts/{sku}/sales-prices"): ("SAL", 3),
    ("DELETE", "/api/sales-prices/{prc_id}"): ("SAL", 3),
    ("GET", "/api/price-list/{customer}"): ("SAL", 1),
    ("GET", "/print/price-list/{customer}"): ("SAL", 1),
    ("GET", "/api/settings"): ("*", 0),
    ("GET", "/api/dashboard"): ("*", 0),                      # each tile follows the person's permissions
    # customer invoices and credit notes
    ("GET", "/api/sales/{so_id}/billing"): ("SAL", 1),
    ("POST", "/api/sales/{so_id}/invoice"): ("SAL", 2),
    ("POST", "/api/sales/{so_id}/credit"): ("SAL", 2),
    ("GET", "/api/deliveries-to-invoice"): ("SAL", 1),
    ("POST", "/api/deliveries/invoice"): ("SAL", 2),
    ("POST", "/api/customer-invoices/{inh_id}/credit"): ("SAL", 3),
    ("GET", "/api/customer-invoices"): ("SAL", 1),
    # credit control
    ("PUT", "/api/third-parties/{code}/status"): ("SAL", 3),
    ("POST", "/api/invoices/{inh_id}/paid"): ("*", 0),          # SAL or INV level 2, checked inside
    ("GET", "/api/receivables"): ("SAL", 1),
    ("GET", "/api/customers/{code}/credit"): ("*", 0),
    ("GET", "/api/invoice-export"): ("*", 0),                  # SAL or INV level 1, checked inside
    ("GET", "/api/customer-invoices/{inh_id}"): ("SAL", 1),
    ("GET", "/print/invoice/{inh_id}"): ("SAL", 1),
    ("PUT", "/api/settings"): ("SET", 2),
    ("POST", "/api/purchase-orders"): ("PO", 2),
    ("POST", "/api/purchase-orders/from-reorder"): ("PO", 2),
    ("POST", "/api/purchase-orders/{po_id}/action"): ("PO", 2),
    ("POST", "/api/purchase-orders/{po_id}/lines"): ("PO", 2),
    ("POST", "/api/purchase-orders/{po_id}/lines/bulk"): ("PO", 2),
    ("PATCH", "/api/purchase-orders/{po_id}/lines/{line}"): ("PO", 2),
    ("DELETE", "/api/purchase-orders/{po_id}/lines/{line}"): ("PO", 2),
    # receipts and returns
    ("GET", "/api/receipts"): ("RCV", 1),
    ("GET", "/api/receipts/{mvh_id}"): ("RCV", 1),
    ("GET", "/api/receipts/open-lines"): ("RCV", 1),
    ("POST", "/api/receipts"): ("RCV", 2),
    ("POST", "/api/receipts/{mvh_id}/arrive"): ("RCV", 2),
    ("POST", "/api/receipts/{mvh_id}/lines/{line}/cancel"): ("RCV", 3),
    # stock movements
    ("GET", "/api/movements"): ("MOV", 1),
    # stock counts (posting / cancelling: level set in cfg cnt.post, checked inside)
    ("GET", "/api/counts"): ("CNT", 1),
    ("GET", "/api/counts/coverage"): ("CNT", 1),
    ("GET", "/api/counts/locations"): ("CNT", 1),
    ("GET", "/api/counts/candidates"): ("CNT", 1),
    ("GET", "/api/counts/{cnh_id}"): ("CNT", 1),
    ("POST", "/api/counts"): ("CNT", 2),
    ("PATCH", "/api/counts/{cnh_id}/lines/{line_id}"): ("CNT", 2),
    ("POST", "/api/counts/{cnh_id}/lines/{line_id}/refresh"): ("CNT", 2),
    ("DELETE", "/api/counts/{cnh_id}/lines/{line_id}"): ("CNT", 2),
    ("PATCH", "/api/counts/{cnh_id}/sheets/{sht}"): ("CNT", 2),
    ("POST", "/api/counts/{cnh_id}/sheets/{sht}/lines"): ("CNT", 2),
    ("POST", "/api/counts/{cnh_id}/action"): ("CNT", 2),
    ("GET", "/print/count/{cnh_id}"): ("CNT", 1),
    ("GET", "/api/movements/{mvh_id}"): ("MOV", 1),
    ("GET", "/api/parts/{sku}/movements"): ("MOV", 1),
    ("POST", "/api/movements"): ("MOV", 2),
    # invoices
    ("GET", "/api/invoices"): ("INV", 1),
    ("GET", "/api/invoices/{inh_id}"): ("INV", 1),
    ("GET", "/api/invoices/po-lines"): ("INV", 1),
    ("GET", "/api/invoices/pending"): ("INV", 1),
    ("GET", "/api/invoices/allocation-candidates"): ("INV", 1),
    ("POST", "/api/invoices"): ("INV", 2),
    ("POST", "/api/invoices/vat-calc"): ("INV", 1),
    ("GET", "/api/invoices/subcontract-lines"): ("INV", 1),
    ("POST", "/api/mo/{mo_id}/subcontract/send"): ("MFG", 2),
    ("DELETE", "/api/invoices/{inh_id}"): ("INV", 3),
    ("POST", "/api/invoices/{inh_id}/approve"): ("INV", 3),
    ("PATCH", "/api/invoices/{inh_id}/lines/{line}"): ("INV", 2),
    ("DELETE", "/api/invoices/{inh_id}/lines/{line}"): ("INV", 2),
    ("POST", "/api/invoices/{inh_id}/post"): ("INV", 2),
    ("GET", "/print/expected/{inh_id}"): ("INV", 1),
    # third parties
    ("GET", "/api/third-parties"): ("TRD", 1),
    ("GET", "/api/third-parties/search"): ("TRD", 1),
    ("GET", "/api/third-parties/lookalikes"): ("TRD", 1),
    ("GET", "/api/third-parties/merge/preview"): ("TRD", 3),
    ("POST", "/api/third-parties/merge"): ("TRD", 3),
    ("GET", "/api/third-parties/{code}"): ("TRD", 1),
    ("POST", "/api/third-parties"): ("TRD", 2),
    ("PATCH", "/api/third-parties/{code}"): ("TRD", 2),
    ("POST", "/api/third-parties/{code}/locations"): ("TRD", 2),
    ("PATCH", "/api/third-parties/{code}/locations/{lcode}"): ("TRD", 2),
    ("DELETE", "/api/third-parties/{code}"): ("TRD", 3),
    ("GET", "/api/third-party-fields"): ("TRD", 1),
    # documents: the area decides the permission, checked inside (files.py)
    ("GET", "/api/files/{area}/{key}"): ("*", 0),
    ("POST", "/api/files/{area}/{key}"): ("*", 0),
    ("GET", "/api/files/{att_id}/open"): ("*", 0),
    ("GET", "/api/parts/{sku}/picture"): ("*", 0),
    ("GET", "/api/files/{att_id}/eml"): ("*", 0),
    ("DELETE", "/api/files/{att_id}"): ("*", 0),
    ("POST", "/api/files/pdf"): ("*", 0),
    ("GET", "/api/third-parties/next-code"): ("TRD", 1),
    ("GET", "/api/doc-settings"): ("SET", 1),
    ("PUT", "/api/doc-settings"): ("SET", 2),
    ("PUT", "/api/third-parties/{code}/logo"): ("SET", 2),
    ("DELETE", "/api/third-parties/{code}/logo"): ("SET", 2),
    ("POST", "/api/third-parties/{code}/contacts"): ("TRD", 2),
    ("PATCH", "/api/contacts/{ctc_id}"): ("TRD", 2),
    ("DELETE", "/api/contacts/{ctc_id}"): ("TRD", 2),
    ("GET", "/api/contacts/{ctc_id}/export"): ("TRD", 1),
    # users, profiles, permissions
    ("GET", "/api/users"): ("USR", 1),
    ("GET", "/api/users/{code}"): ("USR", 1),
    ("POST", "/api/users"): ("USR", 2),
    ("PATCH", "/api/users/{code}"): ("USR", 2),
    ("DELETE", "/api/users/{code}"): ("USR", 3),
    ("PUT", "/api/users/{code}/permissions"): ("USR", 3),
    ("POST", "/api/users/{code}/password"): ("USR", 3),
    ("GET", "/api/permission-domains"): ("*", 0),
    ("GET", "/api/sessions"): ("USR", 1),
    # sales: quotations, orders, deliveries
    ("GET", "/api/sales"): ("SAL", 1),
    ("GET", "/api/sales/{doc_id}"): ("SAL", 1),
    ("POST", "/api/sales"): ("SAL", 2),
    ("POST", "/api/sales/{doc_id}/lines"): ("SAL", 2),
    ("POST", "/api/sales/{doc_id}/lines/bulk"): ("SAL", 2),
    ("GET", "/api/projects"): ("SAL", 1),
    ("POST", "/api/projects"): ("SAL", 2),
    ("GET", "/api/projects/{num}"): ("SAL", 1),
    ("PATCH", "/api/projects/{num}"): ("SAL", 2),
    ("GET", "/api/projects/{num}/xlsx"): ("SAL", 1),
    ("GET", "/print/project/{num}"): ("SAL", 1),
    ("GET", "/print/bom"): ("MFG", 1),
    ("GET", "/api/rentals"): ("MFG", 1),
    ("GET", "/api/finance/setup"): ("FIN", 1),
    ("PUT", "/api/finance/settings"): ("FIN", 9),
    ("PUT", "/api/finance/accounts"): ("FIN", 9),
    ("PUT", "/api/finance/rules"): ("FIN", 9),
    ("PUT", "/api/finance/taxes"): ("FIN", 9),
    ("PUT", "/api/finance/families"): ("FIN", 9),
    ("POST", "/api/finance/seed"): ("FIN", 9),
    ("GET", "/api/finance/resolve"): ("FIN", 1),
    ("GET", "/api/finance/pending"): ("FIN", 1),
    ("POST", "/api/finance/post"): ("FIN", 2),
    ("GET", "/api/finance/journal"): ("FIN", 1),
    ("GET", "/api/finance/balance"): ("FIN", 1),
    ("POST", "/api/finance/exports"): ("FIN", 2),
    ("POST", "/api/finance/auto/run"): ("FIN", 2),
    ("GET", "/api/finance/exports"): ("FIN", 1),
    ("GET", "/api/finance/exports/{num}/csv"): ("FIN", 1),
    ("GET", "/api/finance/api/entries"): ("FIN", 1),
    ("GET", "/api/finance/api/parties"): ("FIN", 1),
    ("GET", "/api/finance/erpnext"): ("FIN", 1),
    ("PUT", "/api/finance/erpnext/settings"): ("FIN", 9),
    ("PUT", "/api/finance/erpnext/maps"): ("FIN", 9),
    ("PUT", "/api/finance/erpnext/parties/{code}"): ("FIN", 9),
    ("POST", "/api/finance/erpnext/test"): ("FIN", 9),
    ("GET", "/api/finance/erpnext/lookup"): ("FIN", 9),
    ("POST", "/api/finance/erpnext/run"): ("FIN", 2),
    ("GET", "/api/departments"): ("*", 0),
    ("GET", "/api/departments/for"): ("*", 0),
    ("PUT", "/api/departments"): ("SET", 2),
    ("POST", "/api/departments/assign"): ("*", 0),
    ("GET", "/api/rentals/reasons"): ("MFG", 1),
    ("GET", "/api/rentals/{num}"): ("MFG", 1),
    ("POST", "/api/rentals"): ("MFG", 2),
    ("POST", "/api/rentals/{num}/extend"): ("MFG", 2),
    ("POST", "/api/rentals/{num}/fee"): ("MFG", 2),
    ("POST", "/api/rentals/{num}/return"): ("MFG", 2),
    ("POST", "/api/rentals/{num}/settle"): ("MFG", 3),
    ("POST", "/api/rentals/{num}/cancel"): ("MFG", 2),
    ("GET", "/print/rental/{num}"): ("MFG", 1),
    ("GET", "/api/boms/explode/xlsx"): ("MFG", 1),
    ("GET", "/api/boms/explode/pdf"): ("MFG", 1),
    ("POST", "/api/mo/{mo_id}/sub-orders"): ("MFG", 2),
    ("POST", "/api/lists/check"): ("PAR", 1),
    ("PATCH", "/api/sales/{doc_id}/lines/{line}"): ("SAL", 2),
    ("DELETE", "/api/sales/{doc_id}/lines/{line}"): ("SAL", 2),
    ("POST", "/api/sales/{doc_id}/action"): ("SAL", 2),
    ("GET", "/api/parts/{sku}/availability"): ("PAR", 1),
    ("GET", "/api/deliveries"): ("DEL", 1),
    ("GET", "/api/deliveries/{mvh_id}"): ("DEL", 1),
    ("GET", "/api/deliveries/open-lines"): ("DEL", 1),
    ("POST", "/api/deliveries"): ("DEL", 2),
    # document numbering
    ("GET", "/api/sequences"): ("SET", 1),
    ("PUT", "/api/sequences"): ("SET", 2),
    # signing in and the user's own account: no permission needed
    ("POST", "/api/auth/login"): (None, 0),
    ("POST", "/api/auth/logout"): ("*", 0),
    ("GET", "/api/auth/me"): ("*", 0),
    ("POST", "/api/auth/password"): ("*", 0),
    ("PATCH", "/api/auth/me"): ("*", 0),
    ("GET", "/api/version"): (None, 0),
    # first start of a new install (only from the server itself, see firstrun.py)
    ("GET", "/api/setup/state"): (None, 0),
    ("POST", "/api/setup"): (None, 0),
    ("GET", "/api/setup/places"): (None, 0),
    ("GET", "/api/firststeps"): ("*", 0),
    # barcodes: scanning and labels
    ("GET", "/api/scan"): ("PAR", 1),
    ("GET", "/api/parts/{sku}/barcodes"): ("PAR", 1),
    ("POST", "/api/parts/{sku}/barcodes"): ("PAR", 2),
    ("DELETE", "/api/parts/{sku}/barcodes/{code}"): ("PAR", 2),
    ("GET", "/print/labels/parts"): ("PAR", 1),
    ("GET", "/print/labels/bins"): ("PAR", 1),
    ("GET", "/api/labels/bins"): ("PAR", 1),
    # e-mail sending (SMTP)
    ("GET", "/api/mail/settings"): ("SET", 1),
    ("PUT", "/api/mail/settings"): ("SET", 3),
    ("POST", "/api/mail/test"): ("SET", 3),
    ("GET", "/api/mail/log"): ("SET", 1),
    ("GET", "/api/mail/doc/{att_id}"): ("*", 0),
    ("POST", "/api/mail/doc/{att_id}/send"): ("*", 0),
    # backups (Parameters > General)
    ("GET", "/api/backup/status"): ("SET", 1),
    ("GET", "/api/backup/places"): ("SET", 2),
    ("PUT", "/api/backup/settings"): ("SET", 2),
    ("POST", "/api/backup/now"): ("SET", 2),
}


def init(get_conn):
    global _get_conn
    _get_conn = get_conn


def conn_():
    return _get_conn()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ═════════════════════════════ Passwords ═════════════════════════════

def hash_password(plain: str) -> str:
    """PBKDF2-SHA256 with a fresh salt. Stored as rounds$salt$hash."""
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", plain.encode(), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()
    return f"{PBKDF2_ROUNDS}${salt}${h}"


def check_password(plain: str, stored: Optional[str]) -> bool:
    if not stored or stored.count("$") != 2:
        return False
    rounds, salt, want = stored.split("$")
    got = hashlib.pbkdf2_hmac("sha256", plain.encode(), bytes.fromhex(salt), int(rounds)).hex()
    return secrets.compare_digest(got, want)


# ═════════════════════════════ Users and permissions ═════════════════════════════

USR_COLS = ("id, code, name, surn, fprf, prf, mail, fact, own, thm, nres, dlog, fchg, dloc, locs, dep, "
            "(SELECT code FROM dep WHERE dep.id = usr.dep) AS dep_code")


def permissions_of(conn, usr_id: int) -> dict:
    """The person's own levels, filled in from their profile where they have none."""
    row = conn.execute("SELECT prf FROM usr WHERE id = ?", (usr_id,)).fetchone()
    out = {}
    if row and row["prf"]:
        for r in conn.execute("SELECT dom, lvl FROM prm WHERE usr = ?", (row["prf"],)):
            out[r["dom"]] = r["lvl"]
    for r in conn.execute("SELECT dom, lvl FROM prm WHERE usr = ?", (usr_id,)):
        out[r["dom"]] = r["lvl"]
    return out


def loc_ids(txt) -> List[int]:
    """usr.locs ('1,2') -> [1, 2]; empty = every location."""
    return [int(x) for x in (txt or "").split(",") if x.strip().isdigit()]


def locs_text(conn, ids) -> Optional[str]:
    """The locations ticked for a person, checked and stored as '1,2' (None = every location)."""
    out = sorted(set(int(i) for i in (ids or [])))
    for i in out:
        if not conn.execute("SELECT 1 FROM loc WHERE id = ?", (i,)).fetchone():
            raise HTTPException(400, f"Unknown location {i}")
    return ",".join(str(i) for i in out) or None


def drop_location(conn, loc_id: int):
    """A location that goes is taken off every person working on it (and as their home location)."""
    for r in conn.execute("SELECT id, locs FROM usr WHERE ',' || COALESCE(locs, '') || ',' LIKE ?",
                          (f"%,{int(loc_id)},%",)).fetchall():
        rest = [x for x in loc_ids(r["locs"]) if x != int(loc_id)]
        conn.execute("UPDATE usr SET locs = ? WHERE id = ?", (",".join(map(str, rest)) or None, r["id"]))
    conn.execute("UPDATE usr SET dloc = NULL WHERE dloc = ?", (loc_id,))


def load_user(conn, usr_id: int):
    u = conn.execute(f"SELECT {USR_COLS} FROM usr WHERE id = ?", (usr_id,)).fetchone()
    if not u:
        return None
    d = dict(u)
    d["perms"] = permissions_of(conn, usr_id)
    prf = conn.execute("SELECT code, name FROM usr WHERE id = ?", (u["prf"],)).fetchone() if u["prf"] else None
    d["prf_code"], d["prf_name"] = (prf["code"], prf["name"]) if prf else (None, None)
    d["locs"] = loc_ids(u["locs"])
    own = conn.execute("SELECT code, name FROM trd WHERE id = ?", (u["own"],)).fetchone() if u["own"] else None
    d["own_code"], d["own_name"] = (own["code"], own["name"]) if own else (None, None)
    return d


# ═════════════════════════════ Sessions and the guard ═════════════════════════════

def purge_sessions(conn):
    conn.execute("DELETE FROM ses WHERE dlast < ?",
                 ((datetime.now(timezone.utc) - timedelta(days=SESSION_KEEP_DAYS)).strftime("%Y-%m-%d %H:%M:%S"),))


def current_user(request: Request):
    """The signed-in user, or None. Touches the session so it stays alive."""
    # Normally the header. The query string is for links the browser opens by
    # itself (the printable order), where no header can be attached.
    token = request.headers.get("x-token") or request.query_params.get("token")
    if not token:
        return None
    conn = conn_()
    try:
        s = conn.execute("SELECT id, usr, dlast FROM ses WHERE tok = ?", (token,)).fetchone()
        if not s:
            return None
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=SESSION_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
        if s["dlast"] < cutoff:
            return None
        conn.execute("UPDATE ses SET dlast = ? WHERE id = ?", (now(), s["id"]))
        conn.commit()
        u = load_user(conn, s["usr"])
        if not u or not u["fact"]:
            return None
        u["token"] = token
        return u
    finally:
        conn.close()


def level_of(user, dom: str) -> int:
    return int((user.get("perms") or {}).get(dom, 0))


def can(request: Request, dom: str, lvl: int = 1) -> bool:
    """Does the signed-in person hold this area at this level (or above)?"""
    u = user_of(request)
    return bool(u) and level_of(u, dom) >= lvl


async def guard(request: Request):
    """Runs before every route: signs the caller in and checks the route's
    requirement. A route missing from ROUTE_PERMS is refused, so nothing is
    ever open by accident."""
    path = request.scope.get("route")
    path = getattr(path, "path", request.url.path)
    if not path.startswith(("/api", "/print/")):
        return None                                    # the page itself and its files
    audit.USER.set(None)
    key = (request.method.upper(), path)
    if key not in ROUTE_PERMS:
        raise HTTPException(500, f"{key[0]} {key[1]} has no permission set — refused")
    dom, lvl = ROUTE_PERMS[key]
    if dom is None:
        return None                                    # login, version
    user = current_user(request)
    if not user:
        raise HTTPException(401, "Please sign in")
    if user["fchg"] and key not in (("POST", "/api/auth/password"), ("GET", "/api/auth/me"),
                                    ("POST", "/api/auth/logout")):
        raise HTTPException(403, "Change your password before using the app")
    if dom != "*" and level_of(user, dom) < lvl:
        raise HTTPException(403, f"Your profile does not allow this ({dom} level {lvl} needed)")
    request.state.user = user
    audit.USER.set(user["id"])
    return user


def allowed_locs(user) -> Optional[set]:
    """The location ids this person works on, or None for 'every location'.
    A person attached to 12AW1 sees only 12AW1; attach them to all four
    warehouses and they see all four. Nobody attached anywhere sees them all,
    which is what an administrator wants."""
    if not user:
        return None
    locs = user.get("locs") or []
    return set(locs) if locs else None


def loc_allowed(user, loc_id) -> bool:
    ok = allowed_locs(user)
    return ok is None or loc_id is None or int(loc_id) in ok


def check_loc(request: Request, loc_id, what: str = "that location"):
    """Refuse an action on a location the person is not attached to."""
    u = user_of(request)
    if u and not loc_allowed(u, loc_id):
        raise HTTPException(403, f"You are not attached to {what}")
    return u


def user_of(request: Request):
    """The signed-in user for an endpoint that needs to know who is acting."""
    return getattr(request.state, "user", None)


def me_id(request: Request):
    """Who is acting — stamped on the documents they create."""
    u = user_of(request)
    return u["id"] if u else None


def require(request: Request, dom: str, lvl: int, what: str):
    u = user_of(request)
    if not u or level_of(u, dom) < lvl:
        raise HTTPException(403, f"{what} needs {dom} level {lvl}")
    return u


def check_routes(app) -> List[str]:
    """Every route of the app must appear in ROUTE_PERMS. Returns what is missing."""
    missing = []

    def walk(routes):
        for r in routes:
            if hasattr(r, "routes") and not hasattr(r, "methods"):
                walk(r.routes)
            elif hasattr(r, "methods"):
                for m in r.methods:
                    if m in ("HEAD", "OPTIONS"):
                        continue
                    p = getattr(r, "path", "")
                    if p.startswith(("/api", "/print/")) and (m, p) not in ROUTE_PERMS:
                        missing.append(f"{m} {p}")

    walk(app.routes)
    return sorted(set(missing))


# ═════════════════════════════ Endpoints ═════════════════════════════

class LoginIn(BaseModel):
    code: str
    password: str


# ─── Sign-in brake ───
# After LOCK_FAILS wrong passwords for one user code (or LOCK_FAILS_ADDR on any
# codes) from the same computer within LOCK_MINUTES, sign-in from there is
# refused for LOCK_MINUTES. Kept in memory: restarting the app clears it.
LOCK_FAILS = 5
LOCK_FAILS_ADDR = 20
LOCK_MINUTES = 15
_fails = {}            # key -> list of failure times (monotonic seconds)
_fails_lock = threading.Lock()


def reset_throttle():
    with _fails_lock:
        _fails.clear()


def _recent(key, now_s):
    lst = [t for t in _fails.get(key, []) if now_s - t < LOCK_MINUTES * 60]
    if lst:
        _fails[key] = lst
    else:
        _fails.pop(key, None)
    return lst


def _check_brake(addr, code):
    now_s = time.monotonic()
    with _fails_lock:
        for key, limit in (((addr, code), LOCK_FAILS), ((addr, None), LOCK_FAILS_ADDR)):
            lst = _recent(key, now_s)
            if len(lst) >= limit:
                wait = int(LOCK_MINUTES * 60 - (now_s - lst[0])) + 1
                raise HTTPException(429, f"Too many wrong passwords — try again in {max(1, wait // 60)} min",
                                    headers={"Retry-After": str(max(1, wait))})


def _note_fail(addr, code):
    now_s = time.monotonic()
    with _fails_lock:
        _fails.setdefault((addr, code), []).append(now_s)
        _fails.setdefault((addr, None), []).append(now_s)


def _note_success(addr, code):
    with _fails_lock:
        _fails.pop((addr, code), None)


@router.post("/api/auth/login")
def login(body: LoginIn, request: Request):
    addr = request.client.host if request.client else "?"
    code_key = body.code.strip().upper()
    _check_brake(addr, code_key)
    conn = conn_()
    try:
        u = conn.execute("SELECT id, code, pwd, fact, fprf FROM usr WHERE code = ? COLLATE NOCASE",
                         (body.code.strip(),)).fetchone()
        # Same answer whether the code is unknown or the password is wrong.
        if not u or u["fprf"] or not check_password(body.password, u["pwd"]):
            _note_fail(addr, code_key)
            raise HTTPException(401, "Wrong user code or password")
        _note_success(addr, code_key)
        if not u["fact"]:
            raise HTTPException(403, "This account is inactive — ask an administrator")
        token = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO ses (usr, tok, dcre, dlast, addr) VALUES (?, ?, ?, ?, ?)",
                     (u["id"], token, now(), now(), request.client.host if request.client else None))
        conn.execute("UPDATE usr SET dlog = ? WHERE id = ?", (now(), u["id"]))
        purge_sessions(conn)
        conn.commit()
        me = load_user(conn, u["id"])
        me["token"] = token
        return me
    finally:
        conn.close()


@router.post("/api/auth/logout")
def logout(request: Request):
    token = request.headers.get("x-token")
    conn = conn_()
    try:
        conn.execute("DELETE FROM ses WHERE tok = ?", (token,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.get("/api/auth/me")
def me(request: Request):
    return user_of(request)


class MyPrefsIn(BaseModel):
    thm: Optional[str] = None
    nres: Optional[int] = None
    dloc: Optional[int] = None      # home location; 0 = none


@router.patch("/api/auth/me")
def update_me(body: MyPrefsIn, request: Request):
    """Everyone can change their own look and feel."""
    u = user_of(request)
    conn = conn_()
    try:
        if body.thm is not None:
            conn.execute("UPDATE usr SET thm = ? WHERE id = ?", (body.thm.strip() or None, u["id"]))
        if body.nres is not None:
            if not 10 <= body.nres <= 500:
                raise HTTPException(400, "Rows per search must be between 10 and 500")
            conn.execute("UPDATE usr SET nres = ? WHERE id = ?", (body.nres, u["id"]))
        if body.dloc is not None:
            conn.execute("UPDATE usr SET dloc = ? WHERE id = ?", (_home_loc(conn, u["id"], body.dloc), u["id"]))
        conn.commit()
        return load_user(conn, u["id"])
    finally:
        conn.close()


class PasswordIn(BaseModel):
    old: Optional[str] = None
    new: str


@router.post("/api/auth/password")
def change_my_password(body: PasswordIn, request: Request):
    u = user_of(request)
    if len(body.new) < 6:
        raise HTTPException(400, "A password needs at least 6 characters")
    conn = conn_()
    try:
        stored = conn.execute("SELECT pwd FROM usr WHERE id = ?", (u["id"],)).fetchone()["pwd"]
        if not check_password(body.old or "", stored):
            raise HTTPException(403, "The current password is wrong")
        conn.execute("UPDATE usr SET pwd = ?, fchg = 0 WHERE id = ?", (hash_password(body.new), u["id"]))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.get("/api/permission-domains")
def permission_domains():
    """What the permission grid is made of — the areas and the levels."""
    conn = conn_()
    try:
        doms = [dict(r) for r in conn.execute(
            "SELECT code, name, des, sort FROM cod WHERE dom = 'prm.dom' AND fact = 1 ORDER BY sort")]
        lvls = [dict(r) for r in conn.execute(
            "SELECT code, name, des FROM cod WHERE dom = 'prm.lvl' AND fact = 1 ORDER BY sort")]
        return {"domains": doms, "levels": lvls}
    finally:
        conn.close()


@router.get("/api/users")
def list_users(profiles: Optional[bool] = None, include_inactive: bool = True):
    conn = conn_()
    try:
        sql = (f"SELECT {USR_COLS}, (SELECT code FROM usr p WHERE p.id = usr.prf) AS prf_code, "
               "(SELECT name FROM usr p WHERE p.id = usr.prf) AS prf_name FROM usr WHERE 1 = 1")
        params: list = []
        if profiles is not None:
            sql += " AND fprf = ?"; params.append(1 if profiles else 0)
        if not include_inactive:
            sql += " AND fact = 1"
        return [dict(r) | {"locs": loc_ids(r["locs"])} for r in conn.execute(sql + " ORDER BY fprf DESC, code", params)]
    finally:
        conn.close()


@router.get("/api/users/{code}")
def get_user(code: str):
    conn = conn_()
    try:
        u = conn.execute("SELECT id FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
        if not u:
            raise HTTPException(404, f"User {code} not found")
        return load_user(conn, u["id"])
    finally:
        conn.close()


class UserIn(BaseModel):
    code: Optional[str] = None
    name: Optional[str] = None
    surn: Optional[str] = None
    fprf: Optional[int] = None
    prf: Optional[str] = None          # profile code
    mail: Optional[str] = None
    fact: Optional[int] = None
    own: Optional[str] = None          # own company code
    locs: Optional[List[int]] = None   # location ids; empty = every location of the company
    dloc: Optional[int] = None         # home location (0 = none)
    dep: Optional[str] = None          # home department code ('' = none): their documents take it by default
    thm: Optional[str] = None
    nres: Optional[int] = None
    password: Optional[str] = None     # on create
    clear: List[str] = []


def _home_loc(conn, usr_id, loc_id, locs=None):
    """A home location has to be one of the locations the person works on."""
    if not loc_id:
        return None
    if not conn.execute("SELECT 1 FROM loc WHERE id = ?", (loc_id,)).fetchone():
        raise HTTPException(400, "Unknown home location")
    if locs is None and usr_id:
        locs = loc_ids(conn.execute("SELECT locs FROM usr WHERE id = ?", (usr_id,)).fetchone()[0])
    if locs and loc_id not in locs:
        raise HTTPException(400, "The home location has to be one of the person's locations")
    return loc_id


def _profile_id(conn, code: Optional[str]):
    if not code:
        return None
    p = conn.execute("SELECT id, fprf FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
    if not p or not p["fprf"]:
        raise HTTPException(400, f"{code} is not a profile")
    return p["id"]


@router.post("/api/users", status_code=201)
def create_user(body: UserIn):
    code = (body.code or "").strip()
    if not code:
        raise HTTPException(400, "A user code is required")
    if len(code) > 10:
        raise HTTPException(400, "A user code is at most 10 characters")
    is_profile = bool(body.fprf)
    if not is_profile and not (body.password or "").strip():
        raise HTTPException(400, "Give the person a first password")
    conn = conn_()
    try:
        trk = audit.person(conn, code=code).start()
        if conn.execute("SELECT 1 FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone():
            raise HTTPException(409, f"User code {code} already exists")
        own = None
        if body.own:
            o = conn.execute("SELECT id, role FROM trd WHERE code = ?", (body.own,)).fetchone()
            if not o or "O" not in o["role"]:
                raise HTTPException(400, f"{body.own} is not one of our own companies")
            own = o["id"]
        c = conn.execute(
            "INSERT INTO usr (code, name, surn, fprf, prf, pwd, mail, fact, own, thm, nres, fchg) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
            (code, (body.name or "").strip() or code, (body.surn or "").strip() or None,
             1 if is_profile else 0, _profile_id(conn, body.prf),
             hash_password(body.password) if not is_profile else None,
             (body.mail or "").strip() or None, own, body.thm, body.nres,
             0 if is_profile else 1))
        uid = c.lastrowid
        conn.execute("UPDATE usr SET locs = ? WHERE id = ?", (locs_text(conn, body.locs), uid))
        if body.dloc:
            conn.execute("UPDATE usr SET dloc = ? WHERE id = ?", (_home_loc(conn, uid, body.dloc, body.locs), uid))
        if body.dep:
            import departments
            conn.execute("UPDATE usr SET dep = ? WHERE id = ?", (departments.resolve(conn, body.dep, own), uid))
        conn.commit()
        trk.done()
        return load_user(conn, uid)
    finally:
        conn.close()


@router.patch("/api/users/{code}")
def update_user(code: str, body: UserIn, request: Request):
    conn = conn_()
    try:
        u = conn.execute("SELECT id, code, fprf FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
        if not u:
            raise HTTPException(404, f"User {code} not found")
        trk = audit.person(conn, uid=u["id"]).start()
        me_ = user_of(request)
        if body.fact == 0 and me_ and me_["id"] == u["id"]:
            raise HTTPException(400, "You cannot deactivate your own account")
        sets, vals = [], []
        # The code is what people sign in with, so it can be corrected, but it
        # has to stay unique. Sessions follow the account, not the code, so
        # nobody is signed out by a rename.
        new_code = (body.code or "").strip()
        if new_code and new_code.upper() != (u["code"] or "").upper():
            if len(new_code) > 10:
                raise HTTPException(400, "A user code is at most 10 characters")
            if conn.execute("SELECT 1 FROM usr WHERE code = ? COLLATE NOCASE AND id <> ?",
                            (new_code, u["id"])).fetchone():
                raise HTTPException(409, f"User code {new_code} already exists")
            sets.append("code = ?"); vals.append(new_code)
        for f in ("name", "surn", "mail", "thm"):
            v = getattr(body, f)
            if v is not None:
                sets.append(f"{f} = ?"); vals.append(v.strip() or None)
        if body.nres is not None:
            sets.append("nres = ?"); vals.append(body.nres)
        if body.fact is not None:
            sets.append("fact = ?"); vals.append(1 if body.fact else 0)
        if body.prf is not None:
            sets.append("prf = ?"); vals.append(_profile_id(conn, body.prf) if body.prf else None)
        if body.own is not None:
            if body.own:
                o = conn.execute("SELECT id, role FROM trd WHERE code = ?", (body.own,)).fetchone()
                if not o or "O" not in o["role"]:
                    raise HTTPException(400, f"{body.own} is not one of our own companies")
                sets.append("own = ?"); vals.append(o["id"])
            else:
                sets.append("own = NULL")
        for f in body.clear:
            if f in ("surn", "mail", "own", "prf", "thm", "nres", "dloc"):
                sets.append(f"{f} = NULL")
        if sets:
            conn.execute(f"UPDATE usr SET {', '.join(sets)} WHERE id = ?", (*vals, u["id"]))
        if body.locs is not None:
            conn.execute("UPDATE usr SET locs = ? WHERE id = ?", (locs_text(conn, body.locs), u["id"]))
        if body.dloc is not None:
            conn.execute("UPDATE usr SET dloc = ? WHERE id = ?",
                         (_home_loc(conn, u["id"], body.dloc, body.locs), u["id"]))
        if body.dep is not None:
            import departments
            own_id = conn.execute("SELECT own FROM usr WHERE id = ?", (u["id"],)).fetchone()["own"]
            conn.execute("UPDATE usr SET dep = ? WHERE id = ?", (departments.resolve(conn, body.dep, own_id), u["id"]))
        conn.commit()
        trk.done()
        return load_user(conn, u["id"])
    finally:
        conn.close()


@router.delete("/api/users/{code}")
def delete_user(code: str, request: Request):
    """Only while the account has done nothing. Otherwise deactivate it."""
    conn = conn_()
    try:
        u = conn.execute("SELECT id, code, fprf FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
        if not u:
            raise HTTPException(404, f"User {code} not found")
        trk = audit.person(conn, uid=u["id"]).start()
        me_ = user_of(request)
        if me_ and me_["id"] == u["id"]:
            raise HTTPException(400, "You cannot delete your own account")
        used = []
        for table, label in (("orh", "orders"), ("mvh", "stock movements"), ("inh", "invoices")):
            n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE cre = ?", (u["id"],)).fetchone()[0]
            if n:
                used.append(f"{n} {label}")
        n = conn.execute("SELECT COUNT(*) FROM log WHERE usr = ?", (u["id"],)).fetchone()[0]
        if n:
            used.append(f"{n} change(s) in the change log")
        n = conn.execute("SELECT COUNT(*) FROM usr WHERE prf = ?", (u["id"],)).fetchone()[0]
        if n:
            used.append(f"{n} user(s) on this profile")
        if used:
            raise HTTPException(400, f"{code} is used by {', '.join(used)} — deactivate it instead of deleting it")
        conn.execute("DELETE FROM prm WHERE usr = ?", (u["id"],))
        conn.execute("DELETE FROM ses WHERE usr = ?", (u["id"],))
        conn.execute("DELETE FROM usr WHERE id = ?", (u["id"],))
        conn.commit()
        trk.done()
        return {"deleted": code}
    finally:
        conn.close()


class PermissionsIn(BaseModel):
    perms: dict = {}     # {domain: level}; a domain left out means "follow the profile"


@router.put("/api/users/{code}/permissions")
def set_permissions(code: str, body: PermissionsIn, request: Request):
    conn = conn_()
    try:
        u = conn.execute("SELECT id, code FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
        if not u:
            raise HTTPException(404, f"User {code} not found")
        trk = audit.person(conn, uid=u["id"]).start()
        known = {r["code"] for r in conn.execute("SELECT code FROM cod WHERE dom = 'prm.dom'")}
        me_ = user_of(request)
        for dom, lvl in body.perms.items():
            if dom not in known:
                raise HTTPException(400, f"Unknown permission area {dom}")
            if int(lvl) not in LEVELS:
                raise HTTPException(400, f"Unknown level {lvl}")
        # Nobody can hand out more than they hold themselves.
        if me_:
            for dom, lvl in body.perms.items():
                if int(lvl) > level_of(me_, dom):
                    raise HTTPException(403, f"You cannot give a level higher than your own on {dom}")
            # Nobody may lock themselves out of the Users screen. What counts is
            # the level they end up with, not the personal row: leaving a domain
            # blank means "follow my profile", which is not level 0.
            if me_["id"] == u["id"]:
                prf = conn.execute("SELECT prf FROM usr WHERE id = ?", (u["id"],)).fetchone()["prf"]
                from_profile = 0
                if prf:
                    r = conn.execute("SELECT lvl FROM prm WHERE usr = ? AND dom = 'USR'", (prf,)).fetchone()
                    from_profile = r["lvl"] if r else 0
                after = int(body.perms["USR"]) if "USR" in body.perms else from_profile
                if after < level_of(me_, "USR"):
                    raise HTTPException(400, "You cannot lower your own Users permission")
        conn.execute("DELETE FROM prm WHERE usr = ?", (u["id"],))
        for dom, lvl in body.perms.items():
            conn.execute("INSERT INTO prm (usr, dom, lvl) VALUES (?, ?, ?)", (u["id"], dom, int(lvl)))
        conn.commit()
        trk.done()
        return load_user(conn, u["id"])
    finally:
        conn.close()


class ResetIn(BaseModel):
    password: str


@router.post("/api/users/{code}/password")
def reset_password(code: str, body: ResetIn):
    """An administrator sets a new password; the person must change it at next sign-in."""
    if len(body.password) < 6:
        raise HTTPException(400, "A password needs at least 6 characters")
    conn = conn_()
    try:
        u = conn.execute("SELECT id, fprf FROM usr WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
        if not u or u["fprf"]:
            raise HTTPException(404, f"User {code} not found")
        conn.execute("UPDATE usr SET pwd = ?, fchg = 1 WHERE id = ?", (hash_password(body.password), u["id"]))
        conn.execute("DELETE FROM ses WHERE usr = ?", (u["id"],))   # sign them out everywhere
        conn.commit()
        audit.event(conn, "usr", "id = ?", (u["id"],), "pwd", None, "reset by an administrator")
        return {"ok": True, "code": code}
    finally:
        conn.close()


@router.get("/api/sessions")
def list_sessions(limit: int = 50):
    """The login log: who signed in, from where, and when they were last seen."""
    conn = conn_()
    try:
        rows = conn.execute(
            "SELECT s.id, u.code, u.name, u.surn, s.dcre, s.dlast, s.addr, "
            "CASE WHEN s.dlast >= ? THEN 1 ELSE 0 END AS live "
            "FROM ses s JOIN usr u ON u.id = s.usr ORDER BY s.dlast DESC LIMIT ?",
            ((datetime.now(timezone.utc) - timedelta(hours=SESSION_HOURS)).strftime("%Y-%m-%d %H:%M:%S"), limit)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
