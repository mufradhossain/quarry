"""Academic paper APIs: OpenAlex, Semantic Scholar, arXiv, PubMed, CORE,
CrossRef, Unpaywall, Europe PMC, Papers With Code."""

import logging
import os
import json
import time
import urllib.parse
import xml.etree.ElementTree as ET

import httpx

from research_agent.core.tracer import trace

logger = logging.getLogger(__name__)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get(url, params=None, headers=None):
    r = httpx.get(url, params=params, headers=headers, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.json()


def _get_xml(url, params=None):
    r = httpx.get(url, params=params, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return ET.fromstring(r.text)


def _compact(data, max_items=10):
    """Return json string, trimming long lists."""
    s = json.dumps(data, indent=2, ensure_ascii=False)
    if len(s) > 8000:
        return s[:8000] + "\n... (truncated)"
    return s


# ── Tool Schemas ──────────────────────────────────────────────────────────────

TOOLS = [
    # --- OpenAlex ---
    {
        "type": "function",
        "function": {
            "name": "openalex_search",
            "description": "Search academic papers via OpenAlex. 250M+ works with citations, authors, institutions, open access status. Best for broad academic discovery.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "per_page": {"type": "integer", "description": "Results per page (default: 5, max: 50)"},
                    "filter": {"type": "string", "description": "OpenAlex filter, e.g. 'type:article,from_publication_date:2024-01-01'"},
                    "sort": {"type": "string", "description": "Sort field, e.g. 'cited_by_count:desc' or 'publication_date:desc'"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "openalex_citations",
            "description": "Get papers that cite a given work (using OpenAlex ID or DOI). Returns citing papers with citation counts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "work_id": {"type": "string", "description": "OpenAlex ID (e.g. 'W12345') or DOI (e.g. '10.1234/...')"},
                    "per_page": {"type": "integer", "description": "Results (default: 5)"},
                },
                "required": ["work_id"],
            },
        },
    },
    # --- Semantic Scholar ---
    {
        "type": "function",
        "function": {
            "name": "semantic_scholar_search",
            "description": "Search academic papers via Semantic Scholar. Rich citation graphs, abstracts, and paper recommendations. Good for citation-aware research.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "limit": {"type": "integer", "description": "Number of results (default: 5, max: 100)"},
                    "year": {"type": "string", "description": "Year range, e.g. '2020-' or '2020-2024'"},
                    "fields_of_study": {"type": "array", "items": {"type": "string"}, "description": "Filter by field, e.g. ['Computer Science', 'Medicine']"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "semantic_scholar_paper",
            "description": "Get details of a specific paper by its Semantic Scholar paper ID or DOI. Returns title, abstract, citations, references.",
            "parameters": {
                "type": "object",
                "properties": {
                    "paper_id": {"type": "string", "description": "Semantic Scholar ID, DOI, or arXiv ID (e.g. '649def34f8be52c8b66281af98ae884c09aef38b' or 'DOI:10.1234/...' or 'ArXiv:2401.00001')"},
                },
                "required": ["paper_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "semantic_scholar_recommendations",
            "description": "Get paper recommendations based on a seed paper. Finds related papers using Semantic Scholar's recommendation engine.",
            "parameters": {
                "type": "object",
                "properties": {
                    "paper_id": {"type": "string", "description": "Seed paper ID (Semantic Scholar ID or DOI)"},
                    "limit": {"type": "integer", "description": "Number of recommendations (default: 5)"},
                },
                "required": ["paper_id"],
            },
        },
    },
    # --- arXiv ---
    {
        "type": "function",
        "function": {
            "name": "arxiv_search",
            "description": "Search preprints on arXiv. Covers physics, math, CS, bio, finance, stats, ECE. Returns titles, authors, abstracts, PDF links.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query (supports arXiv query syntax like 'ti:title AND au:author')"},
                    "max_results": {"type": "integer", "description": "Number of results (default: 5, max: 50)"},
                    "sort_by": {
                        "type": "string",
                        "enum": ["relevance", "lastUpdatedDate", "submittedDate"],
                        "description": "Sort order (default: relevance)",
                    },
                },
                "required": ["query"],
            },
        },
    },
    # --- PubMed ---
    {
        "type": "function",
        "function": {
            "name": "pubmed_search",
            "description": "Search biomedical literature via PubMed/NCBI. 36M+ citations in life sciences and medicine. Returns titles, authors, abstracts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query (supports PubMed query syntax)"},
                    "max_results": {"type": "integer", "description": "Number of results (default: 5, max: 50)"},
                    "sort": {
                        "type": "string",
                        "enum": ["relevance", "pub_date"],
                        "description": "Sort order (default: relevance)",
                    },
                },
                "required": ["query"],
            },
        },
    },
    # --- CORE ---
    {
        "type": "function",
        "function": {
            "name": "core_search",
            "description": "Search open access papers via CORE. Unique in providing full text of open access articles from thousands of repositories worldwide.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "limit": {"type": "integer", "description": "Number of results (default: 5, max: 100)"},
                },
                "required": ["query"],
            },
        },
    },
    # --- CrossRef ---
    {
        "type": "function",
        "function": {
            "name": "crossref_search",
            "description": "Search scholarly metadata via CrossRef. Good for DOI resolution, reference lists, publisher info, and clean bibliographic data.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "rows": {"type": "integer", "description": "Number of results (default: 5, max: 100)"},
                    "filter": {"type": "string", "description": "CrossRef filter, e.g. 'from-pub-date:2024'"},
                },
                "required": ["query"],
            },
        },
    },
    # --- Unpaywall ---
    {
        "type": "function",
        "function": {
            "name": "unpaywall_lookup",
            "description": "Find open access (free) versions of a paper by its DOI. Returns the best OA URL — PDF or repository link.",
            "parameters": {
                "type": "object",
                "properties": {
                    "doi": {"type": "string", "description": "DOI of the paper (e.g. '10.1038/nature12373')"},
                },
                "required": ["doi"],
            },
        },
    },
    # --- Europe PMC ---
    {
        "type": "function",
        "function": {
            "name": "europe_pmc_search",
            "description": "Search life sciences literature via Europe PMC. Includes full text for open access articles, citations, and grant information.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "pageSize": {"type": "integer", "description": "Number of results (default: 5, max: 100)"},
                },
                "required": ["query"],
            },
        },
    },
    # --- Papers With Code ---
    {
        "type": "function",
        "function": {
            "name": "papers_with_code_search",
            "description": "Search ML/AI papers with code and benchmarks via Papers With Code. Find SOTA results, implementations, datasets, and methods.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "limit": {"type": "integer", "description": "Number of results (default: 5)"},
                },
                "required": ["query"],
            },
        },
    },
]


