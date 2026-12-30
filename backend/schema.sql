-- Freyja — schema v2 (V1 purchasing)
-- Field meanings, code lists and naming rules: see
-- "extracted tables and significations.xlsx" (the dictionary).
--
-- Naming: tables 3 letters · fields 3-5 letters · id = technical key
-- (PAR keeps sku) · link field = name of the table it points to ·
-- flags start with f (0/1) · dates start with d (text 'YYYY-MM-DD') ·
-- quantities 2 decimals max, always positive.
--
-- Code lists live in the COD table (end of file).
--   Logic codes (flog = 1): the software acts on them. Fixed list,
--     also enforced by CHECK constraints. Labels/descriptions editable.
--   Data codes (flog = 0): pure labels (loc.type, inl.ctype). Users add,
--     rename or retire them freely; triggers check the value exists in COD.

PRAGMA foreign_keys = ON;

-- ───────────────────────── Master data ─────────────────────────

CREATE TABLE IF NOT EXISTS par (
    sku     TEXT PRIMARY KEY,
    name    TEXT NOT NULL,
    ctg     TEXT,
    brd     TEXT,                    -- brand only (suppliers live in psu)
    des     TEXT,
    sku2    TEXT,                    -- secondary / customer SKU
    uni     TEXT,                    -- data code, cod dom 'par.uni' (num = decimals allowed)
    lvl     TEXT,                    -- ABC level
    vcls    TEXT,                    -- VAT class, cod dom 'vat.cls'; empty = STD
    ptyp    TEXT,                    -- B bought / M made / BM both (cod dom 'par.ptyp'); empty = B
    dsrc    TEXT,                    -- BM: default source B or M (what the reorder proposes first)
    trk     TEXT,                    -- traceability: L lot / S serial number (cod dom 'par.trk'); empty = none
    -- Kit (ptyp K, kits.py): its content is its bill of materials, its labour its routing.
    kprt    TEXT,                    -- printed as K the kit line · KC kit + components · C components only (cod dom 'par.kprt'); empty = K
    kprc    TEXT,                    -- priced FLAT at the kit's own price (flat rate) · SUM of its lines (cod dom 'par.kprc'); empty = FLAT
    kmake   INTEGER NOT NULL DEFAULT 0 CHECK (kmake IN (0,1)),  -- made: an order line of the kit becomes a manufacturing order
    -- Build of a model with options (partopts.py): TITRACK-L-RED comes from TITRACK.
    mdl     TEXT REFERENCES par(sku),   -- the model; empty = an ordinary part
    opts    TEXT,                       -- the choices made (JSON): read the size here, never in the part number
    optp    REAL,                       -- what the choices add to the model's price, base currency
    -- Website (website.py): only what is ticked is ever published, never a component.
    fweb    INTEGER NOT NULL DEFAULT 0 CHECK (fweb IN (0,1)),   -- sold on the website
    wwks    INTEGER,                    -- weeks to deliver, shown on the website
    wpic    TEXT,                       -- its picture (file in data/files/website)
    wmon    INTEGER                     -- warranty, months (0 = none; empty: a build takes its model's, a part its bike's)
);

CREATE TABLE IF NOT EXISTS trd (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    code    TEXT NOT NULL UNIQUE,
    name    TEXT NOT NULL,
    -- Roles, one letter each (cod dom 'trd.role'), stored in the order OCSMTP:
    -- O own company · C customer · S supplier · M subcontractor (external
    -- manufacturing) · T carrier & services · P prospect.  e.g. 'CS'.
    -- Query: all suppliers = WHERE role LIKE '%S%'
    role    TEXT NOT NULL CHECK (role <> '' AND role NOT GLOB '*[^OCSMTP]*'),
    lead    INTEGER,                 -- default lead time, days
    mail    TEXT,
    coef    REAL,                    -- landed-cost coefficient (estimate)
    minv    REAL,                    -- minimum order value (supplier currency); empty = none
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),  -- active (0 = blocked for new documents)
    vreg    TEXT,                    -- VAT regime, cod dom 'trd.vreg': DOM / EU / EXP; empty = DOM
    vatn    TEXT,                    -- VAT number (required for EU reverse charge)
    disc    REAL,                    -- customer default discount %, put on every sales line
    cmon    INTEGER,                 -- supplier: months of receipts the coefficient is based on; empty = setting
    pday    INTEGER,                 -- customer: payment terms in days; empty = 30
    cst     TEXT,                    -- customer status G / O / R (cod dom 'trd.cst'); empty = G
    cstr    TEXT,                    -- why the status was set
    cstd    TEXT,                    -- when (UTC)
    cstu    INTEGER REFERENCES usr(id), -- who (level 3 on sales)
    dreq    INTEGER NOT NULL DEFAULT 0 CHECK (dreq IN (0,1))  -- own company: a department is required on its documents
);

-- Contacts of a third party: several people, each with what they receive.
-- The other fields of the third party and the addresses of its locations are
-- added from partyspec.py (one list describes them all).
CREATE TABLE IF NOT EXISTS ctc (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    trd     INTEGER NOT NULL REFERENCES trd(id),
    name    TEXT NOT NULL,
    job     TEXT,
    role    TEXT,                    -- cod dom 'ctc.role'
    mail    TEXT,
    phon    TEXT,
    mobi    TEXT,
    lang    TEXT,                    -- cod dom 'lang'
    docs    TEXT,                    -- documents emailed to them, cod dom 'ctc.doc', e.g. 'PO,CU'
    fdef    INTEGER NOT NULL DEFAULT 0 CHECK (fdef IN (0,1)),  -- main contact
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),
    gbas    TEXT,                    -- GDPR basis, cod dom 'ctc.gbas'
    dlst    TEXT,                    -- last contact (GDPR: when data can go)
    note    TEXT
);

-- Printed documents: title, text above the lines, footer and terms, per
-- document type, per own company (empty = all) and per language (empty = all).
-- The most specific row wins, field by field.
CREATE TABLE IF NOT EXISTS dcs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    dtyp    TEXT NOT NULL,           -- PO, EI, QO, SO, DL, PK, CU, CC, RC, IC
    own     INTEGER REFERENCES trd(id),
    lang    TEXT,
    titl    TEXT,                    -- title instead of the standard one
    head    TEXT,                    -- text above the lines
    foot    TEXT,                    -- footer (legal block comes on its own)
    term    TEXT,                    -- terms and conditions, printed at the end
    msub    TEXT,                    -- email subject (tags between % %)
    mbod    TEXT,                    -- email text (tags between % %)
    UNIQUE (dtyp, own, lang)
);

-- DDMRP buffer profiles (ddmrp.py): reorder rule 60 points to one (par1 = its number).
CREATE TABLE IF NOT EXISTS ddp (
    id      INTEGER PRIMARY KEY,     -- profile number
    name    TEXT NOT NULL,
    ltf     REAL NOT NULL,           -- lead time factor, % of the decoupled lead time
    vf      REAL NOT NULL,           -- variability factor, % of the red base
    occ     REAL NOT NULL DEFAULT 0, -- order cycle, days (0 = none)
    sl      REAL NOT NULL DEFAULT 95 -- service level % (rules 61 / 62, Poisson red zone)
);

-- DDMRP frozen zones (ddmrp.py): one row per validated set, from "Recalculate
-- now" > validate. dto empty = the current zones; closed rows are the history
-- the charts draw. prof / padu / plead = the rule's parameters they were worked
-- out from: when the rule changes, the buffer goes back to live until validated.
CREATE TABLE IF NOT EXISTS ddb (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),
    loc     INTEGER NOT NULL REFERENCES loc(id),
    res     INTEGER NOT NULL,           -- rule 60 / 61 / 62
    prof    INTEGER,                    -- buffer profile (par1)
    padu    REAL,                       -- ADU typed on the rule (par2)
    plead   REAL,                       -- lead time typed on the rule (par3)
    adu     REAL NOT NULL,              -- ADU used, after the demand adjustment factor
    adu_past REAL, adu_fwd REAL,        -- the two calculated usages, for the record
    meth    TEXT,                       -- PAST / FWD / BLEND / MANUAL
    daf     REAL NOT NULL DEFAULT 1,    -- demand adjustment factor applied
    dlt     REAL NOT NULL,
    moq     REAL, lot REAL, sl REAL,
    red     REAL NOT NULL,
    yellow  REAL NOT NULL,
    green   REAL NOT NULL,
    dfrom   TEXT NOT NULL,              -- validated at (UTC date + time)
    dto     TEXT,                       -- replaced at; empty = current
    usr     INTEGER REFERENCES usr(id)  -- who validated
);
CREATE INDEX IF NOT EXISTS ddb_cur ON ddb (sku, loc, dto);

-- DDMRP recalculation waiting for validation: the same figures as ddb, one line
-- per buffer, replaced by each "Recalculate now". Nothing here is used until validated.
CREATE TABLE IF NOT EXISTS ddq (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run     TEXT NOT NULL,              -- when the recalculation was made
    sku     TEXT NOT NULL REFERENCES par(sku),
    loc     INTEGER NOT NULL REFERENCES loc(id),
    res     INTEGER, prof INTEGER, padu REAL, plead REAL,
    adu     REAL, adu_past REAL, adu_fwd REAL, meth TEXT, daf REAL, dlt REAL,
    moq     REAL, lot REAL, sl REAL, red REAL, yellow REAL, green REAL,
    problem TEXT                        -- why it cannot be calculated; such a line cannot be validated
);

-- DDMRP demand adjustment factors: ADU x fac % between two dates (seasonality,
-- promotion, phase-in / out). Part or location empty = every one; several lines
-- on the same day multiply.
CREATE TABLE IF NOT EXISTS ddf (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT REFERENCES par(sku),
    loc     INTEGER REFERENCES loc(id),
    dfrom   TEXT NOT NULL,
    dto     TEXT NOT NULL,
    fac     REAL NOT NULL,              -- % (100 = no change)
    note    TEXT
);

-- Documents and attachments (files.py): the bytes are in data/files, this is
-- the list — what each file belongs to, who added it, when.
CREATE TABLE IF NOT EXISTS att (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    area    TEXT NOT NULL,           -- TRD third party · PAR part · PUR purchase · SAL sales · ARC archive
    akey    TEXT NOT NULL,           -- its code / part number / document number
    path    TEXT NOT NULL,           -- relative to data/files
    name    TEXT NOT NULL,
    size    INTEGER,
    mime    TEXT,
    kind    TEXT NOT NULL,           -- UPL added by someone · DOC issued by the software · ARC legal copy
    dtyp    TEXT,                    -- DOC / ARC: document type (PO, SO, DL, CU…)
    num     TEXT,                    -- DOC / ARC: document number
    sha     TEXT,                    -- SHA-256 of the file (proves an archived copy is unchanged)
    usr     INTEGER REFERENCES usr(id),
    dcre    TEXT,
    note    TEXT
);

CREATE TABLE IF NOT EXISTS loc (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    trd     INTEGER NOT NULL REFERENCES trd(id),
    code    TEXT NOT NULL,           -- e.g. W2
    full    TEXT NOT NULL UNIQUE,    -- trd.code + code, e.g. 12AW2
    name    TEXT NOT NULL,
    type    TEXT NOT NULL,           -- data code, cod dom 'loc.type'
    cur     TEXT,                    -- currency lives here
    fpick   INTEGER NOT NULL DEFAULT 0 CHECK (fpick IN (0,1)),  -- 1 = deliveries go through picking lists
    UNIQUE (trd, code)
);

-- Suppliers of a part.
CREATE TABLE IF NOT EXISTS psu (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),
    trd     INTEGER NOT NULL REFERENCES trd(id),
    ref     TEXT,                    -- supplier part reference
    lead    INTEGER,                 -- empty = trd.lead
    moq     REAL,                    -- minimum order quantity from this supplier
    mult    REAL,                    -- order multiple, in the purchase unit (e.g. pallets of 10 boxes)
    fdef    INTEGER NOT NULL DEFAULT 0 CHECK (fdef IN (0,1)),
    puni    TEXT,                    -- purchase unit (cod dom 'par.uni'); empty = the part's stock unit.
                                     -- price, moq and mult are then per purchase unit
    pfac    REAL CHECK (pfac IS NULL OR pfac > 0),  -- stock units in one purchase unit (BOX = 12 u);
                                     -- worked out by the software between standard units (kg -> g)
    UNIQUE (sku, trd)
);
-- At most one default supplier per part.
CREATE UNIQUE INDEX IF NOT EXISTS ux_psu_default ON psu(sku) WHERE fdef = 1;

-- ───────────────────────── Stock ─────────────────────────

