# Module contract (shared by all contributors; change only with a note in the commit message)

Data store: one SQLite file per repo at `data/<owner>__<name>/repolore.db` (+ `vectors.npz` beside it: chunk ids, content hashes, dense vectors and model name; `vectors.partial.npz` is a checkpoint of an interrupted embedding run and is removed when the index finishes). The local git clone is at `data/<owner>__<name>/repo`.

## repolore/llm  (owner: agent worker)
`get_llm() -> LLM`; picks a real provider from env: GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY. `LLM.complete(messages, json_schema=None, temperature=0) -> str | dict`. No key = clear error, never a canned answer.

## repolore/ingest + repolore/graph  (owner: data worker)
- `sync(repo: str, token: str | None, since: str | None = None, limit: int | None = None) -> SyncStats` pulls REAL data from the GitHub API (issues, PRs, PR reviews/comments, commits, labels, CODEOWNERS) plus a local bare/partial clone for `git log`/`git blame`. Incremental via `since`.
- Resumable: an interrupted sync saves its finished phases and issue/PR page cursors in `meta.sync_progress`; rerunning `sync` (or `python -m repolore.ingest owner/name`) with the same `since`/`limit` continues from there, and a finished sync clears it. Embedding checkpoints every 512 chunks. `closes` edges come from GitHub `closingIssuesReferences` plus closing keywords in PR text, ignoring negated or speculative mentions ("won't fix #1", "should we resolve #1").
- Graph nodes: `issue`, `pr`, `commit`, `file`, `person`, `label`, `release`. Edges: `closes`, `references`, `modifies`, `authored`, `reviewed`, `labeled`, `touches`, `reverts`, `part_of_release`. Tables `nodes(id, type, key, title, body, url, created_at, meta_json)` and `edges(src, dst, type, meta_json)`. Node id format: `issue:123`, `pr:456`, `commit:<sha>`, `file:<path>`, `person:<login>`.
- `repolore.graph.store.GraphStore(db_path)` with `get_node(id)`, `neighbors(id, edge_types=None, direction="both")`, `nodes_by_type(type)`, `file_history(path)`, `owners(path)`.

## repolore/retrieval  (owner: data worker)
`Retriever(db_path).search(query, k=10, types=None) -> list[Hit]` hybrid BM25 + dense (local embedding model, no paid API) with reciprocal rank fusion; `Hit = {id, type, title, snippet, url, score}`. `expand(ids, hops=1)` graph expansion.

## repolore/agent  (owner: agent worker)
`ask(repo: str, question: str, max_steps: int = 8, on_event=None) -> Answer`
`Answer = {question, answer_markdown, citations:[{id, type, title, url, quote}], steps:[{step, thought, tool, args, result_summary}], confidence, usage:{llm_calls, latency_s, tokens}}`
Tools exposed to the LLM: search, get_node, neighbors, file_history, blame(path, line range), read_file(path, ref), git_log(path), owners(path). `on_event(dict)` fires for each plan/tool/verify/answer step for streaming.

## repolore/api + repolore/web  (owner: eval/app worker)
FastAPI `repolore.api.app:app`: `POST /api/repos {repo}` (start sync), `GET /api/repos`, `GET /api/repos/{owner}/{name}/status`, `POST /api/ask {repo, question}`, `GET /api/ask/stream?repo=&question=` (SSE of on_event), `GET /health`. Static UI in `repolore/web/`.

## eval/  (owner: eval/app worker)
Questions built automatically from REAL repo history (e.g. PRs that close issues -> "why was X changed?" gold = that PR/issue; CODEOWNERS/blame -> "who owns X?"). Metrics: citation recall@k / hit rate, answer correctness (LLM judge + exact link match), latency, cost. Compare variants: plain vector RAG, hybrid, hybrid+graph expansion, full agent.

CLI: `repolore sync owner/name`, `repolore ask owner/name "question"`.
