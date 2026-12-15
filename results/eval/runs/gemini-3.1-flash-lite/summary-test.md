Held-out split: 44 questions from 8 templates. Not run in every arm (quota or outage), so left out: paid_before_gr-03, paid_before_gr-04, paid_before_gr-05, paid_before_gr-06.

| Arm | Correct with gold-matching citations | 95% CI | Correct answer | Citations match gold | Citations seen in own tool output | Answered with no query evidence | No answer | Mean model calls |
|---|---|---|---|---|---|---|---|---|
| Flat CSV in the prompt | 18/44 (40.9%) | 27.3–56.8% | 19/44 | 25/44 | n/a (no tools) | 44 | 0 | 1.0 |
| Text-to-SQL agent | 40/44 (90.9%) | 81.8–97.7% | 40/44 | 41/44 | 41/44 | 0 | 3 | 3.5 |
| Process-mining-tool agent | 34/44 (77.3%) | 63.6–88.6% | 37/44 | 36/44 | 36/44 | 0 | 5 | 4.2 |

On the questions left out, the arms that ran them scored (correct with gold-matching citations): Flat CSV in the prompt 0/4, Text-to-SQL agent 2/4, Process-mining-tool agent not run.

| Paired difference (correct with gold-matching citations) | Mean | 95% CI (questions) | 95% CI (templates) | Discordant pairs, headline (x only / y only) | Exact McNemar p | Discordant pairs, answer only | Exact McNemar p |
|---|---|---|---|---|---|---|---|
| pm-sql | -13.6 pts | -27.3 to +0.0 pts | -27.8 to -2.3 pts | 2 / 8 | 0.109 | 2 / 5 | 0.453 |
| pm-flat | +36.4 pts | +20.5 to +52.3 pts | +13.6 to +56.8 pts | 17 / 1 | <0.001 | 19 / 1 | <0.001 |
| sql-flat | +50.0 pts | +34.1 to +65.9 pts | +25.0 to +75.0 pts | 23 / 1 | <0.001 | 22 / 1 | <0.001 |

| Template | flat | sql | pm |
|---|---|---|---|
| invoice_before_po_count | 5/6 | 6/6 | 6/6 |
| invoice_before_po_value | 5/6 | 6/6 | 6/6 |
| longest_throughput | 2/6 | 6/6 | 6/6 |
| median_invoice_to_clear | 0/6 | 5/6 | 4/6 |
| most_price_changes | 4/6 | 4/6 | 3/6 |
| paid_before_gr | 0/2 | 1/2 | 0/2 |
| repeated_goods_receipt | 2/6 | 6/6 | 6/6 |
| top_variant_count | 0/6 | 6/6 | 3/6 |
