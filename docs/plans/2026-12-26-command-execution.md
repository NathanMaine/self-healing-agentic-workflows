# Command Execution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax.

**Status:** Tasks 1 to 6 are built and merged to `main` through PR #11. Written against `f578aa5`; the first step, F-02, was merged as `483a769` (#10).

**Goal:** `shaw run` executes each step's command, detects failure, retries within a declared budget, stops when the budget is spent, and records what happened.

**Architecture:** The whole workflow is validated before anything runs. A per-run journal is written to disk before and after every attempt. The run file and evidence line are written at the end by the existing writer, with one change: a failed log append no longer deletes the run file.

**Tech stack:** Python 3.10+, standard library and PyYAML. No new dependencies.

**Spec:** `SPEC.md` (one line: failure detection, retries, fallbacks, escalation). This plan covers detection, retries and escalation by stopping.

Tests are given as names and pass conditions. There is no implementation code in this plan.

## Decisions (confirmed as proposed)

| # | Decision | Proposed |
|---|---|---|
| D1 | Keep the simulation as a second mode? | **No.** Remove it. A step without `run` is rejected. |
| D2 | Keep command output in records? | The last 4 KB of stdout and stderr, **failed attempts only**, in the run file, never in `evidence.jsonl`. |
| D3 | Windows? | **Not supported** for `run`: exit 2 with a message. Process groups work differently there and it is untested today. |

## Is this worth building?

Make, CI runners and shell scripts already run commands. `shaw` will not compete with them. What it adds is a record of each attempt tied to the exact input. Build it to make the repository's claim true, or choose the rename instead.

The smallest alternative is `subprocess.run(argv, timeout=...)` in a loop. It was tried and rejected:

| Probe (macOS) | Result |
|---|---|
| A command times out while it has a child process | The child keeps running and finishes its work afterwards |
| A command exits 0 and leaves a background child | Reported as timed out |
| The command's process group is killed | The child dies too |
| The child called `setsid` first, then the group is killed | The child survives (accepted limit) |

Draft 2 comes from a second set of probes, run on macOS and in a Linux container:

| Probe | Result | Consequence |
|---|---|---|
| Ctrl-C ends the parent while a command runs in its own session | The command carries on and finishes its work | Task 1 kills the group on any exception |
| A handler is installed for `SIGHUP` under `nohup` | `SIGHUP` stops being ignored | Task 5 leaves ignored signals ignored |
| A pipe used as the log is opened and closed as a check | Its reader sees end of file and quits | Task 4 does not open a log that is not a regular file |
| The group of a finished command is killed | macOS: permission error before the command is reaped, no such process after. Linux: success, then no such process | Task 1 reaps first |
| The parent is suspended with a 1 second timeout pending | The command outlives its timeout | Accepted limit |
| Signals arrive while the writer holds them | Not delivered until the hold ends | Accepted limit |

## Before this plan: fix F-02 (done, #10)

This came first, as its own small pull request. The latest audit showed that `shaw` can exit 0 when its evidence line is unreadable or went to a rotated log. A run that did real work must not be reported as recorded when it was not.

## Workflow contract

```yaml
steps:
  - id: fetch
    run: ["curl", "-fsS", "https://example.com/data", "-o", "data.json"]
    timeout_s: 30
    max_attempts: 3
    retry_delay_s: 2
  - id: load
    run: ["python3", "load.py", "data.json"]
```

| Key | Rule | Default |
|---|---|---|
| `run` | Required. List of strings. The first is not empty. No NUL character or lone surrogate. | none |
| `timeout_s` | Whole number, 1 to 3600. `yes` and `no` are rejected. | 60 |
| `max_attempts` | Whole number, 1 to 10 | 1 |
| `retry_delay_s` | Whole number, 0 to 300 | 0 |
| `id`, `name` | As today | `step-N`, none |

Any other key, at workflow or step level, is an error. Limits: the file is at most 1 MiB and has at most 100 steps.

## Data flow

```
read and hash the file -> validate everything -> open the output folder and journal
  for each step:
    journal "attempt started" (flushed)  ->  run the command  ->  journal "attempt finished"
      exit 0               -> next step
      failed, attempts left -> wait, try again   (a command that cannot start is not retried)
      failed, none left     -> mark later steps skipped, stop
write run file + evidence line  ->  journal "run finished"  ->  exit
```

A journal that does not end in "run finished" means the run is incomplete.

## Global constraints

- No shell is added. The argument list goes to the operating system unchanged.
- Nothing runs unless the whole file is valid and the output folder accepts writes.
- An attempt starts only after its "started" line is written and flushed with `fsync`. On macOS that does not guarantee it survives a power cut.
- A step is never retried unless it declares `max_attempts` above 1.
- Commands inherit `shaw`'s environment and working directory. Their standard input is empty.
- When a command exits, anything left in its process group is killed. The same happens if `shaw` hits any error while the command runs.
- Commands have no terminal, so one that asks for a password on it fails.
- Run files and journals are readable by the owner only.
- Tests never let a process take the default `SIGQUIT` action (it opens a crash dialog on macOS).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Every step succeeded |
| 1 | A step used up its attempts, or the run hit its time limit |
| 2 | Rejected; **nothing ran** |
| 3 | Something ran, but the record is incomplete; read the journal |
| 128 + signal | Stopped by `SIGINT`, `SIGTERM`, `SIGHUP` or `SIGQUIT` |

