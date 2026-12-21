import subprocess
import sys
import json
import re
import time
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed


def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR         = get_base_dir()
API_CONFIG_PATH  = BASE_DIR / "config" / "api_keys.json"
PROJECTS_DIR     = Path.home() / "Desktop" / "JarvisProjects"

MAX_FIX_ATTEMPTS    = 4
MAX_WRITE_WORKERS    = 6      # files are written concurrently, capped
RATE_LIMIT_RETRIES   = 3      # transient 429s are retried before giving up
RATE_LIMIT_BACKOFF_S = 5      # base backoff, multiplied by attempt number

# Antigravity (Google's agentic coding IDE) runs on Gemini 3 Pro under the
# hood, so we use that same model for both planning and writing here. One
# strong model needs fewer self-fix passes than juggling a flash planner +
# a flash-lite writer, which more than offsets the per-call cost.
# Auth uses a dedicated "code_api_key" (same config file as gemini_api_key)
# so dev-agent traffic never competes with / drains the main assistant key.
MODEL_NAME = "antigravity"

# Precompiled once instead of on every call.
_CODE_FENCE_OPEN  = re.compile(r"^```[a-zA-Z]*\n?")
_CODE_FENCE_CLOSE = re.compile(r"\n?```$")
_RATE_LIMIT_RE    = re.compile(r"429|quota", re.IGNORECASE)
_ERROR_SIGNAL_RE  = re.compile(
    r"error|exception|traceback|syntaxerror|nameerror|typeerror|importerror|stderr|failed",
    re.IGNORECASE,
)

_config_lock  = threading.Lock()
_model_lock   = threading.Lock()
_log_lock     = threading.Lock()
_CONFIG_CACHE: dict | None = None
_MODEL_CACHE: dict = {}


class RateLimitError(Exception):
    pass


def _load_config() -> dict:
    """Read api_keys.json once per process instead of on every model call."""
    global _CONFIG_CACHE
    if _CONFIG_CACHE is None:
        with _config_lock:
            if _CONFIG_CACHE is None:
                with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
                    _CONFIG_CACHE = json.load(f)
    return _CONFIG_CACHE


def _get_api_key() -> str:
    return _load_config()["code_api_key"]


def _get_model(model_name: str = MODEL_NAME):
    """Cached, thread-safe model handle — authenticate only once per process."""
    if model_name not in _MODEL_CACHE:
        with _model_lock:
            if model_name not in _MODEL_CACHE:
                import google.generativeai as genai
                genai.configure(api_key=_get_api_key())
                _MODEL_CACHE[model_name] = genai.GenerativeModel(
                    model_name,
                    generation_config={
                        "temperature": 0.2,  # deterministic code -> fewer fix loops
                    },
                )
    return _MODEL_CACHE[model_name]


def _clean_code(text: str) -> str:
    text = text.strip()
    text = _CODE_FENCE_OPEN.sub("", text)
    text = _CODE_FENCE_CLOSE.sub("", text)
    return text.strip()


# JSON payloads come back fenced exactly like code, so reuse the same cleaner
# instead of maintaining a byte-for-byte duplicate function.
_clean_json = _clean_code


def _is_rate_limit(error: Exception) -> bool:
    return bool(_RATE_LIMIT_RE.search(str(error)))


def _get_interpreter(path: Path) -> list[str] | None:
    return {
        ".py":  [sys.executable],
        ".js":  ["node"],
        ".ts":  ["ts-node"],
        ".sh":  ["bash"],
        ".ps1": ["powershell", "-File"],
        ".rb":  ["ruby"],
        ".php": ["php"],
    }.get(path.suffix.lower())


def _has_error(output: str) -> bool:
    low = output.lower()
    if "timed out" in low:
        return False
    return bool(_ERROR_SIGNAL_RE.search(low))


def _identify_error_file(error_output: str, project_files: list[str]) -> str | None:
    """Try to find which file caused the error from traceback. Returns filename or None."""
    for line in error_output.splitlines():
        for f in project_files:
            if Path(f).name in line or f in line:
                return f
    return None


