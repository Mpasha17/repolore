# RepoLore

RepoLore is an agentic GraphRAG system over a GitHub repository's history. Ask it *why is this code like this, who owns this file, what changed and why*, and it answers with citations that link to the exact issues, pull requests, commits, files and releases it used.

## The problem

The reason a line of code looks the way it does is usually not in the code. It is in the pull request that introduced it, the issue that pull request closed, the review comments, a later revert, or a changelog entry. Finding that trail by hand means jumping between `git blame`, `git log`, and GitHub search. RepoLore builds a graph of that history and lets an agent walk it, then checks every citation before showing the answer.

## Architecture

```mermaid
flowchart TD
    GH[GitHub: issues, PRs, reviews, comments, releases, CODEOWNERS] --> SYNC[Sync]
    GIT[Git clone: commits, blame, files] --> SYNC
    SYNC --> GRAPH[(SQLite graph + comments)]
    SYNC --> INDEX[BM25 + dense vector index]
    Q[Question] --> AGENT[Agent: plan, tool loop, answer, verify citations]
    GRAPH --> AGENT
    INDEX --> AGENT
    GIT --> AGENT
    AGENT --> UI[Web UI / CLI / API: answer, GitHub citations, step trace, graph]
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for the details.

## How it works

1. **Sync.** `repolore sync owner/name` pulls the repository's real issues, pull requests, reviews, comments, releases and CODEOWNERS from the GitHub API, and clones the git history for commits, blame and file contents. Everything goes into a SQLite graph (`data/<owner>__<name>/repolore.db`) whose nodes are issues, PRs, commits, files, people, labels and releases, linked by edges such as `closes`, `references`, `modifies`, `authored`, `reviewed` and `reverts`.
2. **Index.** Node and comment text is indexed with BM25 (SQLite FTS5) and with local dense embeddings (`BAAI/bge-small-en-v1.5`, CPU).
3. **Agent.** The agent plans the question, searches, then loops over tools (search, open a node, follow graph neighbours, file history, blame, read file, git log, owners) until it has enough evidence.
4. **Answer and verify.** It writes an answer with inline citations. Citations that do not exist in the repository, or that do not support the claim, are removed. If nothing is supported, it answers "Not found in the history.".
5. **Show.** The web UI streams the agent's steps live, links each citation to GitHub, and draws the cited nodes and their neighbours.

## Quickstart

```bash
git clone https://github.com/Mpasha17/repolore && cd repolore
python -m venv .venv && . .venv/bin/activate
pip install -e .

export GITHUB_TOKEN=...        # raises GitHub API rate limits
export GEMINI_API_KEY=...      # or GROQ_API_KEY / OPENROUTER_API_KEY

repolore sync pallets/click
repolore ask pallets/click "Why does click use Sentinel.UNSET?"

