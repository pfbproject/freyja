# Reordering & DDMRP

## Reorder rules
Set a rule per part and location (Parts > Reorder rules):

- **11 / 12** — safety stock.
- **21 / 22** — safety stock + a fixed reorder quantity.
- **31 / 32** — MIN / MAX.
- **40** — made parts: planned through manufacturing instead of bought.
- **60** — **DDMRP** buffer (below).

## Stock reordering
Purchase > Stock reordering: pick the warehouses and run it. It looks at stock, what is
on order and draft orders, and proposes quantities, rounded to the supplier's
minimum and multiple. Tick lines to create draft POs (grouped by supplier) or
planned manufacturing orders.

## DDMRP buffers (rule 60)
A buffered part gets red / yellow / green zones from its average daily usage and
lead time, and a **buffer profile** (Parameters > DDMRP). The reorder fires on
the **net flow position** (on hand + on order − qualified demand) and proposes
the top of green less that position.

- **Purchase > DDMRP buffers** shows every buffer with its traffic light and
  priority.
- Zones are **frozen**: "Recalculate now" shows the proposed changes in a table
  to validate before anything is updated.
