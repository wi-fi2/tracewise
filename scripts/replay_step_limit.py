"""Replay every recorded step-limit failure from the committed LLM cache and report what the last
permitted model call returned.

Until the fix in agent.py, the graph stopped at the step limit before dispatching a `final_answer`
returned by the last permitted call. This script checks, without any API call, how many of the
recorded "no final answer within the step limit" outputs that could have affected.

Tool results are recomputed on the full log (data/full). Some agent queries have no total order
(e.g. no ORDER BY), so DuckDB's multi-threaded row order can differ from the run; each tool call is
re-executed until the next model request is found in the cache, which reproduces the exact transcript.
Tool descriptions are pinned to their as-run text (AS_RUN_DESCRIPTIONS). Tool results come from the
current code: the mining tools have since gained an
`example_case_ids_shown` column, so a transcript that called one of them would not reproduce (the
script then stops with an error). The 10 recorded failures used only `sql` and `case_events`.
For a SQL call that returned case IDs, the first candidate puts the rows in the order the run recorded
in its evidence (this is how ties under LIMIT are recovered).

    python scripts/replay_step_limit.py   # writes results/eval/runs/<model>/step-limit-replay.json
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from tracewise import mine
from tracewise.agent import SYSTEM
from tracewise.db import default_db
from tracewise.evaluate import load_jsonl, score
from tracewise.llm import DEFAULT_MODEL, LLM, request_key
from tracewise.tools import KPI_VIEW_DOC, MAX_ROWS, SCHEMA_DOC, TOOLSETS, FinalAnswer, check_sql, open_readonly, result_for_llm

MAX_STEPS, TRIES = 10, 300
# Tool descriptions as they were during the run. They are part of every request, so of its cache key.
AS_RUN_DESCRIPTIONS = {
    "variants": "Most frequent variants (full ordered activity sequences) with case counts and example case IDs."
                " Filter fields: vendor, company, item_category, spend_area, case_ids.",
}
STEP_LIMIT = "no final answer within the step limit"


def recorded_order(con, query: str, case_ids: list[str]) -> dict | None:
    """The SQL tool's result with rows in the order the run saw them (from the recorded case IDs)."""
    q = check_sql(query)
    m = re.search(r"\s+limit\s+(\d+)\s*$", q, re.I)
    cur = con.execute(q[: m.start()] if m else q)
    cols = [d[0] for d in cur.description]
    if "case_id" not in cols:
        return None
    rows = [[mine._plain(v) for v in r] for r in cur.fetchall()]
    by_id: dict = {}
    for r in rows:
        by_id.setdefault(r[cols.index("case_id")], []).append(r)
    if any(len(v) > 1 for v in by_id.values()) or not set(case_ids) <= set(by_id):
        return None
    n = len(rows) if m is None else min(int(m.group(1)), len(rows))
    res = mine.Result(sql=q, columns=cols, rows=[by_id[c][0] for c in case_ids], case_ids=list(case_ids))
    if n > MAX_ROWS:
        res.note = f"truncated to the first {MAX_ROWS} rows; aggregate in SQL instead of reading rows"
    return result_for_llm(res)


def replay(llm: LLM, con, question: str, arm: str, evidence: list[dict]) -> dict:
    tools = {t.name: t for t in TOOLSETS[arm]}
    specs = [t.spec() for t in tools.values()]
    for spec in specs:
        spec["function"]["description"] = AS_RUN_DESCRIPTIONS.get(spec["function"]["name"], spec["function"]["description"])
    schema = SCHEMA_DOC + ("\n" + KPI_VIEW_DOC if arm == "pm" else "")
    msgs = [{"role": "system", "content": SYSTEM.format(schema=schema)}, {"role": "user", "content": question}]
    for step in range(1, MAX_STEPS + 1):
        reply = llm.chat(msgs, tools=specs)
        reply = {"role": "assistant", **{k: v for k, v in reply.items() if k != "role"}}
        msgs = msgs + [reply]
        calls = reply.get("tool_calls") or []
        if step == MAX_STEPS:
            finals = []
            for c in calls:
                if c["function"]["name"] == "final_answer":
                    try:
                        finals.append(FinalAnswer.model_validate(json.loads(c["function"]["arguments"])).model_dump())
                    except ValueError as e:
                        finals.append({"invalid": str(e)[:200]})
            return {"last_call_tools": [c["function"]["name"] for c in calls], "last_call_final_answer": finals[0] if finals else None,
                    "text_reply": bool(reply.get("content")) and not calls}
        if len(calls) != 1:
            raise RuntimeError(f"step {step}: expected one tool call, got {len(calls)}")
        call = calls[0]
        tool = tools[call["function"]["name"]]
        args = json.loads(call["function"]["arguments"])
        rec = evidence[step - 1]
        first = recorded_order(con, args["query"], rec["case_ids"]) if tool.name == "sql" and rec.get("sql") else None
        for attempt in range(TRIES):
            if attempt == 0 and first is not None:
                content = first
            else:
                try:
                    content = result_for_llm(tool.fn(con, tool.args.model_validate(args)))
                except Exception as e:
                    content = {"error": f"{type(e).__name__}: {str(e)[:500]}"}
            msg = {"role": "tool", "tool_call_id": call.get("id", tool.name), "name": tool.name,
                   "content": json.dumps(content, default=str)}
            key = request_key({"model": llm.model, "messages": msgs + [msg], "temperature": llm.temperature, "tools": specs})
            if llm._path(key).exists():
                msgs = msgs + [msg]
                break
        else:
            raise RuntimeError(f"step {step}: no tool output reproduces the cached transcript")
    raise AssertionError("unreachable")


def main(model: str = DEFAULT_MODEL) -> None:
    run = Path("results/eval/runs") / model
    questions = {q["id"]: q for q in load_jsonl(Path("results/eval/questions.jsonl"))}
    summary = json.loads((run / "summary-test.json").read_text())
    con = open_readonly(default_db())
    llm = LLM(model=model, replay_only=True)
    rows = []
    for arm in ("sql", "pm"):
        for rec in load_jsonl(run / f"test-{arm}.jsonl"):
            if rec.get("error") != STEP_LIMIT:
                continue
            q = questions[rec["id"]]
            r = replay(llm, con, q["question"], arm, rec["evidence"])
            fa = r["last_call_final_answer"]
            rows.append({"arm": arm, "id": rec["id"], "in_headline_set": rec["id"] not in summary["not_run"], **r,
                         "would_score": score(q, fa) if fa and "invalid" not in fa else None})
            print(json.dumps(rows[-1]), flush=True)
    out = {"model": model, "db": str(default_db()), "step_limit_failures": len(rows),
           "last_call_was_valid_final_answer": sum(1 for r in rows if r["would_score"] is not None),
           "failures": rows}
    (run / "step-limit-replay.json").write_text(json.dumps(out, indent=1) + "\n")
    print(f"{out['last_call_was_valid_final_answer']} of {len(rows)} step-limit failures ended on a valid final_answer")


if __name__ == "__main__":
    main(*sys.argv[1:])
