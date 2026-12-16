# tracewise

**Live site:** https://wi-fi2.github.io/tracewise/

**A process-mining agent over a real purchase-to-pay event log, and a measured test of whether
process-mining tools make it better.** tracewise loads the BPI Challenge 2019 log (251,734 purchase
order items, 1,595,923 events) into DuckDB, mines variants, directly-follows graphs, throughput,
rework and conformance in SQL, computes P2P exception KPIs, and puts a LangGraph tool-calling agent
on top that cites the query and case IDs behind every answer. An evaluation with answers computed by
code compares that agent against a text-to-SQL agent and against plain prompting with the data as CSV.

**Result.** On 44 held-out questions (correct answer with gold-matching citations), text-to-SQL
scored 90.9%, the process-mining-tool agent 77.3% and flat-CSV prompting 40.9%. The process-mining
tools did not help this model: the agent with them scored 13.6 points lower than the agent without
them (95% CI −27.3 to 0.0 over questions), from 8 questions only text-to-SQL got right against 2 only
the PM agent got right (exact McNemar p = 0.109; on answer correctness alone 5 vs 2, p = 0.453). That
is not enough to call the tools worse. Four more questions were not run in the PM arm (quota); see
below.

```mermaid
flowchart LR
    X[(BPI 2019 XES<br/>729 MB, checksum pinned)] -->|stream parse| P[(Parquet)]
    P --> D[(DuckDB<br/>cases, events,<br/>case_kpis view)]
    D --> M[mine: variants, DFG,<br/>throughput, rework,<br/>conformance]
    D --> K[kpi: exception flags,<br/>value, audit samples]
    M --> T[Read-only tools<br/>SQL text + case IDs]
    K --> T
    T --> A[LangGraph agent<br/>model ⇄ tools → final_answer]
    A --> UI[Streamlit: ask, exception queue,<br/>case drill-down]
    D --> Q[questions: gold answers<br/>in plain Python]
    Q --> E[eval: flat CSV vs text-to-SQL<br/>vs PM tools, paired bootstrap]
    A --> E
```

## Try it in a minute (no API key)

A sample of the real log ships in the repository: whole purchase orders whose purchasing-document
MD5 starts with one of 3 of the 256 two-hex-digit prefixes (2,883 of 251,734 items, 1.1%; 120 KB of
Parquet; attribution in [`data/sample/NOTICE`](data/sample/NOTICE)). Every LLM response used for the
results is committed.

```bash
pip install -e .
tracewise sample-db                                  # build data/sample/tracewise.duckdb from the Parquet
tracewise kpi                                        # exception counts and flagged PO item value on the sample
tracewise mine variants --vendor vendorID_1851 --top 3
tracewise mine conformance --vendor vendorID_1851
tracewise eval show top_variant_count-03             # one held-out question: every arm's answer, citations, SQL
tracewise eval score --split test                    # re-score the committed held-out outputs
```

The page (`pip install -e ".[demo]"`, then `tracewise demo`) shows KPI tiles, an exception queue
sorted by PO item value and filtered by flag in SQL (on the full log, "paid before goods received"
lists all 97 cases), a drill-down from any case to its source events, and an "ask" box that runs the
agent (this needs `GEMINI_API_KEY`).

On the full log:

```bash
curl -L -o data/BPI_Challenge_2019.xes \
  https://data.4tu.nl/file/35ed7122-966a-484e-a0e1-749b64e3366d/864493d1-3a58-47f6-ad6f-27f95f995828
tracewise load data/BPI_Challenge_2019.xes          # checks MD5 and SHA-256, writes data/full/ (234 s when measured)
tracewise value                                      # inputs to docs/value-case.md
tracewise audit paid_before_gr -n 10                 # flagged cases with full histories, for reading by hand
GEMINI_API_KEY=... tracewise ask "For vendor vendorID_0778, which case has the most 'Change Price' events?"
```

Loading streams the XES file one trace at a time. Measured with `python scripts/measure_load.py
data/BPI_Challenge_2019.xes` on an M1 shared with other work: peak resident memory 452 MB, 234 s
wall time including the checksum ([`results/load_stats.json`](results/load_stats.json)).

