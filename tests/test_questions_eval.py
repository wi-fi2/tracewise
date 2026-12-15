import json
from pathlib import Path

import duckdb
import pytest

from tracewise import kpi, mine
from tracewise.evaluate import (
    answer_correct,
    bootstrap,
    cluster_paired_bootstrap,
    mcnemar_exact,
    paired_bootstrap,
    provenance_ok,
    scope_csv,
    score,
    summarize,
    support_ok,
)
from tracewise.mine import CaseFilter
from tracewise.questions import (
    build_questions,
    g_ibp_count,
    g_ibp_value,
    g_longest_throughput,
    g_median_itc,
    g_paid_before_gr,
    g_repeated_gr,
    g_top_variant_count,
    scope_events,
)

ROOT = Path(__file__).resolve().parents[1]
FULL_DB, QUESTIONS = ROOT / "data" / "full" / "tracewise.duckdb", ROOT / "results" / "eval" / "questions.jsonl"


@pytest.fixture(scope="module")
def con(sample_db):
    return duckdb.connect(str(sample_db), read_only=True)


@pytest.fixture(scope="module")
def vendors(con):
    rows = con.execute("SELECT vendor FROM cases GROUP BY vendor HAVING count(*) >= 5 ORDER BY count(*) DESC, vendor LIMIT 25")
    return [r[0] for r in rows.fetchall()]


def crosscheck(con, v):
    """Gold answers (plain Python) and the agent's tools (SQL) are separate implementations; they must agree."""
    traces = scope_events(con, vendor=v)
    f = CaseFilter(vendor=v)
    summ = {r[0]: r for r in kpi.summary(con, f).rows}
    for gold_fn, flag in ((g_ibp_count, "invoice_before_po"), (g_paid_before_gr, "paid_before_gr")):
        g = gold_fn(traces, {})
        assert (int(g.answer) if g else 0) == summ[flag][1], (v, flag)
        if g:
            assert sorted(kpi.flagged_cases(con, f, flag, limit=200).case_ids) == g.support
    if g := g_ibp_value(traces, {}):
        assert float(g.answer) == pytest.approx(summ["invoice_before_po"][3])
    if g := g_median_itc(traces, {}):
        assert float(g.answer) == pytest.approx(summ["invoice_to_clear_days (median)"][3], abs=0.006)
    if g := g_top_variant_count(traces, {}):
        assert int(g.answer) == mine.variants(con, f, top=1).rows[0][1]
    assert mine.throughput(con, f).rows[0][5] in g_longest_throughput(traces, {}).accept
    g = g_repeated_gr(traces, {})
    rw = {r[0]: r[1] for r in mine.rework(con, f, top=50).rows}
    assert (int(g.answer) if g else 0) == rw.get("Record Goods Receipt", 0)


def test_gold_python_agrees_with_tool_sql_on_sample_vendors(con, vendors):
    assert len(vendors) >= 20
    for v in vendors:
        crosscheck(con, v)


@pytest.mark.skipif(not FULL_DB.exists() or not QUESTIONS.exists(), reason="needs the full log (tracewise load)")
def test_gold_python_agrees_with_tool_sql_on_every_evaluation_vendor():
    con = duckdb.connect(str(FULL_DB), read_only=True)
    vendors = sorted({json.loads(line)["scope"].get("vendor") for line in QUESTIONS.read_text().splitlines()} - {None})
    for v in vendors:
        crosscheck(con, v)


def test_build_questions_is_deterministic_and_scoped(con):
    a = build_questions(con, {"count_rework": 2, "longest_throughput": 2})
    b = build_questions(con, {"count_rework": 2, "longest_throughput": 2})
    assert a == b and len(a) == 4
    for item in a:
        assert item["scope"]["vendor"] in item["question"]
        assert item["gold"]["support"]


def test_flat_csv_holds_the_whole_scope(con, vendors):
    text, n = scope_csv(con, {"vendor": vendors[0]})
    assert n == con.execute("SELECT count(*) FROM events JOIN cases USING (case_id) WHERE vendor = ?", [vendors[0]]).fetchone()[0]
    assert len(text.splitlines()) == n + 1


