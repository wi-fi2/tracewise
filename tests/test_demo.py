from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "src" / "tracewise" / "demo.py"


def test_demo_renders_queue_and_drill_down(fixture_db, monkeypatch):
    monkeypatch.setenv("TRACEWISE_DB", str(fixture_db))
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    assert at.metric[0].value == "7"
    at.selectbox[0].select("paid_before_gr").run()
    assert at.selectbox[1].value == "4500000004_00010"
    events = at.dataframe[-1].value
    assert list(events["activity"])[:2] == ["Create Purchase Order Item", "Record Invoice Receipt"]
