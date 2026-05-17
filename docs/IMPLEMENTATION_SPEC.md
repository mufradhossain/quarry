# Complete Implementation Spec — All 7 Decisions + 7 Fixes Applied

## Decision Summary

| # | Decision | Choice |
|---|---|---|
| 1 | Failed node dependents | (B) Run with missing-data note |
| 2 | Researcher structured output | (A) Two-call pattern (ReAct + extraction) |
| 3 | Groq tier / semaphores | Developer plan: 250K TPM / 1K RPM on gpt-oss-20b |
| 4 | Feature flag default | (B) `use_dag=False` until tested |
| 5 | max_steps | (B) Per-complexity: low=6, medium=12, high=20 |
| 6 | apis_to_use | (B) Suggest only, full toolset available |
| 7 | Retry budget | (A) Per-node, cap 2 |

## Bug Fixes Applied (7 total, 2 passes)

### Pass 1 — Architecture bugs

| Bug | Issue | Fix |
|---|---|---|
| 1 | Critic used `strict: true` on qwen3-32b (not supported) | Changed to `json_object` mode + manual `.get()` validation |
| 2 | Planner used manual JSON parsing instead of structured output | Uses `strict: true` with `ResearchDAG.model_json_schema()` |
| 3 | Extraction call (gpt-oss-20b) wrapped in critic semaphore (5 slots) | Split into separate EXTRACTOR (8) and CRITIC (5) semaphores |
| 4 | Researcher semaphore held during extraction + critic + retry | Released immediately after `run_subagent` returns |

### Pass 2 — Resilience bugs

| Bug | Issue | Fix |
|---|---|---|
| 5 | Planner has no retry for non-429 API errors | 3-attempt retry loop with 2s sleep |
| 6 | `max_completion_tokens: 4096` hardcoded in `groq_call` | Parameterized with default 4096, writer passes 131072 |
| 7 | `MAX_DAG_REVISIONS=1` defined but never checked | Guard added at top of `_maybe_extend`, increments before execution |

## File Dependency Order

```
models.py → registry.py → groq_client.py → planner.py → extractor.py → critic.py → orchestrator.py
```

---

### `models.py` — Shared types

```python
from pydantic import BaseModel, Field
from typing import List, Optional, Dict
from enum import Enum

class NodeStatus(str, Enum):
    PENDING  = "pending"
    RUNNING  = "running"
    DONE     = "done"
    FAILED   = "failed"

class DAGNode(BaseModel):
    id: str
    question: str
    depends_on: List[str] = []
    apis_to_use: List[str] = []          # suggestion only (#6)
    priority: int = 1
    estimated_complexity: str = "medium" # "low"|"medium"|"high"

class ResearchDAG(BaseModel):
    topic: str
    nodes: List[DAGNode]
    root_nodes: List[str]
    final_synthesis_note: str

class QuestionAnalysis(BaseModel):
    node_id: str
    summary: str
    key_claims: List[str]
    confidence: float                    # 0.0–1.0
    gaps: List[str]
    sources: List[str]
    had_missing_upstream: bool = False   # #1 flag

class CriticReport(BaseModel):
    passes: bool
    confidence: float
    issues: List[str]
    gaps: List[str]
    retry_needed: bool
    retry_guidance: str = ""

class NodeResult(BaseModel):
    node: DAGNode
    raw_findings: str                    # ReAct loop output
    analysis: Optional[QuestionAnalysis] # after extraction call (#2)
    critic_report: Optional[CriticReport]
    retry_count: int = 0                 # per-node, max 2 (#7)
    status: NodeStatus = NodeStatus.PENDING
```

---

### `registry.py` — Model + semaphore config