-- tval (total value) is NOT stored — qty * val at query time.
-- Dead-stock age is measured from dti (falls back to dto if dti never set).
-- Barcodes of a part other than its own part number: the manufacturer's EAN / UPC,
-- a supplier's code… A scan finds the part by its part number, one of these, or sku2.
-- Every document e-mailed from Freyja (mail.py): to whom, when, by whom, and the
-- server's refusal when it failed.
CREATE TABLE IF NOT EXISTS mls (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    att     INTEGER,                               -- the stored document (att.id)
    num     TEXT,
    dtyp    TEXT,
    rcpt    TEXT NOT NULL,
    subj    TEXT,
    usr     TEXT,
    dsnt    TEXT NOT NULL DEFAULT (datetime('now')),
    err     TEXT                                   -- empty = sent
);

CREATE TABLE IF NOT EXISTS pbc (
    code    TEXT PRIMARY KEY,                      -- exactly as the scanner reads it
    sku     TEXT NOT NULL REFERENCES par(sku) ON UPDATE CASCADE ON DELETE CASCADE,
    kind    TEXT NOT NULL DEFAULT 'EAN',           -- EAN, UPC, MFR (manufacturer), SUP (supplier), OWN
    dcre    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS stk (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),
    own     INTEGER NOT NULL REFERENCES trd(id),   -- owning own company
    loc     INTEGER NOT NULL REFERENCES loc(id),   -- where it sits
    qty     REAL NOT NULL DEFAULT 0 CHECK (qty = ROUND(qty, 3)),
    val     REAL NOT NULL DEFAULT 0,               -- unit cost
    bin     TEXT,
    dti     TEXT,
    dto     TEXT,
    sts     TEXT NOT NULL DEFAULT 'OK',               -- stock status (cod dom 'stk.sts'): OK usable, DM damaged,
                                                   -- QT quarantine, BL blocked, IT in transit. Only OK is sold / picked.
    dcnt    TEXT                                   -- last counted: when the stock count that covered it was posted (UTC date + time)
    -- No UNIQUE: a part can be split across several bins and statuses.
);

-- Reorder rules, per part / location.
-- Rule codes, labels and par1/par2 meaning: cod dom 'res.res'.
-- Every active method outputs proposed qty + need date.
CREATE TABLE IF NOT EXISTS res (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),
    loc     INTEGER NOT NULL REFERENCES loc(id),
    res     INTEGER NOT NULL CHECK (res IN (0,11,12,21,22,31,32,40,50,51,60,61,62)),
    par1    REAL DEFAULT 0,
    par2    REAL DEFAULT 0,
    par3    REAL DEFAULT 0,
    par4    REAL DEFAULT 0,
    par5    REAL DEFAULT 0,
    par6    REAL DEFAULT 0,
    par7    REAL DEFAULT 0,
    par8    REAL DEFAULT 0,
    UNIQUE (sku, loc)
);

-- ───────────────────────── Orders ─────────────────────────

CREATE TABLE IF NOT EXISTS orh (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,     -- technical key, never shown
    num     TEXT UNIQUE,                           -- the document number people say out loud
    type    TEXT NOT NULL CHECK (type IN ('PO','SO','QO','MO','PK')),   -- PK picking list (picking.py)
    stat    TEXT NOT NULL DEFAULT 'DRAFT'          -- cod dom 'orh.stat.<type>'
            CHECK (stat IN ('DRAFT','SENT','PARTIAL','CLOSED','CANCELLED',
                            'ACCEPTED','REJECTED','EXPIRED','CONFIRMED',
                            'OPEN','POSTING','DONE')),             -- PK: OPEN / POSTING / DONE / CANCELLED
    trd     INTEGER REFERENCES trd(id),            -- supplier (PO) / customer (SO, QO)
    own     INTEGER NOT NULL REFERENCES trd(id),   -- our company
    cur     TEXT,
    dcrea   TEXT NOT NULL DEFAULT (date('now')),
    dsent   TEXT,                                  -- sent (PO, QO) / confirmed (SO) at, date + time (UTC)
    dval    TEXT,                                  -- QO: valid until
    src     INTEGER REFERENCES orh(id),            -- SO: the quote it came from · PK: the sales order picked
    cref    TEXT,                                  -- their own order reference
    loc     INTEGER REFERENCES loc(id),            -- SO/QO: the warehouse it ships from
    vreg    TEXT,                                  -- SO/QO: customer VAT regime when created
    note    TEXT,                                  -- free comment
    fovr    INTEGER NOT NULL DEFAULT 0 CHECK (fovr IN (0,1)),  -- sent below the supplier minimum on purpose
    cre     INTEGER REFERENCES usr(id),            -- who created it
    dcre    TEXT,                                  -- created at, date + time (UTC), set by trigger
    dprt    TEXT,                                  -- PK: first printed at (UTC)
    mvh     INTEGER REFERENCES mvh(id),            -- PK: the delivery it became
    -- MO (manufacturing order, manufacturing.py): the part made, how many, when; the
    -- revisions frozen at release; the make-to-order sales line; the planned cost
    -- (frozen at release, base currency) and the variance posted when it is closed.
    msku    TEXT REFERENCES par(sku),
    mqty    REAL,
    mbom    INTEGER REFERENCES bom(id),
    mrtg    INTEGER REFERENCES rtg(id),
    mstart  TEXT,                                  -- planned start
    mdue    TEXT,                                  -- due (finished)
    morl    INTEGER REFERENCES orl(id),            -- make to order: the sales order line
    pmat    REAL, pmach REAL, plab REAL,           -- planned materials / machine / labour
    mvar    REAL,                                  -- variance actual - received, posted at close
    mclo    TEXT,                                  -- closed at, date + time (UTC)
    sws     TEXT REFERENCES par(sku),              -- MO: a parts swap (swaps.py): the finished build it starts from
    swn     TEXT,                                  -- … its serial number, which the new reference keeps
    swm     INTEGER,                               -- … minutes planned
    prj     INTEGER REFERENCES prj(id),            -- MO: the project it is made for (empty = none)
    mpar    INTEGER REFERENCES orh(id),            -- MO: the parent MO it makes a sub-assembly for (empty = none)
    dep     INTEGER REFERENCES dep(id),            -- department (empty = the creator's, set by trigger)
    otyp    TEXT                                   -- PO: S stock order (empty = S) · E emergency (cod dom 'orh.otyp')
);

-- Line type (cod dom 'orl.ltyp'): P part · F fee · D discount · T text · K kit.
-- Only P lines carry a part, move stock and count as owed / on order.
-- A kit line (K) heads its components (orl.kit = the K line): the money is on
-- the components, so a K line itself never counts in a total (kits.py).
CREATE TABLE IF NOT EXISTS orl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    orh     INTEGER NOT NULL REFERENCES orh(id),
    line    INTEGER NOT NULL,
    ltyp    TEXT NOT NULL DEFAULT 'P' CHECK (ltyp IN ('P','F','D','T','K')),
    sku     TEXT REFERENCES par(sku),              -- P lines only
    loc     INTEGER NOT NULL REFERENCES loc(id),   -- delivery (PO) / ship-from (SO)
    qty     REAL NOT NULL CHECK (qty > 0 AND qty = ROUND(qty, 3)),
    price   REAL,                                  -- unit price before the line discount
    disc    REAL,                                  -- line discount %
    fee     TEXT,                                  -- F: fee type, cod dom 'orl.fee'
    txt     TEXT,                                  -- F / D / T: description or text
    dpct    REAL,                                  -- D: % of the document; empty = fixed amount (price)
    vcod    TEXT,                                  -- VAT class used, cod dom 'vat.cls'
    vrat    REAL,                                  -- VAT rate applied (%), frozen on the line
    dexp    TEXT,                                  -- expected (PO) / promised (SO)
    dneed   TEXT,
    fshrt   INTEGER NOT NULL DEFAULT 0 CHECK (fshrt IN (0,1)),
    fhold   INTEGER NOT NULL DEFAULT 0 CHECK (fhold IN (0,1)),  -- on hold: still expected, not receivable
    hold    TEXT,                                               -- reason for the hold
    puni    TEXT,                                  -- PO: purchase unit when not the stock unit (frozen)
    pfac    REAL,                                  -- PO: stock units in one purchase unit (frozen)
    pprc    REAL,                                  -- PO: price per purchase unit (qty and price stay in stock units)
    src     INTEGER REFERENCES orl(id),            -- PK: the sales order line picked
    bin     TEXT,                                  -- PK: where to take it (empty = no bin); its qty is held while the list is open
    qpk     REAL,                                  -- PK: actually picked (when done)
    opr     INTEGER,                               -- MO: the operation the component is used at
    fbfl    INTEGER NOT NULL DEFAULT 0,            -- MO: backflushed (consumed at the report, not picked)
    goes    INTEGER,                               -- SO/QO: a part for the bike on this line number (a spare wheel): do they fit?
    mop     INTEGER REFERENCES mop(id),            -- PO fee line SUB: the subcontracted operation it pays for
    kit     INTEGER REFERENCES orl(id),            -- a line of a kit: the kit line (K) it belongs to
    kx      TEXT CHECK (kx IS NULL OR kx IN ('I','C')),  -- added to a kit later: I included in the flat rate (price 0,
                                                   -- its cost still counts) · C charged on top; empty = the kit's own content
    kflat   REAL,                                  -- K: flat rate per kit (empty = priced as the sum of its lines)
    kprt    TEXT,                                  -- K: how it prints (frozen from the part: K / KC / C)
    lab     INTEGER REFERENCES lab(id),            -- F labour line of a kit: the labour type (its cost rate)
    prj     INTEGER REFERENCES prj(id),            -- the project it is for (SO / QO / PO lines; empty = none)
    opts    TEXT,                                  -- QO: the choices of a model with options (JSON); its build is made when accepted
    pic     TEXT,                                  -- QO / SO: the picture as sent (JSON layers, partopts.picture); empty = today's
    rnt     INTEGER REFERENCES rnt(id),            -- PO fee line RNT / RNX: the equipment rental it pays for
    rmo     INTEGER REFERENCES orh(id),            -- PO fee line RNX (damage, over-usage): the MO it is charged to
    dep     INTEGER REFERENCES dep(id),            -- department (empty = the header's, set by trigger)
    peg     INTEGER REFERENCES orl(id),            -- PO line of an emergency order: the sales order line it is for
    UNIQUE (orh, line)
);
CREATE INDEX IF NOT EXISTS orl_src ON orl (src);
CREATE INDEX IF NOT EXISTS orl_kit ON orl (kit);
CREATE INDEX IF NOT EXISTS orl_prj ON orl (prj);
CREATE INDEX IF NOT EXISTS orh_prj ON orh (prj);

-- ───────────────────────── Projects ─────────────────────────
-- A project (projects.py): a job followed in money. Its budget is what its
-- sales order lines sell, its cost what its manufacturing orders, purchase
-- order lines and deliveries consume — each cost counted once, where it is
-- consumed. Lines carry the project (orl.prj, orh.prj for an MO), never the
-- order header, so one order can serve several projects or none.
CREATE TABLE IF NOT EXISTS prj (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    num     TEXT UNIQUE,                           -- PR26-00001 (seq PR)
    name    TEXT NOT NULL,
    trd     INTEGER REFERENCES trd(id),            -- the customer (empty = any / internal)
    stat    TEXT NOT NULL DEFAULT 'OPEN' CHECK (stat IN ('OPEN','CLOSED','CANCELLED')),
    est     REAL,                                  -- estimated cost of the whole project (base currency)
    dstart  TEXT,                                  -- planned start
    dend    TEXT,                                  -- planned end
    note    TEXT,
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT,                                  -- created at (UTC)
    dclo    TEXT                                   -- closed at (UTC)
);

-- ───────────────────────── Goods movements ─────────────────────────

-- One movement = one third party + one location.
CREATE TABLE IF NOT EXISTS mvh (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,     -- technical key, never shown
    num     TEXT UNIQUE,                           -- the document number people say out loud
    type    TEXT NOT NULL CHECK (type IN ('RS','DC','RC','RT','AI','AO','TR','OB','MI','MR')),  -- MI issue to / MR receipt from a manufacturing order
    trd     INTEGER NOT NULL REFERENCES trd(id),   -- supplier / customer; own company for AI / AO / TR
    loc     INTEGER NOT NULL REFERENCES loc(id),   -- location (TR: from)
    ddoc    TEXT NOT NULL DEFAULT (date('now')),
    dest    INTEGER REFERENCES loc(id),            -- TR: destination location
    note    TEXT,                                  -- reason / comment (required for AI / AO)
    rate    REAL,                                  -- exchange rate used (RS: PO -> location currency,
                                                   -- TR: source -> destination currency); empty = 1
    cre     INTEGER REFERENCES usr(id),            -- who created it
    rret    TEXT,                                  -- RC: return reason EX / WP / RF (cod dom 'mvh.rret')
    lnk     INTEGER REFERENCES mvh(id),            -- EX: the replacement delivery / its return · arrival: its receipt
    deta    TEXT,                                  -- RS in transit: expected arrival date
    dcre    TEXT,                                  -- created at, date + time (UTC 'YYYY-MM-DD HH:MM:SS'), set by trigger
    cnh     INTEGER REFERENCES cnh(id),            -- AI / AO / TR posted by a stock count
    mor     INTEGER REFERENCES orh(id),            -- MI / MR: the manufacturing order
    -- Intervention (4.9): a delivery (DC) of services — numbered IV, printed as an
    -- intervention report; the technician and the hours actually worked make its cost.
    fitv    INTEGER NOT NULL DEFAULT 0 CHECK (fitv IN (0,1)),
    tech    TEXT,                                  -- intervention: who did it
    lab     INTEGER REFERENCES lab(id),            -- intervention: their labour type (cost rate per hour)
    dep     INTEGER REFERENCES dep(id)             -- department (empty = its order's / the creator's, set by trigger)
);

CREATE TABLE IF NOT EXISTS mvl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    mvh     INTEGER NOT NULL REFERENCES mvh(id),
    line    INTEGER NOT NULL,
    orl     INTEGER REFERENCES orl(id),            -- empty when no order
    sku     TEXT NOT NULL REFERENCES par(sku),
    qty     REAL NOT NULL CHECK (qty > 0 AND qty = ROUND(qty, 3)),
    val     REAL,                                  -- estimated landed unit cost
    bin     TEXT,                                  -- bin (TR: from bin)
    finv    INTEGER NOT NULL DEFAULT 0 CHECK (finv IN (0,1)),
    bin2    TEXT,                                  -- TR: destination bin
    fcan    INTEGER NOT NULL DEFAULT 0 CHECK (fcan IN (0,1)),  -- cancelled: kept for history, no effect on stock
    cadj    REAL,                                  -- RS: landed cost correction applied so far (actual - estimated costs)
    sts     TEXT,                                  -- stock status the line puts stock into / takes it from (empty = OK)
    sts2    TEXT,                                  -- TR: status at the destination (a change of status)
    src     INTEGER REFERENCES mvl(id),            -- arrival: the receipt line in transit it brings in
    hrs     REAL,                                  -- intervention line: hours actually worked
    dep     INTEGER REFERENCES dep(id),            -- department (empty = its order line's / the header's, set by trigger)
    UNIQUE (mvh, line)
);

