"""The arithmetic behind docs/value-case.md.

Measured inputs come from the log. Scenario parameters are assumptions, passed in explicitly and
printed next to every result; none of them is a measurement.
"""

from __future__ import annotations

from .kpi import totals


def measured(con) -> dict:
    t = totals(con)
    n_price, n_qty = con.execute(
        "SELECT count(*) FILTER (WHERE activity = 'Change Price'), count(*) FILTER (WHERE activity = 'Change Quantity') FROM events"
    ).fetchone()
    pre2017 = con.execute(
        "SELECT count(*), coalesce(sum(po_value), 0) FROM case_kpis WHERE invoice_before_po AND least(vi_ts, ir_ts) < '2017-01-01'"
    ).fetchone()
    manual_release = con.execute(
        "SELECT count(*) FROM case_kpis k WHERE paid_before_gr AND EXISTS (SELECT 1 FROM events e WHERE e.case_id = k.case_id "
        "AND e.activity = 'Remove Payment Block' AND e.ts <= k.clear_ts)").fetchone()[0]
    return {**t, "change_events": {"change_price": n_price, "change_quantity": n_qty},
            "invoice_before_po_dated_before_2017": {"n_cases": pre2017[0], "po_value_eur": round(pre2017[1], 2)},
            "paid_before_gr_with_manual_block_release": manual_release}


def rework_cost(change_events: int, minutes_per_change: float, cost_per_hour_eur: float) -> float:
    return change_events * minutes_per_change / 60.0 * cost_per_hour_eur


def after_the_fact_savings(spend_eur: float, share_brought_under_po: float, price_improvement: float) -> float:
    return spend_eur * share_brought_under_po * price_improvement


def scenario_tables(m: dict) -> str:
    changes = m["change_events"]["change_price"] + m["change_events"]["change_quantity"]
    spend = m["invoice_before_po"]["po_value_eur"] - m["invoice_before_po_dated_before_2017"]["po_value_eur"]
    lines = [f"Rework: {changes:,} change events in the log (measured).", "",
             "| Minutes per change (assumed) | Cost per hour, EUR (assumed) | Handling cost, EUR (scenario) |", "|---|---|---|"]
    for minutes, rate in ((5, 40), (10, 50), (20, 60)):
        lines.append(f"| {minutes} | {rate} | {rework_cost(changes, minutes, rate):,.0f} |")
    lines += ["", f"After-the-fact purchase orders: EUR {spend:,.2f} of PO value with an invoice dated before the PO "
              "(measured, excluding invoice dates before 2017).", "",
              "| Share brought under a PO first (assumed) | Price improvement on that share (assumed) | Saving, EUR (scenario) |",
              "|---|---|---|"]
    for share, imp in ((0.25, 0.01), (0.5, 0.02), (0.5, 0.05)):
        lines.append(f"| {share:.0%} | {imp:.0%} | {after_the_fact_savings(spend, share, imp):,.0f} |")
    return "\n".join(lines)
