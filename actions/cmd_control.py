import subprocess
import sys
import json
import re
from datetime import datetime
from pathlib import Path


# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"


# FIX #14 — cache API key instead of re-reading from disk on every call
_API_KEY: str | None = None

def _get_api_key() -> str:
    global _API_KEY
    if _API_KEY is None:
        with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
            _API_KEY = json.load(f)["gemini_api_key"]
    return _API_KEY


def _get_platform() -> str:
    if sys.platform == "win32":  return "windows"
    if sys.platform == "darwin": return "macos"
    return "linux"


# ---------------------------------------------------------------------------
# Command history  (UPGRADE #18)
# ---------------------------------------------------------------------------

_command_history: list[dict] = []

def _log_command(task: str, command: str, output: str, source: str) -> None:
    _command_history.append({
        "time":    datetime.now().isoformat(timespec="seconds"),
        "task":    task,
        "command": command,
        "output":  output[:200],
        "source":  source,
    })

def get_command_history() -> list[dict]:
    """Returns a copy of the command execution history."""
    return list(_command_history)


# ---------------------------------------------------------------------------
# Hardcoded command maps
# ---------------------------------------------------------------------------

WIN_COMMAND_MAP = [
    (["disk space", "disk usage", "storage", "free space", "c drive space"],
     "wmic logicaldisk get caption,freespace,size /format:list", False),
    (["running processes", "list processes", "show processes", "active processes", "tasklist"],
     "tasklist /fo table", False),
    (["ip address", "my ip", "network info", "ipconfig"],
     "ipconfig /all", False),
    (["ping", "internet connection", "connected to internet"],
     "ping -n 4 google.com", False),
    (["open ports", "listening ports", "netstat"],
     "netstat -an | findstr LISTENING", False),
    (["wifi networks", "available wifi", "wireless networks"],
     "netsh wlan show networks", False),
    (["system info", "computer info", "hardware info", "pc info", "specs"],
     "systeminfo", False),
    (["cpu usage", "processor usage"],
     "wmic cpu get loadpercentage", False),
    (["memory usage", "ram usage"],
     "wmic OS get FreePhysicalMemory,TotalVisibleMemorySize /Value", False),
    (["windows version", "os version"],
     "ver", False),
    (["installed programs", "installed software", "installed apps"],
     "wmic product get name,version /format:table", False),
    (["battery", "battery level", "power status"],
     "powershell (Get-WmiObject -Class Win32_Battery).EstimatedChargeRemaining", False),
    (["current time", "what time", "system time"],
     "time /t", False),
    (["current date", "what date", "system date"],
     "date /t", False),
    (["desktop files", "files on desktop"],
     f'dir "{Path.home() / "Desktop"}"', False),
    (["downloads", "files in downloads"],
     f'dir "{Path.home() / "Downloads"}"', False),
    (["large files", "biggest files", "largest files"],
     'powershell "Get-ChildItem C:\\ -Recurse -ErrorAction SilentlyContinue | Sort-Object Length -Descending | Select-Object -First 10 FullName,Length | Format-Table"', False),
]

# UPGRADE #17 — Unix/macOS equivalents for the same tasks
UNIX_COMMAND_MAP = [
    (["disk space", "disk usage", "storage", "free space"],
     "df -h", False),
    (["running processes", "list processes", "show processes", "active processes"],
     "ps aux --sort=-%cpu | head -20", False),
    (["ip address", "my ip", "network info"],
     "ip addr show 2>/dev/null || ifconfig", False),
    (["ping", "internet connection", "connected to internet"],
     "ping -c 4 google.com", False),
    (["open ports", "listening ports", "netstat"],
     "ss -tlnp 2>/dev/null || netstat -tlnp", False),
    (["wifi networks", "available wifi", "wireless networks"],
     "nmcli dev wifi list 2>/dev/null || airport -s 2>/dev/null || echo 'No wifi tool found'", False),
    (["system info", "computer info", "hardware info", "pc info", "specs"],
     "uname -a && lscpu 2>/dev/null || sysctl -a 2>/dev/null | head -30", False),
    (["cpu usage", "processor usage"],
     "top -bn1 | grep 'Cpu' || vm_stat", False),
    (["memory usage", "ram usage"],
     "free -h 2>/dev/null || vm_stat", False),
    (["os version"],
     "uname -r && cat /etc/os-release 2>/dev/null || sw_vers", False),
    (["installed programs", "installed software", "installed apps"],
     "dpkg -l 2>/dev/null || brew list 2>/dev/null || rpm -qa 2>/dev/null | head -30", False),
    (["battery", "battery level", "power status"],
     "upower -i $(upower -e | grep battery) 2>/dev/null || pmset -g batt", False),
    (["current time", "what time", "system time"],
     "date +%T", False),
    (["current date", "what date", "system date"],
     "date +%F", False),
    (["desktop files", "files on desktop"],
     f'ls -lh "{Path.home() / "Desktop"}" 2>/dev/null || echo "No Desktop folder found"', False),
    (["downloads", "files in downloads"],
     f'ls -lh "{Path.home() / "Downloads"}" 2>/dev/null || echo "No Downloads folder found"', False),
    (["large files", "biggest files", "largest files"],
     "find ~ -type f -exec du -h {} + 2>/dev/null | sort -rh | head -10", False),
]


