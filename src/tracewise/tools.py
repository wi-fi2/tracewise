"""Read-only tools over the event log, exposed to the agent as OpenAI-style function tools.

Each tool returns a `mine.Result` (the SQL it ran, rows, supporting case IDs). The agent records
every call as evidence, so an answer always carries the queries and case IDs behind it.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import duckdb
from pydantic import BaseModel, Field, field_validator

from . import kpi, mine
from .db import connect
from .mine import CaseFilter, Result

MAX_ROWS = 40

SCHEMA_DOC = """\
Tables (DuckDB SQL):
- cases(case_id, purchasing_document, item, item_type, item_category, gr_based_inv_verif BOOLEAN, goods_receipt BOOLEAN,
  source_system, doc_category, company, spend_classification, spend_area, sub_spend_area, vendor, vendor_name, document_type)
  One row per purchase order item (a case). item_category is one of '3-way match, invoice before GR',
  '3-way match, invoice after GR', '2-way match', 'Consignment'.
- events(case_id, event_idx INTEGER, activity, ts TIMESTAMP, resource, net_worth DOUBLE)
  One row per event. Order events within a case by (ts, event_idx): event_idx is the position in the source log
  and breaks ties between equal timestamps. net_worth is the 'Cumulative net worth (EUR)' attribute.
