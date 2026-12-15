"""Streamlit page: ask your process, work the exception queue, drill down to source events.

Run with `tracewise demo` (needs the `demo` extra). Questions go to the agent; without an API key only
questions whose LLM responses are already cached can be answered.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import streamlit as st

from tracewise import kpi, mine
from tracewise.agent import ask
from tracewise.db import default_db
from tracewise.llm import DEFAULT_MODEL, DEFAULT_PROVIDER, LLM
from tracewise.tools import open_readonly

parser = argparse.ArgumentParser()
parser.add_argument("--db", default=str(default_db()))
DB = Path(parser.parse_known_args()[0].db)


@st.cache_resource
def connection():
    return open_readonly(DB)


st.set_page_config(page_title="tracewise", layout="wide")
con = connection()
st.title("tracewise: ask your purchase-to-pay process")
st.caption(f"Database: `{DB}`. BPI Challenge 2019 event log (CC BY 4.0).")

totals = kpi.totals(con)
cols = st.columns(len(mine.FLAGS) + 1)
cols[0].metric("Cases", f"{totals['all_cases']['n_cases']:,}")
for col, flag in zip(cols[1:], mine.FLAGS):
    t = totals[flag]
    col.metric(flag.replace("_", " "), f"{t['n_cases']:,}", f"EUR {t['po_value_eur']:,.0f} flagged PO item value", delta_color="off",
               help=mine.FLAGS[flag])

tab_ask, tab_queue = st.tabs(["Ask", "Exception queue"])

with tab_ask:
    default_q = "For vendor vendorID_1851, how many cases have an invoice dated before the purchase order item was created?"
    question = st.text_input("Question", default_q)
    replay = st.toggle("Cached answers only (no API call)", value=not os.environ.get("GEMINI_API_KEY"))
    if st.button("Ask") and question:
        llm = LLM(provider=DEFAULT_PROVIDER, model=DEFAULT_MODEL, replay_only=replay)
        with st.spinner("Running the agent..."):
            ans = ask(llm, con, question)
        if ans.error:
            st.error(ans.error)
        st.subheader(f"Answer: {ans.answer}")
        st.write(ans.explanation)
        st.write("Cited cases:", ", ".join(ans.case_ids) or "none")
        for i, ev in enumerate(ans.evidence, 1):
            with st.expander(f"{i}. {ev.tool} {ev.args}" + (" (error)" if ev.error else "")):
                st.code(ev.sql or ev.error or "", language="sql")
                if ev.case_ids:
                    st.write("Case IDs in the result:", ", ".join(ev.case_ids[:20]))

with tab_queue:
    flag = st.selectbox("Flag", ["any", *mine.FLAGS])
    sql, rows = kpi.exception_queue(con, limit=1000, flag=None if flag == "any" else flag)
    st.write(f"{len(rows)} cases shown (largest PO item value first, at most 1,000). "
             "Value is the PO item's net worth at creation, not an amount paid or lost.")
    st.dataframe(rows, use_container_width=True, height=320)
    with st.expander("Query"):
        st.code(sql, language="sql")
    case_id = st.selectbox("Drill down to a case", [r["case_id"] for r in rows] or [""])
    if case_id:
        k = kpi.case_kpis(con, case_id)
        st.dataframe([dict(zip(k.columns, r)) for r in k.rows], use_container_width=True)
        ev = mine.case_events(con, case_id)
        st.dataframe([dict(zip(ev.columns, r)) for r in ev.rows], use_container_width=True)
        st.code(ev.sql, language="sql")