def _find_hardcoded(task: str) -> tuple[str | None, str]:
    """
    Returns (command, source_label) — source is 'hardcoded' or 'none'.
    FIX #13 — pip regex now requires explicit 'pip' or 'python package' context.
    """
    task_lower  = task.lower()
    platform    = _get_platform()

    # Notepad / file open (Windows only)
    if platform == "windows":
        if "notepad" in task_lower or any(ext in task_lower for ext in [".txt", ".log", ".md", ".csv"]):
            file_match = re.search(r'[\"\']?([\S]+\.(?:txt|log|md|csv|json|xml))[\"\']?', task, re.IGNORECASE)
            if file_match:
                filename = file_match.group(1)
                desktop  = Path.home() / "Desktop"
                filepath = Path(filename) if Path(filename).is_absolute() else desktop / filename
                return f'notepad "{filepath}"', "hardcoded"
            if "notepad" in task_lower:
                return "notepad", "hardcoded"

    # FIX #13 — require 'pip' or 'python package' context to avoid false matches
    pip_match = re.search(r"(pip|python[\s\-]?package)\s+install\s+([\w\-]+)", task_lower)
    if pip_match:
        package = pip_match.group(2)
        return f"pip install {package}", "hardcoded"

    # Platform-specific maps
    command_map = WIN_COMMAND_MAP if platform == "windows" else UNIX_COMMAND_MAP
    for keywords, command, _ in command_map:
        if any(kw in task_lower for kw in keywords):
            return command, "hardcoded"

    return None, "none"


# ---------------------------------------------------------------------------
# Safety blocklist  (FIX #16 — extended patterns)
# ---------------------------------------------------------------------------

BLOCKED_PATTERNS = [
    # Deletion
    r"\brm\s+-rf\b", r"\brmdir\s+/s\b", r"\bdel\s+/[fqs]",
    # Disk / partition — must be "format <drive>:" (actual disk format),
    # not PowerShell's harmless Format-Table / Format-List / Format-Wide cmdlets
    r"\bformat\s+[a-z]:", r"\bdiskpart\b", r"\bfdisk\b",
    # Registry
    r"\breg\s+(delete|add)\b", r"\bbcdedit\b",
    # User management
    r"\bnet\s+localgroup\b",
    # Power
    r"\bshutdown\b", r"\brestart-computer\b",
    # Process killing
    r"\bstop-process\b", r"\bkill\s+-9\b", r"\btaskkill\b",
    # Code injection
    r"\beval\b", r"\b__import__\b",
    # Command substitution with dangerous ops
    r"\$\(.*rm.*\)", r"`.*rm.*`",
    # Moving/overwriting system paths
    r"\bmv\s+/\b",
    # Overly permissive chmod on root
    r"chmod\s+[0-7]*7\s+/",
    # Overwriting system files via redirect
    r">\s*/etc/",
    # Remote code execution via pipe
    r"curl\s+.*\|\s*(ba)?sh",
    r"wget\s+.*\|\s*(ba)?sh",
    # Windows-style dangerous mv/move on root
    r"\bmove\s+[a-z]:\\\\\*",
]
_BLOCKED_RE = re.compile("|".join(BLOCKED_PATTERNS), re.IGNORECASE)


def _is_safe(command: str) -> tuple[bool, str]:
    match = _BLOCKED_RE.search(command)
    if match:
        return False, f"Blocked pattern: '{match.group()}'"
    return True, "OK"


# ---------------------------------------------------------------------------
# Gemini fallback  (FIX #12 — pass platform to prompt)
# ---------------------------------------------------------------------------

def _ask_gemini(task: str) -> str:
    try:
        import google.generativeai as genai
        genai.configure(api_key=_get_api_key())
        model = genai.GenerativeModel("gemini-2.5-flash-lite")

        platform_name = _get_platform()   # FIX #12

        prompt = (
            f"Convert this request to a single {platform_name} shell command.\n"
            f"Output ONLY the command. No explanation, no markdown, no backticks.\n"
            f"If unsafe or impossible, output: UNSAFE\n\n"
            f"Request: {task}\n\nCommand:"
        )
        response = model.generate_content(prompt)
        command  = response.text.strip().strip("`").strip()
        if command.startswith("```"):
            lines   = command.split("\n")
            command = "\n".join(lines[1:-1]).strip()
        return command
    except Exception as e:
        return f"ERROR: {e}"


# ---------------------------------------------------------------------------
# Execution helpers
# ---------------------------------------------------------------------------

