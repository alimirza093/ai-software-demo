from langgraph.graph import (
    StateGraph,
    START,
    END,
)

from .state import State

from .nodes import (
    planner_node,
    database_node,
    coding_node,
    testing_node,
    debugging_node,
)

from .router import (
    database_router,
    coding_router,
    testing_router,
    debug_router,
)


def build_graph():

    builder = StateGraph(State)

    # Nodes
    builder.add_node(
        "planner",
        planner_node,
    )

    builder.add_node(
        "database",
        database_node,
    )

    builder.add_node(
        "coding",
        coding_node,
    )

    builder.add_node(
        "testing",
        testing_node,
    )

    builder.add_node(
        "debugging",
        debugging_node,
    )

    # --------------------------------------------------
    # START → Planner
    # --------------------------------------------------

    builder.add_edge(
        START,
        "planner",
    )

    # --------------------------------------------------
    # Planner → Database OR Coding
    # --------------------------------------------------

    builder.add_conditional_edges(
        "planner",
        database_router,
        {
            "database": "database",
            "coding": "coding",
        },
    )

    # --------------------------------------------------
    # Database → Coding
    # --------------------------------------------------

    builder.add_edge(
        "database",
        "coding",
    )

    # --------------------------------------------------
    # Coding → Testing
    # --------------------------------------------------

    builder.add_conditional_edges(
        "coding",
        coding_router,
        {
            "testing": "testing",
            "failed": END,
        },
    )

    # --------------------------------------------------
    # Testing → Pass / Debug / Failed
    # --------------------------------------------------

    builder.add_conditional_edges(
        "testing",
        testing_router,
        {
            "pass": END,
            "debug": "debugging",
            "failed": END,
        },
    )

    # --------------------------------------------------
    # Debugging → Testing
    # --------------------------------------------------

    builder.add_conditional_edges(
        "debugging",
        debug_router,
        {
            "testing": "testing",
        },
    )

    return builder.compile()