Code 3 wins over 1 and over 128 + signal: a missing record is the first thing to know.

Today exit 2 also means "nothing was written". After a command has run it can no longer mean that, which is why 3 exists.

## Review focus

1. A command exits 0 and leaves a child holding its output: success, returned promptly (Task 1).
2. A command prints gigabytes: memory stays bounded (Task 1).
3. The disk fills after a step ran: exit 3, and the journal shows the step (Task 4).
4. Waiting for the log lock, or for a pipe's reader, and the user presses Ctrl-C twice: `shaw` stops (Task 5).
5. A command uses a relative path: it resolves against the folder `shaw` was started in (Task 4).
6. `nohup shaw run ...` and the terminal closes: the run continues (Task 5).

## Tasks

Work on branch `feat/run-commands`. Each task is test first, then code, then one commit.

### Task 1: Run one command safely

**Files:** create `src/shaw/process.py`, `tests/test_process.py`

**Interfaces (produces):**
- `run_command(argv: list[str], timeout_s: float, stop_requested: Callable[[], bool]) -> CommandResult`
- `CommandResult(status, exit_code, signal, error, duration_ms, stdout_tail, stderr_tail)`, where `status` is `exited`, `timed_out`, `interrupted` or `not_started`. Success means `exited` with code 0.

**Behaviour:** new session per command. On timeout or stop: `SIGTERM` to the group, 5 seconds, then `SIGKILL`. Read output while waiting and keep the last 4096 bytes of each stream. After exit, reap the command, kill the group, and wait at most 1 second more for output. "No such process" is normal here; a permission error is reported in `error`, not hidden. On any exception, including `KeyboardInterrupt`, kill the group before re-raising.

- [x] Write failing tests:
  - `test_exit_code_and_signal_are_reported`
  - `test_missing_or_non_executable_command_is_not_started`
  - `test_arguments_are_not_interpreted_by_a_shell`: `$HOME; rm x` arrives as typed
  - `test_timeout_kills_the_command_and_its_children`: a delayed marker file never appears
  - `test_a_command_that_ignores_sigterm_is_killed`
  - `test_success_with_a_background_child_is_success`: returns in under 3 seconds
  - `test_large_output_keeps_only_the_tail`: 200 MB written, peak memory under 100 MB
  - `test_stop_request_ends_the_command`
  - `test_killing_a_finished_group_raises_nothing`
  - `test_an_exception_while_waiting_kills_the_group`
- [x] Run them, confirm they fail, implement, confirm they pass, commit.

### Task 2: The journal

**Files:** create `src/shaw/journal.py`, `tests/test_journal.py`

**Interfaces (produces):** `Journal.create(out_dir: Path, run_id: str) -> Journal`, `Journal.append(entry: dict) -> None`, `Journal.close() -> None`, `Journal.run_id: str`. Path: `out_dir/runs/<run_id>.journal.jsonl`. Reuses the flush helpers in `evidence.py`.

**Entries:** `run_started`, `attempt_started` (with `argv`), `attempt_finished` (status, exit code, signal, duration), `run_finished`.

- [x] Write failing tests:
  - `test_each_entry_is_flushed_before_append_returns`
  - `test_the_new_file_name_is_flushed_on_create`
  - `test_journal_is_owner_only`
  - `test_write_failure_raises`
- [x] Run, fail, implement, pass, commit.

### Task 3: Validate the new contract

**Files:** modify `src/shaw/loader.py`; test `tests/test_command_contract.py`

**Behaviour:** check `run`, `timeout_s`, `max_attempts`, `retry_delay_s` when present; add the two limits; close two existing holes that matter once files run commands: a `!!value` tag that gets a repeated key through (a reader sees one command and another runs), and lone surrogates.

- [x] Write failing tests: one rejection per rule in the contract table, `test_value_tag_cannot_repeat_a_key`, `test_file_and_step_limits`.
- [x] Run, fail, implement, pass, commit. The simulation still works at this point.

### Task 4: Switch to real execution

**Files:** modify `src/shaw/runner.py`, `cli.py`, `loader.py`, `evidence.py`, `workflows/example.yaml`, `tests/fixtures/workflow.yaml`; update tests that rely on the simulation; delete `tests/test_warning_limits.py` (the warnings it covers become errors).

**Interfaces:**
- Consumes: `run_command`, `Journal`
- Produces: `execute_workflow(workflow: dict, journal: Journal, stop_requested: Callable[[], bool]) -> dict`; the run id is `journal.run_id`