# ── Implementations ───────────────────────────────────────────────────────────

def _openalex_search(args):
    email = os.getenv("OPENALEX_EMAIL", "")
    params = {
        "search": args["query"],
        "per_page": args.get("per_page", 5),
    }
    if args.get("filter"):
        params["filter"] = args["filter"]
    if args.get("sort"):
        params["sort"] = args["sort"]
    if email:
        params["mailto"] = email

    data = _get("https://api.openalex.org/works", params=params)
    results = []
    for w in data.get("results", []):
        results.append({
            "title": w.get("title", ""),
            "doi": w.get("doi", ""),
            "publication_year": w.get("publication_year"),
            "cited_by_count": w.get("cited_by_count", 0),
            "authors": [a.get("author", {}).get("display_name", "") for a in w.get("authorships", [])],
            "open_access": w.get("open_access", {}).get("oa_status", ""),
            "url": w.get("id", ""),
        })
    return _compact(results)


def _openalex_citations(args):
    work_id = args["work_id"]
    if work_id.startswith("10."):
        work_id = f"https://doi.org/{work_id}"
    email = os.getenv("OPENALEX_EMAIL", "")
    params = {
        "filter": f"cites:{work_id}",
        "per_page": args.get("per_page", 5),
        "sort": "cited_by_count:desc",
    }
    if email:
        params["mailto"] = email

    data = _get("https://api.openalex.org/works", params=params)
    results = []
    for w in data.get("results", []):
        results.append({
            "title": w.get("title", ""),
            "doi": w.get("doi", ""),
            "year": w.get("publication_year"),
            "cited_by_count": w.get("cited_by_count", 0),
        })
    return _compact(results)


