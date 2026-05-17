# Implementation Plan — Dependency-Aware Build Order

The DAG blocks everything else, so that goes first. Model stratification is a config change that unlocks the rest. Then agents can be added one by one.

---

## Key Technical Constraints (from Groq API docs)

### Structured Outputs Availability

| Agent | Model | Structured Output Mode | Notes |
|---|---|---|---|
| Planner | `openai/gpt-oss-120b` | `strict: true` | Constrained decoding — guaranteed schema compliance |
| Researcher | `openai/gpt-oss-20b` | `strict: true` | Available but **cannot combine with tool use** |
| Critic | `qwen/qwen3-32b` | `json_object` only | No `json_schema` support — must parse + validate manually |
| Writer | `llama-3.1-8b-instant` | `json_object` only | Doesn't need structured output — writes markdown |
| Clarifier | `llama-3.1-8b-instant` | `json_object` only | Doesn't need structured output — conversational |
| Orchestrator | `openai/gpt-oss-120b` | `strict: true` | Available if orchestrator needs structured output |

### Critical: Structured Outputs + Tool Use Are Mutually Exclusive

> "Streaming and tool use are not currently supported with Structured Outputs." — GroqDocs

This means:
- **Researcher subagents** use tool-calling (ReAct loop with search tools). They CANNOT use `response_format` during their main loop. Structured output only applies to their final output extraction step.
- **Planner** does NOT use tools — it just generates a plan. `strict: true` works perfectly here.
- **Critic** does NOT use tools — single LLM call for validation. Use `json_object` mode + manual validation since qwen3-32b doesn't support `json_schema`.

---

## 1. Model Registry (1–2 hours, unblocks everything)

Add this to config before touching anything else. Every other change depends on knowing which model to use per role.

```python
# config.py
from enum import Enum

class AgentRole(str, Enum):
    CLARIFIER = "clarifier"
    PLANNER = "planner"
    ORCHESTRATOR = "orchestrator"
    RESEARCHER = "researcher"
    CRITIC = "critic"
    WRITER = "writer"

GROQ_MODEL_REGISTRY = {
    AgentRole.CLARIFIER:    "llama-3.1-8b-instant",     # 560 t/s, cheap, conversational
    AgentRole.PLANNER:      "openai/gpt-oss-120b",       # smartest, reasoning, 65K output
    AgentRole.ORCHESTRATOR: "openai/gpt-oss-120b",       # same — needs to understand DAG
    AgentRole.RESEARCHER:   "openai/gpt-oss-20b",        # 1000 t/s, parallel-friendly, 65K out
    AgentRole.CRITIC:       "qwen/qwen3-32b",            # reasoning validation, 40K out
    AgentRole.WRITER:       "llama-3.1-8b-instant",      # ONLY model with 131K output
}

GROQ_REASONING_EFFORT = {
    AgentRole.PLANNER:      "high",
    AgentRole.ORCHESTRATOR: "low",
    AgentRole.RESEARCHER:   "low",
    AgentRole.CRITIC:       "default",  # qwen3 param
}
```

Create a factory that your existing pool/client code calls instead of reading `config.model` directly. One change, all agents benefit.

### Per-Model Rate Limiting

Add a semaphore per model to the registry. Groq has per-model RPM/TPM limits — when dispatching 5-10 parallel researchers to gpt-oss-20b, you need this:

```python
import asyncio

class ModelRegistry:
    def __init__(self):
        self._semaphores = {
            AgentRole.RESEARCHER: asyncio.Semaphore(5),   # cap parallel researchers
            AgentRole.PLANNER: asyncio.Semaphore(2),      # planner is sequential anyway
            AgentRole.CRITIC: asyncio.Semaphore(5),       # can run per-node in parallel
            AgentRole.WRITER: asyncio.Semaphore(1),       # one at a time
            AgentRole.CLARIFIER: asyncio.Semaphore(1),    # one at a time
        }

    def get_model(self, role: AgentRole) -> str:
        return GROQ_MODEL_REGISTRY[role]

    def get_semaphore(self, role: AgentRole) -> asyncio.Semaphore:
        return self._semaphores[role]
```

Tune the semaphore values after testing against your Groq tier's actual rate limits.

---

## 2. DAG Planner (the biggest lift — do this second)

### 2a. The DAG schema

Define this Pydantic model first so the planner has a target to hit:

```python
from pydantic import BaseModel
from typing import List, Optional

class DAGNode(BaseModel):
    id: str                          # e.g. "node_1"
    question: str                    # the sub-question this node answers
    depends_on: List[str]            # ids of nodes that must complete first
    apis_to_use: List[str]           # e.g. ["tavily", "semantic_scholar"]
    priority: int                    # 1=critical path, 2=supporting, 3=optional
    estimated_complexity: str        # "low" | "medium" | "high"

class ResearchDAG(BaseModel):
    topic: str
    nodes: List[DAGNode]
    root_nodes: List[str]            # nodes with no dependencies (start here)
    final_synthesis_note: str        # guidance for the writer agent
```

