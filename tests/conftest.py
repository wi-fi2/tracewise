from pathlib import Path

import pytest

from tracewise.load import build_db, load

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample"

# (case_id, item_category, vendor, [(activity, timestamp, net_worth)]) in file order.
CASES = [
    # conforming 3-way match after GR
    ("4500000001_00010", "3-way match, invoice after GR", "vendorID_0001", [
        ("Create Purchase Order Item", "2018-01-01T10:00:00.000+01:00", 100.0),
        ("Record Goods Receipt", "2018-01-05T10:00:00.000+01:00", 100.0),
        ("Record Invoice Receipt", "2018-01-06T10:00:00.000+01:00", 100.0),
        ("Clear Invoice", "2018-01-16T10:00:00.000+01:00", 100.0),
    ]),
    # invoice receipt recorded before goods receipt
    ("4500000002_00010", "3-way match, invoice after GR", "vendorID_0001", [
        ("Create Purchase Order Item", "2018-02-01T10:00:00.000+01:00", 250.0),
        ("Record Invoice Receipt", "2018-02-02T10:00:00.000+01:00", 250.0),
        ("Record Goods Receipt", "2018-02-03T10:00:00.000+01:00", 250.0),
    ]),
    # vendor invoice dated before the PO, a price change, and an invoice receipt tied with the goods receipt
    ("4500000003_00010", "3-way match, invoice before GR", "vendorID_0001", [
        ("Vendor creates invoice", "2017-12-27T09:00:00.000+01:00", 40.0),
        ("Create Purchase Order Item", "2018-01-01T09:00:00.000+01:00", 40.0),
        ("Change Price", "2018-01-02T09:00:00.000+01:00", 45.0),
        ("Record Invoice Receipt", "2018-01-03T09:00:00.000+01:00", 45.0),
        ("Record Goods Receipt", "2018-01-03T09:00:00.000+01:00", 45.0),
        ("Clear Invoice", "2018-01-10T09:00:00.000+01:00", 45.0),
    ]),
    # paid before the goods arrived
    ("4500000004_00010", "3-way match, invoice before GR", "vendorID_0002", [
        ("Create Purchase Order Item", "2018-03-01T09:00:00.000+01:00", 70.0),
        ("Record Invoice Receipt", "2018-03-02T09:00:00.000+01:00", 70.0),
        ("Clear Invoice", "2018-03-04T09:00:00.000+01:00", 70.0),
        ("Record Goods Receipt", "2018-03-09T09:00:00.000+01:00", 70.0),
        ("Record Goods Receipt", "2018-03-10T09:00:00.000+01:00", 70.0),
    ]),
    # invoice and goods receipt at the same minute, invoice first in the file: a tie, not a violation
    ("4500000005_00010", "3-way match, invoice after GR", "vendorID_0002", [
        ("Create Purchase Order Item", "2018-04-01T09:00:00.000+01:00", 10.0),
        ("Record Invoice Receipt", "2018-04-02T09:00:00.000+01:00", 10.0),
        ("Record Goods Receipt", "2018-04-02T09:00:00.000+01:00", 10.0),
        ("Clear Invoice", "2018-04-03T09:00:00.000+01:00", 10.0),
    ]),
    # an invoice receipt cancelled, then cleared before the goods arrived: a reversal, not a payment
    ("4500000007_00010", "3-way match, invoice before GR", "vendorID_0002", [
        ("Create Purchase Order Item", "2018-06-01T09:00:00.000+01:00", 20.0),
        ("Record Invoice Receipt", "2018-06-02T09:00:00.000+01:00", 20.0),
        ("Cancel Invoice Receipt", "2018-06-03T09:00:00.000+01:00", 20.0),
        ("Clear Invoice", "2018-06-03T09:00:00.000+01:00", 20.0),
        ("Record Goods Receipt", "2018-06-20T09:00:00.000+01:00", 20.0),
    ]),
    ("4500000006_00010", "Consignment", "vendorID_0002", [
        ("Create Purchase Order Item", "2018-05-01T09:00:00.000+01:00", 5.0),
        ("Record Goods Receipt", "2018-05-02T09:00:00.000+01:00", 5.0),
    ]),
]


def xes_text(cases=CASES) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?><log xes.version="1849.2016">',
           '<global scope="trace"><string key="concept:name" value="UNKNOWN"></string></global>',
           '<string key="concept:name" value="fixture"></string>']
    for cid, cat, vendor, events in cases:
        out.append("<trace>")
        for key, val in (("concept:name", cid), ("Item Category", cat), ("Vendor", vendor), ("Company", "companyID_0000"),
                         ("Purchasing Document", cid.split("_")[0]), ("Item", cid.split("_")[1])):
            out.append(f'<string key="{key}" value="{val}"></string>')
        out.append('<boolean key="Goods Receipt" value="true"></boolean>')
        for act, ts, nw in events:
            out.append(f'<event><string key="concept:name" value="{act}"></string><string key="org:resource" value="user_001">'
                       f'</string><string key="User" value="user_001"></string><float key="Cumulative net worth (EUR)" value="{nw}">'
                       f'</float><date key="time:timestamp" value="{ts}"></date></event>')
        out.append("</trace>")
    out.append("</log>")
    return "".join(out)


@pytest.fixture(scope="session")
def fixture_db(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("fixture")
    xes = d / "log.xes"
    xes.write_text(xes_text())
    load(xes, d / "out", verify=False)
    return d / "out" / "tracewise.duckdb"


@pytest.fixture(scope="session")
def sample_db(tmp_path_factory) -> Path:
    """The committed sample of the real log (3/256 purchase-document prefixes, 1.1% of items), rebuilt into a temporary DuckDB file."""
    d = tmp_path_factory.mktemp("sample")
    for name in ("cases.parquet", "events.parquet"):
        (d / name).write_bytes((SAMPLE / name).read_bytes())
    build_db(d, d / "tracewise.duckdb")
    return d / "tracewise.duckdb"
