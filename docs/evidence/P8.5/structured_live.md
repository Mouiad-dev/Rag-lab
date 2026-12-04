# P8.5-03b live structured output (local Ollama)

Date: 2026-11-30. Ollama 0.40.19, model `gemma4:e4b`, no keys, no paid calls.
Command:

```bash
RAG_LIVE_OLLAMA=1 uv run --no-sync pytest tests/live/test_structured_live.py -m live -v -s -p no:cacheprovider
```

Result: 2 passed in 133 s. Invariants only (schema-valid dict, or `invalid_structured_output` with usage); this says nothing about triage or judge quality.

| Case | Outcome | Time | Tokens in/out | Fields |
|---|---|---|---|---|
| Triage, English (fake arXiv URL) | valid | 91.7 s (first call, model load not controlled) | 60 / 276 | maturity `paper_only`, phase 3, confidence 0.95, 1 claim |
| Triage, Arabic (fake arXiv URL) | valid | 36.0 s | 51 / 224 | maturity `paper_only`, phase 1, confidence 0.1, 1 claim |
| Judge j-01 | ok | - | - | label `supported` |
| Judge j-02 | ok | - | - | label `unsupported` |
| Judge j-03 | ok | - | - | label `supported` |

An earlier run of the same triage test the same day returned, for the Arabic case, maturity `production_use`, phase 1, confidence 0.1 (valid; 46.4 s). Outputs vary between runs.

Not run: the Anthropic (`anthropic-haiku`) structured call. It is a paid call and needs an agreed budget; the owner runs it in their own shell.