-- Landed cost corrections: when the real costs of a receipt arrive (cost
-- invoices), the difference with the estimated coefficient is posted here —
-- on the stock still on hand (dlv empty: the average cost is revalued) and on
-- the deliveries that already took some of it (dlv set: their margin changes).
CREATE TABLE IF NOT EXISTS cva (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    rcv     INTEGER NOT NULL REFERENCES mvl(id),   -- the receipt line whose costs changed
    dlv     INTEGER REFERENCES mvl(id),            -- the delivery line corrected; empty = stock on hand
    amt     REAL NOT NULL,                         -- in the location currency (+ = dearer)
    ddoc    TEXT NOT NULL DEFAULT (date('now')),
    note    TEXT
);

-- ───────────────────────── Stock counts ─────────────────────────
-- One engine, two types: L legal inventory (whole locations, or rolling
-- counts by ABC / last counted) and Q quick count (a bin, a few parts).
-- No freeze: the book qty of every line is taken when the count is created
-- (the cut-off). The warehouse keeps working; a line whose part moved after
-- its cut-off is flagged, and can have its book qty refreshed to "now".
-- Posting turns the variances into AI / AO (and TR for a wrong bin) movements
-- linked to the count, so stock still only ever changes through movements.

CREATE TABLE IF NOT EXISTS cnh (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,     -- technical key, never shown
    num     TEXT UNIQUE,                           -- IC26-0001
    type    TEXT NOT NULL CHECK (type IN ('L','Q')),              -- cod dom 'cnh.type'
    stat    TEXT NOT NULL DEFAULT 'OPEN' CHECK (stat IN ('OPEN','POSTED','CANCELLED')),  -- cod dom 'cnh.stat'
    dcut    TEXT NOT NULL,                         -- cut-off, date + time (UTC): when the book qty was taken
    sts     TEXT NOT NULL,                         -- stock statuses counted, e.g. 'OK,DM,QT,BL' (never IT)
    fbook   INTEGER NOT NULL DEFAULT 0 CHECK (fbook IN (0,1)),  -- print the book qty on the sheets
    fzero   INTEGER NOT NULL DEFAULT 0 CHECK (fzero IN (0,1)),  -- lines at 0 included (bins emptied, parts asked for with no stock)
    sort    TEXT NOT NULL DEFAULT 'BIN' CHECK (sort IN ('BIN','SKU')),  -- sheet order: bin, or part number A-Z
    tolp    REAL,                                  -- recount when the variance is over this % of the book qty
    tolv    REAL,                                  -- ... or over this value (location currency); empty = not used
    flt     TEXT,                                  -- what was selected, in words (for the list and the print)
    note    TEXT,
    cre     INTEGER REFERENCES usr(id),            -- who created it
    dpost   TEXT,                                  -- posted at (UTC)
    upost   INTEGER REFERENCES usr(id)             -- who posted it
);

-- A count sheet: what one team counts. Always one location.
CREATE TABLE IF NOT EXISTS cns (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    cnh     INTEGER NOT NULL REFERENCES cnh(id),
    sht     INTEGER NOT NULL,                      -- sheet number within the count
    loc     INTEGER NOT NULL REFERENCES loc(id),
    team    TEXT,                                  -- who counts it
    dprt    TEXT,                                  -- first printed at (UTC)
    UNIQUE (cnh, sht)
);

-- One line = one stock row to count: part x owner x location x bin x status.
-- Counted qty = cqt2 (recount) when entered, else cqt1. Variance = counted - bqty.
CREATE TABLE IF NOT EXISTS cnl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    cnh     INTEGER NOT NULL REFERENCES cnh(id),
    cns     INTEGER NOT NULL REFERENCES cns(id),
    line    INTEGER NOT NULL,
    sku     TEXT NOT NULL REFERENCES par(sku),
    own     INTEGER NOT NULL REFERENCES trd(id),
    loc     INTEGER NOT NULL REFERENCES loc(id),
    bin     TEXT,
    sts     TEXT NOT NULL DEFAULT 'OK',
    bqty    REAL NOT NULL DEFAULT 0,               -- book qty at dref
    val     REAL,                                  -- unit cost at dref (entered for a found part with no cost)
    dref    TEXT NOT NULL,                         -- when bqty was taken (the cut-off, or a refresh)
    cqt1    REAL CHECK (cqt1 IS NULL OR (cqt1 >= 0 AND cqt1 = ROUND(cqt1, 3))),  -- first count
    cqt2    REAL CHECK (cqt2 IS NULL OR (cqt2 >= 0 AND cqt2 = ROUND(cqt2, 3))),  -- recount
    dcnt    TEXT,                                  -- last count entered at (UTC)
    ucnt    INTEGER REFERENCES usr(id),            -- who entered it
    rsn     TEXT,                                  -- variance reason, cod dom 'cnl.rsn'
    fadd    INTEGER NOT NULL DEFAULT 0 CHECK (fadd IN (0,1)),  -- found during the count, added to the sheet
    mvl     INTEGER REFERENCES mvl(id),            -- the movement line its variance was posted on
    UNIQUE (cnh, line)
);

-- ───────────────────────── Invoices ─────────────────────────

CREATE TABLE IF NOT EXISTS inh (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,     -- technical key, never shown
    num     TEXT UNIQUE,                           -- the document number people say out loud
    type    TEXT NOT NULL CHECK (type IN ('SI','CI','CU','CN','CC')),  -- CC customer credit note
    trd     INTEGER NOT NULL REFERENCES trd(id),
    own     INTEGER REFERENCES trd(id),            -- our company being invoiced
    ref     TEXT,                                  -- their invoice number
    ddoc    TEXT,
    ddue    TEXT,
    cur     TEXT,
    amt     REAL,
    rate    REAL,                                  -- CI: invoice currency -> receipt currency; empty = 1
    note    TEXT,
    cre     INTEGER REFERENCES usr(id),            -- who created it
    orh     INTEGER REFERENCES orh(id),            -- CU / CC: the sales order invoiced
    src     INTEGER REFERENCES inh(id),            -- CC: the invoice it credits (full credit)
    rmv     INTEGER REFERENCES mvh(id),            -- CC: the customer return that caused it
    fpay    INTEGER NOT NULL DEFAULT 0 CHECK (fpay IN (0,1)),  -- paid (CC: settled)
    dpay    TEXT,                                  -- payment date
    pref    TEXT,                                  -- payment reference (bank, cheque…)
    pusr    INTEGER REFERENCES usr(id),            -- who ticked it
    dcre    TEXT,                                  -- created at, date + time (UTC), set by trigger
    mst     TEXT,                                  -- SI three-way match: M matched · B blocked · A approved (empty = before 4.6)
    mvar    REAL,                                  -- SI: price variance of the invoice vs the PO prices (invoice currency)
    mrsn    TEXT,                                  -- SI: why a blocked invoice was approved
    musr    INTEGER REFERENCES usr(id),            -- SI: who approved it
    mdat    TEXT,                                  -- SI: when (UTC)
    dep     INTEGER REFERENCES dep(id)             -- department (empty = the order's / the creator's, set by trigger)
);

CREATE TABLE IF NOT EXISTS inl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    inh     INTEGER NOT NULL REFERENCES inh(id),
    line    INTEGER NOT NULL,
    mvl     INTEGER REFERENCES mvl(id),            -- empty for customs etc.
    sku     TEXT REFERENCES par(sku),              -- empty for cost lines
    qty     REAL CHECK (qty IS NULL OR qty = ROUND(qty, 3)),
    price   REAL,
    amt     REAL NOT NULL,
    ctype   TEXT,                                  -- data code, cod dom 'inl.ctype'
    orl     INTEGER REFERENCES orl(id),            -- CU / CC: the sales order line
    ltyp    TEXT,                                  -- CU / CC: P part · F fee · D discount
    txt     TEXT,                                  -- CU / CC: description of a fee / discount line
    disc    REAL,                                  -- CU / CC: line discount %
    vrat    REAL,                                  -- CU / CC: VAT rate %
    dep     INTEGER REFERENCES dep(id),            -- department (empty = the order line's / movement line's / header's)
    UNIQUE (inh, line)
);

-- Split of a cost invoice line over receipt lines.
-- Rule (checked by the app): SUM(coa.amt) per inl = inl.amt.
CREATE TABLE IF NOT EXISTS coa (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    inl     INTEGER NOT NULL REFERENCES inl(id),
    mvl     INTEGER NOT NULL REFERENCES mvl(id),
    amt     REAL NOT NULL,
    UNIQUE (inl, mvl)
);

-- Brand suppliers live on the brand codes (cod.sdef / cod.ssec) since 4.9; table bsu is migrated by upgrade.py.

-- ───────────────────────── Document numbers ─────────────────────────
-- One row per kind of document. The number is prefix + date part + counter,
-- e.g. PO26-0001 (YY) or PO2609-0001 (YYMM), and the counter starts again
-- whenever the date part changes. Every client wants their own format, so
-- all of it is editable in Parameters rather than fixed in the code.

CREATE TABLE IF NOT EXISTS seq (
    doc     TEXT PRIMARY KEY,                      -- PO, SO, QO, MO, RS, DC, SI, CU...
    name    TEXT NOT NULL,                         -- what it is, for the settings screen
    pref    TEXT NOT NULL DEFAULT '',              -- e.g. 'PO'
    dpat    TEXT NOT NULL DEFAULT 'YY'             -- '' = never resets
            CHECK (dpat IN ('', 'YY', 'YYMM')),
    sep     TEXT NOT NULL DEFAULT '-',             -- between the date part and the counter
    wid     INTEGER NOT NULL DEFAULT 4 CHECK (wid BETWEEN 1 AND 10),
    dkey    TEXT NOT NULL DEFAULT '',              -- the date part in use right now
    nxt     INTEGER NOT NULL DEFAULT 1             -- the next counter to hand out
);

