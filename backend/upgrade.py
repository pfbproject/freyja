"""Freyja — the automatic upgrade of an existing stock.db at
startup: new tables, new columns, new codes, rebuilt tables, bootstraps."""
import os
import secrets
import sqlite3
from datetime import date
from pathlib import Path

import audit
import auth
import reports
import currency
import landed
import numbering
import partyspec
import units
from core import DB_PATH

# ─── Automatic upgrade of an existing stock.db at startup ───
# Everything here is idempotent: it only acts when the DB is behind the code,
# so an updated app can be dropped in without any manual database step.

# Columns added after v2 (ALTER TABLE ... ADD COLUMN). New ones go at the end.
UPGRADE_COLUMNS = [
    ("par", "mdl", "TEXT REFERENCES par(sku)"),                            # 1.1 part options
    ("par", "opts", "TEXT"),
    ("par", "optp", "REAL"),
    ("par", "fweb", "INTEGER NOT NULL DEFAULT 0 CHECK (fweb IN (0,1))"),    # 1.1 website
    ("par", "wwks", "INTEGER"), ("par", "wpic", "TEXT"),
    ("opt", "grp", "TEXT"), ("opt", "fsku", "INTEGER NOT NULL DEFAULT 0 CHECK (fsku IN (0,1))"),
    *[("opv", c, d) for c, d in (("nogo", "TEXT"), ("note", "TEXT"), ("wks", "INTEGER"), ("swa", "TEXT"), ("pics", "TEXT"))],
    ("orl", "opts", "TEXT"), ("opt", "fname", "INTEGER NOT NULL DEFAULT 0 CHECK (fname IN (0,1))"), ("opv", "moves", "TEXT"),
    ("opt", "fswp", "INTEGER NOT NULL DEFAULT 0 CHECK (fswp IN (0,1))"), ("opt", "wmin", "INTEGER"),   # 1.1 parts swaps
    ("orl", "goes", "INTEGER"),
    ("par", "wmon", "INTEGER"),                                            # 1.1 warranty months
    ("orh", "sws", "TEXT REFERENCES par(sku)"), ("orh", "swn", "TEXT"), ("orh", "swm", "INTEGER"),
    ("orl", "pic", "TEXT"), ("web", "why", "TEXT"), ("web", "fauto", "INTEGER NOT NULL DEFAULT 0 CHECK (fauto IN (0,1))"),
    ("par", "afam", "TEXT"),                                              # 4.9 finance: account families
    ("cod", "afam", "TEXT"),                                              # fee types / cost types
    ("lab", "afam", "TEXT"),
    ("orh", "mvst", "REAL"),                                              # MO close: the part of the variance put on the stock
    ("rna", "post", "TEXT"),                                              # rental settlement: WIP / STK / VAR
    ("trd", "fclo", "TEXT"),                                              # own company: books closed up to this day
    ("ccn", "frent", "INTEGER NOT NULL DEFAULT 0 CHECK (frent IN (0,1))"),   # 4.9 equipment rentals
    ("orl", "rnt", "INTEGER REFERENCES rnt(id)"),
    ("orl", "rmo", "INTEGER REFERENCES orh(id)"),
    *[(t, "dep", "INTEGER REFERENCES dep(id)") for t in ("usr", "orh", "orl", "mvh", "mvl", "inh", "inl")],   # 4.9 departments
    ("trd", "dreq", "INTEGER NOT NULL DEFAULT 0 CHECK (dreq IN (0,1))"),
    ("par", "kprt", "TEXT"),                                                # 4.9 kits
    ("par", "kprc", "TEXT"),
    ("par", "kmake", "INTEGER NOT NULL DEFAULT 0 CHECK (kmake IN (0,1))"),
    ("orl", "kit", "INTEGER REFERENCES orl(id)"),
    ("orl", "kx", "TEXT CHECK (kx IS NULL OR kx IN ('I','C'))"),
    ("orl", "kflat", "REAL"),
    ("orl", "kprt", "TEXT"),
    ("orl", "lab", "INTEGER REFERENCES lab(id)"),
    ("lab", "srate", "REAL CHECK (srate IS NULL OR srate >= 0)"),
    ("orl", "prj", "INTEGER REFERENCES prj(id)"),                           # 4.9 projects
    ("orh", "prj", "INTEGER REFERENCES prj(id)"),
    ("orh", "mpar", "INTEGER REFERENCES orh(id)"),                         # 4.9 sub-MOs (multi-level)
    ("mvh", "fitv", "INTEGER NOT NULL DEFAULT 0 CHECK (fitv IN (0,1))"),     # 4.9 interventions
    ("mvh", "tech", "TEXT"),
    ("mvh", "lab", "INTEGER REFERENCES lab(id)"),
    ("mvl", "hrs", "REAL"),
    ("ddp", "sl", "REAL NOT NULL DEFAULT 95"),                              # 4.9 DDMRP Poisson service level
    ("orh", "dprt", "TEXT"),                                                # 4.9 picking lists in orh / orl
    ("orh", "mvh", "INTEGER REFERENCES mvh(id)"),
    ("orl", "src", "INTEGER REFERENCES orl(id)"),
    ("orl", "bin", "TEXT"),
    ("orl", "qpk", "REAL"),
    ("cod", "sdef", "INTEGER REFERENCES trd(id)"),                          # 4.9 brand suppliers on the brand code
    ("cod", "ssec", "TEXT"),
    ("usr", "locs", "TEXT"),
    ("mvh", "mor", "INTEGER REFERENCES orh(id)"),                         # 4.9 manufacturing orders
    *[("orh", c, d) for c, d in (("msku", "TEXT"), ("mqty", "REAL"), ("mbom", "INTEGER"), ("mrtg", "INTEGER"),
                                 ("mstart", "TEXT"), ("mdue", "TEXT"), ("morl", "INTEGER"), ("pmat", "REAL"),
                                 ("pmach", "REAL"), ("plab", "REAL"), ("mvar", "REAL"), ("mclo", "TEXT"))],
    ("par", "trk", "TEXT"),                                               # 4.9 serial / lot numbers
    ("rto", "sub", "INTEGER REFERENCES trd(id)"),                          # 4.9 subcontracting
    ("rto", "sprice", "REAL"),
    ("rto", "slead", "INTEGER"),
    ("mop", "sub", "INTEGER REFERENCES trd(id)"),
    ("mop", "sprice", "REAL"),
    ("mop", "slead", "INTEGER"),
    ("orl", "mop", "INTEGER REFERENCES mop(id)"),
    ("orl", "opr", "INTEGER"),
    ("orl", "fbfl", "INTEGER NOT NULL DEFAULT 0"),                                                # 4.9 user locations on the user
    *partyspec.upgrade_columns(),                                         # 4.7 full third party
    ("dcs", "msub", "TEXT"),                                                # 4.8 email texts
    ("dcs", "mbod", "TEXT"),
    ("inh", "mst", "TEXT"),                                                 # 4.6 three-way match
    ("inh", "mvar", "REAL"),
    ("inh", "mrsn", "TEXT"),
    ("inh", "musr", "INTEGER REFERENCES usr(id)"),
    ("inh", "mdat", "TEXT"),
    ("loc", "fpick", "INTEGER NOT NULL DEFAULT 0 CHECK (fpick IN (0,1))"),   # 4.5 picking
    ("orl", "fhold", "INTEGER NOT NULL DEFAULT 0 CHECK (fhold IN (0,1))"),
    ("orl", "hold", "TEXT"),
    ("mvl", "bin2", "TEXT"),
    ("mvh", "rate", "REAL"),
    ("mvl", "fcan", "INTEGER NOT NULL DEFAULT 0 CHECK (fcan IN (0,1))"),
    ("trd", "minv", "REAL"),
    ("trd", "fact", "INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1))"),
    ("orh", "note", "TEXT"),
    ("orh", "fovr", "INTEGER NOT NULL DEFAULT 0 CHECK (fovr IN (0,1))"),
    ("inh", "own", "INTEGER REFERENCES trd(id)"),
    ("inh", "rate", "REAL"),
    ("inh", "note", "TEXT"),
    ("psu", "moq", "REAL"),
    ("psu", "mult", "REAL"),
    ("orh", "cre", "INTEGER REFERENCES usr(id)"),
    ("mvh", "cre", "INTEGER REFERENCES usr(id)"),
    ("inh", "cre", "INTEGER REFERENCES usr(id)"),
    # Document numbers. UNIQUE cannot be added by ALTER, so the uniqueness
    # comes from an index in schema.sql instead (it allows many NULLs, which
    # is what an un-numbered old row needs).
    ("mvh", "num", "TEXT"),
    ("inh", "num", "TEXT"),
    ("orh", "loc", "INTEGER REFERENCES loc(id)"),
    ("cur", "sym", "TEXT"),
    # 3.4 — pricing, VAT, units, landed cost corrections, home location
    ("par", "vcls", "TEXT"),
    ("par", "ptyp", "TEXT"),
    ("trd", "vreg", "TEXT"),
    ("trd", "vatn", "TEXT"),
    ("trd", "disc", "REAL"),
    ("trd", "cmon", "INTEGER"),
    ("orh", "vreg", "TEXT"),
    ("mvl", "cadj", "REAL"),
    ("usr", "dloc", "INTEGER REFERENCES loc(id)"),
    ("cod", "num", "REAL"),
    ("cod", "ref", "TEXT"),
    # 3.5 — customer invoices, credit notes, return reasons
    ("trd", "pday", "INTEGER"),
    ("par", "dsrc", "TEXT"),
    # 3.6 — customer status, paid invoices
    ("trd", "cst", "TEXT"),
    ("trd", "cstr", "TEXT"),
    ("trd", "cstd", "TEXT"),
    ("trd", "cstu", "INTEGER REFERENCES usr(id)"),
    ("inh", "fpay", "INTEGER NOT NULL DEFAULT 0 CHECK (fpay IN (0,1))"),
    ("inh", "dpay", "TEXT"),
    ("inh", "pref", "TEXT"),
    ("inh", "pusr", "INTEGER REFERENCES usr(id)"),
    ("mvh", "rret", "TEXT"),
    ("mvh", "lnk", "INTEGER REFERENCES mvh(id)"),
    ("inh", "orh", "INTEGER REFERENCES orh(id)"),
    ("inh", "src", "INTEGER REFERENCES inh(id)"),
    ("inh", "rmv", "INTEGER REFERENCES mvh(id)"),
    ("inl", "orl", "INTEGER REFERENCES orl(id)"),
    ("inl", "ltyp", "TEXT"),
    ("inl", "txt", "TEXT"),
    ("inl", "disc", "REAL"),
    ("inl", "vrat", "REAL"),
    # 3.9 — stock status, goods in transit
    ("stk", "sts", "TEXT NOT NULL DEFAULT 'OK'"),
    ("mvl", "sts", "TEXT"),
    ("mvl", "sts2", "TEXT"),
    ("mvl", "src", "INTEGER REFERENCES mvl(id)"),
    ("mvh", "deta", "TEXT"),
    # 4.0 — date + time on documents, stock counts
    ("mvh", "dcre", "TEXT"),
    ("mvh", "cnh", "INTEGER REFERENCES cnh(id)"),
    ("orh", "dcre", "TEXT"),
    ("inh", "dcre", "TEXT"),
    ("stk", "dcnt", "TEXT"),
    ("cnh", "fzero", "INTEGER NOT NULL DEFAULT 0 CHECK (fzero IN (0,1))"),
    # 4.1 — purchase units
    ("psu", "puni", "TEXT"),
    ("psu", "pfac", "REAL CHECK (pfac IS NULL OR pfac > 0)"),
    ("orl", "puni", "TEXT"),
    ("orl", "pfac", "REAL"),
    ("orl", "pprc", "REAL"),
    # 5.1 — the ERPNext connector (erpnext.py)
    ("jeh", "erp", "TEXT"),                                                 # the ERPNext Journal Entry it became
    ("jeh", "erpd", "TEXT"),
    ("jeh", "erpe", "TEXT"),
    ("trd", "erpc", "TEXT"),                                                # its ERPNext Customer
    ("trd", "erps", "TEXT"),                                                # its ERPNext Supplier
    ("inh", "perp", "INTEGER NOT NULL DEFAULT 0 CHECK (perp IN (0,1))"),    # ticked paid by ERPNext (not by hand)
    ("inh", "eout", "REAL"),                                                # still to pay according to ERPNext
    ("inh", "echk", "TEXT"),                                                # when ERPNext was last read for it
    ("inh", "vat", "REAL"),                                                 # SI / CN / CI: the VAT on their invoice (5.1)
    ("inh", "vatc", "REAL"),                                                # the VAT calculated when it was entered
    ("trd", "mrg", "INTEGER REFERENCES trd(id)"),                           # merged into this third party (5.1)
    ("orh", "otyp", "TEXT"),                                                # 5.2 PO: S stock order · E emergency
    ("orl", "peg", "INTEGER REFERENCES orl(id)"),                           # 5.2 emergency PO line: the SO line it is for
    ("prc", "qmin", "REAL CHECK (qmin IS NULL OR qmin > 0)"),               # 5.3 quantity break: from this quantity on
    ("inl", "sdif", "REAL"),                                                # 5.3 subcontract invoice line: invoiced - absorbed (base)
    ("inl", "spst", "TEXT"),
    ("mcf", "msub", "INTEGER REFERENCES mvh(id)"),                          # 5.3 the issue at the subcontractor's it posted                                                # 5.3 where that difference goes: WIP (MO open) / VAR
]

