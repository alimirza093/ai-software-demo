import os
import json
import random
import shlex
import time
import hashlib
from pathlib import Path
from dotenv import load_dotenv

# LangChain's OpenAI-compatible client is used with OpenRouter.
from langchain_openai import ChatOpenAI
from langchain_core.messages import (
    SystemMessage,
    HumanMessage,
    ToolMessage,
)

from .state import State
from .tools import (
    TOOLS,
    initialize_project_workspace,
    project_workspace,
    list_files,
    create_file,
    run_tests,
    _format_test_output,
    WorkspaceSecurityError,
)


load_dotenv()

DEFAULT_OPENROUTER_MODEL = "recursive/flint-v1.1:free"
OPENROUTER_MODEL = (
    os.getenv("OPENROUTER_MODEL")
    or DEFAULT_OPENROUTER_MODEL
).strip()
OPENROUTER_API_KEY = (
    os.getenv("OPENROUTER_API_KEY") or ""
).strip()

if not OPENROUTER_API_KEY:
    raise RuntimeError(
        "Missing required environment variable: OPENROUTER_API_KEY"
    )

llm = ChatOpenAI(
    model=OPENROUTER_MODEL,
    api_key=OPENROUTER_API_KEY,
    base_url="https://openrouter.ai/api/v1",
    temperature=0,
    max_retries=0,
    timeout=120,
)


def invoke_with_retry(
    runnable,
    input_data,
    max_attempts=2,
):
    for attempt in range(max_attempts):
        try:
            return runnable.invoke(input_data)

        except Exception as exc:
            response = getattr(exc, "response", None)
            status_code = getattr(exc, "status_code", None)
            if status_code is None:
                status_code = getattr(response, "status_code", None)

            # A provider quota/rate-limit response will not recover by retrying
            # immediately. Stop instead of spending more requests.
            if status_code == 429:
                raise

            retryable = status_code in {500, 502, 503, 504}

            if not retryable or attempt == max_attempts - 1:
                raise

            delay = min(2 ** attempt, 8)
            delay += random.uniform(0, 0.5)

            print(
                f"[LLM] API error {status_code}. "
                f"Retrying in {delay:.1f}s..."
            )

            time.sleep(delay)

def parse_json_response(content: str) -> dict:
    """Parse a JSON object returned by the LLM."""

    if not isinstance(content, str):
        raise ValueError("LLM response is not text.")

    content = content.strip()

    if content.startswith("```"):
        lines = content.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        content = "\n".join(lines).strip()

    if not content.startswith("{") or not content.endswith("}"):
        start = content.find("{")
        end = content.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("No JSON object found in LLM response.")
        content = content[start:end + 1]

    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Malformed JSON in LLM response: line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc

    if not isinstance(data, dict):
        raise ValueError("LLM response must be a JSON object.")

    return data


def _require_string_list(data: dict, field: str) -> None:
    value = data.get(field)
    if not isinstance(value, list):
        raise ValueError(f"Planner field '{field}' must be a JSON array of strings.")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"Planner field '{field}' must contain only non-empty strings.")


def validate_planner_response(data: dict) -> dict:
    required_strings = ("project_type", "description")
    for field in required_strings:
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Planner field '{field}' must be a non-empty string.")

    for field in ("features", "files", "technology", "steps"):
        _require_string_list(data, field)

    database_required = data.get("database_required")
    if type(database_required) is not bool:
        raise ValueError("Planner field 'database_required' must be a JSON boolean.")

    return data