### 2b. Planner using Structured Outputs (strict: true)

Since gpt-oss-120b supports strict mode, use `response_format` with the Pydantic schema directly. No prompt engineering needed to beg for JSON — constrained decoding guarantees it:

```python
PLANNER_SYSTEM_PROMPT = """
You are a research planning expert. Decompose the research topic into a DAG
of sub-questions that can be researched independently or in dependency order.

Rules:
- Each node answers exactly ONE focused sub-question
- depends_on lists node IDs that must be answered first
- Root nodes (no dependencies) will be researched in parallel first
- Never create circular dependencies
- 4-8 nodes is ideal; complex topics can have up to 12
"""

async def generate_dag(self, topic: str, clarification_context: str = "") -> ResearchDAG:
    """Generate a research DAG using strict structured output."""
    user_content = f"Research topic: {topic}"
    if clarification_context:
        user_content += f"\n\nAdditional context from user: {clarification_context}"

    response = await self.client.chat.completions.create(
        model=GROQ_MODEL_REGISTRY[AgentRole.PLANNER],
        messages=[
            {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "research_dag",
                "strict": True,
                "schema": ResearchDAG.model_json_schema(),
            }
        }
    )

    raw = response.choices[0].message.content
    return ResearchDAG.model_validate_json(raw)
```

No fallback JSON parser needed — `strict: true` means the output is guaranteed to match the schema. If the API call succeeds, the JSON is valid.

### 2c. Fallback for API errors (not parse errors)

```python
# Simple retry on API failure (not parse failure — strict mode doesn't produce bad JSON)
async def generate_dag_with_retry(self, topic: str, max_retries: int = 2) -> ResearchDAG:
    for attempt in range(max_retries + 1):
        try:
            return await self.generate_dag(topic)
        except Exception as e:
            if attempt == max_retries:
                # Final fallback: generate a simple 3-node plan without structured output
                return self._fallback_dag(topic)
            logger.warning(f"DAG generation attempt {attempt+1} failed: {e}")
            await asyncio.sleep(1)

def _fallback_dag(self, topic: str) -> ResearchDAG:
    """Minimal 3-node fallback if the API fails entirely."""
    return ResearchDAG(
        topic=topic,
        nodes=[
            DAGNode(id="node_1", question=f"What is {topic}?", depends_on=[],
                    apis_to_use=["tavily", "exa"], priority=1, estimated_complexity="low"),
            DAGNode(id="node_2", question=f"What are the key aspects and current state of {topic}?",
                    depends_on=["node_1"], apis_to_use=["tavily", "serper"], priority=1,
                    estimated_complexity="medium"),
            DAGNode(id="node_3", question=f"What are the criticisms, debates, and future directions for {topic}?",
                    depends_on=["node_2"], apis_to_use=["tavily", "semantic_scholar"], priority=2,
                    estimated_complexity="medium"),
        ],
        root_nodes=["node_1"],
        final_synthesis_note="Synthesize into a comprehensive research report.",
    )
```

---

## 3. DAG-Aware Orchestrator Dispatch

This replaces the round-based execution loop. The logic is a standard topological BFS:

```python
async def execute_dag(self, dag: ResearchDAG, session_id: str):
    findings = {}           # node_id → SubagentResult
    status = {}             # node_id → "pending" | "running" | "done" | "failed"

    for node in dag.nodes:
        status[node.id] = "pending"

    while True:
        # find all nodes whose dependencies are satisfied
        ready = [
            node for node in dag.nodes
            if status[node.id] == "pending"
            and all(status[dep] == "done" for dep in node.depends_on)
        ]

        if not ready:
            # check if everything is done or we're stuck
            if all(s in ("done", "failed") for s in status.values()):
                break
            # if running nodes exist, wait
            await asyncio.sleep(0.5)
            continue

        # dispatch all ready nodes in parallel
        for node in ready:
            status[node.id] = "running"

        tasks = [
            self._run_researcher(node, findings, session_id)
            for node in ready
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for node, result in zip(ready, results):
            if isinstance(result, Exception):
                status[node.id] = "failed"
                logger.error(f"Node {node.id} failed: {result}")
            else:
                findings[node.id] = result
                status[node.id] = "done"
                # ← Critic runs here (step 4)

    return findings
```

This is a drop-in replacement for `_execute_research`. The `Subagent` class stays exactly as-is — just gets called per node instead of per round.

---

## 4. Critic/Validator Agent

Insert this right after each node completes, before findings enter the shared state.

