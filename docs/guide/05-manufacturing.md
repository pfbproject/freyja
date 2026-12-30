# Manufacturing

## The building blocks
- **Bill of materials** (Manufacturing > Bills of materials): the components of
  a made part, per batch, with revisions and validity dates. A component can be
  tied to a routing operation and marked backflushed (consumed when reported,
  not picked).
- **Routing**: the operations (10, 20, 30…), each on a **cost centre** with
  machine time, and the **labour** it takes. Cost centres and labour types, with
  their rates and capacity, live in Manufacturing > Cost centres & labour.

Both bills and routings are draft until released; a released revision is never
touched — copy it to a new revision to change it.

## A manufacturing order (MO)
Create it for a part, a quantity and a plant. **Release** it to freeze its
planned cost. Then:

1. **Issue** the components (or a picking list for the storeman).
2. **Report** each operation: good/scrap quantity, machine and labour hours. The
   last operation receives the finished part into stock.
3. **Close** it: the actual cost (components + machine + labour) is settled, and
   the difference with what was received goes onto the stock still on hand.

## Subcontracting
An operation can be done outside by a subcontractor (a price per unit and a lead
time on the routing). On the MO:

- **Send parts** moves the components to your own stock at the subcontractor's
  place — still yours, no longer in your warehouse.
- Make the **subcontract PO** and send it.
- **Report** the operation when the parts come back; the components sent are
  used up and the part is received.
- Their **invoice** is entered against the PO line; any difference with the
  routing price goes onto the order's cost (or the variance if it is closed).

## Swapping parts on a finished one
A bike in stock can become the one a customer wants by changing a few parts. It is a
manufacturing order of its own, with a sheet for the mechanic and a **Swap done**
button. See [Bikes with options](08-bikes-and-website.md).

## Also here
MRP (explode the demand level by level), capacity planning (load vs hours per
cost centre), S&OP, equipment rentals, multi-level orders with sub-MOs, and
project / job costing.
