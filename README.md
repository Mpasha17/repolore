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

The Dockerfile has not been built locally because this development machine has no Docker daemon.

## Evaluation

The question set in [`eval/data/questions.json`](eval/data/questions.json) has **103 questions** built from the real history of [pallets/click](https://github.com/pallets/click) (54) and [encode/httpx](https://github.com/encode/httpx) (49): *why* questions from merged PRs that closed issues, *release* questions from changelog bullets, *owner* questions from GitHub blame, and *revert* questions from revert commits. Every gold label has a GitHub source URL. 20 items were checked by hand against GitHub; one item whose gold label pointed at an unrelated PR was dropped (see [`eval/data/SPOTCHECK.md`](eval/data/SPOTCHECK.md)).

Four systems answer the same questions:

- **(a) dense RAG**: top-10 dense vector search, one answer call.
- **(b) hybrid RAG**: top-10 BM25 + dense search (reciprocal rank fusion), same answer prompt.
- **(c) hybrid + graph**: (b) plus up to 15 one-hop graph neighbours, same answer prompt.
- **(d) full agent**: the RepoLore agent with tools and citation verification.

(a), (b) and (c) were run on all 103 questions. The agent is much slower and uses many more LLM calls. It was first run on a stratified subset of 46 questions, then on more of the remaining questions, and **83 of the 103 questions were attempted** (42 click, 41 httpx). **71 were answered and judged** (37 click, 34 httpx). 12 attempted questions ended in errors after the free-tier quotas ran out, and 20 questions (12 click, 8 httpx, mostly release questions) were not run. Answering used Gemini: `gemini-3.5-flash-lite` until its daily free-tier quota ran out, then `gemini-3.1-flash-lite`. When Gemini failed, the Groq fallback was tried, but Groq's daily token limit was also reached, so those questions stayed errors.

### Results

Full results: [`eval/REPORT.md`](eval/REPORT.md) and [`eval/results/`](eval/results/).

**pallets/click**

| Variant | Judged (n) | Judge correct | Exact id match | Gold citation hit | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|
| (a) dense RAG | 54 / 54 | 37.0% | 27.8% | 35.2% | 13.3% | 2.7 / 21.7 | 1.26 | 3,647 |
| (b) hybrid RAG | 54 / 54 | 46.3% | 44.4% | 46.3% | 8.5% | 2.0 / 29.7 | 1.06 | 4,344 |
| (c) hybrid + graph | 54 / 54 | 70.4% | 63.0% | 70.4% | 9.2% | 2.4 / 12.9 | 1.50 | 11,497 |
| (d) full agent | 37 judged (42 attempted, 5 errors, 12 not run) | 78.4% | 78.4% | 81.1% | 5.4% | 28.4 / 108.7 | 8.32 | 55,367 |

**encode/httpx**

| Variant | Judged (n) | Judge correct | Exact id match | Gold citation hit | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|
| (a) dense RAG | 49 / 49 | 42.9% | 42.9% | 49.0% | 15.6% | 4.0 / 13.2 | 2.06 | 4,802 |
| (b) hybrid RAG | 49 / 49 | 57.1% | 61.2% | 63.3% | 13.4% | 4.8 / 29.4 | 2.37 | 5,871 |
| (c) hybrid + graph | 49 / 49 | 69.4% | 73.5% | 69.4% | 5.1% | 3.9 / 27.7 | 1.96 | 13,081 |
| (d) full agent | 34 judged (41 attempted, 7 errors, 8 not run) | 79.4% | 82.4% | 82.4% | 3.3% | 18.3 / 67.2 | 8.68 | 56,659 |

**Both repos, same 71 questions the agent answered** (so the agent can be compared on identical items)

| Variant | Judged (n) | Judge correct | Exact id match | Gold citation hit |
|---|---|---|---|---|
| (a) dense RAG | 71 | 46.5% | 39.4% | 45.1% |
| (b) hybrid RAG | 71 | 57.7% | 60.6% | 62.0% |
| (c) hybrid + graph | 71 | 80.3% | 80.3% | 80.3% |
| (d) full agent | 71 | 78.9% | 80.3% | 81.7% |

Per repo on those same questions, judge correct was: pallets/click (n=37) dense 48.6%, hybrid 54.1%, hybrid + graph 83.8%, agent 78.4%; encode/httpx (n=34) dense 44.1%, hybrid 61.8%, hybrid + graph 76.5%, agent 79.4%.

What the numbers show:

- Dense < hybrid < hybrid + graph on both repos. On the 71 questions the agent answered, the agent (78.9% judge correct) is clearly above dense and hybrid, but about level with hybrid + graph expansion (80.3%): slightly ahead on httpx (79.4% vs 76.5%) and behind on click (78.4% vs 83.8%). On the earlier 41-question subset the agent was ahead (90.2% vs 80.5%); the extra questions lowered its score.
- **Owner questions are the weak spot for all three RAG variants: 0% correct on all 17 owner questions** in both repos. Search over text does not surface blame-based ownership. The agent, which has `blame` and `owners` tools, got 8 of 8 answered owner questions right.
- The agent is slower and costs far more: about 8.5 LLM calls and 56k tokens per question, versus 1-2 calls and 4k-12k tokens for the RAG variants.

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

- The agent evaluation covers 71 judged questions (83 attempted) of 103, not the full set, because of time and free-tier LLM quotas. 20 questions, mostly release questions, were not run with the agent.
- Free-tier quotas caused failures: 12 agent questions ended in errors (Gemini daily limits, then Groq's daily token limit, and a Groq fallback that was sent the Gemini model name) and are excluded from the agent's percentages.
- Some older releases exist only as git tags, not as GitHub release objects, so their `release:` nodes can be missing from the graph (click 7.0; httpx 0.10.0, 0.9.0, 0.7.0).
- The RAG variants cannot answer ownership questions (0% on owner questions).
- The Docker image was not built locally (no Docker daemon on the development machine).
- In CI, tests that call an LLM are skipped unless an LLM API key secret is configured; the GitHub sync tests run for real with the Actions token.
