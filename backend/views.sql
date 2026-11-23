-- Freyja — views (computed, never stored).
-- Recreated by the app at every startup (main.py) and by the loaders.
-- Query these instead of the raw tables: the type filters are already inside.

DROP VIEW IF EXISTS v_psu;
DROP VIEW IF EXISTS v_qres;
DROP VIEW IF EXISTS v_so_line;
DROP VIEW IF EXISTS v_qto;
DROP VIEW IF EXISTS v_po_line;

-- PO lines with received / in transit / open qty and flags.
-- Received = receipts (RS) minus returns to supplier (RT); cancelled lines (fcan)
-- count for nothing, so a cancelled receipt line reopens the PO line.
--   qty_open  : still expected (sent or partially received PO, not closed short)
--   qty_draft : qty on a DRAFT PO (planned, not yet sent)
--   flate     : open line expected after its need date
--   fover     : open line whose expected date has passed (overdue)
--   fhold     : line on hold — still counts as on order, cannot be received,
--               not flagged late / overdue while held
CREATE VIEW v_po_line AS
SELECT
    l.id, h.id AS po, h.num AS po_num, l.line, h.stat, h.trd, h.own, h.cur, l.sku, l.loc,
    l.qty, l.price, l.dexp, l.dneed, l.fshrt, l.fhold, l.hold,
    COALESCE(r.qty_rcv, 0) AS qty_rcv,
    ROUND(COALESCE(it.qty_transit, 0), 3) AS qty_transit,
    CASE WHEN l.fshrt = 1 OR h.stat NOT IN ('SENT','PARTIAL','CLOSED') THEN 0
         ELSE MAX(l.qty - COALESCE(r.qty_rcv, 0), 0) END AS qty_open,
    CASE WHEN h.stat = 'DRAFT' THEN l.qty ELSE 0 END AS qty_draft,
    CASE WHEN l.fshrt = 0 AND h.stat IN ('SENT','PARTIAL') AND l.qty > COALESCE(r.qty_rcv, 0)
          AND l.fhold = 0 AND l.dexp > l.dneed THEN 1 ELSE 0 END AS flate,
    CASE WHEN l.fshrt = 0 AND h.stat IN ('SENT','PARTIAL') AND l.qty > COALESCE(r.qty_rcv, 0)
          AND l.fhold = 0 AND l.dexp < date('now') THEN 1 ELSE 0 END AS fover
FROM orl l
JOIN orh h ON h.id = l.orh AND h.type = 'PO' AND l.ltyp = 'P'
LEFT JOIN (
    SELECT ml.orl, SUM(CASE WHEN mh.type = 'RS' THEN ml.qty ELSE -ml.qty END) AS qty_rcv
    FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh AND mh.type IN ('RS', 'RT')
    WHERE ml.fcan = 0
    GROUP BY ml.orl
) r ON r.orl = l.id
-- In transit: received on a supplier invoice in advance, not arrived yet
-- (included in qty_rcv; arrivals and returns from transit take it down).
LEFT JOIN (
    SELECT ml.orl, SUM(CASE WHEN mh.type = 'RS' THEN ml.qty ELSE -ml.qty END) AS qty_transit
    FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh AND mh.type IN ('RS', 'RT', 'TR')
    WHERE ml.fcan = 0 AND ml.sts = 'IT' AND ml.orl IS NOT NULL
    GROUP BY ml.orl
) it ON it.orl = l.id;

-- QTO: quantity on order per part / location (sent + partially received POs),
-- plus quantity on draft POs (shown separately, used by the reorder).
CREATE VIEW v_qto AS
SELECT sku, loc,
       SUM(qty_open) AS qto,
       SUM(qty_draft) AS qdraft,
       MIN(CASE WHEN qty_open > 0 THEN dexp END) AS dnext
FROM v_po_line
WHERE qty_open > 0 OR qty_draft > 0
GROUP BY sku, loc;

