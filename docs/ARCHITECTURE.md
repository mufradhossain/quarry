# Collaborative Deep Research System — Architecture Overview

## Groq Model Assignments

| Role | Model | Context | Max Output | Speed | Why |
|---|---|---|---|---|---|
| Orchestrator + Planner | `gpt-oss-120b` | 131K | 65,536 | 500 t/s | Highest intelligence, reasoning built in, enough output for complex DAG plans |
| Writer | `llama-3.1-8b-instant` | 131K | **131,072** | 560 t/s | Only model with enough max output for full reports ($0.05/$0.08) |
| Researcher Subagents | `gpt-oss-20b` | 131K | 65,536 | **1000 t/s** | Fastest model, parallel workhorse, reasoning built in ($0.075/$0.30) |
| Clarifier | `llama-3.1-8b-instant` | 131K | 131,072 | 560 t/s | Conversational, low stakes, cheap |
| Critic/Validator | `qwen/qwen3-32b` | 131K | 40,960 | 400 t/s | Good reasoning, use `reasoning_effort: "default"` for careful validation |

### Models NOT to use for agent roles
- `meta-llama/llama-4-scout-17b-16e-instruct` — 8,192 max output is a trap. Only for vision parsing.
- `groq/compound` — built-in web search is nice but 8K output cap kills it for research roles. Possible quick web-lookup tool only.
- `groq/compound-beta` — same 8K limit.

### Key Insight on the Writer
The 8B writer is structurally correct. By the time it writes, all hard thinking is done by the Orchestrator, Researchers, and Critic. The Writer follows a structured findings recipe — it doesn't invent one. Output capacity > raw intelligence at that stage.

---

## Phase 0: Collaborative Planning Gate (before any research)

**The key differentiator.** Most deep research agents run a rigid one-directional pipeline — user becomes a passive observer. This system plans first (strategy), then researches (tactics).

1. User submits a research query
2. **Clarifier Agent** (Haiku-tier) interviews the user: scope, depth, output format, key angles to cover/avoid
3. **Planner Agent** generates a research plan as a **DAG** (directed acyclic graph) — nodes are sub-questions, edges are dependencies
4. Plan shown to user for approval/edits → **human gate**
5. Only after approval does the research pipeline begin

---

## Agent Roster

### 1. Orchestrator (gpt-oss-120b) — "Project Manager"
- Receives the approved DAG plan
- Does a topological traversal — identifies all nodes whose dependencies are resolved
- Dispatches independent nodes to Researcher subagents **in parallel** (map/reduce pattern)
- Synchronizes results, decides whether findings are sufficient or plan needs adapting
- Delegates final output to the Writer Agent
- Use `reasoning_effort: "high"` for planning, `"low"` for orchestration loops

### 2. Planner Agent (gpt-oss-120b)
- Generates and refines the research DAG
- Owns "what to research and in what order"
- Can be re-invoked mid-research if Orchestrator determines scope needs adjusting

### 3. Researcher Subagents (gpt-oss-20b — spawn N in parallel)
- Each owns one node in the DAG
- Receives: a sub-question + relevant prior findings + which APIs to use
- Returns: a structured `QuestionAnalysis` object — findings, key claims, confidence, gaps, citations
- **Why gpt-oss-20b:** 1000 t/s — when spawning 5-10 in parallel, speed matters enormously

### 4. Searcher/Tool Agent (gpt-oss-20b — reusable, called by Researchers)
Foundational component for all information retrieval:
1. Formulates queries
2. Executes against designated sources
3. Reranks results for relevance (cross-encoder scoring)
4. Scrapes and semantically chunks content
5. Evaluates whether enough context gathered — loops back if not

This is where existing APIs plug in (web search, paper APIs, etc.).

### 5. Critic/Validator Agent (qwen3-32b)
Runs after each Researcher finishes:
- Are findings internally consistent?
- Are claims well-supported by sources?
- Flags gaps needing follow-up search loops
- Prevents hallucinated/weak findings from flowing into the final report

### 6. Writer Agent (llama-3.1-8b-instant)
- Receives full structured findings from all Researchers + original plan
- Generates the final report
- 131K max output — only model that can generate a truly long report
- Intelligence matters less here: it's writing from a structured findings object

### 7. Clarifier Agent (llama-3.1-8b-instant — optional, pre-planning)
- Lightweight conversational agent for the pre-planning interview
- Cheap to run — just clarifying questions

---

## State Management

Single shared state across the entire workflow. All agents store input, output, and intermediate data here:

```python
shared_state = {
    "plan_dag": {},           # The research DAG
    "findings": {},           # findings[node_id] = QuestionAnalysis
    "status": {},             # status[node_id] = "pending" | "running" | "done"
    "citations": [],          # Accumulated citations
    "gaps": [],               # Identified gaps
}
```

Checkpoints saved with a thread ID — allows resuming after human-in-the-loop intervention or system fault.

---

## The Double-Loop Pattern (advanced)

- **Outer loop (evolution):** The plan itself can be questioned and modified
- **Inner loop (execution):** Actions taken based on current plan
- If a Researcher discovers something unexpected mid-research → bubbles up to Orchestrator → decides whether to revise DAG before continuing

This is what separates a rigid pipeline from a truly adaptive research agent.

---

## Summary Diagram

```
User Query
    ↓
[Clarifier Agent] ←→ User (conversational clarification)
    ↓
[Planner Agent] → Research DAG
    ↓
← Human Approval Gate → (edits allowed)
    ↓
[Orchestrator Agent] (gpt-oss-120b)
    ├── [Researcher A] (gpt-oss-20b) → [Searcher + APIs]
    ├── [Researcher B] (gpt-oss-20b) → [Searcher + APIs]
    └── [Researcher C] (gpt-oss-20b) → [Searcher + APIs]
         ↓ (each feeds Critic)
    [Critic/Validator Agent] × N (qwen3-32b)
         ↓
    [Orchestrator] synthesizes, loops if gaps found
         ↓
    [Writer Agent] (llama-3.1-8b-instant)
         ↓
    Final Report + Citations
```

**Critical design principle:** Never let research start until the plan is approved. That single gate, combined with the Critic loop catching weak findings mid-flight, is what makes the output trustworthy rather than just voluminous.
