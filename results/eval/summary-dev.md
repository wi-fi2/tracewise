Dev split: 12 questions from 4 templates.

| Arm | Correct + supported | 95% CI | Correct answer | Supported by cited cases | No answer | Mean model calls |
|---|---|---|---|---|---|---|
| Flat CSV in the prompt | 9/12 (75.0%) | 50.0–100.0% | 10/12 | 10/12 | 0 | 1.0 |
| Text-to-SQL agent | 12/12 (100.0%) | 100.0–100.0% | 12/12 | 12/12 | 0 | 2.7 |
| Process-mining-tool agent | 12/12 (100.0%) | 100.0–100.0% | 12/12 | 12/12 | 0 | 2.6 |

| Paired difference (correct + supported) | Mean | 95% CI |
|---|---|---|
| pm-sql | +0.0 pts | +0.0 to +0.0 pts |
| pm-flat | +25.0 pts | +0.0 to +50.0 pts |
| sql-flat | +25.0 pts | +0.0 to +50.0 pts |

| Template | flat | sql | pm |
|---|---|---|---|
| case_cycle | 3/3 | 3/3 | 3/3 |
| count_gr_month | 2/3 | 3/3 | 3/3 |
| count_rework | 3/3 | 3/3 | 3/3 |
| top_successor | 1/3 | 3/3 | 3/3 |
