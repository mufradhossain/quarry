# Quarry

**Autonomous Research Intelligence Engine** — From raw information to structured knowledge.

Quarry is an autonomous research engine that mines the web and academic world to produce publication-grade intelligence. It plans, dispatches parallel subagents to search academic and web sources, synthesizes findings into a deduplicated fact sheet, and writes a publication-quality report with inline citations and charts.

## Architecture

```
User Query
    │
    ▼
┌──────────────┐     ┌─────────────────────────────────────────┐
│  Phase 1:    │     │  Phase 1.5: Parallel Subagents          │
│  Planning    │────▶│  (search, extract, cite per query)      │
└──────────────┘     └──────────────┬──────────────────────────┘
                                   │
                     ┌─────────────▼─────────────┐
                     │  Phase 1.6: Synthesis      │
                     │  (dedup, thematic organize) │
                     └─────────────┬─────────────┘
                                   │
                     ┌─────────────▼─────────────┐
                     │  Phase 2: Report Writing   │
                     │  (single-pass from synthesis│
                     │   + polish + quality audit) │
                     └─────────────┬─────────────┘
                                   │
                                   ▼
                          output/{session}/
                          ├── report.md
                          ├── synthesis.md
                          ├── audit.json
                          └── *.png (charts)
```

## Quick Start

```bash
# 1. Create environment
conda create -n researcher python=3.11 -y
conda activate researcher
pip install -r requirements.txt

# 2. Configure .env
cp .env.example .env
# Edit .env with your API keys and LLM provider settings

# 3. Start Jina Reader (required for web scraping)
docker run -d -p 3000:3000 jinaai/reader:latest

# 4a. Web UI — start backend + frontend
uvicorn research_agent.api.server:app --reload
cd frontend && npm install && npm run dev
# Open http://localhost:5173

# 4b. CLI — one-shot research
python -m research_agent.agent.agent -p "your research question"
```

## Jina Reader Docker Setup

The agent uses Jina Reader for web content extraction. Run it locally via Docker:

```bash
docker run -d -p 3000:3000 jinaai/reader:latest
```

Set in `.env`:
```env
JINA_READER_URL=http://localhost:3000
```

**Troubleshooting:**
- If port 3000 is in use, change the port: `docker run -d -p 3001:3000 jinaai/reader:latest` and update `JINA_READER_URL`
- Verify it's running: `curl http://localhost:3000/`
- The agent falls back to Tavily extract if Jina is unavailable

## Running Modes

### Web UI (React + FastAPI)

The recommended way to use Quarry. A 3-column interface with chat, execution progress, and report viewing.

```bash
# Terminal 1 — Backend (serves API on :8000)
uvicorn research_agent.api.server:app --reload

# Terminal 2 — Frontend dev server (proxies API calls to :8000)
cd frontend
npm install
npm run dev
# Open http://localhost:5173
```

In production, `npm run build` outputs to `frontend/dist/`, which FastAPI serves at `http://localhost:8000/static/`.

### Server (API + SSE streaming)

```bash
uvicorn research_agent.api.server:app --reload
# API docs at http://localhost:8000/docs
```

### CLI — Interactive

```bash
python -m research_agent.agent.agent
```

### CLI — One-shot

```bash
python -m research_agent.agent.agent -p "your research question"
python -m research_agent.agent.agent -m llama-3.1-8b-instant -p "Summarize this paper"
python -m research_agent.agent.agent --max-steps 20 -p "Deep research on quantum computing"
```

### Runner Script

```bash
python run_research.py   # Runs a pre-built research plan and prints stats
```

## Depth Modes

Control research depth via `TARGET_SEARCHES` in `.env`:

| Mode | `TARGET_SEARCHES` | Subagents | Best for |
|------|-------------------|-----------|----------|
| Quick | 20 | ~4 | Simple questions, fast answers |
| Regular | 100 | ~20 | Balanced depth and speed |
| Deep | 250 (default) | ~50 | Comprehensive research reports |

## API Endpoints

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
| GET | `/api/sessions/{id}/events` | Replay past execution events |
| GET | `/api/sessions/{id}/stats` | Session statistics |

## Output Structure

Each research session writes to `output/{session_id}/`:

```
output/{session_id}/
├── report.md          # Final cohesive research report
├── synthesis.md       # Deduplicated thematic fact sheet
├── audit.json         # Quality audit score and issues
├── raw_findings.json  # Raw subagent outputs (for debugging)
├── sources.json       # All collected sources
├── tool_log.jsonl     # Tool call trace
├── trace.jsonl        # Detailed execution trace
└── *.png              # Charts generated by execute_python
```

## Environment Variables

### LLM Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `BASE_URL` | `http://localhost:11434/v1` | OpenAI-compatible API base URL |
| `API_KEY` | `ollama` | API key |
| `MODEL` | *(provider-specific)* | Model name |
| `REPORT_MODEL` | *(same as MODEL)* | Separate model for report writing |