-- ───────────────────────── Currencies ─────────────────────────
-- One row per currency, all quoted against the base currency (fbase = 1), so
-- any pair is worked out from two rows instead of being kept pair by pair:
--   1 A = rate(A) base   and   1 B = rate(B) base
--   so  A -> B  =  rate(A) / rate(B)
-- That is what pre-fills the exchange rate on a transfer between two
-- warehouses in different currencies, and on a receipt.

CREATE TABLE IF NOT EXISTS cur (
    code    TEXT PRIMARY KEY,                      -- ISO code: EUR, GBP, USD
    name    TEXT NOT NULL,
    rate    REAL NOT NULL DEFAULT 1 CHECK (rate > 0),  -- 1 code = rate x base
    fbase   INTEGER NOT NULL DEFAULT 0 CHECK (fbase IN (0,1)),
    ddat    TEXT,                                  -- when the rate was last set, date + time (UTC)
    sym     TEXT                                   -- symbol printed on documents (€, £, $)
);

-- ───────────────────────── People ─────────────────────────
-- One table holds both people and profiles, told apart by fprf.
-- A profile (Master, Managing, User, ...) is a permission template; a person
-- follows one profile and can have their own exceptions on top of it.

CREATE TABLE IF NOT EXISTS usr (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    code    TEXT NOT NULL UNIQUE,                  -- up to 10 characters, what they sign in with
    name    TEXT NOT NULL,                         -- first name (or the profile name)
    surn    TEXT,                                  -- surname
    fprf    INTEGER NOT NULL DEFAULT 0 CHECK (fprf IN (0,1)),  -- 1 = this row is a profile
    prf     INTEGER REFERENCES usr(id),            -- the profile this person follows
    pwd     TEXT,                                  -- PBKDF2-SHA256 hash; never readable back
    mail    TEXT,
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),  -- active
    own     INTEGER REFERENCES trd(id),            -- the company they work for
    thm     TEXT,                                  -- their colour theme
    nres    INTEGER,                               -- rows per search
    dlog    TEXT,                                  -- last sign-in
    fchg    INTEGER NOT NULL DEFAULT 0 CHECK (fchg IN (0,1)),  -- must change the password next sign-in
    dloc    INTEGER REFERENCES loc(id),            -- home location: every location picker opens on it
    locs    TEXT,                                  -- the location ids they work on, separated by ',' (checked on
                                                   -- save, removed when a location goes); empty = every location
    dep     INTEGER REFERENCES dep(id)             -- home department: the documents they create take it by default
);

-- What a person (or a profile) may do, one row per area they are set on.
CREATE TABLE IF NOT EXISTS prm (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    usr     INTEGER NOT NULL REFERENCES usr(id),
    dom     TEXT NOT NULL,                         -- data code, cod dom 'prm.dom'
    lvl     INTEGER NOT NULL CHECK (lvl IN (0,1,2,3,9)),       -- cod dom 'prm.lvl'
    UNIQUE (usr, dom)
);

-- (User locations: usr.locs since 4.9 — table ulo is migrated by upgrade.py.)

-- Open sessions, and the sign-in log they leave behind.
CREATE TABLE IF NOT EXISTS ses (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    usr     INTEGER NOT NULL REFERENCES usr(id),
    tok     TEXT NOT NULL UNIQUE,
    dcre    TEXT NOT NULL,                         -- signed in at (UTC)
    dlast   TEXT NOT NULL,                         -- last seen at (UTC)
    addr    TEXT                                   -- where from
);

-- ───────────────────────── Settings and pricing ─────────────────────────

-- General settings, one row per setting (Parameters > General).
CREATE TABLE IF NOT EXISTS cfg (
    key     TEXT PRIMARY KEY,
    val     TEXT
);

-- Prices — the one price table (pricing.py), sales and purchase:
--   S sales:    a rule on criteria (brand, category, ABC level, part type) or one
--               part (sku), for every customer or one (trd); price = base x coef,
--               or a fixed price (FIX). The most specific line valid that day
--               wins: one part beats criteria, one customer beats every customer,
--               then each filled criterion counts one; a tie goes to the older line.
--   P purchase: the price of a part from a supplier (sku + trd), FIX, per the
--               supplier line's purchase unit (psu.puni); psu keeps everything else.
-- dfrom / dto: valid from / to (empty = open). A new price closes the old one
-- the day before, so the history stays. Until 4.9 the supplier prices were on
-- psu (price, cur) and the part's list price on par (lprc).
CREATE TABLE IF NOT EXISTS prc (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    side    TEXT NOT NULL DEFAULT 'S' CHECK (side IN ('S','P')),   -- S sales · P purchase
    sku     TEXT REFERENCES par(sku),              -- one part; empty = by the criteria
    brd     TEXT,                                  -- brand; empty = any
    ctg     TEXT,                                  -- category; empty = any
    lvl     TEXT,                                  -- ABC level; empty = any
    ptyp    TEXT,                                  -- B bought / M made; empty = any
    trd     INTEGER REFERENCES trd(id),            -- S: one customer (empty = all) · P: the supplier
    base    TEXT NOT NULL CHECK (base IN ('PP','LC','WAP','MC','FIX')),  -- cod dom 'prc.base'
    coef    REAL CHECK (coef IS NULL OR coef > 0), -- base x coef (not for FIX)
    price   REAL CHECK (price IS NULL OR price >= 0),  -- FIX: the price
    cur     TEXT,                                  -- FIX: its currency (empty = the base currency)
    dfrom   TEXT,                                  -- valid from (empty = always)
    dto     TEXT,                                  -- valid to (empty = open)
    note    TEXT
);
CREATE INDEX IF NOT EXISTS idx_prc_sku ON prc(side, sku, trd);

-- ───────────────────────── Indexes ─────────────────────────

CREATE INDEX IF NOT EXISTS idx_par_name ON par(name);
CREATE INDEX IF NOT EXISTS idx_stk_sku  ON stk(sku);
CREATE INDEX IF NOT EXISTS idx_stk_loc  ON stk(loc);
CREATE INDEX IF NOT EXISTS idx_res_loc  ON res(loc);
CREATE INDEX IF NOT EXISTS idx_psu_trd  ON psu(trd);
CREATE INDEX IF NOT EXISTS idx_orl_sku  ON orl(sku);
CREATE INDEX IF NOT EXISTS idx_orl_orh  ON orl(orh);
CREATE INDEX IF NOT EXISTS idx_mvl_orl  ON mvl(orl);
CREATE INDEX IF NOT EXISTS idx_mvl_mvh  ON mvl(mvh);
CREATE INDEX IF NOT EXISTS idx_inl_mvl  ON inl(mvl);
CREATE INDEX IF NOT EXISTS idx_ctc_trd  ON ctc(trd);
CREATE INDEX IF NOT EXISTS idx_att_key  ON att(area, akey);
CREATE INDEX IF NOT EXISTS idx_coa_mvl  ON coa(mvl);
CREATE UNIQUE INDEX IF NOT EXISTS idx_mvh_num ON mvh(num);
CREATE UNIQUE INDEX IF NOT EXISTS idx_inh_num ON inh(num);
CREATE INDEX IF NOT EXISTS idx_prm_usr  ON prm(usr);
CREATE INDEX IF NOT EXISTS idx_ses_usr  ON ses(usr);
CREATE INDEX IF NOT EXISTS idx_cva_rcv  ON cva(rcv);
CREATE INDEX IF NOT EXISTS idx_cva_dlv  ON cva(dlv);
CREATE INDEX IF NOT EXISTS idx_cnl_cnh  ON cnl(cnh);
CREATE INDEX IF NOT EXISTS idx_cnl_sku  ON cnl(sku);
CREATE INDEX IF NOT EXISTS idx_cns_cnh  ON cns(cnh);
CREATE INDEX IF NOT EXISTS idx_mvh_dcre ON mvh(dcre);
CREATE INDEX IF NOT EXISTS idx_mvl_sku  ON mvl(sku);

-- ───────────────────────── Views ─────────────────────────
-- Views live in views.sql: they hold no data, so the app drops and
-- recreates them at every startup to keep them in sync with the code.

-- ───────────────────────── Codebook ─────────────────────────
-- dom = the field the list belongs to (e.g. 'mvh.type').
-- name / des / sort / fact are editable and show in the software.
-- flog = 1: logic code, the software acts on it — users cannot add or
-- delete codes in that domain, nor change the code value.

CREATE TABLE IF NOT EXISTS cod (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    dom     TEXT NOT NULL,
    code    TEXT NOT NULL,
    name    TEXT NOT NULL,
    des     TEXT,
    sort    INTEGER NOT NULL DEFAULT 0,
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),
    flog    INTEGER NOT NULL DEFAULT 0 CHECK (flog IN (0,1)),
    num     REAL,                                  -- numeric attribute, meaning per list (VAT rate, decimals, default amount)
    ref     TEXT,                                  -- text attribute, meaning per list (fee type -> VAT class)
    sdef    INTEGER REFERENCES trd(id),            -- brands (par.brd): the default supplier — a part with no
                                                   -- supplier of its own is bought from it
    ssec    TEXT,                                  -- brands (par.brd): other suppliers of the brand, third party ids
                                                   -- separated by ',' (alternatives; never ordered from on their own)
    UNIQUE (dom, code)
);

-- Date + time of creation, stamped by the database so no module can forget it
-- (UTC; the screens show it in local time).
CREATE TRIGGER IF NOT EXISTS trg_mvh_dcre AFTER INSERT ON mvh
WHEN NEW.dcre IS NULL
BEGIN UPDATE mvh SET dcre = strftime('%Y-%m-%d %H:%M:%S', 'now') WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_orh_dcre AFTER INSERT ON orh
WHEN NEW.dcre IS NULL
BEGIN UPDATE orh SET dcre = strftime('%Y-%m-%d %H:%M:%S', 'now') WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_inh_dcre AFTER INSERT ON inh
WHEN NEW.dcre IS NULL
BEGIN UPDATE inh SET dcre = strftime('%Y-%m-%d %H:%M:%S', 'now') WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_rnt_dcre AFTER INSERT ON rnt
WHEN NEW.dcre IS NULL
BEGIN UPDATE rnt SET dcre = strftime('%Y-%m-%d %H:%M:%S', 'now') WHERE id = NEW.id; END;

-- Departments by default (see dep): stamped by the database so no module can forget them.
CREATE TRIGGER IF NOT EXISTS trg_orh_dep AFTER INSERT ON orh
WHEN NEW.dep IS NULL
BEGIN UPDATE orh SET dep = COALESCE(
    (SELECT dep FROM orl WHERE id = NEW.morl),                         -- MO made for a sales line
    (SELECT dep FROM orh x WHERE x.id = NEW.mpar),                     -- sub-MO: its parent's
    (SELECT dep FROM orh x WHERE x.id = NEW.src AND NEW.type IN ('PK','SO')),   -- picking list / order from a quote
    (SELECT dep FROM usr WHERE id = NEW.cre)) WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_orl_dep AFTER INSERT ON orl
WHEN NEW.dep IS NULL
BEGIN UPDATE orl SET dep = COALESCE(
    (SELECT dep FROM orl x WHERE x.id = NEW.src),                      -- picking line: its sales line's
    (SELECT dep FROM orh WHERE id = NEW.orh)) WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_mvh_dep AFTER INSERT ON mvh
WHEN NEW.dep IS NULL
BEGIN UPDATE mvh SET dep = COALESCE(
    (SELECT dep FROM orh WHERE id = NEW.mor),                          -- issue / receipt of an MO
    (SELECT dep FROM usr WHERE id = NEW.cre)) WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_mvl_dep AFTER INSERT ON mvl
WHEN NEW.dep IS NULL
BEGIN UPDATE mvl SET dep = COALESCE(
    (SELECT dep FROM orl WHERE id = NEW.orl),                          -- the order line it moves
    (SELECT dep FROM mvl x WHERE x.id = NEW.src),                      -- arrival: its receipt line's
    (SELECT dep FROM mvh WHERE id = NEW.mvh)) WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_inh_dep AFTER INSERT ON inh
WHEN NEW.dep IS NULL
BEGIN UPDATE inh SET dep = COALESCE(
    (SELECT dep FROM orh WHERE id = NEW.orh),
    (SELECT dep FROM usr WHERE id = NEW.cre)) WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_inl_dep AFTER INSERT ON inl
WHEN NEW.dep IS NULL
BEGIN UPDATE inl SET dep = COALESCE(
    (SELECT dep FROM orl WHERE id = NEW.orl),
    (SELECT dep FROM mvl WHERE id = NEW.mvl),
    (SELECT dep FROM inh WHERE id = NEW.inh)) WHERE id = NEW.id; END;

CREATE TRIGGER IF NOT EXISTS trg_rnt_dep AFTER INSERT ON rnt
WHEN NEW.dep IS NULL
BEGIN UPDATE rnt SET dep = (SELECT dep FROM usr WHERE id = NEW.cre) WHERE id = NEW.id; END;

