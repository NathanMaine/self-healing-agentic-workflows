import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from shaw import cli, runner
from shaw.journal import Journal
from shaw.loader import load_workflow


def write_workflow(tmp_path, content):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(content, encoding="utf-8")
    return ["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")]


@pytest.mark.parametrize("content, message", [
    ("on_failure: page-oncall\nsteps: [{id: a, run: [echo]}]\n", "the workflow has an unsupported key 'on_failure'"),
    ("steps: [{id: deploy, run: [echo], retries: 0}]\n", "step 1 has an unsupported key 'retries'"),
    (f"? {'x' * 5000}\n: 1\nsteps: [{{id: a, run: [echo]}}]\n", f"unsupported key '{'x' * 50}...'\n"),
])
def test_unsupported_keys_are_rejected(tmp_path, capsys, content, message):
    assert cli.main(write_workflow(tmp_path, content)) == 2
    assert message in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_workflow_text_cannot_forge_extra_output_lines(tmp_path, capsys):
    args = write_workflow(tmp_path, '"x\\nshaw: error: forged": 1\nsteps: [{id: a, run: [echo]}]\n')

    assert cli.main(args) == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_a_successful_run_prints_nothing_to_stderr(tmp_path, capsys):
    args = write_workflow(tmp_path, "id: w\nname: W\nsteps: [{id: a, name: A, run: [echo]}]\n")

    assert cli.main(args) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ([("a", "failure"), ("a", "success")], True),
        ([("a", "failure"), ("a", "failure")], False),
        ([("a", "success"), ("b", "failure")], False),
        ([("a", "success"), ("b", "skipped")], False),
    ],
)
def test_success_follows_each_steps_final_outcome(outcomes, expected):
    events = [{"step_id": step_id, "status": status} for step_id, status in outcomes]

    assert runner.all_steps_succeeded(events) is expected


def test_run_success_is_derived_from_step_outcomes(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "all_steps_succeeded", lambda events: False)

    workflow = load_workflow(Path(write_workflow(tmp_path, "steps: [{id: a, run: [echo]}]\n")[2]))
    record = runner.execute_workflow(workflow, Journal.create(tmp_path / "out", "r1"), lambda: False, 60)

    assert (record["success"], record["outcome"]) == (False, "failed")


def test_unsuccessful_run_exits_nonzero_and_is_still_recorded(tmp_path, monkeypatch):
    args = write_workflow(tmp_path, "steps: [{id: a, run: [echo]}]\n")
    real_execute = cli.execute_workflow
    monkeypatch.setattr(cli, "execute_workflow", lambda *args: {**real_execute(*args), "success": False})

    assert cli.main(args) == 1
    assert (tmp_path / "out" / "evidence.jsonl").exists()
