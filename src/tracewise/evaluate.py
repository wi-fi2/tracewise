"""Three-arm evaluation: flat-CSV prompting vs text-to-SQL agent vs process-mining-tool agent.

Arms (same model, same question text, same answer schema):
  flat  one call; the prompt holds every event of the question's scope (one vendor or one case) as CSV
  sql   the LangGraph agent with only a read-only SQL tool and the raw table schema
  pm    the same agent with process-mining and KPI tools (plus SQL) and the case_kpis view documented

A question is scored "correct" when the answer matches the code-computed gold, and "supported" when the
answer cites at least one case ID and every cited ID is in the gold support set (the cases that make up
the gold answer). The headline metric, "correct with gold-matching citations", is correct AND supported
(key `correct_supported`). It checks citations against the gold, not where they came from: a separate
"provenance" check (agent arms only) asks whether every cited ID appears in the case IDs recorded from
the agent's own tool results. Intervals are percentile bootstraps over questions; arm differences use a
paired bootstrap (the same resampled questions for both arms).
"""

from __future__ import annotations

import json
import math
import random
import re
from pathlib import Path

from .agent import AgentAnswer, ask
from .tools import FinalAnswer

ARMS = ("flat", "sql", "pm")
CASE_ID = re.compile(r"\b\d{10}_\d{5}\b")

FLAT_PROMPT = """You answer questions about a purchase-to-pay event log (SAP purchase order items).
Below is the complete event log, as CSV, for every case in the question's scope. Rows are ordered by case_id, then
timestamp, then event_idx (the position in the source log, which breaks ties between equal timestamps).
net_worth is the 'Cumulative net worth (EUR)' attribute of the event.

```csv
{csv}
```

Question: {question}

Reply with a JSON object only: {{"answer": "<a number, a case ID or an activity name, nothing else>",
"case_ids": ["<case IDs that support the answer>"], "explanation": "<one sentence>"}}"""


def scope_csv(con, scope: dict) -> tuple[str, int]:
    where, arg = ("c.case_id = ?", scope["case_id"]) if "case_id" in scope else ("c.vendor = ?", scope["vendor"])
    rows = con.execute(
        "SELECT e.case_id, e.event_idx, e.activity, strftime(e.ts, '%Y-%m-%d %H:%M') AS ts, e.net_worth, c.item_category "
        f"FROM events e JOIN cases c USING (case_id) WHERE {where} ORDER BY e.case_id, e.ts, e.event_idx", [arg]).fetchall()
    lines = ["case_id,event_idx,activity,timestamp,net_worth,item_category"]
    for r in rows:
        nw = "" if r[4] is None else (f"{r[4]:.0f}" if float(r[4]).is_integer() else f"{r[4]}")
        lines.append(f"{r[0]},{r[1]},{r[2]},{r[3]},{nw},\"{r[5]}\"")
    return "\n".join(lines), len(rows)


def run_flat(llm, con, q: dict) -> AgentAnswer:
    csv, _ = scope_csv(con, q["scope"])
    prompt = FLAT_PROMPT.format(csv=csv, question=q["question"])
    try:
        msg = llm.chat([{"role": "user", "content": prompt}], json_mode=True)
    except Exception as e:
        return AgentAnswer(question=q["question"], answer=None, error=f"{type(e).__name__}: {e}"[:500])
    text = msg.get("content") or ""
    start, end = text.find("{"), text.rfind("}")
    try:
        fa = FinalAnswer.model_validate(json.loads(text[start:end + 1]))
    except Exception as e:
        return AgentAnswer(question=q["question"], answer=None, error=f"unparseable reply: {e}"[:300], steps=1)
    return AgentAnswer(question=q["question"], answer=fa.answer, case_ids=fa.case_ids, explanation=fa.explanation, steps=1)


def run_arm(arm: str, llm, con, q: dict) -> AgentAnswer:
    if arm == "flat":
        return run_flat(llm, con, q)
    return ask(llm, con, q["question"], toolset=arm)


# ---- scoring ------------------------------------------------------------------------------------------

