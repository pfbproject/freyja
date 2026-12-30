# Parts & stock

## A part
Parts > New part: a number, a name, a stock unit (piece, kg, m, litre…), and
optionally a brand, category, ABC level, a second part number and a VAT class.
A part is **bought**, **made**, **bought and made**, a **kit**, or a **service**.

- **Picture** — drop an image named after the part number (e.g. `IMP-500.png`)
  into its Documents; a thumbnail then shows on Parts info.
- **Traceability** — set a part to lot- or serial-tracked on Parts info.
  Numbers are then asked for (or worked out) on every movement.
- **Warranty (months)** — on Parts info, counted from the delivery to the customer.
  See [Workshop](09-workshop.md).
- **Options** and **Specs** — a part sold with choices, and what fits with what.
  See [Bikes with options](08-bikes-and-website.md).

## Stock
Stock is held per company, per location, per bin and per status (usable,
damaged, quarantine, blocked). The value is one weighted-average landed cost per
part and location. **Stock never changes by editing a number** — only through a
movement: receipt, delivery, adjustment, transfer, count, or a manufacturing
issue/receipt.

- **Transfers** move stock between locations (and keep stock-in-transit if you
  want). **Adjustments** (in/out) need a reason.
- **Cycle counts** (Stock > Stock counts) check stock without stopping the warehouse.
- **Units** — if a supplier sells by the box, set the pack on the part-supplier
  line; the software converts to and from the stock unit everywhere.

## Prices on a part
The Suppliers tab shows every price, purchase and sales, with dates and history.
A new price closes the previous one the day before, so nothing is lost.

## Scanning
Every screen where parts are handled has a **Scan** box: goods receipt (one scan = one
more received), picking (the first scan starts from zero, a line turns green when
complete, a wrong part beeps and is refused), stock counts (scan the bin label, then
each part) and the sales counter (one scan = one more on the order).