## Results

Model: `gemini-3.1-flash-lite` (Gemini API free tier, temperature 0) for all three arms. Every
response is cached under [`results/llm-cache`](results/llm-cache) and the per-question outputs are in
[`results/eval/runs/gemini-3.1-flash-lite`](results/eval/runs/gemini-3.1-flash-lite).

Held-out split: 44 questions from 8 templates. The headline metric, **correct with gold-matching
citations**, means the answer matches the code-computed answer **and** the answer cites at least one
case ID, all of them in the set of cases that support the gold answer. That checks the citations
against the gold, not where the agent got them, so a second check, **citations seen in own tool
output**, asks whether every cited ID appears in the case IDs recorded from the agent's own tool
results (computed from the saved outputs; only case-ID columns are recorded, so it is a lower bound on
what the agent saw). The flat-CSV arm has no tools, so none of its 44 answers has query evidence and
the check does not apply. Intervals are 95% percentile bootstraps over questions (10,000 draws).

| Arm | Correct with gold-matching citations | 95% CI | Correct answer | Citations match gold | Citations seen in own tool output | Answered with no query evidence | No answer | Model calls per question |
|---|---|---|---|---|---|---|---|---|
| Flat CSV in the prompt | 18/44 (40.9%) | 27.3–56.8% | 19/44 | 25/44 | n/a (no tools) | 44 | 0 | 1.0 |
| Text-to-SQL agent | **40/44 (90.9%)** | 81.8–97.7% | 40/44 | 41/44 | 41/44 | 0 | 3 | 3.5 |
| Process-mining-tool agent | 34/44 (77.3%) | 63.6–88.6% | 37/44 | 36/44 | 36/44 | 0 | 5 | 4.2 |

**The 4 questions left out** (`paid_before_gr-03` to `-06`, not run in the PM arm because the daily
quota ran out): flat CSV scored 0/4 on them and text-to-SQL 2/4 (the other 2 ran out of steps). Over
all 48, flat CSV is 18/48 and text-to-SQL 42/48; the PM agent would be between 34/48 (none right) and
38/48 (all right).

| Paired difference (correct with gold-matching citations) | Mean | 95% CI, questions | 95% CI, templates | Discordant pairs (x only / y only) | Exact McNemar p | Answer only: discordant pairs | Exact McNemar p |
|---|---|---|---|---|---|---|---|
| PM tools − text-to-SQL | −13.6 pts | −27.3 to 0.0 pts | −27.8 to −2.3 pts | 2 / 8 | 0.109 | 2 / 5 | 0.453 |
| PM tools − flat CSV | +36.4 pts | +20.5 to +52.3 pts | +13.6 to +56.8 pts | 17 / 1 | <0.001 | 19 / 1 | <0.001 |
| Text-to-SQL − flat CSV | +50.0 pts | +34.1 to +65.9 pts | +25.0 to +75.0 pts | 23 / 1 | <0.001 | 22 / 1 | <0.001 |

The template interval resamples whole templates (8 clusters) instead of questions, as a sensitivity
check for the correlation between questions of one template. For PM − text-to-SQL it excludes zero
only because no template has a positive net difference (4 are tied, 4 favour text-to-SQL), so no
resample can come out positive; with 8 clusters it is coarse, and the exact paired test above does
not reject. The conclusion stays "the tools did not help", not "the tools made it worse".

| Template (held out) | Flat CSV | Text-to-SQL | PM tools |
|---|---|---|---|
| invoice_before_po_count | 5/6 | 6/6 | 6/6 |
| invoice_before_po_value | 5/6 | 6/6 | 6/6 |
| longest_throughput | 2/6 | 6/6 | 6/6 |
| median_invoice_to_clear | 0/6 | 5/6 | 4/6 |
| most_price_changes | 4/6 | 4/6 | 3/6 |
| paid_before_gr | 0/2 | 1/2 | 0/2 |
| repeated_goods_receipt | 2/6 | 6/6 | 6/6 |
| top_variant_count | 0/6 | 6/6 | 3/6 |

**What the numbers say.**