@pytest.mark.parametrize("gold,answer,ok", [
    ({"kind": "int", "answer": "1234"}, "1,234 cases", True),
    ({"kind": "int", "answer": "12"}, "12.0", True),
    ({"kind": "int", "answer": "12"}, "13", False),
    ({"kind": "float", "answer": "42.05", "tolerance": 0.011}, "42.06 days", True),
    ({"kind": "float", "answer": "42.05", "tolerance": 0.011}, "42.1", False),
    ({"kind": "case", "answer": "4507000934_00010", "accept": ["4507000934_00010", "4507000934_00020"]}, "4507000934_00020", True),
    ({"kind": "case", "answer": "4507000934_00010", "accept": ["4507000934_00010"]}, "4507000934_00010 or 4507000934_00020", False),
    ({"kind": "activity", "answer": "Record Goods Receipt"}, "'record goods receipt'", True),
    ({"kind": "activity", "answer": "Record Goods Receipt"}, None, False),
])
def test_answer_matching(gold, answer, ok):
    assert answer_correct(gold, answer) is ok


def test_support_requires_cited_cases_all_in_the_gold_set():
    gold = {"support": ["4500000001_00010", "4500000002_00010"]}
    assert support_ok(gold, ["4500000001_00010"])
    assert not support_ok(gold, [])
    assert not support_ok(gold, ["4500000001_00010", "4500000009_00010"])


def test_provenance_needs_every_cited_id_in_the_agents_own_tool_results():
    ev = [{"tool": "sql", "case_ids": ["4500000001_00010,4500000002_00010"]},  # string_agg output: one recorded string
          {"tool": "sql", "case_ids": ["4500000003_00010"], "error": "bad query"}]
    assert provenance_ok({"case_ids": ["4500000001_00010", "4500000002_00010"], "evidence": ev})
    assert not provenance_ok({"case_ids": ["4500000001_00010", "4500000003_00010"], "evidence": ev})  # only from a failed call
    assert not provenance_ok({"case_ids": [], "evidence": ev})
    s = score({"gold": {"kind": "int", "answer": "1", "support": ["4500000009_00010"]}},
              {"answer": "1", "case_ids": ["4500000009_00010"], "evidence": []})
    assert s["correct_supported"] and not s["provenance"] and s["no_evidence"]


def test_bootstrap_intervals():
    lo, hi = bootstrap([1.0] * 10)
    assert lo == hi == 1.0
    d, lo, hi = paired_bootstrap([1.0, 0.0] * 20, [1.0, 0.0] * 20)
    assert d == lo == hi == 0.0
    d, lo, hi = paired_bootstrap([1.0] * 30 + [0.0] * 10, [0.0] * 40)
    assert d == 0.75 and 0.55 <= lo < d < hi <= 0.9  # binomial SE at n=40 is about 0.07


def test_exact_mcnemar_counts_discordant_pairs():
    a = [True] * 30 + [True, True] + [False] * 8
    b = [True] * 30 + [False, False] + [True] * 8
    m = mcnemar_exact(a, b)
    assert (m["a_only"], m["b_only"]) == (2, 8)
    assert abs(m["p_exact"] - 2 * (1 + 10 + 45) / 2 ** 10) < 1e-12  # 0.109375
    assert mcnemar_exact([True, False], [True, False])["p_exact"] == 1.0


def test_template_bootstrap_resamples_whole_templates():
    # Within each template both arms agree on every question: no resample of templates can show a difference.
    a, b = [1.0, 1.0, 0.0, 0.0], [1.0, 1.0, 0.0, 0.0]
    assert cluster_paired_bootstrap(a, b, ["t1", "t1", "t2", "t2"]) == (0.0, 0.0)
    lo, hi = cluster_paired_bootstrap([1.0, 1.0, 0.0, 0.0], [0.0, 0.0, 0.0, 0.0], ["t1", "t1", "t2", "t2"])
    assert lo == 0.0 and hi == 1.0


def test_summarize_pairs_arms_question_by_question():
    qs = [{"id": f"t-{i}", "template": "t", "split": "test",
           "gold": {"kind": "int", "answer": "3", "support": ["4500000001_00010"]}} for i in range(4)]
    good = {"answer": "3", "case_ids": ["4500000001_00010"], "steps": 2}
    bad = {"answer": "4", "case_ids": [], "steps": 1}
    outputs = {"pm": {q["id"]: good for q in qs}, "flat": {q["id"]: (good if i == 0 else bad) for i, q in enumerate(qs)}}
    s = summarize(qs, outputs)
    assert s["arms"]["pm"]["correct_supported"]["k"] == 4 and s["arms"]["flat"]["correct_supported"]["k"] == 1
    assert s["paired"]["pm-flat"]["diff"] == 0.75
    assert s["by_template"]["t"] == {"flat": "1/4", "pm": "4/4"}
    assert score(qs[0], {"answer": None, "error": "quota"})["error"]
