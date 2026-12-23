"""Optional: a local model explains each stop of the reading tour. Names it mentions must exist in the code."""

import json
import re
import urllib.request

from .scan import Project

PROMPT = """You are helping a new developer read a codebase. In two sentences, say what this function does and why
someone would read it early. Mention other functions only by their exact names in backticks.

Function `{name}` in {module}:
```python
{source}
```
It calls: {callees}
It is called by: {callers}
"""


def source(proj: Project, key: str, max_lines: int = 60) -> str:
    f = proj.funcs[key]
    with open(f.path, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()[f.line - 1 : f.end]
    return "\n".join(lines[:max_lines])


def known_names(proj: Project, key: str) -> set[str]:
    names = {proj.funcs[key].name.split(".")[-1]}
    for other in proj.callers(key) + proj.callees(key):
        names.update(proj.funcs[other].name.split("."))
    names.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", source(proj, key)))
    for module in proj.modules:
        names.update(module.split("."))
    return names


def check(text: str, proj: Project, key: str) -> list[str]:
    """Backticked names that appear nowhere in the function, its callers or its callees."""
    names = known_names(proj, key)
    mentioned = re.findall(r"`([A-Za-z_][\w.]*)(?:\(\))?`", text)
    return [m for m in mentioned if not all(part in names for part in m.split("."))]


def explain(proj: Project, key: str, model: str = "qwen2.5-coder:7b", host: str = "http://localhost:11434") -> dict:
    f = proj.funcs[key]
    prompt = PROMPT.format(
        name=f.name,
        module=f.module,
        source=source(proj, key),
        callees=", ".join(proj.funcs[c].name for c in proj.callees(key)) or "nothing in this project",
        callers=", ".join(proj.funcs[c].name for c in proj.callers(key)) or "nothing in this project",
    )
    body = json.dumps(
        {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0, "num_predict": 200}}
    ).encode()
    req = urllib.request.Request(f"{host}/api/generate", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        text = json.loads(r.read())["response"].strip()
    unknown = check(text, proj, key)
    return {"text": text if not unknown else "", "unknown": unknown}
