"""Measure the full-log load and the event-order facts the README states; write results/load_stats.json.

    python scripts/measure_load.py data/BPI_Challenge_2019.xes

The load runs in a child process under `/usr/bin/time` (macOS `-l` or GNU `-v`) into a temporary
directory, so data/full is not touched. Ties and inversions are counted on the loaded events table.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import duckdb

from tracewise.db import MEMORY_LIMIT, THREADS


def timed_load(xes: Path, out: Path) -> dict:
    flag = "-l" if platform.system() == "Darwin" else "-v"
    code = ("import sys, json; from pathlib import Path; from tracewise.load import load; "
            "print(json.dumps(load(Path(sys.argv[1]), Path(sys.argv[2]))))")
    t = time.time()
    p = subprocess.run(["/usr/bin/time", flag, sys.executable, "-c", code, str(xes), str(out)],
                       capture_output=True, text=True, check=True)
    wall = time.time() - t
    if flag == "-l":  # bytes
        rss = int(re.search(r"(\d+)\s+maximum resident set size", p.stderr).group(1))
    else:  # kilobytes
        rss = int(re.search(r"Maximum resident set size \(kbytes\): (\d+)", p.stderr).group(1)) * 1024
    return {"load": json.loads(p.stdout.strip().splitlines()[-1]), "wall_seconds": round(wall, 1), "peak_rss_bytes": rss,
            "peak_rss_mb": round(rss / 1e6, 1)}


ORDER_SQL = """
WITH e AS (SELECT case_id, event_idx, ts, lag(ts) OVER (PARTITION BY case_id ORDER BY event_idx) AS prev_ts FROM events),
dup AS (SELECT case_id FROM events GROUP BY case_id, ts HAVING count(*) > 1)
SELECT (SELECT count(*) FROM e WHERE ts < prev_ts) AS inversions_in_file_order,
       (SELECT count(*) FROM e WHERE ts = prev_ts) AS adjacent_equal_timestamps,
       (SELECT count(DISTINCT case_id) FROM dup) AS cases_with_tied_timestamps,
       (SELECT count(*) FROM events WHERE second(ts) <> 0 OR microsecond(ts) <> 0) AS events_with_seconds
"""


def main(xes: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        m = timed_load(Path(xes), Path(tmp) / "full")
        con = duckdb.connect(str(Path(tmp) / "full" / "tracewise.duckdb"), read_only=True)
        row = con.execute(ORDER_SQL).fetchone()
        cols = [d[0] for d in con.description]
        con.close()
    out = {"xes_bytes": os.path.getsize(xes), **m, **dict(zip(cols, row)),
           "machine": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version(),
                       "duckdb": duckdb.__version__, "duckdb_threads": THREADS, "duckdb_memory_limit": MEMORY_LIMIT},
           "measured_on": time.strftime("%Y-%m-%d")}
    path = Path("results/load_stats.json")
    path.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
