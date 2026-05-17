# Research Agent v2 — Setup Guide

## Quick Start

```bash
conda create -n researcher python=3.11 -y
conda activate researcher
pip install -r requirements.txt
```

Create a `.env` file (see below), then run:

```bash
# CLI mode (backward compatible)
python -m research_agent.agent.agent -p "your question here"

# Server mode (new)
uvicorn research_agent.api.server:app --reload
```

---

## Project Structure

```
claudesdkdeepresearch/
├── .env                        # all config, toggles, and API keys
├── research_agent/
│   ├── __init__.py             # exports ResearchAgent, OUTPUT_DIR
│   ├── agent/
│   │   ├── __init__.py         # re-exports agent classes
│   │   ├── agent.py            # ResearchAgent core (3-phase stateful agent)
│   │   ├── subagent.py         # Subagent and CitationAgent
│   │   ├── model_pool.py       # Round-robin multi-model pool
│   │   └── prompts.py          # Phase-aware system prompts
│   ├── api/
│   │   ├── __init__.py         # re-exports SSE events, Pydantic models
│   │   ├── server.py           # FastAPI server with SSE streaming
│   │   ├── models.py           # Pydantic request/response models
│   │   └── sse.py              # SSE event types
│   ├── core/
│   │   ├── __init__.py         # re-exports db, ToolExecutor, RateLimiterRegistry
│   │   ├── db.py               # SQLite schema + async CRUD
│   │   ├── tool_executor.py    # Parallel tool execution with rate limiting
│   │   └── rate_limiter.py     # Per-tool rate limiter registry
│   └── tools/
│       ├── __init__.py         # registry — loads only enabled tools from .env
│       ├── tavily.py           # web search, extract, crawl, map, research
│       ├── exa.py              # semantic search, find similar, cited answers
│       ├── academic.py         # 9 academic paper APIs
│       ├── utility.py          # calculator, shell, time, file read
│       ├── sandbox.py          # execute_python tool (subprocess sandbox)
│       └── file_output.py      # write_file tool (save research outputs)
├── tests/
│   ├── test_multiagent.py      # Multi-agent E2E test
│   └── test_report.py          # Report writing test
├── static/
│   └── ui.html                 # Web UI
├── output/                     # generated files per session
│   └── {session_id}/
└── research.db                 # SQLite database (auto-created)
```

---

## The `.env` File

```env
# ── LLM (OpenAI-compatible — swap by changing URL + model) ──

# Groq (cloud, fast)
BASE_URL=https://api.groq.com/openai/v1
API_KEY=gsk_your_groq_key_here
MODEL=llama-3.3-70b-versatile

# Ollama (local)
# BASE_URL=http://localhost:11434/v1
# API_KEY=ollama
# MODEL=huihui_ai/qwen3.5-abliterated:9b

# ── Tool Toggles (true / false) ──
ENABLE_TAVILY=true
ENABLE_EXA=true
ENABLE_OPENALEX=true
ENABLE_SEMANTIC_SCHOLAR=true
ENABLE_ARXIV=true
ENABLE_PUBMED=true
ENABLE_CORE=false
ENABLE_CROSSREF=true
ENABLE_UNPAYWALL=true
ENABLE_EUROPE_PMC=false
ENABLE_PAPERS_WITH_CODE=true
ENABLE_CALCULATOR=true
ENABLE_SHELL=true
ENABLE_FILE_READ=true

# ── New Tools (v2) ──
ENABLE_SANDBOX=true       # Python execution sandbox
ENABLE_FILE_OUTPUT=true   # Save research outputs to files

# ── API Keys ──
TAVILY_API_KEY=
EXA_API_KEY=
SEMANTIC_SCHOLAR_API_KEY=
PUBMED_API_KEY=
CORE_API_KEY=
PAPERS_WITH_CODE_API_KEY=
```

---

## Where to Get API Keys

### LLM Providers (pick one)