- **Tools that compute beat a model that reads.** Even with every event of the question's scope in
  the prompt (up to 411 rows), the flat-CSV arm counted, took medians and compared timestamps wrongly
  on most questions. It got no median right and one variant count (`top_variant_count-05`), and that one
  failed the citation check, so the arm scores 0/6 on variant counts; 10 of its 44 answers cited case
  IDs outside the supporting set.
- **The process-mining tools did not help this model.** The agent that had them used one in only 9
  of 44 questions (6 `variants` calls, 3 `case_events`); otherwise it wrote SQL, like the text-to-SQL
  arm, with a longer prompt and nine more tools to choose from. It ran out of its 10 steps on 5
  questions (text-to-SQL: 3). On 3 variant questions it got the count right, then cited as many case
  IDs as the count (12 to 14) although the tool had shown it 5 examples; the other 7 to 9 IDs in each
  answer were invented (in the one examined, by continuing the ID sequence) and are not in the
  variant. The citation checks caught all three.
- **Where the PM agent lost.** Of the 8 questions only text-to-SQL got right: 3 are those variant
  questions, 3 ran out of steps, 2 were wrong medians. The 3 variant losses were caused by the
  `variants` tool listing at most 5 example case IDs per variant without saying how many it left
  out. The tool (and the other mining tools that list example IDs) now says "5 of N case IDs shown".
  The results above were run before that change and are not rescored. **Planned, not done:** re-run
  the PM arm on the held-out split with the labelled tool and report it next to the as-run numbers.
- **Token cost.** Flat CSV: 438,194 prompt tokens for 48 questions. Text-to-SQL: 328,986 for 48
  (both recorded by the run). PM tools: about 725,301 for the 44 that ran, a cache residual, not a
  recorded figure (see below). The tool descriptions make every agent call larger.

**Exceptions in the full log** (measured, from `tracewise value`; see the [audit](docs/audit.md) and
the [value case](docs/value-case.md)):

| Exception | Cases | Flagged PO item value, EUR |
|---|---|---|
| Invoice dated before the PO item (after-the-fact PO) | 3,693 | 49,659,054 |
| Paid before goods received (3-way match) | 97 | 178,261 |
| Invoice receipt before goods receipt where the category forbids it | 0 of 15,182 | 0 |
| Price or quantity changed after the PO | 26,489 | 229,997,549 |
| Any of the above | 30,082 | 253,480,570 |

Value is the PO item's net worth at creation, summed over flagged items. It is not the amount paid
(for "paid before goods received", EUR 178,261 is the PO item value of the 97 items, not what was
paid) and not money lost.

Invoice-to-clear time: median 42.1 days, 90th percentile 97.1 days, over 183,269 cases.

### What did not go to plan

- **Free-tier quotas ended both model runs early.** The evaluation was started on
  `gemini-3.5-flash-lite`. Its free-tier daily request quota (shared with other work on the same
  key) ran out after the flat-CSV arm and 8 text-to-SQL questions. Those outputs are kept, labelled
  as a superseded partial run, in
  [`results/eval/runs/gemini-3.5-flash-lite/superseded-partial-test`](results/eval/runs/gemini-3.5-flash-lite/superseded-partial-test),
  and are not compared with anything. The whole held-out split was then rerun on `gemini-3.1-flash-lite`, whose
  quota ran out with 4 `paid_before_gr` questions left in the PM-tool arm. Those 4 are left out of
  every arm, which is why the table has 44 questions, not 48, and `paid_before_gr` only 2. To finish
  them when the quota resets: `tracewise eval run --split test --arms pm --retry-errors`, then
  `tracewise eval score`. Questions that ran out of steps count as wrong; only quota and outage
  errors are left out.
- **An agent bug existed during the run.** When the last permitted model call (the 10th) returned a
  valid `final_answer`, the graph stopped before dispatching it, and the question was recorded as "no
  final answer within the step limit". It is fixed in `agent.py`, with a regression test. The results
  above are **as run**, not rescored. Replaying all 10 recorded step-limit failures from the committed
  cache (`python scripts/replay_step_limit.py`, output in
  [`step-limit-replay.json`](results/eval/runs/gemini-3.1-flash-lite/step-limit-replay.json); 8 of
  them are in the 44-question set: text-to-SQL 3, PM tools 5) shows that in every one the 10th reply
  was another `sql` call, not a `final_answer`. So the bug could have affected at most those 10, and
  on this run it changed none of them.