**Note:** qwen3-32b does NOT support `json_schema` strict mode. Use `json_object` mode + manual validation:

```python
class CriticAgent:
    def __init__(self):
        self.model = GROQ_MODEL_REGISTRY[AgentRole.CRITIC]  # qwen3-32b

    async def validate(
        self,
        node: DAGNode,
        result: SubagentResult,
        prior_findings: dict  # findings from dependency nodes
    ) -> CriticReport:

        prompt = f"""
You are a research quality validator. Review these findings and assess them critically.

Sub-question: {node.question}
Findings: {result.findings}
Sources cited: {len(result.sources)}
Prior context from dependencies: {self._summarize_prior(prior_findings, node.depends_on)}

Evaluate:
1. Are the findings actually answering the sub-question?
2. Are claims supported by the cited sources?
3. Are there logical contradictions?
4. What important gaps remain?
5. Confidence score (0.0-1.0)

Respond with a JSON object with these keys:
- "passes": boolean
- "confidence": float 0.0-1.0
- "issues": array of strings
- "gaps": array of strings
- "retry_needed": boolean
- "retry_guidance": string
"""
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},  # json_object mode — qwen3 compatible
        )

        raw = json.loads(response.choices[0].message.content)

        # Manual validation with fallback defaults
        return CriticReport(
            passes=raw.get("passes", True),
            confidence=float(raw.get("confidence", 0.5)),
            issues=raw.get("issues", []),
            gaps=raw.get("gaps", []),
            retry_needed=raw.get("retry_needed", False),
            retry_guidance=raw.get("retry_guidance", ""),
        )
```

In the DAG loop, after each researcher completes:
```python
critic_report = await self.critic.validate(node, result, findings)
if critic_report.retry_needed and retry_count < 2:
    # re-dispatch the researcher with the critic's guidance added to context
    result = await self._run_researcher(node, findings, session_id,
                                         extra_context=critic_report.retry_guidance)
findings[node.id] = result
findings[node.id].confidence = critic_report.confidence
findings[node.id].validated_gaps = critic_report.gaps
```

Cap retries at 2 per node. Don't loop forever.

---

## 5. Clarifier Agent Extraction (small, do last)

Pull the clarifying questions out of the planning prompt and give them to a dedicated cheap agent:

```python
class ClarifierAgent:
    """Runs before planning. Cheap conversational model."""
    model = GROQ_MODEL_REGISTRY[AgentRole.CLARIFIER]  # llama-3.1-8b

    SYSTEM = """You are a research scope clarifier. Ask 2-3 focused questions
    to understand what the user actually needs. Be concise. Don't over-ask."""

    async def clarify(self, query: str) -> ClarificationResult:
        # Single call — returns questions to show user
        # User answers flow back into the Planner's context
        ...
```

The Clarifier's output becomes additional context passed to `build_planning_prompt()`. The existing planning phase lifecycle doesn't change — the first conversational turn routes through an 8B model instead of 120B.

---

## 6. Double-Loop Plan Revision (do this last)

Once everything above works, add the outer loop. In the orchestrator, after all nodes complete but before calling the Writer:

```python
async def _check_plan_revision_needed(self, dag, findings, gaps_by_node):
    """Orchestrator decides if the plan needs expanding."""

    critical_gaps = [
        gap for node_id, gaps in gaps_by_node.items()
        for gap in gaps
        if findings[node_id].confidence < 0.6  # low confidence nodes
    ]

    if not critical_gaps or self.revision_count >= 1:  # max 1 revision
        return None

    # ask planner to extend the DAG with new nodes for critical gaps
    extension = await self.planner.extend_dag(dag, critical_gaps)
    return extension  # new nodes to append to the DAG and execute
```

This is additive — not rewriting the DAG, appending nodes for gaps. The existing nodes' findings are preserved. Cap at 1 revision cycle.

---

## Wiring Order Summary

```
Week 1:
  [ ] Model registry + Groq client switch (env var)
  [ ] Per-model rate limiting (semaphores)
  [ ] DAG schema (Pydantic models)
  [ ] Planner with strict structured output (response_format)
  [ ] DAG-aware orchestrator (replace round loop)

Week 2:
  [ ] Critic agent with json_object mode + manual validation
  [ ] SubagentResult: add confidence + validated_gaps fields
  [ ] Clarifier extraction
  [ ] Double-loop revision (cap at 1)

Week 3:
  [ ] End-to-end test with Groq API
  [ ] Writer model swap to llama-3.1-8b (config only)
  [ ] SQLite: add dag_nodes table with status tracking
```

The model registry and DAG schema are pure additions — zero risk to existing code. The orchestrator rewrite is the only thing that touches the critical path, so do that with a feature flag (`use_dag=True` in config) so you can fall back to round-based if something breaks.