### Research Parameters

| Variable | Default | Description |
|----------|---------|-------------|
| `TARGET_SEARCHES` | `250` | Target number of searches to perform |
| `MAX_ROUNDS` | `15` | Maximum rounds of subagent dispatch |
| `QUERIES_PER_ROUND` | `5` | Subagents dispatched per round |
| `SUBAGENT_MAX_STEPS` | `20` | Max tool calls per subagent |
| `MIN_SEARCHES_PER_SA` | `4` | Minimum searches per subagent |
| `MAX_PARALLEL_TOOLS` | `3` | Max parallel tool calls per step |
| `REPORT_MAX_TOKENS` | `32768` | Max tokens for report generation |
| `MAX_STEPS` | `80` | Max agent steps in chat mode |

### Tool Toggles

| Variable | Default | Description |
|----------|---------|-------------|
| `ENABLE_TAVILY` | `true` | Web search, extract, crawl, map, research |
| `ENABLE_EXA` | `true` | Semantic search, find similar, cited answers |
| `ENABLE_OPENALEX` | `true` | OpenAlex academic search |
| `ENABLE_SEMANTIC_SCHOLAR` | `true` | Semantic Scholar papers |
| `ENABLE_ARXIV` | `true` | arXiv preprints |
| `ENABLE_PUBMED` | `true` | PubMed biomedical literature |
| `ENABLE_CORE` | `false` | CORE open access papers |
| `ENABLE_CROSSREF` | `true` | CrossRef scholarly metadata |
| `ENABLE_UNPAYWALL` | `true` | Unpaywall free PDF links |
| `ENABLE_EUROPE_PMC` | `false` | Europe PMC life sciences |
| `ENABLE_PAPERS_WITH_CODE` | `true` | ML/AI papers with code |
| `ENABLE_SANDBOX` | `true` | Python execution sandbox |
| `ENABLE_FILE_OUTPUT` | `true` | Save outputs to files |
| `ENABLE_CALCULATOR` | `true` | Math expressions |
| `ENABLE_SHELL` | `true` | Shell command execution |
| `ENABLE_FILE_READ` | `true` | Read file contents |

## Tool Reference

### Web Search (Tavily)
| Tool | Description |
|---|---|
| `tavily_search` | Web search with AI answer |
| `tavily_extract` | Extract clean content from URLs |
| `tavily_crawl` | Crawl a website recursively |
| `tavily_map` | Discover all URLs on a site |
| `tavily_research` | Autonomous deep research with citations |

### Semantic Search (Exa)
| Tool | Description |
|---|---|
| `exa_search` | Neural/semantic web search |
| `exa_find_similar` | Find pages similar to a URL |
| `exa_answer` | Cited answers from the web |

### Academic Papers
| Tool | Source |
|---|---|
| `openalex_search` | OpenAlex (250M+ works) |
| `openalex_citations` | Papers citing a given work |
| `semantic_scholar_search` | Semantic Scholar |
| `semantic_scholar_paper` | Full paper details + citations |
| `semantic_scholar_recommendations` | Related papers |
| `arxiv_search` | arXiv preprints |
| `pubmed_search` | PubMed/NCBI |
| `core_search` | CORE open access |
| `crossref_search` | CrossRef metadata, DOIs |
| `unpaywall_lookup` | Free PDF links for any DOI |
| `europe_pmc_search` | Europe PMC life sciences |
| `papers_with_code_search` | ML/AI papers + code |

### Data Science & Utilities
| Tool | Description |
|---|---|
| `execute_python` | Run Python with numpy, pandas, matplotlib |
| `write_file` | Save content to session output directory |
| `calculator` | Math expressions |
| `run_shell_command` | Execute shell commands |
| `get_current_time` | Current date/time |
| `read_file` | Read file contents |

## API Keys

| Service | Env Variable | Free? | Notes |
|---------|-------------|-------|-------|
| **LLM Provider** | `BASE_URL` + `API_KEY` | Varies | Ollama (free, local), Groq (free tier), OpenAI, etc. |
| **Serper** | `SERPER_API_KEY` | 2,500 free/mo | Google search API |
| **Tavily** | `TAVILY_API_KEY` | 1,000 free/mo | Web search + extraction |
| **Exa** | `EXA_API_KEY` | Free tier | Semantic web search |
| **Semantic Scholar** | `SEMANTIC_SCHOLAR_API_KEY` | Free | Academic paper search |
| **Groq** | `GROQ_API_KEY` | Free tier | Used for citation validation |
| **PubMed** | `PUBMED_API_KEY` | Free | Biomedical literature |
| OpenAlex | — | Free | No key needed |
| arXiv | — | Free | No key needed |
| CrossRef | — | Free | No key needed |
| Unpaywall | — | Free | Set `UNPAYWALL_EMAIL` |