def validate_database_response(data: dict) -> dict:
    database = data.get("database")
    if not isinstance(database, str) or not database.strip():
        raise ValueError("Database field 'database' must be a non-empty string.")

    tables = data.get("tables")
    if not isinstance(tables, list):
        raise ValueError("Database field 'tables' must be a JSON array.")

    for table_index, table in enumerate(tables):
        if not isinstance(table, dict):
            raise ValueError(f"Database table at index {table_index} must be an object.")

        table_name = table.get("name")
        if not isinstance(table_name, str) or not table_name.strip():
            raise ValueError(
                f"Database table at index {table_index} must have a non-empty string 'name'."
            )

        columns = table.get("columns")
        if not isinstance(columns, list):
            raise ValueError(
                f"Database table '{table_name}' must have a 'columns' JSON array."
            )

        for column_index, column in enumerate(columns):
            if not isinstance(column, dict):
                raise ValueError(
                    f"Column at index {column_index} in table '{table_name}' must be an object."
                )

            for field in ("name", "type"):
                value = column.get(field)
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(
                        f"Column at index {column_index} in table '{table_name}' "
                        f"must have a non-empty string '{field}'."
                    )

            for field in ("primary_key", "nullable"):
                value = column.get(field)
                if type(value) is not bool:
                    raise ValueError(
                        f"Column '{column.get('name')}' in table '{table_name}' "
                        f"must have a JSON boolean '{field}'."
                    )

    relationships = data.get("relationships")
    if not isinstance(relationships, list):
        raise ValueError("Database field 'relationships' must be a JSON array.")
    if any(not isinstance(relationship, dict) for relationship in relationships):
        raise ValueError("Database field 'relationships' must contain only objects.")

    return data


def invoke_json_with_validation(
    runnable,
    input_data,
    validator,
    max_attempts=3,
):
    messages = list(input_data)

    last_error = None
    for attempt in range(max_attempts):
        try:
            response = invoke_with_retry(runnable, messages)
            data = parse_json_response(response.content)
            return validator(data)
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            print(
                f"[LLM] Invalid structured response "
                f"({attempt + 1}/{max_attempts}): {exc}"
            )
            messages.append(
                HumanMessage(
                    content=(
                        "The previous response was invalid. "
                        f"Validation error: {exc}. "
                        "Return only a corrected valid JSON object matching the required structure."
                    )
                )
            )

    raise ValueError(
        f"LLM returned invalid JSON after {max_attempts} attempts: {last_error}"
    )


def short_tool_result(result: str) -> str:
    """
    Keep terminal output readable.
    The complete result still goes back to the LLM.
    """

    result = str(result).strip()

    if len(result) > 300:
        return result[:300] + "..."

    return result


def _workspace_snapshot(project_root: str | Path) -> dict[str, str]:
    """Hash project files to detect whether an agent actually changed the workspace."""
    root = Path(project_root).resolve()
    ignored = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", "build", "dist", "target"}
    snapshot: dict[str, str] = {}

    for path in root.rglob("*"):
        if any(part in ignored for part in path.relative_to(root).parts):
            continue
        if not path.is_file() or path.is_symlink():
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            snapshot[str(path.relative_to(root))] = digest
        except OSError:
            continue

    return snapshot


def _tool_result_text(result) -> str:
    if isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False, default=str)
    return str(result)



def _normalize_run_command_args(tool_args: dict) -> dict:
    """Accept the current argv contract and common legacy model arguments.

    The public LangChain schema remains argv: list[str]. This adapter only
    translates model-produced aliases before schema validation; commands are
    still validated and executed with shell=False in tools.py.
    """
    if not isinstance(tool_args, dict):
        raise ValueError("run_command arguments must be a JSON object.")

    if "argv" in tool_args:
        value = tool_args["argv"]
    elif "cmd" in tool_args:
        value = tool_args["cmd"]
    elif "command" in tool_args:
        value = tool_args["command"]
    else:
        raise ValueError(
            "Missing command arguments. Use {\"argv\": [\"python\", \"-m\", \"pytest\", \"-q\"]}."
        )

    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError("Command argument cannot be empty.")

        # Some models serialize the argv list as a JSON string inside cmd.
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, list):
                value = parsed
            else:
                value = shlex.split(stripped)
        else:
            value = shlex.split(stripped)

    if not isinstance(value, list) or not value:
        raise ValueError("run_command requires a non-empty argv list.")
    if any(not isinstance(item, str) or not item or "\x00" in item for item in value):
        raise ValueError("Every argv item must be a non-empty string without null bytes.")

    # Pass only the exact field defined by the tool schema.
    return {"argv": value}