def _number(text: str) -> float | None:
    m = re.search(r"-?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?", text.replace(" ", ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().strip("'\"`.").lower())


def answer_correct(gold: dict, answer: str | None) -> bool:
    if answer is None:
        return False
    kind = gold["kind"]
    if kind in ("int", "float"):
        x = _number(answer)
        if x is None:
            return False
        if kind == "int":
            return x == int(gold["answer"])
        return abs(x - float(gold["answer"])) <= gold["tolerance"]
    if kind == "case":
        ids = CASE_ID.findall(answer)
        return len(ids) == 1 and ids[0] in gold["accept"]
    return _norm(answer) == _norm(gold["answer"])


def support_ok(gold: dict, case_ids: list[str]) -> bool:
    cited = {i for c in case_ids for i in CASE_ID.findall(str(c))}
    return bool(cited) and cited <= set(gold["support"])


def seen_case_ids(out: dict) -> set[str]:
    """Case IDs in the agent's own successful tool results, as recorded in its evidence."""
    ok = [e for e in out.get("evidence") or [] if not e.get("error")]
    return {i for e in ok for c in e.get("case_ids") or [] for i in CASE_ID.findall(str(c))}


def provenance_ok(out: dict) -> bool:
    """Every cited case ID was in a tool result the agent received (a lower bound on what it saw: only
    case_id-like result columns are recorded)."""
    cited = {i for c in out.get("case_ids") or [] for i in CASE_ID.findall(str(c))}
    return bool(cited) and cited <= seen_case_ids(out)


def score(q: dict, out: dict) -> dict:
    correct = answer_correct(q["gold"], out.get("answer"))
    supported = support_ok(q["gold"], out.get("case_ids") or [])
    return {"correct": correct, "supported": supported, "correct_supported": correct and supported,
            "provenance": provenance_ok(out),
            "no_evidence": out.get("answer") is not None and not any(not e.get("error") for e in out.get("evidence") or []),
            "error": out.get("error") is not None and out.get("answer") is None}


def bootstrap(values: list[float], reps: int = 10000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    return means[int(0.025 * reps)], means[int(0.975 * reps) - 1]


def paired_bootstrap(a: list[float], b: list[float], reps: int = 10000, seed: int = 0) -> tuple[float, float, float]:
    """Mean of a - b with a 95% percentile interval, resampling questions jointly."""
    rng = random.Random(seed)
    n = len(a)
    diffs = []
    for _ in range(reps):
        idx = [rng.randrange(n) for _ in range(n)]
        diffs.append(sum(a[i] - b[i] for i in idx) / n)
    diffs.sort()
    return sum(x - y for x, y in zip(a, b)) / n, diffs[int(0.025 * reps)], diffs[int(0.975 * reps) - 1]


def cluster_paired_bootstrap(a: list[float], b: list[float], clusters: list[str], reps: int = 10000,
                             seed: int = 0) -> tuple[float, float]:
    """95% percentile interval of mean(a - b) resampling whole clusters (question templates) with
    replacement: questions from one template are correlated, so this is the more honest interval."""
    rng = random.Random(seed)
    groups: dict[str, list[int]] = {}
    for i, c in enumerate(clusters):
        groups.setdefault(c, []).append(i)
    keys = sorted(groups)
    diffs = []
    for _ in range(reps):
        idx = [i for _ in keys for i in groups[keys[rng.randrange(len(keys))]]]
        diffs.append(sum(a[i] - b[i] for i in idx) / len(idx))
    diffs.sort()
    return diffs[int(0.025 * reps)], diffs[int(0.975 * reps) - 1]


def mcnemar_exact(a: list[bool], b: list[bool]) -> dict:
    """Discordant pairs and the exact two-sided McNemar p-value (binomial test on the discordant pairs)."""
    a_only = sum(1 for x, y in zip(a, b) if x and not y)
    b_only = sum(1 for x, y in zip(a, b) if y and not x)
    n = a_only + b_only
    p = 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, k) for k in range(min(a_only, b_only) + 1)) / 2 ** n)
    return {"a_only": a_only, "b_only": b_only, "p_exact": p}


def not_run(out: dict) -> bool:
    """The model was never asked or never answered for reasons outside the arm: quota, outage, missing cache.
    These questions are left out of every arm (and listed), not scored as wrong. Running out of steps is the
    arm's own failure and is scored as wrong."""
    return out.get("answer") is None and (out.get("error") or "").startswith(("LLMError", "CacheMiss"))