def _call_with_retry(model, prompt: str):
    """generate_content with exponential-ish backoff on transient rate limits."""
    last_err: Exception | None = None
    for attempt in range(1, RATE_LIMIT_RETRIES + 1):
        try:
            return model.generate_content(prompt)
        except Exception as e:
            if _is_rate_limit(e):
                last_err = e
                if attempt < RATE_LIMIT_RETRIES:
                    time.sleep(RATE_LIMIT_BACKOFF_S * attempt)
                    continue
                raise RateLimitError(str(last_err))
            raise
    raise RateLimitError(str(last_err))


def _plan_project(description: str, language: str) -> dict:
    """
    Ask Gemini to plan the full project structure.

    Returns:
    {
        "project_name": "my_app",
        "entry_point": "main.py",
        "files": [
            {"path": "main.py", "description": "Entry point, starts the app"},
            {"path": "utils/helpers.py", "description": "Utility functions"}
        ],
        "run_command": "python main.py",
        "dependencies": ["requests", "flask"]
    }
    """
    model = _get_model()

    prompt = f"""You are a senior software architect.
Plan the complete file structure for the following project.

Language: {language}
Description: {description}

Return ONLY a valid JSON object with this exact structure:
{{
  "project_name": "short_snake_case_name",
  "entry_point": "main.py",
  "files": [
    {{"path": "main.py", "description": "what this file does"}},
    {{"path": "utils/helpers.py", "description": "what this file does"}}
  ],
  "run_command": "python main.py",
  "dependencies": ["package1", "package2"]
}}

Rules:
- Keep it simple. Only include files that are truly necessary.
- No explanation, no markdown, no backticks. Pure JSON only.
- Entry point must be one of the files listed.
- Use relative paths only.

JSON:"""

    response = _call_with_retry(model, prompt)
    try:
        raw = _clean_json(response.text)
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"Planner returned invalid JSON: {e}\nRaw: {response.text[:300]}")


def _write_file(
    file_path: str,
    file_description: str,
    project_description: str,
    all_files: list[dict],
    language: str,
    project_dir: Path,
) -> str:
    """Write one file. Returns the generated code. Safe to call from a worker thread."""
    model = _get_model()

    file_list = "\n".join(f"  - {f['path']}: {f['description']}" for f in all_files)

    prompt = f"""You are an expert {language} developer.
Write the code for ONE specific file in a larger project.

Project goal: {project_description}

All files in this project:
{file_list}

Now write ONLY the file: {file_path}
Purpose of this file: {file_description}

Rules:
- Output ONLY the code for this file. No explanation, no markdown, no backticks.
- Import from other project files using relative imports where needed.
- Add helpful inline comments.
- Handle errors properly.
- Use modern best practices.

Code for {file_path}:"""

    response = _call_with_retry(model, prompt)
    code = _clean_code(response.text)

    full_path = project_dir / file_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_text(code, encoding="utf-8")

    return code


def _write_files_concurrently(
    files: list[dict],
    description: str,
    language: str,
    project_dir: Path,
    log,
) -> tuple[dict[str, str], bool]:
    """
    Write every planned file in parallel (each file is an independent API
    call), instead of one-at-a-time. Returns (file_codes, rate_limited).
    """
    file_codes: dict[str, str] = {}
    valid_files = [f for f in files if f.get("path")]
    if not valid_files:
        return file_codes, False

    max_workers = min(MAX_WRITE_WORKERS, len(valid_files))
    rate_limited = False

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_path = {
            pool.submit(
                _write_file,
                f["path"], f.get("description", ""),
                description, files, language, project_dir,
            ): f["path"]
            for f in valid_files
        }

        for future in as_completed(future_to_path):
            path = future_to_path[future]
            try:
                file_codes[path] = future.result()
                log(f"✅ Written: {path}")
            except RateLimitError:
                rate_limited = True
                for f in future_to_path:
                    f.cancel()
                break
            except Exception as e:
                log(f"⚠️ Failed to write {path}: {e}")

    return file_codes, rate_limited


