import json

import duckdb
import pytest

from tracewise.agent import ask
from tracewise.llm import LLM, CacheMiss, ScriptedLLM, request_key, tool_call
from tracewise.tools import TOOLSETS, SQLError, check_sql, open_readonly, run_sql


@pytest.mark.parametrize("query", [
    "DELETE FROM events",
    "SELECT 1; DROP TABLE events",
    "COPY events TO 'x.csv'",
    "ATTACH 'other.db'",
    "PRAGMA database_list",
    "SET threads = 8",
    "INSTALL httpfs",
])
def test_sql_guard_rejects_writes_and_side_effects(query):
    with pytest.raises(SQLError):
        check_sql(query)


def test_sql_guard_allows_keywords_inside_strings():
    assert check_sql("SELECT count(*) FROM events WHERE activity = 'Delete Purchase Order Item';")


@pytest.mark.parametrize("query", [
    "SELECT 'it''s' AS a, install AS b, 'x' AS c",  # keywords next to escaped quotes stay visible
    "SELECT 'a''' AS a, 1 AS copy, 'b' AS c",
    "-- just a comment\nDELETE FROM events",
    "/* note */ DROP TABLE events",
    "SELECT 1 /* outer /* inner */ ' */ , 1 AS copy --'",  # DuckDB reads `, 1 AS copy` as code; the old regex missed it
    "SELECT 1 -- '\n; DROP TABLE events",
    "SELECT $$x$$ AS a",
    "SELECT E'a\\'' AS a",
    "SELECT 'unterminated",
    "SELECT 1 /* unterminated",
])
def test_sql_guard_lexes_quotes_and_comments_like_duckdb(query):
    with pytest.raises(SQLError):
        check_sql(query)


@pytest.mark.parametrize("query, rows", [
    ("-- cases in the fixture\nSELECT count(*) AS n FROM cases WHERE case_id LIKE '45%'", [[7]]),
    ("/* a /* nested */ comment */ SELECT 'it''s; fine -- really' AS s", [["it's; fine -- really"]]),
    ("SELECT 1 AS \"update\", 'DROP' AS \"x\"\"y\";", [[1, "DROP"]]),
    ("SELECT 1 AS n -- trailing comment;", [[1]]),
])
def test_sql_guard_accepts_comments_and_escaped_quotes(fixture_db, query, rows):
    assert run_sql(open_readonly(fixture_db), query).rows == rows


def test_readonly_connection_blocks_file_access(fixture_db, tmp_path):
    con = open_readonly(fixture_db)
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    with pytest.raises(Exception, match="(?i)external|disabled|permission"):
        run_sql(con, f"SELECT * FROM read_csv('{secret}')")
    with pytest.raises(duckdb.Error):
        con.execute("SET enable_external_access = true")


def test_run_sql_collects_case_ids_and_truncates(fixture_db):
    con = open_readonly(fixture_db)
    res = run_sql(con, "SELECT case_id, activity FROM events ORDER BY case_id, event_idx", max_rows=3)
    assert len(res.rows) == 3 and "truncated" in res.note
    assert res.case_ids == ["4500000001_00010"]


def test_tool_schemas_have_no_refs():
    for tools in TOOLSETS.values():
        for t in tools:
            assert "$ref" not in json.dumps(t.spec())


def test_agent_cites_queries_and_cases(fixture_db):
    llm = ScriptedLLM([
        tool_call("kpi_summary", {"filter": {"vendor": "vendorID_0001"}}),
        tool_call("flagged_cases", {"filter": {"vendor": "vendorID_0001"}, "flag": "invoice_before_po"}, "c2"),
        tool_call("final_answer", {"answer": 1, "case_ids": ["4500000003_00010"], "explanation": "from the KPI tool"}, "c3"),
    ])
    ans = ask(llm, open_readonly(fixture_db), "How many invoice-before-PO cases for vendorID_0001?")
    assert ans.answer == "1" and ans.case_ids == ["4500000003_00010"] and ans.error is None
    assert [e.tool for e in ans.evidence] == ["kpi_summary", "flagged_cases"]
    assert all("vendorID_0001" in sql for sql in ans.queries)
    assert ans.evidence[1].case_ids == ["4500000003_00010"]
    # the tool result went back to the model as a tool message
    tool_msgs = [m for m in llm.requests[1] if m["role"] == "tool"]
    assert json.loads(tool_msgs[0]["content"])["columns"][0] == "kpi"


