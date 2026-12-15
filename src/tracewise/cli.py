"""tracewise command line."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import kpi, mine
from .db import connect, default_db

RESULTS = Path("results")


def _db(args) -> Path:
    path = Path(args.db) if args.db else default_db()
    if not path.exists():
        sys.exit(f"no database at {path}: run `tracewise load` or `tracewise sample-db` first")
    return path


def _llm(args):
    from .llm import LLM

    return LLM(provider=args.provider, model=args.model, cache_dir=Path(args.cache), replay_only=args.replay)


def _print(obj) -> None:
    print(json.dumps(obj, indent=1, default=str))


def cmd_load(args) -> None:
    from .load import load

    t = time.time()
    info = load(Path(args.xes), Path(args.out), verify=not args.no_verify)
    info["seconds"] = round(time.time() - t, 1)
    _print(info)


def cmd_sample_db(args) -> None:
    from .load import build_db, sample_parquet

    out = Path(args.out)
    if args.full:
        _print(sample_parquet(Path(args.full), out))
    else:  # rebuild the DuckDB file from the committed Parquet sample
        _print(build_db(out, out / "tracewise.duckdb"))


def cmd_kpi(args) -> None:
    _print(kpi.totals(connect(_db(args), read_only=True)))


def cmd_mine(args) -> None:
    con = connect(_db(args), read_only=True)
    f = mine.CaseFilter(vendor=args.vendor, company=args.company, item_category=args.item_category)
    fn = {"variants": lambda: mine.variants(con, f, args.top), "dfg": lambda: mine.directly_follows(con, f, args.activity, args.top),
          "throughput": lambda: mine.throughput(con, f), "rework": lambda: mine.rework(con, f, args.top),
          "conformance": lambda: mine.conformance(con, f)}[args.analysis]
    res = fn()
    print(res.sql, "\n")
    for row in [res.columns, *res.rows]:
        print(" | ".join(str(v) for v in row))


def cmd_value(args) -> None:
    from .value import measured, scenario_tables

    m = measured(connect(_db(args), read_only=True))
    path = RESULTS / "value_case.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(m, indent=1) + "\n")
    print(scenario_tables(m))
    print(f"\nmeasured inputs -> {path}")


def cmd_audit(args) -> None:
    _print(kpi.audit_sample(connect(_db(args), read_only=True), args.flag, args.n, args.seed))


def cmd_ask(args) -> None:
    from .agent import ask
    from .tools import open_readonly

    ans = ask(_llm(args), open_readonly(_db(args)), args.question, toolset=args.toolset)
    print(ans.model_dump_json(indent=1))


def cmd_eval_questions(args) -> None:
    from .questions import build_questions

    qs = build_questions(connect(_db(args), read_only=True))
    path = RESULTS / "eval" / "questions.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(q) + "\n" for q in qs))
    print(f"{len(qs)} questions -> {path}")


def _run_dir(model: str) -> Path:
    """Outputs of each model live apart: arms are only ever compared within one model."""
    return RESULTS / "eval" / "runs" / model


def cmd_eval_run(args) -> None:
    from .evaluate import load_jsonl, not_run, run_arm
    from .tools import open_readonly

    questions = [q for q in load_jsonl(RESULTS / "eval" / "questions.jsonl") if q["split"] == args.split]
    if args.templates:
        questions = [q for q in questions if q["template"] in args.templates.split(",")]
    questions = questions[: args.limit] if args.limit else questions
    con = open_readonly(_db(args))
    for arm in args.arms.split(","):
        llm = _llm(args)
        path = _run_dir(args.model) / f"{args.split}-{arm}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        done = {r["id"]: r for r in load_jsonl(path)}
        if args.retry_errors:
            done = {k: v for k, v in done.items() if not not_run(v)}
        path.write_text("".join(json.dumps(r) + "\n" for r in done.values()))
        quota_hit = False
        for q in questions:
            if q["id"] in done:
                continue
            t = time.time()
            ans = run_arm(arm, llm, con, q)
            rec = {"id": q["id"], "arm": arm, "model": llm.name, **ans.model_dump(exclude={"question"}),
                   "seconds": round(time.time() - t, 1)}
            with path.open("a") as fh:
                fh.write(json.dumps(rec, default=str) + "\n")
            print(f"{arm} {q['id']}: {ans.answer!r} (gold {q['gold']['answer']}) {ans.error or ''}", flush=True)
            if ans.error and "quota" in ans.error:
                quota_hit = True
                break
        # API usage of this invocation (cached replies cost nothing and are counted separately)
        usage_path = _run_dir(args.model) / f"{args.split}-{arm}-usage.jsonl"
        with usage_path.open("a") as fh:
            fh.write(json.dumps({"model": llm.name, **llm.usage.__dict__}) + "\n")
        print(arm, llm.usage)
        if quota_hit:
            sys.exit("daily quota exhausted; rerun with --retry-errors later to continue (finished questions are kept)")


def cmd_eval_score(args) -> None:
    from .evaluate import ARMS, load_jsonl, markdown_table, summarize

    questions = load_jsonl(RESULTS / "eval" / "questions.jsonl")
    run = _run_dir(args.model)
    outputs = {a: {r["id"]: r for r in load_jsonl(run / f"{args.split}-{a}.jsonl")} for a in ARMS}
    outputs = {a: v for a, v in outputs.items() if v}
    summary = summarize(questions, outputs, args.split)
    summary["model"] = args.model
    (run / f"summary-{args.split}.json").write_text(json.dumps(summary, indent=1) + "\n")
    md = markdown_table(summary)
    (run / f"summary-{args.split}.md").write_text(md + "\n")
    print(md)


def cmd_eval_show(args) -> None:
    """Print one question with every arm's recorded answer, cited cases and queries (no API key needed)."""
    from .evaluate import ARMS, load_jsonl, score

    q = next(q for q in load_jsonl(RESULTS / "eval" / "questions.jsonl") if q["id"] == args.id)
    print(f"{q['id']}: {q['question']}\ngold: {q['gold']['answer']} ({len(q['gold']['support'])} supporting cases)\n")
    for arm in ARMS:
        rec = next((r for r in load_jsonl(_run_dir(args.model) / f"{q['split']}-{arm}.jsonl") if r["id"] == q["id"]), None)
        if rec is None:
            continue
        s = score(q, rec)
        print(f"[{arm}] answer {rec['answer']!r}  correct={s['correct']} supported={s['supported']}  cited {rec['case_ids'][:5]}"
              + (f"  error: {rec['error'][:80]}" if rec.get("error") else ""))
        for e in rec["evidence"]:
            print(f"  - {e['tool']}: " + (e.get("error") or (e.get("sql") or "").replace("\n", " ")[:300]))
    print()


