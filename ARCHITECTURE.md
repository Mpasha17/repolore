# RepoLore architecture

RepoLore answers questions about a GitHub repository's history: why code is the way it is, who owns a file, and what changed and why. Every answer links to the issues, pull requests, commits, files or releases it is based on.

## Overview

```mermaid
flowchart TD
    GH[GitHub API: issues, PRs, reviews, comments, releases, CODEOWNERS] --> SYNC[repolore.ingest.sync]
    GIT[Local git clone: commits, blame, file contents] --> SYNC
    SYNC --> DB[(SQLite graph: nodes, edges, comments)]
    SYNC --> IDX[Chunks + BM25 FTS5 + dense vectors]
    Q[Question] --> PLAN[Planner]
    PLAN --> LOOP[Tool loop]
    DB --> TOOLS[Tools: search, get_node, neighbors, file_history, blame, read_file, git_log, owners]
    IDX --> TOOLS
    GIT --> TOOLS
    LOOP --> TOOLS
    TOOLS --> NB[Evidence notebook]
    NB --> WRITE[Answer writer with inline citations]
    WRITE --> VERIFY[Citation verifier]
    VERIFY --> ANS[Answer + citations + step trace]


## Data layer (`repolore/ingest`, `repolore/graph`, `repolore/retrieval`, `repolore/store_db.py`)

- `sync(repo, token, since=None, limit=None)` pulls real data from the GitHub GraphQL/REST API: issues and pull requests with their conversation comments, reviews and inline review comments, labels, releases and CODEOWNERS. It also makes a local git clone for commit history, `git blame` and file contents.
- Everything is stored in one SQLite file per repository, `data/<owner>__<name>/repolore.db`.
  - `nodes(id, type, key, title, body, url, created_at, meta_json)` with types `issue`, `pr`, `commit`, `file`, `person`, `label`, `release`. Ids look like `issue:123`, `pr:456`, `commit:<sha>`, `file:<path>`, `person:<login>`, `release:<tag>`.
  - `edges(src, dst, type, meta_json)` with types such as `closes`, `references`, `modifies`, `authored`, `reviewed`, `labeled`, `touches`, `reverts`, `part_of_release`.
  - `comments` holds issue comments, PR conversation comments, reviews and inline review comments.
  - `identities` maps commit author emails to GitHub logins, so blame lines can be attributed to GitHub users.
- Sync is incremental (`since`) and resumable through checkpoints.
- Retrieval builds text chunks for nodes and comments, indexes them with SQLite FTS5 (BM25) and embeds them locally with `BAAI/bge-small-en-v1.5` (fastembed, CPU). `Retriever.search(query, k, mode)` supports `hybrid` (BM25 + dense fused with reciprocal rank fusion), `bm25` and `dense`. `Retriever.expand(ids, hops)` returns graph neighbours.

## LLM layer (`repolore/llm`)

`get_llm()` picks a real provider from the environment: `GEMINI_API_KEY`, then `GROQ_API_KEY`, then `OPENROUTER_API_KEY`, unless `REPOLORE_LLM_PROVIDER` forces one. It supports JSON-schema structured output, retries with back-off on rate limits, Gemini model fallback, and falls back to the next configured provider when the caller did not force one. Without a key it raises a clear error; it never returns a canned answer. Usage (calls, tokens) is counted per instance.

## Agent (`repolore/agent`)

`ask(repo, question, max_steps=8, on_event=None)` runs:

1. **Plan.** The LLM classifies the question (why, who-owns, when-changed, regression-hunt, general) and proposes sub-goals, entities (files, symbols, refs) and search queries.
2. **Seed.** The plan's search queries run, top hits are opened, and for file questions the file history and ownership (blame/CODEOWNERS) are loaded.
3. **Tool loop.** The LLM chooses actions in JSON until it decides it has enough evidence or `max_steps` is reached. Tools: `search`, `get_node`, `neighbors`, `file_history`, `blame`, `read_file`, `git_log`, `owners`, `find_files`. Results go into an evidence notebook keyed by node id.
4. **Answer.** The LLM writes an answer with inline `[[id]]` citations and supporting quotes.
5. **Verify.** Each cited id must exist in the graph or git history, and each claim is checked against the cited evidence. Unsupported claims are removed; if nothing is supported the answer becomes "Not found in the history.". Inline ids are turned into GitHub links.

`on_event` receives `plan`, `tool`, `stop`, `answer`, `verify` and `done` events, which the API streams to the UI.

## API and web UI (`repolore/api`, `repolore/web`)

FastAPI app `repolore.api.app:app`:

| Endpoint | Purpose |
|---|---|
| `POST /api/repos {repo, limit?}` | start a real sync in a background thread |
| `GET /api/repos` | list synced repositories with graph stats |
| `GET /api/repos/{owner}/{name}/status` | sync job state and graph stats |
| `POST /api/ask {repo, question, max_steps?}` | run the agent and return the answer |
| `GET /api/ask/stream?repo=&question=` | Server-Sent Events of the agent's steps, then the result |
| `GET /api/graph?repo=&ids=` | cited nodes plus their direct graph neighbours |
| `GET /health` | status, configured LLM providers, whether a GitHub token is set |

The static UI in `repolore/web/` lets you add or pick a repository, ask a question, watch the step trace live over SSE, read the answer with clickable GitHub citations, and see a small graph of the cited nodes and their neighbours.

## Evaluation (`eval/`)

- `eval/build_eval.py` builds questions from real repository history (merged PRs that closed issues, revert commits, changelog release bullets, GitHub blame). Every gold id has a source URL in `eval/data/questions.json`; `eval/data/SPOTCHECK.md` records the manual checks.
- `eval/variants.py` runs four systems on the same questions: dense-only RAG, hybrid RAG, hybrid RAG plus 1-hop graph expansion, and the full agent. The three RAG variants share one answer prompt.
- `eval/run_eval.py` appends one JSON row per question to `eval/results/raw/`, so interrupted runs resume. Questions that failed (for example on provider rate limits) are retried on the next run; if only judging failed, the saved answer is kept and only judging is rerun.
- `eval/metrics.py` computes gold-id citation hit/recall, retrieval hit/recall, exact id match, LLM-judge correctness given the gold evidence, and nonexistent/unsupported citations.
- `eval/report.py` aggregates the rows into `eval/results/*.json` and `eval/REPORT.md`.

