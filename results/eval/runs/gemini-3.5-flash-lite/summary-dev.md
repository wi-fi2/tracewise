Dev split: 12 questions from 4 templates.

| Arm | Correct with gold-matching citations | 95% CI | Correct answer | Citations match gold | Citations seen in own tool output | Answered with no query evidence | No answer | Mean model calls |
|---|---|---|---|---|---|---|---|---|
| Flat CSV in the prompt | 9/12 (75.0%) | 50.0–100.0% | 10/12 | 10/12 | n/a (no tools) | 12 | 0 | 1.0 |
| Text-to-SQL agent | 12/12 (100.0%) | 100.0–100.0% | 12/12 | 12/12 | 11/12 | 0 | 0 | 2.7 |
| Process-mining-tool agent | 12/12 (100.0%) | 100.0–100.0% | 12/12 | 12/12 | 11/12 | 0 | 0 | 2.6 |

| Paired difference (correct with gold-matching citations) | Mean | 95% CI (questions) | 95% CI (templates) | Discordant pairs, headline (x only / y only) | Exact McNemar p | Discordant pairs, answer only | Exact McNemar p |
|---|---|---|---|---|---|---|---|
| pm-sql | +0.0 pts | +0.0 to +0.0 pts | +0.0 to +0.0 pts | 0 / 0 | 1.000 | 0 / 0 | 1.000 |
| pm-flat | +25.0 pts | +0.0 to +50.0 pts | +0.0 to +50.0 pts | 3 / 0 | 0.250 | 2 / 0 | 0.500 |
| sql-flat | +25.0 pts | +0.0 to +50.0 pts | +0.0 to +50.0 pts | 3 / 0 | 0.250 | 2 / 0 | 0.500 |

| Template | flat | sql | pm |
|---|---|---|---|
| case_cycle | 3/3 | 3/3 | 3/3 |
| count_gr_month | 2/3 | 3/3 | 3/3 |
| count_rework | 3/3 | 3/3 | 3/3 |
| top_successor | 1/3 | 3/3 | 3/3 |
