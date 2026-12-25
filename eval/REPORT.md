# RepoLore evaluation report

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
| (a) plain dense RAG | 54/54 | 51.9% | 29.3% | 75.9% | 75.9% | 44.4% | 53.7% | 11.1% | 2.74 / 27.28 | 1.41 | 3598.2 |
| (b) hybrid BM25+dense | 54/54 | 63.0% | 44.1% | 94.4% | 94.4% | 61.1% | 63.0% | 7.4% | 2.14 / 30.18 | 1.39 | 4099.26 |
| (c) hybrid + graph expansion | 54/54 | 87.0% | 64.2% | 94.4% | 96.3% | 79.6% | 87.0% | 6.0% | 2.95 / 56.85 | 1.48 | 10817.44 |
| (d) full agent | 38/54 (16 errors) | 81.6% | 61.0% | 100.0% | 100.0% | 78.9% | 78.9% | 5.3% | 27.92 / 106.86 | 8.34 | 56629.08 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite, gemini/gemini-4-helium, gemini/gemini-4-hydrogen, groq/openai/gpt-oss-120b, groq/openai/gpt-oss-20b.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 100.0% / 100.0% / 100.0% (n=9) | 21.4% / 7.1% / 7.1% (n=14) | 80.0% / 100.0% / 100.0% (n=5) | 50.0% / 34.6% / 50.0% (n=26) |
| (b) hybrid BM25+dense | 100.0% / 100.0% / 100.0% (n=9) | 21.4% / 14.3% / 14.3% (n=14) | 100.0% / 100.0% / 100.0% (n=5) | 65.4% / 65.4% / 69.2% (n=26) |
| (c) hybrid + graph expansion | 100.0% / 100.0% / 100.0% (n=9) | 57.1% / 42.9% / 57.1% (n=14) | 100.0% / 100.0% / 100.0% (n=5) | 96.2% / 88.5% / 96.2% (n=26) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=4) | 66.7% / 66.7% / 50.0% (n=6) | 66.7% / 100.0% / 100.0% (n=3) | 80.0% / 76.0% / 84.0% (n=25) |

Errors:

- (d) full agent click-owner-032: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-034: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-036: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-038: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-039: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-041: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-043: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-045: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-046: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-049: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-051: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-053: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-054: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-revert-028: LLMRateLimitError: groq (openai/gpt-oss-120b) failed after 5 attempts: HTTP 429: {"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b` in organization `org_01m57bxym9ebvvgty5rwpvn5wp` service tier `on_demand` on tokens per minute (TPM): Limit 8000, Used 6283, Requested 5894. Please try again in 31.327499999s. Need more tokens? Upgrade to Dev Tier today at https
- (d) full agent click-revert-030: LLMRateLimitError: groq (openai/gpt-oss-120b) failed after 5 attempts: HTTP 429: {"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b` in organization `org_01m57bxym9ebvvgty5rwpvn5wp` service tier `on_demand` on tokens per minute (TPM): Limit 8000, Used 7075, Requested 6300. Please try again in 40.3125s. Need more tokens? Upgrade to Dev Tier today at https://co
- (d) full agent click-why-025: LLMError: gemini (gemma-4-26b-a4b-it) failed after 9 attempts: HTTP 504: Deadline expired before operation could complete.

## encode/httpx

| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) plain dense RAG | 49/49 | 65.3% | 37.8% | 87.8% | 87.8% | 59.2% | 59.2% | 13.2% | 4.19 / 29.96 | 2.06 | 4626.94 |
| (b) hybrid BM25+dense | 49/49 | 79.6% | 55.4% | 93.9% | 93.9% | 77.6% | 73.5% | 12.0% | 5.29 / 32.26 | 2.41 | 5245.84 |
| (c) hybrid + graph expansion | 49/49 | 85.7% | 65.3% | 93.9% | 95.9% | 89.8% | 85.7% | 4.7% | 4.29 / 39.84 | 1.76 | 12050.04 |
| (d) full agent | 35/44 (9 errors), 5 not run | 82.9% | 62.4% | 97.1% | 97.1% | 82.9% | 80.0% | 3.3% | 18.7 / 75.94 | 8.71 | 55762.23 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite, gemini/gemini-3.6-flash, gemini/gemini-4-helium, gemini/gemini-4-hydrogen, groq/openai/gpt-oss-120b, groq/openai/gpt-oss-20b.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 100.0% / 100.0% / 100.0% (n=8) | 50.0% / 50.0% / 57.1% (n=14) | 66.7% / 100.0% / 100.0% (n=3) | 50.0% / 45.8% / 54.2% (n=24) |
| (b) hybrid BM25+dense | 100.0% / 100.0% / 100.0% (n=8) | 64.3% / 71.4% / 64.3% (n=14) | 66.7% / 100.0% / 100.0% (n=3) | 70.8% / 70.8% / 79.2% (n=24) |
| (c) hybrid + graph expansion | 100.0% / 100.0% / 100.0% (n=8) | 78.6% / 78.6% / 71.4% (n=14) | 100.0% / 100.0% / 100.0% (n=3) | 83.3% / 91.7% / 87.5% (n=24) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=5) | 75.0% / 75.0% / 75.0% (n=4) | 66.7% / 100.0% / 100.0% (n=3) | 78.3% / 78.3% / 78.3% (n=23) |