def _semantic_scholar_search(args):
    api_key = os.getenv("SEMANTIC_SCHOLAR_API_KEY", "")
    headers = {}
    if api_key:
        headers["x-api-key"] = api_key

    params = {
        "query": args["query"],
        "limit": args.get("limit", 5),
        "fields": "title,abstract,year,citationCount,authors,url,externalIds,openAccessPdf",
    }
    if args.get("year"):
        params["year"] = args["year"]
    if args.get("fields_of_study"):
        params["fieldsOfStudy"] = ",".join(args["fields_of_study"])

    data = _get("https://api.semanticscholar.org/graph/v1/paper/search", params=params, headers=headers)
    results = []
    for p in data.get("data", []):
        entry = {
            "title": p.get("title", ""),
            "year": p.get("year"),
            "citation_count": p.get("citationCount", 0),
            "authors": [a.get("name", "") for a in p.get("authors", [])],
            "url": p.get("url", ""),
        }
        if p.get("abstract"):
            entry["abstract"] = p["abstract"][:500]
        ids = p.get("externalIds", {})
        if ids.get("DOI"):
            entry["doi"] = ids["DOI"]
        if p.get("openAccessPdf", {}).get("url"):
            entry["pdf"] = p["openAccessPdf"]["url"]
        results.append(entry)
    return _compact(results)


def _semantic_scholar_paper(args):
    api_key = os.getenv("SEMANTIC_SCHOLAR_API_KEY", "")
    headers = {}
    if api_key:
        headers["x-api-key"] = api_key

    paper_id = args["paper_id"]
    fields = "title,abstract,year,citationCount,referenceCount,authors,url,externalIds,openAccessPdf,citations,references"
    url = f"https://api.semanticscholar.org/graph/v1/paper/{paper_id}?fields={fields}"
    p = _get(url, headers=headers)

    entry = {
        "title": p.get("title", ""),
        "year": p.get("year"),
        "citation_count": p.get("citationCount", 0),
        "reference_count": p.get("referenceCount", 0),
        "authors": [a.get("name", "") for a in p.get("authors", [])],
        "url": p.get("url", ""),
    }
    if p.get("abstract"):
        entry["abstract"] = p["abstract"]
    ids = p.get("externalIds", {})
    if ids.get("DOI"):
        entry["doi"] = ids["DOI"]
    if p.get("openAccessPdf", {}).get("url"):
        entry["pdf"] = p["openAccessPdf"]["url"]

    top_citations = []
    for c in p.get("citations", [])[:5]:
        top_citations.append({
            "title": c.get("title", ""),
            "year": c.get("year"),
            "citations": c.get("citationCount", 0),
        })
    if top_citations:
        entry["top_citing_papers"] = top_citations

    return _compact(entry)


def _semantic_scholar_recommendations(args):
    api_key = os.getenv("SEMANTIC_SCHOLAR_API_KEY", "")
    headers = {}
    if api_key:
        headers["x-api-key"] = api_key

    params = {
        "limit": args.get("limit", 5),
        "fields": "title,abstract,year,citationCount,authors,url,externalIds,openAccessPdf",
    }
    url = f"https://api.semanticscholar.org/recommendations/v1/papers/forpaper/{args['paper_id']}"
    data = _get(url, params=params, headers=headers)
    results = []
    for p in data.get("recommendedPapers", []):
        entry = {
            "title": p.get("title", ""),
            "year": p.get("year"),
            "citation_count": p.get("citationCount", 0),
            "authors": [a.get("name", "") for a in p.get("authors", [])],
        }
        if p.get("abstract"):
            entry["abstract"] = p["abstract"][:500]
        ids = p.get("externalIds", {})
        if ids.get("DOI"):
            entry["doi"] = ids["DOI"]
        results.append(entry)
    return _compact(results)


