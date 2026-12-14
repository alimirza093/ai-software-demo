from langgraph.graph import StateGraph, START, END

from .state import State
from .nodes import planner_node, database_node, coding_node, testing_node, debugging_node
from .router import database_router, coding_router, testing_router, debug_router


def build_graph():
    builder = StateGraph(State)

    builder.add_node("planner", planner_node)
    builder.add_node("database", database_node)
    builder.add_node("coding", coding_node)
    builder.add_node("testing", testing_node)
    builder.add_node("debugging", debugging_node)

    builder.add_edge(START, "planner")
    builder.add_conditional_edges("planner", database_router, {
        "database": "database",
        "coding": "coding",
    })
    builder.add_edge("database", "coding")
    builder.add_conditional_edges("coding", coding_router, {
        "testing": "testing",
        "failed": END,
    })
    builder.add_conditional_edges("testing", testing_router, {
        "pass": END,
        "debug": "debugging",
        "failed": END,
        "unavailable": END,
    })
    builder.add_conditional_edges("debugging", debug_router, {
        "testing": "testing",
        "failed": END,
    })

    return builder.compile()
