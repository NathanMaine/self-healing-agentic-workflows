"""The example in examples/orders-report does what its README says, with nothing simulated."""
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPORT = "Acme          139.75\nGlobex         80.25\nTotal         220.00\n"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="commands run on POSIX only")


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "orders-report"
    shutil.copytree(ROOT / "examples" / "orders-report", folder)
    (folder / "inbox").mkdir()
    (folder / "published").mkdir()
    return folder


def shaw(folder, workflow):
    """Run a workflow. Returns the exit code and the last attempt of every step, with its number."""
    known = set((folder / "out" / "runs").glob("*.json"))
    result = subprocess.run([sys.executable, "-B", "-m", "shaw", "run", "--workflow", workflow], cwd=folder,
                            env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, timeout=60, check=False)
    [run_file] = set((folder / "out" / "runs").glob("*.json")) - known
    events = json.loads(run_file.read_text(encoding="utf-8"))["events"]
    return result.returncode, {event["step_id"]: event for event in events}


def test_the_report_is_published_once_the_late_orders_arrive(folder):
    delivery = threading.Timer(1.5, shutil.copy, (folder / "orders.csv", folder / "inbox" / "orders.csv"))
    delivery.start()
    try:
        code, last = shaw(folder, "workflow.yaml")
    finally:
        delivery.join()

    assert code == 0
    assert last["collect"]["attempt"] > 1
    assert (folder / "published" / "report.txt").read_text(encoding="utf-8") == REPORT


def test_damaged_orders_never_reach_the_published_report(folder):
    shutil.copy(folder / "orders-damaged.csv", folder / "inbox" / "orders.csv")
    (folder / "published" / "report.txt").write_text("yesterday\n", encoding="utf-8")

    code, last = shaw(folder, "workflow.yaml")

    assert code == 1
    assert "order 1002: 'eighty' is not an amount" in last["build"]["stderr_tail"]
    assert last["publish"]["status"] == "skipped"
    assert (folder / "published" / "report.txt").read_text(encoding="utf-8") == "yesterday\n"


def test_a_command_that_never_ends_is_stopped(folder):
    code, last = shaw(folder, "too-slow.yaml")

    assert (code, last["wait-forever"]["reason"]) == (1, "timeout")
    assert not (folder / "never-reached.txt").exists()


def test_the_run_summary_can_be_printed(folder):
    shutil.copy(folder / "orders.csv", folder / "inbox" / "orders.csv")
    shaw(folder, "workflow.yaml")

    result = subprocess.run([sys.executable, "show_run.py"], cwd=folder, capture_output=True, text=True, check=True)

    assert "succeeded, simulated: false" in result.stdout