def _is_successful_verification_tool_call(tool_name: str, tool_args: dict, result) -> bool:
    """Identify successful test-suite commands, not ordinary successful commands."""
    if tool_name == "run_tests":
        return isinstance(result, dict) and result.get("status") == "passed"

    if tool_name != "run_command" or not isinstance(result, dict):
        return False
    if result.get("status") != "process_success":
        return False

    argv = tool_args.get("argv", []) if isinstance(tool_args, dict) else []
    if not isinstance(argv, list) or not argv:
        return False

    executable = Path(str(argv[0])).name.lower()
    args = [str(item).lower() for item in argv[1:]]

    if executable in {"python", "python3"} and len(args) >= 2:
        return args[:2] in (["-m", "pytest"], ["-m", "unittest"])
    if executable in {"pytest", "py.test"}:
        return True
    if executable == "npm" and args:
        return args[0] == "test" or (args[0] == "run" and len(args) > 1 and args[1] == "test")
    if executable == "go" and args:
        return args[0] == "test"
    if executable == "cargo" and args:
        return args[0] == "test"
    if executable in {"mvn", "mvnw"}:
        return "test" in args
    if executable in {"gradle", "gradlew"}:
        return any(item == "test" for item in args)
    return False


def run_tool_agent(
    model,
    system_prompt: str,
    user_prompt: str,
    project_id: str,
    project_root: str | None = None,
    max_steps: int = 30,
) -> dict:
    if project_root is None:
        project_root = str(initialize_project_workspace(project_id))

    with project_workspace(project_root):
        try:
            agent = model.bind_tools(TOOLS)
        except Exception as exc:
            return {
                "status": "failed",
                "iterations_used": 0,
                "tool_calls_executed": 0,
                "message": "",
                "failure_reason": f"Tool setup failed: {type(exc).__name__}: {exc}",
            }

        tool_map = {selected_tool.name: selected_tool for selected_tool in TOOLS}
        messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        tool_calls_executed = 0
        pending_error = None
        previous_error = None
        repeated_error_count = 0
        tool_call_history: dict[str, dict] = {}

        for step in range(1, max_steps + 1):
            try:
                response = invoke_with_retry(agent, messages)
            except Exception as exc:
                return {
                    "status": "failed",
                    "iterations_used": step,
                    "tool_calls_executed": tool_calls_executed,
                    "message": "",
                    "failure_reason": f"LLM invocation failed: {type(exc).__name__}: {exc}",
                }

            messages.append(response)

            if not response.tool_calls:
                if pending_error:
                    return {
                        "status": "failed",
                        "iterations_used": step,
                        "tool_calls_executed": tool_calls_executed,
                        "message": str(response.content or ""),
                        "failure_reason": "Agent stopped with an unresolved tool error: " + pending_error[:1500],
                    }

                return {
                    "status": "completed",
                    "iterations_used": step,
                    "tool_calls_executed": tool_calls_executed,
                    "message": str(response.content or ""),
                    "failure_reason": None,
                }

            for tool_call in response.tool_calls:
                tool_calls_executed += 1
                try:
                    tool_name = tool_call["name"]
                    tool_args = tool_call["args"]
                    tool_id = tool_call["id"]
                except (KeyError, TypeError) as exc:
                    return {
                        "status": "failed",
                        "iterations_used": step,
                        "tool_calls_executed": tool_calls_executed,
                        "message": "",
                        "failure_reason": f"Malformed tool call: {type(exc).__name__}: {exc}",
                    }

                print(f"\n[TOOL] {tool_name}")
                if tool_args:
                    print(f"[ARGS] {tool_args}")

                selected_tool = tool_map.get(tool_name)
                if selected_tool is None:
                    result = {"status": "tool_error", "message": f"Unknown tool: {tool_name}"}
                else:
                    try:
                        if tool_name == "run_command":
                            tool_args = _normalize_run_command_args(tool_args)
                    except Exception as exc:
                        result = {"status": "invalid_command", "message": f"Invalid run_command arguments: {type(exc).__name__}: {exc}"}
                    else:
                        # Suppress identical command/test calls when the project files
                        # have not changed since the previous execution. A repeated
                        # successful test means coding can stop and the outer Testing
                        # node will perform its independent official validation.
                        signature = json.dumps(
                            [tool_name, tool_args],
                            sort_keys=True,
                            ensure_ascii=False,
                            default=str,
                        )
                        current_snapshot = _workspace_snapshot(project_root)
                        previous_call = tool_call_history.get(signature)
                        if previous_call and previous_call.get("snapshot") == current_snapshot:
                            if previous_call.get("successful_validation"):
                                return {
                                    "status": "completed",
                                    "iterations_used": step,
                                    "tool_calls_executed": tool_calls_executed,
                                    "message": "Stopped duplicate successful validation: the same test command already passed and no project files changed afterward. The outer Testing node will verify the project independently.",
                                    "failure_reason": None,
                                    "stop_reason": "duplicate_successful_validation",
                                }
                            if previous_call.get("status") == "process_success":
                                return {
                                    "status": "iteration_limit_reached",
                                    "iterations_used": step,
                                    "tool_calls_executed": tool_calls_executed,
                                    "message": "Stopped a repeated successful command because the project files have not changed.",
                                    "failure_reason": "The same successful command was requested again without any project file changes.",
                                    "stop_reason": "duplicate_successful_command",
                                }

                        try:
                            result = selected_tool.invoke(tool_args)
                        except WorkspaceSecurityError as exc:
                            reason = f"Security rejection: {exc}"
                            return {
                                "status": "failed",
                                "iterations_used": step,
                                "tool_calls_executed": tool_calls_executed,
                                "message": "",
                                "failure_reason": reason,
                            }
                        except RuntimeError as exc:
                            reason = f"Workspace or sandbox failure: {type(exc).__name__}: {exc}"
                            return {
                                "status": "failed",
                                "iterations_used": step,
                                "tool_calls_executed": tool_calls_executed,
                                "message": "",
                                "failure_reason": reason,
                            }
                        except Exception as exc:
                            result = {
                                "status": "tool_error",
                                "message": f"{type(exc).__name__}: {exc}",
                            }

                        if tool_name in {"run_command", "run_tests"}:
                            after_snapshot = _workspace_snapshot(project_root)
                            result_status_for_history = result.get("status") if isinstance(result, dict) else "unknown"
                            tool_call_history[signature] = {
                                "snapshot": after_snapshot,
                                "status": result_status_for_history,
                                "successful_validation": _is_successful_verification_tool_call(tool_name, tool_args, result),
                            }

                result_status = result.get("status") if isinstance(result, dict) else None
                result_text = _tool_result_text(result)

                if result_status in {"security_rejection", "sandbox_failure"}:
                    return {
                        "status": "failed",
                        "iterations_used": step,
                        "tool_calls_executed": tool_calls_executed,
                        "message": "",
                        "failure_reason": result_text[:2000],
                    }

                is_error = (
                    result_status in {"process_failure", "timeout", "invalid_command", "failed", "tool_error"}
                    or (isinstance(result, str) and result.startswith("ERROR:"))
                )

                if is_error:
                    pending_error = result_text
                    if result_text == previous_error:
                        repeated_error_count += 1
                    else:
                        previous_error = result_text
                        repeated_error_count = 1

                    if repeated_error_count >= 3:
                        return {
                            "status": "failed",
                            "iterations_used": step,
                            "tool_calls_executed": tool_calls_executed,
                            "message": "",
                            "failure_reason": "The same tool error occurred three times. Stopping to prevent a repeated failure loop: " + result_text[:1500],
                        }
                else:
                    if tool_name in {"create_file", "edit_file", "delete_file"}:
                        pending_error = None
                        previous_error = None
                        repeated_error_count = 0
                    elif tool_name == "run_command" and result_status == "process_success":
                        pending_error = None
                        previous_error = None
                        repeated_error_count = 0
                    elif tool_name == "run_tests" and result_status == "passed":
                        pending_error = None
                        previous_error = None
                        repeated_error_count = 0

                print(f"[RESULT] {short_tool_result(result_text)}")
                messages.append(ToolMessage(content=result_text, tool_call_id=tool_id))

        failure_reason = "Maximum tool iterations reached."
        if pending_error:
            failure_reason += " Last unresolved tool error: " + pending_error[:1500]
        return {
            "status": "iteration_limit_reached",
            "iterations_used": max_steps,
            "tool_calls_executed": tool_calls_executed,
            "message": "Agent stopped because the maximum tool steps were reached.",
            "failure_reason": failure_reason,
        }