# Codes with a numeric / text attribute (cod.num, cod.ref), added after 3.3.
#   dom, code, name, des, sort, flog, num, ref
UPGRADE_CODES_ATTR = [
    ("cod.dom", "vat.cls", "VAT classes", "VAT rate per class of goods (Number = rate %)", 4, 1, None, None),
    ("cod.dom", "orl.fee", "Fee types", "Fees sold on a quotation / order (Number = default amount, "
     "Text = VAT class)", 5, 1, None, None),
    ("cod.dom", "par.uni", "Units", "Units of measure (Number = decimals allowed: 0 = whole units only)",
     6, 1, None, None),
    ("cod.dom", "trd.vreg", "VAT regimes", "Fixed by the software — labels editable", 20, 1, None, None),
    ("cod.dom", "orl.ltyp", "Line types", "Fixed by the software — labels editable", 21, 1, None, None),
    ("cod.dom", "prc.base", "Price bases", "Fixed by the software — labels editable", 22, 1, None, None),
    ("cod.dom", "par.ptyp", "Part types", "Fixed by the software — labels editable", 23, 1, None, None),
    ("vat.cls", "STD", "Standard rate", "Most goods and services", 1, 0, 23, None),
    ("vat.cls", "RED", "Reduced rate", "e.g. some fuels, building services", 2, 0, 13.5, None),
    ("vat.cls", "SRD", "Second reduced rate", "e.g. hospitality, newspapers", 3, 0, 9, None),
    ("vat.cls", "ZER", "Zero rate", "Zero-rated goods", 4, 0, 0, None),
    ("vat.cls", "EXE", "Exempt", "Outside the scope of VAT", 5, 0, 0, None),
    ("trd.vreg", "DOM", "Domestic", "VAT charged at the rate of each line", 1, 1, None, None),
    ("trd.vreg", "EU", "EU business (reverse charge)", "0% — the customer accounts for the VAT; "
     "their VAT number is required", 2, 1, None, None),
    ("trd.vreg", "EXP", "Export outside the EU", "0% — goods leave the EU", 3, 1, None, None),
    ("orl.ltyp", "P", "Part", "A part: quantity, price, stock, delivery", 1, 1, None, None),
    ("orl.ltyp", "F", "Fee", "Transport, handling... — no stock, invoiced with the order", 2, 1, None, None),
    ("orl.ltyp", "D", "Discount", "A % of the document or a fixed amount, before VAT", 3, 1, None, None),
    ("orl.ltyp", "T", "Text", "A comment printed on the document", 4, 1, None, None),
    ("orl.ltyp", "K", "Kit", "Heads the lines of a kit; the money is on its lines", 5, 1, None, None),
    ("par.ptyp", "K", "Kit", "Sold as a set: its bill of materials is the content, its routing the labour", 4, 1, None, None),
    ("cod.dom", "par.kprt", "Kit printing", "Fixed by the software — labels editable", 40, 1, None, None),
    ("par.kprt", "K", "Kit line only", "The customer sees the kit and its price", 1, 1, None, None),
    ("par.kprt", "KC", "Kit and its components", "The kit and its price, the components listed without prices", 2, 1, None, None),
    ("par.kprt", "C", "Components only", "Only the components, each with its price", 3, 1, None, None),
    ("cod.dom", "par.kprc", "Kit pricing", "Fixed by the software — labels editable", 41, 1, None, None),
    ("par.kprc", "FLAT", "Flat rate", "The kit's own price, spread over its lines", 1, 1, None, None),
    ("par.kprc", "SUM", "Sum of its lines", "Each line at its normal price", 2, 1, None, None),
    ("orl.fee", "LAB", "Labour", "Labour of a kit (hours x the labour type's selling rate)", 6, 0, None, "STD"),
    ("par.ptyp", "S", "Service", "Bought or sold, never in stock: receiving it confirms it was done", 5, 1, None, None),
    ("cod.dom", "prj.stat", "Project statuses", "Fixed by the software — labels editable", 42, 1, None, None),
    ("prj.stat", "OPEN", "Open", "Lines can be added to it", 1, 1, None, None),
    ("prj.stat", "CLOSED", "Closed", "Finished: no new line, the figures stay", 2, 1, None, None),
    ("prj.stat", "CANCELLED", "Cancelled", "Dropped", 3, 1, None, None),
    ("orl.fee", "TR", "Transport", "Delivery to the customer", 1, 0, None, "STD"),
    ("orl.fee", "HA", "Handling", "Preparation, handling", 2, 0, None, "STD"),
    ("orl.fee", "PK", "Packing", "Packaging, pallets", 3, 0, None, "STD"),
    ("orl.fee", "UR", "Urgent delivery", "Express surcharge", 4, 0, None, "STD"),
    ("orl.fee", "SUB", "Subcontracting", "An operation of a manufacturing order done by a subcontractor", 5, 0, None, "STD"),
    ("cod.dom", "acc.fam", "Account families", "What a part, fee type or cost type is for the accounts: the posting "
     "rules (Parameters > Finance) turn family + flow + department + VAT regime into the account", 44, 1, None, None),
    ("acc.fam", "GOODS", "Goods", "Parts bought and resold", 1, 0, None, None),
    ("acc.fam", "MADE", "Manufactured goods", "Parts made in-house", 2, 0, None, None),
    ("acc.fam", "KIT", "Kits", "Kits sold as a set", 3, 0, None, None),
    ("acc.fam", "SERVICE", "Services and labour", "Services, labour, interventions", 4, 0, None, None),
    ("acc.fam", "FEE", "Fees and carriage", "Transport, handling, packing… charged to customers", 5, 0, None, None),
    ("acc.fam", "SUBCON", "Subcontracting", "Work done by subcontractors and inspection bodies", 6, 0, None, None),
    ("acc.fam", "RENTAL", "Equipment rental", "Rented equipment", 7, 0, None, None),
    ("acc.fam", "FREIGHT", "Freight and duties in", "Freight, customs, insurance on purchases", 8, 0, None, None),
    ("cod.dom", "acc.flow", "Accounting flows", "Fixed by the software — labels editable", 45, 1, None, None),
    ("acc.flow", "SALE", "Sales", "Revenue of an invoice line", 1, 1, None, None),
    ("acc.flow", "SDISC", "Sales discount", "A document discount on an invoice", 2, 1, None, None),
    ("acc.flow", "DEBTOR", "Debtors control", "What the customer owes (with VAT)", 3, 1, None, None),
    ("acc.flow", "CREDITOR", "Creditors control", "What is owed to the supplier (with VAT)", 4, 1, None, None),
    ("acc.flow", "COGS", "Cost of sales", "Value of what was delivered", 5, 1, None, None),
    ("acc.flow", "STOCK", "Stock", "Stock value", 6, 1, None, None),
    ("acc.flow", "GRNI", "Goods received not invoiced", "Received at the PO price, cleared by the supplier invoice", 7, 1, None, None),
    ("acc.flow", "PPV", "Purchase price variance", "Supplier invoice price minus the PO price", 8, 1, None, None),
    ("acc.flow", "LANDED", "Landed cost accrual", "Freight / duties estimated at receipt (coefficient), cleared by the cost invoices", 9, 1, None, None),
    ("acc.flow", "PUR", "Purchases (periodic)", "Supplier invoice lines when stock is not followed in the books", 10, 1, None, None),
    ("acc.flow", "PURSRV", "Services and expenses bought", "Services received, cost invoices not on a receipt", 11, 1, None, None),
    ("acc.flow", "ADJ", "Stock adjustments", "Adjustments and stock counts", 12, 1, None, None),
    ("acc.flow", "OPEN", "Opening balance", "Stock brought in at the start", 13, 1, None, None),
    ("acc.flow", "WIP", "Work in progress", "Manufacturing orders: components, labour and machine in, made parts out", 14, 1, None, None),
    ("acc.flow", "LABABS", "Labour absorbed", "Labour put on orders and interventions at the labour rates", 15, 1, None, None),
    ("acc.flow", "MACHABS", "Machine and subcontracting absorbed", "Machine, subcontracting and rental put on orders", 16, 1, None, None),
    ("acc.flow", "MFGVAR", "Manufacturing variance", "What an MO cost more (or less) than planned, when it cannot go on the stock", 17, 1, None, None),
    ("acc.flow", "INTERCO", "Intercompany", "Transfers between own companies", 18, 1, None, None),
    ("acc.flow", "ROUND", "Rounding", "Cents left by currency conversion", 19, 1, None, None),
    ("orl.fee", "RNT", "Equipment rental", "Days of a rented equipment (Manufacturing > Equipment rentals)", 7, 0, None, "STD"),
    ("orl.fee", "RNX", "Rental extra", "Damage, over-usage… of a rented equipment, charged to the MO where it happened", 8, 0, None, "STD"),
    ("cod.dom", "rnt.rsn", "Rental extension reasons", "Why a rental was kept longer — decides who pays the extra days "
     "(Text: MO = the MO chosen, ALL = shared by hours, SUP = claimed from the supplier)", 43, 1, None, None),
    ("rnt.rsn", "MO", "Problem on an MO", "Rework, scrap, a quality issue on one order", 1, 0, None, "MO"),
    ("rnt.rsn", "MAT", "Material late", "A component arrived late for one order", 2, 0, None, "MO"),
    ("rnt.rsn", "CUS", "Customer change", "The customer changed one order — billable on its project", 3, 0, None, "MO"),
    ("rnt.rsn", "ABS", "Absence / capacity", "Illness, holiday, short-staffed — nobody's order", 4, 0, None, "ALL"),
    ("rnt.rsn", "EQP", "Equipment problem", "Delivered late, broken or not as ordered — claimed from the rental company",
     5, 0, None, "SUP"),
    ("rnt.rsn", "OTH", "Other", "Shared by hours", 6, 0, None, "ALL"),
    ("prc.base", "PP", "Purchase price", "Default supplier's price", 1, 1, None, None),
    ("prc.base", "LC", "Landed cost", "Purchase price x supplier coefficient", 2, 1, None, None),
    ("prc.base", "WAP", "Weighted average cost", "Average cost of the stock in the warehouse", 3, 1, None, None),
    ("prc.base", "MC", "Manufacturing cost", "Materials + labour of the part (with manufacturing, V2)",
     4, 1, None, None),
    ("prc.base", "FIX", "Fixed price", "A price typed on the line: a part's list price, a customer price, a supplier price", 5, 1, None, None),
    ("par.ptyp", "B", "Bought", "Bought from a supplier", 1, 1, None, None),
    ("par.ptyp", "M", "Made", "Made in-house (manufacturing, V2)", 2, 1, None, None),
    ("par.ptyp", "BM", "Bought and made", "Bought finished from a supplier and made in-house; the default "
     "source says which comes first", 3, 1, None, None),
    ("cod.dom", "mvh.rret", "Return reasons", "Fixed by the software — labels editable", 24, 1, None, None),
    ("mvh.rret", "EX", "Exchange (damaged)", "Damaged part comes back as Damaged stock, a new one goes out "
     "on the same order line — no money", 1, 1, None, None),
    ("mvh.rret", "WP", "Wrong part", "Back in stock, credited if invoiced; the right part is added to the order",
     2, 1, None, None),
    ("mvh.rret", "RF", "Refund", "Back in stock, credited if invoiced", 3, 1, None, None),
    ("cod.dom", "trd.cst", "Customer status", "Fixed by the software — labels editable", 25, 1, None, None),
    ("trd.cst", "G", "Green — no problem", "Orders and deliveries as usual", 1, 1, None, None),
    ("trd.cst", "O", "Orange — be careful", "Warning on quotes, orders and deliveries", 2, 1, None, None),
    ("trd.cst", "R", "Red — blocked", "No order confirmed and no delivery until the status changes", 3, 1, None, None),
    ("cod.dom", "stk.sts", "Stock statuses", "Fixed by the software — labels editable", 26, 1, None, None),
    ("stk.sts", "OK", "Usable", "On the shelf, can be sold and picked", 1, 1, None, None),
    ("stk.sts", "DM", "Damaged", "Kept apart (e.g. back from a customer), waiting to go back to the supplier "
     "or to be scrapped", 2, 1, None, None),
    ("stk.sts", "QT", "Quarantine", "Waiting for an inspection or a decision", 3, 1, None, None),
    ("stk.sts", "BL", "Blocked", "Here but not to be used (reserved for a job, dispute...)", 4, 1, None, None),
    ("stk.sts", "IT", "In transit", "Invoiced by the supplier and on its way; arrives with an arrival",
     5, 1, None, None),
    ("inh.type", "CC", "Customer credit note", "Credit to a customer: returned goods or a cancelled invoice",
     5, 1, None, None),
    # 5.2 — lost sales (Number 1 = counts as demand for the companies that tick it)
    ("cod.dom", "lsl.rsn", "Lost sale reasons", "Why a customer did not buy (Number 1 = it was real demand: counted in "
     "the usage of the companies that tick 'Lost sales count as demand')", 46, 1, None, None),
    ("lsl.rsn", "NS", "No stock", "We did not have it on the shelf", 1, 0, 1, None),
    ("lsl.rsn", "LT", "Delivery too long", "We could get it, not soon enough", 2, 0, 1, None),
    ("lsl.rsn", "NC", "Not stocked / not in our parts", "We do not carry it", 3, 0, 1, None),
    ("lsl.rsn", "AR", "Alternative refused", "We offered an equivalent, the customer said no", 4, 0, 1, None),
    ("lsl.rsn", "PR", "Price", "Too dear for the customer", 5, 0, 0, None),
    ("lsl.rsn", "QX", "Quotation expired", "No answer from the customer (proposed when a quotation expires)", 6, 0, 0, None),
    ("lsl.rsn", "OT", "Other", "", 7, 0, 0, None),
    # 5.2 — stock vs emergency purchase orders
    ("cod.dom", "orh.otyp", "Purchase order types", "Fixed by the software — labels editable", 47, 1, None, None),
    ("orh.otyp", "S", "Stock order", "Restocking: normal lead time and price, what the reorder makes", 1, 1, None, None),
    ("orh.otyp", "E", "Emergency order", "A customer is waiting: the supplier's emergency lead time and surcharge; "
     "the goods are held for that customer's order line", 2, 1, None, None),
]

