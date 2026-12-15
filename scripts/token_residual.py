"""Estimate the PM-tool arm's token usage as a cache residual; write it next to the run's outputs.

The run that hit the quota exited before writing test-pm-usage.jsonl. The cache stores every
response with its usage, so the PM arm's usage is estimated as (all cached responses for the model)
minus (the usage the flat and SQL arms recorded). Any other cached call on the same model (a trial
`tracewise ask`, for example) is included in the residual; the response count shows how many.

    python scripts/token_residual.py [model]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tracewise.evaluate import load_jsonl
from tracewise.llm import DEFAULT_MODEL


def main(model: str = DEFAULT_MODEL) -> None:
    run = Path("results/eval/runs") / model
    cache = {"responses": 0, "prompt_tokens": 0, "completion_tokens": 0}
    for f in Path("results/llm-cache").glob("*/*.json"):
        rec = json.loads(f.read_text())
        if rec.get("model") == model:
            cache["responses"] += 1
            for k in ("prompt_tokens", "completion_tokens"):
                cache[k] += (rec.get("usage") or {}).get(k, 0)
    recorded = {}
    for arm in ("flat", "sql"):
        rows = load_jsonl(run / f"test-{arm}-usage.jsonl")
        recorded[arm] = {k: sum(r[k] for r in rows) for k in ("calls", "prompt_tokens", "completion_tokens")}
    pm_calls = sum(r.get("steps", 0) for r in load_jsonl(run / "test-pm.jsonl"))
    out = {
        "model": model, "cache_total": cache, "recorded": recorded,
        "pm_residual": {
            "responses": cache["responses"] - sum(r["calls"] for r in recorded.values()),
            "prompt_tokens": cache["prompt_tokens"] - sum(r["prompt_tokens"] for r in recorded.values()),
            "completion_tokens": cache["completion_tokens"] - sum(r["completion_tokens"] for r in recorded.values()),
        },
        "pm_model_calls_in_outputs": pm_calls,
        "note": "Residual, not a recorded measurement: it includes any other cached call on this model.",
    }
    (run / "pm-usage-residual.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
