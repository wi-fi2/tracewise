"""Templated evaluation questions with answers computed by code.

Gold answers are computed in plain Python from each scope's raw event rows, not with the SQL in
mine.py / kpi.py that the agent's tools run. The two implementations are compared in the tests, so
a bug in the tools cannot silently become the gold standard.

Templates are split into "dev" (used while writing prompts and tools) and "test" (held out: never
run against any arm until the final evaluation). Every question states its definitions, so all
three arms can compute the same thing.
"""

from __future__ import annotations

import hashlib
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from .mine import CANCEL_IR, CAT_AFTER_GR, CAT_BEFORE_GR, CHANGE_PRICE, CHANGE_QTY, CLEAR, GR, IR, PO, VI

ORDER = "(order events within a case by timestamp, then by event_idx)"


@dataclass
class Ev:
    case_id: str
    idx: int
    activity: str
    ts: datetime
    net_worth: float | None
    item_category: str


Traces = dict[str, list[Ev]]


@dataclass
class Gold:
    answer: str
    kind: str  # int | float | case | activity
    accept: list[str] = field(default_factory=list)  # for kind=case: every acceptable case ID (ties)
    support: list[str] = field(default_factory=list)  # case IDs that may be cited
    tolerance: float = 0.0


@dataclass
class Template:
    id: str
    split: str
    text: str
    gold: Callable[[Traces, dict], Gold | None]
    params: Callable[[Traces, str], list[dict]] = lambda traces, vendor: [{}]
    scope: str = "vendor"  # vendor | case


def _first(evs: list[Ev], activity: str) -> datetime | None:
    return next((e.ts for e in evs if e.activity == activity), None)


