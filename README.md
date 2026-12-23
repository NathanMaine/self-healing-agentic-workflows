# Self-Healing Agentic Workflows

Explores agent workflows that can detect failures, attempt recovery,
and escalate when automation should stop.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
python -m shaw.cli run --workflow workflows/example.yaml --out out
```

Outputs: `out/runs/<run_id>.json` and `out/evidence.jsonl`, including a simulated failure + retry recovery event.

Execution is simulated: no step action is run, and every record carries `"simulated": true`.

A workflow supports `id`, `name`, and `steps` (each with `id` and `name`). Step ids must be unique, and a key may not appear twice in the same object. Other keys are ignored with a warning.

Exit codes: `0` run succeeded, `1` run recorded but unsuccessful, `2` the workflow is unreadable or invalid, or the output could not be written.

Run the tests with `make test`.
