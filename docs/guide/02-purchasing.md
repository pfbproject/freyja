# Purchasing & receiving

## From a need to an order
1. **Stock reordering** proposes what to buy (see the Reordering guide). Tick
   the lines and turn them into draft purchase orders, one per supplier.
2. Or make a **manual PO**: Purchase > Purchase orders > new.
3. Check the draft (quantities, prices, delivery dates, the warehouse each line
   ships to), then **Send** it. A draft prints as a CHECK COPY so you can review
   it without sending.

A PO can deliver to several of your warehouses; the printed order then shows a
delivery address per warehouse, with your terms, Incoterm and carrier.

## Receiving
Purchase > Receipts: pick the supplier and warehouse, tick the lines that
arrived, adjust quantities if needed. Receiving values the stock at the
supplier price times the supplier's landed-cost coefficient (an estimate).
Lot/serial numbers are asked for here if the part is tracked.

## Supplier invoices (three-way match)
Invoices > Supplier invoice: each line points at a received line. The software
compares PO price, received quantity and the invoice, flags anything outside
tolerance, and blocks a mismatched invoice for payment until approved. Type the
VAT exactly as printed on their invoice.

- **Cost invoice** (freight, customs, insurance): allocate it over the receipt
  lines it belongs to; the real cost then replaces the estimate on the stock.
- **Credit note**: the same against returns.
- **Invoice to receive**: save an expected invoice at PO prices before theirs
  arrives.
