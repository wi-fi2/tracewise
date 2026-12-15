"""Process mining in plain SQL on DuckDB: variants, directly-follows graph, throughput, rework, conformance.

pm4py is not used: loading 1.6M events into its pandas structures needs several GB, and the
analyses here are short SQL. Event order within a case is (ts, event_idx): timestamp first, then the
event's position in the source file, which breaks the ties that minute-precision timestamps create.

Every function returns a `Result` carrying the exact SQL it ran, the rows, and the case IDs that
support the rows, so that an agent's answer can cite both.
"""

from __future__ import annotations

import re
from typing import Any

import duckdb
from pydantic import BaseModel, Field, field_validator

PO, GR, IR, VI, CLEAR = (
    "Create Purchase Order Item",
    "Record Goods Receipt",
    "Record Invoice Receipt",
    "Vendor creates invoice",
    "Clear Invoice",
)
CHANGE_PRICE, CHANGE_QTY, CANCEL_IR = "Change Price", "Change Quantity", "Cancel Invoice Receipt"
CAT_AFTER_GR = "3-way match, invoice after GR"
CAT_BEFORE_GR = "3-way match, invoice before GR"

# One row per case: first time of each milestone, PO item value, rework counts, derived flags.
# Comparisons are strict (<): two events with the same timestamp are never "before" each other.
CASE_KPIS_SQL = f"""
CREATE OR REPLACE VIEW case_kpis AS
WITH m AS (
    SELECT case_id,
        min(ts) FILTER (WHERE activity = '{PO}')    AS po_ts,
        min(ts) FILTER (WHERE activity = '{GR}')    AS gr_ts,
        min(ts) FILTER (WHERE activity = '{IR}')    AS ir_ts,
        min(ts) FILTER (WHERE activity = '{VI}')    AS vi_ts,
        min(ts) FILTER (WHERE activity = '{CLEAR}') AS clear_ts,
        min(ts) FILTER (WHERE activity = '{CANCEL_IR}') AS cancel_ir_ts,
        arg_min(net_worth, event_idx) FILTER (WHERE activity = '{PO}') AS po_value,
        count(*) FILTER (WHERE activity = '{CHANGE_PRICE}') AS n_change_price,
        count(*) FILTER (WHERE activity = '{CHANGE_QTY}')   AS n_change_qty,
        min(ts) AS start_ts, max(ts) AS end_ts, count(*) AS n_events
    FROM events GROUP BY case_id
)
SELECT c.case_id, c.vendor, c.company, c.item_category, c.spend_area, m.* EXCLUDE (case_id),
    coalesce(least(m.vi_ts, m.ir_ts) < m.po_ts, false) AS invoice_before_po,
    (c.item_category = '{CAT_AFTER_GR}' AND m.ir_ts IS NOT NULL AND (m.gr_ts IS NULL OR m.ir_ts < m.gr_ts)) AS invoice_before_gr,
    coalesce(c.item_category LIKE '3-way%' AND m.ir_ts < m.clear_ts AND (m.cancel_ir_ts IS NULL OR m.cancel_ir_ts > m.clear_ts)
        AND (m.gr_ts IS NULL OR m.clear_ts < m.gr_ts), false) AS paid_before_gr,
    (m.n_change_price + m.n_change_qty) > 0 AS rework,
    CASE WHEN m.clear_ts >= m.ir_ts THEN date_diff('second', m.ir_ts, m.clear_ts) / 86400.0 END AS invoice_to_clear_days,
    date_diff('second', m.start_ts, m.end_ts) / 86400.0 AS throughput_days
FROM cases c JOIN m USING (case_id)
"""

FLAGS = {
    "invoice_before_po": "An invoice (vendor invoice date or recorded invoice receipt) is earlier than the PO item's creation",
    "invoice_before_gr": f"'{CAT_AFTER_GR}' item whose invoice receipt was recorded before any goods receipt",
    "paid_before_gr": "3-way-match item whose recorded, uncancelled invoice was cleared (paid) before any goods receipt",
    "rework": "PO item whose price or quantity was changed after creation",
}

# Conformance: precedence rules of the expected 3-way-match flow, checked per case.
RULES = {
    "invoice_before_po": "no invoice before the purchase order item exists (all categories)",
    "invoice_before_gr": "invoice receipt only after goods receipt (3-way match, invoice after GR)",
    "paid_before_gr": "payment of a recorded, uncancelled invoice only after goods receipt (both 3-way-match categories)",
    "clear_before_invoice": "payment only after an invoice receipt is recorded (all but consignment)",
    "invoice_on_consignment": "no invoice receipt on consignment items (invoiced outside the PO)",
}