- **The token count for the PM-tool arm** was not written by the run that hit the quota. The figure
  above is a cache residual: all cached responses for the model (1,492,481 prompt tokens) minus the
  other two arms' recorded usage, leaving 725,301 prompt tokens over 188 cached responses, against
  186 model calls in the PM outputs. The 2 extra responses are other calls on the same model, so the
  residual slightly overstates the arm (`python scripts/token_residual.py`,
  [`pm-usage-residual.json`](results/eval/runs/gemini-3.1-flash-lite/pm-usage-residual.json)).
- **The dev split** (12 questions, 4 templates) was run on `gemini-3.5-flash-lite` before the quota
  ran out: flat CSV 9/12, text-to-SQL 12/12, PM tools 12/12. It showed no gap between the two agents,
  so prompts and tools were not changed after it, except for a parser fix that let numeric answers
  through as text.

## Method

**Data.** BPI Challenge 2019 ([4TU.ResearchData](https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1),
CC BY 4.0): purchase order items of a large multinational, POs created in 2018. The loader checks
MD5 `4eb909242351193a61e1c15b9c3cc814` (the one 4TU publishes) and SHA-256
`af63bc68…baae7`. The whole log is used, not a subset. The 'User' attribute equals 'org:resource' on
every event and is dropped.

**Event order and ties.** Timestamps have minute precision and 19,365 cases contain events with
equal timestamps. Events are ordered by `(timestamp, position in the source file)`; in the file, each
trace is already in timestamp order (0 inversions; both counts in
[`results/load_stats.json`](results/load_stats.json)). KPI comparisons are strict, so two milestones
with the same timestamp are never "before" each other. 'Vendor creates invoice' carries a date, not
a time: it always sits at 23:59 local time, so an invoice dated the same day as its PO is never
flagged.

**Process mining.** Plain SQL on DuckDB, not pm4py (which would hold the whole log in pandas
DataFrames; the RAM budget here was 4 GB on a shared machine). Variants are full ordered activity sequences. Conformance is rule-based: precedence rules of the
expected 3-way-match flow, per item category (no invoice before the PO; invoice receipt after goods
receipt where the category requires it; payment after goods receipt; payment after an invoice
receipt; no invoice on consignment items). There is no token replay or alignment.

**KPIs and the audit.** Flags are columns of one `case_kpis` view. Each was checked by reading the
full history of a random sample of flagged cases. The audit changed one definition: "invoice cleared
before goods receipt" flagged 655 cases, but only 2 of the 10 read were payments for undelivered goods
(most were clearings of cancelled invoices and debit memos). The replacement, `paid_before_gr`,
requires an uncancelled invoice receipt before the clearing: 97 cases, 10 of 10 genuine on a fresh
sample. Details in [docs/audit.md](docs/audit.md); the sampled case IDs, per-case verdicts and the
log-wide counts are in [`results/audit.json`](results/audit.json) (`python scripts/audit_record.py`).

**Agent.** A LangGraph graph `model → tools → model … → final_answer`. The tools are read-only.
SQL runs on a read-only DuckDB connection with file access disabled and its configuration locked, and
only single SELECT/WITH statements are accepted. Each tool returns the SQL it ran and the case IDs in
its result. The agent's answer is a pydantic object: answer, cited case IDs, explanation, and evidence
(every tool call with its SQL and case IDs), recorded by the graph, not written by the model.

**Questions.** 12 templates, each instantiated on vendors chosen by a seeded hash among those small
enough (8 to 60 cases, at most 700 events) that their whole history fits in the flat-CSV prompt.
Every question states its definitions, so all arms compute the same thing. Gold answers are computed
in plain Python from the raw event rows, separately from the SQL the tools run; a test checks the
two agree for every evaluation vendor. Four templates (12 questions) were the dev split, used while
writing prompts and tools. Eight templates (48 questions) were held out as whole templates and run
once, after the question set and the code were committed.