def cmd_demo(args) -> None:
    import subprocess

    app = Path(__file__).with_name("demo.py")
    env_db = ["--", "--db", str(_db(args))]
    sys.exit(subprocess.call([sys.executable, "-m", "streamlit", "run", str(app), *env_db]))


def main(argv: list[str] | None = None) -> None:
    from .llm import DEFAULT_MODEL, DEFAULT_PROVIDER

    p = argparse.ArgumentParser(prog="tracewise", description=__doc__)
    p.add_argument("--db", help="DuckDB file (default: $TRACEWISE_DB, data/full, then data/sample)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("load", help="XES -> Parquet -> DuckDB (verifies the pinned checksum)")
    s.add_argument("xes")
    s.add_argument("--out", default="data/full")
    s.add_argument("--no-verify", action="store_true")
    s.set_defaults(fn=cmd_load)

    s = sub.add_parser("sample-db", help="build the bundled sample database (or a new sample from --full)")
    s.add_argument("--full", help="directory of the full Parquet files to sample from")
    s.add_argument("--out", default="data/sample")
    s.set_defaults(fn=cmd_sample_db)

    sub.add_parser("kpi", help="log-wide KPI totals").set_defaults(fn=cmd_kpi)
    sub.add_parser("value", help="measured inputs and scenario tables for docs/value-case.md").set_defaults(fn=cmd_value)

    s = sub.add_parser("mine", help="variants, dfg, throughput, rework or conformance")
    s.add_argument("analysis", choices=["variants", "dfg", "throughput", "rework", "conformance"])
    s.add_argument("--vendor")
    s.add_argument("--company")
    s.add_argument("--item-category")
    s.add_argument("--activity", help="dfg: only edges leaving this activity")
    s.add_argument("--top", type=int, default=10)
    s.set_defaults(fn=cmd_mine)

    s = sub.add_parser("audit", help="random flagged cases with full event history, for reading by hand")
    s.add_argument("flag", choices=list(mine.FLAGS))
    s.add_argument("-n", type=int, default=10)
    s.add_argument("--seed", type=int, default=7)
    s.set_defaults(fn=cmd_audit)

    def llm_args(s):
        s.add_argument("--provider", default=DEFAULT_PROVIDER)
        s.add_argument("--model", default=DEFAULT_MODEL)
        s.add_argument("--cache", default="results/llm-cache")
        s.add_argument("--replay", action="store_true", help="use cached LLM responses only; never call an API")

    s = sub.add_parser("ask", help="ask the agent a question")
    s.add_argument("question")
    s.add_argument("--toolset", choices=["pm", "sql"], default="pm")
    llm_args(s)
    s.set_defaults(fn=cmd_ask)

    ev = sub.add_parser("eval", help="build questions, run arms, score").add_subparsers(dest="eval_cmd", required=True)
    ev.add_parser("questions").set_defaults(fn=cmd_eval_questions)
    s = ev.add_parser("run")
    s.add_argument("--arms", default="flat,sql,pm")
    s.add_argument("--split", choices=["dev", "test"], default="dev")
    s.add_argument("--templates", help="comma-separated template IDs")
    s.add_argument("--limit", type=int)
    s.add_argument("--retry-errors", action="store_true")
    llm_args(s)
    s.set_defaults(fn=cmd_eval_run)
    s = ev.add_parser("show", help="one question with every arm's recorded answer and queries")
    s.add_argument("id")
    s.add_argument("--model", default=DEFAULT_MODEL)
    s.set_defaults(fn=cmd_eval_show)
    s = ev.add_parser("score")
    s.add_argument("--split", choices=["dev", "test"], default="test")
    s.add_argument("--model", default=DEFAULT_MODEL, help="whose run to score")
    s.set_defaults(fn=cmd_eval_score)

    sub.add_parser("demo", help="Streamlit 'ask your process' page").set_defaults(fn=cmd_demo)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