```python
import asyncio
from enum import Enum

class AgentRole(str, Enum):
    CLARIFIER    = "clarifier"
    PLANNER      = "planner"
    ORCHESTRATOR = "orchestrator"
    RESEARCHER   = "researcher"
    CRITIC       = "critic"
    WRITER       = "writer"
    EXTRACTOR    = "extractor"   # the #2 structuring call

GROQ_MODELS = {
    AgentRole.CLARIFIER:    "llama-3.1-8b-instant",
    AgentRole.PLANNER:      "openai/gpt-oss-120b",
    AgentRole.ORCHESTRATOR: "openai/gpt-oss-120b",
    AgentRole.RESEARCHER:   "openai/gpt-oss-20b",
    AgentRole.EXTRACTOR:    "openai/gpt-oss-20b",   # same model, cheap call
    AgentRole.CRITIC:       "qwen/qwen3-32b",
    AgentRole.WRITER:       "llama-3.1-8b-instant",
}

REASONING_EFFORT = {
    AgentRole.PLANNER:      "high",
    AgentRole.ORCHESTRATOR: "low",
    AgentRole.RESEARCHER:   "low",
    AgentRole.EXTRACTOR:    None,        # not a reasoning call
    AgentRole.CRITIC:       "default",   # qwen3 param name
}

STEPS_BY_COMPLEXITY = {"low": 6, "medium": 12, "high": 20}

# Developer plan (#3): 250K TPM / 1K RPM on gpt-oss-20b
SEMAPHORES = {
    AgentRole.RESEARCHER: asyncio.Semaphore(8),
    AgentRole.CRITIC:     asyncio.Semaphore(5),
    AgentRole.EXTRACTOR:  asyncio.Semaphore(8),   # same pool as researcher
    AgentRole.PLANNER:    asyncio.Semaphore(1),
    AgentRole.WRITER:     asyncio.Semaphore(1),
}

MAX_NODE_RETRIES = 2       # per-node (#7)
MAX_DAG_REVISIONS = 1      # outer loop cap — checked in _maybe_extend (bug 7)
USE_DAG = False            # feature flag — flip to True when ready (#4)
```

---

### `groq_client.py` — Shared client with backoff

```python
import asyncio, random, logging
from groq import AsyncGroq
from registry import GROQ_MODELS, REASONING_EFFORT, AgentRole

client = AsyncGroq()
logger = logging.getLogger(__name__)

async def groq_call(
    role: AgentRole,
    messages: list,
    response_format: dict = None,
    tools: list = None,
    extra_params: dict = None,
    max_retries: int = 4,
    max_tokens: int = 4096,        # bug 6 fix: parameterized, safe default for JSON calls
) -> str:
    model = GROQ_MODELS[role]
    effort = REASONING_EFFORT.get(role)

    params = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": max_tokens,
    }
    if effort:
        params["reasoning_effort"] = effort
    if response_format:
        params["response_format"] = response_format
    if tools:
        params["tools"] = tools
        params.pop("response_format", None)  # mutually exclusive on Groq
    if extra_params:
        params.update(extra_params)

    for attempt in range(max_retries):
        try:
            resp = await client.chat.completions.create(**params)
            return resp.choices[0].message.content
        except Exception as e:
            if "429" in str(e) and attempt < max_retries - 1:
                wait = (2 ** attempt) + random.uniform(0, 1)
                logger.warning(f"Rate limited on {model}, retrying in {wait:.1f}s")
                await asyncio.sleep(wait)
            else:
                raise
```

---

### `planner.py` — Bug 2 + Bug 5 fix: strict output + API retry