# ==========================================================
# PLANNER
# ==========================================================

def planner_node(state: State):

    print("\n" + "=" * 60)
    print("[PLANNER] Analyzing requirement...")
    print("=" * 60)

    prompt = f"""
You are the Planner Agent of an autonomous software engineer.

User requirement:
{state["requirement"]}

Analyze the requirement and create a practical development plan.

You MUST return ONLY valid JSON.

Use exactly this structure:

{{
    "project_type": "string",
    "description": "string",
    "features": ["string"],
    "files": ["string"],
    "database_required": true,
    "technology": ["string"],
    "steps": ["string"]
}}

Rules:

- database_required must be true only when persistent database storage
  is actually required.
- Do not invent unnecessary technologies.
- Keep the plan realistic.
- Files should be actual project files.
- Do not write markdown.
- Do not include anything outside the JSON object.
"""

    plan = invoke_json_with_validation(
        llm,
        [
            SystemMessage(
                content=(
                    "You are a precise software "
                    "architecture planner."
                )
            ),
            HumanMessage(
                content=prompt
            ),
        ],
        validate_planner_response,
    )

    database_required = plan["database_required"]

    print(
        f"[PLANNER] Project type: "
        f"{plan.get('project_type', 'Unknown')}"
    )

    print(
        f"[PLANNER] Database required: "
        f"{database_required}"
    )

    print(
        "[PLANNER] Plan created successfully."
    )

    return {
        "plan": plan,
        "database_required": database_required,
        "status": "planned",
    }


