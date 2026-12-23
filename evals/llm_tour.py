"""Tour notes from a real local model: how many survive the check that every name they use exists."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from code_atlas.analysis import tour  # noqa: E402
from code_atlas.llm import explain  # noqa: E402
from code_atlas.scan import scan  # noqa: E402

model, repos = sys.argv[1], sys.argv[2:]
kept = dropped = 0
samples = []
for repo in repos:
    proj = scan(repo)
    for key, _ in tour(proj, size=8):
        result = explain(proj, key, model)
        kept += bool(result["text"])
        dropped += not result["text"]
        if len(samples) < 6:
            samples.append({"function": key, **result})
print("RESULT " + json.dumps({"model": model, "notes": kept + dropped, "kept": kept, "dropped": dropped}))
print("SAMPLES " + json.dumps(samples, ensure_ascii=False))
