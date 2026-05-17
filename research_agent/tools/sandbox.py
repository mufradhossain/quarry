"""Python sandbox tool — executes Python code in a subprocess with timeout."""

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from research_agent.core.tracer import trace

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path(__file__).parent.parent.parent / "output"

SANDBOX_TIMEOUT = 60  # seconds

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "execute_python",
            "description": "Execute Python code in a sandboxed subprocess. "
                           "Pre-imports: numpy (np), pandas (pd), matplotlib.pyplot (plt), scipy. "
                           "Matplotlib uses the Agg backend — save plots with plt.savefig('filename.png'). "
                           "Working directory is set to the session's output folder so files are saved there.",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Python code to execute. "
                                       "numpy, pandas, matplotlib, scipy are pre-imported. "
                                       "Save plots with plt.savefig('filename.png').",
                    },
                },
                "required": ["code"],
            },
        },
    },
]


def execute(name: str, args: dict, session_id: str = "") -> str:
    if name != "execute_python":
        return f"Unknown tool: {name}"

    code = args.get("code", "")
    if not code.strip():
        return "Error: empty code"

    # Build the sandboxed Python script
    preamble = """\
import sys
import os
import json

# Pre-import data science libraries
try:
    import numpy as np
except ImportError:
    np = None

try:
    import pandas as pd
except ImportError:
    pd = None

try:
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
except ImportError:
    plt = None

try:
    import scipy
except ImportError:
    scipy = None

"""

    # Set working directory to session output folder
    if session_id:
        work_dir = OUTPUT_DIR / session_id
        work_dir.mkdir(parents=True, exist_ok=True)
    else:
        work_dir = OUTPUT_DIR / "default"
        work_dir.mkdir(parents=True, exist_ok=True)

    # Wrap user code with working directory change and file tracking
    wrapper = f"""
import os
os.chdir(r"{work_dir}")
_start_files = set(os.listdir('.'))

# --- User code ---
{code}
# --- End user code ---

_end_files = set(os.listdir('.'))
_new_files = sorted(_end_files - _start_files)
if _new_files:
    print("\\n__NEW_FILES__:" + json.dumps(_new_files))
"""

    full_script = preamble + wrapper

    try:
        start = time.monotonic()
        result = subprocess.run(
            [sys.executable, "-c", full_script],
            capture_output=True,
            text=True,
            timeout=SANDBOX_TIMEOUT,
            cwd=str(work_dir),
            env={**os.environ, "MPLBACKEND": "Agg"},
        )
        duration_ms = int((time.monotonic() - start) * 1000)

        output = result.stdout
        if result.stderr:
            # Filter out benign warnings
            stderr_lines = []
            for line in result.stderr.splitlines():
                if "UserWarning" not in line and "warnings.warn" not in line:
                    stderr_lines.append(line)
            if stderr_lines:
                output += "\nSTDERR: " + "\n".join(stderr_lines)

        if result.returncode != 0:
            if not output:
                output = result.stderr or f"Process exited with code {result.returncode}"

        # Truncate very long output
        if len(output) > 10000:
            output = output[:10000] + "\n... (truncated)"

        trace("sandbox", "execute_python", duration_ms=duration_ms,
              exit_code=result.returncode, output_chars=len(output),
              code_chars=len(code), status="ok" if result.returncode == 0 else "error")

        return output.strip() or "(no output)"

    except subprocess.TimeoutExpired:
        trace("sandbox", "execute_python", duration_ms=SANDBOX_TIMEOUT*1000,
              status="timeout", code_chars=len(code))
        return f"Error: Python execution timed out after {SANDBOX_TIMEOUT} seconds"
    except Exception as e:
        trace("sandbox", "execute_python", status="error", error=str(e)[:200])
        return f"Error: {e}"


# For compatibility with the tool registry (no session_id needed for standalone use)
def execute_no_session(name: str, args: dict) -> str:
    return execute(name, args, session_id="default")