def summarize(questions: list[dict], outputs: dict[str, dict[str, dict]], split: str = "test") -> dict:
    split_qs = [q for q in questions if q["split"] == split]
    qs = [q for q in split_qs if all(q["id"] in outputs[a] and not not_run(outputs[a][q["id"]]) for a in outputs)]
    arms = [a for a in ARMS if a in outputs]
    scores = {a: [score(q, outputs[a][q["id"]]) for q in qs] for a in arms}
    excluded = {q["id"]: sorted(a for a in outputs if q["id"] not in outputs[a] or not_run(outputs[a][q["id"]]))
                for q in split_qs if q not in qs}
    out: dict = {"split": split, "n_questions": len(qs), "n_templates": len({q["template"] for q in qs}), "arms": {}, "paired": {},
                 "by_template": {}, "not_run": excluded}
    for a in arms:
        row = {}
        for metric in ("correct_supported", "correct", "supported"):
            v = [float(s[metric]) for s in scores[a]]
            lo, hi = bootstrap(v)
            row[metric] = {"k": int(sum(v)), "n": len(v), "rate": sum(v) / len(v), "ci95": [lo, hi]}
        if a != "flat":  # the flat-CSV arm has no tools, so no recorded tool results to trace citations to
            v = [float(s["provenance"]) for s in scores[a]]
            lo, hi = bootstrap(v)
            row["provenance"] = {"k": int(sum(v)), "n": len(v), "rate": sum(v) / len(v), "ci95": [lo, hi]}
        row["answered_without_tool_evidence"] = sum(s["no_evidence"] for s in scores[a])
        row["no_answer"] = sum(s["error"] for s in scores[a])
        steps = [outputs[a][q["id"]].get("steps", 0) for q in qs]
        row["mean_steps"] = sum(steps) / len(steps)
        out["arms"][a] = row
    templates = [q["template"] for q in qs]
    for x, y in (("pm", "sql"), ("pm", "flat"), ("sql", "flat")):
        if x in scores and y in scores:
            a, b = [float(s["correct_supported"]) for s in scores[x]], [float(s["correct_supported"]) for s in scores[y]]
            d, lo, hi = paired_bootstrap(a, b)
            clo, chi = cluster_paired_bootstrap(a, b, templates)
            out["paired"][f"{x}-{y}"] = {
                "diff": d, "ci95": [lo, hi], "ci95_template_bootstrap": [clo, chi],
                "mcnemar": {m: mcnemar_exact([s[m] for s in scores[x]], [s[m] for s in scores[y]])
                            for m in ("correct_supported", "correct")}}
    # Questions left out because one arm never ran them: what the arms that did run scored on them.
    excl = [q for q in split_qs if q not in qs]
    out["not_run_scores"] = {a: {"k": sum(score(q, outputs[a][q["id"]])["correct_supported"] for q in excl
                                         if q["id"] in outputs[a] and not not_run(outputs[a][q["id"]])),
                                 "n": sum(1 for q in excl if q["id"] in outputs[a] and not not_run(outputs[a][q["id"]]))}
                             for a in arms} if excl else {}
    for t in sorted({q["template"] for q in qs}):
        idx = [i for i, q in enumerate(qs) if q["template"] == t]
        out["by_template"][t] = {a: f"{sum(scores[a][i]['correct_supported'] for i in idx)}/{len(idx)}" for a in arms}
    return out


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _p(p: float) -> str:
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def markdown_table(summary: dict) -> str:
    names = {"flat": "Flat CSV in the prompt", "sql": "Text-to-SQL agent", "pm": "Process-mining-tool agent"}
    lines = [
        f"{'Held-out' if summary['split'] == 'test' else 'Dev'} split: {summary['n_questions']} questions from "
        f"{summary['n_templates']} templates."
        + (f" Not run in every arm (quota or outage), so left out: {', '.join(summary['not_run'])}." if summary["not_run"] else ""),
        "",
        "| Arm | Correct with gold-matching citations | 95% CI | Correct answer | Citations match gold | "
        "Citations seen in own tool output | Answered with no query evidence | No answer | Mean model calls |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for a, r in summary["arms"].items():
        cs, c, s = r["correct_supported"], r["correct"], r["supported"]
        prov = f"{r['provenance']['k']}/{r['provenance']['n']}" if "provenance" in r else "n/a (no tools)"
        lines.append(
            f"| {names[a]} | {cs['k']}/{cs['n']} ({100 * cs['rate']:.1f}%) | {100 * cs['ci95'][0]:.1f}–{100 * cs['ci95'][1]:.1f}% "
            f"| {c['k']}/{c['n']} | {s['k']}/{s['n']} | {prov} | {r['answered_without_tool_evidence']} | {r['no_answer']} "
            f"| {r['mean_steps']:.1f} |")
    if summary.get("not_run_scores"):
        lines += ["", "On the questions left out, the arms that ran them scored (correct with gold-matching citations): "
                  + ", ".join(f"{names[a]} " + (f"{v['k']}/{v['n']}" if v["n"] else "not run")
                            for a, v in summary["not_run_scores"].items()) + "."]
    lines += ["", "| Paired difference (correct with gold-matching citations) | Mean | 95% CI (questions) | 95% CI (templates) "
              "| Discordant pairs, headline (x only / y only) | Exact McNemar p | Discordant pairs, answer only | Exact McNemar p |",
              "|---|---|---|---|---|---|---|---|"]
    for k, v in summary["paired"].items():
        mh, ma = v["mcnemar"]["correct_supported"], v["mcnemar"]["correct"]
        ct = v["ci95_template_bootstrap"]
        lines.append(f"| {k} | {100 * v['diff']:+.1f} pts | {100 * v['ci95'][0]:+.1f} to {100 * v['ci95'][1]:+.1f} pts "
                     f"| {100 * ct[0]:+.1f} to {100 * ct[1]:+.1f} pts | {mh['a_only']} / {mh['b_only']} | {_p(mh['p_exact'])} "
                     f"| {ma['a_only']} / {ma['b_only']} | {_p(ma['p_exact'])} |")
    arms = list(summary["arms"])
    lines += ["", "| Template | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
    for t, row in summary["by_template"].items():
        lines.append(f"| {t} | " + " | ".join(row[a] for a in arms) + " |")
    return "\n".join(lines)