-- Logic codes cannot be deleted or have their code / domain changed.
CREATE TRIGGER IF NOT EXISTS trg_cod_nodel BEFORE DELETE ON cod
WHEN OLD.flog = 1
BEGIN SELECT RAISE(ABORT, 'Logic code: cannot be deleted (set fact = 0 to retire it)'); END;

CREATE TRIGGER IF NOT EXISTS trg_cod_noedit BEFORE UPDATE OF dom, code, flog ON cod
WHEN OLD.flog = 1
BEGIN SELECT RAISE(ABORT, 'Logic code: code, domain and flog cannot be changed'); END;

-- Data codes: value must exist and be active in COD.
CREATE TRIGGER IF NOT EXISTS trg_loc_type_ins BEFORE INSERT ON loc
WHEN NOT EXISTS (SELECT 1 FROM cod WHERE dom = 'loc.type' AND code = NEW.type AND fact = 1)
BEGIN SELECT RAISE(ABORT, 'Unknown or inactive location type (see cod, dom loc.type)'); END;

CREATE TRIGGER IF NOT EXISTS trg_loc_type_upd BEFORE UPDATE OF type ON loc
WHEN NOT EXISTS (SELECT 1 FROM cod WHERE dom = 'loc.type' AND code = NEW.type AND fact = 1)
BEGIN SELECT RAISE(ABORT, 'Unknown or inactive location type (see cod, dom loc.type)'); END;

CREATE TRIGGER IF NOT EXISTS trg_par_brd_ins BEFORE INSERT ON par
WHEN NEW.brd IS NOT NULL AND NEW.brd <> '' AND NOT EXISTS
     (SELECT 1 FROM cod WHERE dom = 'par.brd' AND code = NEW.brd AND fact = 1)
BEGIN SELECT RAISE(ABORT, 'Unknown or inactive brand (see cod, dom par.brd)'); END;
CREATE TRIGGER IF NOT EXISTS trg_par_brd_upd BEFORE UPDATE OF brd ON par
WHEN NEW.brd IS NOT NULL AND NEW.brd <> '' AND NOT EXISTS
     (SELECT 1 FROM cod WHERE dom = 'par.brd' AND code = NEW.brd AND fact = 1)
BEGIN SELECT RAISE(ABORT, 'Unknown or inactive brand (see cod, dom par.brd)'); END;
CREATE TRIGGER IF NOT EXISTS trg_inl_ctype_ins BEFORE INSERT ON inl
WHEN NEW.ctype IS NOT NULL AND NOT EXISTS
     (SELECT 1 FROM cod WHERE dom = 'inl.ctype' AND code = NEW.ctype AND fact = 1)
BEGIN SELECT RAISE(ABORT, 'Unknown or inactive cost type (see cod, dom inl.ctype)'); END;

CREATE TRIGGER IF NOT EXISTS trg_inl_ctype_upd BEFORE UPDATE OF ctype ON inl
WHEN NEW.ctype IS NOT NULL AND NOT EXISTS
     (SELECT 1 FROM cod WHERE dom = 'inl.ctype' AND code = NEW.ctype AND fact = 1)
BEGIN SELECT RAISE(ABORT, 'Unknown or inactive cost type (see cod, dom inl.ctype)'); END;

-- Starting content.
INSERT OR IGNORE INTO cod (dom, code, name, des, sort, flog) VALUES
-- Third party roles (logic) - one letter each, combined in trd.role
('trd.role','O','Own company','Our company: owns stock, places orders',1,1),
('trd.role','C','Customer','Buys from us',2,1),
('trd.role','S','Supplier','Sells to us',3,1),
('trd.role','M','Subcontractor','External manufacturing',4,1),
('trd.role','T','Carrier & services','Transport, customs, insurance, fees',5,1),
('trd.role','P','Prospect','Potential customer',6,1),
-- Reorder rules (logic)
('res.res','0' ,'No restocking','Never flagged',0,1),
('res.res','11','Manual, strict','par1 = safety stock. Alert when stock < par1; qty typed by the user',11,1),
('res.res','12','Manual, inclusive','par1 = safety stock. Alert when stock <= par1; qty typed by the user',12,1),
('res.res','21','Reorder point, fixed qty, strict','par1 = safety stock, par2 = reorder qty. Stock < par1 -> order par2',21,1),
('res.res','22','Reorder point, fixed qty, inclusive','par1 = safety stock, par2 = reorder qty. Stock <= par1 -> order par2',22,1),
('res.res','31','Min/Max, order-up-to, strict','par1 = MIN, par2 = MAX. Stock < par1 -> order up to par2',31,1),
('res.res','32','Min/Max, order-up-to, inclusive','par1 = MIN, par2 = MAX. Stock <= par1 -> order up to par2',32,1),
('res.res','40','Periodic','par1 = reorder interval (days), par2 = reorder qty',40,1),
('res.res','50','MRP','Stub - no engine logic yet',50,1),
('res.res','51','MRP II','Stub - no engine logic yet',51,1),
('res.res','60','DDMRP','par1 = buffer profile number (Parameters > DDMRP), par2 = ADU typed by hand (0 = calculated from deliveries), par3 = lead time in days typed by hand (0 = from the supplier)',60,1),
('res.res','61','DDMRP, Poisson','As 60, red zone from a Poisson distribution at the profile''s service level — slow, lumpy parts',61,1),
('res.res','62','DDMRP, Poisson, fixed-lot rounding','As 61, ordered in whole lots: green = one lot (supplier multiple, else minimum)',62,1),
-- Order type (logic)
('orh.type','PO','Purchase order','To a supplier - V1',1,1),
('orh.type','SO','Sales order','From a customer - later',2,1),
('orh.type','MO','Manufacturing order','Make list - V2',3,1),
-- PO status (logic)
('orh.stat.PO','DRAFT','Draft','Created, fully editable',1,1),
('orh.stat.PO','SENT','Sent','Sent to supplier; only expected dates editable',2,1),
('orh.stat.PO','PARTIAL','Partially received','At least one receipt, lines still open',3,1),
('orh.stat.PO','CLOSED','Closed','All lines received or closed short',4,1),
('orh.stat.PO','CANCELLED','Cancelled','Cancelled before any receipt',5,1),
-- Movement type (logic)
('mvh.type','RS','Receipt supplier','Stock + , from a PO line',1,1),
('mvh.type','DC','Delivery customer','Stock - , from an SO line',2,1),
('mvh.type','RC','Return customer','Stock + , customer sends goods back',3,1),
('mvh.type','RT','Return to supplier','Stock - , we send goods back',4,1),
('mvh.type','MI','Material issue','Stock - , components taken by a manufacturing order',9,1),
('mvh.type','MR','Production receipt','Stock + , parts made by a manufacturing order',10,1),
('mvh.type','AI','Adjustment in','Stock + , count surplus, found stock (reason required)',5,1),
('mvh.type','AO','Adjustment out','Stock - , count shortage, damage, loss (reason required)',6,1),
('mvh.type','TR','Transfer','Stock moved between locations / bins, same owner',7,1),
('mvh.type','OB','Opening balance','The stock the system started with, so every stock row traces to a document',8,1),
-- Invoice type (logic)
('inh.type','SI','Supplier invoice','Invoice for goods received (RS)',1,1),
('inh.type','CI','Cost invoice','Freight, customs, insurance, fees - allocated via coa',2,1),
('inh.type','CU','Customer invoice','Invoice for goods delivered (DC)',3,1),
('inh.type','CN','Credit note','Credit note (customer or supplier)',4,1),
-- Location type (data)
('loc.type','WH','Warehouse','Own company stock location',1,0),
('loc.type','PL','Plant','Own company production site',2,0),
('loc.type','ST','Ship-to','Customer delivery address',3,0),
('loc.type','BT','Bill-to','Customer invoicing address',4,0),
('loc.type','SF','Ship-from','Supplier shipping address',5,0),
('loc.type','CS','Consignment','Our stock held at a customer / supplier / subcontractor',6,0),
-- Cost type (data)
('inl.ctype','FR','Freight','Transport cost',1,0),
('inl.ctype','CU','Customs','Duties and customs fees',2,0),
('inl.ctype','IN','Insurance','Transport insurance',3,0),
('inl.ctype','FE','Fees','Bank, handling and other fees',4,0),
('inl.ctype','OT','Other','Anything else',5,0),
-- Permission areas (logic) - each one covers a part of the software
('prm.dom','PAR','Parts and stock','Look up parts, see stock and part details',1,1),
('prm.dom','PSU','Part suppliers','Supplier references, prices, packaging',2,1),
('prm.dom','RES','Reorder rules','The restocking rule of a part at a location',3,1),
('prm.dom','REO','Reordering','Run the reorder and turn it into draft orders',4,1),
('prm.dom','PO','Purchase orders','Orders to suppliers (level 3 = send below the supplier minimum)',5,1),
('prm.dom','RCV','Receipts and returns','Receive and return goods (level 3 = cancel a receipt line)',6,1),
('prm.dom','MOV','Stock movements','Adjustments and transfers',7,1),
('prm.dom','INV','Invoices','Supplier, credit and cost invoices (level 3 = delete)',8,1),
('prm.dom','TRD','Third parties','Companies and their locations (level 3 = delete)',9,1),
('prm.dom','USR','Users','Users, profiles and permissions',10,1),
('prm.dom','SET','Settings','Codebook and general settings',11,1),
-- Permission levels (logic)
('prm.lvl','0','None','Cannot open this part of the software',0,1),
('prm.lvl','1','Read','Can look, cannot change anything',1,1),
('prm.lvl','2','Create and edit','Normal day-to-day work',2,1),
('prm.lvl','3','Approve and override','Can force, cancel and delete',3,1),
('prm.lvl','9','Administrator','Everything, including the settings',9,1);

-- ───────────────────────── Change log ─────────────────────────
-- Who changed what and when: one row per field changed, old and new value on
-- the same row. act U = field changed, C = record created, D = record removed
-- (fld '*', a short summary of the record in new / old). Written by the API
-- (audit.py), never by hand. Kept cfg 'log.days' days; empty = forever.
CREATE TABLE IF NOT EXISTS log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    dcre    TEXT NOT NULL,                         -- when, date + time (UTC)
    usr     INTEGER REFERENCES usr(id),            -- who (empty = the software itself)
    tbl     TEXT NOT NULL,                         -- table code (par, psu, orl...)
    rec     TEXT NOT NULL,                         -- record as shown: P100, P100 / SUP, PO-26-0012 / 2
    fld     TEXT NOT NULL,                         -- field code; '*' = the whole record
    lab     TEXT,                                  -- field name at the time (from the dictionary)
    old     TEXT,                                  -- value before
    new     TEXT,                                  -- value after
    act     TEXT NOT NULL DEFAULT 'U' CHECK (act IN ('U','C','D')),
    sku     TEXT,                                  -- part concerned, for the part's History tab
    tpy     TEXT                                   -- third party concerned (code), for its History tab
);
CREATE INDEX IF NOT EXISTS idx_log_dcre ON log(dcre);
CREATE INDEX IF NOT EXISTS idx_log_rec  ON log(tbl, rec);
CREATE INDEX IF NOT EXISTS idx_log_sku  ON log(sku);
CREATE INDEX IF NOT EXISTS idx_log_tpy  ON log(tpy);

-- ───────────────────────── Reports ─────────────────────────
-- A report is a definition, not code (reports.py): a data source, columns,
-- filters (some asked at run time), grouping with totals, sort — as JSON.
-- Standard reports (fstd = 1) ship with the software, are refreshed at every
-- start and are read-only: copy one to adapt it.
CREATE TABLE IF NOT EXISTS rpt (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    code    TEXT UNIQUE,                           -- standard reports only (STD-...)
    name    TEXT NOT NULL,
    des     TEXT,                                  -- what it shows, in words
    src     TEXT NOT NULL,                         -- data source (STOCK, STOCK_AT, MOVES, PO_LINES...)
    def     TEXT NOT NULL,                         -- the definition, JSON
    fstd    INTEGER NOT NULL DEFAULT 0 CHECK (fstd IN (0,1)),  -- standard: read-only
    fshr    INTEGER NOT NULL DEFAULT 1 CHECK (fshr IN (0,1)),  -- shared with everyone (0 = only its author)
    cre     INTEGER REFERENCES usr(id),            -- author (empty for a standard report)
    dcre    TEXT                                   -- created at (UTC)
);