def _arxiv_search(args):
    params = {
        "search_query": f"all:{args['query']}",
        "max_results": args.get("max_results", 5),
        "sortBy": args.get("sort_by", "relevance"),
        "sortOrder": "descending",
    }
    root = _get_xml("http://export.arxiv.org/api/query", params=params)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    results = []
    for entry in root.findall("atom:entry", ns):
        title = entry.find("atom:title", ns).text.strip().replace("\n", " ")
        summary = entry.find("atom:summary", ns).text.strip().replace("\n", " ")[:500]
        authors = [a.find("atom:name", ns).text for a in entry.findall("atom:author", ns)]
        pdf_link = ""
        for link in entry.findall("atom:link", ns):
            if link.get("title") == "pdf":
                pdf_link = link.get("href")
        published = entry.find("atom:published", ns).text[:10]
        arxiv_id = entry.find("atom:id", ns).text.split("/")[-1]
        results.append({
            "title": title,
            "arxiv_id": arxiv_id,
            "authors": authors,
            "published": published,
            "abstract": summary,
            "pdf": pdf_link or f"https://arxiv.org/pdf/{arxiv_id}",
        })
    return _compact(results)


def _pubmed_search(args):
    api_key = os.getenv("PUBMED_API_KEY", "")

    # Step 1: search to get IDs
    search_params = {
        "db": "pubmed",
        "term": args["query"],
        "retmax": args.get("max_results", 5),
        "sort": args.get("sort", "relevance"),
        "retmode": "json",
        "usehistory": "y",
    }
    if api_key:
        search_params["api_key"] = api_key

    search_data = _get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params=search_params)
    ids = search_data.get("esearchresult", {}).get("idlist", [])
    if not ids:
        return "No results found."

    # Step 2: fetch summaries
    sum_params = {
        "db": "pubmed",
        "id": ",".join(ids),
        "retmode": "json",
    }
    if api_key:
        sum_params["api_key"] = api_key

    sum_data = _get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi", params=sum_params)
    results = []
    for uid in ids:
        info = sum_data.get("result", {}).get(uid, {})
        results.append({
            "title": info.get("title", ""),
            "authors": [a.get("name", "") for a in info.get("authors", [])],
            "pub_date": info.get("pubdate", ""),
            "journal": info.get("fulljournalname", info.get("source", "")),
            "pmid": uid,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{uid}/",
        })
    return _compact(results)


def _core_search(args):
    api_key = os.getenv("CORE_API_KEY", "")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    params = {
        "q": args["query"],
        "limit": args.get("limit", 5),
    }
    data = _get("https://api.core.ac.uk/v3/search/works", params=params, headers=headers)
    results = []
    for r in data.get("results", []):
        entry = {
            "title": r.get("title", ""),
            "authors": r.get("authors", []),
            "year": r.get("yearPublished"),
            "doi": r.get("doi"),
            "download_url": r.get("downloadUrl"),
        }
        if r.get("abstract"):
            entry["abstract"] = r["abstract"][:500]
        results.append(entry)
    return _compact(results)


def _crossref_search(args):
    params = {
        "query": args["query"],
        "rows": args.get("rows", 5),
    }
    if args.get("filter"):
        params["filter"] = args["filter"]

    data = _get("https://api.crossref.org/works", params=params)
    results = []
    for item in data.get("message", {}).get("items", []):
        authors = []
        for a in item.get("author", []):
            authors.append(f"{a.get('given', '')} {a.get('family', '')}".strip())
        results.append({
            "title": item.get("title", [""])[0],
            "doi": item.get("DOI", ""),
            "authors": authors,
            "journal": item.get("container-title", [""])[0],
            "published": item.get("published-print", item.get("published-online", {})).get("date-parts", [[None]])[0],
            "type": item.get("type", ""),
            "cited_by": item.get("is-referenced-by-count", 0),
            "url": item.get("URL", ""),
        })
    return _compact(results)