# ==========================================================
# DATABASE
# ==========================================================

def database_node(state: State):

    print("\n" + "=" * 60)
    print("[DATABASE AGENT] Designing database...")
    print("=" * 60)

    prompt = f"""
You are the Database Agent of an autonomous software engineer.

Requirement:
{state["requirement"]}

Software plan:
{json.dumps(state["plan"], indent=2)}

Design only the database schema required by this project.

Return ONLY valid JSON

Use this structure:

{{
    "database": "postgresql",
    "tables": [
        {{
            "name": "table_name",
            "columns": [
                {{
                    "name": "id",
                    "type": "integer",
                    "primary_key": true,
                    "nullable": false
                }}
            ]
        }}
    ],
    "relationships": []
}}

Rules:

- Keep the schema minimal.
- Do not add unnecessary tables.
- Use PostgreSQL-compatible types.
- relationships must describe foreign-key relationships.
- Do not include markdown.
"""

    schema = invoke_json_with_validation(
        llm,
        [
            SystemMessage(
                content=(
                    "You are a careful database "
                    "architect."
                )
            ),
            HumanMessage(
                content=prompt
            ),
        ],
        validate_database_response,
    )

    # Persist the schema using a normal deterministic tool.
    with project_workspace(state["project_root"]):
        result = create_file.invoke(
            {
                "path": "database/schema.json",
                "content": json.dumps(
                    schema,
                    indent=2
                ),
            }
        )

    print(
        f"[DATABASE AGENT] {result}"
    )

    return {
        "database_schema": schema,
        "status": "database_ready",
    }


# ==========================================================
# CODING AGENT
# ==========================================================

