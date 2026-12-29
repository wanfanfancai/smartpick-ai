import time
from concurrent.futures import wait

from langgraph.graph import END, START, StateGraph

from backend.advisor.agent_state import LABELS, AgentState
from backend.advisor.planning import TOOLS, decide
from backend.advisor.tools import execute_read, unavailable
from backend.advisor.workers import submit_read
from backend.core.runtime import budget, operation


def execute(state: AgentState) -> AgentState:
    limit = budget()
    start = time.monotonic()
    results = []
    names = list(dict.fromkeys(state["tools"]))[: len(TOOLS)]
    for index in range(0, len(names), 3):
        batch = names[index : index + 3]
        tasks = {}
        for name in batch:
            if task := submit_read(execute_read, name, state):
                tasks[name] = task
        done, _ = wait(tasks.values(), timeout=limit.remaining())
        for name in batch:
            task = tasks.get(name)
            if task in done:
                results.append(task.result())
            else:
                with operation("tool." + name) as span:
                    span.set_attribute("failure", "timeout" if task else "budget_or_capacity")
                results.append(unavailable(name, start))
    return dict(
        results=results,
        tokens=state["tokens"] + sum(r["step"]["tokens"] for r in results),
        trace=state["trace"] + [r.pop("step") for r in results],
    )


def fallback_tool(state: AgentState) -> str:
    """At most one untried read, preserving the customer's original constraints."""
    seen = {r["tool"] for r in state["results"]}
    if not budget().remaining() or len(seen) >= len(TOOLS):
        return ""
    if "nearby" not in seen and any(r.get("sold_out") for r in state["results"]):
        return "nearby"
    if "recommend" not in seen and any(
        r["tool"] == "nearby" and r.get("failed") for r in state["results"]
    ):
        return "recommend"
    return ""


def initial_reads(state: AgentState) -> AgentState:
    output = execute(state)
    output["fallback"] = fallback_tool(output)
    return output


def replan(state: AgentState) -> AgentState:
    with operation("agent.replan"):
        name = state["fallback"]
        extra = execute({**state, "tools": [name]})
        if name == "recommend":
            extra["results"][0]["text"] = (
                "其他门店查询失败，仅供参考。" + extra["results"][0]["text"]
            )
        extra["results"] = state["results"] + extra["results"]
        extra["tools"] = state["tools"] + [name]
        extra["trace"][-1]["mode"] = "补充查询 · " + (
            extra["trace"][-1].get("mode") or LABELS[name]
        )
        extra["fallback"] = ""
        return extra


builder = StateGraph(AgentState)
builder.add_node("plan", decide)
builder.add_node("read", initial_reads)
builder.add_edge(START, "plan")
builder.add_edge("plan", "read")
builder.add_node("replan", replan)
builder.add_conditional_edges(
    "read", lambda state: "replan" if state["fallback"] else END, ["replan", END]
)
builder.add_edge("replan", END)
agent = builder.compile()
