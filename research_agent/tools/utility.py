"""Utility tools: calculator, shell, time, file read."""

import logging
import math
import subprocess
import time
from datetime import datetime

from research_agent.core.tracer import trace

logger = logging.getLogger(__name__)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "description": "Evaluate a mathematical expression. Supports +, -, *, /, **, sqrt, sin, cos, log, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "The math expression to evaluate, e.g. '2**10' or 'sqrt(144)'",
                    }
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell_command",
            "description": "Run a shell command and return its stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The shell command to run",
                    }
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Get the current date and time.",
            "parameters": {
                "type": "object",
                "properties": {},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of a file at the given path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the file to read",
                    }
                },
                "required": ["path"],
            },
        },
    },
]


def execute(name: str, args: dict) -> str:
    if name == "calculator":
        allowed = {
            **{k: v for k, v in math.__dict__.items() if not k.startswith("_")},
            "abs": abs, "round": round, "min": min, "max": max,
        }
        try:
            result = str(eval(args["expression"], {"__builtins__": {}}, allowed))
            trace("utility", "calculator", expression=args["expression"], result=result[:100])
            return result
        except Exception as e:
            trace("utility", "calculator", expression=args["expression"], status="error", error=str(e))
            return f"Error: {e}"

    elif name == "run_shell_command":
        start = time.monotonic()
        try:
            r = subprocess.run(
                args["command"], shell=True, capture_output=True, text=True, timeout=30
            )
            out = r.stdout
            if r.stderr:
                out += f"\nSTDERR: {r.stderr}"
            duration_ms = int((time.monotonic() - start) * 1000)
            trace("utility", "shell", command=args["command"][:100], duration_ms=duration_ms,
                  exit_code=r.returncode, status="ok" if r.returncode == 0 else "error")
            return out.strip() or "(no output)"
        except subprocess.TimeoutExpired:
            trace("utility", "shell", command=args["command"][:100], status="timeout")
            return "Error: command timed out after 30 seconds"
        except Exception as e:
            trace("utility", "shell", command=args["command"][:100], status="error", error=str(e))
            return f"Error: {e}"

    elif name == "get_current_time":
        result = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        trace("utility", "get_time", result=result)
        return result

    elif name == "read_file":
        start = time.monotonic()
        try:
            with open(args["path"], "r", encoding="utf-8") as f:
                content = f.read()
            duration_ms = int((time.monotonic() - start) * 1000)
            trace("utility", "read_file", path=args["path"], duration_ms=duration_ms,
                  chars=len(content), status="ok")
            return content
        except Exception as e:
            trace("utility", "read_file", path=args["path"], status="error", error=str(e))
            return f"Error: {e}"

    return f"Unknown tool: {name}"