-- ───────────────────────── Manufacturing: bills of materials ─────────────────────────
-- A bill of materials (manufacturing.py): what one made part is built from.
-- A part can have several revisions (A, B, C…); the one that applies on a day
-- is the RELEASED revision valid that day whose validity starts latest — so a
-- revision dated 3–17 November overrides the open one, which comes back by
-- itself on the 18th. Lines: components per bom.qty of the part (a batch of 1,
-- 10, 100…), in each component's stock unit, plus scrap %.
CREATE TABLE IF NOT EXISTS bom (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),     -- the part made
    rev     TEXT NOT NULL,                         -- revision: A, B, C… (or the engineer's own)
    stat    TEXT NOT NULL DEFAULT 'DRAFT' CHECK (stat IN ('DRAFT','RELEASED','OBSOLETE')),
    dfrom   TEXT,                                  -- valid from (empty = always)
    dto     TEXT,                                  -- valid to (empty = open)
    qty     REAL NOT NULL DEFAULT 1 CHECK (qty > 0),   -- the lines are for this many of the part
    note    TEXT,
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT,                                  -- created at (UTC)
    drel    TEXT,                                  -- released at (UTC)
    urel    INTEGER REFERENCES usr(id),            -- released by
    UNIQUE (sku, rev)
);
CREATE INDEX IF NOT EXISTS idx_bom_sku ON bom(sku, stat);

CREATE TABLE IF NOT EXISTS bml (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    bom     INTEGER NOT NULL REFERENCES bom(id),
    line    INTEGER NOT NULL,
    sku     TEXT NOT NULL REFERENCES par(sku),     -- the component
    qty     REAL NOT NULL CHECK (qty > 0),         -- per bom.qty of the part, in the component's stock unit
    scrap   REAL NOT NULL DEFAULT 0 CHECK (scrap >= 0 AND scrap < 100),   -- % lost in production
    fphan   INTEGER NOT NULL DEFAULT 0 CHECK (fphan IN (0,1)),  -- phantom: its own BOM is used in place,
                                                               -- it is never made on an order of its own
    fbfl    INTEGER NOT NULL DEFAULT 0 CHECK (fbfl IN (0,1)),   -- backflush: consumed when the part is
                                                               -- reported made, not picked (screws, glue)
    opr     INTEGER,                               -- routing operation it is consumed at (routings)
    note    TEXT,
    UNIQUE (bom, line)
);
CREATE INDEX IF NOT EXISTS idx_bml_sku ON bml(sku);

-- ───────────────────────── Manufacturing: cost centres, labour, routings ─────────────────────────
-- A cost centre (ccn) is the planning unit of the plant: Turning small, Turning
-- big, Painting… a group of alike machines. Capacity per working day =
-- machines x hours per shift x shifts x efficiency %; machine time costs rate.
CREATE TABLE IF NOT EXISTS ccn (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    code    TEXT NOT NULL UNIQUE,
    name    TEXT NOT NULL,
    loc     INTEGER REFERENCES loc(id),            -- the plant / warehouse it belongs to (empty = any)
    nmach   INTEGER NOT NULL DEFAULT 1 CHECK (nmach >= 0),   -- machines (or stations)
    hshift  REAL NOT NULL DEFAULT 8 CHECK (hshift >= 0),     -- hours in a shift
    nshift  INTEGER NOT NULL DEFAULT 1 CHECK (nshift >= 0),  -- shifts a day
    days    TEXT NOT NULL DEFAULT '12345',         -- working weekdays, 1 = Monday … 7 = Sunday
    eff     REAL NOT NULL DEFAULT 100 CHECK (eff > 0 AND eff <= 200),   -- efficiency %
    rate    REAL NOT NULL DEFAULT 0 CHECK (rate >= 0), -- machine cost per hour (base currency)
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),
    note    TEXT,
    frent   INTEGER NOT NULL DEFAULT 0 CHECK (frent IN (0,1))  -- rented equipment: available only while a rental (rnt) runs;
                                                   -- rate = its planned cost per hour (day rate / hours a day)
);

-- Labour types (lab): machinist, painter, assembler, setter… each with its own
-- hourly rate and the people available (capacity = people x hours a day x eff %).
CREATE TABLE IF NOT EXISTS lab (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    code    TEXT NOT NULL UNIQUE,
    name    TEXT NOT NULL,
    rate    REAL NOT NULL DEFAULT 0 CHECK (rate >= 0), -- cost per hour (base currency)
    srate   REAL CHECK (srate IS NULL OR srate >= 0),  -- selling price per hour, for the labour of a kit sold (base currency)
    npeop   INTEGER NOT NULL DEFAULT 1 CHECK (npeop >= 0),   -- people
    hday    REAL NOT NULL DEFAULT 8 CHECK (hday >= 0),       -- hours a day each
    days    TEXT NOT NULL DEFAULT '12345',
    eff     REAL NOT NULL DEFAULT 100 CHECK (eff > 0 AND eff <= 200),
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),
    note    TEXT
);

-- Working calendar exceptions: from / to, the hours a day instead of the normal
-- ones (0 = closed: bank holiday, summer shutdown; 8 on a Saturday = overtime),
-- for one cost centre, one labour type, or the whole plant (both empty).
-- Cost centre hours are per machine and per shift; labour hours per person.
CREATE TABLE IF NOT EXISTS cal (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    dfrom   TEXT NOT NULL,
    dto     TEXT NOT NULL,
    ccn     INTEGER REFERENCES ccn(id),
    lab     INTEGER REFERENCES lab(id),
    hours   REAL NOT NULL DEFAULT 0 CHECK (hours >= 0),
    note    TEXT
);

-- A routing (rtg): how a made part is made — operations 10, 20, 30… each on a
-- cost centre, with machine time (setup per order + run per unit) and the labour
-- it takes (rtl: labour type, people, setup and run hours). Revisions and
-- validity work exactly like the bills of materials.
CREATE TABLE IF NOT EXISTS rtg (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),
    rev     TEXT NOT NULL,
    stat    TEXT NOT NULL DEFAULT 'DRAFT' CHECK (stat IN ('DRAFT','RELEASED','OBSOLETE')),
    dfrom   TEXT,
    dto     TEXT,
    note    TEXT,
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT,
    drel    TEXT,
    urel    INTEGER REFERENCES usr(id),
    UNIQUE (sku, rev)
);
CREATE INDEX IF NOT EXISTS idx_rtg_sku ON rtg(sku, stat);

CREATE TABLE IF NOT EXISTS rto (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    rtg     INTEGER NOT NULL REFERENCES rtg(id),
    opr     INTEGER NOT NULL,                      -- operation number: 10, 20, 30…
    name    TEXT NOT NULL,                         -- Cut, Weld, Paint…
    ccn     INTEGER NOT NULL REFERENCES ccn(id),
    setup   REAL NOT NULL DEFAULT 0 CHECK (setup >= 0),   -- machine hours per order
    run     REAL NOT NULL DEFAULT 0 CHECK (run >= 0),     -- machine hours per unit
    wait    REAL NOT NULL DEFAULT 0 CHECK (wait >= 0),    -- days of queue / move / drying after it
    note    TEXT,
    sub     INTEGER REFERENCES trd(id),            -- subcontracted: done by this subcontractor (no machine, no labour here)
    sprice  REAL,                                  -- subcontract price per unit (base currency)
    slead   INTEGER,                               -- subcontractor's lead time, days
    UNIQUE (rtg, opr)
);

CREATE TABLE IF NOT EXISTS rtl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    rto     INTEGER NOT NULL REFERENCES rto(id),
    lab     INTEGER NOT NULL REFERENCES lab(id),
    npeop   REAL NOT NULL DEFAULT 1 CHECK (npeop > 0),    -- people on it at the same time
    setup   REAL NOT NULL DEFAULT 0 CHECK (setup >= 0),   -- hours per order, each
    run     REAL NOT NULL DEFAULT 0 CHECK (run >= 0)      -- hours per unit, each
);

-- Manufacturing order operations, frozen from the routing at release (mop) with
-- their planned labour (mol); the reports of the operators (mcf: good and scrap
-- quantity, machine hours) with the labour hours they booked (mcl). Costs are
-- frozen on the report at the rates of the day, base currency.
CREATE TABLE IF NOT EXISTS mop (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    orh     INTEGER NOT NULL REFERENCES orh(id),
    opr     INTEGER NOT NULL,
    name    TEXT NOT NULL,
    ccn     INTEGER NOT NULL REFERENCES ccn(id),
    setup   REAL NOT NULL DEFAULT 0,
    run     REAL NOT NULL DEFAULT 0,
    wait    REAL NOT NULL DEFAULT 0,
    dstart  TEXT,                                  -- planned start of the operation
    dend    TEXT,                                  -- planned end
    sub     INTEGER REFERENCES trd(id),            -- subcontracted operation (copied from the routing)
    sprice  REAL,
    slead   INTEGER,
    UNIQUE (orh, opr)
);
CREATE TABLE IF NOT EXISTS mol (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    mop     INTEGER NOT NULL REFERENCES mop(id),
    lab     INTEGER NOT NULL REFERENCES lab(id),
    npeop   REAL NOT NULL DEFAULT 1,
    setup   REAL NOT NULL DEFAULT 0,
    run     REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mcf (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    orh     INTEGER NOT NULL REFERENCES orh(id),
    mop     INTEGER REFERENCES mop(id),            -- empty = an order with no routing
    ddoc    TEXT NOT NULL,                         -- the day it was done
    qgood   REAL NOT NULL DEFAULT 0 CHECK (qgood >= 0),
    qscrap  REAL NOT NULL DEFAULT 0 CHECK (qscrap >= 0),
    mh      REAL NOT NULL DEFAULT 0 CHECK (mh >= 0),   -- machine hours
    mcost   REAL NOT NULL DEFAULT 0,               -- machine hours x the cost centre rate then
    mvh     INTEGER REFERENCES mvh(id),            -- the receipt it posted (last operation)
    mbf     INTEGER REFERENCES mvh(id),            -- the backflush issue it posted
    usr     INTEGER REFERENCES usr(id),
    dcre    TEXT,
    note    TEXT,
    fcan    INTEGER NOT NULL DEFAULT 0 CHECK (fcan IN (0,1))
);
CREATE INDEX IF NOT EXISTS idx_mcf_orh ON mcf(orh);
CREATE TABLE IF NOT EXISTS mcl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    mcf     INTEGER NOT NULL REFERENCES mcf(id),
    lab     INTEGER NOT NULL REFERENCES lab(id),
    hours   REAL NOT NULL CHECK (hours >= 0),
    cost    REAL NOT NULL DEFAULT 0                -- hours x the labour rate then
);
CREATE INDEX IF NOT EXISTS idx_orh_msku ON orh(msku, type, stat);

-- ───────────────────────── Equipment rentals (rental.py) ─────────────────────────
-- Rented equipment is a cost centre (ccn.frent = 1) that only exists while a
-- rental runs: booked from dfrom to dto, hday usable hours a day, at a day rate.
-- The rental is paid on a PO (fee lines RNT: the days; RNX: damage / over-usage,
-- charged to one MO, orl.rmo). Operators report hours on it like on any cost
-- centre (at its planned rate); when the equipment is back and the cost is
-- known, "settle" shares it over the MOs that used it (rna): the booked days by
-- hours used, the extra days by the reason of the extension (rnt.xrsn), the
-- incident fees to their MO — and corrects each MO's actual cost by the difference.
CREATE TABLE IF NOT EXISTS rnt (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    num     TEXT UNIQUE,                           -- RN26-0001
    own     INTEGER NOT NULL REFERENCES trd(id),
    loc     INTEGER NOT NULL REFERENCES loc(id),   -- the plant it is used at
    ccn     INTEGER NOT NULL REFERENCES ccn(id),   -- the rented equipment (a cost centre with frent = 1)
    sup     INTEGER NOT NULL REFERENCES trd(id),   -- rented from
    dfrom   TEXT NOT NULL,                         -- first day booked
    dto     TEXT NOT NULL,                         -- last day booked (extensions move it)
    dbook   TEXT NOT NULL,                         -- last day of the first booking (what was planned)
    hday    REAL NOT NULL DEFAULT 8 CHECK (hday > 0),        -- usable hours a day
    drate   REAL NOT NULL CHECK (drate >= 0),      -- price per day (base currency)
    dret    TEXT,                                  -- returned: last day it was kept
    stat    TEXT NOT NULL DEFAULT 'BOOKED' CHECK (stat IN ('BOOKED','RETURNED','SETTLED','CANCELLED')),
    po      INTEGER REFERENCES orh(id),            -- the PO that pays for it
    xrsn    TEXT,                                  -- why it was kept longer, cod dom 'rnt.rsn' (set at settlement)
    xmo     INTEGER REFERENCES orh(id),            -- the MO the extra days are charged to (reasons MO / MAT / CUS)
    xnote   TEXT,
    note    TEXT,
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT,
    dset    TEXT,                                  -- settled at (UTC)
    uset    INTEGER REFERENCES usr(id),
    dep     INTEGER REFERENCES dep(id)
);
CREATE INDEX IF NOT EXISTS idx_rnt_ccn ON rnt(ccn, stat);
CREATE TABLE IF NOT EXISTS rna (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    rnt     INTEGER NOT NULL REFERENCES rnt(id),
    mo      INTEGER NOT NULL REFERENCES orh(id),
    hours   REAL NOT NULL DEFAULT 0,               -- machine hours reported on the equipment during the rental
    base    REAL NOT NULL DEFAULT 0,               -- its share of the booked days
    ext     REAL NOT NULL DEFAULT 0,               -- its share of the extra days
    fee     REAL NOT NULL DEFAULT 0,               -- incident fees charged to it
    mach    REAL NOT NULL DEFAULT 0,               -- already on the MO at the planned rate (its reports)
    adj     REAL NOT NULL DEFAULT 0,               -- base + ext + fee - mach: the correction put on the MO
    UNIQUE (rnt, mo)
);

