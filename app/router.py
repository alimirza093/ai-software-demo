MAX_DEBUG_ATTEMPTS = 2


def database_router(state):
    return "database" if state.get("database_required") is True else "coding"


def coding_router(state):
    return "testing" if state.get("status") == "coded" else "failed"


def testing_router(state):
    testing_result = state.get("testing_result") or {}
    test_status = testing_result.get("status")

    if test_status == "passed" or state.get("testing_passed") is True:
        return "pass"

    if test_status == "not_available":
        return "unavailable"

    if test_status != "failed":
        return "unavailable"

    if state.get("debug_attempts", 0) >= MAX_DEBUG_ATTEMPTS:
        return "failed"

    return "debug"


def debug_router(state):
    # Retest only when the debugger completed and actually changed project files.
    return "testing" if state.get("status") == "debugged" else "failed"