| Provider | Key URL | Free? | Notes |
|---|---|---|---|
| **Groq** | https://console.groq.com/keys | Free tier available | Fast inference, tool calling support |
| **Ollama** | No key needed | Free | Runs locally, install from https://ollama.com |

### Search Tools

| Tool | Key URL | Free Tier | What it does |
|---|---|---|---|
| **Tavily** | https://tavily.com | 1,000 credits/mo | Web search, extract, crawl, map, research agent |
| **Exa** | https://exa.ai | 1,000 requests/mo | Semantic search, find similar pages, cited answers |

### Academic APIs

| API | Key URL | Free? | Why get a key? |
|---|---|---|---|
| **Semantic Scholar** | https://www.semanticscholar.org/product/api#api-key | Yes | Higher rate limits (1 req/s → more). Works without key but slower. |
| **PubMed** | https://www.ncbi.nlm.nih.gov/account/settings/ | Yes | 10 req/s with key vs 3 req/s without. Create NCBI account → Settings → API Key. |
| **CORE** | https://core.ac.uk/services | Freemium | Required for `core_search`. 1,000 req/day on free tier. Full-text access to open access papers. |
| **Papers With Code** | https://paperswithcode.com | Yes | Higher rate limits. Works without key. |

**No key needed for:**
- **OpenAlex** — free, generous limits (100 req/s with email). Add `?mailto=you@email.com` to queries automatically.
- **arXiv** — free, no auth. ~20 req/min soft limit.
- **CrossRef** — free, 50 req/s. Add `mailto` for priority queue.
- **Unpaywall** — free, 100K req/day. Just needs an email.
- **Europe PMC** — free, no auth.

---

## Usage

```bash
conda activate researcher

# Single prompt
python -m research_agent.agent.agent -p "What is RAG? Search the web and give me sources."

# Interactive mode
python -m research_agent.agent.agent

# Use a specific model
python -m research_agent.agent.agent -m llama-3.1-8b-instant -p "Summarize this paper"

# More agent steps for complex research
python -m research_agent.agent.agent --max-steps 20 -p "Do deep research on quantum computing"
```

---

## Server Mode (v2)

Start the FastAPI server:

```bash
uvicorn research_agent.api.server:app --reload
```

The server runs at `http://localhost:8000`. API docs at `http://localhost:8000/docs`.

### Agent Phases

```
planning  →  executing  →  presentation
   ↑                           |
   └───────────────────────────┘
        (user starts new research)
```

### API Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/sessions` | Create session |
| GET | `/api/sessions` | List sessions |
| GET | `/api/sessions/{id}` | Get session details |
| PATCH | `/api/sessions/{id}` | Update state/plan |
| DELETE | `/api/sessions/{id}` | Delete session |
| POST | `/api/sessions/{id}/chat` | Chat (planning/presentation) |
| POST | `/api/sessions/{id}/execute` | Execute research (SSE stream) |
| GET | `/api/sessions/{id}/messages` | Get message history |
| GET | `/api/sessions/{id}/traces` | Get tool call traces |
| GET | `/api/sessions/{id}/outputs` | List generated files |
| GET | `/api/sessions/{id}/outputs/{filename}` | Download file |

### Example Flow

```bash
# 1. Create a session
curl -X POST http://localhost:8000/api/sessions \
  -H "Content-Type: application/json" \
  -d '{"title": "AI Safety Research"}'

# 2. Chat to plan research
curl -X POST http://localhost:8000/api/sessions/{id}/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "Research the current state of AI alignment research"}'

# 3. Execute research (SSE stream)
curl -X POST http://localhost:8000/api/sessions/{id}/execute \
  -H "Content-Type: application/json" \
  -d '{"max_steps": 25}'

# 4. Get generated files
curl http://localhost:8000/api/sessions/{id}/outputs

# 5. Download a file
curl http://localhost:8000/api/sessions/{id}/outputs/report.md
```

---

## Tool Reference

