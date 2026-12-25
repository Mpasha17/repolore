# RepoLore evaluation report
> Run notes (25 Dec 2026, updated 14:20 IST): variants (a)-(c) answered all 103 questions (54 pallets/click, 49 encode/httpx). The agent (d) was first run on a stratified subset of 46 questions, then on more of the remaining questions until the free-tier LLM quotas ran out (Gemini daily limits on gemini-3.5-flash-lite, gemini-3.6-flash and later gemini-3.1-flash-lite; Groq daily token limit). Questions whose latest row is an error are excluded from the percentages; see the error list below.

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
| (d) full agent | 37/42 (5 errors), 12 not run | 81.1% | 59.9% | 100.0% | 100.0% | 78.4% | 78.4% | 5.4% | 28.43 / 108.66 | 8.32 | 55367.16 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 0.0% / 0.0% / 0.0% (n=9) | 21.4% / 7.1% / 7.1% (n=14) | 80.0% / 100.0% / 100.0% (n=5) | 50.0% / 34.6% / 50.0% (n=26) |
| (b) hybrid BM25+dense | 0.0% / 0.0% / 0.0% (n=9) | 21.4% / 14.3% / 14.3% (n=14) | 100.0% / 100.0% / 100.0% (n=5) | 65.4% / 65.4% / 69.2% (n=26) |
| (c) hybrid + graph expansion | 0.0% / 0.0% / 0.0% (n=9) | 57.1% / 42.9% / 57.1% (n=14) | 100.0% / 100.0% / 100.0% (n=5) | 96.2% / 88.5% / 96.2% (n=26) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=4) | 66.7% / 66.7% / 50.0% (n=6) | 66.7% / 100.0% / 100.0% (n=3) | 79.2% / 75.0% / 83.3% (n=24) |

Errors:

- (d) full agent click-owner-032: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-revert-028: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-revert-030: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-why-010: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-why-025: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}


## encode/httpx

| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) plain dense RAG | 49/49 | 49.0% | 29.6% | 77.6% | 77.6% | 42.9% | 42.9% | 15.6% | 4.04 / 13.15 | 2.06 | 4802.35 |
| (b) hybrid BM25+dense | 49/49 | 63.3% | 47.3% | 81.6% | 81.6% | 61.2% | 57.1% | 13.4% | 4.81 / 29.35 | 2.37 | 5871.14 |
| (c) hybrid + graph expansion | 49/49 | 69.4% | 57.1% | 81.6% | 83.7% | 73.5% | 69.4% | 5.1% | 3.9 / 27.69 | 1.96 | 13080.69 |
| (d) full agent | 34/41 (7 errors), 8 not run | 82.4% | 62.7% | 97.1% | 97.1% | 82.4% | 79.4% | 3.3% | 18.26 / 67.17 | 8.68 | 56659.24 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite, gemini/gemini-3.6-flash.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 0.0% / 0.0% / 0.0% (n=8) | 50.0% / 50.0% / 57.1% (n=14) | 66.7% / 100.0% / 100.0% (n=3) | 50.0% / 45.8% / 54.2% (n=24) |
| (b) hybrid BM25+dense | 0.0% / 0.0% / 0.0% (n=8) | 64.3% / 71.4% / 64.3% (n=14) | 66.7% / 100.0% / 100.0% (n=3) | 70.8% / 70.8% / 79.2% (n=24) |
| (c) hybrid + graph expansion | 0.0% / 0.0% / 0.0% (n=8) | 78.6% / 78.6% / 71.4% (n=14) | 100.0% / 100.0% / 100.0% (n=3) | 83.3% / 91.7% / 87.5% (n=24) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=4) | 75.0% / 75.0% / 75.0% (n=4) | 66.7% / 100.0% / 100.0% (n=3) | 78.3% / 78.3% / 78.3% (n=23) |

Errors:

- (d) full agent httpx-owner-082: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-owner-085: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-owner-087: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-owner-089: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-release-097: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-101: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-why-072: LLMRateLimitError: groq (qwen/qwen3.8-27b) failed after 5 attempts: HTTP 429: {"error":{"message":"Rate limit reached for model `qwen/qwen3.8-27b` in organization `org_01m57bxym9ebvvgty5rwpvn5wp` service tier `on_demand` on tokens per day (TPD): Limit 200000, Used 199261, Requested 4697. Please try again in 28m29.855999999s. Need more tokens? Upgrade to Dev Tier today at http

## Both repos

| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) plain dense RAG | 103/103 | 41.7% | 25.1% | 71.8% | 71.8% | 35.0% | 39.8% | 14.4% | 3.45 / 17.29 | 1.64 | 4196.72 |
| (b) hybrid BM25+dense | 103/103 | 54.4% | 41.3% | 87.4% | 87.4% | 52.4% | 51.5% | 11.1% | 2.52 / 29.67 | 1.68 | 5070.38 |
| (c) hybrid + graph expansion | 103/103 | 69.9% | 56.0% | 87.4% | 89.3% | 68.0% | 69.9% | 7.5% | 2.74 / 16.42 | 1.72 | 12250.53 |
| (d) full agent | 71/83 (12 errors) | 81.7% | 61.3% | 98.6% | 98.6% | 80.3% | 78.9% | 4.5% | 20.86 / 97.59 | 8.49 | 55985.9 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite, gemini/gemini-3.6-flash.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 0.0% / 0.0% / 0.0% (n=17) | 35.7% / 28.6% / 32.1% (n=28) | 75.0% / 100.0% / 100.0% (n=8) | 50.0% / 40.0% / 52.0% (n=50) |
| (b) hybrid BM25+dense | 0.0% / 0.0% / 0.0% (n=17) | 42.9% / 42.9% / 39.3% (n=28) | 87.5% / 100.0% / 100.0% (n=8) | 68.0% / 68.0% / 74.0% (n=50) |
| (c) hybrid + graph expansion | 0.0% / 0.0% / 0.0% (n=17) | 67.9% / 60.7% / 64.3% (n=28) | 100.0% / 100.0% / 100.0% (n=8) | 90.0% / 90.0% / 92.0% (n=50) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=8) | 70.0% / 70.0% / 60.0% (n=10) | 66.7% / 100.0% / 100.0% (n=6) | 78.7% / 76.6% / 80.9% (n=47) |

Errors:

- (d) full agent click-owner-032: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-revert-028: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-revert-030: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-why-010: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent click-why-025: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-owner-082: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-owner-085: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-owner-087: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-owner-089: LLMError: groq (gemini-3.1-flash-lite) HTTP 404: {"error":{"message":"The model `gemini-3.1-flash-lite` does not exist or you do not have access to it. Please pass the full model_id including any prefixes.","type":"invalid_request_error","code":"model_not_found"}}

- (d) full agent httpx-release-097: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-101: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. 
* Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-why-072: LLMRateLimitError: groq (qwen/qwen3.8-27b) failed after 5 attempts: HTTP 429: {"error":{"message":"Rate limit reached for model `qwen/qwen3.8-27b` in organization `org_01m57bxym9ebvvgty5rwpvn5wp` service tier `on_demand` on tokens per day (TPD): Limit 200000, Used 199261, Requested 4697. Please try again in 28m29.855999999s. Need more tokens? Upgrade to Dev Tier today at http

