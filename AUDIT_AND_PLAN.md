# Audit and Remediation Plan

Audit date: 2026-12-23. Run 1 baseline: `5c950d4` (merged as PR #1). Run 2 baseline: `f9fe142` on `main`. Run 3 baseline: `22f40db` on `main`. Run 4 baseline: `ae419e0` on `main`. Run 5 baseline: `51915c6` on `main`. Run 6 baseline: `793f435` on `main`. Run 7 baseline: `bd7a647` on `main`. Run 8 baseline: `f578aa5` on `main`. Run 9 baseline: `483a769` on `main`; merged through PR #11.

Sections 1 to 14 describe the state at the time of each run. Section 15 is the current one.

## 1. Platform Intent and Definition of Good and Successful Completion

**Intent (from repo docs).** `shaw` is a research prototype (`DISCLAIMER.md`) that explores agent workflows which detect failures, attempt recovery, and escalate when automation should stop (`README.md:3-4`, `SPEC.md:3`). `PLAN.md` orders the work as: (1) schema and executor, (2) validators and retries, (3) escalation rules, (4) examples. The constitution in `memory/constitution.md` is "Reliability, observability, and safe failure over cleverness."

**What existed at the first audit.** (Commands have been run for real since Run 9, see section 15.) A CLI that loads a workflow file, *simulates* one failure and one retry (`README.md:14`), and writes a run record plus an append-only evidence line. No step action is ever executed.

**Primary flow.** `shaw run --workflow F --out D` -> `cli.main` -> `loader.load_workflow` -> `runner.execute_workflow` -> `evidence.write_artifacts` -> `D/runs/<run_id>.json` and `D/evidence.jsonl`.

### Completion criteria

| Dimension | Falsifiable criterion |
| --- | --- |
| A. Core outcome | Following the documented quickstart on a fresh clone works. A valid workflow exits 0, writes exactly one run file, and appends exactly one evidence line with the same `run_id`. Every declared step appears in `events`, in order, and ends in a terminal status. |
| B. Reliability and failure semantics | Each attempt is recorded with its outcome and reason. A recovery is labelled as a recovery only if an earlier attempt failed. Run `success` follows from step outcomes, and the process exit code follows from `success`. |
| C. Data and boundaries | Malformed input is rejected before execution with a one-line plain-English error, a non-zero exit, and no artifacts. Step identity is unambiguous. Records never imply work that did not happen. |
| D. Operational verification | `make test` passes from a fresh clone, and tests assert artifact content and failure paths, not only file existence. |

## 2. Baseline Health

Environment: Python 3.12.8, scratch venv outside the repo (pytest 9.2.0, PyYAML 6.0.5, ruff 0.17.8, mypy 2.5.0). CI uses Python 3.11 and runs `pytest -q` only. The repo configures no linter or typechecker, so ruff and mypy ran with isolated defaults for information.

| Check | Command | Result |
| --- | --- | --- |
| Tests | `pytest -q -p no:cacheprovider` | 1 passed, 0 failed |
| Lint | `ruff check --isolated --no-cache src tests` | 15 errors |
| Types | `mypy --config-file=/dev/null --cache-dir=/dev/null src` | 3 errors in 2 files |
| Make | `make test` | FAIL: `No rule to make target 'test'` |
| Quickstart | `README.md` commands on a clean copy | FAIL: `ModuleNotFoundError: No module named 'shaw'` |

### Run 2 baseline (`f9fe142`)

Same environment and commands.

| Check | Result |
| --- | --- |
| Tests, Python 3.10, 3.11, 3.12 | 39 passed on each, 0 failed |
| ruff (isolated defaults) | 13 errors |
| mypy | 3 errors in 2 files |

### Run 3 baseline (`22f40db`)

Python 3.12.8, scratch venv outside the repo (pytest 9.2.0, PyYAML 6.0.5, ruff 0.17.8, mypy 2.5.0).

| Check | Command | Result |
| --- | --- | --- |
| Tests | `pytest -q -p no:cacheprovider` | 59 passed, 0 failed |
| Lint | `ruff check --isolated --no-cache src tests` | 13 errors |
| Lint, demo scripts | `ruff check --isolated --no-cache scripts` | clean |
| Types | `mypy --config-file=/dev/null --cache-dir=/dev/null src` | 2 errors in 1 file; 3 in 2 files with `types-PyYAML` installed, which matches runs 1 and 2 |

### Run 4 baseline (`ae419e0`)

Same tool versions as run 3, PyYAML 6.0.5 unless stated.

| Check | Command | Result |
| --- | --- | --- |
| Tests | `pytest -q -p no:cacheprovider` | 67 passed, 0 failed |
| Lint | `ruff check --isolated --no-cache src tests` | 13 errors |
| Lint, demo scripts | `ruff check --isolated --no-cache scripts` | clean |
| Types | `mypy --config-file=/dev/null --cache-dir=/dev/null src` (without `types-PyYAML`) | 2 errors in 1 file |

## 3. Prioritized Findings

Line numbers refer to `5c950d4` for F01-F09, F11-F14, F16 and F17, to `f9fe142` for F10, F15, F18 and F19, to `22f40db` for F22 and F23, to `ae419e0` for F24-F26, to `51915c6` for F27-F30, to `793f435` for F31-F33, and to `bd7a647` for F34-F36.

| ID | Severity | Status | Category | Location | Gap / Failure Mode | Proposed Fix | Verification Method |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F01 | P0 | COMPLETED (R1) | Completion blocker | `README.md:8-12` | Quickstart never installs the package or PyYAML; the documented run command fails with `ModuleNotFoundError`. | Add `pip install -e .` to the quickstart. | Run quickstart on a clean copy. |
| F02 | P1 | COMPLETED (R1) | Completion blocker | `Makefile:1-15` | All targets delegate to a parent-directory Makefile that is not part of this repo. | Self-contained targets. | Test: dry-run the Makefile in an isolated directory. |
| F03 | P1 | COMPLETED (R2) | Boundary validation | `loader.py:13-31`, `cli.py:27-29` | `steps: abc` and `steps: [1]` crash with `AttributeError`; a YAML date id crashes at JSON serialization; bad YAML, missing file, and unusable `--out` print tracebacks. | Reject what cannot be stored as strict JSON or iterated as steps; report input and output errors in one line with exit 2. | Parametrized CLI tests. |
| F04 | P1 | COMPLETED (R2) | Evidence integrity | `loader.py:24-30`, `runner.py:25` | Duplicate step ids are accepted, so events cannot be attributed to a step. | Reject duplicate effective ids, including collisions with auto ids. | CLI test. |
| F05 | P1 | COMPLETED (R3) | Truthfulness | `runner.py:34-43`, `evidence.py:17-22` | Neither the run record nor the evidence line says execution was simulated; `success: true` reads as real work. | Additive `simulated: true` field in both. | Artifact content test. |
| F06 | P1 | COMPLETED (R3) | Half-wired recovery log | `runner.py:19-30` | Per-attempt `detail` is built into `attempts` and then discarded (TASKS.md "Log recovery actions" unmet). The discarded text also labels first-try successes "recovered". | Put a correct `detail` on each event. | Event content test. |
| F07 | P1 | COMPLETED (R4) | Silent no-op | `loader.py:27-31`, `runner.py:16-17` | Keys such as `command` or `retries` are ignored without notice. `{command: "false", retries: 0}` is reported as recovered and successful. | Warn on stderr with the ignored key names. | CLI test on stderr. |
| F08 | P2 | COMPLETED (R4) | Latent silent failure | `runner.py:41`, `cli.py:32` | `success` is hard-coded and exit code is always 0, so a failed run would look successful once real failures exist. | Derive `success` from final step outcomes; exit 1 when false. | CLI exit code test. |
| F09 | P1 | PARTIAL (Run 9: execution, detection and retries built; fallback and escalation open, OD2) | Product gap | `runner.py:15-31` | No step execution, failure detection, retry policy, fallback, or escalation (`SPEC.md:3`, `PLAN.md` phases 2 and 3). | Needs a step action contract first. | Not mutated in this run. |
| F10 | P1 (was P2) | COMPLETED (R6) | Silent evidence loss | `evidence.py:7-24` | A torn evidence write (reproduced with a file size limit) leaves no newline, so the next successful run exits 0 with an unreadable record. A failed append also leaves a run file claiming success with no evidence line, and a failed run file write leaves a partial file. Raised to P1 because a later, successful run loses its evidence silently. | Newline guard under a file lock; temp file plus rename; remove the run file if the append fails. | Fault-injection and concurrency tests. |
| F11 | P2 | COMPLETED (R2-R4) | Verification blind spot | `tests/test_shaw_cli.py:11-20` | The only test asserts file existence; no content or failure-path coverage. | Content and failure tests with each fix. | New tests. |
| F12 | P2 | DEFERRED | CI coverage | `.github/workflows/ci.yml:19-20`, `tests/test_shaw_cli.py:6` | No lint or type gate; tests import via `sys.path`, so the installed `shaw` entrypoint is never exercised. | Add CI steps and an entrypoint smoke test. | CI run. |
| F13 | P2 | COMPLETED (R1) | Repo hygiene | repo root | No `.gitignore`, so the quickstart leaves `.venv/`, `out/`, and `*.egg-info` untracked. | Add a minimal `.gitignore`. | `git status` after quickstart. |
| F14 | P3 | DEFERRED | Lint and type debt | `runner.py:8`, `loader.py:5-10` | `any` used as a type, deprecated `typing` aliases (the unused local at `runner.py:17` was removed by R3). | Modernize annotations. | ruff and mypy clean. |
| F15 | P2 (was P3) | COMPLETED (R8) | Portability | `loader.py:14`, `evidence.py:13` | File I/O uses the host encoding. Reproduced: under an ISO-8859-1 locale a UTF-8 name is recorded as mojibake with exit 0. Raised to P2; not reachable on a UTF-8 host. | `encoding="utf-8"`. | Non-ASCII round-trip test. |
| F16 | P3 | DEFERRED | Docs drift | `.specify/memory/constitution.md` | Unfilled Spec Kit template sits beside the real `memory/constitution.md`. | Fill or point to the real one. | Review. |
| F17 | P3 | DEFERRED | Dead code | `cli.py:34-35`, `loader.py:7-17` | Unreachable help fallback; JSON-only fallback for a hard dependency. | Remove. | Tests. |
| F18 | P1 | COMPLETED (R5) | Silent step loss | `loader.py:14-25` | Duplicate mapping keys are accepted and the last one wins. A file with two `steps:` blocks runs only the second and reports success; `id: a` then `id: b` in one step drops `a`. Same for JSON. Missed by run 1. | Reject duplicate keys in YAML and JSON; keep YAML merge overrides working. | CLI tests. |
| F19 | P2 | COMPLETED (R7) | Resource limit | `loader.py:32-37` | YAML aliases in an id or name expand at serialization: a 244-byte file wrote a 22 MB run record, and each further alias level multiplies it by 10. | Cap the encoded size of ids and names (needs an agreed limit). | Size-limit test. |
| F21 | P2 | COMPLETED (R7) | Crash on deep nesting | `evidence.py` `write_artifacts`, `cli.py` `main` | A step id nested about 1000 deep passes the loader, then `json.dumps(indent=2)` raises `RecursionError`: traceback, exit 1, nothing recorded. Reproduced on Python 3.12. | Limit id and name depth in the loader (pairs with F19). | CLI test. |
| F20 | P3 | COMPLETED (R19) | Edge case | `loader.py` `_UniqueKeyLoader` | Keys are compared as written, so `{yes: a, true: b}` or `{1: a, 0x1: b}` still keep one, and `{1: a, '1': b}` writes duplicate JSON keys. Only matters for a mapping used as an id or name. | Closed: ids and names must be strings, so no mapping reaches an artifact. | `tests/test_input_validation.py`. |
| F22 | P3 | DEFERRED | Parsed but unused | `loader.py:108`, `runner.py:23-33` | A step `name` is accepted without warning and never written; the run record identifies steps by id only, although the demo input gives every step a name. | Add `name` to each event (additive schema change). | Event content test. |
| F23 | P2 | COMPLETED (R9) | Resource limit in a dependency | `pyproject.toml:12`, `loader.py:45` | With PyYAML 6.0.3 or older, nested merge keys expand exponentially: an 835-byte file was still loading after 15 seconds. 6.0.4 and 6.0.5 load it at once. The allowed floor was 6.0.1. | Raise the floor to 6.0.5 (not 6.0.4, see F24). | Floor test and timed load test. |
| F24 | P2 | COMPLETED (R9) | Silent wrong value in a dependency | `pyproject.toml:12`, `loader.py:51` | With PyYAML 6.0.4, which the floor allowed, `<<: [*a, *b]` takes the value from `b` instead of `a`: the wrong step id is recorded with exit 0. | Same floor. | Floor test and recorded step id test. |
| F25 | P3 | COMPLETED (R15) | Silent wrong value in a dependency | `loader.py:51` | With PyYAML 6.0.5, the latest release, `<<: [*a, *b]` still takes the value from `b` when `b` overrides a value that both take from the same mapping (`b` merges `a`, or both merge a common base). 6.0.3 took `a`, as the YAML merge rule says. | Needs an upstream fix, or the loader doing its own merge. | Not mutated in this run. |
| F26 | P3 | COMPLETED (R10) | Demo tooling | `scripts/demo/run_demo_capture.py:322-334` | The capture deletes the committed media before recording starts, so a later failure (such as a missing browser) leaves them deleted and the README images broken until restored from git. Reproduced by test. | Keep a copy and put it back unless the capture finishes. | Failed step and failed scan tests. |
| F27 | P2 | COMPLETED (R11) | Demo tooling | `scripts/demo/run_demo_capture.py:316-372` | R10 restored the media in a `finally` block, which `SIGTERM` skips, so a terminated capture still left it deleted. | Record and scan to the side, then replace file by file. | Capture tests, and a real capture sent `SIGTERM`. |
| F28 | P2 | COMPLETED (R12) | Error mapping | `cli.py:22-30,51-52` | A closed output pipe turned a saved, successful run into exit 1 or 120. | Write through one function that absorbs stream errors. | `tests/test_closed_output.py`. |
| F29 | P2 | COMPLETED (R13) | Resource limit | `loader.py:29-44,100-119` | Merging one mapping into many steps grew warnings and memory with the square of the input. A 66 KB file printed 26 MB. | Limit what merges pull in, and shorten warnings. | `tests/test_merge_growth.py`. |
| F30 | P2 | COMPLETED (R14) | Verification blind spot | `tests/test_run_record.py` | Constant run ids, dropped record fields and a hard-coded `success` in the evidence line all passed the suite. | Assert every field. | Each defect introduced on purpose now fails a test. |
| F31 | P2 | COMPLETED (R15) | Resource limit | `loader.py` `_UniqueKeyLoader` | R13 limited merge keys only. Aliases without them still repeated content: a 55 KB file used 489 MB and a 7 KB file wrote 141 MB. | Reject aliases and merge keys (approved: merge support is removed). | `tests/test_yaml_aliases.py`. |
| F32 | P2 | COMPLETED (R16) | Partial failure | `evidence.py` `write_artifacts` | The run file was published before the log was locked, so `SIGTERM` during a wait of up to 30 seconds left a successful run file with no line. A late `close()` error did the reverse. Nothing was synced. | Lock first, hold stop signals across both writes, sync both. | `tests/test_artifact_writes.py`. |
| F33 | P2 | COMPLETED (R17) | Verification blind spot | `scripts/demo/leak_scan.py`, `run_demo_capture.py` | With most detection removed from the scan that gates publishing, every test passed. | Test each pattern and check, and the capture's own refusals. | `tests/test_leak_scan.py`, `tests/test_demo_capture.py`. |
| F34 | P1 | COMPLETED (R18) | Audit record | `runner.py`, `evidence.py` | Workflows that differ in everything but their ids produced the same record, the evidence line had no time, and an edited run file could not be told from the original. | Record the SHA-256 of the input and of the run file, and the completion time. | `tests/test_run_record.py`. |
| F35 | P1 | COMPLETED (R19) | Silent data corruption | `loader.py` `_normalize_steps`, `load_workflow` | YAML typing rewrote ids and names with exit 0: `on` became `true`, `NO` became `false`, `012` became `10`, and `null` was replaced by a default. | Require non-empty strings. | `tests/test_input_validation.py`. |
| F36 | P3 | COMPLETED (R20) | Left by R16 | `evidence.py` `_stop_signals_held`, `README.md` | `SIGQUIT` was not held, the lifecycle diagram still showed publishing before locking, and the sync wording overstated macOS. | Hold `SIGQUIT`; correct the diagram and wording. | `tests/test_artifact_writes.py`; README read against the code. |
| F37 | P2 | COMPLETED (R21) | Lost evidence | `evidence.py` `_open_log`, `_append_line` | A run could exit 0 with its line lost: glued onto a torn line in a write-only log, or written to a log that was rotated during the wait for the lock. | Open the log for reading too, check how it ends through the same file, and open it again if the path names another file once locked. | `tests/test_artifact_writes.py`. |

## 4. Selected Single-Run Remediation Batch

Run 1:

1. **R1:** Make the documented setup path work (F01, F02, F13). COMPLETED: `tests/test_setup.py` (red then green), plus quickstart, `make test`, and `make run` on a clean copy.
2. **R2:** Validate input at the boundary and fail with actionable errors (F03, F04). COMPLETED: `tests/test_input_validation.py` (15 red, then green). Contract tightening: duplicate step ids are now rejected.
3. **R3:** Make run records truthful and complete (F05, F06). COMPLETED: `tests/test_run_record.py` (2 red, then green). Additive fields only.
4. **R4:** Stop silent no-ops and tie exit code to success (F07, F08). COMPLETED: `tests/test_no_silent_success.py` (6 red, then green).

Run 2 (only two findings met the P0/P1 bar; P2 and P3 items stay queued):

5. **R5:** Reject duplicate keys (F18). COMPLETED: `tests/test_duplicate_keys.py` (5 red, then green).
6. **R6:** Keep the evidence log readable and artifact writes all-or-nothing (F10). COMPLETED: `tests/test_artifact_writes.py` (3 red, then green; lock test confirmed by mutation).

Run 3 (no P0 or P1 finding was left to fix apart from the open decision OD1, so these are P2 items from the backlog and are not raised to meet a count):

7. **R7:** Limit each id and name to 1,000 characters of JSON, checked piece by piece (F19, F21). COMPLETED: `tests/test_input_limits.py` (5 red, then green; a sixth test guards duplicate detection).
8. **R8:** Read the workflow file as UTF-8 (F15). COMPLETED: `tests/test_input_limits.py` (2 red, then green).

Run 4 (no P0 or P1 finding was found apart from the open decision OD1; one change closes two P2 items):

9. **R9:** Require PyYAML 6.0.5 or newer (F23, F24). COMPLETED: see section 10.

Demo and README rerun after PR #5:

10. **R10:** Put the previous demo media back when a capture does not finish (F26). COMPLETED: `tests/test_demo_capture.py` (2 red, then green; a third test guards replacement on success).

Run 5 (four findings from a separate audit of `51915c6`):

11. **R11:** Change nothing under `docs/demo/` until a new recording passes the scan (F27).
12. **R12:** Keep the exit code when output cannot be printed (F28).
13. **R13:** Limit merge keys to 100,000 entries and shorten warnings (F29).
14. **R14:** Assert every field of the run record and evidence line (F30).

Run 6 (three findings from a second separate audit, of `793f435`):

15. **R15:** Reject YAML aliases and merge keys (F31, which also closes F25).
16. **R16:** Publish the run file and its line together (F32).
17. **R17:** Test the leak scan and the capture gates (F33).

Run 7 (from a third separate audit, of `bd7a647`):

18. **R18:** Tie each record to its input and run file (F34).
19. **R19:** Require ids and names to be non-empty strings (F35, which also closes F20).
20. **R20:** Hold `SIGQUIT` and correct the diagram and sync wording (F36).

Run 8 (from a fourth separate audit, of `f578aa5`):

21. **R21:** Do not report success for an evidence line that is unreadable or in another file (F37).

## 5. Deferred Backlog and Open Product Questions

Backlog, in order: F12, F14, F22, F16, F17.

Open decisions (not mutated, because intent cannot be verified from the repo):

- **OD1: What does a step execute?** Decided in Run 9: a program with its arguments, without a shell. The question was: Shell command, Python callable, or agent/tool call. This blocks real failure detection, validators, retries, and escalation, and it sets the security model (command and path safety, timeouts, cleanup).
- **OD2: Retry, fallback, and escalation schema.** Per-step or per-workflow; backoff and timeout defaults; what "escalate" emits and who receives it.
- **OD3: Should unknown step keys become errors?** Decided in Run 9: yes. Before that, R4 warns only, to avoid breaking existing workflow files.
- **OD4: Is 1,000 characters the right limit for an id or name?** R7 chose it; nothing in the repo states a limit. It is `MAX_JSON_LENGTH` in `loader.py`. Since R19 only strings are accepted, so raising it no longer risks the F21 crash.
- **OD5: Should the loader do its own YAML merge?** Closed by R15: merge keys are rejected.

## 6. Independent Review Follow-up

A separate review agent audited the first version of the diff. It was not ready, and these were fixed in one repair pass (red tests first):

- Tracebacks were still reachable: PyYAML leaks `KeyError`, `IndexError`, `AttributeError`, and `RecursionError` (`!!bool abc`, deep nesting), and huge integers crashed at serialization.
- `.nan` and `.inf` ids wrote invalid JSON into the evidence log.
- The first R2 type check rejected files that used to run (list names, date step names, dict ids). The rule is now "must be storable as strict JSON".
- Workflow text could add forged lines to stderr. Messages are now escaped.
- No test would have caught `success` being hard-coded again. One was added and confirmed by mutation.

### Behavior changes to accept or reject

- Duplicate step ids, including a collision with an auto-generated `step-N`, are now rejected.
- `NaN` and infinite ids or names are now rejected.
- `id: null` or `name: null` now means "use the default" instead of writing `null`. (Superseded by R19: both are now rejected.)
- New additive fields: `simulated` (run record and evidence) and `detail` (each event).

## 7. Final Health vs Baseline

| Check | Baseline | Final |
| --- | --- | --- |
| Tests, Python 3.12 | 1 passed | 39 passed |
| Tests, Python 3.10 and 3.11 | not run | 39 passed on each |
| ruff (isolated defaults) | 15 errors | 13 errors (none block; see F14) |
| mypy | 3 errors | 3 errors (same three, F14) |
| `make test`, `make run` on a clean copy | fail | pass |
| README quickstart on a clean copy | fail | pass |
| Seeded random-input run, 20,000 files | not run | 0 crashes (19,920 rejected with exit 2, 80 ran) |

Not verified: the Makefile has not been run on Linux (CI runs on `ubuntu-latest`, and `tests/test_setup.py` only dry-runs it there). A local `make test` may print pytest cleanup warnings about a stale system temp directory; they disappear with a fresh `--basetemp`.

## 8. Run 2: Review Follow-up and Final Health

A separate review agent rejected the first version of the R5 and R6 diff. Fixed in one repair pass, red tests first:

- A second `<<` merge key still dropped data.
- A short evidence write left a complete record with no run file. The log is now truncated back under the lock.
- A held lock hung the CLI forever. It now times out after 30 seconds with exit 2.
- R6 had broken write-only and named-pipe evidence files, and filesystems without `flock`. All three record again.
- No test covered the temp-file rename. One was added and confirmed by mutation.

The unlocked newline guard was also measured on Linux before the lock was added: 800 to 1,000 blank lines per 1,200 concurrent appends. With the lock: none.

The repair pass was verified by tests, mutation checks and the random-input run. It was not reviewed a second time.

### Behavior changes to accept or reject

- A repeated key, including a repeated `<<`, is now rejected. `<<: [*a, *b]` still merges several mappings.
- A failed or interrupted write now removes its own run file.
- A run waits up to 30 seconds for the evidence lock, then exits 2.

### Health

| Check | Run 2 baseline | Final |
| --- | --- | --- |
| Tests, Python 3.10, 3.11, 3.12 (macOS) | 39 passed | 59 passed |
| Tests, Python 3.11 (Linux container) | not run | 59 passed |
| ruff (isolated defaults) | 13 errors | 13 errors |
| mypy (darwin, linux, win32) | 3 errors | 3 errors |
| `make test`, `make run` on Linux | not run | pass |
| Seeded random-input run, 20,000 files | not re-run | 0 crashes |

### Residual risk

- Windows has no locking or rollback here, and was only type-checked, never run.
- `SIGTERM` or `SIGKILL` between the rename and the append can still leave a run file with no evidence line.
- Deeply nested YAML mappings are now rejected at about 330 levels instead of about 490.

## 9. Run 3: Review Follow-up and Final Health

A separate review agent found one regression in the first version of R7: two ids that are written identically to the artifacts (a surrogate pair and the character it spells) were no longer treated as duplicates, so two steps merged in the record. Fixed, red test first. The repair was verified by the full test matrix and the random-input run; it was not reviewed a second time.

### Behavior changes to accept or reject

- An id or name longer than 1,000 characters of JSON, quotes included, is now rejected with exit 2. This also caps nesting at 500 levels.
- The workflow file is read as UTF-8 on every system. A file in another encoding, which used to load under a matching locale, is now rejected.

### Health

| Check | Run 3 baseline | Final |
| --- | --- | --- |
| Tests, Python 3.12 (macOS) | 59 passed | 67 passed |
| Tests, Python 3.10, 3.11, 3.13 (macOS) | not run | 67 passed on each |
| Tests, Python 3.12 with PyYAML 6.0.3 | not run | 67 passed |
| Tests, Python 3.11 (Linux container), and `make run` | not run | 67 passed, pass |
| ruff (isolated defaults, `src` and `tests`) | 13 errors | 13 errors |
| mypy without `types-PyYAML` (darwin, linux, win32 at final) | 2 errors | 2 errors |
| Seeded random-input run, 20,000 files | not re-run | 0 crashes (19,544 rejected with exit 2, 456 ran) |

### Residual risk

- Step count and file size are not limited.
- F23 applies to installs that already have PyYAML 6.0.3.
- A JSON file that starts with a byte order mark is rejected, as before.
- The media under `docs/demo/` was regenerated after these fixes and shows the current behavior.

## 10. Run 4: Dependency Floor and Final Health

The floor moved from 6.0.1 to 6.0.5 in both places in `pyproject.toml`. `tests/test_yaml_merge.py` holds the three tests. The loader did not change.

Red on `ae419e0`, by installed PyYAML:

| Test | 6.0.3 | 6.0.4 | 6.0.5 |
| --- | --- | --- | --- |
| Required floor excludes the affected releases | fail | fail | fail |
| Earlier mapping in a merge list wins | pass | fail | pass |
| Nested merge keys load quickly | fail (10 second timeout) | pass | pass |

The last two tests check the installed release, so on a current install only the floor test fails without the fix. No separate review agent was run for this change.

### Behavior changes to accept or reject

- Installing now requires PyYAML 6.0.5, released 2026-12-15, eight days before this run. A fresh install already resolved to it. An older install is upgraded.
- An environment moving up from 6.0.3 changes its result in the F25 case: 6.0.3 took the value from `a`, 6.0.5 takes it from `b`.

### Health

| Check | Run 4 baseline | Final |
| --- | --- | --- |
| Tests, Python 3.12 (macOS) | 67 passed | 70 passed |
| Tests, Python 3.10, 3.11, 3.13 (macOS) | not run | 70 passed on each |
| Tests, Python 3.11 (Linux container) | not run | 70 passed |
| `make test`, `make run`, `shaw` entry point on a clean copy (macOS) | not run | pass |
| ruff (isolated defaults, `src` and `tests`) | 13 errors | 13 errors |
| mypy without `types-PyYAML` | 2 errors | 2 errors |

### Residual risk

- F25 remains, and merge results still depend on the installed PyYAML release.
- Running from source with an older PyYAML, without installing the package, is not guarded at run time.
- The verification screenshot, hero GIF and video under `docs/demo/` were regenerated to show the current test count. The other media did not change.

## 11. Run 5: Audit Follow-up and Final Health

An independent review of the first version found defects in R11 to R13, fixed before merge with a failing test first:

- With stderr closed before start, a warning went to stdout and a run could go unrecorded.
- `--help`, usage errors and logged warnings still exited 120, and Python 3.10 raised on help output.
- Empty merge sources cost nothing against the limit, and self-referencing merges were newly rejected.
- The capture scan skipped all of `docs/demo/`, including files that are not replaced, and an empty recording would have removed the media.

The merge loader gave the same result as `yaml.SafeLoader` on 20,000 generated merge documents.

### Behavior changes to accept or reject

- A file whose merge keys pull in more than 100,000 entries is now rejected.
- Warnings are cut to 20 lines, 20 keys each and 50 characters a key.

### Health

| Check | Run 5 baseline | Final |
| --- | --- | --- |
| Tests, Python 3.12 (macOS) | 73 passed | 114 passed |
| Tests, Python 3.10 and 3.13 (macOS), 3.11 (Linux container) | not rerun | 114 passed on each |
| ruff (isolated, `src`, `tests`, `scripts`, `--target-version py310`) | 11 errors | 11 errors |

With ruff's default target the count rises by 3, all asking for `datetime.UTC`, which Python 3.10 lacks.

### Residual risk

- Merge time and memory are bounded. The number of steps and the file size are still not.
- A capture that is terminated leaves `docs/demo.partial/`, which git ignores and the next capture removes.
- Terminating a capture while it replaces the files can leave a mix of old and new ones. None is missing.
- Two captures run at once share one recording folder.

## 12. Run 6: Second Audit Follow-up

A separate review of the first version of R15 to R17 found these, fixed before merge with a failing check first:

- The new scan tests ran git with the caller's environment. With `GIT_DIR` set, as inside a git hook, they committed into the real repository.
- Stop signals were held while writing to a pipe log, so a stalled reader left only `SIGKILL`.
- Runs that used to succeed failed: a `runs/` folder that cannot be listed, a umask making new files read-only, and a filesystem without `fsync`.
- The output folder itself was not synced.
- Nine ways of breaking the scan still passed the suite, including OCR findings and video tags.
- Two signal tests failed where the parent ignored the signal.

### Behavior changes to accept or reject

- A workflow that uses a YAML alias (`*name`) or merge key (`<<`) is now rejected. Anchors alone are still allowed.
- `SIGINT`, `SIGTERM` and `SIGHUP` take effect after both files are written, except when the log is a pipe or device.
- A failed first run can leave an empty `evidence.jsonl`, because the log is opened and locked first.

### Health

| Check | Run 6 baseline | Final |
| --- | --- | --- |
| Tests, Python 3.12 (macOS) | 114 passed | 188 passed |
| Tests, Python 3.10 and 3.13 (macOS), 3.11 (Linux container) | not rerun | 188 passed on each |
| ruff (isolated, `src`, `tests`, `scripts`, `--target-version py310`) | 11 errors | 11 errors |
| mypy (`src`, no configuration) | 2 errors | 2 errors |

### Residual risk

- The number of steps and the file size are still not limited, and a deeply nested id is written at hundreds of times its input size.
- A forced kill or power failure between the two writes can still leave a run file with no line, and nothing detects it.
- Where the log cannot be locked, a failed append is not cut back, so a line can remain without its run file.
- The leak scan reports a diff line that adds a pytest decorator as an email address, so a recording made with such a change uncommitted is refused.
- Open from the same audit: the record cannot be tied to the input that produced it (F22 is part of this), and no step is executed (OD1).
- Open from the earlier audit: the 1,000-character cap is measured before escaping, and empty or non-string ids are accepted (OD4, F20).

## 13. Run 7: Third Audit Follow-up

A separate review of the first version of R18 to R20 found no crash, hash or signal defect. It found wrong or stale wording, a hint that told the reader to quote a blank value, and two promises no test held (the limit counts non-ASCII characters once, and spaces are kept). All were fixed.

The new `SIGQUIT` tests first ran the default action, which made macOS file a crash report and show a dialog. The test child now exits from a handler.

### Behavior changes to accept or reject

- An id or name that is not a non-empty string is now rejected. This includes numbers, `yes`/`no`/`on`/`off`, dates, lists and objects, such as `id: 7`.
- A blank or `null` id or name is rejected instead of replaced by a default. Leave the key out to get the default.
- The run record gains `input_sha256`. The evidence line gains `completed_at`, `input_sha256` and `run_file_sha256`.
- `SIGQUIT` waits for both files, like the other stop signals.

### Residual risk

- Nothing compares the recorded hashes, and they are not a signature.
- Step names are checked but not recorded (F22), and no step is executed (OD1).
- The 1,000-character limit is measured before non-ASCII characters are escaped.
- The number of steps and the file size are not limited. A file of very small steps is written at about 40 times its size.
- A forced kill or power failure between the two writes can still leave a run file with no line, and nothing detects it.
- Other findings of the same audit are not addressed: lost evidence lines in unusual conditions (since fixed by R21), the `!!value` duplicate-key bypass, gaps in the tests and the leak scan, and thin CI.

## 14. Run 8: Fourth Audit Follow-up

One finding was taken from this audit: a run could report success while its evidence line was unreadable or in a rotated log (F37).

### Behavior changes to accept or reject

- A write-only `evidence.jsonl` is now refused with exit 2 and nothing is recorded. R6 had kept it working, but `shaw` cannot see whether such a log ends in a half-written line.
- A log rotated during the wait for the lock is opened again. Before, the line went to the old file or the run failed. If the log keeps being replaced, the run stops with an error after the lock timeout.

- For the same reason, on macOS a log linked to `/dev/stdout` is refused when the output is redirected with `>` or `>>`.

A separate review of the first version found no lost line. It found a 30-second retry on macOS for a log linked to redirected output, a narrow race that ended in a false error, and no test for a pipe without a reader. All were fixed.

### Residual risk

- If the log is moved after the check and before the line is written, the line stays with the moved file and the run still exits 0.
- The demo media were not recorded again, so the test count in them is the earlier one.

## 15. Run 9: Real Commands

`shaw run` now runs commands ([plan](docs/plans/2026-12-26-command-execution.md), all tasks). This closes the open finding F09 in part: steps, time limits and retries exist, escalation does not. A recorded run is in [docs/real-run.md](docs/real-run.md).

### Behavior changes to accept or reject

- The simulation is removed. Every step needs `run`, so workflow files made for the simulator are rejected.
- Unsupported keys are errors. The warnings about them, and the limits on those warnings, are gone.
- Exit 2 now promises that nothing was run. Exit 3 is new: commands were run and the record is incomplete.
- The run file is kept if its evidence line cannot be written. Before, it was removed.
- Windows is refused.
- The first stop signal ends the command, records the run as `interrupted` and exits with 128 + the signal. It used to end `shaw` at once and leave the command running. The second signal ends everything at once, with exit 3, or 2 if nothing had been run. Signals within half a second of each other count as one.
- A log that is a pipe nobody reads now takes two signals to stop, not one.
- A stop that arrives after the last step has succeeded gives exit 0. It used to be nonzero.
- A whole run is limited to 3600 seconds unless `--max-seconds` says otherwise.
- An unexpected error exits 2 or 3, never 1.

### Residual risk

- `SIGKILL` to `shaw` leaves the running command running, with only the journal to show for it.
- The open review findings, all low, are in [HANDOFF_STATE.md](HANDOFF_STATE.md), section 4.
