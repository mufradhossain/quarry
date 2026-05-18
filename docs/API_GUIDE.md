# Complete API Guide — Research Agent v2

## Overview

Your system has a **3-phase lifecycle** per research session:

```
planning  →  executing  →  presentation
```

- **Planning**: Collaborative chat with a research strategist. The agent asks clarifying questions, proposes a research plan, and iterates with you until satisfied.
- **Executing**: Autonomous deep research. Searches, subagents, synthesis, report writing, audit, citation validation — all streamed via SSE.
- **Presentation**: Chat with the completed report. Ask follow-up questions, request different formats (executive brief, policy memo), dig deeper into findings.

---

## Base URL

```
http://localhost:8000
```

---

## Phase 1: Session Creation + Planning

### Step 1: Create a Session

```
POST /api/sessions
```

**Request Body** (optional):
```json
{
  "title": "Reusable Bags Bangladesh 2025"
}
```

**Response** `200`:
```json
{
  "id": "a1b2c3d4e5f6",
  "title": "Reusable Bags Bangladesh 2025",
  "state": "planning",
  "plan": "",
  "created_at": "2025-05-18T10:30:00.000000",
  "updated_at": "2025-05-18T10:30:00.000000"
}
```

Fields:
- `id` (string) — 12-char hex ID, auto-generated
- `title` (string) — optional human-readable label
- `state` (string) — always `"planning"` on creation
- `plan` (string) — empty string until finalized

### Step 2: Chat to Build the Plan

```
POST /api/sessions/{session_id}/chat
```

**Request Body**:
```json
{
  "message": "I want to research the reusable bags policy in Bangladesh",
  "model": null
}
```

Fields:
- `message` (string, required) — your message to the planning agent
- `model` (string, optional) — override model for this message (usually `null`)

**Response** `200`:
```json
{
  "reply": "Great topic! Before I propose a plan, let me clarify a few things:\n\n1. Who is the audience for this report?\n2. What depth are you looking for — a quick overview or exhaustive primary research?\n3. Are you focused on a specific time period or the full history since the 2002 ban?",
  "state": "planning"
}
```

Fields:
- `reply` (string) — the agent's text response
- `state` (string) — current session state (still `"planning"`)

**How planning works**: Each chat call sends the full conversation history (stored in DB) with a planning-phase system prompt. The agent has access to search tools during planning too, so it can do preliminary searches to inform its questions. Keep chatting back and forth:

```json
{"message": "Audience is policymakers. Deep research. Focus on 2025-2026."}
```

```json
{"message": "Looks good, but add a section on jute sector impact since Bangladesh is the world's largest jute producer."}
```

```json
{"message": "Perfect, go ahead and execute."}
```

### Step 2b: Plan Auto-Save

When you say something like "go ahead", "looks good", "execute", the agent outputs a hidden `<<<PLAN_READY>>>` marker in its response. The system:

1. **Strips the marker** from the visible reply
2. **Auto-saves** the plan text to the session's `plan` field in the database
3. The session stays in `"planning"` state

You can verify the plan was saved:

```
GET /api/sessions/{session_id}/plan
```

**Response** `200`:
```json
{
  "plan": "1. Research Questions\n   - What are the current regulations...\n   (full plan text)",
  "state": "planning"
}
```

### Step 2c: Manual Plan Finalization (Fallback)

If the auto-detection didn't catch it (e.g., the agent didn't output the marker), you can force-extract the plan from chat history:

```
POST /api/sessions/{session_id}/finalize-plan
```

**Request Body**: None (empty)

**Response** `200`:
```json
{
  "status": "saved",
  "plan_length": 2345,
  "plan_preview": "1. Research Questions\n   - What are the current regulations on single-use plastic bags in Bangladesh..."
}
```

This looks at the last assistant message that is longer than 100 chars and contains numbered items (1. 2. 3. etc.) and saves it as the plan.

---

## Phase 2: Execute Research

```
POST /api/sessions/{session_id}/execute
```

**Request Body** (all optional):
```json
{
  "plan": null,
  "model": null,
  "max_steps": 25,
  "depth": "deep"
}
```

Fields:
- `plan` (string, optional) — override plan text. If `null`, uses the session's saved plan
- `model` (string, optional) — override model. Usually `null`
- `max_steps` (integer, default `25`, range `1-100`) — max tool-call steps per subagent
- `depth` (string, default `"deep"`) — controls research budget:
  - `"quick"` — 20 searches, 3 rounds, 3 queries/round, 8 steps/subagent
  - `"regular"` — 100 searches, 8 rounds, 4 queries/round, 15 steps/subagent
  - `"deep"` — 250 searches, 15 rounds, 5 queries/round, 20 steps/subagent

