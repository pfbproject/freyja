# Bikes with options, and your website

This page says "bike", but it works for anything sold with choices: a table, a
door, a machine. Choose the word your team uses in Parameters > General >
Configured parts.

## 1. The model
Make one part for the model (Hollin G1), with the type **Made**, and a released
bill of materials holding what **every** bike has. If you want each bike to have
its own number, set **Traceability** to serial number on Parts info.

## 2. The options
Parts > open the model > **Options** > **+ Option**: Size, Colour, Wheels… Then
**+ Choice** for each choice, with the money it adds to the price, and the parts
it changes:

- **add** a part (a rear rack);
- **use** a part **instead of** one of the model (carbon wheels, not the alloy ones);
- **leave out** a part.

A change can depend on another choice: a frame bought painted is one part per
size **and** colour.

Ticks on an option:

- **must be chosen** — unticked, the customer can leave it out.
- **in the part number** — one option, usually the size: `G1-M001`.
- **in the name** — shown in the name; everything else goes into the description.
- **can be changed on a finished one** — wheels, saddle… and how many minutes it
  takes. Leave it unticked for size and colour. See *Swap parts* below.

**Save the options**, then use **Try it** at the bottom: it shows the parts, the
number and the price for any set of choices.

## 3. Do the parts fit together?
Parts > **Specs**, on the parts themselves:

- **What it is** — a deep wheel: rim depth 60, brake DISC.
- **What it accepts from the other parts** — a mudguard: rim depth, at most 40.

Freyja compares the parts of each build. What does not fit is refused, with the
reason. A spec nobody filled in blocks nothing: Freyja says it was not checked.
Add your own spec names in Parameters > Codes > Specs, or import many at once
from Excel (Parameters > Import).

## 4. Sell one
On a quotation or an order, choose the **B** line type (it has your own word for
it), pick the model by its picture, then its choices.

- On a **quotation**, only the choices are kept, with the estimated cost and margin.
- When it is **accepted**, Freyja makes the build: its own part number, bill of
  materials and cost. The same choices give the same build again. Changing an
  option later never changes a bike already sold.
- **Edit** on a line changes the options (on a quotation), the quantity, price,
  discount, date and description.
- **A spare for that bike** (a second wheelset): add it as a normal part line and
  say which line it **goes with**. Freyja checks that it fits.

## 5. A bike already in stock
Pick the model: the finished bikes nobody ordered come first. **Sell this one**
puts that bike on the line.

**Swap parts.** The customer wants the bike in the workshop, but with other wheels:

1. Choose what the customer wants. Freyja says which bike in stock can become it.
2. Add the line as usual and confirm the order.
3. **Swap parts** on the line makes the job, with a one-page sheet for the mechanic.
4. **Swap done**: the new parts leave the stock, the old ones come back into it,
   and the bike gets its new reference. Its serial number stays the same.

Its cost becomes bike + new parts + labour − old parts. The sale price does not
move. For your own stock, without an order: Parts > Options > **Try it** >
**Make the swap**.

## 6. On your website
Visitors build their bike, see the price and ask for a quote. Nothing is paid
online. You need a website with PHP; most ordinary hosting has it.

**Connect it once** — Sales > Website > **Connection**:

1. **Make the key**, then **Download the website files** and copy the `freyja`
   folder to the top folder of your website.
2. Type the address of the mailbox file
   (`https://www.your-site.com/freyja/freyja-mailbox.php`), choose the warehouse
   the quotations come from, **Save**, then **Test**.
3. Paste all of `freyja-block.html` into your page. It takes the fonts and colours
   of your site.

**Choose what is shown** — on the model, Parts > Options, tick **Sold on the
website**; **Show website details and rules** on an option holds the pictures and
the choices that do not go together. Then Sales > Website > **Publish now**.
Publish again after every change: the screen tells you when something is waiting.

**The requests** — **Collect now** brings them in (or fill in *Collect every … min*).
**Make the quotation** turns one into a quotation; tick **Make the quotation
automatically** to get a draft each time. You always check it and send it yourself.
Somebody new is a prospect, and becomes a customer when they accept.

Costs, components and suppliers are never published. Tick **show what is in
stock, ready now** if you want the finished bikes to appear; how many you have is
never shown. Your page should link to your privacy notice, because the form asks
for a name and an email address.
