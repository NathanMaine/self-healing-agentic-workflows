# A real run, recorded

This page shows `shaw` running real commands on a small job: wait for an orders file, build a report from it, publish
the report. Nothing is simulated. The orders are made up; the failures, retries, exit codes, hashes and times are what
happened during the recording. The files are in [examples/orders-report](../examples/orders-report), and you can
[run it yourself](#run-it-yourself) in under a minute.

![The whole recording](demo/gifs/01-hero-walkthrough.gif)

[Full-resolution video (MP4, about 1 minute)](demo/videos/01-hero-walkthrough.mp4)

## What it shows

| Claim | How you can tell | Where |
|-------|------------------|-------|
| Commands are really run | `published/report.txt` does not exist before the run and holds the right totals after it | [1](#1-a-failure-that-heals) |
| A failed step is tried again and can recover | `cp` fails with its own error until another process delivers the file, then succeeds | [1](#1-a-failure-that-heals) |
| Every attempt is on record | the journal has an entry before and after each one | [2](#2-the-record) |
| The record names its exact input | `shasum` gives the same hashes as the evidence line | [2](#2-the-record) |
| A lasting failure stops the run | exit `1`, `publish` is skipped, the good report is unchanged | [3](#3-a-failure-that-must-not-heal) |
| A stuck command is stopped, with what it started | the time limit ends it, and `pgrep` finds nothing left | [4](#4-a-command-that-never-ends) |
| A bad file runs nothing | the good first step of a file with a bad last step leaves no trace | [5](#5-nothing-runs-unless-everything-is-right) |

The recorder checks the claims against the files on disk and stops if one does not hold, so a caption cannot drift
away from what happened. The outcomes in sections 1, 3 and 4 are also tested on every change, in
[tests/test_example.py](../tests/test_example.py).

## 1. A failure that heals

The first step copies a file that is not there yet. It may be tried 8 times, 1 second apart. Another process delivers
the file about 2 seconds after the start.

![The first step fails twice and then succeeds](demo/gifs/02-self-healing-run.gif)

`collect` failed twice and succeeded on the third attempt. Then `build` and `publish` ran and the exit code was `0`.
The number of failures depends on timing, so you may see one more or one less.

![The attempts and the published report](demo/screenshots/02-self-healing-run.png)

## 2. The record

The journal is written while the run is under way. The times show the 1-second wait between attempts. It ends in
`run_finished`; a journal that does not belongs to a run whose record is incomplete.

![The journal of the run](demo/screenshots/03-journal.png)

Afterwards the run gets its own file and one line in `evidence.jsonl`. A separate tool gives the same two hashes.

![The evidence line and the two hashes](demo/screenshots/04-evidence.png)

## 3. A failure that must not heal

The next delivery has a word where an amount belongs. `build` fails, the run stops, and the report published earlier
stays in place.

![Damaged data stops the run](demo/gifs/03-stopped-run.gif)

![The skipped step and the unchanged report](demo/screenshots/05-stopped-run.png)

## 4. A command that never ends

This command would sleep for almost 9 hours, and starts a second one in the background. Both are gone after the time
limit of 1 second.

![The time limit stops the command and its helper](demo/gifs/04-time-limit.gif)

![The attempt is recorded as a timeout](demo/screenshots/06-time-limit.png)

## 5. Nothing runs unless everything is right

Five workflow files with a mistake, and one output folder that cannot be written. Each ends in exit `2`.

![Rejected files](demo/gifs/05-guardrails.gif)

![Rejected files, and the first step that was never run](demo/screenshots/07-guardrails.png)

## 6. Test suite

![The test suite and the files left by the recording](demo/screenshots/08-verification.png)

## Run it yourself

Follow [the example's README](../examples/orders-report/README.md). To make the recording again, see
[Reproduce the demo](../README.md#reproduce-the-demo).

## What this does not show

- The recording was made on macOS. Waiting time is cut from the playback, and local paths are shortened.
- It does not show `shaw` itself being stopped: see [Stopping a run](../README.md#stopping-a-run). That was added after the
  recording, so the test count in the last picture is an earlier one.
- It is one small job. It says nothing about large outputs, long runs or heavy load.