```python
import asyncio, logging
from models import ResearchDAG, DAGNode
from groq_client import groq_call
from registry import AgentRole

logger = logging.getLogger(__name__)

# Bug 2 fix: strict structured output — no manual parsing needed
PLANNER_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "ResearchDAG",
        "strict": True,
        "schema": ResearchDAG.model_json_schema(),
    }
}

PLANNER_SYSTEM = """You are a research planning expert. Decompose the topic into a DAG of sub-questions.

Rules:
- Each node answers exactly ONE focused sub-question
- depends_on lists node IDs whose answers inform this node
- Root nodes (no dependencies) will be researched first in parallel
- 4-8 nodes ideal, max 12
- No circular dependencies"""

async def build_dag(topic: str, clarifications: str = "") -> ResearchDAG:
    user_content = f"Topic: {topic}"
    if clarifications:
        user_content += f"\n\nUser clarifications: {clarifications}"

    messages = [
        {"role": "system", "content": PLANNER_SYSTEM},
        {"role": "user",   "content": user_content},
    ]

    # Bug 5 fix: retry loop for API/network errors (not parse errors — strict mode prevents those)
    for attempt in range(3):
        try:
            raw = await groq_call(
                role=AgentRole.PLANNER,
                messages=messages,
                response_format=PLANNER_RESPONSE_FORMAT,
            )
            return ResearchDAG.model_validate_json(raw)
        except Exception as e:
            if attempt == 2:
                logger.error("Planner failed after 3 attempts — aborting session.")
                raise
            logger.warning(f"Planner API error (attempt {attempt + 1}/3): {e}. Retrying in 2s.")
            await asyncio.sleep(2)

async def extend_dag(dag: ResearchDAG, gaps: list[str]) -> list[DAGNode]:
    """Outer loop: add new nodes for critical gaps."""
    existing_ids = {n.id for n in dag.nodes}

    # Extension uses json_object (simpler, returns an array not a full schema)
    messages = [{
        "role": "user",
        "content": f"""Research gaps found after executing this DAG:
{chr(10).join(f'- {g}' for g in gaps)}

Existing node IDs: {[n.id for n in dag.nodes]}

Create 1-3 NEW nodes to address these gaps. Respond with a JSON array of node objects.
New IDs must not conflict with existing ones. Format:
[{{"id": "node_X", "question": "...", "depends_on": [...], "apis_to_use": [...],
  "priority": 1, "estimated_complexity": "medium"}}]"""
    }]

    raw = await groq_call(
        role=AgentRole.PLANNER,
        messages=messages,
        response_format={"type": "json_object"},
        extra_params={"reasoning_effort": "low"},
    )

    try:
        import json
        data = json.loads(raw)
        # handle both {"nodes": [...]} and bare [...]
        nodes_data = data if isinstance(data, list) else data.get("nodes", [])
        return [DAGNode(**n) for n in nodes_data
                if n.get("id") not in existing_ids]
    except Exception as e:
        logger.error(f"DAG extension parse failed: {e}")
        return []
```

---

### `extractor.py` — The #2 structuring call

```python
import json
from models import QuestionAnalysis
from groq_client import groq_call
from registry import AgentRole

EXTRACT_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "QuestionAnalysis",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "summary":              {"type": "string"},
                "key_claims":           {"type": "array", "items": {"type": "string"}},
                "confidence":           {"type": "number"},
                "gaps":                 {"type": "array", "items": {"type": "string"}},
                "sources":              {"type": "array", "items": {"type": "string"}},
                "had_missing_upstream": {"type": "boolean"},
            },
            "required": ["summary","key_claims","confidence","gaps","sources","had_missing_upstream"],
            "additionalProperties": False,
        }
    }
}

async def extract_analysis(
    node_id: str,
    question: str,
    raw_findings: str,
    had_missing_upstream: bool,
) -> QuestionAnalysis:

    messages = [{
        "role": "user",
        "content": f"""Extract structured analysis from these research findings.

Sub-question: {question}
Had missing upstream data: {had_missing_upstream}

Raw findings:
{raw_findings}

Be honest about confidence — low if upstream data was missing or sources were sparse."""
    }]

    raw = await groq_call(
        role=AgentRole.EXTRACTOR,
        messages=messages,
        response_format=EXTRACT_SCHEMA,
    )
    data = json.loads(raw)
    return QuestionAnalysis(node_id=node_id, **data)
```

---

### `critic.py` — Bug 1 fix: json_object mode for qwen3-32b