Key activities: 'Create Purchase Order Item', 'Vendor creates invoice', 'Record Goods Receipt', 'Record Invoice Receipt',
'Clear Invoice', 'Change Price', 'Change Quantity', 'Remove Payment Block', 'Record Service Entry Sheet'."""

KPI_VIEW_DOC = """\
- case_kpis: one row per case with case_id, vendor, company, item_category, spend_area, po_ts, gr_ts, ir_ts, vi_ts, clear_ts
  (first timestamp of PO creation, goods receipt, invoice receipt, vendor invoice, clear invoice), cancel_ir_ts,
  po_value (net_worth on the
  first 'Create Purchase Order Item' event), n_change_price, n_change_qty, start_ts, end_ts, n_events, and flags
  invoice_before_po, invoice_before_gr, paid_before_gr, rework, invoice_to_clear_days, throughput_days."""


class SQLError(ValueError):
    pass


_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|create|drop|alter|attach|detach|copy|export|import|install|load|pragma|set|call|checkpoint|vacuum)\b",
    re.I,
)


def _code_only(q: str) -> str:
    """The query with string literals and quoted identifiers blanked ('' and "") and comments replaced by a
    space, lexed the way DuckDB does: '' and "" escapes, -- line comments, nested /* */ comments. What
    DuckDB could read differently is refused: E'...' strings with backslash escapes, dollar quoting."""
    out, i, n = [], 0, len(q)
    while i < n:
        c = q[i]
        if c in "'\"":
            if c == "'" and i > 0 and q[i - 1] in "eE" and (i == 1 or not (q[i - 2].isalnum() or q[i - 2] == "_")):
                end = q.find("'", i + 1)
                if end < 0 or "\\" in q[i + 1:end]:
                    raise SQLError("escape strings (E'...') with backslashes are not allowed")
            j = i + 1
            while True:
                j = q.find(c, j)
                if j < 0:
                    raise SQLError("unterminated quoted string or identifier")
                if q.startswith(c * 2, j):
                    j += 2
                    continue
                break
            out.append(c * 2)
            i = j + 1
        elif q.startswith("--", i):
            j = q.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif q.startswith("/*", i):
            depth, j = 1, i + 2
            while depth:
                if j >= n:
                    raise SQLError("unterminated /* comment")
                if q.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif q.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            out.append(" ")
            i = j
        elif c == "$":
            raise SQLError("dollar quoting and parameters are not allowed")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def check_sql(query: str) -> str:
    """Accept one read-only SELECT/WITH statement (leading comments allowed); return it without a trailing
    semicolon. Keywords are checked outside string literals, quoted identifiers and comments. This is a
    first line of defence: the connection itself is read-only with file access disabled."""
    code = _code_only(query).strip()
    while code.endswith(";"):
        code = code[:-1].rstrip()
    if ";" in code:
        raise SQLError("one statement only")
    if not re.match(r"^\(*\s*(select|with)\b", code, re.I):
        raise SQLError("only SELECT or WITH queries are allowed")
    if _FORBIDDEN.search(code):
        raise SQLError("query contains a forbidden keyword")
    return query.strip().rstrip(";").strip()


def open_readonly(db_path) -> duckdb.DuckDBPyConnection:
    """Read-only connection that also cannot touch the file system or change its own settings."""
    con = connect(db_path, read_only=True)
    try:
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
    except duckdb.InvalidInputException:
        pass  # this process already opened the file through here: the shared instance is locked
    if con.execute("SELECT current_setting('enable_external_access')").fetchone()[0]:
        raise RuntimeError(f"{db_path} is already open in this process with file access enabled")
    return con


def run_sql(con, query: str, max_rows: int = MAX_ROWS) -> Result:
    q = check_sql(query)
    cur = con.execute(q)
    columns = [d[0] for d in cur.description]
    rows = cur.fetchmany(max_rows + 1)
    res = Result(sql=q, columns=columns, rows=[[mine._plain(v) for v in r] for r in rows[:max_rows]])
    if len(rows) > max_rows:
        res.note = f"truncated to the first {max_rows} rows; aggregate in SQL instead of reading rows"
    for col in ("case_id", "case_ids", "example_case_ids"):
        if col in columns:
            i = columns.index(col)
            for r in res.rows:
                for cid in r[i] if isinstance(r[i], list) else [r[i]]:
                    if isinstance(cid, str) and cid not in res.case_ids:
                        res.case_ids.append(cid)
    return res


# ---- tool argument models -------------------------------------------------------------------------

class SQLArgs(BaseModel):
    query: str = Field(description="one read-only DuckDB SELECT/WITH statement")


class FilterArgs(BaseModel):
    filter: CaseFilter = Field(default_factory=CaseFilter)


class VariantArgs(FilterArgs):
    top: int = Field(10, ge=1, le=50)


class DFGArgs(FilterArgs):
    from_activity: str | None = Field(None, description="only edges leaving this activity")
    top: int = Field(20, ge=1, le=100)


class ThroughputArgs(FilterArgs):
    from_activity: str | None = Field(None, description="start at the first event with this activity (default: first event)")
    to_activity: str | None = Field(None, description="end at the first event with this activity at or after the start "
                                    "(default: last event)")


class FlaggedArgs(FilterArgs):
    flag: str = Field(description="one of " + ", ".join(mine.FLAGS))
    limit: int = Field(50, ge=1, le=200)
    order: str = Field("value", description="'value' (PO value) or 'days' (invoice-to-clear days)")


class CaseArgs(BaseModel):
    case_id: str


class FinalAnswer(BaseModel):
    answer: str = Field(description="the answer only: a number, a case ID or an activity name, without units or prose")
    case_ids: list[str] = Field(default_factory=list, description="case IDs that support the answer (up to 50)")
    explanation: str = Field("", description="one or two sentences on how the answer was obtained")

    @field_validator("answer", "explanation", mode="before")
    @classmethod
    def _text(cls, v):
        return "" if v is None else str(v) if isinstance(v, int | float) else v

    @field_validator("case_ids", mode="before")
    @classmethod
    def _ids(cls, v):
        if v is None:
            return []
        return [str(x) for x in v] if isinstance(v, list) else [str(v)]


class Tool(BaseModel):
    name: str
    description: str
    args: type[BaseModel]
    fn: Callable | None = None

    def spec(self) -> dict:
        schema = plain_schema(self.args.model_json_schema())
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": schema}}


def plain_schema(schema: dict) -> dict:
    """Inline $refs and drop the JSON-schema features some OpenAI-compatible endpoints reject
    (titles, `anyOf: [T, null]`)."""
    defs = schema.get("$defs", {})

    def walk(node):
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
        if "anyOf" in node:
            options = [o for o in node["anyOf"] if o.get("type") != "null"]
            if len(options) == 1:
                rest = {k: v for k, v in node.items() if k != "anyOf"}
                return walk({**options[0], **rest})
        return {k: walk(v) for k, v in node.items() if k not in ("title", "$defs", "default")}

    return walk(schema)


FILTER_NOTE = " Filter fields: vendor, company, item_category, spend_area, case_ids."

SQL_TOOL = Tool(name="sql", args=SQLArgs, fn=lambda con, a: run_sql(con, a.query),
                description="Run one read-only SQL query over the event log and return up to 40 rows.")
FINAL_TOOL = Tool(name="final_answer", args=FinalAnswer,
                  description="Give the final answer with the case IDs that support it. Call this exactly once, last.")

PM_TOOLS = [
    Tool(name="variants", args=VariantArgs, fn=lambda con, a: mine.variants(con, a.filter, a.top),
         description="Most frequent variants (full ordered activity sequences) with case counts and up to 5 example case IDs "
         "per variant (example_case_ids_shown says how many of the variant's cases are listed)." + FILTER_NOTE),
    Tool(name="directly_follows", args=DFGArgs, fn=lambda con, a: mine.directly_follows(con, a.filter, a.from_activity, a.top),
         description="Directly-follows graph: how often activity B immediately follows activity A within a case." + FILTER_NOTE),
    Tool(name="throughput", args=ThroughputArgs, fn=lambda con, a: mine.throughput(con, a.filter, a.from_activity, a.to_activity),
         description="Throughput time in days per case (n, mean, median, p90, max, slowest case)." + FILTER_NOTE),
    Tool(name="rework", args=VariantArgs, fn=lambda con, a: mine.rework(con, a.filter, a.top),
         description="Activities repeated within a case (rework loops): cases affected and the case with most repeats." + FILTER_NOTE),
    Tool(name="conformance", args=FilterArgs, fn=lambda con, a: mine.conformance(con, a.filter),
         description="Cases violating each rule of the expected purchase-to-pay flow: "
         + "; ".join(f"{k}: {v}" for k, v in mine.RULES.items()) + "." + FILTER_NOTE),
    Tool(name="kpi_summary", args=FilterArgs, fn=lambda con, a: kpi.summary(con, a.filter),
         description="Count and total PO value of cases per KPI flag ("
         + "; ".join(f"{k}: {v}" for k, v in mine.FLAGS.items()) + "), and median invoice-to-clear days." + FILTER_NOTE),
    Tool(name="flagged_cases", args=FlaggedArgs, fn=lambda con, a: kpi.flagged_cases(con, a.filter, a.flag, a.limit, a.order),
         description="List cases with a KPI flag set, with their milestone timestamps and PO value." + FILTER_NOTE),
    Tool(name="case_events", args=CaseArgs, fn=lambda con, a: mine.case_events(con, a.case_id),
         description="All events of one case in order (activity, timestamp, resource, net worth)."),
    Tool(name="case_kpis", args=CaseArgs, fn=lambda con, a: kpi.case_kpis(con, a.case_id),
         description="Milestone timestamps, PO value, rework counts and KPI flags of one case."),
]

TOOLSETS = {
    "sql": [SQL_TOOL, FINAL_TOOL],
    "pm": [*PM_TOOLS, SQL_TOOL, FINAL_TOOL],
}


def result_for_llm(res: Result, max_rows: int = MAX_ROWS) -> dict:
    out = {"columns": res.columns, "rows": res.rows[:max_rows], "case_ids": res.case_ids[:50]}
    if len(res.rows) > max_rows:
        out["note"] = f"showing {max_rows} of {len(res.rows)} rows"
    if res.note:
        out["note"] = (out.get("note", "") + " " + res.note).strip()
    return out
