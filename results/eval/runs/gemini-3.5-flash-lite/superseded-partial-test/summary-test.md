**Superseded partial run (n = 8, no PM arm); see README.md in this folder. Not a result.**

Held-out split: 8 questions from 2 templates. Not run in every arm (quota or outage), so left out: invoice_before_po_value-03, invoice_before_po_value-04, invoice_before_po_value-05, invoice_before_po_value-06, median_invoice_to_clear-01, median_invoice_to_clear-02, median_invoice_to_clear-03, median_invoice_to_clear-04, median_invoice_to_clear-05, median_invoice_to_clear-06, most_price_changes-01, most_price_changes-02, most_price_changes-03, most_price_changes-04, most_price_changes-05, most_price_changes-06, longest_throughput-01, longest_throughput-02, longest_throughput-03, longest_throughput-04, longest_throughput-05, longest_throughput-06, top_variant_count-01, top_variant_count-02, top_variant_count-03, top_variant_count-04, top_variant_count-05, top_variant_count-06, repeated_goods_receipt-01, repeated_goods_receipt-02, repeated_goods_receipt-03, repeated_goods_receipt-04, repeated_goods_receipt-05, repeated_goods_receipt-06, paid_before_gr-01, paid_before_gr-02, paid_before_gr-03, paid_before_gr-04, paid_before_gr-05, paid_before_gr-06.

| Arm | Correct with gold-matching citations | 95% CI | Correct answer | Citations match gold | Citations seen in own tool output | Answered with no query evidence | No answer | Mean model calls |
|---|---|---|---|---|---|---|---|---|
| Flat CSV in the prompt | 5/8 (62.5%) | 25.0–100.0% | 5/8 | 7/8 | n/a (no tools) | 8 | 0 | 1.0 |
| Text-to-SQL agent | 8/8 (100.0%) | 100.0–100.0% | 8/8 | 8/8 | 8/8 | 0 | 0 | 3.1 |

On the questions left out, the arms that ran them scored (correct with gold-matching citations): Flat CSV in the prompt 11/40, Text-to-SQL agent not run.

| Paired difference (correct with gold-matching citations) | Mean | 95% CI (questions) | 95% CI (templates) | Discordant pairs, headline (x only / y only) | Exact McNemar p | Discordant pairs, answer only | Exact McNemar p |
|---|---|---|---|---|---|---|---|
| sql-flat | +37.5 pts | +0.0 to +75.0 pts | +33.3 to +50.0 pts | 3 / 0 | 0.250 | 3 / 0 | 0.250 |

| Template | flat | sql |
|---|---|---|
| invoice_before_po_count | 4/6 | 6/6 |
| invoice_before_po_value | 1/2 | 2/2 |
