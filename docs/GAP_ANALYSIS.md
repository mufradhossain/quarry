# Current vs Target Architecture — Gap Analysis

## Comparison Table

| Component | Target (ARCHITECTURE.md) | Current State | Gap |
|---|---|---|---|
| **Clarifier Agent** | Dedicated agent (llama-3.1-8b), conversational interview for scope/depth/format | **Exists partially** — the planning phase prompt asks clarifying questions, but it's the same model doing everything, not a separate cheap agent | Needs to be split out as its own agent with a dedicated cheap model |
| **Planner Agent** | Dedicated gpt-oss-120b, generates a formal DAG (nodes=sub-questions, edges=dependencies) | **Exists partially** — `build_planning_prompt()` generates a plan, but it's a flat text plan, not a structured DAG with dependency edges | Major gap — no DAG structure, no topological traversal, no formal dependency graph |
| **Human Approval Gate** | Explicit gate: plan shown to user, edits allowed, research only starts after approval | **Exists** — 3-phase lifecycle (planning → executing → presentation) with user chat in planning phase | Largely implemented, works as designed |
| **Orchestrator** | gpt-oss-120b, receives DAG, topological traversal, dispatches independent nodes in parallel | **Exists partially** — `ResearchAgent` orchestrates, but uses round-based execution (not DAG-based). Dispatches subagents per-query, not per-DAG-node | Needs DAG-aware dispatch instead of round-robin query batching |
| **Researcher Subagents** | gpt-oss-20b, each owns one DAG node, returns structured `QuestionAnalysis` (findings, confidence, gaps) | **Exists** — `Subagent` class runs ReAct loops, returns `SubagentResult` (findings, sources, steps). Runs in parallel. | Works well. Missing: confidence scoring, structured gap identification in output |
| **Model Stratification** | 4 different models assigned by role (120b planner, 20b researchers, 8b writer, qwen32b critic) | **Single model** — `config.model` (default: `qwen3.5-abliterated:9b` via Ollama) used for everything. `report_model` exists as a separate config but defaults to same | Major gap — no role-based model routing. Need a model registry that maps agent role → Groq model |
| **Searcher/Tool Agent** | Dedicated reusable agent called by researchers, cross-encoder reranking, semantic chunking, search-and-refine loop | **Exists well** — rich tool ecosystem (Tavily, Serper, Exa, Jina, 6 academic APIs). Subagents call tools directly | Missing: cross-encoder reranking, semantic chunking, dedicated searcher agent as a separate entity |
| **Critic/Validator Agent** | Dedicated qwen3-32b, runs after each Researcher, checks consistency/claims/gaps | **Missing entirely** — no validation agent exists. `CitationAgent` validates citation formatting but not findings quality | Major gap — no quality gate between research and synthesis |
| **Writer Agent** | Dedicated llama-3.1-8b (131K output), receives structured findings + plan | **Exists partially** — `report_pool` + `report_model` config exists. Multi-stage writing: outline → section drafting → iterative refinement → citation validation → quality audit | Good foundation. Currently uses same model pool. Needs model swap to high-output model |
| **Citation Agent** | Part of Critic validation | **Exists** — `CitationAgent` class validates/improves citations in report | Implemented |
| **DAG-Based Execution** | Formal DAG with topological traversal, dependency-aware parallel dispatch | **Missing entirely** — execution is round-based (`max_rounds`, `queries_per_round`), not DAG-based | Major architectural gap |
| **State Management** | Shared state: `{ plan_dag, findings[node_id], status[node_id], citations[], gaps[] }` | **SQLite-based** — sessions, messages, traces, outputs tables. Per-session isolation. Works well. | Different approach but functionally solid. Would need DAG node status tracking added |
| **Double-Loop Pattern** | Outer loop can revise the DAG; inner loop executes. Researchers can bubble up to Orchestrator to revise plan | **Partially** — gap analysis exists (`_analyze_knowledge_gaps`) which generates follow-up queries. Adversarial research challenges consensus. But no plan revision loop | Needs the ability to modify the plan mid-execution, not just add follow-up queries |
| **API Provider** | Groq API (cloud) | **Ollama** (local) by default. OpenAI-compatible client works with both | Just an env var change — already compatible |
| **Frontend** | Not specified in target | **Exists** — FastAPI + SSE server, frontend directory | Bonus — already ahead |
| **Report Output** | Final report + citations | **Rich output** — report.md, synthesis.md, per-round findings, raw_findings.json, sources.json, audit.json, tool logs | Ahead of target |

## What's Solid (keep and build on)

- ✅ 3-phase lifecycle with human gate
- ✅ Parallel subagent execution (Subagent class)
- ✅ Rich tool ecosystem (Tavily, Serper, Exa, 6 academic APIs, Jina)
- ✅ Multi-stage report writing (outline → draft → refine → audit)
- ✅ SQLite state management + SSE streaming
- ✅ Citation validation agent
- ✅ Gap analysis + adversarial research rounds

## What's Missing (build next)

- ❌ DAG-based planning (currently flat text plans)
- ❌ Model stratification by role (currently single model)
- ❌ Critic/Validator agent (quality gate between research & synthesis)
- ❌ Clarifier as separate cheap agent
- ❌ Groq API integration (currently defaults to local Ollama)
- ❌ Double-loop plan revision (currently round-based, not adaptive)

## What Needs Refactoring

- 🔧 Orchestrator dispatch → DAG-aware instead of round-based
- 🔧 Config → model registry mapping role → Groq model
- 🔧 SubagentResult → add confidence + structured gaps

## Effort Estimate

| Work Stream | Scope |
|---|---|
| Groq model registry + config | Small — add a model map, update `ResearchConfig` |
| DAG planner (structured JSON plan) | Medium — new planner prompt + DAG parser |
| DAG-aware orchestrator dispatch | Medium — rewrite `_execute_research` for topological traversal |
| Critic/Validator agent | Medium — new agent class + integration point |
| Clarifier agent extraction | Small — split planning prompt, add separate model pool |
| Double-loop plan revision | Medium — orchestrator needs to re-invoke planner on gap signals |
| End-to-end wiring + testing | Large — integrate all pieces, test with Groq API |

**Bottom line:** The foundation is strong — ~60% of the architecture is already built. The three biggest lifts are the DAG-based execution engine, the model stratification layer, and the Critic agent.
