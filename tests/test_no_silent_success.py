import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from shaw import cli, runner


def write_workflow(tmp_path, content):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(content, encoding="utf-8")
    return ["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")]


def test_ignored_config_keys_are_reported(tmp_path, capsys):
    args = write_workflow(
        tmp_path,
        "on_failure: page-oncall\nsteps: [{id: deploy, name: Deploy, command: 'false', retries: 0}]\n",
    )

    assert cli.main(args) == 0

    err = capsys.readouterr().err
    assert "shaw: warning: workflow: ignoring unsupported keys: on_failure\n" in err
    assert "shaw: warning: step 'deploy': ignoring unsupported keys: command, retries\n" in err


def test_workflow_text_cannot_forge_extra_output_lines(tmp_path, capsys):
    args = write_workflow(tmp_path, '"x\\nshaw: error: forged": 1\nsteps: [{id: a}]\n')

    assert cli.main(args) == 0
    assert capsys.readouterr().err.count("\n") == 1


def test_supported_keys_produce_no_warning(tmp_path, capsys):
    args = write_workflow(tmp_path, "id: w\nname: W\nsteps: [{id: a, name: A}]\n")

    assert cli.main(args) == 0
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ([("a", "failure"), ("a", "success")], True),
        ([("a", "failure"), ("a", "failure")], False),
        ([("a", "success"), ("b", "failure")], False),
        ([(True, "failure"), (1, "success")], False),
    ],
)
def test_success_follows_each_steps_final_outcome(outcomes, expected):
    events = [{"step_id": step_id, "status": status} for step_id, status in outcomes]

    assert runner.all_steps_succeeded(events) is expected


def test_run_success_is_derived_from_step_outcomes(monkeypatch):
    monkeypatch.setattr(runner, "all_steps_succeeded", lambda events: False)

    assert runner.execute_workflow({"steps": [{"id": "a"}]})["success"] is False


def test_unsuccessful_run_exits_nonzero_and_is_still_recorded(tmp_path, monkeypatch):
    args = write_workflow(tmp_path, "steps: [{id: a}]\n")
    real_execute = cli.execute_workflow
    monkeypatch.setattr(cli, "execute_workflow", lambda wf: {**real_execute(wf), "success": False})

    assert cli.main(args) == 1
    assert (tmp_path / "out" / "evidence.jsonl").exists()