def create_views(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(CASE_KPIS_SQL)


class CaseFilter(BaseModel):
    """Which cases to analyse. Empty fields do not filter."""

    vendor: str | None = Field(None, description="vendor ID, e.g. vendorID_0123")
    company: str | None = Field(None, description="company code, e.g. companyID_0000")
    item_category: str | None = Field(None, description="one of: '3-way match, invoice before GR', "
                                      "'3-way match, invoice after GR', '2-way match', 'Consignment'")
    spend_area: str | None = None
    case_ids: list[str] | None = Field(None, description="restrict to these case IDs")

    @field_validator("case_ids")
    @classmethod
    def _ids(cls, v):
        if v is not None and len(v) > 500:
            raise ValueError("at most 500 case IDs")
        return v

    def sql(self, alias: str = "c") -> str:
        parts = []
        for col in ("vendor", "company", "item_category", "spend_area"):
            if (val := getattr(self, col)) is not None:
                parts.append(f"{alias}.{col} = {lit(val)}")
        if self.case_ids is not None:
            parts.append(f"{alias}.case_id IN ({', '.join(lit(i) for i in self.case_ids) or 'NULL'})")
        return " AND ".join(parts) or "TRUE"


def lit(value: Any) -> str:
    """SQL literal. Values are inlined (not bound) so that the cited query can be re-run as printed."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | float):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


class Result(BaseModel):
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    case_ids: list[str] = []
    note: str = ""


def run(con: duckdb.DuckDBPyConnection, sql: str, case_id_col: str | None = None, max_ids: int = 50) -> Result:
    cur = con.execute(sql)
    columns = [d[0] for d in cur.description]
    rows = [[_plain(v) for v in r] for r in cur.fetchall()]
    ids: list[str] = []
    if case_id_col is not None:
        i = columns.index(case_id_col)
        for r in rows:
            v = r[i]
            for cid in v if isinstance(v, list) else [v]:
                if cid is not None and cid not in ids:
                    ids.append(cid)
    return Result(sql=_tidy(sql), columns=columns, rows=rows, case_ids=ids[:max_ids])


def _plain(v: Any) -> Any:
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ")
    if isinstance(v, float):
        return round(v, 6)
    if hasattr(v, "__float__") and not isinstance(v, int | bool):  # Decimal
        return float(v)
    return v


def _tidy(sql: str) -> str:
    return re.sub(r"\n\s*\n", "\n", sql.strip())


def _scoped(f: CaseFilter) -> str:
    return f"SELECT e.* FROM events e JOIN cases c USING (case_id) WHERE {f.sql('c')}"


def variants(con, f: CaseFilter, top: int = 10) -> Result:
    sql = f"""
WITH ev AS ({_scoped(f)}),
traces AS (SELECT case_id, string_agg(activity, ' -> ' ORDER BY ts, event_idx) AS variant FROM ev GROUP BY case_id)
SELECT variant, count(*) AS n_cases, round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS pct_cases,
       list(case_id ORDER BY case_id)[1:5] AS example_case_ids,
       least(count(*), 5) || ' of ' || count(*) || ' case IDs shown' AS example_case_ids_shown
FROM traces GROUP BY variant ORDER BY n_cases DESC, variant LIMIT {int(top)}"""
    return run(con, sql, "example_case_ids")


def directly_follows(con, f: CaseFilter, from_activity: str | None = None, top: int = 20) -> Result:
    where = f"WHERE src = {lit(from_activity)}" if from_activity else ""
    sql = f"""
WITH ev AS ({_scoped(f)}),
pairs AS (
    SELECT case_id, activity AS src, lead(activity) OVER (PARTITION BY case_id ORDER BY ts, event_idx) AS dst FROM ev
)
SELECT src, dst, count(*) AS n, count(DISTINCT case_id) AS n_cases, list(DISTINCT case_id ORDER BY case_id)[1:5] AS example_case_ids,
       least(count(DISTINCT case_id), 5) || ' of ' || count(DISTINCT case_id) || ' case IDs shown' AS example_case_ids_shown
FROM pairs {where} {'AND' if where else 'WHERE'} dst IS NOT NULL
GROUP BY src, dst ORDER BY n DESC, src, dst LIMIT {int(top)}"""
    return run(con, sql, "example_case_ids")


def throughput(con, f: CaseFilter, from_activity: str | None = None, to_activity: str | None = None) -> Result:
    """Days from the first `from_activity` (default: first event) to the first `to_activity` at or after it
    (default: last event), over cases that have both."""
    start = f"min(ts) FILTER (WHERE activity = {lit(from_activity)})" if from_activity else "min(ts)"
    end = f"min(ev.ts) FILTER (WHERE ev.activity = {lit(to_activity)})" if to_activity else "max(ev.ts)"
    sql = f"""
WITH ev AS ({_scoped(f)}),
s AS (SELECT case_id, {start} AS t0 FROM ev GROUP BY case_id),
d AS (
    SELECT s.case_id, date_diff('second', s.t0, {end}) / 86400.0 AS days
    FROM s JOIN ev USING (case_id) WHERE s.t0 IS NOT NULL AND ev.ts >= s.t0 GROUP BY s.case_id, s.t0
)
SELECT count(days) AS n_cases, round(avg(days), 3) AS mean_days, round(median(days), 3) AS median_days,
       round(quantile_cont(days, 0.9), 3) AS p90_days, round(max(days), 3) AS max_days,
       arg_max(case_id, days) AS slowest_case_id, round(min(days), 3) AS min_days
FROM d WHERE days IS NOT NULL"""
    return run(con, sql, "slowest_case_id")


def rework(con, f: CaseFilter, top: int = 15) -> Result:
    """Activities that occur more than once in a case (loops), by number of cases affected."""
    sql = f"""
WITH ev AS ({_scoped(f)}),
k AS (SELECT case_id, activity, count(*) AS times FROM ev GROUP BY case_id, activity)
SELECT activity, count(*) FILTER (WHERE times > 1) AS cases_repeated, count(*) AS cases_with_activity,
       max(times) AS max_times_in_one_case, arg_max(case_id, times) AS case_with_most,
       list(case_id ORDER BY times DESC, case_id) FILTER (WHERE times > 1)[1:5] AS example_case_ids,
       least(count(*) FILTER (WHERE times > 1), 5) || ' of ' || count(*) FILTER (WHERE times > 1) || ' case IDs shown'
           AS example_case_ids_shown
FROM k GROUP BY activity HAVING count(*) FILTER (WHERE times > 1) > 0
ORDER BY cases_repeated DESC, activity LIMIT {int(top)}"""
    return run(con, sql, "example_case_ids")


def conformance(con, f: CaseFilter) -> Result:
    """Cases violating each precedence rule of the expected flow (see RULES)."""
    sql = f"""
WITH k AS (SELECT k.* FROM case_kpis k JOIN cases c USING (case_id) WHERE {f.sql('c')}),
v AS (
    SELECT case_id, unnest([
        CASE WHEN invoice_before_po THEN 'invoice_before_po' END,
        CASE WHEN invoice_before_gr THEN 'invoice_before_gr' END,
        CASE WHEN paid_before_gr THEN 'paid_before_gr' END,
        CASE WHEN item_category <> 'Consignment' AND clear_ts IS NOT NULL AND (ir_ts IS NULL OR clear_ts < ir_ts)
             THEN 'clear_before_invoice' END,
        CASE WHEN item_category = 'Consignment' AND ir_ts IS NOT NULL THEN 'invoice_on_consignment' END
    ]) AS rule FROM k
)
SELECT rule, count(*) AS n_cases, round(100.0 * count(*) / (SELECT count(*) FROM k), 3) AS pct_of_cases,
       list(case_id ORDER BY case_id)[1:5] AS example_case_ids,
       least(count(*), 5) || ' of ' || count(*) || ' case IDs shown' AS example_case_ids_shown
FROM v WHERE rule IS NOT NULL GROUP BY rule
UNION ALL
SELECT 'conforming (no rule violated)', count(*), round(100.0 * count(*) / greatest((SELECT count(*) FROM k), 1), 3),
       list(case_id ORDER BY case_id)[1:5], least(count(*), 5) || ' of ' || count(*) || ' case IDs shown'
FROM k WHERE case_id NOT IN (SELECT case_id FROM v WHERE rule IS NOT NULL)
ORDER BY n_cases DESC"""
    return run(con, sql, "example_case_ids")


def case_events(con, case_id: str, limit: int = 200) -> Result:
    sql = f"""
SELECT e.case_id, e.event_idx, e.activity, e.ts, e.resource, e.net_worth
FROM events e WHERE e.case_id = {lit(case_id)} ORDER BY e.ts, e.event_idx LIMIT {int(limit)}"""
    return run(con, sql, "case_id")
