# Example: a report that has to wait for its data

A real workflow that you can run in a few seconds. `shaw` starts every command below; nothing is simulated.
The orders are made up.

| Step | What it does | What can go wrong |
|------|--------------|-------------------|
| `collect` | copies `inbox/orders.csv` | the file has not been delivered yet, so `cp` fails: tried up to 8 times, 1 second apart |
| `build` | runs `make_report.py` on it | the data is damaged: the run stops and `publish` is skipped |
| `publish` | copies the report to `published/` | |

Commands run in the folder you start `shaw` in, so work in a copy of this one. Install the package first
(see the [quickstart](../../README.md#quickstart)), then from the repository root:

```bash
cp -R examples/orders-report /tmp/orders-report && cd /tmp/orders-report
mkdir inbox published
```

**1. A failure that heals.** The orders arrive about 2 seconds after the run starts:

```bash
(sleep 2; cp orders.csv inbox/orders.csv) &
shaw run --workflow workflow.yaml ; echo "exit $?"
python3 show_run.py
cat published/report.txt
```

`collect` fails until the file is there, then succeeds, and the exit code is `0`.

**2. A failure that does not.** The damaged file stops the run before it can replace the published report:

```bash
cp orders-damaged.csv inbox/orders.csv
shaw run --workflow workflow.yaml ; echo "exit $?"
python3 show_run.py
cat published/report.txt
```

The exit code is `1`, `publish` is skipped, and the report from the first run is unchanged.

**3. A command that never ends.** The time limit stops it, along with the helper it left in the background:

```bash
shaw run --workflow too-slow.yaml ; echo "exit $?"
pgrep -f "sleep 31536" || echo "nothing left running"
```

A recording of all three is in [docs/real-run.md](../../docs/real-run.md).
