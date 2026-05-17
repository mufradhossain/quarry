"""File output tool — saves text content to output/{session_id}/ directory."""

import logging
import os
import re
import time
from pathlib import Path

from research_agent.core.tracer import trace

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path(__file__).parent.parent.parent / "output"

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Save content to a file in the research output directory. "
                           "Use this to save research reports, data, analysis results, etc. "
                           "Files are saved to the session's output directory. "
                           "Set append=true to add to an existing file instead of overwriting.",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "description": "Filename to save (e.g. 'report.md', 'data.csv', 'chart.png'). "
                                       "Must not contain path separators.",
                    },
                    "content": {
                        "type": "string",
                        "description": "The text content to write to the file.",
                    },
                    "append": {
                        "type": "boolean",
                        "description": "If true, append content to the file instead of overwriting. "
                                       "Defaults to false (overwrite).",
                    },
                },
                "required": ["filename", "content"],
            },
        },
    },
]


def _sanitize_filename(filename: str) -> str:
    """Sanitize filename to prevent path traversal."""
    # Remove any path components
    filename = os.path.basename(filename)
    # Remove any remaining dangerous characters
    filename = re.sub(r'[<>:"|?*\x00-\x1f]', '_', filename)
    # Limit length
    filename = filename[:255]
    if not filename:
        filename = "untitled.txt"
    return filename


def execute(name: str, args: dict, session_id: str = "") -> str:
    if name != "write_file":
        return f"Unknown tool: {name}"

    if not session_id:
        return "Error: no session_id provided"

    filename = _sanitize_filename(args.get("filename", "untitled.txt"))
    content = args.get("content", "")
    append = args.get("append", False)

    # Create output directory for this session
    session_dir = OUTPUT_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)

    filepath = session_dir / filename

    try:
        start = time.monotonic()
        if append and filepath.exists():
            existing = filepath.read_text(encoding="utf-8")
            content = existing + "\n" + content
        filepath.write_text(content, encoding="utf-8")
        file_size = filepath.stat().st_size
        duration_ms = int((time.monotonic() - start) * 1000)
        mode = "appended to" if append else "saved"
        trace("file_output", "write_file", filename=filename, file_size=file_size,
              duration_ms=duration_ms, mode=mode, status="ok",
              session_id=session_id)
        return f"File {mode}: {filename} ({file_size} bytes)"
    except Exception as e:
        trace("file_output", "write_file", filename=filename, status="error",
              error=str(e)[:200], session_id=session_id)
        return f"Error saving file: {e}"


# For compatibility with the tool registry (no session_id needed for standalone use)
def execute_no_session(name: str, args: dict) -> str:
    return execute(name, args, session_id="default")
