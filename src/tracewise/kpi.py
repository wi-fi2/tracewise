"""P2P KPIs computed by code from the `case_kpis` view (definitions in mine.CASE_KPIS_SQL and mine.FLAGS).

Tie handling: milestones are compared with a strict `<`. An invoice and a goods receipt with the same
timestamp (the log has minute precision) are not counted as out of order.

Value: a case's value is the cumulative net worth (EUR) on its first 'Create Purchase Order Item'
event, i.e. the PO item value at creation. "Value in flagged cases" is the value flowing through
non-compliant cases. It is not money lost.
"""

from __future__ import annotations

from .mine import FLAGS, CaseFilter, Result, lit, run


def summary(con, f: CaseFilter) -> Result:
    """Count and PO value of cases per flag, plus invoice-to-clear statistics."""
    parts = []
    for flag in FLAGS:
        parts.append(
            f"SELECT '{flag}' AS kpi, count(*) FILTER (WHERE {flag}) AS n_cases, count(*) AS n_in_scope, "
            f"round(sum(po_value) FILTER (WHERE {flag}), 2) AS po_value_eur, "
            f"list(case_id ORDER BY po_value DESC, case_id) FILTER (WHERE {flag})[1:5] AS example_case_ids FROM k"
        )
    sql = f"""
WITH k AS (SELECT k.* FROM case_kpis k JOIN cases c USING (case_id) WHERE {f.sql('c')})
{' UNION ALL '.join(parts)}
UNION ALL
SELECT 'invoice_to_clear_days (median)', count(invoice_to_clear_days), count(*), round(median(invoice_to_clear_days), 3),
       list(case_id ORDER BY invoice_to_clear_days DESC, case_id) FILTER (WHERE invoice_to_clear_days IS NOT NULL)[1:5]
FROM k"""
    res = run(con, sql, "example_case_ids")
    res.note = "For the median row, po_value_eur holds the median in days. Scope column counts all cases in the filter."
    return res


def flagged_cases(con, f: CaseFilter, flag: str, limit: int = 50, order: str = "value") -> Result:
    """Cases with `flag` set, largest PO value first (or longest invoice-to-clear for order='days')."""
    if flag not in FLAGS:
        raise ValueError(f"unknown flag {flag!r}; one of {sorted(FLAGS)}")
    order_sql = "po_value DESC NULLS LAST" if order == "value" else "invoice_to_clear_days DESC NULLS LAST"
    sql = f"""
SELECT k.case_id, k.vendor, k.item_category, k.po_value, k.po_ts, k.gr_ts, k.ir_ts, k.vi_ts, k.clear_ts,
       k.n_change_price, k.n_change_qty, round(k.invoice_to_clear_days, 3) AS invoice_to_clear_days
FROM case_kpis k JOIN cases c USING (case_id)
WHERE {f.sql('c')} AND k.{flag}
ORDER BY {order_sql}, k.case_id LIMIT {int(limit)}"""
    return run(con, sql, "case_id", max_ids=limit)


def case_kpis(con, case_id: str) -> Result:
    sql = f"SELECT * FROM case_kpis WHERE case_id = {lit(case_id)}"
    return run(con, sql, "case_id")


def exception_queue(con, limit: int = 500, flag: str | None = None):
    """Flagged cases with their flags, largest value first: every flag, or only `flag`. The flag filter is
    applied in SQL before the limit, so a flag with small-value cases is not crowded out by the others.
    Returns (sql, list of dicts)."""
    flags = list(FLAGS)
    if flag is not None and flag not in FLAGS:
        raise ValueError(f"unknown flag {flag!r}; one of {sorted(FLAGS)}")
    where = flag if flag is not None else " OR ".join(flags)
    sql = f"""
SELECT case_id, vendor, item_category, po_value,
       [f FOR f IN [{', '.join(f"CASE WHEN {x} THEN '{x}' END" for x in flags)}] IF f IS NOT NULL] AS flags,
       round(invoice_to_clear_days, 2) AS invoice_to_clear_days
FROM case_kpis WHERE {where}
ORDER BY po_value DESC NULLS LAST, case_id LIMIT {int(limit)}"""
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return sql, [dict(zip(cols, r)) for r in cur.fetchall()]


def totals(con) -> dict:
    """Log-wide count and value per flag, and the overlap (cases with any flag)."""
    out = {}
    for flag in FLAGS:
        n, scope, value = con.execute(
            f"SELECT count(*) FILTER (WHERE {flag}), count(*), sum(po_value) FILTER (WHERE {flag}) FROM case_kpis"
        ).fetchone()
        out[flag] = {"n_cases": n, "n_cases_total": scope, "po_value_eur": round(value or 0.0, 2)}
    n, value = con.execute(f"SELECT count(*), sum(po_value) FROM case_kpis WHERE {' OR '.join(FLAGS)}").fetchone()
    out["any_flag"] = {"n_cases": n, "po_value_eur": round(value or 0.0, 2)}
    n_all, v_all = con.execute("SELECT count(*), round(sum(po_value), 2) FROM case_kpis").fetchone()
    out["all_cases"] = {"n_cases": n_all, "po_value_eur": v_all}
    scope = {
        "invoice_before_gr": "item_category = '3-way match, invoice after GR'",
        "paid_before_gr": "item_category LIKE '3-way%'",
    }
    for flag, cond in scope.items():
        out[flag]["n_cases_in_scope"] = con.execute(f"SELECT count(*) FROM case_kpis WHERE {cond}").fetchone()[0]
    med = con.execute("SELECT count(invoice_to_clear_days), median(invoice_to_clear_days), quantile_cont(invoice_to_clear_days, 0.9) "
                      "FROM case_kpis").fetchone()
    out["invoice_to_clear_days"] = {"n_cases": med[0], "median": round(med[1], 3), "p90": round(med[2], 3)}
    return out


def audit_sample(con, flag: str, n: int = 10, seed: int = 7) -> list[dict]:
    """A reproducible random sample of flagged cases with their full event history, for reading by hand."""
    ids = [r[0] for r in con.execute(
        f"SELECT case_id FROM case_kpis WHERE {flag} ORDER BY md5(case_id || '{seed}'), case_id LIMIT {int(n)}").fetchall()]
    out = []
    for cid in ids:
        events = con.execute(
            "SELECT event_idx, activity, ts, net_worth FROM events WHERE case_id = ? ORDER BY ts, event_idx", [cid]).fetchall()
        cat = con.execute("SELECT item_category FROM cases WHERE case_id = ?", [cid]).fetchone()[0]
        out.append({"case_id": cid, "item_category": cat,
                    "events": [{"idx": e[0], "activity": e[1], "ts": str(e[2]), "net_worth": e[3]} for e in events]})
    return out
