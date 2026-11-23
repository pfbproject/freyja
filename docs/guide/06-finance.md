# Finance & export

Freyja does **not** keep your books. It turns the documents into clean, balanced,
locked journal entries and hands them to your accounting — as a CSV export or a
pull API — so you keep one source of truth and your accountant keeps theirs.

## What posts
Sales and supplier invoices, cost invoices, perpetual stock movements,
manufacturing order costs and variances, landed-cost corrections and rentals.
Nothing is ever edited: a document that changes after posting writes a
**correction** (the difference), never a rewrite.

## Setup (Parameters > Finance)
- **Accounts** and an **account family** per part, fee and cost type, with a
  determination table (family + flow + department + VAT regime + company).
- **VAT** codes and rates, including reverse charge.
- **Analytics** — department and project on every document.
- An Irish starting chart is seeded; adjust it to yours.

## Using it
- **Post** turns everything pending into journal entries. **It posts everything
  pending at once**, so post when you mean to.
- **Export** writes a CSV batch and can close the period; a night export can run
  on its own.
- **ERPNext connector** (optional): sends invoice entries to ERPNext and reads
  the paid tick back.

Permission **FIN**: 1 look, 2 post/export, 3 close a period, 9 set up.
