# Self-Healing Agentic Workflows

Explores agent workflows that can detect failures, attempt recovery,
and escalate when automation should stop.

Today the repository is `shaw`, a small Python CLI that covers the first part of that idea: it runs the commands in a
workflow file, tries a failing step again, stops when that does not help, and writes a record you can audit.

> **`shaw` runs real commands, with your permissions.** Only run workflow files you trust.
> `[PARTIAL]` Failure detection, retries and stopping are built. Fallback steps and escalation to a person are not.
> Research prototype: see [DISCLAIMER.md](DISCLAIMER.md).

![A step fails until its input arrives, then the run recovers](docs/demo/gifs/02-self-healing-run.gif)

**[See the real run, step by step](docs/real-run.md)**, or [try it yourself](examples/orders-report/README.md).

A good run means all of the following:

- the command exits `0`
- every step ended in a command that exited `0`
- one run file holds every attempt of every step, and `evidence.jsonl` gained exactly one line for that run
- anything that went wrong was reported, and never counted as success

## What it does

| Area | Behaviour |
|------|-----------|
| Running steps | Each step is a program and its arguments, run in order without a shell. The run stops at the first step that fails for good; later steps are recorded as skipped. |
| Retries | A step may be tried up to 10 times with a wait in between. A command that cannot be started is not tried again. |
| Time limits | A command that takes too long is stopped, together with the processes it started. The whole run has a limit too. |
| Stopping | Ctrl-C and the other stop signals end the running command, and the run is still recorded. |
| Checks first | The whole file is checked and the output folder is tried before the first command. A mistake in the last step means that nothing runs. |
| Unclear input | Repeated keys, duplicate ids, unsupported keys, YAML aliases, invisible line breaks and numbers such as `010` (8 in YAML) are rejected. |
| Journal | An entry is flushed to disk before and after every attempt, so a run that is cut short still shows what it did. |
| Records | The run file holds every attempt with its exit code and time, and the last 4 KB of output for failed ones. The evidence line carries the SHA-256 of the workflow file and of the run file. |
| Safe writes | The log is locked while a line is added. A half-written earlier line is kept apart from the next one. If the record cannot be completed, the exit code says so. |

## Architecture

```mermaid
flowchart LR
    wf[/"Workflow file<br/>YAML or JSON"/]
    subgraph shaw["shaw run"]
        direction LR
        cli["cli.py<br/>arguments, exit codes"]
        loader["loader.py<br/>parse and validate"]
        stopping["stopping.py<br/>stop signals"]
        runner["runner.py<br/>order, retries, limits"]
        process["process.py<br/>run one command"]
        journal["journal.py<br/>record as it happens"]
        evidence["evidence.py<br/>final record"]
        cli --> loader --> runner --> process
        cli --> stopping -->|asks to stop| runner
        runner --> journal
        runner --> evidence
    end
    subgraph out["Output directory (--out)"]
        jfile[("runs/RUN_ID.journal.jsonl")]
        run[("runs/RUN_ID.json")]
        log[("evidence.jsonl")]
    end
    wf --> loader
    process --> cmd["your commands"]
    journal --> jfile
    evidence --> run
    evidence --> log
```

- **`cli.py`** ties the parts together, prints errors to stderr with control characters escaped, and sets the exit code.
- **`loader.py`** is the input boundary. Everything about the file is checked here, before anything runs.
- **`runner.py`** runs the steps in order, tries them again where the file allows it, and builds the record.
- **`process.py`** runs one command in its own process group, with a time limit, and clears up what it leaves behind.
- **`stopping.py`** turns Ctrl-C and the other stop signals into a request that the runner acts on.
- **`journal.py`** writes the per-run journal. It refuses further entries once one was lost or the file was changed.
- **`evidence.py`** writes the run file, then adds one line to the shared log.

### Lifecycle of a run

```mermaid
sequenceDiagram
    actor User
    participant shaw
    participant Command
    participant Disk as Output directory
    User->>shaw: shaw run --workflow FILE --out DIR
    alt file is invalid, or the output cannot be written
        shaw-->>User: error, exit 2, nothing was run
    else ready
        loop each attempt of each step
            shaw->>Disk: journal: attempt started
            shaw->>Command: run, with a time limit
            Command-->>shaw: exit code, or killed on a stop signal
            shaw->>Disk: journal: attempt finished
        end
        shaw->>Disk: run file, then evidence line
        shaw->>Disk: journal: run finished
        alt a record could not be written
            shaw-->>User: error, exit 3
        else complete
            shaw-->>User: exit 0 if every step succeeded, 1 if one failed, 128 + signal if stopped
        end
    end
```

### Lifecycle of a step

```mermaid
stateDiagram-v2
    [*] --> Running
    Running --> Succeeded: exit 0
    Running --> Failed: other exit code, or too slow
    Failed --> Running: attempts left, after the delay
    Failed --> Stopped: no attempts left
    Running --> Stopped: could not be started, stop signal, or run limit
    Failed --> Stopped: stop signal or run limit during the delay
    Succeeded --> [*]: next step
    Stopped --> [*]: later steps are skipped
```

## Quickstart

