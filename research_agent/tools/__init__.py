"""Tool registry — loads only enabled tools based on .env toggles."""

import os
from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).parent.parent.parent / ".env")

# Fix broken SSL_CERT_FILE in some conda envs
if "SSL_CERT_FILE" in os.environ:
    if not Path(os.environ["SSL_CERT_FILE"]).exists():
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()


# All available modules and their tools
_MODULES = {
    "research_agent.tools.tavily": {
        "required_key": "TAVILY_API_KEY",
        "toggle": "ENABLE_TAVILY",
    },
    "research_agent.tools.serper": {
        "required_key": "SERPER_API_KEY",
        "toggle": "ENABLE_SERPER",
    },
    "research_agent.tools.jina": {
        "required_key": None,
        "toggle": "ENABLE_JINA",
    },
    "research_agent.tools.exa": {
        "required_key": "EXA_API_KEY",
        "toggle": "ENABLE_EXA",
    },
    "research_agent.tools.academic": {
        "required_key": None,
        "tools": {
            "openalex_search": "ENABLE_OPENALEX",
            "openalex_citations": "ENABLE_OPENALEX",
            "semantic_scholar_search": "ENABLE_SEMANTIC_SCHOLAR",
            "semantic_scholar_paper": "ENABLE_SEMANTIC_SCHOLAR",
            "semantic_scholar_recommendations": "ENABLE_SEMANTIC_SCHOLAR",
            "arxiv_search": "ENABLE_ARXIV",
            "pubmed_search": "ENABLE_PUBMED",
            "core_search": "ENABLE_CORE",
            "crossref_search": "ENABLE_CROSSREF",
            "unpaywall_lookup": "ENABLE_UNPAYWALL",
            "europe_pmc_search": "ENABLE_EUROPE_PMC",
            "papers_with_code_search": "ENABLE_PAPERS_WITH_CODE",
        },
    },
    "research_agent.tools.utility": {
        "required_key": None,
        "tools": {
            "calculator": "ENABLE_CALCULATOR",
            "run_shell_command": "ENABLE_SHELL",
            "get_current_time": "ENABLE_CALCULATOR",
            "read_file": "ENABLE_FILE_READ",
        },
    },
    "research_agent.tools.sandbox": {
        "required_key": None,
        "toggle": "ENABLE_SANDBOX",
        "is_sandbox": True,
    },
    "research_agent.tools.file_output": {
        "required_key": None,
        "toggle": "ENABLE_FILE_OUTPUT",
        "is_file_output": True,
    },
}

_loaded_modules = {}


def _is_enabled(toggle):
    return os.getenv(toggle, "false").lower() == "true"


def _has_key(key):
    if key is None:
        return True
    return bool(os.getenv(key, "").strip())


def _load_module(module_path):
    if module_path not in _loaded_modules:
        import importlib
        _loaded_modules[module_path] = importlib.import_module(module_path)
    return _loaded_modules[module_path]


# Tool names that are phase-restricted
SANDBOX_TOOLS = {"execute_python"}
FILE_OUTPUT_TOOLS = {"write_file"}


def get_tools(phase: str = "planning") -> list:
    """Return tool schemas for all enabled tools, filtered by phase.

    Phase rules:
    - planning: search + academic + utility (no sandbox, no file_output)
    - executing: everything
    - presentation: search + academic + utility + file_output (no sandbox)
    """
    tools = []
    seen = set()

    for module_path, config in _MODULES.items():
        required_key = config.get("required_key")
        module_toggle = config.get("toggle")
        per_tool = config.get("tools")
        is_sandbox = config.get("is_sandbox", False)
        is_file_output = config.get("is_file_output", False)

        # Check module-level requirements
        if module_toggle and not _is_enabled(module_toggle):
            continue
        if required_key and not _has_key(required_key):
            continue

        # Check if any tool in this module is enabled
        if per_tool:
            any_enabled = any(_is_enabled(t) for t in per_tool.values())
            if not any_enabled:
                continue

        # Phase filtering for sandbox/file_output modules
        if is_sandbox and phase != "executing":
            continue
        if is_file_output and phase == "planning":
            continue

        # Load module and filter tools
        mod = _load_module(module_path)

        for tool_schema in mod.TOOLS:
            tool_name = tool_schema["function"]["name"]
            if tool_name in seen:
                continue

            # Per-tool toggle check
            if per_tool:
                toggle = per_tool.get(tool_name)
                if toggle and not _is_enabled(toggle):
                    continue

            seen.add(tool_name)
            tools.append(tool_schema)

    return tools


def execute(name: str, args: dict, session_id: str = "") -> str:
    """Execute a tool call by routing to the right module.

    For sandbox and file_output tools, pass session_id for proper file handling.
    """
    for module_path, mod in _loaded_modules.items():
        for tool_schema in mod.TOOLS:
            if tool_schema["function"]["name"] == name:
                # Sandbox and file_output need session_id
                config = _MODULES.get(module_path, {})
                if config.get("is_sandbox") or config.get("is_file_output"):
                    return mod.execute(name, args, session_id=session_id)
                return mod.execute(name, args)
    return f"Unknown tool: {name}"