**Checking the output first:** create the journal, and open the log for append only if it is a regular file or missing.

**Writer change:** if the log append fails, keep the run file. It is the only place the failure output is stored. The existing tests that expect it to be removed change to expect it kept.

**Journal failure:** before an attempt, do not start it. After an attempt, start nothing else. Exit 2 if nothing has run, otherwise 3.

**Record, `schema_version: 2`:** adds `outcome` (`succeeded`, `failed`, `interrupted`); `simulated` is always `false`; each event has `step_id`, `step_name`, `attempt`, `status` (`success`, `failure`, `skipped`), `reason` (`exit`, `timeout`, `interrupted`, `not_started`, `time_limit`), `exit_code`, `signal`, `duration_ms`, `argv`, and output tails on failures. `notes` says why the run stopped, for example `step 'load' failed after 3 attempts`: this is the escalation record. The evidence line gains `outcome`.

- [x] Write failing tests:
  - `test_successful_workflow_exits_0_with_real_events`
  - `test_failing_step_exits_1_and_later_steps_are_skipped`
  - `test_flaky_step_records_two_real_attempts`
  - `test_no_retry_without_max_attempts`
  - `test_invalid_last_step_means_nothing_runs`
  - `test_unwritable_output_means_nothing_runs`
  - `test_journal_failure_before_an_attempt_stops_the_run`
  - `test_journal_failure_after_an_attempt_exits_3_and_starts_nothing_else`
  - `test_log_failure_after_execution_exits_3_and_keeps_run_file_and_journal`
  - `test_a_pipe_log_is_not_opened_by_the_check`
  - `test_a_command_that_cannot_start_is_not_retried`
  - `test_commands_run_in_the_invocation_folder`
  - `test_output_and_argv_stay_out_of_the_evidence_log`
  - `test_run_is_refused_on_windows`
- [x] Run, fail, implement, pass. Run the whole suite. Commit.

### Task 5: Stopping and time limit

**Files:** modify `cli.py`, `runner.py`; test `tests/test_stopping.py`

**Behaviour:** the first stop signal sets a flag: the command's group is killed, the attempt is journaled as interrupted, the record is written, exit is 128 + signal. A second signal stops `shaw` at once, killing the command's group first, except during the final flush to a regular log, where it waits. A signal that was ignored when `shaw` started stays ignored. `--max-seconds` (default 3600) caps the whole run, including retry waits; `execute_workflow` gains `max_seconds: float`. Any unexpected error exits 2 before the first command and 3 after it, never 1.

- [x] Write failing tests:
  - `test_each_stop_signal_kills_the_command_and_records_the_run` (four signals)
  - `test_second_signal_stops_a_wait_for_the_lock`
  - `test_second_signal_stops_a_blocked_pipe_log`
  - `test_a_run_under_nohup_survives_sighup`
  - `test_stop_during_retry_wait`
  - `test_run_time_limit_stops_the_run`
  - `test_sigkill_of_shaw_leaves_a_started_entry`
  - `test_unexpected_error_never_exits_1`
- [x] Run, fail, implement, pass, commit.

### Task 6: Documents and demo

**Files:** `README.md`, `AUDIT_AND_PLAN.md` (close OD1 and OD3), `scripts/demo/run_demo_capture.py`, `scripts/demo/harness.html`, `docs/demo/`, `tests/test_demo_capture.py`

- [x] README states: a workflow file runs with your permissions, so treat it like a script; keep secrets in environment variables, since arguments and failure output are recorded; retries are not healing, and fallbacks are not built.
- [x] Demo commands are local and harmless; nothing uses the network.
- [x] Re-record, run the leak scan, commit.

## Before the pull request

- [x] Full suite on macOS (3.10, 3.12, 3.13) and Linux (3.11, non-root). No process left running.
- [x] Live smoke: success, failure, timeout, Ctrl-C, `SIGKILL` mid-step.
- [x] Independent review of the diff, aimed at process handling and record integrity. (The fixes it led to, `87c0a67`, were not reviewed again before the merge.)
- [x] Push and pull request only on explicit approval.

## Rollback

Before merge: drop the branch. After merge: revert the squash commit, which restores the simulator. New run files and journals stay on disk and the old version can still append to the same log. **Effects of commands that already ran cannot be undone.**

## Accepted limits

- A child that moves to another session or process group escapes the timeout and the cleanup. `setsid` does this, and so does GNU `timeout` inside a script.
- On Linux, a leftover running as another user (such as a background `sudo`) may go unreported if other leftovers were stopped.
- If `shaw` is force-killed, its command keeps running; the journal shows it started.
- While `shaw` is suspended with Ctrl-Z, its command keeps running and the timeout is not enforced until it resumes.
- If the disk hangs during the final flush, stop signals wait for it.
- No sandbox: commands have your permissions and environment.
- Secrets passed as arguments or printed on failure end up in the records.

## Not in this plan

Fallback commands, result checks, parallel steps, resuming a run, notifications, LLM or agent steps, and a command that verifies records.
