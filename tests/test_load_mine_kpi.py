import duckdb
import pytest

from tracewise import kpi, mine
from tracewise.load import iter_traces, load
from tracewise.mine import CaseFilter

from .conftest import CASES, xes_text


def q(db, sql):
    con = duckdb.connect(str(db), read_only=True)
    return con.execute(sql).fetchall()


def test_stream_parser_keeps_attributes_and_file_order(tmp_path):
    p = tmp_path / "log.xes"
    p.write_text(xes_text())
    traces = list(iter_traces(p))
    assert [c["case_id"] for c, _ in traces] == [c[0] for c in CASES]
    case, events = traces[2]
    assert case["item_category"] == "3-way match, invoice before GR" and case["vendor"] == "vendorID_0001"
    assert [e["activity"] for e in events] == [a for a, _, _ in CASES[2][3]]
    # +01:00 offsets are converted to UTC
    assert events[1]["ts"] == "2018-01-01 08:00:00"


def test_load_rejects_a_file_with_the_wrong_checksum(tmp_path):
    p = tmp_path / "log.xes"
    p.write_text(xes_text())
    with pytest.raises(ValueError, match="checksum mismatch"):
        load(p, tmp_path / "out")


def test_loaded_tables(fixture_db):
    assert q(fixture_db, "SELECT count(*) FROM cases") == [(len(CASES),)]
    assert q(fixture_db, "SELECT count(*) FROM events") == [(sum(len(c[3]) for c in CASES),)]
    # the tie in case 5 keeps file order through event_idx
    rows = q(fixture_db, "SELECT activity FROM events WHERE case_id = '4500000005_00010' ORDER BY ts, event_idx")
    assert [r[0] for r in rows][1:3] == ["Record Invoice Receipt", "Record Goods Receipt"]


def flags(db, case_id):
    return q(db, f"SELECT invoice_before_po, invoice_before_gr, paid_before_gr, rework FROM case_kpis WHERE case_id = '{case_id}'")[0]


def test_kpi_flags_per_case(fixture_db):
    assert flags(fixture_db, "4500000001_00010") == (False, False, False, False)
    assert flags(fixture_db, "4500000002_00010") == (False, True, False, False)
    assert flags(fixture_db, "4500000003_00010") == (True, False, False, True)
    assert flags(fixture_db, "4500000004_00010") == (False, False, True, False)
    # cleared before goods receipt, but the clearing follows a cancelled invoice: a reversal, not a payment
    assert flags(fixture_db, "4500000007_00010") == (False, False, False, False)


def test_equal_timestamps_are_not_out_of_order(fixture_db):
    # invoice and goods receipt in the same minute, invoice first in the file
    assert flags(fixture_db, "4500000005_00010") == (False, False, False, False)


def test_po_value_and_invoice_to_clear(fixture_db):
    rows = q(fixture_db, "SELECT case_id, po_value, invoice_to_clear_days FROM case_kpis ORDER BY case_id")
    d = {r[0]: r[1:] for r in rows}
    assert d["4500000003_00010"][0] == 40.0  # value at PO creation, not after the price change
    assert d["4500000001_00010"][1] == pytest.approx(10.0)
    assert d["4500000002_00010"][1] is None  # never cleared


def test_totals_and_summary(fixture_db):
    con = duckdb.connect(str(fixture_db), read_only=True)
    t = kpi.totals(con)
    assert t["invoice_before_po"]["n_cases"] == 1 and t["invoice_before_po"]["po_value_eur"] == 40.0
    assert t["invoice_before_gr"]["n_cases_in_scope"] == 3
    assert t["any_flag"]["n_cases"] == 3
    res = kpi.summary(con, CaseFilter(vendor="vendorID_0001"))
    by = {r[0]: r for r in res.rows}
    assert by["rework"][1:3] == [1, 3]
    assert "vendorID_0001" in res.sql


def test_variants_dfg_rework_throughput(fixture_db):
    con = duckdb.connect(str(fixture_db), read_only=True)
    v = mine.variants(con, CaseFilter(), top=10)
    assert sum(r[1] for r in v.rows) == len(CASES)
    dfg = mine.directly_follows(con, CaseFilter(), from_activity="Record Goods Receipt")
    pairs = {(r[0], r[1]): r[2] for r in dfg.rows}
    assert pairs[("Record Goods Receipt", "Record Goods Receipt")] == 1
    assert pairs[("Record Goods Receipt", "Record Invoice Receipt")] == 1
    rw = mine.rework(con, CaseFilter())
    assert rw.rows[0][0] == "Record Goods Receipt" and rw.rows[0][4] == "4500000004_00010"
    tp = mine.throughput(con, CaseFilter(vendor="vendorID_0001"), "Create Purchase Order Item", "Clear Invoice")
    assert tp.rows[0][0] == 2  # case 2 never cleared
    assert tp.rows[0][5] == "4500000001_00010"


def test_conformance_rules(fixture_db):
    con = duckdb.connect(str(fixture_db), read_only=True)
    res = mine.conformance(con, CaseFilter())
    by = {r[0]: r for r in res.rows}
    assert by["invoice_before_gr"][3] == ["4500000002_00010"]
    assert by["paid_before_gr"][3] == ["4500000004_00010"]
    assert by["invoice_before_po"][3] == ["4500000003_00010"]
    assert by["conforming (no rule violated)"][1] == 4
    assert "clear_before_invoice" not in by


def test_filter_literals_are_escaped():
    f = CaseFilter(vendor="x' OR '1'='1")
    assert f.sql() == "c.vendor = 'x'' OR ''1''=''1'"


def test_example_case_ids_say_how_many_are_shown(sample_db):
    con = duckdb.connect(str(sample_db), read_only=True)
    f = CaseFilter(vendor="vendorID_1851")
    v = mine.variants(con, f, top=50)
    i, n = v.columns.index("example_case_ids"), v.columns.index("n_cases")
    shown = v.columns.index("example_case_ids_shown")
    assert all(r[shown] == f"{len(r[i])} of {r[n]} case IDs shown" for r in v.rows)
    c = {r[0]: r for r in mine.conformance(con, f).rows}
    assert c["invoice_before_po"][4] == "5 of 8 case IDs shown"  # the listed IDs are a sample, and it says so


def test_exception_queue_filters_by_flag_before_the_limit(fixture_db):
    con = duckdb.connect(str(fixture_db), read_only=True)
    _, top = kpi.exception_queue(con, limit=1)
    assert top[0]["case_id"] != "4500000004_00010"  # a larger flagged case comes first overall
    _, rows = kpi.exception_queue(con, limit=1, flag="paid_before_gr")
    assert [r["case_id"] for r in rows] == ["4500000004_00010"]