Errors:

- (d) full agent httpx-owner-082: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-owner-087: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-owner-089: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-091: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-093: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-095: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-097: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. * Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-101: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. * Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-why-072: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.

## Both repos

| Variant | Answered | Gold cite hit | Gold cite recall | Retrieval hit | Context hit | Exact id match | Judge correct | Hallucinated citations | Latency P50 / P95 (s) | LLM calls / q | Tokens / q |
|---|---|---|---|---|---|---|---|---|---|---|---|
| (a) plain dense RAG | 103/103 | 58.3% | 33.3% | 81.6% | 81.6% | 51.5% | 56.3% | 12.1% | 4.04 / 28.75 | 1.72 | 4087.6 |
| (b) hybrid BM25+dense | 103/103 | 70.9% | 49.5% | 94.2% | 94.2% | 68.9% | 68.0% | 9.8% | 3.69 / 30.87 | 1.87 | 4644.72 |
| (c) hybrid + graph expansion | 103/103 | 86.4% | 64.7% | 94.2% | 96.1% | 84.5% | 86.4% | 5.4% | 3.57 / 52.74 | 1.61 | 11403.83 |
| (d) full agent | 73/98 (25 errors) | 82.2% | 61.6% | 98.6% | 98.6% | 80.8% | 79.5% | 4.4% | 22.06 / 96.82 | 8.52 | 56213.47 |

Models used: gemini/gemini-3.1-flash-lite, gemini/gemini-3.5-flash-lite, gemini/gemini-3.6-flash, gemini/gemini-4-helium, gemini/gemini-4-hydrogen, groq/openai/gpt-oss-120b, groq/openai/gpt-oss-20b.

By category (judge correct / exact id match / gold citation hit):

| Variant | owner | release | revert | why |
|---|---|---|---|---|
| (a) plain dense RAG | 100.0% / 100.0% / 100.0% (n=17) | 35.7% / 28.6% / 32.1% (n=28) | 75.0% / 100.0% / 100.0% (n=8) | 50.0% / 40.0% / 52.0% (n=50) |
| (b) hybrid BM25+dense | 100.0% / 100.0% / 100.0% (n=17) | 42.9% / 42.9% / 39.3% (n=28) | 87.5% / 100.0% / 100.0% (n=8) | 68.0% / 68.0% / 74.0% (n=50) |
| (c) hybrid + graph expansion | 100.0% / 100.0% / 100.0% (n=17) | 67.9% / 60.7% / 64.3% (n=28) | 100.0% / 100.0% / 100.0% (n=8) | 90.0% / 90.0% / 92.0% (n=50) |
| (d) full agent | 100.0% / 100.0% / 100.0% (n=9) | 70.0% / 70.0% / 60.0% (n=10) | 66.7% / 100.0% / 100.0% (n=6) | 79.2% / 77.1% / 81.2% (n=48) |

Errors:

- (d) full agent click-owner-032: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-034: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-036: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-038: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-owner-039: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-041: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-043: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-045: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-046: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-049: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-051: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-053: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-release-054: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent click-revert-028: LLMRateLimitError: groq (openai/gpt-oss-120b) failed after 5 attempts: HTTP 429: {"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b` in organization `org_01m57bxym9ebvvgty5rwpvn5wp` service tier `on_demand` on tokens per minute (TPM): Limit 8000, Used 6283, Requested 5894. Please try again in 31.327499999s. Need more tokens? Upgrade to Dev Tier today at https
- (d) full agent click-revert-030: LLMRateLimitError: groq (openai/gpt-oss-120b) failed after 5 attempts: HTTP 429: {"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b` in organization `org_01m57bxym9ebvvgty5rwpvn5wp` service tier `on_demand` on tokens per minute (TPM): Limit 8000, Used 7075, Requested 6300. Please try again in 40.3125s. Need more tokens? Upgrade to Dev Tier today at https://co
- (d) full agent click-why-025: LLMError: gemini (gemma-4-26b-a4b-it) failed after 9 attempts: HTTP 504: Deadline expired before operation could complete.
- (d) full agent httpx-owner-082: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-owner-087: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-owner-089: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-091: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-093: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-095: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.
- (d) full agent httpx-release-097: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. * Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-release-101: LLMRateLimitError: gemini (gemini-3.5-flash-lite) failed after 9 attempts: HTTP 429: You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. * Quota exceeded for metric: generativelanguage.goo
- (d) full agent httpx-why-072: LLMError: gemini (gemini-3-flash-preview) HTTP 404: models/gemini-3-flash-preview is not found for API version v1, or is not supported for generateContent. Call ModelService.ListModels to see the list of available models and their supported methods.