```python
import json, logging
from models import CriticReport
from groq_client import groq_call
from registry import AgentRole

logger = logging.getLogger(__name__)

# Bug 1 fix: json_object only — qwen3-32b does not support strict mode
CRITIC_RESPONSE_FORMAT = {"type": "json_object"}

CRITIC_SYSTEM = """You are a research quality validator. Always respond with valid JSON only.
Output this exact structure — no extra keys:
{
  "passes": true or false,
  "confidence": 0.0 to 1.0,
  "issues": ["..."],
  "gaps": ["..."],
  "retry_needed": true or false,
  "retry_guidance": "..."
}"""

async def validate(question, analysis, prior_summaries) -> CriticReport:
    prior_text = "\n".join(
        f"  [{nid}]: {s}" for nid, s in prior_summaries.items()
    ) or "None"

    messages = [
        {"role": "system", "content": CRITIC_SYSTEM},
        {"role": "user", "content": f"""Validate these research findings.

Sub-question: {question}
Confidence reported: {analysis.confidence}
Key claims: {analysis.key_claims}
Gaps identified: {analysis.gaps}
Had missing upstream data: {analysis.had_missing_upstream}

Prior node context:
{prior_text}

Set retry_needed=true only if findings are materially insufficient."""}
    ]

    raw = await groq_call(
        role=AgentRole.CRITIC,
        messages=messages,
        response_format=CRITIC_RESPONSE_FORMAT,
        extra_params={"reasoning_effort": "default"},
    )

    # Bug 1 fix: manual validation with .get() + safe defaults
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error(f"Critic JSON parse failed: {e}. Defaulting to pass.")
        data = {}

    return CriticReport(
        passes=data.get("passes", True),
        confidence=data.get("confidence", 0.5),
        issues=data.get("issues", []),
        gaps=data.get("gaps", []),
        retry_needed=data.get("retry_needed", False),
        retry_guidance=data.get("retry_guidance", ""),
    )
```

---

### `orchestrator.py` — Bug 3 + 4 + 7 fix: correct semaphores, early release, revision cap

