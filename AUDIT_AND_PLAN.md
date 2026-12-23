# Audit and Remediation Plan

Audit date: 2026-12-23. Baseline commit: `5c950d4` on `main`.

## 1. Platform Intent and Definition of Good and Successful Completion

**Intent (from repo docs).** `shaw` is a research prototype (`DISCLAIMER.md`) that explores agent workflows which detect failures, attempt recovery, and escalate when automation should stop (`README.md:3-4`, `SPEC.md:3`). `PLAN.md` orders the work as: (1) schema and executor, (2) validators and retries, (3) escalation rules, (4) examples. The constitution in `memory/constitution.md` is "Reliability, observability, and safe failure over cleverness."

**What exists today.** A CLI that loads a workflow file, *simulates* one failure and one retry (`README.md:14`), and writes a run record plus an append-only evidence line. No step action is ever executed.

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

## 3. Prioritized Findings

Line numbers refer to baseline commit `5c950d4`.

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
| F09 | P1 | OPEN DECISION (OD1) | Product gap | `runner.py:15-31` | No step execution, failure detection, retry policy, fallback, or escalation (`SPEC.md:3`, `PLAN.md` phases 2 and 3). | Needs a step action contract first. | Not mutated in this run. |
| F10 | P2 | DEFERRED | Durability | `evidence.py:12-22` | Run file write is not atomic; a failed evidence append leaves an orphan run file; a truncated evidence line would corrupt the next one. | Temp file plus rename; newline guard. | Fault-injection test. |
| F11 | P2 | COMPLETED (R2-R4) | Verification blind spot | `tests/test_shaw_cli.py:11-20` | The only test asserts file existence; no content or failure-path coverage. | Content and failure tests with each fix. | New tests. |
| F12 | P2 | DEFERRED | CI coverage | `.github/workflows/ci.yml:19-20`, `tests/test_shaw_cli.py:6` | No lint or type gate; tests import via `sys.path`, so the installed `shaw` entrypoint is never exercised. | Add CI steps and an entrypoint smoke test. | CI run. |
| F13 | P2 | COMPLETED (R1) | Repo hygiene | repo root | No `.gitignore`, so the quickstart leaves `.venv/`, `out/`, and `*.egg-info` untracked. | Add a minimal `.gitignore`. | `git status` after quickstart. |
| F14 | P3 | DEFERRED | Lint and type debt | `runner.py:8`, `loader.py:5-10` | `any` used as a type, deprecated `typing` aliases (the unused local at `runner.py:17` was removed by R3). | Modernize annotations. | ruff and mypy clean. |
| F15 | P3 | DEFERRED | Portability | `loader.py:14`, `evidence.py:13` | File I/O without explicit encoding depends on the host locale. | `encoding="utf-8"`. | Non-ASCII round-trip test. |
| F16 | P3 | DEFERRED | Docs drift | `.specify/memory/constitution.md` | Unfilled Spec Kit template sits beside the real `memory/constitution.md`. | Fill or point to the real one. | Review. |
| F17 | P3 | DEFERRED | Dead code | `cli.py:34-35`, `loader.py:7-17` | Unreachable help fallback; JSON-only fallback for a hard dependency. | Remove. | Tests. |

## 4. Selected Single-Run Remediation Batch

1. **R1:** Make the documented setup path work (F01, F02, F13). COMPLETED: `tests/test_setup.py` (red then green), plus quickstart, `make test`, and `make run` on a clean copy.
2. **R2:** Validate input at the boundary and fail with actionable errors (F03, F04). COMPLETED: `tests/test_input_validation.py` (15 red, then green). Contract tightening: duplicate step ids are now rejected.
3. **R3:** Make run records truthful and complete (F05, F06). COMPLETED: `tests/test_run_record.py` (2 red, then green). Additive fields only.
4. **R4:** Stop silent no-ops and tie exit code to success (F07, F08). COMPLETED: `tests/test_no_silent_success.py` (6 red, then green).

## 5. Deferred Backlog and Open Product Questions

Backlog, in order: F10, F12, F14, F15, F16, F17.

Open decisions (not mutated, because intent cannot be verified from the repo):

- **OD1: What does a step execute?** Shell command, Python callable, or agent/tool call. This blocks real failure detection, validators, retries, and escalation, and it sets the security model (command and path safety, timeouts, cleanup).
- **OD2: Retry, fallback, and escalation schema.** Per-step or per-workflow; backoff and timeout defaults; what "escalate" emits and who receives it.
- **OD3: Should unknown step keys become errors?** R4 warns only, to avoid breaking existing workflow files.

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
- `id: null` or `name: null` now means "use the default" instead of writing `null`.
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

Not verified: the Makefile has not been run on Linux (CI runs on `ubuntu-latest`, and `tests/test_setup.py` only dry-runs it there). The changes live on branch `fix/audit-remediation`; nothing has been pushed. A local `make test` may print pytest cleanup warnings about a stale system temp directory; they disappear with a fresh `--basetemp`.