def coding_node(state: State):

    print("\n" + "=" * 60)
    print("[CODING AGENT] Starting autonomous development...")
    print("=" * 60)

    system_prompt = """
You are the Coding Agent of an autonomous software engineer.

You are responsible for actually creating and modifying
the project inside the workspace.

You have real tools. USE THEM.

Available tools:
- create_file
- read_file
- edit_file
- delete_file
- list_files
- run_command (pass argv as a list of strings)
- run_tests

Important rules:

1. Before creating or modifying files, call list_files to inspect the existing project structure.
2. Read an existing file with read_file before deciding whether it needs changes.
3. Use create_file only for genuinely new files.
4. Use edit_file for existing files that need changes.
5. If create_file returns FILE_ALREADY_EXISTS, preserve the file, read it, and continue with edit_file or leave it unchanged.
6. Never recreate or delete an existing file merely because it already exists.
7. Keep the implementation consistent across all files.
8. Do not create unnecessary files.
9. Do not finish until the requested implementation is actually created.
10. Use run_command with {"argv": ["python", "-m", "pytest", "-q"]}. Do not use cmd or command keys. The runtime also normalizes legacy cmd/command arguments if the model emits them.
11. Do not use shell syntax such as &&, |, ;, >, or 2>&1. Run separate commands in separate tool calls.
12. The outer Testing node performs official validation. Do not claim success merely because code was generated.
13. Do not run pip install, uv pip install, apt, or any package-install command. Do not modify the host environment.
14. If pytest is unavailable, use the standard-library command: python -m unittest discover -q. Do not try to install pytest.
15. After a test command passes, do not repeat the same test command unless project source files have changed. Provide the final summary instead.
16. Do not repeat successful commands just to confirm their result.

TESTING REQUIREMENTS:

1. For every Python project, create functional test files named test_*.py.
2. Test the core features and important edge cases.
3. For CRUD applications, test create, read, update, and delete operations.
4. Test the application's actual intended launch behavior.
5. Do not consider development complete just because the source code compiles.
6. Prefer pytest when already installed; otherwise use unittest from the Python standard library.
7. Never install missing packages or change the host Python environment.
8. Run the test suite once. If it passes and no further code changes are needed, stop and summarize.

Your final response should be a short summary of what you actually did.
"""

    with project_workspace(state["project_root"]):
        existing_files = list_files.invoke({})

    user_prompt = f"""
Build this software project.

EXISTING PROJECT FILES:
{existing_files}

Inspect existing files before creating or editing any files.

USER REQUIREMENT:
{state["requirement"]}

PLAN:
{json.dumps(state["plan"], indent=2)}

DATABASE REQUIRED:
{state["database_required"]}

DATABASE SCHEMA:
{json.dumps(state["database_schema"], indent=2)}

Start working on the actual files now.
"""

    with project_workspace(state["project_root"]):
        before_snapshot = _workspace_snapshot(state["project_root"])
        result = run_tool_agent(
            llm,
            system_prompt,
            user_prompt,
            project_id=state["project_id"],
            project_root=state["project_root"],
            max_steps=20,
        )
        after_snapshot = _workspace_snapshot(state["project_root"])
        files = list_files.invoke({})

    if result["status"] == "completed" and before_snapshot == after_snapshot:
        result = {
            **result,
            "status": "failed",
            "failure_reason": "The coding agent finished without creating or modifying any project files.",
        }

    execution_status = result["status"]
    files_list = (
        files.splitlines()
        if files != "Workspace is empty."
        else []
    )

    if execution_status == "completed":
        print("\n[CODING AGENT] Development completed.")
        status = "coded"
        testing_output = ""
        errors = []
    elif execution_status == "iteration_limit_reached":
        print("\n[CODING AGENT] Development incomplete: iteration limit reached.")
        status = "coding_incomplete"
        testing_output = result["failure_reason"]
        errors = [result["failure_reason"]]
    else:
        print("\n[CODING AGENT] Development failed.")
        status = "coding_failed"
        testing_output = result["failure_reason"]
        errors = [result["failure_reason"]]

    print("\n[FILES]")
    print(files)

    return {
        "files": files_list,
        "coding_execution": result,
        "testing_output": testing_output,
        "testing_passed": False,
        "errors": errors,
        "status": status,
    }