Requires Python 3.10 or newer, on Linux or macOS.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
shaw run --workflow workflows/example.yaml --out out
```

This runs `echo` and `ls`, and writes `out/runs/<run_id>.json`, `out/runs/<run_id>.journal.jsonl` and
`out/evidence.jsonl`. For a run that fails and recovers, try the [orders report](examples/orders-report/README.md).

### Workflow file

```yaml
id: orders-report                 # optional, as is the name
name: Build and publish the orders report
steps:
  - id: collect
    run: ["cp", "inbox/orders.csv", "orders.work.csv"]
    max_attempts: 8
    retry_delay_s: 1
```

| Step key | Meaning |
|----------|---------|
| `run` | The program and its arguments, as a list of strings. Required. No shell is involved: for pipes or `$VARIABLES`, write `["sh", "-c", "..."]`. |
| `id`, `name` | Optional. Ids must be unique. |
| `timeout_s` | Seconds one attempt may take, 1 to 3600. Default 60. |
| `max_attempts` | 1 to 10. Default 1. |
| `retry_delay_s` | Seconds to wait before trying again, 0 to 300. Default 0. |

Commands run in the folder where you start `shaw`, with its environment. They get no input, and their output is not shown.

A key that is not listed is an error. Quote text that YAML would read as another type, such as `"on"`, `"012"` or
`"2026-01-01"`. Ids and names may be up to 1,000 characters, a file up to 1 MiB and 100 steps. Files are read as UTF-8.
`--out DIR` sets the output directory; the default is `out`. `--max-seconds N` stops the whole run, retry waits included,
after N seconds; the default is 3600, so raise it for a longer workflow.

### Exit codes

| Code | Meaning |
|------|---------|
| `0` | Every step succeeded and the record is complete. |
| `1` | A step failed for good, or the run reached `--max-seconds`. The record is complete. |
| `2` | The arguments, the file or the output folder are not usable. **No command was run.** |
| `3` | Commands were run, but the record is incomplete. Read the journal. |
| `130`, `143`, `129`, `131` | Stopped by Ctrl-C (`SIGINT`), `SIGTERM`, `SIGHUP` or `SIGQUIT`. If commands had been run, the record is complete. |

### Stopping a run

Press Ctrl-C, or send one of the signals above. `shaw` asks the running command to stop, kills it after 5 seconds if it
has not, starts nothing else, and records the run as `interrupted`. A second signal kills the command at once and does
not wait for the record, so it ends in exit code `3`, or `2` if no command had been run. A stop that arrives when the
last step has already succeeded changes nothing: the exit code is `0`.

Signals within half a second of each other count as one, because closing a terminal window can send the same one twice.
To stop at once, press Ctrl-C again after a moment.

A signal that was ignored when `shaw` started stays ignored, so `nohup shaw run ...` keeps going when the terminal closes.

### Check a record

```bash
shasum -a 256 workflow.yaml            # matches input_sha256 in evidence.jsonl
shasum -a 256 out/runs/RUN_ID.json     # matches run_file_sha256
```

Nothing compares them for you, and they are not a signature: someone who edits both files can recompute them.

### Tests

Run the tests with `make test`, or:

```bash
pip install -e ".[dev]"
pytest -q
```

### Reproduce the demo

The demo runs the [orders report](examples/orders-report) in a temporary directory with a minimal environment.
It needs `ffmpeg` on `PATH` (or `pip install imageio-ffmpeg`), and a one-time browser download for Playwright.

```bash
pip install -e ".[dev]" -r scripts/demo/requirements.txt
python -m playwright install chromium
python scripts/demo/run_demo_capture.py
```

This records into `docs/demo.partial/`, then scans the docs, scripts, diff, and media for local identifiers and
secrets. The files in `docs/demo/` are replaced only if the scan passes. The scan reads pixels too when `tesseract`
is installed. To scan without recapturing, run `python scripts/demo/leak_scan.py`. IDs, times and the number of failed
attempts differ between recordings.

## Limitations

- If `shaw` is killed with `SIGKILL`, the running command keeps running. The journal shows that it was started.
- While `shaw` is suspended with Ctrl-Z, the running command carries on and no time limit is enforced.
- If a terminal window is closed at the moment a record is written, and that write takes more than half a second, the
  record can be left incomplete. The exit code is `3`.
- A log that is a pipe nobody reads blocks `shaw` until a second stop signal.
- Retrying is safe only if the command can be run twice. `shaw` undoes nothing.
- A command can escape the clean-up by starting its own session.
- The journal and the run file hold the command arguments, and the run file holds output of failed attempts. Both can
  contain secrets. They are readable by their owner only. Pass secrets in environment variables, not as arguments.
- The records are not protected from the commands themselves, which run as you and can edit or delete them. Swapping the
  log for a pipe or device, or removing the journal, is noticed; careful tampering is not.
- Running commands is refused on Windows.
- `evidence.jsonl` must be readable as well as writable, so that a half-written last line can be seen. A write-only log
  ends in an error and exit `2`.
- If the log is moved after it is locked and before its line is written, the line stays with the moved file.
- A stop or a power failure between the run file and its evidence line leaves the first without the second. The journal of
  such a run does not end in `run_finished`, but nothing looks for that.
- `fsync` is not a guarantee against power loss everywhere: on macOS it does not force the drive's own cache to disk.
  When `--out` or one of its parents is newly created, the folder that holds the new one is not flushed.
- CI runs the tests on Linux with Python 3.11 only.

The [audit record](AUDIT_AND_PLAN.md) lists the open product decisions and the remaining backlog.

## License

MIT, see [LICENSE](LICENSE).