def test_agent_reports_tool_errors_to_the_model_and_recovers(fixture_db):
    llm = ScriptedLLM([
        tool_call("sql", {"query": "SELECT nope FROM events"}),
        tool_call("sql", {"query": "SELECT count(*) AS n FROM events"}, "c2"),
        {"role": "assistant", "content": '{"answer": "24", "case_ids": []}'},
    ])
    ans = ask(llm, open_readonly(fixture_db), "How many events?", toolset="sql")
    assert ans.answer == "24"
    assert ans.evidence[0].error and "nope" in ans.evidence[0].error
    assert "error" in json.loads(llm.requests[1][-1]["content"])


def test_sql_toolset_has_no_process_mining_tools(fixture_db):
    llm = ScriptedLLM([tool_call("variants", {}), tool_call("final_answer", {"answer": "x"}, "c2")])
    ans = ask(llm, open_readonly(fixture_db), "q", toolset="sql")
    assert ans.evidence[0].error == "unknown tool variants"


def test_agent_stops_at_step_limit(fixture_db):
    llm = ScriptedLLM([tool_call("sql", {"query": "SELECT 1"}, f"c{i}") for i in range(5)])
    ans = ask(llm, open_readonly(fixture_db), "q", toolset="sql", max_steps=3)
    assert ans.answer is None and ans.steps == 3 and "step limit" in ans.error


def test_agent_accepts_final_answer_on_the_last_permitted_call(fixture_db):
    # Regression: the graph used to stop when the step limit was reached, before dispatching a valid
    # final_answer returned by that last call.
    llm = ScriptedLLM([
        tool_call("sql", {"query": "SELECT count(*) AS n FROM events"}),
        tool_call("sql", {"query": "SELECT count(*) AS n FROM cases"}, "c2"),
        tool_call("final_answer", {"answer": 7, "case_ids": ["4500000001_00010"]}, "c3"),
    ])
    ans = ask(llm, open_readonly(fixture_db), "How many cases?", toolset="sql", max_steps=3)
    assert ans.answer == "7" and ans.case_ids == ["4500000001_00010"] and ans.error is None
    assert ans.steps == 3 and len(llm.requests) == 3 and [e.tool for e in ans.evidence] == ["sql", "sql"]


def test_agent_does_not_run_other_tools_after_the_step_limit(fixture_db):
    llm = ScriptedLLM([tool_call("sql", {"query": "SELECT 1"}, f"c{i}") for i in range(3)])
    ans = ask(llm, open_readonly(fixture_db), "q", toolset="sql", max_steps=2)
    assert ans.answer is None and ans.steps == 2 and len(ans.evidence) == 1


def test_agent_records_llm_failure_as_no_answer(fixture_db):
    ans = ask(ScriptedLLM([]), open_readonly(fixture_db), "q")
    assert ans.answer is None and "script exhausted" in ans.error


def test_llm_cache_replays_without_network(tmp_path):
    llm = LLM(provider="gemini", model="m", cache_dir=tmp_path, replay_only=True)
    messages = [{"role": "user", "content": "hi"}]
    with pytest.raises(CacheMiss):
        llm.chat(messages)
    key = request_key({"model": "m", "messages": messages, "temperature": 0.0})
    (tmp_path / key[:2]).mkdir()
    (tmp_path / key[:2] / f"{key}.json").write_text(json.dumps({"message": {"role": "assistant", "content": "cached"}}))
    assert llm.chat(messages)["content"] == "cached"
    assert llm.usage.cached == 1 and llm.usage.calls == 0