**Response**: This is an **SSE stream** (`Content-Type: text/event-stream`). The response is a series of events, not a single JSON body. Each event has:

```
event: <event_type>
data: <json_payload>
```

### SSE Event Types

| Event | When | Data Fields |
|-------|------|-------------|
| `text` | Progress updates, phase announcements | `{ "content": "Round 2/8 done: 15 searches..." }` |
| `tool_call` | Agent calls a search/scrape tool | `{ "step": 3, "tool": "serper_search", "args": {...} }` |
| `tool_result` | Tool execution result | `{ "step": 3, "tool": "serper_search", "result": "...", "duration_ms": 1200 }` |
| `file_created` | A file was written to output | `{ "filename": "report.md", "size": 27648 }` |
| `progress` | Step progress | `{ "step": 5, "max_steps": 25 }` |
| `state_change` | Session state transition | `{ "from": "planning", "to": "executing" }` |
| `thinking` | Agent reasoning (if exposed) | `{ "content": "Analyzing findings..." }` |
| `error` | Error occurred | `{ "message": "Search failed: rate limit" }` |
| `done` | Execution complete | `{ "summary": "Research execution complete" }` |

### Execution Pipeline (Internal Order)

```
Phase 1: Research Loop
  ├─ Round 1: Generate 3-5 queries → Spawn subagents → Collect findings
  ├─ Round 2: Gap analysis → Generate follow-up queries → Subagents → Findings
  ├─ Round 3-N: Same pattern, filling knowledge gaps
  └─ Catchup: Extra subagents on weak topics if under search budget

Phase 1.5: Adversarial Research
  └─ Red-team analysis: Find consensus points → Search for contradicting evidence

Phase 1.6: Thematic Synthesis
  └─ Master Fact Sheet: All findings synthesized into coherent document

Phase 2.1: Outline Generation
  └─ LLM generates structured report outline from plan + synthesis

Phase 2.1b: Section Mapping
  └─ Maps raw findings + sources to each outline section

Phase 2.2: Section Drafting
  └─ Each section written with its specific findings + sources (not entire fact sheet)

Phase 2.3: Iterative Refinement
  └─ Reviews draft against raw findings chunk-by-chunk, fills gaps

Phase 2.5: Quality Audit
  └─ Scores report 0-100, identifies hallucinations + omissions

Phase 3: Citation Validation
  └─ Validates inline citations against collected source list

Phase 4: Transition to Presentation
  └─ Session state → "presentation"
```

### Output Files

Saved to `output/{session_id}/`:

| File | Description |
|------|-------------|
| `synthesis.md` | Master Fact Sheet — all findings synthesized thematically |
| `report.md` | Final research report |
| `audit.json` | Quality audit score + hallucinations + omissions |
| `tool_log.jsonl` | Detailed log of every tool call made |
| `findings_round_*.json` | Intermediate findings per round |
| `chart_*.png` | Any charts generated during report writing |

---

## Phase 3: Presentation (Chat with Results)

After execution completes, the session enters `"presentation"` state. You can now chat with the agent about the findings:

```
POST /api/sessions/{session_id}/chat
```

**Request Body**:
```json
{
  "message": "Summarize the key findings about the jute sector impact",
  "model": null
}
```

**Response** `200`:
```json
{
  "reply": "The jute sector stands to benefit significantly from the bag policy shift...",
  "state": "presentation"
}
```

In presentation phase, the agent:
- References the completed report and findings
- Can search for additional information if asked
- Can generate additional outputs (executive brief, slides outline, etc.) via `write_file`
- Suggests next research steps

If you send a message during `presentation`, the session **transitions back to `planning`** so you can iterate on the plan and re-execute if needed.

---

## Utility Endpoints

### List All Sessions

```
GET /api/sessions
```

**Response** `200`:
```json
{
  "sessions": [
    {
      "id": "a1b2c3d4e5f6",
      "title": "Reusable Bags Bangladesh",
      "state": "presentation",
      "plan": "...",
      "created_at": "...",
      "updated_at": "..."
    }
  ]
}
```

### Get Single Session

```
GET /api/sessions/{session_id}
```

**Response** `200`: Same shape as create response.

### Update Session

