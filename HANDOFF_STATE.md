# HANDOFF_STATE

## 1. Snapshot Metadata

- **Timestamp (UTC) & Branch:** 2026-12-27T17:20Z, `feat/run-commands` (local only: no upstream, no pull request)
- **HEAD Commit SHA & Summary:** the documentation commit that contains this file. Its parent, the last code commit, is `37e4ae207c14a93b85abc75c0bb2b4e709e706c6` "feat: stop cleanly on signals, and limit a whole run". That commit is 10 ahead of `main` = `origin/main` = `483a769`.
- **Working Tree Status:** Clean apart from one untracked file, `.DS_Store` (made by macOS, not in `.gitignore`; never commit it). No stashes.

## 2. Executive State (Where We Left Off)

`shaw run --workflow FILE [--out DIR] [--max-seconds N]` runs the commands in a YAML or JSON file, retries, stops, and records.

- **Completed & Verified** (plan: `docs/plans/2026-12-26-command-execution.md`, Tasks 1 to 6; proof is the test file named, all pass):
  - Run one command, time limit, clean-up of its process group: `src/shaw/process.py`, `tests/test_process.py`
  - Per-run journal, flushed around each attempt: `src/shaw/journal.py`, `tests/test_journal.py`
  - Workflow contract and validation: `src/shaw/loader.py`, `tests/test_command_contract.py`, `tests/test_input_*.py`
  - Execution, retries, records, exit codes: `src/shaw/runner.py`, `src/shaw/cli.py`, `src/shaw/evidence.py`, `tests/test_run_commands.py`, `tests/test_artifact_writes.py`
  - Stop signals, run limit, no exit 1 on unexpected errors: `src/shaw/stopping.py`, `tests/test_stopping.py`
  - Example and recorded real run: `examples/orders-report/`, `docs/real-run.md`, `docs/demo/`, `tests/test_example.py`
- **In-Flight / Paused Mid-Stream:** no half-built code and no stubs. Open work on finished code:
  - Independent review of `37e4ae2` and `4fc1be2`: started, no result recorded yet. If this line still says so, run a new review before the pull request.
  - `src/shaw/stopping.py:9` and `:31-36`: works, but two properties have no test (see Task #1).
- **Not built** (`SPEC.md` names them): fallback steps, escalation to a person, checks of a step's result beyond its exit code.

## 3. Environment & Verification Baseline

- **Bootstrap / Activate Command:** Python 3.10 or newer, Linux or macOS. There is no `.venv` in the working tree now.

  ```bash
  python3 -m venv .venv && source .venv/bin/activate
  pip install -e ".[dev]"
  ```

- **Current Test / Lint / Build Results** (all at `37e4ae2`, this session):

  | Command | Environment | Result |
  |---|---|---|
  | `pytest -q` | macOS, Python 3.12 | `525 passed in 46.12s` |
  | `pytest -q` | macOS, Python 3.10 | `525 passed in 47.26s` |
  | `pytest -q` | macOS, Python 3.13 | `525 passed in 45.74s` |
  | `pytest -q` | Linux container, Python 3.11, non-root | `525 passed in 46.30s` |
  | example from `examples/orders-report/README.md`, part 1 | same container | fails twice, succeeds, `exit 0` |
  | `python scripts/demo/leak_scan.py` | macOS | `leak scan: clean`, exit 0 |

  No linter, type checker or build step is configured. CI (`.github/workflows/ci.yml`) runs `pytest -q` on Ubuntu, Python 3.11, and has not run on this branch.
- **Required Env Vars / External Services:** none. No `.env`, ports, databases or network. Only re-recording the demo needs more: `scripts/demo/requirements.txt`, a Playwright Chromium and `ffmpeg`.

## 4. Known Blockers, Risks & Traps

- No failing or known flaky tests. No blockers except approval to push.
- Unreviewed code: `37e4ae2` (stop signals, run limit) and `4fc1be2` (fixes to running commands) have had no independent review with a recorded result.
- `docs/demo/` was recorded before `37e4ae2`, so its last picture shows 477 tests. `docs/real-run.md` says so. Re-recording takes about 3 minutes and adds about 14 MB to the repository.
- Undecided: right-to-left override characters (such as U+202E) are accepted in `run` arguments, so a command can display in a different order from what runs.
- Accepted limits are listed in the README under "Limitations" and in the plan under "Accepted limits".

**Do Not Touch / Watch Out For:**

- Exit codes are a contract. 2: no command ran. 3: commands ran and the record is incomplete; wins over 1 and 128 + signal. 1: never from an unexpected error. `Journal.has_attempt` decides between 2 and 3.
- The order of writing is deliberate: journal entry, command, journal entry, then run file, evidence line, `run_finished`. The run file is kept when the line fails.
- `StopNow` derives from `BaseException` and is raised once per run, so clean-up is not interrupted.
- `process.py` holds signal handlers around `Popen` instead of blocking signals, because a command would inherit a block.
- `check_log` must not open a log that is a pipe: its reader would see end of file.
- A stop after the last step has succeeded gives exit 0 on purpose.
- Tests must never let a process take the default `SIGQUIT` action: macOS opens a crash dialog.
- The leak scan refuses local paths, user names and hosts in public files. Keep them out of this file too.
- Push, pull request and merge each need explicit approval from the owner.

## 5. Ordered Next Actions (Resume Queue)

- [ ] **P0, Task #1 (Immediate Resume Target):**
  - **Goal:** close the two test gaps in `src/shaw/stopping.py`. Changing `elif not self._raised:` to `else:` (raise on every later signal), or `class StopNow(BaseException)` to `Exception`, left `tests/test_stopping.py`, `tests/test_run_commands.py`, `tests/test_no_silent_success.py` and `tests/test_process.py` green.
  - **Files to Edit:** `tests/test_stopping.py`. The code in `src/shaw/stopping.py` should not need to change.
  - **Acceptance Criteria / Verification Command:** one new test fails for each of the two changes above when applied by hand, and with them undone `pytest -q` passes with no failures.
- [ ] **P1:** independent review of `37e4ae2` and `4fc1be2`, aimed at process handling and record integrity; fix what it finds, with tests.
- [ ] **P1:** on approval, push `feat/run-commands`, open a pull request to `main`, confirm CI is green. State the breaking changes from `AUDIT_AND_PLAN.md` section 15.
- [ ] **P2:** decide on right-to-left override characters in `run` (reject in `src/shaw/loader.py` `_check_command`, or document).
- [ ] **P2:** design fallback and escalation (OD2 in `AUDIT_AND_PLAN.md` section 5) before writing code.
- [ ] **P2:** widen CI to Python 3.10 and 3.13 and to macOS.

## 6. Cold-Start Prompt for the Next Agent

```text
Resume work on this repository. Read HANDOFF_STATE.md, then README.md.

1. Check the baseline: `git branch --show-current` is feat/run-commands, `git log -2 --oneline` shows a documentation
   commit on top of 37e4ae2, and `git status --short` matches section 1. Report any difference before going on.
2. Set up the environment from section 3 and run `pytest -q`. Expect 525 passed.
3. Obey "Do Not Touch / Watch Out For" in section 4.
4. Do Task #1 from section 5, tests first, and prove it with its acceptance criteria.

Do not push, open a pull request or merge without explicit approval.
```
