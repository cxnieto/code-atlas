# code-atlas

A map of a Python codebase for the first day on it: what calls what, which tests to run when you change a function, and where to start reading. One HTML file, no server, no network.

![The map of study-tutor](docs/map.png)

```
pip install -e .
code-atlas map path/to/project -o atlas.html
code-atlas impact path/to/project Store.review
code-atlas tour path/to/project
```

```
$ code-atlas impact ../study-tutor Store.review
study_tutor.store:Store.review
  3 functions depend on it
  run these 12 tests:
    tests.test_study_tutor:test_a_double_click_counts_once
    ...
```

## For a coding agent

An agent that changes code has the same question as a person: what did I just put at risk? `code-atlas serve` answers it over MCP, for Claude Code or any other client:

```
pip install -e ".[mcp]"
claude mcp add code-atlas -- code-atlas serve path/to/project
```

| Tool | Answers |
| --- | --- |
| `what_breaks` | The functions that depend on this one, and the tests to run |
| `where_to_start` | The reading order of the tour |
| `read_function` | The code of one function, who calls it and what it calls |

It only reads. I have not measured whether an agent works better with it.

## How it works

1. **Scan** every `.py` file with Python's own `ast`: functions and methods, imports (relative ones too) and every call inside each function. Nested functions count as part of the function that holds them.
2. **Resolve** each call: a local name, an imported name, `module.func`, `self.method` (following base classes) or `Class.method`. A call on an object of unknown type, like `store.add()`, is linked only when exactly one method in the project has that name, and it is marked **guess**.
3. **Routes.** A test that sends `client.get("/carts/3/total")` is linked to the handler decorated with `@app.get("/carts/{cart_id}/total")`. Without this, tests of web apps look like they test nothing.
4. **Impact** walks the call graph backwards from a function to every function and test that can reach it.
5. **Tour**: entry points first (`main`, `create_app`, HTTP routes), then the public functions the rest of the code depends on most (PageRank over the call graph). Tests, benchmarks and examples are left out.
6. **Notes (optional).** `--explain qwen2.5-coder:7b` asks a local model through Ollama for two sentences per tour stop. A note that names a function or variable that is not in that code, its callers or its callees is dropped.

## Results

Static analysis can say anything, so I checked it against what really runs. `evals/run_evals.py` runs each project's own test suite with a tracer (`code_atlas/trace_plugin.py`) that records every call between the project's functions and which functions each test executed, then compares with the map. Eleven of my repos, at the commits in `evals/repos.txt`:

| Repo | Calls seen at runtime | Found by the map | Precision* | Tests found |
|---|---:|---:|---:|---:|
| toolgate | 72 | 68 (94%) | 99% | 90% |
| cited-rag | 57 | 45 (79%) | 86% | 76% |
| evalgate | 68 | 62 (91%) | 85% | 83% |
| invoice-lens | 83 | 79 (95%) | 91% | 94% |
| durable-agent | 168 | 124 (74%) | 79% | 78% |
| intent-router | 50 | 42 (84%) | 100% | 71% |
| ask-sql | 43 | 40 (93%) | 87% | 84% |
| llm-relay | 157 | 137 (87%) | 84% | 66% |
| study-tutor | 151 | 141 (93%) | 95% | 79% |
| contract-diff | 54 | 49 (91%) | 98% | 95% |
| street-watch | 43 | 34 (79%) | 87% | 85% |
| **All** | **946** | **821 (87%)** | | |

- **Found by the map**: real calls that the map also drew.
- **Precision\***: of the calls the map drew between functions that ran, how many were seen. A drawn call that was not seen may still be real but untested, so this is a lower bound.
- **Tests found**: for each function, of the tests that really executed it, how many `impact` lists. Median 83%, listing about as many tests as needed (median 1.07 per real one).

What it misses: calls through objects passed around (`store.add()` where several classes have `add`), callbacks, `getattr`, and code reached through frameworks other than HTTP routes. Before route linking, street-watch's "tests found" was 37%: its tests talk to the app over HTTP.

The CI `trace` job clones these repos and reruns the comparison.

**Tour notes from real models** (`evals/llm_tour.py`, GitHub Actions on Ollama, 8 stops in each of toolgate, cited-rag and contract-diff):

| Model | Notes kept | Dropped for naming something not in the code |
|---|---:|---:|
| qwen2.5-coder 7B | 21 | 3 |
| qwen2.5-coder 1.5B | 20 | 4 |

The first run dropped 8 and 14: my check rejected module names like `toolgate.cli`, which are real. The check only proves that every name exists; it cannot tell whether the sentence about it is right.

## Limits

- Python only.
- It is a map of names, not types. Dynamic code (`getattr`, plugins, dependency injection) is invisible.
- "Tests found" depends on the call graph: a test that reaches a function through an unresolved call is missed. Run the full suite before you merge.

## Development

```
pip install -e ".[dev]"
ruff check . && ruff format --check . && pytest -q
evals/fetch_repos.sh repos && python evals/run_evals.py repos/*
```

## License

MIT
