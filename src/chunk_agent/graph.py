from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import AgentState


def build_graph(checkpointer="memory"):
    g = StateGraph(AgentState)
    for name, fn in [
        ("ingest", nodes.ingest), ("inspect", nodes.inspect_node), ("lookup", nodes.lookup_node),
        ("research", nodes.research_node), ("reconcile", nodes.reconcile),
        ("confirm", nodes.confirm), ("cut", nodes.cut_node), ("enrich", nodes.enrich_node),
        ("validate", nodes.validate_node), ("finalize", nodes.finalize),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "ingest")
    g.add_edge("ingest", "inspect")
    g.add_edge("inspect", "lookup")
    g.add_edge("lookup", "research")
    g.add_edge("research", "reconcile")
    g.add_edge("reconcile", "confirm")
    g.add_edge("confirm", "cut")
    g.add_conditional_edges(
        "cut",
        lambda s: "finalize" if s.get("error") else "enrich",
        {"enrich": "enrich", "finalize": "finalize"},
    )
    g.add_edge("enrich", "validate")
    g.add_conditional_edges(
        "validate",
        lambda s: "finalize" if ((s.get("validation") or {}).get("exit_code") == 0
                                 or int(s.get("validation_attempts") or 0) >= 2) else "confirm",
        {"finalize": "finalize", "confirm": "confirm"},
    )
    g.add_edge("finalize", END)
    cp = InMemorySaver() if checkpointer == "memory" else checkpointer
    return g.compile(checkpointer=cp)