**Arms.** Same model, temperature 0, same question text, same answer format:

1. *Flat CSV*: one call; the prompt holds every event of the question's scope as CSV, ordered.
2. *Text-to-SQL*: the agent with only the SQL tool and the raw table schema.
3. *PM tools*: the agent with variants, directly-follows, throughput, rework, conformance, KPI
   summary, flagged cases, case events and case KPIs tools, plus SQL, and the `case_kpis` view
   documented.

Both agents get at most 10 model calls per question.

**Scoring.** Integers must match exactly; days within 0.011; EUR within 0.1%; a case answer must be
one of the tied gold cases; an activity must match ignoring case and quotes. A question is
"supported" (citations match gold) if the answer cites at least one case ID and every cited ID is in
the gold support set (the cases that make up the answer). The headline, correct with gold-matching
citations, needs both. Citation provenance is reported beside it: every cited ID must appear in the
case IDs recorded from the agent's own successful tool calls. Arm differences use a paired bootstrap
over questions, a sensitivity bootstrap over whole templates, and an exact McNemar test on the
discordant questions (for the headline and for answer correctness alone).

## Limits

- **One small model.** All arms used `gemini-3.1-flash-lite`. A stronger model may use the
  process-mining tools better, or may not need them. The result is about this model, not about tools
  in general.
- **Small scopes favour flat CSV and plain SQL.** Every question is about one vendor or one case,
  so the flat-CSV arm always had the complete data and the SQL arm never had to write a large join.
  Log-wide questions, where a CSV excerpt cannot hold the data, were not tested.
- **44 questions, 8 templates.** Intervals are wide. Questions from one template are correlated;
  the bootstrap over questions ignores that, and the template-level bootstrap that accounts for it
  has only 8 clusters. The PM − text-to-SQL gap rests on 10 discordant questions (exact McNemar
  p = 0.109).
- **paid_before_gr is thin.** Its gold answer is 1 for every instance, so a guess scores the answer;
  only the citation check separates the arms there.
- **Value is not loss.** "Flagged PO item value" is the value flowing through an exception, not an
  amount paid, and
  the savings in the value case are scenarios on stated assumptions.
- **No predictive monitoring, no object-centric logs, no live ERP connector, no write-back.** The
  tools read a static log.

## Related work

- **Commercial process intelligence** (Celonis, SAP Signavio, UiPath Process Mining) builds the
  same objects (event log, variants, conformance, KPIs) over live ERP data and lets assistants query
  them. tracewise is a small, open version of that loop on a public log, with an evaluation.
- **[pm4py](https://github.com/process-intelligence-solutions/pm4py)** provides discovery,
  conformance (token replay, alignments) and statistics in Python. tracewise uses SQL instead to stay
  within a few hundred MB of memory on 1.6M events, and implements only rule-based conformance.
- **BPI Challenge 2019 submissions** analysed this log in depth. tracewise's KPIs follow the four
  item categories (matching rules) the challenge description defines.
- **Text-to-SQL benchmarks** (Spider, BIRD) measure SQL generation on general databases. The
  evaluation here is smaller and domain-specific, and it requires cited case IDs as well as the
  answer.
- **LLMs for process mining** (for example the "process mining with large language models" line of
  work) mostly prompt with abstractions of the log (variants, DFGs). The flat-CSV arm is the plain
  version of that idea, and it did worst here.

## Development

```bash
pip install -e ".[dev,demo]"
pytest -q && ruff check .
```

The project page in `site/` (Vite, no framework) is built from committed files only: `results/**`, plus
`results/site/`, which `python scripts/export_site.py` writes from the committed sample and evaluation
outputs. `cd site && npm ci && npm run build`.

The tests use a hand-written XES fixture and the committed sample; one more test runs on the full
log when `data/full` exists. CI runs without any API key.

MIT licence for the code. The BPI Challenge 2019 data, including the committed sample, is
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (van Dongen, B.F., 2019, 4TU.ResearchData,
[doi:10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1](https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1));
see [`data/sample/NOTICE`](data/sample/NOTICE).