# General settings and their defaults (table cfg).
CFG_DEFAULTS = {
    "coef.months": "12",      # supplier coefficient: months of receipts it is worked out on
    # Stock counts (Parameters > General > Stock counts)
    "cnt.post": "3",          # CNT level needed to post a count: 2 or 3
    "cnt.sts": "OK,DM,QT,BL", # stock statuses counted by default (never IT, in transit)
    "cnt.book.L": "0",        # legal count sheets print the book qty (0 = blind)
    "cnt.book.Q": "1",        # quick count sheets print the book qty
    "cnt.zero.L": "0",        # legal counts include lines at 0 (bins emptied)
    "cnt.zero.Q": "1",        # quick counts include lines at 0 (the parts asked for, everywhere)
    "cnt.sort": "BIN",        # sheet order: BIN or SKU (part number A-Z)
    "cnt.tolp": "5",          # recount when the variance is over this % of the book qty...
    "cnt.tolv": "50",         # ... or over this value; empty = not used
    "cnt.lines": "40",        # lines per sheet when a count is split every N lines
    # Change log (Parameters > Admin)
    "log.days": "",           # days the change log is kept; empty = forever
    # Reports (Parameters > General)
    "rpt.screen": "500",
    # Three-way match of supplier invoices (Parameters > General)
    "inv.tolp": "2",          # unit price off the PO price by more than this % blocks the invoice
    "inv.tolv": "10",         # total price variance of an invoice over this amount blocks it
    "inv.auto": "1",          # each receipt makes its invoice to receive (at PO prices)      # report lines shown on screen; Excel always has every line
}

