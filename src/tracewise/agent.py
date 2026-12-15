"""A LangGraph tool-calling agent over the event log.

    model --(tool calls)--> tools --> model ... --(final_answer)--> END

The graph is built with a toolset: "pm" (process-mining tools plus SQL) or "sql" (SQL only, the
text-to-SQL arm of the evaluation). Every tool call is recorded as evidence (tool, arguments, SQL,
case IDs), so the returned `AgentAnswer` cites the queries and cases it used.
"""

from __future__ import annotations

import json
import operator
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ValidationError

from .tools import FINAL_TOOL, KPI_VIEW_DOC, SCHEMA_DOC, TOOLSETS, FinalAnswer, SQLError, result_for_llm

SYSTEM = """You answer questions about a purchase-to-pay event log (SAP purchase order items, BPI Challenge 2019).
{schema}
Use the tools to compute answers; do not guess. Follow the question's definitions exactly.
When you have the answer, call final_answer once with the bare answer (a number, a case ID or an activity name)
and the case IDs that support it."""


class Evidence(BaseModel):
    tool: str
    args: dict
    sql: str | None = None
    case_ids: list[str] = []
    error: str | None = None


class AgentAnswer(BaseModel):
    question: str
    answer: str | None
    case_ids: list[str] = []
    explanation: str = ""
    evidence: list[Evidence] = []
    steps: int = 0
    error: str | None = None

    @property
    def queries(self) -> list[str]:
        return [e.sql for e in self.evidence if e.sql]


class State(TypedDict):
    messages: Annotated[list[dict], operator.add]
    evidence: Annotated[list[dict], operator.add]
    steps: int
    final: dict | None
    nudged: bool


def build_graph(llm, con, toolset: str = "pm", max_steps: int = 10):
    tools = {t.name: t for t in TOOLSETS[toolset]}
    specs = [t.spec() for t in tools.values()]

    def model_node(state: State) -> dict:
        msg = llm.chat(state["messages"], tools=specs)
        msg = {"role": "assistant", **{k: v for k, v in msg.items() if k != "role"}}
        update: dict[str, Any] = {"messages": [msg], "steps": state["steps"] + 1}
        if not msg.get("tool_calls"):
            # A reply in plain text: try to read an answer from it, else ask once for final_answer.
            parsed = _parse_text_answer(msg.get("content") or "")
            if parsed is not None:
                update["final"] = parsed.model_dump()
            elif not state["nudged"]:
                update["messages"].append({"role": "user", "content": "Call final_answer with the answer and supporting case IDs."})
                update["nudged"] = True
        return update

    def tools_node(state: State) -> dict:
        msg = state["messages"][-1]
        out_msgs, evidence, final = [], [], None
        for call in msg["tool_calls"]:
            name = call["function"]["name"]
            raw = call["function"].get("arguments") or "{}"
            content: dict
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
                if name == FINAL_TOOL.name:
                    final = FinalAnswer.model_validate(args).model_dump()
                    content = {"ok": True}
                elif name not in tools:
                    raise ValueError(f"unknown tool {name}")
                else:
                    tool = tools[name]
                    res = tool.fn(con, tool.args.model_validate(args))
                    evidence.append(Evidence(tool=name, args=args, sql=res.sql, case_ids=res.case_ids).model_dump())
                    content = result_for_llm(res)
            except (ValidationError, SQLError, ValueError, json.JSONDecodeError) as e:
                content = {"error": str(e)[:500]}
                evidence.append(Evidence(tool=name, args={"raw": raw}, error=str(e)[:500]).model_dump())
            except Exception as e:  # database errors: report to the model so it can fix its query
                content = {"error": f"{type(e).__name__}: {str(e)[:500]}"}
                evidence.append(Evidence(tool=name, args={"raw": raw}, error=content["error"]).model_dump())
            out_msgs.append({"role": "tool", "tool_call_id": call.get("id", name), "name": name,
                             "content": json.dumps(content, default=str)})
        update: dict[str, Any] = {"messages": out_msgs, "evidence": evidence}
        if final is not None:
            update["final"] = final
        return update

    def route_after_model(state: State) -> str:
        if state["final"] is not None:
            return END
        last = state["messages"][-1]
        calls = last.get("tool_calls") if last.get("role") == "assistant" else None
        if state["steps"] >= max_steps:
            # Out of model calls, but a final_answer in this last reply still counts: dispatch it.
            # (Before this check the graph stopped here and dropped it.)
            return "tools" if calls and any(c["function"]["name"] == FINAL_TOOL.name for c in calls) else END
        if calls:
            return "tools"
        return "model" if state["nudged"] and last.get("role") == "user" else END

    def route_after_tools(state: State) -> str:
        return END if state["final"] is not None or state["steps"] >= max_steps else "model"

    g = StateGraph(State)
    g.add_node("model", model_node)
    g.add_node("tools", tools_node)
    g.add_edge(START, "model")
    g.add_conditional_edges("model", route_after_model, ["tools", "model", END])
    g.add_conditional_edges("tools", route_after_tools, ["model", END])
    return g.compile()


def _parse_text_answer(text: str) -> FinalAnswer | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return FinalAnswer.model_validate(json.loads(text[start:end + 1]))
    except (ValueError, ValidationError):
        return None


def ask(llm, con, question: str, toolset: str = "pm", max_steps: int = 10) -> AgentAnswer:
    schema = SCHEMA_DOC + ("\n" + KPI_VIEW_DOC if toolset == "pm" else "")
    graph = build_graph(llm, con, toolset, max_steps)
    state: State = {
        "messages": [{"role": "system", "content": SYSTEM.format(schema=schema)}, {"role": "user", "content": question}],
        "evidence": [], "steps": 0, "final": None, "nudged": False,
    }
    try:
        out = graph.invoke(state, {"recursion_limit": 4 * max_steps + 5})
    except Exception as e:  # LLM outage, quota, cache miss: the question gets no answer, recorded as such
        return AgentAnswer(question=question, answer=None, error=f"{type(e).__name__}: {e}"[:500])
    final = out["final"] or {}
    return AgentAnswer(
        question=question,
        answer=final.get("answer"),
        case_ids=final.get("case_ids", []),
        explanation=final.get("explanation", ""),
        evidence=[Evidence(**e) for e in out["evidence"]],
        steps=out["steps"],
        error=None if out["final"] else "no final answer within the step limit",
    )