```
PATCH /api/sessions/{session_id}
```

**Request Body** (all fields optional):
```json
{
  "title": "New Title",
  "state": "planning",
  "plan": "Updated plan text..."
}
```

**Response** `200`: Updated session object.

### Delete Session

```
DELETE /api/sessions/{session_id}
```

**Response** `200`:
```json
{
  "status": "deleted"
}
```

Deletes the session + all output files for that session.

### Get Chat History

```
GET /api/sessions/{session_id}/messages
```

**Response** `200`:
```json
{
  "messages": [
    {
      "id": 1,
      "session_id": "a1b2c3d4e5f6",
      "role": "user",
      "content": "I want to research...",
      "tool_call_id": null,
      "metadata": null,
      "created_at": "..."
    },
    {
      "id": 2,
      "session_id": "a1b2c3d4e5f6",
      "role": "assistant",
      "content": "Great topic!...",
      "tool_call_id": null,
      "metadata": null,
      "created_at": "..."
    }
  ]
}
```

Roles: `user`, `assistant`, `tool`. When `role` is `tool`, `tool_call_id` is set. When the assistant made tool calls, `metadata` contains a JSON string with `{"tool_calls": [...]}`.

### Get Tool Traces

```
GET /api/sessions/{session_id}/traces
```

**Response** `200`:
```json
{
  "traces": [
    {
      "id": 1,
      "session_id": "a1b2c3d4e5f6",
      "step": 1,
      "tool_name": "serper_search",
      "tool_args": "{\"query\": \"Bangladesh plastic bag ban 2025\"}",
      "tool_result": "{\"results\": [...]}",
      "duration_ms": 1200,
      "created_at": "..."
    }
  ]
}
```

### List Output Files

```
GET /api/sessions/{session_id}/outputs
```

**Response** `200`:
```json
{
  "outputs": [
    {
      "id": 1,
      "session_id": "a1b2c3d4e5f6",
      "filename": "report.md",
      "file_size": 27648,
      "file_type": "text/markdown",
      "created_at": "..."
    },
    {
      "id": 2,
      "session_id": "a1b2c3d4e5f6",
      "filename": "synthesis.md",
      "file_size": 15360,
      "file_type": "text/markdown",
      "created_at": "..."
    }
  ]
}
```

### Download an Output File

```
GET /api/sessions/{session_id}/outputs/{filename}
```

Returns the raw file with proper `Content-Type` header. Supported types: `.md`, `.txt`, `.csv`, `.json`, `.html`, `.py`, `.png`, `.jpg`, `.svg`, `.pdf`. Anything else gets `application/octet-stream`.

### Get Per-Session Stats (Persistent)

```
GET /api/sessions/{session_id}/stats
```

Reads from persisted files (`tool_log.jsonl`, `trace.jsonl`, `sources.json`, `audit.json`). Works even after page refresh or returning to a completed session — no need to rely on in-memory SSE counters.

**Response** `200`:
```json
{
  "session_id": "a1b2c3d4e5f6",
  "state": "presentation",
  "total_searches": 62,
  "total_subagents": 15,
  "sources_collected": 38,
  "errors": 0,
  "elapsed_s": 127.3,
  "audit_score": 92,
  "rounds": [
    {
      "round": 1,
      "searches": 18,
      "subagents": 3,
      "queries": ["Bangladesh plastic bag ban 2025", "..."]
    },
    {
      "round": 2,
      "searches": 20,
      "subagents": 4,
      "queries": ["Bangladesh jute export policy", "..."]
    },
    {
      "round": "catchup",
      "searches": 8,
      "subagents": 2,
      "queries": ["..."]
    }
  ],
  "pipeline": [
    { "phase": "research_loop", "status": "done" },
    { "phase": "adversarial", "status": "done" },
    { "phase": "synthesis", "status": "done" },
    { "phase": "outline_generation", "status": "done" },
    { "phase": "section_mapping", "status": "done" },
    { "phase": "section_drafting", "status": "done" },
    { "phase": "iterative_refinement", "status": "done" },
    { "phase": "quality_audit", "status": "done" },
    { "phase": "citation_validation", "status": "done" },
    { "phase": "presentation", "status": "done" }
  ],
  "phase_timestamps": {
    "adversarial": 1747580000.12,
    "synthesis": 1747580020.45,
    "section_drafting": 1747580100.67,
    "quality_audit": 1747580120.89,
    "presentation": 1747580140.23
  }
}
```

