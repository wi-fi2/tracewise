"""Export the committed sample and evaluation outputs to results/site/ for the project website.

    python scripts/export_site.py

Writes two files, both derived only from committed inputs:
  results/site/exception_sample.json  flagged cases of the committed BPI 2019 sample (data/sample/*.parquet),
                                      with their events and the SQL that selects them
  results/site/eval_questions.json    every held-out question with each arm's recorded answer, citations,
                                      SQL evidence and its score (scored with tracewise.evaluate.score)

The site build (site/scripts/build-data.mjs) reads these files; it does not run Python.
"""

from __future__ import annotations

import json
from pathlib import Path

from tracewise import kpi
from tracewise.db import connect
from tracewise.evaluate import load_jsonl, not_run, score
from tracewise.mine import CASE_KPIS_SQL, FLAGS, create_views

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "sample"
RUN = ROOT / "results" / "eval" / "runs" / "gemini-3.1-flash-lite"
OUT = ROOT / "results" / "site"

EVENTS_SQL = "SELECT event_idx, activity, ts, net_worth FROM events WHERE case_id = ? ORDER BY ts, event_idx"


def flag_sql() -> dict[str, str]:
    """The boolean expression that defines each flag in the case_kpis view, as written in mine.py."""
    out = {}
    lines = CASE_KPIS_SQL.splitlines()
    for flag in FLAGS:
        for i, line in enumerate(lines):
            if line.rstrip().endswith(f"AS {flag},"):
                start = i
                while start > 0 and not lines[start - 1].rstrip().endswith(","):
                    start -= 1
                out[flag] = "\n".join(x.strip() for x in lines[start:i + 1]).rstrip(",")
    return out


def exception_sample() -> dict:
    con = connect(None)
    con.execute(f"CREATE TABLE cases AS SELECT * FROM '{SAMPLE / 'cases.parquet'}'")
    con.execute(f"CREATE TABLE events AS SELECT * FROM '{SAMPLE / 'events.parquet'}'")
    create_views(con)
    queue_sql, rows = kpi.exception_queue(con, limit=100000)
    n_cases, n_events = con.execute("SELECT (SELECT count(*) FROM cases), (SELECT count(*) FROM events)").fetchone()
    flag_counts = {f: con.execute(f"SELECT count(*) FROM case_kpis WHERE {f}").fetchone()[0] for f in FLAGS}
    cases = []
    for r in rows:
        ev = con.execute(EVENTS_SQL, [r["case_id"]]).fetchall()
        k = con.execute("SELECT po_ts, gr_ts, ir_ts, vi_ts, clear_ts, n_change_price, n_change_qty "
                        "FROM case_kpis WHERE case_id = ?", [r["case_id"]]).fetchone()
        cases.append({
            "case_id": r["case_id"], "vendor": r["vendor"], "item_category": r["item_category"],
            "po_value": r["po_value"], "flags": r["flags"], "invoice_to_clear_days": r["invoice_to_clear_days"],
            "milestones": {"po": str(k[0]) if k[0] else None, "gr": str(k[1]) if k[1] else None,
                           "ir": str(k[2]) if k[2] else None, "vi": str(k[3]) if k[3] else None,
                           "clear": str(k[4]) if k[4] else None},
            "n_change_price": k[5], "n_change_qty": k[6],
            "events": [{"idx": e[0], "activity": e[1], "ts": str(e[2]), "net_worth": e[3]} for e in ev],
        })
    return {"source": "data/sample/cases.parquet, data/sample/events.parquet",
            "n_cases": n_cases, "n_events": n_events, "flag_counts": flag_counts,
            "flag_descriptions": FLAGS, "flag_sql": flag_sql(), "queue_sql": queue_sql.strip(),
            "events_sql": EVENTS_SQL, "cases": cases}


def eval_questions() -> dict:
    qs = [q for q in load_jsonl(ROOT / "results" / "eval" / "questions.jsonl") if q["split"] == "test"]
    outs = {a: {o["id"]: o for o in load_jsonl(RUN / f"test-{a}.jsonl")} for a in ("flat", "sql", "pm")}
    items = []
    for q in qs:
        arms = {}
        for a, by_id in outs.items():
            o = by_id.get(q["id"])
            if o is None or not_run(o):
                arms[a] = {"not_run": True, "error": (o or {}).get("error")}
                continue
            s = score(q, o)
            arms[a] = {
                "answer": o.get("answer"), "case_ids": o.get("case_ids") or [], "explanation": o.get("explanation"),
                "steps": o.get("steps"), "error": o.get("error"),
                "correct": s["correct"], "supported": s["supported"], "correct_supported": s["correct_supported"],
                "provenance": s["provenance"] if a != "flat" else None,
                "evidence": [{"tool": e.get("tool"), "sql": e.get("sql"), "n_case_ids": len(e.get("case_ids") or []),
                              "error": e.get("error")} for e in o.get("evidence") or []],
            }
        in_headline = all(not arms[a].get("not_run") for a in arms)
        items.append({"id": q["id"], "template": q["template"], "question": q["question"],
                      "gold": {"answer": q["gold"]["answer"], "kind": q["gold"]["kind"], "support": q["gold"]["support"]},
                      "in_headline": in_headline, "arms": arms})
    return {"model": "gemini-3.1-flash-lite", "source": str(RUN.relative_to(ROOT)), "questions": items}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in (("exception_sample.json", exception_sample()), ("eval_questions.json", eval_questions())):
        data["generated_by"] = "scripts/export_site.py"
        (OUT / name).write_text(json.dumps(data, indent=1, default=str) + "\n")
        print(f"wrote results/site/{name}")


if __name__ == "__main__":
    main()