def _days(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 86400.0


# ---- gold functions -------------------------------------------------------------------------------

def g_case_cycle(traces: Traces, p: dict) -> Gold | None:
    evs = traces[p["case_id"]]
    po, clear = _first(evs, PO), _first(evs, CLEAR)
    if po is None or clear is None:
        return None
    return Gold(f"{_days(po, clear):.2f}", "float", support=[p["case_id"]], tolerance=0.011)


def _rework_cases(traces: Traces) -> list[str]:
    return sorted(c for c, evs in traces.items() if any(e.activity in (CHANGE_PRICE, CHANGE_QTY) for e in evs))


def g_count_rework(traces: Traces, p: dict) -> Gold | None:
    ids = _rework_cases(traces)
    return Gold(str(len(ids)), "int", support=ids) if ids else None


def g_top_successor(traces: Traces, p: dict) -> Gold | None:
    pairs: Counter = Counter()
    cases = defaultdict(set)
    for c, evs in traces.items():
        for a, b in zip(evs, evs[1:]):
            if a.activity == p["activity"]:
                pairs[b.activity] += 1
                cases[b.activity].add(c)
    top = pairs.most_common(2)
    if not top or (len(top) == 2 and top[0][1] == top[1][1]):
        return None  # ties make the question ambiguous
    return Gold(top[0][0], "activity", support=sorted(cases[top[0][0]]))


def g_count_gr_month(traces: Traces, p: dict) -> Gold | None:
    hits = [(c, e) for c, evs in traces.items() for e in evs if e.activity == GR and e.ts.strftime("%Y-%m") == p["month"]]
    return Gold(str(len(hits)), "int", support=sorted({c for c, _ in hits})) if hits else None


def _invoice_before_po(evs: list[Ev]) -> bool:
    po = _first(evs, PO)
    inv = [t for t in (_first(evs, VI), _first(evs, IR)) if t is not None]
    return po is not None and bool(inv) and min(inv) < po


def g_ibp_count(traces: Traces, p: dict) -> Gold | None:
    ids = sorted(c for c, evs in traces.items() if _invoice_before_po(evs))
    return Gold(str(len(ids)), "int", support=ids) if ids else None


def _po_value(evs: list[Ev]) -> float:
    return next((e.net_worth or 0.0) for e in evs if e.activity == PO)


def g_ibp_value(traces: Traces, p: dict) -> Gold | None:
    ids = sorted(c for c, evs in traces.items() if _invoice_before_po(evs))
    if not ids:
        return None
    total = sum(_po_value(traces[c]) for c in ids)
    return Gold(f"{total:.2f}", "float", support=ids, tolerance=max(0.011, abs(total) * 0.001))


def g_median_itc(traces: Traces, p: dict) -> Gold | None:
    days = {}
    for c, evs in traces.items():
        ir, clear = _first(evs, IR), _first(evs, CLEAR)
        if ir is not None and clear is not None and clear >= ir:
            days[c] = _days(ir, clear)
    if len(days) < 3:
        return None
    return Gold(f"{statistics.median(days.values()):.2f}", "float", support=sorted(days), tolerance=0.011)


def _argmax_cases(scores: dict[str, float]) -> list[str]:
    best = max(scores.values())
    return sorted(c for c, s in scores.items() if s == best)


def g_most_price_changes(traces: Traces, p: dict) -> Gold | None:
    n = {c: sum(e.activity == CHANGE_PRICE for e in evs) for c, evs in traces.items()}
    if max(n.values()) == 0:
        return None
    best = _argmax_cases(n)
    return Gold(best[0], "case", accept=best, support=best)


def g_longest_throughput(traces: Traces, p: dict) -> Gold | None:
    d = {c: _days(evs[0].ts, evs[-1].ts) for c, evs in traces.items()}
    best = _argmax_cases(d)
    return Gold(best[0], "case", accept=best, support=best)


def g_top_variant_count(traces: Traces, p: dict) -> Gold | None:
    var = {c: tuple(e.activity for e in evs) for c, evs in traces.items()}
    counts = Counter(var.values()).most_common(2)
    if len(counts) == 2 and counts[0][1] == counts[1][1]:
        return None
    top = counts[0][0]
    return Gold(str(counts[0][1]), "int", support=sorted(c for c, v in var.items() if v == top))


def g_repeated_gr(traces: Traces, p: dict) -> Gold | None:
    ids = sorted(c for c, evs in traces.items() if sum(e.activity == GR for e in evs) > 1)
    return Gold(str(len(ids)), "int", support=ids) if ids else None


def g_paid_before_gr(traces: Traces, p: dict) -> Gold | None:
    """Paid before goods received: a recorded invoice cleared before any goods receipt, with no invoice cancellation
    at or before the clearing (which would make the clearing a reversal, not a payment)."""
    ids = []
    for c, evs in traces.items():
        if evs[0].item_category not in (CAT_AFTER_GR, CAT_BEFORE_GR):
            continue
        clear, gr, ir, cancel = _first(evs, CLEAR), _first(evs, GR), _first(evs, IR), _first(evs, CANCEL_IR)
        if clear is None or ir is None or not ir < clear or (cancel is not None and cancel <= clear):
            continue
        if gr is None or clear < gr:
            ids.append(c)
    return Gold(str(len(ids)), "int", support=sorted(ids)) if ids else None


# ---- parameters -----------------------------------------------------------------------------------

def p_case(traces: Traces, vendor: str) -> list[dict]:
    ok = sorted(c for c, evs in traces.items() if _first(evs, PO) and _first(evs, CLEAR))
    return [{"case_id": _pick(ok, vendor)}] if ok else []


def p_successor(traces: Traces, vendor: str) -> list[dict]:
    acts = [a for a in (PO, GR, IR, VI) if any(e.activity == a for evs in traces.values() for e in evs)]
    return [{"activity": _pick(acts, vendor)}] if acts else []


def p_month(traces: Traces, vendor: str) -> list[dict]:
    months = sorted({e.ts.strftime("%Y-%m") for evs in traces.values() for e in evs if e.activity == GR})
    return [{"month": _pick(months, vendor)}] if months else []


def _pick(options: list, salt: str):
    return options[int(hashlib.md5(salt.encode()).hexdigest(), 16) % len(options)]


TEMPLATES = [
    # dev: used while writing prompts and tools
    Template("case_cycle", "dev", "For case {case_id}, how many days passed between its first 'Create Purchase Order Item' event "
             "and its first 'Clear Invoice' event? Answer in days with two decimals.", g_case_cycle, p_case, scope="case"),
    Template("count_rework", "dev", "For vendor {vendor}, how many cases (purchase order items) have at least one 'Change Price' or "
             "'Change Quantity' event?", g_count_rework),
    Template("top_successor", "dev", "For vendor {vendor}, which activity most often directly follows '{activity}' within a case "
             f"{ORDER}? Give the activity name.", g_top_successor, p_successor),
    Template("count_gr_month", "dev", "For vendor {vendor}, how many 'Record Goods Receipt' events have a timestamp in {month} "
             "(year-month)?", g_count_gr_month, p_month),
    # test: held out
    Template("invoice_before_po_count", "test", "For vendor {vendor}, how many cases have an invoice event ('Vendor creates invoice' "
             "or 'Record Invoice Receipt') with a timestamp strictly earlier than the case's first 'Create Purchase Order Item' "
             "event?", g_ibp_count),
    Template("invoice_before_po_value", "test", "For vendor {vendor}, consider the cases that have an invoice event ('Vendor creates "
             "invoice' or 'Record Invoice Receipt') with a timestamp strictly earlier than the case's first 'Create Purchase Order "
             "Item' event. What is their total PO value in EUR, taking each case's net worth on its first 'Create Purchase Order "
             "Item' event? Answer with two decimals.", g_ibp_value),
    Template("median_invoice_to_clear", "test", "For vendor {vendor}, what is the median number of days from a case's first 'Record "
             "Invoice Receipt' event to its first 'Clear Invoice' event, over cases that have both and whose first 'Clear Invoice' "
             "is not earlier than the first 'Record Invoice Receipt'? Answer in days with two decimals.", g_median_itc),
    Template("most_price_changes", "test", "For vendor {vendor}, which case has the most 'Change Price' events? Give the case ID.",
             g_most_price_changes),
    Template("longest_throughput", "test", "For vendor {vendor}, which case has the longest throughput time, measured from its first "
             "to its last event? Give the case ID.", g_longest_throughput),
    Template("top_variant_count", "test", "For vendor {vendor}, how many cases follow the most frequent variant, where a variant is "
             f"a case's full sequence of activities {ORDER}?", g_top_variant_count),
    Template("repeated_goods_receipt", "test", "For vendor {vendor}, how many cases have more than one 'Record Goods Receipt' event?",
             g_repeated_gr),
    Template("paid_before_gr", "test", "For vendor {vendor}, how many cases with item category '3-way match, invoice before GR' or "
             "'3-way match, invoice after GR' were paid before goods were received? Count a case when its first 'Clear Invoice' event "
             "is strictly earlier than its first 'Record Goods Receipt' event (or it has no 'Record Goods Receipt'), its first "
             "'Record Invoice Receipt' is strictly earlier than that first 'Clear Invoice', and it has no 'Cancel Invoice Receipt' "
             "event at or before that first 'Clear Invoice'.", g_paid_before_gr),
]
TEMPLATE_BY_ID = {t.id: t for t in TEMPLATES}


# ---- building the question set ----------------------------------------------------------------------

def scope_events(con, vendor: str | None = None, case_id: str | None = None) -> Traces:
    where, arg = ("c.case_id = ?", case_id) if case_id else ("c.vendor = ?", vendor)
    rows = con.execute(
        f"SELECT e.case_id, e.event_idx, e.activity, e.ts, e.net_worth, c.item_category FROM events e "
        f"JOIN cases c USING (case_id) WHERE {where} ORDER BY e.case_id, e.ts, e.event_idx", [arg]).fetchall()
    traces: Traces = defaultdict(list)
    for r in rows:
        traces[r[0]].append(Ev(*r))
    return dict(traces)


def eligible_vendors(con, min_cases: int = 8, max_cases: int = 60, max_events: int = 700) -> list[str]:
    """Vendors small enough that their whole event history fits in the flat-CSV prompt."""
    rows = con.execute(
        "SELECT c.vendor FROM cases c JOIN (SELECT case_id, count(*) n FROM events GROUP BY 1) e USING (case_id) "
        "GROUP BY c.vendor HAVING count(*) BETWEEN ? AND ? AND sum(e.n) <= ? ORDER BY c.vendor",
        [min_cases, max_cases, max_events]).fetchall()
    return [r[0] for r in rows]


def build_questions(con, per_template: dict[str, int] | None = None, seed: str = "tracewise-v1") -> list[dict]:
    per_template = per_template or {t.id: (3 if t.split == "dev" else 6) for t in TEMPLATES}
    vendors = eligible_vendors(con)
    out = []
    for t in TEMPLATES:
        order = sorted(vendors, key=lambda v: hashlib.md5(f"{seed}|{t.id}|{v}".encode()).hexdigest())
        used = 0
        for vendor in order:
            if used >= per_template.get(t.id, 0):
                break
            traces = scope_events(con, vendor=vendor)
            for params in t.params(traces, vendor):
                scope_traces = scope_events(con, case_id=params["case_id"]) if t.scope == "case" else traces
                gold = t.gold(scope_traces, params)
                if gold is None:
                    continue
                q = t.text.format(vendor=vendor, **params)
                out.append({
                    "id": f"{t.id}-{used + 1:02d}", "template": t.id, "split": t.split, "question": q,
                    "scope": {"case_id": params["case_id"]} if t.scope == "case" else {"vendor": vendor},
                    "params": params, "gold": gold.__dict__, "n_scope_events": sum(len(v) for v in scope_traces.values()),
                })
                used += 1
    return out