# Codes added after v2 (inserted if missing; existing labels are never overwritten).
UPGRADE_CODES = [
    ("mvh.type", "AI", "Adjustment in", "Stock + , count surplus, found stock (reason required)", 5, 1),
    ("mvh.type", "AO", "Adjustment out", "Stock - , count shortage, damage, loss (reason required)", 6, 1),
    ("mvh.type", "TR", "Transfer", "Stock moved between locations / bins, same owner", 7, 1),
    ("mvh.type", "OB", "Opening balance", "The stock the system started with, so every stock row traces to a document", 8, 1),
    ("prm.dom", "PAR", "Parts and stock", "Look up parts, see stock and part details", 1, 1),
    ("prm.dom", "PSU", "Part suppliers", "Supplier references, prices, packaging", 2, 1),
    ("prm.dom", "RES", "Reorder rules", "The restocking rule of a part at a location", 3, 1),
    ("prm.dom", "REO", "Reordering", "Run the reorder and turn it into draft orders", 4, 1),
    ("prm.dom", "PO", "Purchase orders", "Orders to suppliers (level 3 = send below the supplier minimum)", 5, 1),
    ("prm.dom", "RCV", "Receipts and returns", "Receive and return goods (level 3 = cancel a receipt line)", 6, 1),
    ("prm.dom", "MOV", "Stock movements", "Adjustments and transfers", 7, 1),
    ("prm.dom", "INV", "Invoices", "Supplier, credit and cost invoices (level 3 = delete)", 8, 1),
    ("prm.dom", "SAL", "Sales", "Quotations and sales orders (level 3 = cancel)", 12, 1),
    ("prm.dom", "DEL", "Deliveries", "Deliver goods and take customer returns", 13, 1),
    ("prm.dom", "TRD", "Third parties", "Companies and their locations (level 3 = delete)", 9, 1),
    ("prm.dom", "USR", "Users", "Users, profiles and permissions", 10, 1),
    ("prm.dom", "SET", "Settings", "Codebook and general settings", 11, 1),
    ("prm.dom", "MFG", "Manufacturing", "Bills of materials, routings and manufacturing orders "
     "(level 3 = release and make obsolete)", 15, 1),
    ("prm.dom", "FIN", "Finance", "Accounts, posting rules, journal and exports to the accounting "
     "(level 2 = post and export, 3 = close a period, 9 = the chart and rules)", 17, 1),
    ("prm.dom", "SOP", "S&OP", "Sales and operations planning: demand and supply plans, scenarios, decisions "
     "(level 3 = choose the official plan)", 16, 1),
    ("par.trk", "L", "Lot number", "Batches: many pieces share a number (and maybe an expiry date)", 1, 1),
    ("par.trk", "S", "Serial number", "One number per piece", 2, 1),
    ("sopd.stat", "OPEN", "Open", "Decided, not done yet", 1, 1),
    ("sopd.stat", "DONE", "Done", "Carried out", 2, 1),
    ("sopd.stat", "DROPPED", "Dropped", "Not carried out after all", 3, 1),
    ("prm.lvl", "0", "None", "Cannot open this part of the software", 0, 1),
    ("prm.lvl", "1", "Read", "Can look, cannot change anything", 1, 1),
    ("prm.lvl", "2", "Create and edit", "Normal day-to-day work", 2, 1),
    ("prm.lvl", "3", "Approve and override", "Can force, cancel and delete", 3, 1),
    ("prm.lvl", "9", "Administrator", "Everything, including the settings", 9, 1),
    # The codebook describes itself: one row per code list, so a new list shows
    # up on the Codes screen with a proper name instead of a raw domain.
    ("orh.stat.QO", "DRAFT", "Draft", "Being prepared", 1, 1),
    ("orh.stat.QO", "SENT", "Sent", "With the customer", 2, 1),
    ("orh.stat.QO", "ACCEPTED", "Accepted", "Turned into a sales order", 3, 1),
    ("orh.stat.QO", "REJECTED", "Rejected", "The customer said no", 4, 1),
    ("orh.stat.QO", "EXPIRED", "Expired", "Past its validity date", 5, 1),
    ("orh.stat.SO", "DRAFT", "Draft", "Created, fully editable", 1, 1),
    ("orh.stat.SO", "CONFIRMED", "Confirmed", "Owed to the customer; stock is reserved", 2, 1),
    ("orh.stat.SO", "PARTIAL", "Partially delivered", "Some delivered, lines still open", 3, 1),
    ("orh.stat.SO", "CLOSED", "Closed", "All lines delivered or closed short", 4, 1),
    ("orh.stat.SO", "CANCELLED", "Cancelled", "Cancelled before any delivery", 5, 1),
    ("orh.stat.MO", "DRAFT", "Planned", "Planned, editable: quantity, dates, revisions", 1, 1),
    ("orh.stat.MO", "CONFIRMED", "Released", "Released to the shop: components can be picked", 2, 1),
    ("orh.stat.MO", "PARTIAL", "In progress", "Components issued or quantities reported", 3, 1),
    ("orh.stat.MO", "CLOSED", "Closed", "Finished: actual cost settled", 4, 1),
    ("orh.stat.MO", "CANCELLED", "Cancelled", "Cancelled before anything moved", 5, 1),
    ("cod.dom", "orh.stat.MO", "Manufacturing order statuses", "Fixed by the software - labels editable", 20, 1),
    ("orh.type", "QO", "Quotation", "A price offered to a customer", 4, 1),
    ("cod.dom", "orh.stat.QO", "Quotation statuses", "Fixed by the software - labels editable", 18, 1),
    ("cod.dom", "orh.stat.SO", "Sales order statuses", "Fixed by the software - labels editable", 19, 1),
    ("cod.dom", "par.brd", "Brands", "Part brands. A brand can carry its own suppliers.", 1, 1),
    ("cod.dom", "loc.type", "Location types", "What a location is: warehouse, ship-to, consignment...", 2, 1),
    ("cod.dom", "inl.ctype", "Cost types", "Freight, customs, insurance and other invoiced costs", 3, 1),
    ("cod.dom", "trd.role", "Third party roles", "Fixed by the software — labels editable", 10, 1),
    ("cod.dom", "res.res", "Reorder rules", "Fixed by the software — labels editable", 11, 1),
    ("cod.dom", "orh.type", "Order types", "Fixed by the software — labels editable", 12, 1),
    ("cod.dom", "orh.stat.PO", "Purchase order statuses", "Fixed by the software — labels editable", 13, 1),
    ("cod.dom", "mvh.type", "Movement types", "Fixed by the software — labels editable", 14, 1),
    ("cod.dom", "inh.type", "Invoice types", "Fixed by the software — labels editable", 15, 1),
    ("cod.dom", "prm.dom", "Permission areas", "Fixed by the software — labels editable", 16, 1),
    ("cod.dom", "prm.lvl", "Permission levels", "Fixed by the software — labels editable", 17, 1),
    # 4.0 — stock counts
    ("prm.dom", "CNT", "Stock counts", "Legal and quick counts: create and enter (level 2), post (level set in "
     "Parameters > General), fill every line with the book qty for testing (level 9)", 14, 1),
    # 4.2 — change log
    ("prm.dom", "LOG", "Change log", "Who changed what: Parameters > Admin and the History tabs (level 1 = read, "
     "level 3 = set how long the log is kept)", 15, 1),
    # 4.3 — reports
    ("prm.dom", "RPT", "Reports", "Run reports (1), create and edit your own (2), edit or delete anyone's (3)", 16, 1),
    ("cod.dom", "cnh.type", "Count types", "Fixed by the software — labels editable", 27, 1),
    ("cod.dom", "cnh.stat", "Count statuses", "Fixed by the software — labels editable", 28, 1),
    ("cod.dom", "cnl.rsn", "Count variance reasons", "Why a counted qty differs from the book. Wrong bin is "
     "used by the software (a transfer instead of in + out); add your own", 29, 1),
    ("cnh.type", "L", "Legal inventory", "Whole locations, or rolling counts by ABC / last counted — "
     "locked once posted", 1, 1),
    ("cnh.type", "Q", "Quick count", "A bin, or a few parts, to check", 2, 1),
    ("cnh.stat", "OPEN", "Open", "Being counted — sheets printed, counts entered", 1, 1),
    ("cnh.stat", "POSTED", "Posted", "Variances posted as movements; locked", 2, 1),
    ("cnh.stat", "CANCELLED", "Cancelled", "Dropped before posting; no effect on stock", 3, 1),
    ("cnl.rsn", "WB", "Wrong bin", "Short in one bin, over in another: posted as a bin transfer", 1, 1),
    ("cnl.rsn", "MC", "Previous miscount", "The last count or the opening stock was wrong", 2, 0),
    ("cnl.rsn", "RE", "Receiving error", "Wrong qty or part received / booked", 3, 0),
    ("cnl.rsn", "PE", "Picking / delivery error", "Wrong qty or part picked or delivered", 4, 0),
    ("cnl.rsn", "DM", "Damaged / scrapped", "Found damaged and thrown away", 5, 0),
    ("cnl.rsn", "LS", "Loss / theft", "Missing, no explanation found but loss", 6, 0),
    ("cnl.rsn", "FD", "Found", "Stock found that the system did not know", 7, 0),
    ("cnl.rsn", "UN", "Unknown", "No explanation found", 8, 0),
]


