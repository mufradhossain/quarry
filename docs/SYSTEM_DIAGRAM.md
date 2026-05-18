# System Architecture Diagrams

## Complete System Flow

```mermaid
graph TB
    subgraph Entry
        UI["Browser UI<br/>frontend/"]
        API["FastAPI Server<br/>api/server.py"]
        CLI["CLI<br/>cli.py"]
    end

    subgraph Config["Configuration"]
        CFG["ResearchConfig<br/>.env → dataclass"]
        REG["DAG Registry<br/>AgentRole → Model map"]
    end

    subgraph Core["Core Infrastructure"]
        DB[("SQLite<br/>sessions, messages,<br/>traces, outputs")]
        SSE["SSE Events<br/>Real-time streaming"]
        TRACE["Tracer<br/>Performance logging"]
    end

    subgraph Models["Model Layer"]
        MP["ModelPool<br/>Round-robin + retry"]
        GC["groq_client<br/>Async + 429 backoff"]
    end

    subgraph Agent["ResearchAgent<br/>agent.py"]
        FLAG{"use_dag?"}
    end

    subgraph RoundPath["Round-Based Path (default)"]
        R1["Round loop<br/>queries_per_round × max_rounds"]
        R2["Gap analysis<br/>Adversarial research"]
        R3["Weak topic catchup"]
    end

    subgraph DAGPath["DAG Path (USE_DAG=true)"]
        D1["build_dag()<br/>gpt-oss-120b<br/>strict output"]
        D2["DAGOrchestrator<br/>Topological BFS"]
        D3["extract_analysis()<br/>gpt-oss-20b<br/>strict output"]
        D4["validate()<br/>qwen3-32b<br/>json_object"]
        D5["extend_dag()<br/>Double-loop revision"]
    end

    subgraph Agents["Shared Agents"]
        SA["Subagent × N<br/>ReAct loop<br/>gpt-oss-20b"]
        SYNTH["SynthesizerAgent<br/>Thematic synthesis"]
        CIT["CitationAgent<br/>Citation validation"]
    end

    subgraph Tools["Tool Ecosystem"]
        TE["ToolExecutor<br/>Parallel execution"]
        TAV["Tavily<br/>search, extract, crawl"]
        SERP["Serper<br/>search, news, scholar"]
        EXA["Exa<br/>search, similar, answer"]
        JINA["Jina<br/>extract, crawl"]
        ACAD["Academic APIs<br/>OpenAlex, Semantic Scholar,<br/>arXiv, PubMed, CrossRef"]
        UTIL["Utility<br/>calculator, file read, time"]
        SAND["Sandbox<br/>Python execution"]
    end

    subgraph Output["Output"]
        REPORT["report.md"]
        SYNTHF["synthesis.md"]
        DAGJSON["dag.json + dag_results.json"]
        RAW["raw_findings.json + sources.json"]
    end

    UI --> API
    CLI --> Agent
    API --> Agent
    Agent --> CFG
    Agent --> REG
    Agent --> DB
    Agent --> SSE
    Agent --> TRACE
    Agent --> MP
    DAGPath --> GC

    Agent --> FLAG
    FLAG -->|False| RoundPath
    FLAG -->|True| DAGPath

    RoundPath --> SA
    R1 --> SA
    R2 --> SA
    R3 --> SA
    DAGPath --> SA
    D1 --> D2
    D2 --> SA
    SA --> D3
    D3 --> D4
    D4 -->|retry_needed| D2
    D2 --> D5

    SA --> TE
    TE --> TAV & SERP & EXA & JINA & ACAD & UTIL & SAND

    RoundPath --> SYNTH
    DAGPath --> SYNTH
    SYNTH --> REPORT
    DAGPath --> DAGJSON
    RoundPath --> RAW
```

## DAG Execution Detail

```mermaid
sequenceDiagram
    participant User
    participant Agent as ResearchAgent
    participant Planner as Planner<br/>gpt-oss-120b
    participant Orch as DAGOrchestrator
    participant SA as Subagent × N<br/>gpt-oss-20b
    participant Ext as Extractor<br/>gpt-oss-20b
    participant Critic as Critic<br/>qwen3-32b
    participant Synth as Synthesizer
    participant Writer as Writer<br/>llama-3.1-8b

    User->>Agent: execute_research()
    Agent->>Planner: build_dag(topic)

    Note over Planner: strict: true<br/>constrained decoding<br/>guaranteed valid JSON
    Planner-->>Agent: ResearchDAG

    Agent->>Orch: execute(dag)

    loop Topological BFS — parallel dispatch
        Orch->>SA: _run_researcher(node)
        Note over SA: ReAct loop with tools<br/>max_steps by complexity
        SA-->>Orch: raw findings

        Note over Orch: 🔓 researcher semaphore released

        Orch->>Ext: extract_analysis()
        Note over Ext: strict: true structured output
        Ext-->>Orch: QuestionAnalysis

        Orch->>Critic: validate()
        Note over Critic: json_object mode<br/>manual .get() validation
        Critic-->>Orch: CriticReport

        alt retry_needed AND retries < 2
            Orch->>SA: Retry with critic guidance
        else passes OR max retries
            Orch->>Orch: Mark node DONE/FAILED
        end
    end

    alt confidence < 0.55 on any node
        Orch->>Planner: extend_dag(gaps)
        Planner-->>Orch: New nodes
        Orch->>Orch: Execute new nodes
    end

    Orch-->>Agent: dict[node_id → NodeResult]
    Agent->>Synth: synthesize(plan, findings)
    Synth-->>Agent: Master fact sheet

    loop Section-by-section
        Agent->>Writer: Write section
    end
    Writer-->>Agent: Final report
    Agent->>User: report.md + citations
```

