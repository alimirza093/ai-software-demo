MAX_DEBUG_ATTEMPTS = 3


def database_router(state):

    if state["database_required"]:
        return "database"

    return "coding"


def coding_router(state):
    if state["status"] == "coded":
        return "testing"

    return "failed"


def testing_router(state):

    if state["testing_passed"]:
        return "pass"

    if state["debug_attempts"] >= MAX_DEBUG_ATTEMPTS:
        return "failed"

    return "debug"


def debug_router(state):

    return "testing"