### Web Search (Tavily)
| Tool | Description | Credits |
|---|---|---|
| `tavily_search` | Web search with AI answer | 1–2 |
| `tavily_extract` | Extract clean content from URLs | 1 per 5 URLs |
| `tavily_crawl` | Crawl a website recursively | 3–5 per 10 pages |
| `tavily_map` | Discover all URLs on a site | 1 per 10 pages |
| `tavily_research` | Autonomous deep research with citations | 15–250 |

### Semantic Search (Exa)
| Tool | Description | Cost/1k |
|---|---|---|
| `exa_search` | Neural/semantic web search | $7 |
| `exa_find_similar` | Find pages similar to a URL | $7 |
| `exa_answer` | Cited answers from the web | $5 |

### Academic Papers
| Tool | Source | Returns |
|---|---|---|
| `openalex_search` | OpenAlex (250M+ works) | Papers with citations, authors, OA status |
| `openalex_citations` | OpenAlex | Papers citing a given work |
| `semantic_scholar_search` | Semantic Scholar | Papers with rich citation graphs |
| `semantic_scholar_paper` | Semantic Scholar | Full paper details + citations + references |
| `semantic_scholar_recommendations` | Semantic Scholar | Related papers based on a seed paper |
| `arxiv_search` | arXiv | Preprints in CS, physics, math, bio |
| `pubmed_search` | PubMed/NCBI | Biomedical literature |
| `core_search` | CORE | Open access papers with full text |
| `crossref_search` | CrossRef | Scholarly metadata, DOIs, references |
| `unpaywall_lookup` | Unpaywall | Free PDF links for any DOI |
| `europe_pmc_search` | Europe PMC | Life sciences with some full text |
| `papers_with_code_search` | Papers With Code | ML/AI papers + code + benchmarks |

### Utilities
| Tool | Description |
|---|---|
| `calculator` | Math expressions |
| `run_shell_command` | Execute shell commands |
| `get_current_time` | Current date/time |
| `read_file` | Read file contents |

### Data Science (v2)
| Tool | Phase | Description |
|---|---|---|
| `execute_python` | Execution only | Run Python code with numpy, pandas, matplotlib, scipy |
| `write_file` | Execution + Presentation | Save content to files in session output directory |

---

## Switching LLM Providers

Just change 3 lines in `.env`:

```env
# To Groq
BASE_URL=https://api.groq.com/openai/v1
API_KEY=gsk_...
MODEL=llama-3.3-70b-versatile

# To Ollama
# BASE_URL=http://localhost:11434/v1
# API_KEY=ollama
# MODEL=huihui_ai/qwen3.5-abliterated:9b
```

Any OpenAI-compatible provider works — just set `BASE_URL`, `API_KEY`, and `MODEL`.

---

## Enabling / Disabling Tools

Toggle any tool from `.env` without touching code:

```env
ENABLE_ARXIV=false        # disable arXiv
ENABLE_PUBMED=true        # enable PubMed
ENABLE_TAVILY=false       # disable Tavily entirely
ENABLE_SHELL=false        # disable shell access (safer)
```

Tools with missing API keys are automatically skipped even if enabled.

---

## Troubleshooting

**`SSL_CERT_FILE` error on Windows/Conda:**
The agent handles this automatically. If it still fails, run:
```bash
export SSL_CERT_FILE=$(python -c "import certifi; print(certifi.where())")
```

**`429 Too Many Requests` from academic APIs:**
- arXiv: wait a few seconds between requests, soft limit ~20/min
- Semantic Scholar: get a free API key for higher limits
- PubMed: get a free NCBI API key (3→10 req/s)

**`tool call validation failed` errors:**
The agent automatically loosens schema types for Groq/Llama compatibility. If it persists, try a different model.

**Model returns empty content:**
Some Ollama models (Qwen 3.5) use a `reasoning` field. The agent handles this. Increase `max_tokens` in `agent.py` if responses are cut short.

**Unicode encoding errors on Windows:**
Run with `python -X utf8 agent.py` or set `PYTHONUTF8=1` in your environment.