# Web UI + API
uvicorn repolore.api.app:app --port 8000
# open http://127.0.0.1:8000
```

A full sync of a large repository takes a while and uses many GitHub API calls; `--limit N` syncs only the N most recent issues/PRs.

### Docker

```bash
docker build -t repolore .
docker run -p 8000:8000 -v repolore-data:/data -e GITHUB_TOKEN -e GEMINI_API_KEY repolore
```

The image is built and smoke-tested (`/health`, the web UI and `/api/repos`) by the `docker` job in CI on every push. It was not built on the development machine, which has no Docker daemon.

## Evaluation

The question set in [`eval/data/questions.json`](eval/data/questions.json) has **103 questions** built from the real history of [pallets/click](https://github.com/pallets/click) (54) and [encode/httpx](https://github.com/encode/httpx) (49): *why* questions from merged PRs that closed issues, *release* questions from changelog bullets, *owner* questions from GitHub blame, and *revert* questions from revert commits. Every gold label has a GitHub source URL. 20 items were checked by hand against GitHub; one item whose gold label pointed at an unrelated PR was dropped (see [`eval/data/SPOTCHECK.md`](eval/data/SPOTCHECK.md)).

Four systems answer the same questions:

- **(a) dense RAG**: top-10 dense vector search, one answer call.
- **(b) hybrid RAG**: top-10 BM25 + dense search (reciprocal rank fusion), same answer prompt.
- **(c) hybrid + graph**: (b) plus up to 15 one-hop graph neighbours, same answer prompt.
- **(d) full agent**: the RepoLore agent with tools and citation verification.

(a), (b) and (c) were run and judged on all 103 questions. The agent is much slower and uses many more LLM calls. It was attempted on 98 of the 103 questions, and **73 were answered and judged** (38 click, 35 httpx). 25 attempted questions ended in provider errors and 5 httpx release questions were never run, because the free Gemini daily quotas ran out, Groq hit its per-minute token limit, and Gemma returned 503/504 errors. xAI could not be used for the reruns because the xAI account had no credits (HTTP 403). Those 30 questions have no judged agent answer and are listed under Limits. Most agent answers came from Gemini `gemini-3.1-flash-lite` and `gemini-3.5-flash-lite`; one came from `gemini-4-hydrogen`. The judge was Gemini (`gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`, one `gemini-4-hydrogen`, one `gemma-4-31b-it`) and once Groq `qwen/qwen3.8-27b`. No xAI model produced a judged answer.

The tables below compare all four systems on the **same 73 questions** that the agent answered and that were judged (38 click, 35 httpx). The RAG variants on all 103 questions are in [`eval/REPORT.md`](eval/REPORT.md).

### Results

Full results: [`eval/REPORT.md`](eval/REPORT.md) and [`eval/results/`](eval/results/).

**pallets/click, same 38 questions**

| Variant | Judged (n) | Judge correct | Exact id match | Gold citation hit | Hallucinated citations | Latency P50 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|
| (a) dense RAG | 38 | 57.9% | 42.1% | 52.6% | 11.4% | 2.8 | 1.39 | 3,483 |
| (b) hybrid RAG | 38 | 63.2% | 63.2% | 65.8% | 9.6% | 2.1 | 1.34 | 4,112 |
| (c) hybrid + graph | 38 | 94.7% | 89.5% | 94.7% | 5.8% | 2.8 | 1.37 | 10,953 |
| (d) full agent | 38 | 78.9% | 78.9% | 81.6% | 5.3% | 27.9 | 8.34 | 56,629 |

**encode/httpx, same 35 questions**

| Variant | Judged (n) | Judge correct | Exact id match | Gold citation hit | Hallucinated citations | Latency P50 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|
| (a) dense RAG | 35 | 57.1% | 60.0% | 60.0% | 16.2% | 4.0 | 1.83 | 4,606 |
| (b) hybrid RAG | 35 | 74.3% | 80.0% | 82.9% | 13.6% | 5.5 | 2.40 | 5,413 |
| (c) hybrid + graph | 35 | 88.6% | 94.3% | 88.6% | 2.9% | 3.9 | 1.66 | 12,250 |
| (d) full agent | 35 | 80.0% | 82.9% | 82.9% | 3.3% | 18.7 | 8.71 | 55,762 |

**Both repos, same 73 questions**

| Variant | Judged (n) | Judge correct | Exact id match | Gold citation hit | Hallucinated citations |
|---|---|---|---|---|---|
| (a) dense RAG | 73 | 57.5% | 50.7% | 56.2% | 13.6% |
| (b) hybrid RAG | 73 | 68.5% | 71.2% | 74.0% | 11.7% |
| (c) hybrid + graph | 73 | 91.8% | 91.8% | 91.8% | 4.5% |
| (d) full agent | 73 | 79.5% | 80.8% | 82.2% | 4.4% |

**Owner questions** (judge correct):

| Variant | pallets/click | encode/httpx | Both |
|---|---|---|---|
| (a) dense RAG | 9/9 | 8/8 | 17/17 |
| (b) hybrid RAG | 9/9 | 8/8 | 17/17 |
| (c) hybrid + graph | 9/9 | 8/8 | 17/17 |
| (d) full agent | 4/4 judged (5 errored) | 5/5 judged (3 errored) | 9/9 judged (8 errored) |

What the numbers show:

- On all 103 questions, dense (56.3% judge correct) < hybrid (68.0%) < hybrid + graph (86.4%).
- On the same 73 questions the agent answered, hybrid + graph is highest (91.8% judge correct), then the agent (79.5%), hybrid (68.5%) and dense (57.5%). The agent is ahead of dense and hybrid, but behind hybrid + graph on this set.
- **Owner questions:** after git-blame ownership documents were added to the index, all three RAG variants answer every owner question correctly: 17/17 each. The agent got 9 of 9 judged owner questions right; its other 8 owner questions ended in provider errors.
- The agent cites fewer unsupported or nonexistent ids (4.4% hallucinated citations, vs 4.5% for hybrid + graph, 11.7% hybrid, 13.6% dense on the same 73).
- The agent is slower and costs more: about 8.5 LLM calls and 56k tokens per question, versus 1-2 calls and 4k-12k tokens for the RAG variants.

Metric definitions:

- **Judge correct**: an LLM judge, given the gold answer and the gold evidence, decides whether the answer states the gold fact.
- **Exact id match**: a deterministic check that the answer names the gold PR/issue number, reverting commit or PR, GitHub login, or release version.
- **Gold citation hit**: the answer cites at least one gold id.
- **Hallucinated citations**: cited ids that do not exist in the repository, plus existing citations the judge marked as not supporting the answer, divided by all citations.
- **Latency** is wall-clock time per question, including provider retries and back-off, so P95 is inflated by rate-limit waits. LLM calls and tokens exclude the judge.

Reproduce:

```bash
python -m eval.run_eval --variant hybrid_graph --repo pallets/click   # dense | hybrid | hybrid_graph | agent; resumable
python -m eval.report                                                 # writes eval/results/*.json and eval/REPORT.md
```

## Screenshots

The redesigned web UI (light layout, one accent colour), captured in headless Chrome against the real synced data for pallets/click and encode/httpx. No new answer was generated for these shots because the free LLM quotas were exhausted at the time.

![RepoLore landing page](docs/ui-landing.png)

*Landing page: repository picker, question box and example questions.*

![Repositories panel](docs/ui-repos.png)

*The Repositories panel, listing the two synced repositories.*

![Mobile view](docs/ui-mobile.png)

*The same page at phone width (390 px).*

Real answers from the web UI, captured in headless Chrome before the redesign (earlier layout):

![Why click uses Sentinel.UNSET](docs/ui-click-why-sentinel.png)

*pallets/click: why `Sentinel.UNSET` exists, answered with the PRs that introduced it, the live step trace and the citation graph.*

![Who owns click's types](docs/ui-click-owner-types.png)

*pallets/click: who owns the types module, answered from blame.*

![Why httpx keeps the trailing slash in query URLs](docs/ui-httpx-why-query-slash.png)

*encode/httpx: a why question answered with the PR that closed the related issue.*

## Limits

- The agent has a judged answer for 73 of the 103 questions (38 click, 35 httpx). 30 questions have no judged agent answer because of provider quota and availability errors, and they are excluded from the agent's percentages. 25 ended in errors: click-why-025, click-revert-028, click-revert-030, click-owner-032, click-owner-034, click-owner-036, click-owner-038, click-owner-039, click-release-041, click-release-043, click-release-045, click-release-046, click-release-049, click-release-051, click-release-053, click-release-054, httpx-why-072, httpx-owner-082, httpx-owner-087, httpx-owner-089, httpx-release-091, httpx-release-093, httpx-release-095, httpx-release-097, httpx-release-101. 5 were never run: httpx-release-096, httpx-release-098, httpx-release-100, httpx-release-102, httpx-release-103. The runner resumes these questions, so they can be finished when a provider has quota again.
- Because of that, the agent is compared with the RAG variants on the 73 questions it answered, not on all 103.
