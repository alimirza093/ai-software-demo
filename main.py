from uuid import uuid4


def print_banner():

    print("\n")
    print("=" * 60)
    print("        AUTONOMOUS SOFTWARE ENGINEER")
    print("=" * 60)
    print()


def main():

    print_banner()

    requirement = input(
        "You: "
    ).strip()

    if not requirement:

        print(
            "\nRequirement cannot be empty."
        )

        return

    project_id = (
        f"project_{uuid4().hex[:8]}"
    )

    print(
        f"\n[PROJECT] {project_id}"
    )

    print(
        "[SYSTEM] Initializing autonomous software engineer..."
    )

    try:
        from app.tools import initialize_project_workspace

        project_root = initialize_project_workspace(project_id)
    except (ValueError, RuntimeError) as exc:
        print("\n[SYSTEM] Workspace initialization failed")
        print(str(exc))
        return

    initial_state = {
        "project_id": project_id,
        "project_root": str(project_root),

        "requirement": requirement,

        "plan": {},

        "database_required": False,
        "database_schema": {},

        "files": [],

        "testing_output": "",
        "testing_passed": False,
        "testing_result": {},

        "errors": [],

        "debug_attempts": 0,
        "coding_execution": {},
        "debugging_execution": {},

        "decision": "",
        "confidence": 0.0,

        "status": "starting",
    }

    try:
        from app.graph import build_graph

        graph = build_graph()
        final_state = graph.invoke(
            initial_state
        )

    except KeyboardInterrupt:

        print(
            "\n\n[SYSTEM] Process interrupted by user."
        )

        return

    except Exception as exc:

        print("\n")
        print("=" * 60)
        print("[SYSTEM] UNEXPECTED ERROR")
        print("=" * 60)
        print(
            f"{type(exc).__name__}: {exc}"
        )

        return

    print("\n")
    print("=" * 60)

    coding_execution = final_state.get("coding_execution") or {}
    debugging_execution = final_state.get("debugging_execution") or {}
    coding_status = coding_execution.get("status")
    debugging_status = debugging_execution.get("status")
    testing_passed = final_state.get("testing_passed") is True

    if coding_status == "completed" and testing_passed:
        print("PROJECT COMPLETED SUCCESSFULLY")
    elif coding_status in {
        "coding_incomplete",
        "iteration_limit_reached",
        "failed",
        "coding_failed",
    }:
        print("PROJECT COULD NOT BE COMPLETED: CODING FAILED")
        print("Coding status: " + str(coding_status))
        print("Coding iterations: " + str(coding_execution.get("iterations_used", "Unknown")))
        print("Coding tool calls: " + str(coding_execution.get("tool_calls_executed", "Unknown")))
        print("Coding reason: " + str(coding_execution.get("failure_reason", "No failure reason available")))
    elif coding_status != "completed":
        print("PROJECT COULD NOT BE COMPLETED: CODING STATUS UNAVAILABLE")
        print("Coding status: Missing or incomplete execution information")
    else:
        print("PROJECT COULD NOT BE COMPLETED: TESTING FAILED")

    if coding_status == "completed" and not testing_passed:
        latest_test = str(final_state.get("testing_output", "")).strip()
        if latest_test:
            print("Latest testing result:")
            print(latest_test)

    if debugging_status:
        print("Debugging status: " + str(debugging_status))
        print("Debug attempts: " + str(final_state.get("debug_attempts", 0)))
        print("Debugging iterations: " + str(debugging_execution.get("iterations_used", "Unknown")))
        print("Debugging tool calls: " + str(debugging_execution.get("tool_calls_executed", "Unknown")))

        if debugging_status == "completed":
            print("Debugging outcome: Completed")
        else:
            print("Debugging reason: " + str(debugging_execution.get("failure_reason", "No failure reason available")))

        if testing_passed and debugging_status in {
            "failed",
            "iteration_limit_reached",
            "debugging_failed",
            "debugging_incomplete",
        }:
            print("Earlier debugging attempt was unsuccessful; later testing passed.")

    print("=" * 60)

    print("Project: " + project_id)
    print("Debug attempts: " + str(final_state.get("debug_attempts", 0)))
    print("Workspace: " + str(final_state.get("project_root", str(project_root))))

    print("=" * 60)


if __name__ == "__main__":
    main()