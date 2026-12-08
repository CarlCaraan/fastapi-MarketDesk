# News evidence retrieval: staged precision gate

**Operating default: exact-only.** `MARKETDESK_NEWS_SEMANTIC=1` enables experimental ranking in the standalone helper; the v1.1.4 news API does not send embedding requests. The staged semantic run failed the precision gate. Revisit only after event-aware validation and a larger, held-out publisher/filing sample. Similarity is a retrieval cue, not source verification, proof of support, or market advice.

`rank_semantic(query, candidates, *, ticker, event_date)` returns the original matching dictionaries (no mutation or score injection). Supply independently verified `ticker` and **event** `event_date` (not ingestion date), plus excerpt `text`. Matching is by exact uppercase ticker, strict ISO calendar date within ±1 calendar day, and only then excerpt text. The baseline uses a case-folded, whitespace-normalized contiguous query phrase. Exact hits come first; the optional mode appends qualifying non-exact hits by cosine score (initial cutoff 0.72, stable ties). A short/empty query or no usable evidence yields `[]`. If Ollama is missing, returns an error, or provides invalid vectors, only the baseline hits survive.

This uses stdlib direct HTTP to `127.0.0.1:11434` only: no environment host overrides, proxy, redirects, cloud model, or LangChain. The tag must be locally listed with the exact registry manifest digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f` and no remote metadata before submitting text. The registry manifest's model layer is 274,290,656 bytes.[1] Requests distinguish `search_query:` from `search_document:` [2] and select the `:local` source suffix.[3] Per call: scan at most 128 rows, send at most 16 excerpts in one embedding batch, reject queries over 384 characters, cap excerpt input at 1,200 characters, read at most 512 KiB plus one size-check byte per response, use a 4-second socket I/O timeout, and return at most five rows.

## Reproduce

From BackEnd, using its Python interpreter:

```bash
python -m unittest discover -s tests -p test_semantic_retrieval.py -v
python -m scripts.benchmark_news_semantic --exact-only
python -m scripts.benchmark_news_semantic
```

The fixture is hand-authored fictional market copy, not live headlines or factual claims about the named companies. There are eight query cases and 29 labeled candidate pairs: six same-event positives (four paraphrases), nine same-company unrelated events, six outside-window candidates, five wrong-company candidates, and three insufficient-evidence negatives. Near misses include a cloud region in the wrong country, a different debt instrument/amount, and a dividend action in the opposite direction. The script emits exact counts, per-case IDs and error labels, and micro precision/recall. The hybrid gate requires higher true-positive count, zero false positives, and retention of all exact true positives. Exit `0` means pass (or exact-only mode), `1` means gate failed, and `2` means no complete live-model result. The benchmark will not present exact fallback as measured hybrid precision. This small synthetic fixture is a staged regression check, not an estimate of production precision; it does not cover incorrectly assigned upstream metadata, multilingual coverage, or the many ways excerpts can misrepresent a claim.

## Recorded staging result

| Mode | TP | FP | FN | Correct empty cases | Precision | Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Exact | 2 | 0 | 4 | 4/4 | 2/2 | 2/6 |
| Hybrid, real Ollama (warm, 12 s diagnostic timeout) | 6 | 6 | 0 | 2/4 | 6/12 | 6/6 |

The live daemon did not list the embedding tag and was left untouched. The digest-verified `nomic-embed-text:v1.5` was installed into the approved `C:\AI\Ollama\models` via a separate loopback server, which was stopped after testing. The cold 4-second run returned 0/6 batches, and a warmed 4-second run returned 5/6. A warmed diagnostic run with a 12-second timeout (not a production setting change) returned 6/6 batches. At the original 0.72 cutoff, it found all four missed paraphrases but accepted five unrelated same-company events and one insufficient-evidence item. Wrong-company and out-of-window cases did not leak. The gate failed (exit `1`). Do not tune the threshold on this fixture alone: check event-specific attributes and evaluate on held-out examples before exposing semantic candidate ranking to the app.

## Sources

[1] https://registry.ollama.ai/v2/library/nomic-embed-text/manifests/v1.5 — Ollama registry: nomic-embed-text v1.5 manifest
[2] https://huggingface.co/nomic-ai/nomic-embed-text-v1.5 — Nomic Embed Text v1.5 model card
[3] https://github.com/ollama/ollama/blob/v0.40.21/internal/modelref/modelref.go — Ollama v0.40.21: local model reference parsing