-- ───────────────────────── Sales ─────────────────────────
-- Sales order lines with what has been delivered, owed and invoiced.
-- Part lines only (ltyp P): fees, discounts and text lines are never delivered.
--   qty_del    : delivered - returned (every return reason)
--   qty_cx     : returned for good (wrong part / refund) — not owed again;
--                an exchange (EX) goes back out at once, a return with no
--                reason (before 3.5) is owed again
--   qty_open   : still to deliver — this is what "reserved" means
--   qty_inv    : invoiced - credited
--   qty_to_inv : to invoice (> 0) or to credit (< 0)
-- Delivered = deliveries (DC) minus customer returns (RC); cancelled lines
-- count for nothing, exactly as on the purchase side.
--   qty_open : still to deliver — this is what "reserved" means
CREATE VIEW v_so_line AS
SELECT
    l.id, h.id AS so, h.num, l.line, h.stat, h.trd, h.own, h.cur, l.sku, l.loc,
    l.qty, l.price, l.disc, l.vrat, l.dexp, l.dneed, l.fshrt,
    COALESCE(d.qty_del, 0) AS qty_del,
    COALESCE(d.qty_cx, 0) AS qty_cx,
    CASE WHEN l.fshrt = 1 OR h.stat NOT IN ('CONFIRMED','PARTIAL','CLOSED') THEN 0
         ELSE MAX(l.qty - COALESCE(d.qty_del, 0) - COALESCE(d.qty_cx, 0), 0) END AS qty_open,
    COALESCE(i.qty_inv, 0) AS qty_inv,
    ROUND(COALESCE(d.qty_del, 0) - COALESCE(i.qty_inv, 0), 3) AS qty_to_inv
FROM orl l
JOIN orh h ON h.id = l.orh AND h.type = 'SO' AND l.ltyp = 'P'
LEFT JOIN (
    SELECT ml.orl,
           SUM(CASE WHEN mh.type = 'DC' THEN ml.qty
                    WHEN mh.type = 'RC' THEN -ml.qty ELSE 0 END) AS qty_del,
           -- Returned for good (wrong part, refund): no longer owed either.
           SUM(CASE WHEN mh.type = 'RC' AND mh.rret IN ('WP','RF') THEN ml.qty ELSE 0 END) AS qty_cx
    FROM mvl ml JOIN mvh mh ON mh.id = ml.mvh
    WHERE ml.fcan = 0 AND mh.type IN ('DC','RC')
    GROUP BY ml.orl
) d ON d.orl = l.id
LEFT JOIN (
    SELECT x.orl, SUM(CASE WHEN ih.type = 'CU' THEN x.qty ELSE -x.qty END) AS qty_inv
    FROM inl x JOIN inh ih ON ih.id = x.inh AND ih.type IN ('CU','CC')
    WHERE x.orl IS NOT NULL
    GROUP BY x.orl
) i ON i.orl = l.id;

-- Reserved stock: nothing is stored, it is simply what open sales orders owe.
-- Available = on hand - reserved, and that is the number to check before
-- promising a delivery date.
CREATE VIEW v_qres AS
SELECT sku, loc, SUM(qty_open) AS qres, MIN(CASE WHEN qty_open > 0 THEN dneed END) AS dfirst
FROM v_so_line
WHERE qty_open > 0
GROUP BY sku, loc;

-- ───────────────────────── Supplier prices ─────────────────────────
-- A part's supplier lines (psu) with the purchase price valid today (prc side P,
-- FIX, per the line's purchase unit) and its currency. Everything that reads a
-- supplier price reads it here; it is written through pricing.set_price.
CREATE VIEW v_psu AS
SELECT p.*, c.price, c.cur, c.dfrom AS pdfrom
FROM psu p
LEFT JOIN prc c ON c.id = (
    SELECT x.id FROM prc x
    WHERE x.side = 'P' AND x.base = 'FIX' AND x.sku = p.sku AND x.trd = p.trd
      AND (x.dfrom IS NULL OR x.dfrom <= date('now')) AND (x.dto IS NULL OR x.dto >= date('now'))
    ORDER BY x.dfrom IS NULL, x.dfrom DESC, x.id DESC LIMIT 1);