-- ───────────────────────── Finance (finance.py) ─────────────────────────
-- The software does not keep the books: it hands the accountant clean, balanced,
-- locked journal entries. Every document that moves money or stock value
-- (invoices, movements, MO reports and closes, landed cost corrections, rental
-- settlements) is POSTED into one journal (jeh / jel) in the base currency; an
-- entry is never edited — a change on its document posts a correction (the
-- difference). Entries go out in export batches (jex): a CSV file and a pull API.
--
-- Which account: the line's ACCOUNT FAMILY (cod acc.fam: on the part, the fee
-- type, the cost type) + the FLOW (sale, cost of sales, stock… cod acc.flow) +
-- department + VAT regime + company -> the account, by the determination table
-- (gld): the most specific row wins (VAT regime 8, department 4, family 2,
-- company 1), empty = any. VAT goes by the tax table (gtx).
CREATE TABLE IF NOT EXISTS gla (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    own     INTEGER REFERENCES trd(id),            -- empty = every own company
    code    TEXT NOT NULL,
    name    TEXT NOT NULL,
    kind    TEXT NOT NULL DEFAULT 'X' CHECK (kind IN ('A','L','Q','I','X')),  -- asset, liability, equity, income, expense
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),
    note    TEXT,
    UNIQUE (own, code)
);
CREATE TABLE IF NOT EXISTS gld (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    own     INTEGER REFERENCES trd(id),            -- empty = any company
    flow    TEXT NOT NULL,                         -- cod acc.flow
    fam     TEXT,                                  -- cod acc.fam; empty = any family
    dep     INTEGER REFERENCES dep(id),            -- empty = any department
    vreg    TEXT,                                  -- DOM / EU / EXP; empty = any
    acc     TEXT NOT NULL,                         -- account code (gla)
    note    TEXT
);
CREATE TABLE IF NOT EXISTS gtx (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    own     INTEGER REFERENCES trd(id),
    side    TEXT NOT NULL CHECK (side IN ('S','P')), -- sales / purchases
    vreg    TEXT NOT NULL,                         -- DOM / EU / EXP
    rate    REAL,                                  -- the VAT rate %; empty = any rate
    code    TEXT NOT NULL,                         -- the tax code the accounting software knows (S23, EU-RC…)
    acc     TEXT,                                  -- VAT account (empty = no VAT posted)
    fself   INTEGER NOT NULL DEFAULT 0 CHECK (fself IN (0,1)),  -- reverse charge: input and output VAT both posted
    srate   REAL,                                  -- self-assessed rate (empty = the line's rate)
    acc2    TEXT,                                  -- reverse charge: the output VAT account
    note    TEXT
);
CREATE TABLE IF NOT EXISTS jeh (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    num     TEXT UNIQUE,                           -- JE26-000001
    own     INTEGER NOT NULL REFERENCES trd(id),
    jnl     TEXT NOT NULL,                         -- journal code (SAL, PUR, STK, MFG — Parameters > Finance)
    ddoc    TEXT NOT NULL,                         -- accounting date
    src     TEXT NOT NULL,                         -- INV invoice · MV movement · MCF MO report · MOC MO close · CVA landed
                                                   -- cost correction · RNA rental settlement
    sid     INTEGER NOT NULL,                      -- its id
    snum    TEXT,                                  -- its number, as people say it
    kind    TEXT NOT NULL DEFAULT 'P' CHECK (kind IN ('P','C')),  -- first posting / correction
    txt     TEXT,
    dcre    TEXT,
    cre     INTEGER REFERENCES usr(id),
    jex     INTEGER REFERENCES jex(id),            -- the export batch it went out in (empty = not exported)
    erp     TEXT,                                  -- ERPNext: the Journal Entry it became (empty = not sent)
    erpd    TEXT,                                  -- ERPNext: sent at
    erpe    TEXT                                   -- ERPNext: why the last attempt failed
);
CREATE INDEX IF NOT EXISTS idx_jeh_src ON jeh(src, sid);
CREATE INDEX IF NOT EXISTS idx_jeh_jex ON jeh(jex, own, ddoc);
CREATE TABLE IF NOT EXISTS jel (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    jeh     INTEGER NOT NULL REFERENCES jeh(id),
    line    INTEGER NOT NULL,
    acc     TEXT NOT NULL,
    flow    TEXT NOT NULL,
    rkey    TEXT NOT NULL,                         -- what it is in its document (one key = one account, kept once posted)
    dr      REAL NOT NULL DEFAULT 0,
    cr      REAL NOT NULL DEFAULT 0,
    party   TEXT,                                  -- customer / supplier code (debtors, creditors, GRNI)
    vcod    TEXT,                                  -- tax code
    vbase   REAL,                                  -- VAT lines: the base
    dep     TEXT, prj TEXT, loc TEXT,              -- analytic dimensions (codes)
    sku     TEXT,
    cur     TEXT, famt REAL,                       -- the amount in the document currency (signed), when not the base
    txt     TEXT,
    UNIQUE (jeh, line)
);
CREATE INDEX IF NOT EXISTS idx_jel_jeh ON jel(jeh);
CREATE TABLE IF NOT EXISTS jex (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    num     TEXT UNIQUE,                           -- EX26-0001
    own     INTEGER NOT NULL REFERENCES trd(id),
    dto     TEXT NOT NULL,                         -- entries dated up to this day
    nent    INTEGER, nlin INTEGER, dr REAL, cr REAL,
    fclose  INTEGER NOT NULL DEFAULT 0,            -- the period was closed with it
    dcre    TEXT,
    cre     INTEGER REFERENCES usr(id)
);

-- The ERPNext connector (erpnext.py): what a Freyja code is called in ERPNext.
-- kind CO = own company code -> ERPNext Company; CC = own company code -> its default Cost Center;
-- ACC = account code -> ERPNext Account; DEP = department code -> ERPNext Cost Center.
CREATE TABLE IF NOT EXISTS erm (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    kind    TEXT NOT NULL CHECK (kind IN ('CO','CC','ACC','DEP')),
    own     INTEGER REFERENCES trd(id),            -- empty = every own company
    code    TEXT NOT NULL,
    ext     TEXT NOT NULL,                         -- the ERPNext name
    UNIQUE (kind, own, code)
);

-- ───────────────────────── Departments ─────────────────────────
-- A flat list of departments (Parts, Workshop, Manufacturing…), per own company
-- (own empty = shared by all). Every document header and line carries one, for
-- the analytics and the finance exports. Nobody has to type it: a user has a
-- home department, a header takes its creator's, a line its header's, and a
-- movement / invoice line the one of the order line it comes from (triggers below).
CREATE TABLE IF NOT EXISTS dep (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    own     INTEGER REFERENCES trd(id),
    code    TEXT NOT NULL,
    name    TEXT NOT NULL,
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),
    note    TEXT,
    UNIQUE (own, code)
);

-- ───────────────────────── Picking ─────────────────────────
-- A picking list is an order of type PK (orh / orl): what to take from which
-- bin for one sales order (orh.src) at one warehouse (loc.fpick = 1). Each line
-- points to its sales order line (orl.src) and bin; its stock is held while the
-- list is OPEN; "done" posts the delivery (DC) of what was picked (picking.py).
-- Until 4.9 picking lists had their own tables pkh / pkl (migrated by upgrade.py).
CREATE INDEX IF NOT EXISTS idx_orh_type_stat ON orh(type, stat, loc);

-- ───────────────────────── Replacements ─────────────────────────
-- Part A replaced by part B (superseded, successor): A is not deleted, it
-- points to B. typ 1 one-way (B can go for A, not back) / 2 two-way
-- (interchangeable). Never erased: undone = closed (dend), kept as history.
-- At most one open replacement per old part (replacements.py).
CREATE TABLE IF NOT EXISTS rpl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    old     TEXT NOT NULL REFERENCES par(sku),     -- the part replaced
    new     TEXT NOT NULL REFERENCES par(sku),     -- the part replacing it
    typ     TEXT NOT NULL DEFAULT '1' CHECK (typ IN ('1','2')),
    dfrom   TEXT NOT NULL,                         -- replaced since (date)
    rsn     TEXT,                                  -- why (new design, supplier change...)
    cre     INTEGER REFERENCES usr(id),            -- who entered it
    dcre    TEXT,                                  -- entered at (UTC)
    dend    TEXT,                                  -- closed at (UTC): replaced again, or undone
    uend    INTEGER REFERENCES usr(id)             -- who closed it
);
CREATE INDEX IF NOT EXISTS idx_rpl_old ON rpl(old, dend);
CREATE INDEX IF NOT EXISTS idx_rpl_new ON rpl(new, dend);

-- Alternatives (alternatives.py): parts that can be sold one for the other —
-- an equivalent from another brand, an aftermarket part. Unlike a replacement
-- both stay alive: each is bought, stocked and reordered on its own, their
-- stock is never added together. One row per pair: b can go for a, and when
-- ftwo = 1 a can go for b too.
CREATE TABLE IF NOT EXISTS alt (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    a       TEXT NOT NULL REFERENCES par(sku),
    b       TEXT NOT NULL REFERENCES par(sku),     -- can be delivered instead of a
    ftwo    INTEGER NOT NULL DEFAULT 1 CHECK (ftwo IN (0,1)),   -- 1 both ways · 0 only b for a
    note    TEXT,                                  -- e.g. "longer thread", "needs adapter"
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT,
    UNIQUE (a, b),
    CHECK (a <> b)
);
CREATE INDEX IF NOT EXISTS idx_alt_b ON alt(b);

-- Lost sales (lostsales.py): what a customer asked for and did not get. Typed
-- at the counter / on the phone, or recorded when a quotation is lost or an
-- order line is closed short. Reasons whose code number is 1 count as demand:
-- for an own company that ticks it (trd.flsd), they go into the usage (ADU).
CREATE TABLE IF NOT EXISTS lsl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    dlost   TEXT NOT NULL,                         -- the day it was lost
    loc     INTEGER NOT NULL REFERENCES loc(id),   -- the warehouse it would have gone from
    own     INTEGER NOT NULL REFERENCES trd(id),   -- our company (of that warehouse)
    sku     TEXT REFERENCES par(sku),              -- the part (empty = not in our parts: see ask)
    ask     TEXT,                                  -- what was asked for, as said / typed
    qty     REAL NOT NULL CHECK (qty > 0),
    trd     INTEGER REFERENCES trd(id),            -- the customer (empty = walk-in, unknown)
    rsn     TEXT NOT NULL,                         -- why, cod dom 'lsl.rsn' (Number 1 = counts as demand)
    note    TEXT,
    src     TEXT NOT NULL DEFAULT 'M' CHECK (src IN ('M','Q','S')),  -- M typed · Q quotation lost · S order line closed short
    orl     INTEGER REFERENCES orl(id),            -- Q / S: the line it comes from
    price   REAL,                                  -- net unit price it would have sold at, when known
    cur     TEXT,
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT
);
CREATE INDEX IF NOT EXISTS idx_lsl_sku ON lsl(sku, loc, dlost);
CREATE INDEX IF NOT EXISTS idx_lsl_date ON lsl(dlost);

