# Hand audit of the KPI flags

Each flag was checked by reading the full event history of a random sample of flagged cases
(`tracewise audit <flag> -n 10`, seed 7: cases ordered by `md5(case_id || '7')`). The question asked
of each case: does the event history show what the flag claims, or is the flag an artefact of the
definition or the data?

All counts are over the full log (251,734 cases, 1,595,923 events). The samples (case IDs and per-case
verdicts) and every log-wide count below are in [`results/audit.json`](../results/audit.json), written by
`python scripts/audit_record.py`.

## Summary

| Flag | Cases flagged | Sample read | Flag matches the claim | Notes |
|---|---|---|---|---|
| `invoice_before_po` | 3,693 | 10 | 10 / 10 | Always triggered by the vendor's invoice *date*, never by a recorded invoice receipt |
| `invoice_before_gr` | 0 of 15,182 in scope | n/a | n/a | The ERP appears to enforce goods-receipt-based invoice verification |
| `paid_before_gr` (first definition, `clear_before_gr`) | 655 | 10 | **2 / 10** | Definition replaced after this audit |
| `paid_before_gr` (current definition) | 97 | 10 | 10 / 10 | |
| `rework` | 26,489 | 6 | 6 / 6 | Mechanical: a 'Change Price' or 'Change Quantity' event exists |

## invoice_before_po

Definition: the earlier of the first 'Vendor creates invoice' and the first 'Record Invoice Receipt' is
strictly earlier than the first 'Create Purchase Order Item'.

- In all 10 sampled cases the vendor invoice is dated before the PO item was created, by 2 to 40 days
  in nine of them. This is the "after-the-fact purchase order" pattern: goods or services were
  ordered informally and the PO was raised once the invoice arrived.
- Log-wide, a recorded invoice receipt is never earlier than the PO (0 cases). Every flag comes from
  the 'Vendor creates invoice' event, whose timestamp is the invoice document date.
- **Tie handling.** 'Vendor creates invoice' carries a date, not a time: all 219,919 of these events
  sit at 21:59 or 22:59 UTC, which is 23:59 local time (CEST/CET). An invoice dated the same day as the
  PO is therefore never flagged. Comparing local calendar dates instead of timestamps flags exactly the
  same 3,693 cases.
- One sampled case (`4507001695_00010`) has an invoice dated 2017-05-09 for a PO created 2018-01-09,
  followed by a second invoice in the right order: probably a wrong or reused invoice date. Log-wide,
  72 flagged cases have invoice dates before 2017 (5 in 1948, 9 in 1993, 9 in 2001, 45 in 2008, 4 in
  2015-2016), worth EUR 223,761 of PO value. These look like date-entry errors and are counted as
  flagged, because the definition is mechanical; the value case treats them separately.
- The value is concentrated: the five largest flagged cases hold EUR 18.8M of the EUR 49.7M flagged,
  so the total is sensitive to a handful of POs.

## invoice_before_gr

Definition: an item in category '3-way match, invoice after GR' whose first 'Record Invoice Receipt'
is strictly earlier than its first 'Record Goods Receipt', or that has an invoice receipt and no goods
receipt. The count is zero: of 15,182 such items, 11,128 have an invoice receipt, and none is earlier
than or tied with the goods receipt. The control the category describes appears to be enforced by the
system. The flag is kept because a zero is a finding, not a gap.

## paid_before_gr: a definition that the audit changed

**First definition (`clear_before_gr`):** a 3-way-match item whose first 'Clear Invoice' is strictly
earlier than its first 'Record Goods Receipt', or that is cleared with no goods receipt. 655 cases.

Reading 10 of them showed that 8 were not payments for undelivered goods:

- 6 had 'Cancel Goods Receipt', 'Vendor creates debit memo' and 'Cancel Invoice Receipt' before the
  'Clear Invoice' and no invoice receipt at all: the clearing settles a reversal.
- 2 had an invoice receipt that was cancelled and the cancellation cleared, followed weeks later by the
  real goods receipt, invoice and payment in the right order.
- 2 were genuine: invoice recorded, payment block removed, invoice cleared, goods received weeks
  later or not at all.

Log-wide, 376 of the 655 have no invoice receipt and 558 have a 'Cancel Invoice Receipt' at or before
the clearing.

**Current definition (`paid_before_gr`):** additionally require a 'Record Invoice Receipt' strictly
before the first 'Clear Invoice', and no 'Cancel Invoice Receipt' at or before it. 97 cases with
EUR 178,261 of PO item value (net worth at PO creation, not the amount paid), all in '3-way match,
invoice before GR'.

A fresh sample of 10 (same seed) was read: all 10 show an invoice recorded, a 'Remove Payment Block'
(a manual release, in a category where the invoice should stay blocked until the goods arrive),
a 'Clear Invoice', and the goods receipt later or never. One of them had its invoice cancelled after
the payment; it was still paid before receipt. 42 of the 97 cases belong to one vendor
(`vendorID_0660`).

The evaluation question about this flag (`paid_before_gr`) was rewritten to the current definition
before the held-out split was run.

## rework

Definition: at least one 'Change Price' or 'Change Quantity' event (11,224 cases have a price change,
17,590 a quantity change). The six sampled cases all have such an event, usually within days of PO
creation. Two observations:

- 'Change Price' does not always move the logged net worth: in `4508043815_00020` the value stays at
  EUR 70 before and after the change. Rework is therefore counted by events, not by value movement.
- A change is not necessarily waste (a quantity correction after an order confirmation is normal);
  the flag measures touch frequency, and the value case treats it as such.
