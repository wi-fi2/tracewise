"""Write results/audit.json: the hand-audit samples (case IDs, per-case verdicts) and the log-wide
counts that docs/audit.md and docs/value-case.md state.

    python scripts/audit_record.py          # needs the full log in data/full

Samples are `tracewise audit <flag> -n N --seed 7` (cases ordered by md5(case_id || '7')). The
verdicts were made by reading each case's full history; each one is restated here as the explicit
rule that reproduces it, and the script checks the rule on the data, so the file cannot drift from
the log.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

SEED = "7"
# The first paid_before_gr definition, replaced after the audit (docs/audit.md).
CLEAR_BEFORE_GR = "item_category LIKE '3-way%' AND clear_ts IS NOT NULL AND (gr_ts IS NULL OR clear_ts < gr_ts)"


def sample(con, where: str, n: int) -> list[str]:
    return [r[0] for r in con.execute(
        f"SELECT case_id FROM case_kpis WHERE {where} ORDER BY md5(case_id || '{SEED}'), case_id LIMIT {n}").fetchall()]


def first(con, cid: str, activity: str):
    return con.execute("SELECT min(ts) FROM events WHERE case_id = ? AND activity = ?", [cid, activity]).fetchone()[0]


def verdict_invoice_before_po(con, cid):
    vi, po = con.execute("SELECT vi_ts, po_ts FROM case_kpis WHERE case_id = ?", [cid]).fetchone()
    days = (po.date() - vi.date()).days
    ok = vi < po
    note = "vendor invoice dated before the PO item" + ("; invoice date over 6 months earlier, likely a wrong or reused date"
                                                        if days > 183 else "")
    return {"genuine": ok, "invoice_date": str(vi.date()), "po_created": str(po), "days_before": days, "verdict": note}


def verdict_clear_before_gr(con, cid):
    clear = first(con, cid, "Clear Invoice")
    ir = con.execute("SELECT min(ts) FROM events WHERE case_id = ? AND activity = 'Record Invoice Receipt' AND ts < ?",
                     [cid, clear]).fetchone()[0]
    cancel = con.execute("SELECT min(ts) FROM events WHERE case_id = ? AND activity = 'Cancel Invoice Receipt' AND ts <= ?",
                         [cid, clear]).fetchone()[0]
    if ir is None:
        return {"genuine": False, "verdict": "no invoice receipt before the clearing: it settles a reversal "
                "(cancelled goods receipt, debit memo, cancelled invoice receipt)"}
    if cancel is not None:
        return {"genuine": False, "verdict": "invoice receipt cancelled and the cancellation cleared; the real goods receipt, "
                "invoice and payment follow in order"}
    return {"genuine": True, "verdict": "invoice recorded, payment block removed, invoice cleared before any goods receipt"}


def verdict_paid_before_gr(con, cid):
    clear, gr = first(con, cid, "Clear Invoice"), first(con, cid, "Record Goods Receipt")
    ir, release = first(con, cid, "Record Invoice Receipt"), first(con, cid, "Remove Payment Block")
    cancel_after = con.execute("SELECT count(*) FROM events WHERE case_id = ? AND activity = 'Cancel Invoice Receipt' AND ts > ?",
                               [cid, clear]).fetchone()[0]
    ok = ir < clear and release is not None and release <= clear and (gr is None or gr > clear)
    v = "invoice recorded, payment block removed by hand, cleared, goods received " + ("later" if gr else "never")
    if cancel_after:
        v += "; the invoice was cancelled after the payment"
    return {"genuine": ok, "verdict": v}


def verdict_rework(con, cid):
    n_price, n_qty = con.execute("SELECT n_change_price, n_change_qty FROM case_kpis WHERE case_id = ?", [cid]).fetchone()
    return {"genuine": n_price + n_qty > 0, "change_price": n_price, "change_quantity": n_qty,
            "verdict": "a price or quantity change event exists"}


def one(con, sql: str):
    return con.execute(sql).fetchone()


def log_wide(con) -> dict:
    con.execute("SET TimeZone = 'UTC'")
    vi = one(con, "SELECT count(*), count(*) FILTER (WHERE strftime(ts, '%H:%M') IN ('21:59', '22:59')) FROM events "
                  "WHERE activity = 'Vendor creates invoice'")
    local = "CAST(timezone('Europe/Amsterdam', CAST({} AS TIMESTAMPTZ)) AS DATE)"
    years = con.execute("SELECT year(least(vi_ts, ir_ts)) AS y, count(*) FROM case_kpis WHERE invoice_before_po "
                        "AND least(vi_ts, ir_ts) < '2017-01-01' GROUP BY y ORDER BY y").fetchall()
    by_vendor = "SELECT vendor, count(*) AS n FROM case_kpis WHERE {} GROUP BY vendor ORDER BY n DESC, vendor LIMIT 1"
    top_vendor = one(con, by_vendor.format("invoice_before_po"))
    pbg_vendor = one(con, by_vendor.format("paid_before_gr"))
    return {
        "events": one(con, "SELECT count(*) FROM events")[0],
        "cases": one(con, "SELECT count(*) FROM cases")[0],
        "invoice_before_po": {
            "n_cases": one(con, "SELECT count(*) FROM case_kpis WHERE invoice_before_po")[0],
            "flagged_by_recorded_invoice_receipt": one(con, "SELECT count(*) FROM case_kpis WHERE ir_ts < po_ts")[0],
            "vendor_creates_invoice_events": vi[0],
            "vendor_creates_invoice_at_2159_or_2259_utc": vi[1],
            "flagged_by_local_calendar_date": one(con, f"SELECT count(*) FROM case_kpis WHERE "
                                                       f"{local.format('least(vi_ts, ir_ts)')} < {local.format('po_ts')}")[0],
            "n_vendors": one(con, "SELECT count(DISTINCT vendor) FROM case_kpis WHERE invoice_before_po")[0],
            "largest_vendor": {"vendor": top_vendor[0], "n_cases": top_vendor[1]},
            "invoice_dated_before_2017": {
                "n_cases": sum(n for _, n in years), "by_year": {str(y): n for y, n in years},
                "po_value_eur": one(con, "SELECT round(sum(po_value), 2) FROM case_kpis WHERE invoice_before_po "
                                         "AND least(vi_ts, ir_ts) < '2017-01-01'")[0]},
            "po_value_eur": one(con, "SELECT round(sum(po_value), 2) FROM case_kpis WHERE invoice_before_po")[0],
            "top5_po_value_eur": one(con, "SELECT round(sum(v), 2) FROM (SELECT po_value AS v FROM case_kpis WHERE invoice_before_po "
                                          "ORDER BY po_value DESC LIMIT 5)")[0],
        },
        "invoice_before_gr": {
            "n_cases": one(con, "SELECT count(*) FROM case_kpis WHERE invoice_before_gr")[0],
            "n_in_scope": one(con, "SELECT count(*) FROM case_kpis WHERE item_category = '3-way match, invoice after GR'")[0],
            "in_scope_with_invoice_receipt": one(con, "SELECT count(*) FROM case_kpis WHERE item_category = "
                                                      "'3-way match, invoice after GR' AND ir_ts IS NOT NULL")[0],
            "invoice_receipt_at_or_before_goods_receipt": one(con, "SELECT count(*) FROM case_kpis WHERE item_category = "
                                                                   "'3-way match, invoice after GR' AND ir_ts <= gr_ts")[0],
        },
        "clear_before_gr_first_definition": {
            "n_cases": one(con, f"SELECT count(*) FROM case_kpis WHERE {CLEAR_BEFORE_GR}")[0],
            "without_invoice_receipt": one(con, f"SELECT count(*) FROM case_kpis WHERE {CLEAR_BEFORE_GR} AND ir_ts IS NULL")[0],
            "with_cancel_invoice_receipt_at_or_before_clearing": one(
                con, f"SELECT count(*) FROM case_kpis WHERE {CLEAR_BEFORE_GR} AND cancel_ir_ts <= clear_ts")[0],
        },
        "paid_before_gr": {
            "n_cases": one(con, "SELECT count(*) FROM case_kpis WHERE paid_before_gr")[0],
            "po_value_eur": one(con, "SELECT round(sum(po_value), 2) FROM case_kpis WHERE paid_before_gr")[0],
            "item_categories": dict(con.execute("SELECT item_category, count(*) FROM case_kpis WHERE paid_before_gr "
                                                "GROUP BY item_category").fetchall()),
            "largest_vendor": {"vendor": pbg_vendor[0], "n_cases": pbg_vendor[1]},
            "with_manual_block_release_before_clearing": one(
                con, "SELECT count(*) FROM case_kpis k WHERE paid_before_gr AND EXISTS (SELECT 1 FROM events e WHERE "
                     "e.case_id = k.case_id AND e.activity = 'Remove Payment Block' AND e.ts <= k.clear_ts)")[0],
        },
        "scope": {  # stated in docs/value-case.md
            "po_items_created_in_2018": one(con, "SELECT count(*) FROM case_kpis WHERE year(po_ts) = 2018")[0],
            "po_items_created_in_2019": one(con, "SELECT count(*) FROM case_kpis WHERE po_ts >= '2019-01-01'")[0],
            "change_payment_term_events": one(con, "SELECT count(*) FROM events WHERE activity = 'Change payment term'")[0],
        },
        "rework": {
            "n_cases": one(con, "SELECT count(*) FROM case_kpis WHERE rework")[0],
            "with_change_price": one(con, "SELECT count(*) FROM case_kpis WHERE n_change_price > 0")[0],
            "with_change_quantity": one(con, "SELECT count(*) FROM case_kpis WHERE n_change_qty > 0")[0],
        },
    }


def main(db: str = "data/full/tracewise.duckdb") -> None:
    con = duckdb.connect(db, read_only=True)
    samples = {}
    for name, where, n, fn in (("invoice_before_po", "invoice_before_po", 10, verdict_invoice_before_po),
                               ("clear_before_gr (first definition)", CLEAR_BEFORE_GR, 10, verdict_clear_before_gr),
                               ("paid_before_gr", "paid_before_gr", 10, verdict_paid_before_gr),
                               ("rework", "rework", 6, verdict_rework)):
        cases = [{"case_id": cid, **fn(con, cid)} for cid in sample(con, where, n)]
        samples[name] = {"n_read": len(cases), "n_genuine": sum(c["genuine"] for c in cases), "cases": cases}
    out = {"seed": SEED, "sample_order": f"md5(case_id || '{SEED}')", "samples": samples, "log_wide": log_wide(con)}
    Path("results/audit.json").write_text(json.dumps(out, indent=1, default=str) + "\n")
    print(json.dumps({k: (v["n_genuine"], v["n_read"]) for k, v in samples.items()}))
    print(json.dumps(out["log_wide"], indent=1, default=str))


if __name__ == "__main__":
    main()