-- Manufacturer price files (pricefile.py): how one supplier's file is laid
-- out — which column holds what — saved once, used for every new price list.
CREATE TABLE IF NOT EXISTS pfm (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    trd     INTEGER NOT NULL UNIQUE REFERENCES trd(id),   -- the supplier
    map     TEXT NOT NULL,                         -- JSON {field: column header as in their file}
    hrow    INTEGER NOT NULL DEFAULT 1,            -- the row holding the headers (1 = first)
    cur     TEXT,                                  -- currency of the file when it has no column for it
    tolp    REAL,                                  -- price change over this % is held for a look (empty = 20)
    fnew    INTEGER NOT NULL DEFAULT 0 CHECK (fnew IN (0,1)),  -- create the parts not known yet
    upd     TEXT                                   -- last used (UTC)
);


-- ═══════════════ S&OP — sales and operations planning ═══════════════
-- Monthly, per product family (par.ctg). A scenario (sops) holds a demand plan
-- and a supply plan per family and month (sopv); one scenario is the official
-- plan (fbase). The decisions of the monthly review are logged (sopd).
CREATE TABLE IF NOT EXISTS sops (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL UNIQUE,
    note    TEXT,
    fbase   INTEGER NOT NULL DEFAULT 0 CHECK (fbase IN (0,1)),   -- the official plan
    src     INTEGER REFERENCES sops(id),           -- copied from
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT
);
CREATE TABLE IF NOT EXISTS sopv (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sops    INTEGER NOT NULL REFERENCES sops(id),
    fam     TEXT NOT NULL,                         -- family = part category (par.ctg), '' = none
    ym      TEXT NOT NULL,                         -- month 'YYYY-MM'
    dem     REAL,                                  -- demand plan, units
    sup     REAL,                                  -- supply plan (made + bought), units
    note    TEXT,
    UNIQUE (sops, fam, ym)
);
CREATE TABLE IF NOT EXISTS sopd (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ym      TEXT NOT NULL,                         -- the review (month) it was decided in
    sops    INTEGER REFERENCES sops(id),
    fam     TEXT,                                  -- empty = every family
    txt     TEXT NOT NULL,
    owner   TEXT,                                  -- who carries it out
    due     TEXT,
    stat    TEXT NOT NULL DEFAULT 'OPEN' CHECK (stat IN ('OPEN','DONE','DROPPED')),   -- cod dom 'sopd.stat'
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT,
    dclo    TEXT
);

-- ═══════════════ Serial and lot numbers ═══════════════
-- The numbers carried by a movement line of a tracked part (par.trk): one row
-- per lot / serial with its quantity. Stock per number = these rows, signed
-- by the movement type, cancelled lines left out (tracking.py).
CREATE TABLE IF NOT EXISTS mvn (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    mvl     INTEGER NOT NULL REFERENCES mvl(id),
    num     TEXT NOT NULL,                         -- lot or serial number; '' = stock from before the tracking
    qty     REAL NOT NULL CHECK (qty > 0),
    dexp    TEXT                                   -- lot: expiry date
);
CREATE INDEX IF NOT EXISTS idx_mvn_mvl ON mvn(mvl);
CREATE INDEX IF NOT EXISTS idx_mvn_num ON mvn(num);

-- ═══════════════ Part options ═══════════════
-- The options of a made part (the model) and what each choice changes in its
-- bill of materials (partopts.py). Colour is a parameter; the painting is a part.
CREATE TABLE IF NOT EXISTS opt (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),     -- the model
    code    TEXT NOT NULL,                         -- SIZE, COLOUR, WHEELS…
    name    TEXT NOT NULL,
    freq    INTEGER NOT NULL DEFAULT 1 CHECK (freq IN (0,1)),   -- required: the model is not sold without it
    sort    INTEGER NOT NULL DEFAULT 0,
    grp     TEXT,                                  -- heading it is shown under: Frame, Wheels…
    fsku    INTEGER NOT NULL DEFAULT 0 CHECK (fsku IN (0,1)),   -- its choice goes into the build's part number (one option at most)
    fname   INTEGER NOT NULL DEFAULT 0 CHECK (fname IN (0,1)),  -- its choice goes into the build's name, after the size
    fswp    INTEGER NOT NULL DEFAULT 0 CHECK (fswp IN (0,1)),   -- can be changed on a finished build (swaps.py)
    wmin    INTEGER,                               -- … and the minutes it takes
    UNIQUE (sku, code)
);
CREATE TABLE IF NOT EXISTS opv (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    opt     INTEGER NOT NULL REFERENCES opt(id),
    code    TEXT NOT NULL,                         -- L, RED, ZIPP
    name    TEXT NOT NULL,
    price   REAL NOT NULL DEFAULT 0,               -- added to the model's price, base currency
    fdef    INTEGER NOT NULL DEFAULT 0 CHECK (fdef IN (0,1)),   -- proposed first
    fact    INTEGER NOT NULL DEFAULT 1 CHECK (fact IN (0,1)),   -- 0 = no longer offered
    sort    INTEGER NOT NULL DEFAULT 0,
    nogo    TEXT,                                  -- does not go with these choices, 'WHL=ZIPP,BAR=FLT'
    note    TEXT,                                  -- website: a few words, '170 to 180 cm'
    wks     INTEGER,                               -- website: weeks it adds
    swa     TEXT,                                  -- website: colour dot, '#c9281e'
    pics    TEXT,                                  -- website: its pictures (JSON: file, layer, only with)
    moves   TEXT,                                  -- website: layers it shifts (JSON: from, to, x %, y %): a longer stem
    UNIQUE (opt, code)
);
CREATE TABLE IF NOT EXISTS opl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    opv     INTEGER NOT NULL REFERENCES opv(id),
    line    INTEGER NOT NULL,
    act     TEXT NOT NULL CHECK (act IN ('A','R','X')),   -- A add · R instead of · X leave out
    sku     TEXT REFERENCES par(sku),              -- A / R: the part that comes in
    old     TEXT REFERENCES par(sku),              -- R / X: the component of the model it touches
    qty     REAL CHECK (qty IS NULL OR qty > 0),   -- per piece made; R: empty = the quantity replaced
    opr     INTEGER,                               -- operation it is used at
    wth     TEXT,                                  -- only together with another choice, 'SIZE=L'
    UNIQUE (opv, line)
);
CREATE INDEX IF NOT EXISTS idx_opl_sku ON opl(sku);

-- The specs of a part: what it is and what it accepts. The parts of a build are
-- compared with each other (partspecs.py); nobody writes rules between two parts.
CREATE TABLE IF NOT EXISTS psp (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT NOT NULL REFERENCES par(sku),
    line    INTEGER NOT NULL,
    act     TEXT NOT NULL CHECK (act IN ('IS','IN','MAX','MIN')),   -- IS what it is · accepts: IN one of · MAX at most · MIN at least
    spc     TEXT NOT NULL,                         -- data code, cod dom 'par.spc'
    val     TEXT NOT NULL,                         -- 'DISC' · '12X100; 12X142' · '40'
    UNIQUE (sku, act, spc)
);
CREATE INDEX IF NOT EXISTS idx_par_mdl ON par(mdl);

-- Parts swap (swaps.py): the parts that come off the finished build and go back into stock.
CREATE TABLE IF NOT EXISTS swr (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    orh     INTEGER NOT NULL REFERENCES orh(id),   -- the manufacturing order (orh.sws filled in)
    sku     TEXT NOT NULL REFERENCES par(sku),
    qty     REAL NOT NULL CHECK (qty > 0),
    val     REAL NOT NULL DEFAULT 0                -- unit value it comes back at: planned, then what was posted
);
CREATE INDEX IF NOT EXISTS idx_swr_orh ON swr(orh);

-- Workshop (workshop.py): one bike on the stand, any brand.
CREATE TABLE IF NOT EXISTS wsj (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    num     TEXT NOT NULL UNIQUE,                  -- WJ26-0001
    stat    TEXT NOT NULL DEFAULT 'BOOKED' CHECK (stat IN ('BOOKED','IN','WAIT','DONE','OUT','CANCELLED')),
    trd     INTEGER NOT NULL REFERENCES trd(id),   -- the customer
    loc     INTEGER NOT NULL REFERENCES loc(id),   -- the workshop: its parts come from this stock
    sku     TEXT REFERENCES par(sku),              -- one of ours, empty for another brand
    snum    TEXT,                                  -- its serial number / frame number
    bike    TEXT,                                  -- another brand: what it is, in words
    fault   TEXT,                                  -- what the customer says
    work    TEXT,                                  -- what was found and done
    dplan   TEXT,                                  -- the day it is planned
    mech    INTEGER REFERENCES usr(id),            -- the mechanic
    din     TEXT, ddone TEXT, dout TEXT,           -- on the stand / finished / collected
    so      INTEGER REFERENCES orh(id),            -- the sales order of what the customer pays
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT
);
CREATE INDEX IF NOT EXISTS idx_wsj_snum ON wsj(snum);
CREATE TABLE IF NOT EXISTS wsl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    wsj     INTEGER NOT NULL REFERENCES wsj(id),
    line    INTEGER NOT NULL,
    kind    TEXT NOT NULL CHECK (kind IN ('P','L')),            -- part · labour
    sku     TEXT REFERENCES par(sku),
    txt     TEXT,
    qty     REAL NOT NULL CHECK (qty > 0),         -- pieces · minutes
    price   REAL,                                  -- per piece · per hour, without VAT
    payer   TEXT NOT NULL DEFAULT 'C' CHECK (payer IN ('C','W','G')),   -- customer · warranty · goodwill
    osku    TEXT REFERENCES par(sku),              -- the part it replaces on the bike
    onum    TEXT,                                  -- … its serial number
    nnum    TEXT,                                  -- serial number of the new one
    lab     INTEGER REFERENCES lab(id),
    val     REAL,                                  -- unit cost, frozen when the job is done
    UNIQUE (wsj, line)
);
-- Warranty claims on the suppliers.
CREATE TABLE IF NOT EXISTS wcl (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    num     TEXT NOT NULL UNIQUE,                  -- WC26-0001
    wsj     INTEGER NOT NULL REFERENCES wsj(id),
    wsl     INTEGER NOT NULL REFERENCES wsl(id),
    trd     INTEGER NOT NULL REFERENCES trd(id),   -- the supplier
    sku     TEXT NOT NULL REFERENCES par(sku),     -- the part that failed
    qty     REAL NOT NULL,
    snum    TEXT,
    stat    TEXT NOT NULL DEFAULT 'OPEN' CHECK (stat IN ('OPEN','SENT','ACCEPTED','REFUSED')),
    apart   REAL, alab REAL,                       -- asked: the part, the labour (base currency)
    rpart   REAL, rlab REAL, rqty REAL,            -- given: credit for the part, money for the labour, replacement pieces
    rval    REAL,                                  -- what the replacement pieces are worth
    mvh     INTEGER REFERENCES mvh(id),            -- the movement that brought them in
    cn      INTEGER REFERENCES inh(id),            -- the supplier's credit note made from it
    ref     TEXT, rsn TEXT,
    dsent   TEXT, dres TEXT,
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT
);
-- Passport (bikes.py): what was fitted on, taken off, or noted on a numbered piece after it was made.
CREATE TABLE IF NOT EXISTS bfe (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sku     TEXT REFERENCES par(sku),              -- the bike (empty = another brand)
    num     TEXT NOT NULL,
    act     TEXT NOT NULL CHECK (act IN ('FIT','OFF','NUM')),   -- NUM: the serial number of a part already on it
    part    TEXT NOT NULL REFERENCES par(sku),
    qty     REAL NOT NULL DEFAULT 1,
    pnum    TEXT,
    ddoc    TEXT NOT NULL,
    wsj     INTEGER REFERENCES wsj(id),
    cre     INTEGER REFERENCES usr(id),
    dcre    TEXT
);
CREATE INDEX IF NOT EXISTS idx_bfe_num ON bfe(num);

-- Requests collected from the website (website.py), waiting for somebody to turn
-- them into a quotation. Once handled, the personal details are cleared here.
CREATE TABLE IF NOT EXISTS web (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    rid     TEXT NOT NULL UNIQUE,                  -- its id on the website: collected twice = kept once
    dcre    TEXT NOT NULL,                         -- sent at (UTC)
    sku     TEXT NOT NULL,                         -- the model asked for
    opts    TEXT,                                  -- its choices (JSON)
    price   REAL,                                  -- the price the customer saw
    cur     TEXT,
    name    TEXT,
    mail    TEXT,
    note    TEXT,
    stat    TEXT NOT NULL DEFAULT 'NEW' CHECK (stat IN ('NEW','QUOTED','DISMISSED')),
    orh     INTEGER REFERENCES orh(id),            -- the quotation it became
    fauto   INTEGER NOT NULL DEFAULT 0 CHECK (fauto IN (0,1)),  -- ... made without a click
    why     TEXT                                   -- NEW: why it waits for a person although quotations are automatic
);
