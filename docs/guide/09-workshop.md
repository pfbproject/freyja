# Workshop, warranty and bike passport

## Before the first job
- **Mechanics** are your users: create them in Parameters > Users.
- **Labour**: Manufacturing > Cost centres & labour. The **first** labour type gives
  the hours a mechanic has per day (for the planning), what an hour costs you and
  what you sell it for.
- **Warranty (months)** on a bike and on any part: Parts > Parts info. It counts
  from the delivery to the customer.

## A job
Workshop > Workshop jobs > **+ New job**.

1. **The bike**: *one we sold or made* (find it by serial number, bike or
   customer), or *another brand* (type the brand, the model and the frame number).
2. The customer, the day, the mechanic, and **what is wrong**. **Book the job**,
   and **Print** the sheet to go with the bike.
3. Add what is used: **+ Part** (and which part it replaces), **+ Labour** in
   minutes.
4. On each line, **who pays**:
   - **Customer** — goes on their sales order.
   - **Warranty** — free for the customer, and claimed from the supplier.
   - **Goodwill** — free for the customer, you pay.

   Freyja proposes the answer from the warranty dates. You can change it.
5. Write **what was done**: it is printed for the customer.
6. **Finished**: the parts leave the stock, the customer's part becomes a sales
   order ready to invoice, and a claim opens for each warranty part.
7. **Collected** when the customer takes the bike.

A job is *Booked*, *On the stand*, *Waiting for parts*, *Finished* or *Collected*.

**Planning** shows the minutes booked per mechanic and day, against the minutes
they have.

## Warranty claims on suppliers
Workshop > Warranty claims. A claim opens in one of two ways:

- **by itself**, when the job is finished (you replaced the part first);
- **before the repair**, with **Claim now** on the line, when the supplier has to
  agree first or sends the part. The job waits.

On the claim:

1. Check what you ask for (the part, the labour), add their reference and the
   reason, send it to them, then press **I sent it**.
2. When they answer, fill in what they accept, in any mix, and press **Accepted**:
   - **Replacement pieces** — come into your stock;
   - **Credit for the part**;
   - **Money for the labour**.

   For money, type their **credit note number**. Freyja records the credit note,
   with its VAT, and sends it to the accounts. Do not enter it a second time in
   Purchase.
3. Or press **Refused**. If the job is not finished, choose who pays instead. If
   it is finished, the cost stays with you. **Ask again** reopens the claim.

## Bike passport
Parts > Bike passport (also in the Workshop menu). Type a serial number, a bike
or a customer. You see:

- what is on that bike **today**, with each part's serial number and warranty;
- who has it, and since when;
- its history: made, swapped, delivered, repaired.

The number of a motor or a crankset that was not tracked can be noted by hand.
**Print the passport** gives it on paper, and **Book it in the workshop** starts a
job for that bike.

Only bikes with a serial number have a passport: on the model, set **Traceability** to
serial number (Parts > Parts info) before you make the first one.