def _unpaywall_lookup(args):
    email = os.getenv("UNPAYWALL_EMAIL", "research@example.com")
    doi = args["doi"]
    data = _get(f"https://api.unpaywall.org/v2/{doi}", params={"email": email})
    best = data.get("best_oa_location", {}) or {}
    return _compact({
        "title": data.get("title", ""),
        "doi": data.get("doi", ""),
        "is_oa": data.get("is_oa", False),
        "oa_status": data.get("oa_status", ""),
        "best_oa_url": best.get("url_for_pdf") or best.get("url"),
        "journal": data.get("journal_name", ""),
        "year": data.get("year"),
    })


def _europe_pmc_search(args):
    params = {
        "query": args["query"],
        "pageSize": args.get("pageSize", 5),
        "format": "json",
    }
    data = _get("https://www.ebi.ac.uk/europepmc/webservices/rest/search", params=params)
    results = []
    for r in data.get("resultList", {}).get("result", []):
        entry = {
            "title": r.get("title", ""),
            "authors": r.get("authorString", ""),
            "year": r.get("pubYear"),
            "journal": r.get("journalTitle", ""),
            "pmid": r.get("pmid", ""),
            "pmcid": r.get("pmcid", ""),
            "doi": r.get("doi", ""),
        }
        if r.get("abstractText"):
            entry["abstract"] = r["abstractText"][:500]
        if r.get("isOpenAccess") == "Y":
            entry["full_text_url"] = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{r.get('pmcid', '')}/fullTextXML"
        results.append(entry)
    return _compact(results)


def _papers_with_code_search(args):
    headers = {}
    api_key = os.getenv("PAPERS_WITH_CODE_API_KEY", "")
    if api_key:
        headers["Authorization"] = f"Token {api_key}"
    params = {
        "search": args["query"],
        "limit": args.get("limit", 5),
    }
    data = _get("https://paperswithcode.com/api/v1/search/", params=params, headers=headers)
    results = []
    for r in data.get("results", []):
        entry = {
            "title": r.get("paper", {}).get("title", ""),
            "abstract": r.get("paper", {}).get("abstract", "")[:500],
            "arxiv_id": r.get("paper", {}).get("arxiv_id", ""),
            "authors": r.get("paper", {}).get("authors", []),
        }
        if r.get("item", {}).get("name"):
            entry["task"] = r["item"]["name"]
        results.append(entry)
    return _compact(results)


# ── Dispatch ──────────────────────────────────────────────────────────────────

_DISPATCH = {
    "openalex_search": _openalex_search,
    "openalex_citations": _openalex_citations,
    "semantic_scholar_search": _semantic_scholar_search,
    "semantic_scholar_paper": _semantic_scholar_paper,
    "semantic_scholar_recommendations": _semantic_scholar_recommendations,
    "arxiv_search": _arxiv_search,
    "pubmed_search": _pubmed_search,
    "core_search": _core_search,
    "crossref_search": _crossref_search,
    "unpaywall_lookup": _unpaywall_lookup,
    "europe_pmc_search": _europe_pmc_search,
    "papers_with_code_search": _papers_with_code_search,
}


def execute(name: str, args: dict) -> str:
    fn = _DISPATCH.get(name)
    if fn:
        start = time.monotonic()
        try:
            result = fn(args)
            duration_ms = int((time.monotonic() - start) * 1000)
            trace("academic", "api_call", tool=name, duration_ms=duration_ms,
                  query=args.get("query", args.get("doi", args.get("url", "")))[:100],
                  status="ok")
            return result
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            trace("academic", "api_call", tool=name, duration_ms=duration_ms,
                  status="error", error=str(e)[:200])
            return f"Error in {name}: {e}"
    return f"Unknown tool: {name}"