Fields:
- `total_searches` (int) — total search tool calls across all subagents
- `total_subagents` (int) — number of subagent runs
- `sources_collected` (int) — unique sources from `sources.json`
- `errors` (int) — subagent runs that failed
- `elapsed_s` (float | null) — seconds from research start to presentation (null if still running or no trace data)
- `audit_score` (int | null) — quality audit score 0-100 (null if audit hasn't run yet)
- `rounds` (array) — per-round breakdown with search counts and queries. `"catchup"` is the extra round for weak topics
- `pipeline` (array) — ordered list of execution phases with `status`: `"done"`, `"active"`, or `"pending"`
- `phase_timestamps` (object) — Unix timestamps for each phase transition

**Frontend usage**: Poll this endpoint during execution to update the Progress tab, or call once after page refresh to restore the pipeline state. Combine with SSE events for real-time updates.

### Get Global Token Stats

```
GET /api/stats
```

Cumulative counters across all sessions since server start. **Reset on server restart.**
```json
{
  "research_pool": {
    "models": {
      "llama-3.3-70b-versatile": {
        "name": "llama-3.3-70b-versatile",
        "requests": 45,
        "errors": 2,
        "prompt_tokens": 120000,
        "completion_tokens": 35000
      }
    },
    "total_requests": 45,
    "total_errors": 2
  },
  "report_pool": {
    "models": {
      "openai/gpt-oss-120b": {
        "name": "openai/gpt-oss-120b",
        "requests": 12,
        "errors": 0,
        "prompt_tokens": 80000,
        "completion_tokens": 25000
      }
    },
    "total_requests": 12,
    "total_errors": 0
  },
  "groq_direct": {
    "openai/gpt-oss-120b": {
      "requests": 8,
      "errors": 0,
      "prompt_tokens": 50000,
      "completion_tokens": 15000
    }
  },
  "tools": {
    "total_calls": 52,
    "total_duration_ms": 45000,
    "calls_by_tool": {
      "serper_search": 30,
      "exa_search": 12,
      "openalex_search": 5,
      "scrape_url": 8
    }
  }
}
```

Three separate token tracking pools:
- **research_pool** — model_pool used by subagents and query generation
- **report_pool** — report writing (outline, section drafting, refinement)
- **groq_direct** — synthesis, audit, section mapping, citation validation

### Reset Stats

```
POST /api/stats/reset
```

**Response** `200`:
```json
{
  "status": "reset"
}
```

---

## Complete End-to-End Flow (Frontend Perspective)

```
1. POST /api/sessions {"title": "My Research"}
   → Get session_id

2. Loop: POST /api/sessions/{id}/chat {"message": "..."}
   → Show reply in chat UI
   → Check response.state for phase transitions
   → Agent asks questions, proposes plan, iterates

3. When user approves plan:
   → System auto-saves plan (<<<PLAN_READY>>> marker)
   → Verify: GET /api/sessions/{id}/plan

4. POST /api/sessions/{id}/execute {"depth": "regular"}
   → Open SSE connection
   → Display real-time events:
     - tool_call → show "Searching: <query>"
     - text → show progress messages
     - file_created → show "Report generated!"
     - state_change → update UI phase
     - done → close connection
   → Optionally poll GET /api/sessions/{id}/stats for persistent progress data

5. On page refresh or re-visiting a session:
   → GET /api/sessions/{id}/stats
   → Restores rounds, pipeline phases, search counts, audit score
   → No need for SSE replay

6. GET /api/sessions/{id}/outputs
   → List all generated files

7. GET /api/sessions/{id}/outputs/report.md
   → Download/display the report

8. Loop: POST /api/sessions/{id}/chat {"message": "..."}
   → Presentation phase chat about findings
   → Agent references the report, answers follow-ups
```

---

## Error Handling

| HTTP Code | Meaning |
|-----------|---------|
| `404` | Session/file not found |
| `400` | Bad request (no plan, missing fields) |
| `409` | Session is executing — chat not allowed |
| `500` | Server error (API failure, etc.) |

Error response body:
```json
{
  "detail": "Human-readable error message"
}
```

---

## Chat Restrictions

- During `"executing"` state, chat returns `409` — you must wait for the SSE stream to emit `done`
- During `"presentation"`, sending a chat message silently transitions back to `"planning"` — this lets users iterate on the plan
- The `_chat_loop` has a max of 15 ReAct steps per message — the agent can call tools (search, write_file) during chat, not just talk
