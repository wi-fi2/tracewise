# Value case: purchase-to-pay exceptions in the BPI 2019 log

A one-page case of the kind a value engineer would bring to a first customer workshop, built only
from exceptions observed in the log. Every number in the "Observed" section is computed by
`tracewise value` from the data (inputs saved in [`results/value_case.json`](../results/value_case.json)).
Every number in the "Scenario" section is arithmetic on an observed number and an assumption that is
stated next to it. The assumptions are placeholders for the customer's own figures, not findings.

## Scope

BPI Challenge 2019: 251,734 purchase order items (cases) from the ERP purchasing of one large multinational,
PO items created in 2018 (382 in January 2019), EUR 996.8M of PO item value (net worth at PO creation). The company, vendors
and users are anonymised.

## Observed

| Exception | Items | Share of items | Flagged PO item value, EUR | What the log shows |
|---|---|---|---|---|
| Invoice dated before the PO (after-the-fact PO) | 3,693 | 1.5% | 49,659,054 | Vendor invoice date earlier than PO item creation; 581 vendors; one vendor holds 1,215 of the items |
| Paid before goods received | 97 | 0.04% | 178,261 | Invoice recorded and cleared before any goods receipt; 94 of the 97 had a payment block removed by hand first |
| Invoice receipt before goods receipt where the item requires GR first | 0 of 15,182 | 0% | 0 | The control holds |
| Price or quantity changed after the PO (rework) | 26,489 | 10.5% | 229,997,549 | 33,872 change events: 12,423 price, 21,449 quantity |
| Invoice-to-clear time | 183,269 items with both events | | | Median 42.1 days, 90th percentile 97.1 days |

Caveats from the [hand audit](audit.md):

- 72 after-the-fact items (EUR 223,761) carry invoice dates before 2017, back to 1948. They look like
  date-entry errors, so the scenario below excludes them.
- The after-the-fact value is concentrated: the five largest items hold EUR 18.8M of the EUR 49.7M.
  A single reclassified PO moves the headline by millions.
- "Value" is the value flowing through a flagged item. It is not money lost.

## Scenario (assumptions, not measurements)

**Rework handling cost.** The log counts change events, not the effort they took. With the stated
assumptions about effort (the log holds about one year of purchase orders):

| Minutes per change (assumed) | Cost per hour, EUR (assumed) | Handling cost over the log, EUR (scenario) |
|---|---|---|
| 5 | 40 | 112,907 |
| 10 | 50 | 282,267 |
| 20 | 60 | 677,440 |

**After-the-fact purchasing.** EUR 49,435,293 of PO value had an invoice dated before the PO
(measured, after excluding pre-2017 invoice dates). Spend that bypasses the PO step also bypasses
price negotiation and approval. If part of it were brought under a PO first and bought at a better
price:

| Share brought under a PO first (assumed) | Price improvement on that share (assumed) | Saving over the log, EUR (scenario) |
|---|---|---|
| 25% | 1% | 123,588 |
| 50% | 2% | 494,353 |
| 50% | 5% | 1,235,882 |

**Paid before goods received.** The 97 items paid before receipt carry EUR 178,261 of flagged PO
item value (net worth at PO creation). That is not the amount paid, which the log does not record
per payment, and not a loss; it sizes an exposure (supplier credit risk, cash out early). The actionable finding is the process: 94 of the 97 payments
followed a manual payment-block release. A rule that alerts on a block release without a goods
receipt would cover those 94.

## What would make this a real business case

- The customer's own effort per change and cost rates in place of the assumed ones.
- Category managers' view of which after-the-fact spend was avoidable (some, like utilities or
  emergency repairs, is after the fact by nature) and of the realistic price improvement.
- The working-capital view of invoice-to-clear time, which needs payment terms the log does not
  carry; the log has only seven 'Change payment term' events.

## Running cost of the agent

See the [results table](../README.md#results): the process-mining agent's mean model calls per
question and the token counts are measured there. On the free tier used here the cost was zero; at
paid rates the cost is the token counts times the provider's price, which is not stated here because
it changes.
