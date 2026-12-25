# RepoLore evaluation report
> Run notes (25 Dec 2026): variants (a)-(c) answered all 103 questions (54 pallets/click, 49 encode/httpx). The agent (d) was run on a stratified subset of 46 questions (24 click, 22 httpx); 41 were answered and judged (23 click, 18 httpx) and 5 ended in Gemini free-tier rate-limit (HTTP 429) errors when the runs were stopped at the deadline. Agent rows marked "not run" are questions outside that subset.

Every number below is computed by `python -m eval.report` from the raw per-question rows in `eval/results/raw/`. Questions come from `eval/data/questions.json` (built from real pallets/click and encode/httpx history; see `eval/data/SPOTCHECK.md`).

Metrics:
- **Gold citation hit / recall**: the answer cites at least one / the share of the gold ids (the PR, issue, commit, person or release the question is about).
- **Retrieval hit / recall**: a gold id is among the retrieved nodes (top-10 search hits; for the agent, ids that appear in its tool arguments and result summaries). **Context** adds the graph neighbours given to variant (c).
- **Exact id match**: deterministic check that the answer names the gold fact (PR number, reverting commit or PR, GitHub login, or release version).
- **Judge correct**: an LLM judge, given the gold answer and the gold evidence, decides whether the answer states the gold fact.
- **Hallucinated citations**: cited ids that do not exist in the repo's graph/git history, plus existing cited ids the judge marked as not supporting the answer, divided by all citations.
- **Latency** is wall-clock time per question including provider retries/back-off. **LLM calls / tokens** count only the answering system, not the judge.

## pallets/click

| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) plain dense RAG | 54/54 | 35.2% | 21.0% | 66.7% | 66.7% | 27.8% | 37.0% | 13.3% | 2.7 / 21.68 | 1.26 | 3647.17 |
| (b) hybrid BM25+dense | 54/54 | 46.3% | 35.8% | 92.6% | 92.6% | 44.4% | 46.3% | 8.5% | 1.98 / 29.71 | 1.06 | 4343.76 |
| (c) hybrid + graph expansion | 54/54 | 70.4% | 54.9% | 92.6% | 94.4% | 63.0% | 70.4% | 9.2% | 2.41 / 12.94 | 1.5 | 11497.24 |
| (d) full agent | 23/24 (1 errors), 30 not run | 87.0% | 68.1% | 100.0% | 100.0% | 91.3% | 87.0% | 2.0% | 22.52 / 100.7 | 8.13 | 71286.87 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 0.0% / 0.0% / 0.0% (n=9) | 21.4% / 7.1% / 7.1% (n=14) | 80.0% / 100.0% / 100.0% (n=5) | 50.0% / 34.6% / 50.0% (n=26) |
| (b) hybrid BM25+dense | 0.0% / 0.0% / 0.0% (n=9) | 21.4% / 14.3% / 14.3% (n=14) | 100.0% / 100.0% / 100.0% (n=5) | 65.4% / 65.4% / 69.2% (n=26) |
| (c) hybrid + graph expansion | 0.0% / 0.0% / 0.0% (n=9) | 57.1% / 42.9% / 57.1% (n=14) | 100.0% / 100.0% / 100.0% (n=5) | 96.2% / 88.5% / 96.2% (n=26) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=4) | 66.7% / 66.7% / 50.0% (n=6) | 66.7% / 100.0% / 100.0% (n=3) | 100.0% / 100.0% / 100.0% (n=10) |

Errors:

- (d) full agent click-why-016: LLMRateLimitError: gemini (gemini-3.1-flash-lite) failed after 5 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo

## encode/httpx

| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) plain dense RAG | 49/49 | 49.0% | 29.6% | 77.6% | 77.6% | 42.9% | 42.9% | 15.6% | 4.04 / 13.15 | 2.06 | 4802.35 |
| (b) hybrid BM25+dense | 49/49 | 63.3% | 47.3% | 81.6% | 81.6% | 61.2% | 57.1% | 13.4% | 4.81 / 29.35 | 2.37 | 5871.14 |
| (c) hybrid + graph expansion | 49/49 | 69.4% | 57.1% | 81.6% | 83.7% | 73.5% | 69.4% | 5.1% | 3.9 / 27.69 | 1.96 | 13080.69 |
| (d) full agent | 18/22 (4 errors), 27 not run | 94.4% | 75.0% | 100.0% | 100.0% | 94.4% | 94.4% | 0.0% | 19.0 / 54.64 | 9.61 | 77885.33 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite, gemini/gemini-3.6-flash.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 0.0% / 0.0% / 0.0% (n=8) | 50.0% / 50.0% / 57.1% (n=14) | 66.7% / 100.0% / 100.0% (n=3) | 50.0% / 45.8% / 54.2% (n=24) |
| (b) hybrid BM25+dense | 0.0% / 0.0% / 0.0% (n=8) | 64.3% / 71.4% / 64.3% (n=14) | 66.7% / 100.0% / 100.0% (n=3) | 70.8% / 70.8% / 79.2% (n=24) |
| (c) hybrid + graph expansion | 0.0% / 0.0% / 0.0% (n=8) | 78.6% / 78.6% / 71.4% (n=14) | 100.0% / 100.0% / 100.0% (n=3) | 83.3% / 91.7% / 87.5% (n=24) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=2) | 75.0% / 75.0% / 75.0% (n=4) | 100.0% / 100.0% / 100.0% (n=2) | 100.0% / 100.0% / 100.0% (n=10) |

Errors:

- (d) full agent httpx-owner-082: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-owner-088: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-097: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-101: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo

## Both repos

| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) plain dense RAG | 103/103 | 41.7% | 25.1% | 71.8% | 71.8% | 35.0% | 39.8% | 14.4% | 3.45 / 17.29 | 1.64 | 4196.72 |
| (b) hybrid BM25+dense | 103/103 | 54.4% | 41.3% | 87.4% | 87.4% | 52.4% | 51.5% | 11.1% | 2.52 / 29.67 | 1.68 | 5070.38 |
| (c) hybrid + graph expansion | 103/103 | 69.9% | 56.0% | 87.4% | 89.3% | 68.0% | 69.9% | 7.5% | 2.74 / 16.42 | 1.72 | 12250.53 |
| (d) full agent | 41/46 (5 errors) | 90.2% | 71.1% | 100.0% | 100.0% | 92.7% | 90.2% | 1.2% | 19.14 / 93.71 | 8.78 | 74183.76 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite, gemini/gemini-3.6-flash.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 0.0% / 0.0% / 0.0% (n=17) | 35.7% / 28.6% / 32.1% (n=28) | 75.0% / 100.0% / 100.0% (n=8) | 50.0% / 40.0% / 52.0% (n=50) |
| (b) hybrid BM25+dense | 0.0% / 0.0% / 0.0% (n=17) | 42.9% / 42.9% / 39.3% (n=28) | 87.5% / 100.0% / 100.0% (n=8) | 68.0% / 68.0% / 74.0% (n=50) |
| (c) hybrid + graph expansion | 0.0% / 0.0% / 0.0% (n=17) | 67.9% / 60.7% / 64.3% (n=28) | 100.0% / 100.0% / 100.0% (n=8) | 90.0% / 90.0% / 92.0% (n=50) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=6) | 70.0% / 70.0% / 60.0% (n=10) | 80.0% / 100.0% / 100.0% (n=5) | 100.0% / 100.0% / 100.0% (n=20) |

Errors:

- (d) full agent click-why-016: LLMRateLimitError: gemini (gemini-3.1-flash-lite) failed after 5 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-owner-082: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-owner-088: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-097: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-101: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo

