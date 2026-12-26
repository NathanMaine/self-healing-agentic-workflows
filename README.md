# Self-Healing Agentic Workflows

Explores agent workflows that can detect failures, attempt recovery,
and escalate when automation should stop.

Today the repository is `shaw`, a small Python CLI that covers the first part of that idea: it loads a workflow
file, rejects ambiguous input, plays through a failure and a retry, and writes a record you can audit.

> **Execution is simulated.** No step action is run. The first attempt of the first step is failed on purpose and the
> retry succeeds. Every record carries `"simulated": true`. Real step execution, retry policies, and escalation are
> not built yet. Research prototype: see [DISCLAIMER.md](DISCLAIMER.md).

![shaw end-to-end demo with synthetic data](docs/demo/gifs/01-hero-walkthrough.gif)

[Watch the full-resolution video (MP4, about 40 seconds)](docs/demo/videos/01-hero-walkthrough.mp4)

A good run means all of the following:

- the command exits `0`
- one run file holds every attempt of every step
- `evidence.jsonl` gained exactly one line for that run
- anything that went wrong was reported, and never counted as success

## What's new

| Area | Behaviour now |
|------|---------------|
| Setup | `make test` and `make run` work from a clean clone; the quickstart installs the package before running it. |
| Bad input | Malformed YAML and JSON produce a one-line error and exit `2` instead of a traceback. |
| Input limits | The workflow `id` and `name` and each step `id` and `name` are capped at 1,000 characters of JSON. YAML aliases and merge keys are rejected, so a file cannot repeat its own content. |
| Ids and names | Must be non-empty strings. A value YAML reads as another type, such as `on`, `NO` or `012`, is rejected with a hint to quote it. Before, it was accepted, and ids and the workflow name were recorded as `true`, `false` or `10`. |
| Traceable records | The run file and the evidence line carry the SHA-256 of the workflow file. The line also carries the completion time and the SHA-256 of the run file. |
| Encoding | Workflow files are read as UTF-8 on every system, so names are no longer garbled under another locale. Files in other encodings are rejected. |
| Dependency floor | Requires PyYAML 6.0.5 or newer. Older releases mishandle merge keys, which are now rejected outright. |
| Silent data loss | Duplicate step ids and repeated keys (such as two `steps:` blocks) are rejected. |
| Ignored settings | Unsupported keys, such as `retries`, produce a warning. |
| Truthful records | `success` is computed from the last attempt of every step; events carry a `detail` field; records are marked `simulated`. |
| Safe writes | The evidence log is locked before anything is published. The run file is written to a temporary name, flushed with `fsync` and renamed, then its line is appended and flushed, where the filesystem supports it (see [Limitations](#limitations)). A half-written earlier line is kept apart from the next record, and a failed write is reported. If the log is rotated while a run waits for the lock, the line goes to the new log. A closed or full terminal or pipe no longer changes the exit code. |

![Rejected input and a warning, recorded from the CLI](docs/demo/gifs/02-validation-guardrails.gif)

## Architecture

```mermaid
flowchart LR
    wf[/"Workflow file<br/>YAML or JSON"/]
    subgraph shaw["shaw run (one process)"]
        direction LR
        cli["cli.py<br/>arguments, exit codes"]
        loader["loader.py<br/>parse and validate"]
        runner["runner.py<br/>simulate attempts"]
        evidence["evidence.py<br/>persist"]
        cli --> loader --> runner --> evidence
    end
    subgraph out["Output directory (--out)"]
        run[("runs/RUN_ID.json")]
        log[("evidence.jsonl")]
    end
    wf --> loader
    loader -. "invalid or unreadable: exit 2, nothing written" .-> err["stderr"]
    evidence --> run
    evidence --> log
    evidence -. "cannot write: exit 2" .-> err
```

- **`cli.py`** parses `run --workflow FILE --out DIR`, prints warnings and errors to stderr with control characters
  escaped, and sets the exit code.
- **`loader.py`** is the input boundary. It reads YAML with a safe loader, rejects repeated keys and duplicate step
  ids, checks that ids and names are non-empty strings within 1,000 characters of JSON, hashes the file, and fills in
  missing ids.
- **`runner.py`** turns the validated steps into a run record. It executes nothing: it records one injected failure,
  one recovery, and a success for every other step.
- **`evidence.py`** is the only writer. It locks the shared log, creates the run file, then appends one summary
  line to the log.

### Lifecycle of a run

```mermaid
sequenceDiagram
    actor User
    participant CLI as cli.py
    participant Loader as loader.py
    participant Runner as runner.py
    participant Store as evidence.py
    participant Disk as Output directory
    User->>CLI: shaw run --workflow FILE --out DIR
    CLI->>Loader: load_workflow(FILE)
    alt unreadable, invalid or oversized
        Loader-->>CLI: error
        CLI-->>User: message on stderr, exit 2, nothing written
    else valid
        Loader-->>CLI: steps and warnings
        CLI->>Runner: execute_workflow(workflow)
        Runner->>Runner: injected failure on the first step, one retry
        Runner-->>CLI: run record
        CLI->>Store: write_artifacts(record, DIR)
        Store->>Disk: lock the log
        Store->>Disk: write and flush a partial run file, then rename it
        Store->>Disk: append one line to the log and flush it
        alt a write fails
            Store->>Disk: remove the run file
            Store-->>CLI: error
            CLI-->>User: message on stderr, exit 2
        else both written
            Store-->>CLI: paths
            CLI-->>User: exit 0 if the run succeeded, else 1
        end
    end
```

### Lifecycle of a step

```mermaid
stateDiagram-v2
    [*] --> Attempt1
    Attempt1 --> Failed: first step only (injected)
    Attempt1 --> Succeeded: every other step
    Failed --> Attempt2: one retry
    Attempt2 --> Recovered
    Succeeded --> [*]
    Recovered --> [*]
```

A run is successful only if the last attempt of every step succeeded.

## Visual walkthrough

Every frame shows real command output produced from synthetic data. Run IDs, run file hashes and timestamps are replaced
with fixed placeholders.

### 1. Input

A workflow has an `id`, a `name`, and a list of `steps`, each with an `id` and a `name`.

![Command help and a synthetic workflow file](docs/demo/screenshots/01-overview.png)

### 2. Run

One command takes the file and produces one run file, one evidence line, and exit code `0`.

![A successful run and the files it created](docs/demo/screenshots/02-run-workflow.png)

### 3. The run record

The run file keeps the failed attempt next to the recovery, so the history is not flattened into "success".

![Run record showing a simulated failure followed by recovery](docs/demo/screenshots/03-run-record.png)

### 4. The evidence log

JSON workflows behave like YAML ones. `evidence.jsonl` is append-only, with one summary line per run.

Each line names the input and the run file by SHA-256, so both can be checked:

```bash
shasum -a 256 workflow.yaml            # matches input_sha256
shasum -a 256 out/runs/RUN_ID.json     # matches run_file_sha256
```

Nothing compares them for you, and they are not a signature: someone who edits both files can recompute them.

![A JSON workflow run and the evidence log](docs/demo/screenshots/04-evidence-log.png)

### 5. Validation guardrails

Input that would be ambiguous or lose data is rejected before anything is written. Keys that have no effect are
reported instead of silently dropped.

![Five rejected workflows and one warning](docs/demo/screenshots/05-guardrails.png)

### 6. Write safety

The demo leaves a half-written line in the log on purpose. The next record starts on its own line. The fragment stays
in the file, so readers of the log should skip lines that do not parse. An output path that cannot be written ends in
an error and exit `2`.

![Write safety clip](docs/demo/gifs/03-write-safety.gif)

![A torn line kept apart from the next record, then a failed write](docs/demo/screenshots/06-write-safety.png)

### 7. Verification

The test suite, followed by every artifact the demo created.

![Test results and produced artifacts](docs/demo/screenshots/07-verification.png)

## Quickstart

Requires Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
python -m shaw.cli run --workflow workflows/example.yaml --out out
```

Outputs: `out/runs/<run_id>.json` and `out/evidence.jsonl`, including a simulated failure + retry recovery event.
Installing the package also provides the `shaw` command.

### Configuration

| Option | Meaning |
|--------|---------|
| `--workflow FILE` | Workflow in YAML (`.yaml`, `.yml`) or JSON. Required. |
| `--out DIR` | Output directory. Default: `out`. |

A workflow supports `id`, `name`, and `steps` (each with `id` and `name`). Any of these ids and names that is
written must be a non-empty string. A workflow `id` or `name` or a step `id` that is left out gets a default. Quote values
that YAML would read as another type, such as `"on"`, `"NO"`, `"012"` or `"2026-01-01"`. Each may be at most 1,000 characters written as JSON with
non-ASCII characters unescaped, quotes included. Step ids must be unique, and a key may not appear twice in the same
object. Other keys are ignored with a warning. The file is read as UTF-8. YAML aliases (`*name`) and merge keys (`<<`)
are rejected: write the content out where it is used. At most 20 warnings about ignored keys are printed, each naming
at most 20 keys.

Exit codes: `0` run succeeded, `1` run recorded but unsuccessful, `2` the workflow is unreadable or invalid, or the
output could not be written. The simulator always recovers, so `1` does not occur from the CLI today. If a message
cannot be printed, the exit code still says what happened to the run.

### Tests

Run the tests with `make test`, or:

```bash
pip install -e ".[dev]"
pytest -q
```

### Reproduce the demo

The demo runs the CLI in a temporary directory with a minimal environment and synthetic data. It starts no server.
It needs `ffmpeg` on `PATH` (or `pip install imageio-ffmpeg`), and a one-time browser download for Playwright.

```bash
pip install -e ".[dev]" -r scripts/demo/requirements.txt
python -m playwright install chromium
python scripts/demo/run_demo_capture.py
```

This records into `docs/demo.partial/`, then scans the docs, scripts, diff, and media for local identifiers and
secrets. The files in `docs/demo/` are replaced only if the scan passes. The scan reads pixels too when `tesseract`
is installed. To scan without recapturing, run `python scripts/demo/leak_scan.py`. Content is repeatable; file bytes
differ between runs.

## Limitations

- Step execution is simulated (see the note at the top).
- Treat workflow files as trusted input. The number of steps and the file size are not limited, and a file of very
  small steps is written at about 40 times its size.
- File locking and rollback of a failed append apply on POSIX systems. Windows has neither and has not been tested.
- `evidence.jsonl` must be readable as well as writable, so that a half-written last line can be seen. A write-only log
  ends in an error and exit `2`.
- If the log is moved after it is locked and before its line is written, the line stays with the moved file.
- `SIGINT`, `SIGTERM`, `SIGHUP` and `SIGQUIT` wait until both files are written, except when the log is a pipe or
  device. A forced kill (`SIGKILL`) or a power failure between the two can still leave a run file with no evidence line,
  and nothing reports it. Windows holds no signals.
- `fsync` is not a guarantee against power loss everywhere: on macOS it does not force the drive's own cache to disk.
  When `--out` or one of its parents is newly created, the folder that holds the new one is not flushed.
- CI runs the tests on Linux with Python 3.11 only.

The [audit record](AUDIT_AND_PLAN.md) lists the open product decisions and the remaining backlog.

## License

MIT, see [LICENSE](LICENSE).