def _run_silent(command: str, timeout: int = 20) -> str:
    try:
        plat = _get_platform()
        if plat == "windows":
            is_ps = command.strip().lower().startswith("powershell")
            if is_ps:
                cmd_inner = re.sub(r'^powershell\s+"?', '', command, flags=re.IGNORECASE).rstrip('"')
                result = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", cmd_inner],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=timeout
                )
            else:
                result = subprocess.run(
                    ["cmd", "/c", command],
                    capture_output=True, text=True,
                    encoding="cp1252", errors="replace",
                    timeout=timeout, cwd=str(Path.home())
                )
        else:
            shell = "/bin/zsh" if plat == "macos" else "/bin/bash"
            result = subprocess.run(
                command, shell=True, executable=shell,
                capture_output=True, text=True,
                errors="replace", timeout=timeout,
                cwd=str(Path.home())
            )

        output = result.stdout.strip()
        error  = result.stderr.strip()

        if output:
            # FIX #15 — surface truncation to caller
            if len(output) > 2000:
                return output[:2000] + "\n\n[Output truncated — showing first 2000 chars]"
            return output
        if error:
            err_snippet = error[:500]
            if len(error) > 500:
                err_snippet += "\n[stderr truncated]"
            return f"[stderr]: {err_snippet}"
        return "Command executed with no output."

    except subprocess.TimeoutExpired:
        return f"Command timed out after {timeout}s."
    except Exception as e:
        return f"Execution error: {e}"


def _run_visible(command: str) -> None:
    try:
        plat = _get_platform()
        if plat == "windows":
            subprocess.Popen(
                f'cmd /k "{command}"',
                creationflags=subprocess.CREATE_NEW_CONSOLE
            )
        elif plat == "macos":
            subprocess.Popen(["osascript", "-e",
                f'tell application "Terminal" to do script "{command}"'])
        else:
            for term in ["gnome-terminal", "xterm", "konsole"]:
                try:
                    subprocess.Popen([term, "--", "bash", "-c", f"{command}; exec bash"])
                    break
                except FileNotFoundError:
                    continue
    except Exception as e:
        print(f"[CMD] ⚠️ Terminal open failed: {e}")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def cmd_control(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None
) -> str | dict:
    """
    Natural-language → shell command executor.

    parameters:
        task     : plain-English description of what to do
        command  : raw command to run directly (skips NLU)
        visible  : bool — open a visible terminal window (default: True)
        timeout  : int  — execution timeout in seconds (default: 20)  [UPGRADE #20]
        dry_run  : bool — return the command without running it         [UPGRADE #19]
        structured: bool — return a dict with metadata instead of str  [UPGRADE #21]
    """
    task       = (parameters or {}).get("task", "").strip()
    command    = (parameters or {}).get("command", "").strip()
    visible    = (parameters or {}).get("visible", True)
    timeout    = (parameters or {}).get("timeout", 20)     # UPGRADE #20
    dry_run    = (parameters or {}).get("dry_run", False)  # UPGRADE #19
    structured = (parameters or {}).get("structured", False)  # UPGRADE #21

    if not task and not command:
        return "Please describe what you want to do, sir."

    source = "direct"

    if not command:
        command, source = _find_hardcoded(task)
        if command:
            print(f"[CMD] ⚡ Hardcoded: {command[:80]}")
        else:
            print(f"[CMD] 🤖 Gemini fallback for: {task}")
            command = _ask_gemini(task)
            source  = "gemini"
            print(f"[CMD] ✅ Generated: {command[:80]}")
            if command == "UNSAFE":
                return "I cannot generate a safe command for that request, sir."
            if command.startswith("ERROR:"):
                return f"Could not generate command: {command}"

    safe, reason = _is_safe(command)
    if not safe:
        return f"Blocked for safety: {reason}"

    # UPGRADE #19 — dry run: show command without executing
    if dry_run:
        msg = f"Would run: {command}"
        print(f"[CMD] 🔍 Dry run — {msg}")
        return msg

    if player:
        player.write_log(f"[CMD] {command[:60]}")

    # GUI apps — open and return immediately
    if any(x in command.lower() for x in ["notepad", "explorer", "start "]):
        subprocess.Popen(command, shell=True)
        output = f"Opened: {command}"
        _log_command(task, command, output, source)  # UPGRADE #18
        if structured:
            return {"command": command, "output": output, "source": source, "truncated": False}
        return output

    # Normal execution
    if visible:
        _run_visible(command)
        output = _run_silent(command, timeout=timeout)
        full   = f"Terminal opened.\n\nOutput:\n{output}"
    else:
        output = _run_silent(command, timeout=timeout)
        full   = output

    _log_command(task, command, output, source)  # UPGRADE #18

    # UPGRADE #21 — structured output
    if structured:
        truncated = "[Output truncated" in output
        return {
            "command":   command,
            "output":    output,
            "source":    source,
            "truncated": truncated,
        }

    return full