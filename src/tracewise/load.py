"""XES -> Parquet -> DuckDB.

The BPI Challenge 2019 log is a 729 MB XES file. It is parsed as a stream (one trace in memory at a
time), written to two CSV files, and converted to Parquet by DuckDB. Peak memory stays well under
1 GB.
"""

from __future__ import annotations

import csv
import hashlib
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from .db import connect

SOURCE_URL = "https://data.4tu.nl/file/35ed7122-966a-484e-a0e1-749b64e3366d/864493d1-3a58-47f6-ad6f-27f95f995828"
SOURCE_DOI = "10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1"
# Checksums of BPI_Challenge_2019.xes as downloaded on 2026-12-16. The MD5 is the one 4TU publishes.
SOURCE_MD5 = "4eb909242351193a61e1c15b9c3cc814"
SOURCE_SHA256 = "af63bc687fc4152f2123b05c3af7772b37ef3fce2d3f67f812666c9e356baae7"

# XES trace attribute -> column name
CASE_COLUMNS = {
    "concept:name": "case_id",
    "Purchasing Document": "purchasing_document",
    "Item": "item",
    "Item Type": "item_type",
    "Item Category": "item_category",
    "GR-Based Inv. Verif.": "gr_based_inv_verif",
    "Goods Receipt": "goods_receipt",
    "Source": "source_system",
    "Purch. Doc. Category name": "doc_category",
    "Company": "company",
    "Spend classification text": "spend_classification",
    "Spend area text": "spend_area",
    "Sub spend area text": "sub_spend_area",
    "Vendor": "vendor",
    "Name": "vendor_name",
    "Document Type": "document_type",
}
EVENT_COLUMNS = {
    "concept:name": "activity",
    "time:timestamp": "ts",
    "org:resource": "resource",  # the log's "User" attribute is identical on every event, so it is not kept
    "Cumulative net worth (EUR)": "net_worth",
}

CASES_SQL_TYPES = {c: "VARCHAR" for c in CASE_COLUMNS.values()} | {"gr_based_inv_verif": "BOOLEAN", "goods_receipt": "BOOLEAN"}
EVENTS_SQL_TYPES = {
    "case_id": "VARCHAR",
    "event_idx": "INTEGER",
    "activity": "VARCHAR",
    "ts": "TIMESTAMP",
    "resource": "VARCHAR",
    "net_worth": "DOUBLE",
}


def file_digests(path: Path) -> tuple[str, str]:
    md5, sha = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def _tag(elem: ET.Element) -> str:
    return elem.tag.rsplit("}", 1)[-1]


def _ts(value: str) -> str:
    """XES timestamp -> naive UTC 'YYYY-MM-DD HH:MM:SS[.fff]'. Every timestamp in the BPI 2019 file ends in Z."""
    if value.endswith("Z"):
        return value[:-1].replace("T", " ")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat(sep=" ")


def iter_traces(xes_path: Path) -> Iterator[tuple[dict, list[dict]]]:
    """Yield (case attributes, events) one trace at a time. Events keep their order in the file."""
    case: dict | None = None
    events: list[dict] = []
    event: dict | None = None
    depth_root = None
    for action, elem in ET.iterparse(xes_path, events=("start", "end")):
        tag = _tag(elem)
        if action == "start":
            if depth_root is None:
                depth_root = elem
            if tag == "trace":
                case, events = {}, []
            elif tag == "event" and case is not None:
                event = {}
            continue
        if tag == "event" and event is not None:
            events.append(event)
            event = None
            elem.clear()
        elif tag == "trace" and case is not None:
            yield case, events
            case = None
            elem.clear()
            depth_root.clear()  # drop references to finished traces
        elif "key" in elem.attrib:
            key, value = elem.attrib["key"], elem.attrib.get("value")
            if event is not None:
                if key in EVENT_COLUMNS:
                    event[EVENT_COLUMNS[key]] = _ts(value) if tag == "date" else value
            elif case is not None and key in CASE_COLUMNS:
                case[CASE_COLUMNS[key]] = value