# ==========================================================
# TESTING
# ==========================================================

def testing_node(state: State):

    print("\n" + "=" * 60)
    print("[TESTING] Detecting project and running validation...")
    print("=" * 60)

    with project_workspace(state["project_root"]):
        testing_result = run_tests.invoke({})

    if not isinstance(testing_result, dict):
        testing_result = {
            "status": "failed",
            "adapter": "Unknown",
            "exit_code": None,
            "stdout": "",
            "stderr": str(testing_result),
            "message": "Testing returned an invalid result format.",
            "duration": 0.0,
        }

    status = testing_result.get("status")
    passed = status == "passed"
    unavailable = status == "not_available"

    output = _format_test_output(testing_result)

    print("\n[TESTING RESULT]")

    if passed:
        print("PASSED")
    elif unavailable:
        print("NOT AVAILABLE")
    else:
        print("FAILED")

    print(output)

    if passed or unavailable:
        errors = []
    else:
        errors = [output]

    return {
        "testing_output": output,
        "testing_passed": passed,
        "testing_result": testing_result,
        "errors": errors,
        "status": "tested",
    }


# ==========================================================
# DEBUGGING AGENT
# ==========================================================

def debugging_node(state: State):

    print("\n" + "=" * 60)
    print(
        "[DEBUGGING AGENT] Starting autonomous debugging..."
    )
    print("=" * 60)

    attempt = (
        state.get("debug_attempts", 0)
        + 1
    )

    system_prompt = """
You are the Debugging Agent of an autonomous software engineer.

Your job is to fix the actual project using the available tools.

Available tools:
- create_file
- read_file
- edit_file
- delete_file
- list_files
- run_command (pass argv as a list of strings)
- run_tests

Rules:

1. Read the relevant files before modifying them.
2. Analyze the actual testing error.
3. Find the root cause.
4. Apply the smallest correct fix.
5. Do not rewrite the whole project unnecessarily.
6. Verify that your edits are internally consistent.
7. The outer Testing node will run the official test again.
8. Do not simply explain a fix.
9. ACTUALLY modify the files.
10. Do not finish until you have applied a plausible fix.
11. Use run_command with {"argv": ["python", "-m", "pytest", "-q"]}; never use cmd/command keys or a shell command string.
12. Do not use shell operators; run separate commands in separate tool calls.
"""

    user_prompt = f"""
This project failed testing.

Requirement:
{state["requirement"]}

Testing output:
{state["testing_output"]}

Previous debug attempts:
{state.get("debug_attempts", 0)}

Project files:
{json.dumps(state.get("files", []), indent=2)}

Inspect the relevant files and fix the problem.
"""

    with project_workspace(state["project_root"]):
        before_snapshot = _workspace_snapshot(state["project_root"])
        result = run_tool_agent(
            llm,
            system_prompt,
            user_prompt,
            project_id=state["project_id"],
            project_root=state["project_root"],
            max_steps=15,
        )
        after_snapshot = _workspace_snapshot(state["project_root"])
        files = list_files.invoke({})

    if result["status"] == "completed" and before_snapshot == after_snapshot:
        result = {
            **result,
            "status": "no_changes",
            "failure_reason": "The debugging agent finished without changing any project files.",
        }

    files_list = (
        files.splitlines()
        if files != "Workspace is empty."
        else []
    )

    if result["status"] == "completed":
        print("\n[DEBUGGING AGENT] Debugging attempt completed.")
        status = "debugged"
    elif result["status"] == "iteration_limit_reached":
        print("\n[DEBUGGING AGENT] Debugging incomplete: iteration limit reached.")
        status = "debugging_incomplete"
    else:
        print("\n[DEBUGGING AGENT] Debugging failed.")
        status = "debugging_failed"

    return {
        "debug_attempts": attempt,
        "files": files_list,
        "debugging_execution": result,
        "status": status,
    }