def _table_sql(conn, name):
    r = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return r[0] if r else ""


def _rebuild_table(conn, name):
    """SQLite cannot alter a CHECK constraint, so widening one (a new movement
    type, a new order status) means rebuilding the table with the definition
    from schema.sql, keeping every row and every id."""
    schema = (Path(__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")
    start = schema.index(f"CREATE TABLE IF NOT EXISTS {name} (")
    end = schema.index("\n);", start) + 3          # the closing ");" on its own line
    ddl = schema[start:end].replace(f"IF NOT EXISTS {name} (", f"{name}_new (")
    old_cols = [r[1] for r in conn.execute(f"PRAGMA table_info({name})")]
    new_cols = [l.split()[0] for l in ddl.splitlines()[1:] if l.strip() and l.strip()[0].isalpha()]
    keep = [c for c in old_cols if c in new_cols]
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    try:
        _rebuild_steps(conn, name, ddl, keep)
    except Exception:
        conn.execute("ROLLBACK")
        conn.execute("PRAGMA foreign_keys = ON")
        raise
    conn.execute("COMMIT")
    conn.execute("PRAGMA foreign_keys = ON")


def _rebuild_steps(conn, name, ddl, keep):
    for (v,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'view'").fetchall():
        conn.execute(f"DROP VIEW {v}")      # recreated from views.sql right after
    conn.execute(ddl)
    cols = ", ".join(keep)
    conn.execute(f"INSERT INTO {name}_new ({cols}) SELECT {cols} FROM {name}")
    conn.execute(f"DROP TABLE {name}")
    conn.execute(f"ALTER TABLE {name}_new RENAME TO {name}")
    bad = conn.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise RuntimeError(f"{name} upgrade aborted, foreign key problems: {bad[:5]}")


def _rename_tables(conn):
    """4.9 — table renames, before anything else looks at the tables:
    cal (cost allocation) becomes coa, then mcal (the manufacturing working
    calendar) becomes cal, a calendar any module can use. Rows, ids,
    foreign keys and indexes move with the table; the audit log follows."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    cal_cols = [r[1] for r in conn.execute("PRAGMA table_info(cal)")] if "cal" in have else []
    old_cal = "inl" in cal_cols                  # cal is still the cost allocation
    if not old_cal and "mcal" not in have:
        return                                   # already done, or a brand-new database
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    try:
        for (v,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'view'").fetchall():
            conn.execute(f"DROP VIEW {v}")       # recreated from views.sql at the end of run()
        # An empty coa next to the old cal: created by a start that ran the new
        # schema.sql before this step existed. It holds nothing; the old cal wins.
        if old_cal and "coa" in have:
            if conn.execute("SELECT COUNT(*) FROM coa").fetchone()[0]:
                raise RuntimeError("Both cal (cost allocation) and coa hold rows: fix by hand before starting")
            conn.execute("DROP TABLE coa")
        if not old_cal and "cal" in have and "mcal" in have:
            if conn.execute("SELECT COUNT(*) FROM cal").fetchone()[0]:
                raise RuntimeError("Both cal and mcal hold calendar rows: fix by hand before starting")
            conn.execute("DROP TABLE cal")           # same story for an empty new cal
        if old_cal:
            conn.execute("ALTER TABLE cal RENAME TO coa")
            conn.execute("DROP INDEX IF EXISTS idx_cal_mvl")   # schema.sql now has idx_coa_mvl
            conn.execute("UPDATE log SET tbl = 'coa' WHERE tbl = 'cal'")
        if "mcal" in have:
            conn.execute("ALTER TABLE mcal RENAME TO cal")
            conn.execute("UPDATE log SET tbl = 'cal' WHERE tbl = 'mcal'")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _ensure_tables(conn):
    """Create any table schema.sql describes and the database does not have yet,
    so a whole new table (users, permissions, ...) appears on its own when the
    app is updated. Existing tables are never touched here."""
    schema = (Path(__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    marker = "CREATE TABLE IF NOT EXISTS "
    pos = schema.find(marker)
    while pos != -1:
        name = schema[pos + len(marker):].split(None, 1)[0].strip("(")
        end = schema.index("\n);", pos) + 3
        if name not in have:
            conn.execute(schema[pos:end])
        pos = schema.find(marker, end)


def _ensure_starting_codes(conn):
    """The codebook content schema.sql starts with (INSERT OR IGNORE: codes
    already there, and labels someone edited, are left alone). Without it a
    brand-new database would have no location types, movement types..."""
    schema = (Path(__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")
    pos = schema.find("INSERT OR IGNORE INTO cod")
    while pos != -1:
        end = schema.index(";\n", pos) + 1
        conn.execute(schema[pos:end])
        pos = schema.find("INSERT OR IGNORE INTO cod", end)


def _ensure_indexes(conn):
    """Indexes and triggers, after the columns exist — an index on a column
    ALTER TABLE has not added yet would fail."""
    schema = (Path(__file__).resolve().parent / "schema.sql").read_text(encoding="utf-8")
    for line in schema.splitlines():
        if line.startswith(("CREATE INDEX IF NOT EXISTS", "CREATE UNIQUE INDEX IF NOT EXISTS")):
            conn.execute(line.rstrip(";"))
    # Triggers too: they are all IF NOT EXISTS, so this only adds the new ones.
    marker = "CREATE TRIGGER IF NOT EXISTS "
    pos = schema.find(marker)
    while pos != -1:
        end = schema.index("END;", pos) + 4
        conn.execute(schema[pos:end])
        pos = schema.find(marker, end)


# The profiles a brand-new database starts with. The client renames them,
# changes their levels or adds their own; this is only a sensible first day.
FIRST_PROFILES = [
    ("MASTER", "Master", {d: 9 for d in ("PAR", "PSU", "RES", "REO", "PO", "RCV", "MOV", "INV",
                                         "SAL", "DEL", "TRD", "USR", "SET", "CNT", "LOG", "RPT")}),
    ("MANAGER", "Managing", {"PAR": 2, "PSU": 2, "RES": 2, "REO": 2, "PO": 3, "RCV": 3,
                             "MOV": 2, "INV": 3, "SAL": 3, "DEL": 2, "TRD": 2, "USR": 1, "SET": 1, "CNT": 3, "LOG": 1, "RPT": 2}),
    ("USER", "User", {"PAR": 1, "PSU": 1, "RES": 1, "REO": 2, "PO": 2, "RCV": 2,
                      "MOV": 2, "INV": 1, "SAL": 2, "DEL": 2, "TRD": 1, "USR": 0, "SET": 0, "CNT": 2, "LOG": 0, "RPT": 1}),
]
# The first administrator a brand-new database creates. There is no shared
# starter password: a random one is made for each new database, printed once in
# the console that started the app and written to data/FIRST-ADMIN.txt (delete
# that file after the first sign-in). SM_FIRST_PASSWORD sets it instead (tests,
# the demo builder, scripted installs). Either way the account must choose its
# own password at the first sign-in.
FIRST_USER = ("ADMIN", "Administrator", None)
FIRST_NOTE = "FIRST-ADMIN.txt"


def _bootstrap_currencies(conn):
    """A brand-new database gets the euro as its base, so a single-currency
    client never has to think about rates at all."""
    if conn.execute("SELECT COUNT(*) FROM cur").fetchone()[0]:
        return
    # Start from the currencies already typed on the locations, most used first,
    # so the list matches the data instead of adding a currency nobody uses.
    used = [r[0] for r in conn.execute(
        "SELECT cur FROM loc WHERE cur IS NOT NULL AND cur <> '' GROUP BY cur ORDER BY COUNT(*) DESC, cur")]
    used = list(dict.fromkeys(currency.to_iso(c) for c in used)) or ["EUR"]
    for n, code in enumerate(used):
        name, sym = currency.KNOWN.get(code, (code, None))
        conn.execute("INSERT OR IGNORE INTO cur (code, name, sym, rate, fbase, ddat) VALUES (?, ?, ?, 1, ?, ?)",
                     (code, name, sym, 1 if n == 0 else 0,
                      date.today().isoformat() if n == 0 else None))


def _bootstrap_brands(conn):
    """Brand used to be free text on the part. Turn whatever is in there into
    real codes once, so 'ACME', 'Acme' and 'acme ltd' can never again be three
    brands with three different suppliers."""
    if conn.execute("SELECT COUNT(*) FROM cod WHERE dom = 'par.brd'").fetchone()[0]:
        return
    seen = {}
    for (raw,) in conn.execute("SELECT DISTINCT brd FROM par WHERE brd IS NOT NULL AND brd <> ''"):
        code = "".join(raw.upper().split())[:20]      # codes carry no spaces
        seen.setdefault(code, raw)
    for n, (code, raw) in enumerate(sorted(seen.items()), start=1):
        conn.execute("INSERT OR IGNORE INTO cod (dom, code, name, des, sort, fact, flog) "
                     "VALUES ('par.brd', ?, ?, NULL, ?, 1, 0)", (code, raw, n))
        conn.execute("UPDATE par SET brd = ? WHERE upper(replace(brd, ' ', '')) = ?", (code, code))


def _sync_master_profile(conn):
    """A new permission area would otherwise be invisible to everybody,
    including the administrator, because their profile was written before it
    existed. The Master profile always holds every area at the top level."""
    m = conn.execute("SELECT id FROM usr WHERE code = 'MASTER' AND fprf = 1").fetchone()
    if not m:
        return
    for (dom,) in conn.execute("SELECT code FROM cod WHERE dom = 'prm.dom'"):
        conn.execute("INSERT OR IGNORE INTO prm (usr, dom, lvl) VALUES (?, ?, 9)", (m[0], dom))


def _bootstrap_opening_balance(conn):
    """The migration wrote stock straight into stk, so most stock rows have no
    document behind them and nothing can be proved at a date. This writes that
    missing document once: an opening balance per location, holding the stock
    that is NOT explained by the movements already recorded.

    It deliberately does not touch stk — the stock is already right. All it
    does is record where it came from, so the movement history adds up to the
    balance from day one.
    """
    if conn.execute("SELECT COUNT(*) FROM mvh WHERE type = 'OB'").fetchone()[0]:
        return
    if not conn.execute("SELECT COUNT(*) FROM stk").fetchone()[0]:
        return
    # What the movements already account for, per bin.
    moved = {}
    for r in conn.execute(
            "SELECT ml.sku, mh.loc, ml.bin, SUM(CASE WHEN mh.type IN ('RS','RC','AI','MR') THEN ml.qty "
            "WHEN mh.type IN ('DC','RT','AO','MI') THEN -ml.qty ELSE 0 END) AS q "
            "FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh "
            "WHERE ml.fcan = 0 AND mh.type <> 'TR' GROUP BY ml.sku, mh.loc, ml.bin"):
        moved[(r[0], r[1], r[2])] = r[3] or 0
    ddoc = conn.execute("SELECT MIN(dti) FROM stk WHERE dti IS NOT NULL AND dti <> ''").fetchone()[0] \
        or date.today().isoformat()
    made = 0
    for own, loc in conn.execute("SELECT DISTINCT own, loc FROM stk ORDER BY loc, own"):
        rows = []
        for sku, bin_, qty, val in conn.execute(
                "SELECT sku, bin, qty, val FROM stk WHERE own = ? AND loc = ?", (own, loc)):
            opening = round((qty or 0) - moved.get((sku, loc, bin_), 0), units.QDEC)
            # Only stock the movements do not explain; a negative gap (a movement type
            # not counted here) is never written as a quantity below zero.
            if opening > 0.001:
                rows.append((sku, bin_, opening, val))
        if not rows:
            continue
        mvh_id = conn.execute(
            "INSERT INTO mvh (num, type, trd, loc, ddoc, note) VALUES (?, 'OB', ?, ?, ?, ?)",
            (numbering.next_number(conn, "OB"), own, loc, ddoc,
             "Opening balance — the stock the system started with")).lastrowid
        for n, (sku, bin_, qty, val) in enumerate(rows, start=1):
            conn.execute("INSERT INTO mvl (mvh, line, sku, qty, val, bin, finv) VALUES (?, ?, ?, ?, ?, ?, 1)",
                         (mvh_id, n, sku, qty, val, bin_))
        made += 1
    if made:
        print(f"[opening balance] {made} document(s) written, dated {ddoc}")


def _bootstrap_users(conn):
    """An empty user table would lock everybody out, so the first start creates
    the three profiles and the first administrator."""
    import auth
    if conn.execute("SELECT COUNT(*) FROM usr").fetchone()[0]:
        return
    ids = {}
    for code, name, perms in FIRST_PROFILES:
        c = conn.execute("INSERT INTO usr (code, name, fprf, fact) VALUES (?, ?, 1, 1)", (code, name))
        ids[code] = c.lastrowid
        for dom, lvl in perms.items():
            conn.execute("INSERT INTO prm (usr, dom, lvl) VALUES (?, ?, ?)", (ids[code], dom, lvl))
    code, name, surn = FIRST_USER
    pwd = os.environ.get("SM_FIRST_PASSWORD") or secrets.token_urlsafe(9)
    conn.execute("INSERT INTO usr (code, name, surn, fprf, prf, pwd, fact, fchg) "
                 "VALUES (?, ?, ?, 0, ?, ?, 1, 1)",
                 (code, name, surn, ids["MASTER"], auth.hash_password(pwd)))
    if not os.environ.get("SM_FIRST_PASSWORD"):
        msg = (f"First administrator: user code {code}, password {pwd}\n"
               "You must choose your own password at the first sign-in.\n"
               "Delete this file afterwards.\n")
        note = Path(DB_PATH).parent / FIRST_NOTE
        try:
            note.write_text(msg, encoding="utf-8")
        except OSError:
            note = None
        print("\n" + "=" * 60 + "\n  " + msg.replace("\n", "\n  ").rstrip()
              + (f"\n  (also written to {note})" if note else "") + "\n" + "=" * 60 + "\n")
    # No location on purpose (usr.locs empty): the first administrator sees every location,
    # including the ones created after today.


def _link_invoices_to_deliveries(conn):
    """Invoices made from the order (before v3.7) did not say which delivery
    they billed: link their part lines to the deliveries, oldest first, once."""
    rows = conn.execute(
        "SELECT x.id, x.orl, x.qty, h.type, h.src FROM inl x JOIN inh h ON h.id = x.inh "
        "WHERE h.type IN ('CU','CC') AND x.ltyp = 'P' AND x.mvl IS NULL AND x.orl IS NOT NULL "
        "ORDER BY h.id, x.line").fetchall()
    for r in rows:
        if r["type"] == "CC":
            if r["src"]:     # full credit of an invoice: same delivery as the line it cancels
                m = conn.execute("SELECT mvl FROM inl WHERE inh = ? AND orl = ? AND mvl IS NOT NULL",
                                 (r["src"], r["orl"])).fetchone()
                if m:
                    conn.execute("UPDATE inl SET mvl = ? WHERE id = ?", (m[0], r["id"]))
            continue
        for m in conn.execute(
                "SELECT m.id, m.qty FROM mvl m JOIN mvh h ON h.id = m.mvh WHERE m.orl = ? AND h.type = 'DC' "
                "AND h.lnk IS NULL AND m.fcan = 0 ORDER BY h.ddoc, h.id, m.id", (r["orl"],)).fetchall():
            done = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN ih.type = 'CU' THEN x.qty ELSE -x.qty END), 0) FROM inl x "
                "JOIN inh ih ON ih.id = x.inh WHERE x.mvl = ?", (m["id"],)).fetchone()[0]
            if m["qty"] - done > 1e-9:
                conn.execute("UPDATE inl SET mvl = ? WHERE id = ?", (m["id"], r["id"]))
                break


def _merge_picking(conn):
    """4.9 — picking lists move from their own tables (pkh / pkl) into the orders
    (orh / orl, type PK), keeping their numbers, statuses and dates. Once."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "pkh" not in have:
        return
    conn.execute("BEGIN")
    try:
        for h in conn.execute("SELECT k.*, o.trd, o.own FROM pkh k JOIN orh o ON o.id = k.orh ORDER BY k.id").fetchall():
            new = conn.execute(
                "INSERT INTO orh (num, type, stat, trd, own, src, loc, cre, dcrea, dcre, dprt, mvh, note) "
                "VALUES (?, 'PK', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (h["num"], h["stat"], h["trd"], h["own"], h["orh"], h["loc"], h["cre"],
                 (h["dcre"] or "")[:10] or None, h["dcre"], h["dprt"], h["mvh"], h["note"])).lastrowid
            if not h["dcre"]:
                conn.execute("UPDATE orh SET dcrea = date('now') WHERE id = ?", (new,))
            for l in conn.execute("SELECT * FROM pkl WHERE pkh = ? ORDER BY line", (h["id"],)).fetchall():
                conn.execute("INSERT INTO orl (orh, line, ltyp, sku, loc, qty, src, bin, qpk) VALUES (?, ?, 'P', ?, ?, ?, ?, ?, ?)",
                             (new, l["line"], l["sku"], h["loc"], l["qty"], l["orl"], l["bin"], l["qpk"]))
        conn.execute("UPDATE log SET tbl = 'orh' WHERE tbl = 'pkh'")
        conn.execute("DROP TABLE pkl")
        conn.execute("DROP TABLE pkh")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _merge_brand_suppliers(conn):
    """4.9 — the suppliers of a brand move from table bsu onto the brand code
    (cod.sdef = default, cod.ssec = the others). A warehouse-only default has no
    place any more: the default for every warehouse wins, else the first one found,
    and the rest become other suppliers. Once."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "bsu" not in have:
        return
    conn.execute("BEGIN")
    try:
        rows = conn.execute("SELECT brd, trd, loc, fdef FROM bsu ORDER BY brd, fdef DESC, loc IS NOT NULL, id").fetchall()
        by = {}
        for r in rows:
            by.setdefault(r["brd"], []).append(r)
        for brd, rs in by.items():
            d = next((r["trd"] for r in rs if r["fdef"] and r["loc"] is None), None) or \
                next((r["trd"] for r in rs if r["fdef"]), None)
            others = []
            for r in rs:
                if r["trd"] != d and r["trd"] not in others:
                    others.append(r["trd"])
            conn.execute("UPDATE cod SET sdef = ?, ssec = ? WHERE dom = 'par.brd' AND code = ?",
                         (d, ",".join(str(x) for x in others) or None, brd))
        conn.execute("UPDATE log SET tbl = 'cod' WHERE tbl = 'bsu'")
        conn.execute("DROP TABLE bsu")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _merge_user_locations(conn):
    """4.9 — the locations a person works on move from table ulo onto the user
    (usr.locs, location ids separated by ','). No row = every location, as before. Once."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "ulo" not in have:
        return
    conn.execute("BEGIN")
    try:
        for r in conn.execute("SELECT usr, GROUP_CONCAT(loc) AS l FROM (SELECT usr, loc FROM ulo ORDER BY usr, loc) "
                              "GROUP BY usr").fetchall():
            conn.execute("UPDATE usr SET locs = ? WHERE id = ?", (r["l"], r["usr"]))
        conn.execute("UPDATE log SET tbl = 'usr', fld = 'locs' WHERE tbl = 'ulo'")
        conn.execute("DROP TABLE ulo")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _merge_prices(conn):
    """4.9 — one price table. The supplier prices (psu.price / cur) become
    purchase lines of prc (side P, FIX), the part's list price (par.lprc) a sales
    line (side S, FIX, base currency); both valid from always. Then the old
    columns go. Once (it only acts while psu still has its price column)."""
    psu_cols = [r[1] for r in conn.execute("PRAGMA table_info(psu)")]
    par_cols = [r[1] for r in conn.execute("PRAGMA table_info(par)")]
    if "price" not in psu_cols and "lprc" not in par_cols:
        return
    import currency
    base_cur = currency.base_code(conn)
    conn.execute("BEGIN")
    try:
        if "price" in psu_cols:
            conn.execute("INSERT INTO prc (side, sku, trd, base, price, cur) "
                         "SELECT 'P', sku, trd, 'FIX', price, cur FROM psu WHERE price IS NOT NULL ORDER BY id")
        if "lprc" in par_cols:
            conn.execute("INSERT INTO prc (side, sku, base, price, cur) "
                         "SELECT 'S', sku, 'FIX', lprc, ? FROM par WHERE lprc IS NOT NULL ORDER BY sku", (base_cur,))
        conn.execute("UPDATE log SET tbl = 'prc' WHERE (tbl = 'psu' AND fld IN ('price', 'cur')) OR (tbl = 'par' AND fld = 'lprc')")
        if "price" in psu_cols:
            conn.execute("ALTER TABLE psu DROP COLUMN price")
        if "cur" in psu_cols:
            conn.execute("ALTER TABLE psu DROP COLUMN cur")
        if "lprc" in par_cols:
            conn.execute("ALTER TABLE par DROP COLUMN lprc")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def run():
    conn = sqlite3.connect(DB_PATH, isolation_level=None)   # explicit transactions
    conn.row_factory = sqlite3.Row      # the helpers below read columns by name
    try:
        # WAL: a write no longer locks everyone else out of reading, which
        # matters as soon as more than one person is using the software.
        conn.execute("PRAGMA journal_mode = WAL")
        # Renamed tables before anything else, or _ensure_tables would create
        # them empty next to the old ones.
        _rename_tables(conn)
        # Missing tables first: on an empty database that creates everything
        # already up to date, and there is then nothing to rebuild.
        _ensure_tables(conn)
        # Each entry: table, a marker that must appear in its CREATE statement.
        # Missing marker = the table predates a widened CHECK and is rebuilt.
        for table, marker in (("mvh", "'AI'"), ("mvh", "'OB'"), ("orh", "'QO'"), ("orh", "'ACCEPTED'"), ("orh", "'PK'"), ("prc", "'FIX'"), ("mvh", "'MI'"),
                              ("orl", "ltyp"), ("orl", "'K'"), ("inh", "'CC'"),
                              # 3 decimals on quantities (kg to the gram), v4.2
                              ("stk", "ROUND(qty, 3)"), ("orl", "ROUND(qty, 3)"), ("mvl", "ROUND(qty, 3)"),
                              ("cnl", "ROUND(cqt1, 3)"), ("inl", "ROUND(qty, 3)")):
            sql = _table_sql(conn, table)
            if sql and marker not in sql:
                _rebuild_table(conn, table)
                _ensure_tables(conn)      # the rebuild drops the views with it
        for table, col, ddl in UPGRADE_COLUMNS:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        _ensure_indexes(conn)
        _merge_picking(conn)
        _merge_brand_suppliers(conn)
        _merge_user_locations(conn)
        _ensure_starting_codes(conn)
        conn.executemany("INSERT OR IGNORE INTO cod (dom, code, name, des, sort, flog) VALUES (?, ?, ?, ?, ?, ?)",
                         UPGRADE_CODES)
        conn.executemany("INSERT OR IGNORE INTO cod (dom, code, name, des, sort, flog, num, ref) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", UPGRADE_CODES_ATTR)
        conn.executemany("INSERT OR IGNORE INTO cfg (key, val) VALUES (?, ?)", list(CFG_DEFAULTS.items()))
        # 4.7 — the code lists of the full third party (data codes: users add their own)
        conn.executemany("INSERT OR IGNORE INTO cod (dom, code, name, des, sort, flog) VALUES ('cod.dom', ?, ?, ?, ?, 1)",
                         partyspec.CODE_DOMAINS)
        conn.executemany("INSERT OR IGNORE INTO cod (dom, code, name, des, sort, flog, num, ref) "
                         "VALUES (?, ?, ?, ?, ?, 0, ?, ?)", partyspec.CODE_SEEDS)
        # Payment days became payment terms: each third party's days -> the matching code, once.
        for r in conn.execute("SELECT id, pday FROM trd WHERE pday IS NOT NULL AND pter IS NULL").fetchall():
            conn.execute("UPDATE trd SET pter = ?, pday = NULL WHERE id = ?", (partyspec.ensure_term(conn, r[1]), r[0]))
        units.bootstrap(conn)
        import finance                                    # 4.9: the Irish chart, rules and VAT codes, once
        finance.seed_ie(conn)
        # Sales lines from before VAT existed get the rate their part and
        # customer would carry today, once (vrat still empty).
        conn.execute("UPDATE orh SET vreg = COALESCE((SELECT vreg FROM trd WHERE trd.id = orh.trd), 'DOM') "
                     "WHERE type IN ('QO','SO') AND vreg IS NULL")
        conn.execute(
            "UPDATE orl SET vcod = COALESCE((SELECT vcls FROM par WHERE par.sku = orl.sku), 'STD'), "
            "vrat = CASE WHEN (SELECT vreg FROM orh WHERE orh.id = orl.orh) IN ('EU','EXP') THEN 0 ELSE "
            "COALESCE((SELECT num FROM cod WHERE dom = 'vat.cls' AND code = "
            "COALESCE((SELECT vcls FROM par WHERE par.sku = orl.sku), 'STD')), 0) END "
            "WHERE vrat IS NULL AND ltyp IN ('P','F') AND orh IN (SELECT id FROM orh WHERE type IN ('QO','SO'))")
        numbering._bootstrap_sequences(conn)
        currency.upgrade_codes(conn)
        _bootstrap_currencies(conn)
        _merge_prices(conn)
        _bootstrap_brands(conn)
        _bootstrap_users(conn)
        _sync_master_profile(conn)
        audit.purge(conn)
        import files
        files.bootstrap(conn)
        import ddmrp
        ddmrp.seed(conn)
        conn.commit()
        reports.seed_standard(conn)
        numbering._backfill_numbers(conn)
        _bootstrap_opening_balance(conn)
        _link_invoices_to_deliveries(conn)
        # The DAMAGED bin of before 3.9 becomes the Damaged status, once.
        conn.execute("UPDATE mvl SET sts = 'DM' WHERE bin = 'DAMAGED' AND sts IS NULL")
        conn.execute("UPDATE stk SET sts = 'DM', bin = NULL WHERE bin = 'DAMAGED'")
        conn.execute("UPDATE cod SET des = replace(des, 'into the DAMAGED bin', 'as Damaged stock') "
                     "WHERE dom = 'mvh.rret' AND code = 'EX'")
        # 4.0 — documents from before date + time: midnight of their date, so
        # they sort before anything created since.
        conn.execute("UPDATE mvh SET dcre = ddoc || ' 00:00:00' WHERE dcre IS NULL")
        conn.execute("UPDATE orh SET dcre = dcrea || ' 00:00:00' WHERE dcre IS NULL")
        conn.execute("UPDATE inh SET dcre = COALESCE(ddoc, date('now')) || ' 00:00:00' WHERE dcre IS NULL")
        # ABC levels typed in lower case ('a', 'd') are the same levels as 'A', 'D'.
        conn.execute("UPDATE par SET lvl = UPPER(TRIM(lvl)) WHERE lvl IS NOT NULL AND lvl <> UPPER(TRIM(lvl))")
        conn.execute("UPDATE par SET lvl = NULL WHERE lvl = ''")
        import partopts                                   # 1.1: builds first named with their whole configuration
        partopts.rename_builds(conn)
        # Views hold no data: recreate them so they always match this code.
        conn.executescript((Path(__file__).resolve().parent / "views.sql").read_text(encoding="utf-8"))
        # Real costs already allocated but not yet carried into stock / margins.
        conn.execute("BEGIN")
        try:
            landed.recompute_all(conn)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