def xes_to_csv(xes_path: Path, cases_csv: Path, events_csv: Path, keep=None) -> tuple[int, int]:
    """Stream the XES file into two CSV files. `keep(case_dict)` can filter cases."""
    n_cases = n_events = 0
    case_cols = list(CASE_COLUMNS.values())
    event_cols = list(EVENTS_SQL_TYPES)
    with open(cases_csv, "w", newline="") as fc, open(events_csv, "w", newline="") as fe:
        wc, we = csv.writer(fc), csv.writer(fe)
        wc.writerow(case_cols)
        we.writerow(event_cols)
        for case, events in iter_traces(xes_path):
            if keep is not None and not keep(case):
                continue
            wc.writerow([case.get(c) for c in case_cols])
            for i, ev in enumerate(events):
                we.writerow([case["case_id"], i, *(ev.get(c) for c in event_cols[2:])])
            n_cases += 1
            n_events += len(events)
    return n_cases, n_events


def _columns_sql(types: dict[str, str]) -> str:
    return "{" + ", ".join(f"'{k}': '{v}'" for k, v in types.items()) + "}"


def csv_to_parquet(cases_csv: Path, events_csv: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    con = connect(None)
    con.execute(
        f"COPY (SELECT * FROM read_csv('{cases_csv}', header=true, columns={_columns_sql(CASES_SQL_TYPES)}) ORDER BY case_id) "
        f"TO '{out_dir / 'cases.parquet'}' (FORMAT parquet, COMPRESSION zstd)"
    )
    con.execute(
        f"COPY (SELECT * FROM read_csv('{events_csv}', header=true, columns={_columns_sql(EVENTS_SQL_TYPES)}) "
        f"ORDER BY case_id, event_idx) TO '{out_dir / 'events.parquet'}' (FORMAT parquet, COMPRESSION zstd)"
    )
    con.close()


def build_db(parquet_dir: Path, db_path: Path) -> dict:
    """Create the DuckDB database from the two Parquet files and return row counts."""
    if db_path.exists():
        db_path.unlink()
    con = connect(db_path)
    con.execute(f"CREATE TABLE cases AS SELECT * FROM '{parquet_dir / 'cases.parquet'}'")
    con.execute(f"CREATE TABLE events AS SELECT * FROM '{parquet_dir / 'events.parquet'}'")
    from .mine import create_views

    create_views(con)
    counts = {
        "cases": con.execute("SELECT count(*) FROM cases").fetchone()[0],
        "events": con.execute("SELECT count(*) FROM events").fetchone()[0],
    }
    con.close()
    return counts


def load(xes_path: Path, out_dir: Path, verify: bool = True, keep=None) -> dict:
    """XES -> Parquet -> DuckDB. Returns row counts and the file checksums."""
    info: dict = {}
    if verify:
        md5, sha = file_digests(xes_path)
        info.update(md5=md5, sha256=sha)
        if md5 != SOURCE_MD5 or sha != SOURCE_SHA256:
            raise ValueError(f"checksum mismatch for {xes_path}: md5 {md5}, sha256 {sha}; expected {SOURCE_MD5} / {SOURCE_SHA256}")
    with tempfile.TemporaryDirectory() as tmp:
        cases_csv, events_csv = Path(tmp) / "cases.csv", Path(tmp) / "events.csv"
        xes_to_csv(xes_path, cases_csv, events_csv, keep=keep)
        csv_to_parquet(cases_csv, events_csv, out_dir)
    info.update(build_db(out_dir, out_dir / "tracewise.duckdb"))
    return info


def sample_parquet(full_dir: Path, out_dir: Path, prefixes: tuple[str, ...] = ("00", "01", "02")) -> dict:
    """Write a deterministic sample of whole purchasing documents: those whose MD5 starts with one of
    `prefixes` (3 of 256 two-hex-digit prefixes: 2,883 of 251,734 items, 1.1%)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    con = connect(None)
    pick = "substr(md5(purchasing_document), 1, 2) IN (" + ", ".join(f"'{p}'" for p in prefixes) + ")"
    con.execute(
        f"COPY (SELECT * FROM '{full_dir / 'cases.parquet'}' WHERE {pick} ORDER BY case_id) "
        f"TO '{out_dir / 'cases.parquet'}' (FORMAT parquet, COMPRESSION zstd)"
    )
    con.execute(
        f"COPY (SELECT e.* FROM '{full_dir / 'events.parquet'}' e JOIN '{out_dir / 'cases.parquet'}' c USING (case_id) "
        f"ORDER BY case_id, event_idx) TO '{out_dir / 'events.parquet'}' (FORMAT parquet, COMPRESSION zstd)"
    )
    con.close()
    return build_db(out_dir, out_dir / "tracewise.duckdb")
