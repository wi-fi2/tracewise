# Superseded partial run: held-out split on gemini-3.5-flash-lite

**Not a result. Do not compare these numbers with anything.**

The held-out evaluation was started on `gemini-3.5-flash-lite`. Its free-tier daily quota ran out after
the flat-CSV arm (48 questions) and 8 text-to-SQL questions; the PM-tool arm never ran. The whole
held-out split was then rerun on `gemini-3.1-flash-lite`, which is what the README reports
(`results/eval/runs/gemini-3.1-flash-lite`).

These files are kept as run, for the record: the outputs (`test-flat.jsonl`, `test-sql.jsonl`), the
flat arm's API usage, and a summary over the 8 questions both arms ran (n = 8, two arms, no PM arm).
The dev split on this model (`../summary-dev.*`) is complete and is the dev result the README cites.