def _install_dependencies(dependencies: list[str], project_dir: Path) -> str:
    if not dependencies:
        return "No dependencies to install."

    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install"] + dependencies,
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=120, cwd=str(project_dir),
        )
        if result.returncode == 0:
            return f"📦 Installed: {', '.join(dependencies)}"
        return f"📦 Install warning: {result.stderr[:200]}"
    except subprocess.TimeoutExpired:
        return "📦 Dependency install timed out."
    except Exception as e:
        return f"📦 Install error: {e}"


def _open_vscode(project_dir: Path) -> bool:
    vscode_paths = [
        "code",
        r"C:\Users\{}\AppData\Local\Programs\Microsoft VS Code\bin\code.cmd".format(
            Path.home().name
        ),
    ]
    for cmd in vscode_paths:
        try:
            subprocess.Popen(
                [cmd, str(project_dir)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=True,
            )
            print(f"[DevAgent] 💻 VSCode opened: {project_dir}")
            return True
        except Exception:
            continue
    print("[DevAgent] ⚠️ VSCode not found.")
    return False


def _run_project(run_command: str, project_dir: Path, timeout: int = 30) -> str:
    """Run the project entry point, return output."""
    print(f"[DevAgent] 🚀 Running: {run_command}")

    try:
        parts = run_command.split()
        if parts[0] == "python":
            parts[0] = sys.executable

        result = subprocess.run(
            parts,
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=timeout, cwd=str(project_dir),
        )

        output = result.stdout.strip()
        error  = result.stderr.strip()

        parts_out = []
        if output: parts_out.append(f"Output:\n{output}")
        if error:  parts_out.append(f"Stderr:\n{error}")
        return "\n\n".join(parts_out) if parts_out else "Ran with no output."

    except subprocess.TimeoutExpired:
        return f"Timed out after {timeout}s. (Long-running app may be working fine.)"
    except FileNotFoundError as e:
        return f"Command not found: {e}"
    except Exception as e:
        return f"Run error: {e}"


def _fix_file(
    file_path: str,
    current_code: str,
    error_output: str,
    project_description: str,
    all_files: list[dict],
    language: str,
    project_dir: Path,
) -> str:
    """Ask Gemini to fix a specific file based on error output."""
    model = _get_model()

    file_list = "\n".join(f"  - {f['path']}: {f['description']}" for f in all_files)

    prompt = f"""You are an expert {language} debugger.
Fix the file below. It caused an error when the project was run.

Project goal: {project_description}

All files in this project:
{file_list}

File to fix: {file_path}

Error output:
{error_output[:3000]}

Current code:
{current_code}

Return ONLY the fixed code — no explanation, no markdown, no backticks.

Fixed code:"""

    response = _call_with_retry(model, prompt)
    fixed = _clean_code(response.text)

    full_path = project_dir / file_path
    full_path.write_text(fixed, encoding="utf-8")

    print(f"[DevAgent] 🔧 Fixed: {file_path}")
    return fixed


def _build_project(
    description: str,
    language: str,
    project_name: str,
    timeout: int,
    speak=None,
    player=None,
) -> str:
    """
    Full build loop:
    Plan → Write files (in parallel) → Install deps + Open VSCode (in parallel)
    → Run → Fix loop
    """
    t_start = time.monotonic()

    def log(msg: str):
        with _log_lock:
            print(f"[DevAgent] {msg}")
            if player:
                player.write_log(f"[DevAgent] {msg}")

    log("Planning project structure...")
    try:
        plan = _plan_project(description, language)
    except RateLimitError:
        msg = "You have reached the rate limit, sir. Please try again shortly."
        if speak: speak(msg)
        return msg
    except ValueError as e:
        msg = f"Planning failed: {e}"
        if speak: speak(msg)
        return msg

    proj_name = project_name or plan.get("project_name", "jarvis_project")
    proj_name = re.sub(r"[^\w\-]", "_", proj_name)
    project_dir = PROJECTS_DIR / proj_name
    project_dir.mkdir(parents=True, exist_ok=True)

    files        = plan.get("files", [])
    entry_point  = plan.get("entry_point", "main.py")
    run_command  = plan.get("run_command", f"python {entry_point}")
    dependencies = plan.get("dependencies", [])

    log(f"Project: {proj_name} | Files: {len(files)} | Entry: {entry_point}")

    # Write every file concurrently — each write is an independent API call,
    # so there's no reason to serialize them like the original loop did.
    log(f"Writing {len(files)} file(s) in parallel...")
    file_codes, rate_limited = _write_files_concurrently(
        files, description, language, project_dir, log
    )

    if rate_limited:
        msg = "You have reached the rate limit, sir. Please try again shortly."
        if speak: speak(msg)
        return msg

    if not file_codes:
        msg = "I could not write any files for this project, sir."
        if speak: speak(msg)
        return msg

    # Dependency install (I/O + network bound) and opening VSCode are
    # independent of each other — run them concurrently. We only need to
    # block on the install finishing before we try to run the project.
    dep_thread = None
    if dependencies:
        log(f"Installing dependencies: {dependencies}")
        dep_thread = threading.Thread(
            target=lambda: log(_install_dependencies(dependencies, project_dir)),
            daemon=True,
        )
        dep_thread.start()

    threading.Thread(target=_open_vscode, args=(project_dir,), daemon=True).start()

    if dep_thread:
        dep_thread.join()

    last_output = ""
    for attempt in range(1, MAX_FIX_ATTEMPTS + 1):
        log(f"Running project (attempt {attempt}/{MAX_FIX_ATTEMPTS})...")

        last_output = _run_project(run_command, project_dir, timeout)
        log(f"Output: {last_output[:150]}")

        if not _has_error(last_output):
            elapsed = time.monotonic() - t_start
            msg = (
                f"Project '{proj_name}' is working, sir. "
                f"Built in {attempt} attempt{'s' if attempt > 1 else ''} "
                f"({elapsed:.1f}s total). Opened in VSCode at {project_dir}."
            )
            if speak: speak(msg)
            return f"{msg}\n\nOutput:\n{last_output}"

        if attempt == MAX_FIX_ATTEMPTS:
            break

        error_file = _identify_error_file(last_output, list(file_codes.keys()))
        if not error_file:
            error_file = entry_point

        log(f"Error in '{error_file}', fixing...")

        try:
            fixed = _fix_file(
                error_file,
                file_codes.get(error_file, ""),
                last_output,
                description,
                files,
                language,
                project_dir,
            )
            file_codes[error_file] = fixed
        except RateLimitError:
            msg = "You have reached the rate limit, sir. Please try again shortly."
            if speak: speak(msg)
            return msg
        except Exception as e:
            log(f"Fix failed: {e}")

    msg = (
        f"I was unable to get '{proj_name}' working after {MAX_FIX_ATTEMPTS} attempts, sir. "
        f"The project is saved at {project_dir} — you can open it in VSCode and check manually."
    )
    if speak: speak(msg)
    return f"{msg}\n\nLast error:\n{last_output[:500]}"


def dev_agent(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
    speak=None,
) -> str:
    """
    Called from main.py.

    parameters:
        description  : What the project should do (required)
        language     : Programming language (default: python)
        project_name : Optional folder name (auto-generated if not given)
        timeout      : Run timeout in seconds (default: 30)
    """
    p            = parameters or {}
    description  = p.get("description", "").strip()
    language     = p.get("language", "python").strip()
    project_name = p.get("project_name", "").strip()
    timeout      = int(p.get("timeout", 30))

    if not description:
        return "Please describe the project you want me to build, sir."

    return _build_project(
        description  = description,
        language     = language,
        project_name = project_name,
        timeout      = timeout,
        speak        = speak,
        player       = player,
    )