```python
import asyncio, logging
from models import ResearchDAG, NodeResult, NodeStatus
from registry import SEMAPHORES, STEPS_BY_COMPLEXITY, MAX_NODE_RETRIES, MAX_DAG_REVISIONS, AgentRole
from extractor import extract_analysis
from critic import validate
from planner import extend_dag

logger = logging.getLogger(__name__)

class DAGOrchestrator:
    def __init__(self, subagent_runner, all_tools):
        self.run_subagent = subagent_runner
        self.all_tools = all_tools
        self._revision_count = 0  # bug 7: initialize explicitly

    async def execute(self, dag, session_id) -> dict[str, NodeResult]:
        results = {
            n.id: NodeResult(node=n, raw_findings="", status=NodeStatus.PENDING)
            for n in dag.nodes
        }

        while True:
            ready = self._get_ready_nodes(dag, results)
            if not ready:
                if not any(r.status == NodeStatus.RUNNING for r in results.values()):
                    break
                await asyncio.sleep(0.3)
                continue

            for node in ready:
                results[node.id].status = NodeStatus.RUNNING

            await asyncio.gather(
                *[self._process_node(node, results, session_id) for node in ready],
                return_exceptions=True,
            )

        return await self._maybe_extend(dag, results, session_id)

    def _get_ready_nodes(self, dag, results):
        return [
            n for n in dag.nodes
            if results[n.id].status == NodeStatus.PENDING
            and all(
                results[dep].status in (NodeStatus.DONE, NodeStatus.FAILED)
                for dep in n.depends_on
            )
        ]

    async def _process_node(self, node, results, session_id, retry_count=0):
        # build context
        prior_summaries, had_missing = {}, False
        for dep_id in node.depends_on:
            dep = results[dep_id]
            if dep.status == NodeStatus.FAILED:
                prior_summaries[dep_id] = "UPSTREAM DATA MISSING — research independently if relevant."
                had_missing = True
            elif dep.analysis:
                prior_summaries[dep_id] = dep.analysis.summary

        api_hint = ""
        if node.apis_to_use:
            api_hint = (f"Suggested APIs: {', '.join(node.apis_to_use)}. "
                        f"Use others if they'd better answer the question.")

        retry_note = ""
        if retry_count > 0 and results[node.id].critic_report:
            retry_note = f"\nPrevious attempt failed review. Guidance: {results[node.id].critic_report.retry_guidance}"

        steps = STEPS_BY_COMPLEXITY[node.estimated_complexity]

        try:
            # Bug 4 fix: researcher semaphore released immediately after raw output
            async with SEMAPHORES[AgentRole.RESEARCHER]:
                raw = await self.run_subagent(
                    question=node.question,
                    tools=self.all_tools,
                    max_steps=steps,
                    context={
                        "prior_findings": prior_summaries,
                        "api_hint": api_hint,
                        "retry_note": retry_note,
                    },
                    session_id=session_id,
                )
            # semaphore released here — extraction/critic/retry happen outside it

            # Bug 3 fix: each phase uses its own semaphore
            async with SEMAPHORES[AgentRole.EXTRACTOR]:
                analysis = await extract_analysis(
                    node_id=node.id,
                    question=node.question,
                    raw_findings=raw,
                    had_missing_upstream=had_missing,
                )

            async with SEMAPHORES[AgentRole.CRITIC]:
                critic_report = await validate(
                    question=node.question,
                    analysis=analysis,
                    prior_summaries=prior_summaries,
                )

            results[node.id].raw_findings = raw
            results[node.id].analysis = analysis
            results[node.id].critic_report = critic_report
            results[node.id].retry_count = retry_count

            if critic_report.retry_needed and retry_count < MAX_NODE_RETRIES:
                logger.info(f"Node {node.id} retry {retry_count + 1}/{MAX_NODE_RETRIES}: {critic_report.retry_guidance}")
                results[node.id].status = NodeStatus.PENDING
                # recursive call is now outside all semaphores — no slot pinning
                await self._process_node(node, results, session_id, retry_count + 1)
            else:
                results[node.id].status = NodeStatus.DONE

        except Exception as e:
            logger.error(f"Node {node.id} failed (attempt {retry_count}): {e}")
            results[node.id].status = NodeStatus.FAILED

    async def _maybe_extend(self, dag, results, session_id):
        # Bug 7 fix: guard against unbounded revision loops
        if self._revision_count >= MAX_DAG_REVISIONS:
            logger.info("DAG revision limit reached — skipping extension.")
            return results

        critical_gaps = [
            gap
            for r in results.values()
            if r.analysis and r.analysis.confidence < 0.55
            for gap in r.analysis.gaps
        ]

        if not critical_gaps:
            return results

        logger.info(f"{len(critical_gaps)} critical gaps found — extending DAG.")
        new_nodes = await extend_dag(dag, critical_gaps)
        if not new_nodes:
            return results

        # increment before executing — so mid-execution calls can't exceed the cap
        self._revision_count += 1

        dag.nodes.extend(new_nodes)
        for node in new_nodes:
            results[node.id] = NodeResult(node=node, raw_findings="", status=NodeStatus.PENDING)

        while True:
            ready = self._get_ready_nodes(dag, results)
            if not ready:
                break
            for node in ready:
                results[node.id].status = NodeStatus.RUNNING
            await asyncio.gather(
                *[self._process_node(node, results, session_id) for node in ready],
                return_exceptions=True,
            )

        return results
```

---

## Wiring into Existing System

The `subagent_runner` passed to `DAGOrchestrator` is your existing `Subagent` class. Its `run()` method signature needs a thin adapter to accept the `context` dict (prior_findings, api_hint, retry_note) — these get injected into the system prompt or as a preamble user message.

The orchestrator replaces `_execute_research` in `agent.py` when `use_dag=True`.

## Audit Trail

| Pass | Bugs Found | Type |
|---|---|---|
| Pass 1 | 4 (strict mode, structured output, semaphore nesting, semaphore pinning) | Architecture |
| Pass 2 | 3 (planner resilience, hardcoded tokens, revision cap) | Resilience |
| **Total** | **7 bugs caught before writing a single line of code** | |