## Data Flow — What Flows Between Components

```mermaid
graph LR
    subgraph Input
        Q["User Query<br/>(string)"]
    end

    subgraph DAG_Generation
        Q --> P["Planner<br/>gpt-oss-120b"]
        P --> |"strict JSON"| DAG["ResearchDAG<br/>nodes + edges"]
    end

    subgraph Per_Node["Per DAG Node"]
        DAG --> |"DAGNode.question"| SA["Subagent<br/>gpt-oss-20b"]
        SA --> |"raw_findings<br/>(free text)"| EXT["Extractor<br/>gpt-oss-20b"]
        EXT --> |"QuestionAnalysis<br/>(structured JSON)"| CRI["Critic<br/>qwen3-32b"]
        CRI --> |"CriticReport<br/>(passes, gaps, retry?)"| DEC{"Pass?"}
        DEC -->|No| |"retry_guidance"| SA
        DEC -->|Yes| NR["NodeResult<br/>status=DONE"]
    end

    subgraph Synthesis
        NR --> |"all findings"| SYN["Synthesizer"]
        SYN --> |"fact sheet"| WRI["Writer<br/>llama-3.1-8b"]
        WRI --> REPORT["report.md"]
    end
```

## Feature Flag Branch

```mermaid
flowchart TD
    START["execute_research()"] --> CHECK{"cfg.use_dag?"}

    CHECK -->|"False<br/>(default)"| ROUND["Round-based loop"]
    CHECK -->|"True"| DAG["DAG path"]

    subgraph Round_Based["Round-Based (original)"]
        ROUND --> Q1["Generate queries"]
        Q1 --> SA1["Run Subagent batch"]
        SA1 --> GAP["Gap analysis"]
        GAP --> Q2["Generate follow-up queries"]
        Q2 --> SA2["Run Subagent batch"]
        SA2 --> ADV["Adversarial research"]
        ADV --> CATCH["Weak topic catchup"]
    end

    subgraph DAG_Based["DAG-Based (new)"]
        DAG --> PLAN["build_dag()<br/>strict output"]
        PLAN --> ORCH["DAGOrchestrator<br/>topological BFS"]
        ORCH --> PAR["Parallel Researchers"]
        PAR --> EXT["Extract + Critic per node"]
        EXT --> RETRY{"Retry?"}
        RETRY -->|"Yes, ≤2"| PAR
        RETRY -->|"No"| REV{"Gaps?"}
        REV -->|"Yes, ≤1"| PLAN2["extend_dag()"]
        PLAN2 --> ORCH
        REV -->|"No"| DONE["Collect results"]
    end

    Round_Based --> SYNTH["SynthesizerAgent"]
    DAG_Based --> SYNTH
    SYNTH --> REPORT["Write report"]
    REPORT --> CIT["Citation validation"]
    CIT --> FINAL["Final report + output files"]
```

## Model Assignment Map

```mermaid
graph TB
    subgraph Groq_API["Groq API (api.groq.com)"]
        M1["gpt-oss-120b<br/>500 t/s | 65K output<br/>strict: true ✅"]
        M2["gpt-oss-20b<br/>1000 t/s | 65K output<br/>strict: true ✅"]
        M3["qwen3-32b<br/>400 t/s | 40K output<br/>json_object only"]
        M4["llama-3.1-8b<br/>560 t/s | 131K output<br/>json_object only"]
    end

    subgraph Roles["Agent Roles"]
        PL["Planner"]
        OR["Orchestrator"]
        RS["Researcher × N<br/>semaphore: 8"]
        EX["Extractor × N<br/>semaphore: 8"]
        CR["Critic × N<br/>semaphore: 5"]
        WR["Writer<br/>semaphore: 1"]
        CL["Clarifier<br/>semaphore: 1"]
    end

    PL --> M1
    OR --> M1
    RS --> M2
    EX --> M2
    CR --> M3
    WR --> M4
    CL --> M4
```
