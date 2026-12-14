from contextvars import ContextVar
from contextlib import contextmanager

from langchain_core.tools import tool

from pathlib import Path
import subprocess
import json
import os
import shutil
import signal
import tempfile
import time
import re

ROOT_WORKSPACE = (
    Path(__file__).resolve().parents[1] / "workspace"
).resolve()

_ACTIVE_PROJECT_ROOT: ContextVar[Path | None] = ContextVar(
    "active_project_root",
    default=None,
)


class WorkspaceSecurityError(PermissionError):
    """Raised when a tool attempts to access outside its project workspace."""


def _validate_project_id(project_id: str) -> str:
    if (
        not project_id
        or Path(project_id).name != project_id
        or project_id in {".", ".."}
    ):
        raise ValueError("Invalid project ID.")

    return project_id


def initialize_project_workspace(project_id: str) -> Path:
    project_id = _validate_project_id(project_id)

    project_dir = (
        ROOT_WORKSPACE / project_id
    ).resolve()

    try:
        project_dir.relative_to(ROOT_WORKSPACE)
    except ValueError:
        raise ValueError("Project path is outside the workspace.")

    try:
        ROOT_WORKSPACE.mkdir(parents=True, exist_ok=True)
        project_dir.mkdir(parents=False, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(
            f"Workspace initialization failed: {type(exc).__name__}: {exc.strerror or exc}"
        ) from exc

    if not project_dir.is_dir():
        raise RuntimeError("Workspace initialization failed: project path is not a directory.")

    return project_dir


def activate_project_workspace(project_root: str | Path) -> object:
    project_dir = Path(project_root).expanduser().resolve()

    try:
        project_dir.relative_to(ROOT_WORKSPACE)
    except ValueError:
        raise ValueError("Project path is outside the workspace.")

    if not project_dir.is_dir():
        raise RuntimeError("Project workspace is not initialized.")

    return _ACTIVE_PROJECT_ROOT.set(project_dir)


def reset_project_workspace(token: object) -> None:
    _ACTIVE_PROJECT_ROOT.reset(token)


def set_project_workspace(project_id: str) -> Path:
    project_dir = initialize_project_workspace(project_id)
    activate_project_workspace(project_dir)
    return project_dir


def get_current_workspace() -> Path:
    project_dir = _ACTIVE_PROJECT_ROOT.get()

    if project_dir is None:
        raise RuntimeError("Project workspace has not been activated.")

    if not project_dir.is_dir():
        raise RuntimeError("Project workspace is not initialized.")

    return project_dir

def safe_path(path:str) -> Path:
    project_root = get_current_workspace()
    target = (project_root/path).resolve()
    
    try:
        target.relative_to(project_root)
    except ValueError:
        raise WorkspaceSecurityError(
            "Access outside the current project workspace is not allowed."
        )
    
    return target

@tool
def create_file(path: str, content: str) -> str:
    """Create a new file inside the current project workspace."""

    target = safe_path(path)

    if target.exists():
        return (
            f"FILE_ALREADY_EXISTS: {path}. "
            "The existing file was preserved. Use read_file to inspect it, "
            "then use edit_file if modifications are needed. Do not call create_file again for this path."
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")

    return f"Created: {path}"

@tool
def read_file(path: str) -> str:
    """Read an existing file from the current project workspace."""

    target = safe_path(path)

    if not target.exists():
        return f"ERROR: File does not exist: {path}"

    if not target.is_file():
        return f"ERROR: Not a file: {path}"

    try:
        return target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return f"ERROR: File is not valid UTF-8 text: {path}"
    

@tool
def edit_file(
    path: str,
    old_text: str,
    new_text: str,
) -> str:
    """Replace one exact piece of text inside an existing file."""

    target = safe_path(path)

    if not target.exists():
        return f"ERROR: File does not exist: {path}"

    if not target.is_file():
        return f"ERROR: Not a file: {path}"

    content = target.read_text(encoding="utf-8")

    if old_text not in content:
        return "ERROR: old_text was not found in the file."

    updated_content = content.replace(
        old_text,
        new_text,
        1,
    )

    target.write_text(
        updated_content,
        encoding="utf-8",
    )

    return f"Updated: {path}"

@tool
def delete_file(path: str) -> str:
    """Delete a file from the current project workspace."""

    target = safe_path(path)

    if not target.exists():
        return f"ERROR: File does not exist: {path}"

    if target.is_dir():
        return "ERROR: Directory deletion is not allowed."

    target.unlink()

    return f"Deleted: {path}"

@tool
def list_files() -> str:
    """List all files inside the current project workspace."""

    workspace = get_current_workspace()

    files = []

    for path in workspace.rglob("*"):
        if path.is_file():
            files.append(
                str(path.relative_to(workspace))
            )

    if not files:
        return "Workspace is empty."

    return "\n".join(sorted(files))

SHELL_OPERATOR_TOKENS = {
    "&&", "||", "|", ";", ">", ">>", "<", "<<",
    "2>&1", "1>&2", "2>", "2>>", "1>", "1>>",
}


def _validate_command_args(args: list[str]) -> tuple[bool, str]:
    if not isinstance(args, list) or not args:
        return False, "Command argv must be a non-empty list of strings."

    if any(not isinstance(arg, str) for arg in args):
        return False, "Every command argument must be a string."

    if any("\x00" in arg for arg in args):
        return False, "Null bytes are not allowed in command arguments."

    if not args[0].strip():
        return False, "Command executable cannot be empty."

    executable_token = args[0]
    executable = Path(executable_token).name

    if executable_token.startswith("/") or "\\" in executable_token:
        return False, "Use a workspace-relative executable path or executable name."
    if executable_token == ".." or "../" in executable_token or "/../" in executable_token:
        return False, "Parent-directory executable paths are not allowed."

    blocked_commands = {
        "sudo", "shutdown", "reboot", "mkfs", "dd",
        "sh", "bash", "dash", "zsh",
    }
    if executable in blocked_commands:
        return False, f"Command is not allowed: {executable}"

    for arg in args[1:]:
        if arg in SHELL_OPERATOR_TOKENS:
            return False, (
                f"Shell operator '{arg}' is not supported. "
                "Pass one executable and its arguments only; run separate commands separately."
            )
        if arg.startswith("/"):
            return False, "Absolute paths are not allowed in command arguments."
        if arg == ".." or "../" in arg or "/../" in arg:
            return False, "Parent-directory paths are not allowed."

    return True, ""


MAX_OUTPUT_BYTES = 1024 * 1024


def _java_runtime_paths() -> dict[str, Path] | None:
    java = shutil.which("java")
    javac = shutil.which("javac")

    if not java or not javac:
        return None

    java_path = Path(java).resolve()
    javac_path = Path(javac).resolve()

    if java_path.parent != javac_path.parent:
        return None

    java_home = java_path.parent.parent
    java_bin = java_path.parent

    if not java_path.is_file() or not javac_path.is_file():
        return None
    if not java_home.is_dir():
        return None

    version_match = re.search(r"java-(\d+)-openjdk", java_home.name)
    security_dir = None
    if version_match:
        candidate = Path("/etc") / f"java-{version_match.group(1)}-openjdk"
        if candidate.is_dir():
            security_dir = candidate

    return {
        "java": java_path,
        "javac": javac_path,
        "java_home": java_home,
        "java_bin": java_bin,
        "java_security": security_dir,
    }


def _sandbox_command(command: list[str]) -> list[str]:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise RuntimeError(
            "OS-level sandbox unavailable: bubblewrap is required. "
            "Generated commands are disabled until it is available."
        )

    workspace = get_current_workspace()

    args = [
        bwrap,
        "--unshare-all",
        "--unshare-net",
        "--die-with-parent",
        "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/lib", "/lib",
        "--ro-bind", "/lib64", "/lib64",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--bind", str(workspace), "/workspace",
        "--dir", "/tools",
    ]

    if Path("/bin").exists():
        args.extend(["--ro-bind", "/bin", "/bin"])

    node = shutil.which("node")
    npm = shutil.which("npm")
    if node and npm:
        node_dir = Path(node).resolve().parent
        if node_dir.is_dir():
            args.extend([
                "--dir", "/tools/node",
                "--ro-bind", str(node_dir), "/tools/node/bin",
            ])

    java_paths = _java_runtime_paths()
    if java_paths:
        args.extend([
            "--dir", "/tools/java",
            "--ro-bind", str(java_paths["java_home"]), "/tools/java",
        ])

        security_dir = java_paths.get("java_security")
        if security_dir:
            args.extend([
                "--dir", "/etc",
                "--ro-bind", str(security_dir), str(security_dir),
            ])

    isolated_command = list(command)
    if java_paths and isolated_command:
        executable = Path(isolated_command[0]).name
        if executable == "java":
            isolated_command[0] = "/tools/java/bin/java"
        elif executable == "javac":
            isolated_command[0] = "/tools/java/bin/javac"

    args.extend([
        "--clearenv",
        "--setenv", "HOME", "/tmp",
        "--setenv", "PATH", "/tools/java/bin:/tools/node/bin:/usr/bin:/bin",
        "--setenv", "JAVA_HOME", "/tools/java" if java_paths else "/nonexistent",
        "--setenv", "LANG", "C.UTF-8",
        "--setenv", "LC_ALL", "C.UTF-8",
        "--chdir", "/workspace",
        *isolated_command,
    ])

    return args


def _read_limited(stream, limit: int = MAX_OUTPUT_BYTES) -> str:
    stream.seek(0)
    data = stream.read(limit)
    truncated = stream.read(1)

    text = data.decode("utf-8", errors="replace")
    if truncated:
        text += "\n[OUTPUT TRUNCATED]"

    return text


def _execute_sandboxed_command_result(command: list[str], timeout: int) -> dict:
    valid, error = _validate_command_args(command)
    if not valid:
        status = "security_rejection" if (
            "not allowed" in error or "Absolute paths" in error or "Parent-directory" in error
        ) else "invalid_command"
        return {
            "status": status,
            "exit_code": None,
            "stdout": "",
            "stderr": error,
            "message": error,
            "duration": 0.0,
            "timed_out": False,
        }

    started = time.perf_counter()

    try:
        sandbox_command = _sandbox_command(command)
        with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
            process = subprocess.Popen(
                sandbox_command,
                cwd=str(get_current_workspace()),
                stdin=subprocess.DEVNULL,
                stdout=stdout_file,
                stderr=stderr_file,
                shell=False,
                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
                start_new_session=True,
            )

            try:
                process.wait(timeout=timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except Exception:
                    process.kill()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

            stdout_file.flush()
            stderr_file.flush()
            stdout = _read_limited(stdout_file)
            stderr = _read_limited(stderr_file)

        duration = round(time.perf_counter() - started, 3)
        if timed_out:
            message = f"Command timed out after {timeout} seconds."
            return {
                "status": "timeout",
                "exit_code": None,
                "stdout": stdout,
                "stderr": stderr,
                "message": message,
                "duration": duration,
                "timed_out": True,
            }

        stderr_lower = stderr.lower()
        sandbox_startup_failed = any(
            marker in stderr_lower
            for marker in (
                "bwrap: creating new namespace",
                "bwrap: no permissions to create a namespace",
                "bwrap: setting up uid map",
                "bwrap: loopback: failed rtm_newaddr",
                "bwrap: failed rtm_newaddr",
            )
        )
        if sandbox_startup_failed:
            status = "sandbox_failure"
            message = "Bubblewrap could not initialize the sandbox. No host fallback was attempted."
        else:
            status = "process_success" if process.returncode == 0 else "process_failure"
            message = "" if process.returncode == 0 else "Command returned a non-zero exit code."
        return {
            "status": status,
            "exit_code": process.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "message": message,
            "duration": duration,
            "timed_out": False,
        }

    except RuntimeError as exc:
        duration = round(time.perf_counter() - started, 3)
        message = f"Sandbox failure: {type(exc).__name__}: {exc}"
        return {
            "status": "sandbox_failure",
            "exit_code": None,
            "stdout": "",
            "stderr": message,
            "message": message,
            "duration": duration,
            "timed_out": False,
        }

    except Exception as exc:
        duration = round(time.perf_counter() - started, 3)
        message = f"Command execution infrastructure failure: {type(exc).__name__}: {exc}"
        return {
            "status": "sandbox_failure",
            "exit_code": None,
            "stdout": "",
            "stderr": message,
            "message": message,
            "duration": duration,
            "timed_out": False,
        }


def _execute_sandboxed_command(command: list[str], timeout: int) -> str:
    result = _execute_sandboxed_command_result(command, timeout)

    if result["timed_out"]:
        details = ""
        if result["stdout"]:
            details += result["stdout"]
        if result["stderr"]:
            details += ("\nSTDERR:\n" if details else "STDERR:\n") + result["stderr"]
        return (result["message"] + ("\n" + details if details else "")).strip()

    if result["exit_code"] is None:
        return result["message"]

    output = result["stdout"]
    if result["stderr"]:
        output += ("\nSTDERR:\n" if output else "STDERR:\n") + result["stderr"]

    output = output.strip()
    if output:
        return f"{output}\nEXIT_CODE: {result['exit_code']}"
    return f"EXIT_CODE: {result['exit_code']}"


@tool
def run_command(argv: list[str]) -> dict:
    """Run one executable with an argv list inside the isolated project sandbox."""
    return _execute_sandboxed_command_result(argv, timeout=60)


def _run_command(
    command: list[str],
    timeout: int = 60,
) -> str:
    return _execute_sandboxed_command(command, timeout)



def _test_result(status: str, adapter: str, exit_code, stdout: str = "", stderr: str = "", message: str = "", duration: float = 0.0, **extra) -> dict:
    result = {
        "status": status,
        "adapter": adapter,
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "message": message,
        "duration": round(duration, 3),
    }
    result.update(extra)
    return result


def _run_command_result(command: list[str], adapter: str, timeout: int = 60) -> dict:
    execution = _execute_sandboxed_command_result(command, timeout)
    exit_code = execution["exit_code"]

    if execution.get("status") == "sandbox_failure":
        return _test_result(
            "not_available", adapter, None,
            stdout=execution["stdout"],
            stderr=execution["stderr"],
            message=(
                "Sandbox unavailable: Bubblewrap could not initialize. "
                "Check Ubuntu AppArmor/user-namespace permissions; no host fallback was attempted."
            ),
            duration=execution["duration"],
            execution_status="sandbox_failure",
        )

    if execution["timed_out"]:
        return _test_result("failed", adapter, None, stdout=execution["stdout"], stderr=execution["stderr"], message=execution["message"], duration=execution["duration"], timed_out=True)

    if adapter == "Java" and ("execvp javac" in execution["stderr"] or "execvp java" in execution["stderr"]):
        return _test_result("not_available", adapter, None, stdout=execution["stdout"], stderr=execution["stderr"], message="Java compiler or runtime is unavailable in the sandbox.", duration=execution["duration"])

    if exit_code is None:
        return _test_result("failed", adapter, None, stdout=execution["stdout"], stderr=execution["stderr"], message=execution["message"] or "Command execution failed.", duration=execution["duration"], execution_status=execution.get("status"))

    status = "passed" if exit_code == 0 else "failed"
    message = f"{adapter} test passed." if status == "passed" else f"{adapter} test failed."
    return _test_result(status, adapter, exit_code, stdout=execution["stdout"], stderr=execution["stderr"], message=message, duration=execution["duration"])


def _format_test_output(result: dict) -> str:
    parts = [str(result.get("message", "") or "")]
    stdout = str(result.get("stdout", "")).strip()
    stderr = str(result.get("stderr", "")).strip()
    exit_code = result.get("exit_code")
    if stdout:
        parts.append(stdout)
    if stderr:
        parts.append("STDERR:\n" + stderr)
    if exit_code is not None:
        parts.append(f"EXIT_CODE: {exit_code}")
    return "\n".join(part for part in parts if part).strip()


def _native_compile_and_run(compile_command: list[str], adapter: str, runtime_command: list[str], timeout: int = 30) -> dict:
    if not shutil.which(Path(compile_command[0]).name):
        return _test_result(
            "not_available", adapter, None,
            message=f"Required compiler '{compile_command[0]}' is not installed on the host."
        )
    compile_result = _run_command_result(compile_command, adapter, timeout=60)

    if compile_result["status"] != "passed":
        if compile_result["status"] == "not_available":
            return compile_result
        compile_result["message"] = f"{adapter} compilation failed."
        compile_result["stage"] = "compile"
        compile_result["compile_exit_code"] = compile_result["exit_code"]
        return compile_result

    runtime_result = _run_command_result(runtime_command, adapter, timeout=timeout)
    compile_exit = compile_result["exit_code"]
    runtime_exit = runtime_result["exit_code"]

    stdout = "\n".join(part for part in (compile_result["stdout"], runtime_result["stdout"] ) if part)
    stderr = "\n".join(part for part in (compile_result["stderr"], runtime_result["stderr"] ) if part)
    duration = round(compile_result["duration"] + runtime_result["duration"], 3)

    if runtime_result["status"] == "passed":
        message = f"{adapter} compilation and runtime execution passed."
        status = "passed"
    elif runtime_result.get("timed_out"):
        message = f"{adapter} compilation passed, but runtime execution timed out."
        status = "failed"
    else:
        message = f"{adapter} compiled, but runtime execution failed."
        status = "failed"

    return _test_result(
        status, adapter, runtime_exit,
        stdout=stdout,
        stderr=stderr,
        message=message,
        duration=duration,
        stage="runtime",
        compile_exit_code=compile_exit,
        runtime_exit_code=runtime_exit,
    )


def _find_java_main_class(workspace: Path) -> str | None:
    main_pattern = re.compile(
        r"\b(?:public\s+)?(?:static\s+)?void\s+main\s*"
        r"\(\s*(?:java\.lang\.)?String(?:\s*(?:\[\s*\]|\.\.\.\s*)|\s+\w+)"
    )
    class_pattern = re.compile(r"\b(?:public\s+|abstract\s+|final\s+)*(?:class|enum|record)\s+([A-Za-z_$][\w$]*)")

    for source in sorted(workspace.rglob("*.java")):
        try:
            text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        if not main_pattern.search(text):
            continue

        class_names = class_pattern.findall(text)
        if not class_names:
            continue

        package_match = re.search(r"\bpackage\s+([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*;", text)
        package = package_match.group(1) if package_match else ""

        for class_name in class_names:
            if source.stem == class_name:
                return f"{package}.{class_name}" if package else class_name

        if len(class_names) == 1:
            class_name = class_names[0]
            return f"{package}.{class_name}" if package else class_name

    return None


def _run_structured_tests(workspace: Path) -> dict:
    """Run one applicable test adapter in a disposable project workspace."""
    package_json = workspace / "package.json"
    node_unavailable = None

    if package_json.exists():
        try:
            package = json.loads(package_json.read_text(encoding="utf-8"))
        except Exception as exc:
            return _test_result(
                "failed", "Node.js", None,
                stderr=f"{type(exc).__name__}: {exc}",
                message="Invalid package.json.",
            )

        scripts = package.get("scripts", {})
        if not isinstance(scripts, dict):
            return _test_result(
                "failed", "Node.js", None,
                message="package.json field 'scripts' must be an object.",
            )

        test_script = str(scripts.get("test", "")).strip()
        has_real_test = bool(test_script) and "no test specified" not in test_script.lower()

        if not has_real_test:
            node_unavailable = _test_result(
                "not_available", "Node.js", None,
                message="Node.js project has no real test script.",
            )
        elif not shutil.which("node") or not shutil.which("npm"):
            node_unavailable = _test_result(
                "not_available", "Node.js", None,
                message="Node.js and npm must be installed on the host to run this project's tests.",
            )
        elif not (workspace / "node_modules").is_dir() or (workspace / "node_modules").is_symlink():
            node_unavailable = _test_result(
                "not_available", "Node.js", None,
                message=(
                    "Node.js dependencies are not present as a local node_modules directory. "
                    "Automatic npm installation is disabled because command execution has no network access."
                ),
            )
        else:
            test_result = _run_command_result(["npm", "test"], "Node.js", timeout=180)
            if test_result["status"] != "passed":
                if test_result["status"] != "not_available":
                    test_result["message"] = "npm test failed."
                return test_result

            if "build" in scripts:
                build_result = _run_command_result(["npm", "run", "build"], "Node.js", timeout=180)
                combined_stdout = "\n".join(
                    part for part in (test_result["stdout"], build_result["stdout"]) if part
                )
                combined_stderr = "\n".join(
                    part for part in (test_result["stderr"], build_result["stderr"]) if part
                )
                if build_result["status"] != "passed":
                    if build_result["status"] == "not_available":
                        return build_result
                    return _test_result(
                        "failed", "Node.js", build_result["exit_code"],
                        stdout=combined_stdout,
                        stderr=combined_stderr,
                        message="npm test passed, but npm build failed.",
                    )
                return _test_result(
                    "passed", "Node.js", build_result["exit_code"],
                    stdout=combined_stdout,
                    stderr=combined_stderr,
                    message="npm test and npm build passed.",
                )

            test_result["message"] = "npm test passed."
            return test_result

    files = [path.relative_to(workspace) for path in workspace.rglob("*") if path.is_file()]
    names = {str(path) for path in files}

    python_files = [name for name in names if name.endswith(".py")]
    if python_files:
        has_tests = any(
            Path(name).name.lower().startswith("test_")
            or Path(name).name.lower().endswith("_test.py")
            for name in names
        )
        if has_tests:
            pytest_check = _run_command_result(
                ["python", "-c", "import pytest"], "Python", timeout=30
            )
            if pytest_check["status"] != "passed":
                if pytest_check.get("execution_status") == "sandbox_failure":
                    return pytest_check

                # Fall back to Python's standard-library unittest runner. This
                # avoids unnecessary package installation and works offline.
                unittest_result = _run_command_result(
                    ["python", "-m", "unittest", "discover", "-q"],
                    "Python",
                    timeout=120,
                )
                unittest_output = "\n".join(
                    part for part in (unittest_result.get("stdout", ""), unittest_result.get("stderr", "")) if part
                )
                match = re.search(r"Ran\s+(\d+)\s+tests?", unittest_output)

                if unittest_result["status"] == "passed" and match and int(match.group(1)) > 0:
                    unittest_result["message"] = f"Python unittest tests passed ({match.group(1)} tests)."
                    unittest_result["adapter"] = "Python unittest"
                    return unittest_result

                if unittest_result["status"] == "failed":
                    unittest_result["message"] = "Python unittest tests failed."
                    return unittest_result

                return _test_result(
                    "not_available", "Python", None,
                    stdout=unittest_result.get("stdout", ""),
                    stderr=unittest_output or pytest_check.get("stderr", ""),
                    message=(
                        "pytest is unavailable and unittest discovery found no runnable tests. "
                        "No packages were installed automatically."
                    ),
                    duration=pytest_check.get("duration", 0.0) + unittest_result.get("duration", 0.0),
                )

            return _run_command_result(["python", "-m", "pytest", "-q"], "Python", timeout=120)

        syntax_result = _run_command_result(
            ["python", "-m", "compileall", "-q", "."], "Python", timeout=60
        )
        if syntax_result["status"] != "passed":
            return syntax_result
        return _test_result(
            "not_available", "Python", None,
            stdout=syntax_result["stdout"],
            stderr=syntax_result["stderr"],
            message="Python syntax check passed, but no functional test files were found.",
            duration=syntax_result["duration"],
        )

    cpp_files = [name for name in names if name.endswith(".cpp")]
    if cpp_files:
        return _native_compile_and_run(
            ["g++", *cpp_files, "-o", "program"], "C++", ["./program"], timeout=30
        )

    c_files = [name for name in names if name.endswith(".c")]
    if c_files:
        return _native_compile_and_run(
            ["gcc", *c_files, "-o", "program"], "C", ["./program"], timeout=30
        )

    java_files = [name for name in names if name.endswith(".java")]
    if java_files:
        if not shutil.which("javac") or not shutil.which("java"):
            return _test_result(
                "not_available", "Java", None,
                message="Java compiler and runtime must be installed on the host.",
            )

        compile_result = _run_command_result(["javac", "-d", ".", *java_files], "Java", timeout=60)
        if compile_result["status"] != "passed":
            if compile_result["status"] == "not_available":
                compile_result["stage"] = "runtime"
                compile_result["compile_exit_code"] = compile_result["exit_code"]
                return compile_result
            compile_result["message"] = "Java compilation failed."
            compile_result["stage"] = "compile"
            compile_result["compile_exit_code"] = compile_result["exit_code"]
            return compile_result

        main_class = _find_java_main_class(workspace)
        if main_class is None:
            return _test_result(
                "not_available", "Java", 0,
                stdout=compile_result["stdout"],
                stderr=compile_result["stderr"],
                message="Java compiled, but no executable main entry point was identified.",
                duration=compile_result["duration"],
                stage="entry_point",
                compile_exit_code=compile_result["exit_code"],
                runtime_exit_code=None,
            )

        runtime_check = _run_command_result(["java", "-version"], "Java", timeout=30)
        if runtime_check["status"] != "passed":
            return _test_result(
                "not_available", "Java", None,
                stdout="\n".join(part for part in (compile_result["stdout"], runtime_check["stdout"]) if part),
                stderr="\n".join(part for part in (compile_result["stderr"], runtime_check["stderr"]) if part),
                message="Java compiled, but the Java runtime is unavailable or could not start.",
                duration=compile_result["duration"] + runtime_check["duration"],
                stage="runtime",
                compile_exit_code=compile_result["exit_code"],
                runtime_exit_code=runtime_check["exit_code"],
            )

        runtime_result = _run_command_result(["java", "-cp", ".", main_class], "Java", timeout=30)
        stdout = "\n".join(part for part in (compile_result["stdout"], runtime_result["stdout"]) if part)
        stderr = "\n".join(part for part in (compile_result["stderr"], runtime_result["stderr"]) if part)
        if runtime_result["status"] == "passed":
            status = "passed"
            message = f"Java compilation and runtime execution passed ({main_class})."
        elif runtime_result.get("timed_out"):
            status = "failed"
            message = f"Java compiled, but runtime execution timed out ({main_class})."
        else:
            status = "failed"
            message = f"Java compiled, but runtime execution failed ({main_class})."

        return _test_result(
            status, "Java", runtime_result["exit_code"],
            stdout=stdout,
            stderr=stderr,
            message=message,
            duration=round(compile_result["duration"] + runtime_check["duration"] + runtime_result["duration"], 3),
            stage="runtime",
            compile_exit_code=compile_result["exit_code"],
            runtime_exit_code=runtime_result["exit_code"],
            main_class=main_class,
        )

    html_files = [name for name in names if name.endswith(".html")]
    if html_files:
        return _test_result(
            "not_available", "HTML", None,
            message=(
                f"Found {len(html_files)} HTML file(s), but browser-based functional testing is disabled. "
                "The current Playwright adapter launches a browser outside Bubblewrap; generated pages "
                "must not be executed on the host until browser isolation is implemented."
            ),
        )

    if node_unavailable is not None:
        return node_unavailable

    return _test_result("not_available", "Unknown", None, message="No supported automatic test adapter found.")


@tool
def run_tests() -> dict:
    """
    Run the existing test adapters against a disposable copy.
    The original project workspace is never used as the writable test root.
    """

    original_workspace = get_current_workspace()

    ignored_names = {
        "venv",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        "coverage",
        "htmlcov",
        ".next",
        "out",
    }

    def ignore_generated(directory: str, names: list[str]) -> set[str]:
        return {
            name
            for name in names
            if name in ignored_names
            or name.endswith(".egg-info")
        }

    try:
        with tempfile.TemporaryDirectory(
            prefix="agent-test-",
            dir=str(original_workspace.parent),
        ) as temporary_directory:
            test_workspace = Path(temporary_directory) / "project"

            try:
                shutil.copytree(
                    original_workspace,
                    test_workspace,
                    symlinks=True,
                    ignore=ignore_generated,
                )
            except Exception as exc:
                message = f"Failed to create temporary test workspace: {type(exc).__name__}: {exc}"
                return _test_result("failed", "Unknown", None, stderr=message, message=message)

            with project_workspace(test_workspace):
                try:
                    return _run_structured_tests(test_workspace)
                except Exception as exc:
                    message = f"Test execution failed: {type(exc).__name__}: {exc}"
                    return _test_result("failed", "Unknown", None, stderr=message, message=message)
    except Exception as exc:
        message = f"Temporary test workspace could not be created or cleaned: {type(exc).__name__}: {exc}"
        return _test_result("failed", "Unknown", None, stderr=message, message=message)


TOOLS = [
    create_file,
    read_file,
    edit_file,
    delete_file,
    list_files,
    run_command,
    run_tests,
]

@contextmanager
def project_workspace(project_root: str | Path):
    token = activate_project_workspace(project_root)
    try:
        yield
    finally:
        reset_project_workspace(token)