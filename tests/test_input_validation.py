import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from shaw.cli import main


def run_cli(tmp_path, content, suffix=".yaml"):
    workflow = tmp_path / f"workflow{suffix}"
    workflow.write_text(content, encoding="utf-8")
    out_dir = tmp_path / "out"
    return main(["run", "--workflow", str(workflow), "--out", str(out_dir)]), out_dir


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("steps: abc\n", "'steps' must be a list"),
        ("steps: {a: 1}\n", "'steps' must be a list"),
        ("steps: [1, 2]\n", "step 1 must be an object"),
        ("steps: []\n", "requires at least one step"),
        ("- id: a\n", "must contain an object"),
        ("", "must contain an object"),
        ("id: 2026-01-01\nsteps: [{id: a}]\n", "workflow 'id' cannot be stored as JSON"),
        ("steps: [{id: 2026-01-01}]\n", "step 1 'id' cannot be stored as JSON"),
        ("id: .nan\nsteps: [{id: a}]\n", "workflow 'id' cannot be stored as JSON"),
        ("steps: [{id: .inf}]\n", "step 1 'id' cannot be stored as JSON"),
        (f"id: 0x{'f' * 5000}\nsteps: [{{id: a}}]\n", "workflow 'id' cannot be stored as JSON"),
        (f"name: 0x{'f' * 5000}\nsteps: [{{id: a}}]\n", "workflow 'name' cannot be stored as JSON"),
        ("steps: !!bool abc\n", "not valid YAML"),
        ("steps: !!int ''\n", "not valid YAML"),
        ("steps: !!timestamp abc\n", "not valid YAML"),
        ("steps: " + "[" * 5000, "not valid YAML"),
        ('steps: [{id: "a\\nb"}, {id: "a\\nb"}]\n', "duplicate step id 'a\\nb'"),
        ("steps: [{id: a}, {id: a}]\n", "duplicate step id 'a'"),
        ("steps: [{id: step-2}, {name: unnamed}]\n", "duplicate step id 'step-2'"),
        ("steps: [ {id: a\n", "not valid YAML"),
    ],
)
def test_invalid_workflow_is_rejected_without_artifacts(tmp_path, capsys, content, expected):
    code, out_dir = run_cli(tmp_path, content)

    err = capsys.readouterr().err
    assert code == 2
    assert err.startswith("shaw: error: ")
    assert expected in err
    assert err.count("\n") == 1
    assert not out_dir.exists()


@pytest.mark.parametrize("content", ['{"steps": [', '{"steps":' + "[" * 100_000])
def test_invalid_json_is_rejected(tmp_path, capsys, content):
    code, out_dir = run_cli(tmp_path, content, suffix=".json")

    assert code == 2
    assert capsys.readouterr().err.startswith("shaw: error: ")
    assert not out_dir.exists()


def test_missing_workflow_file_is_reported(tmp_path, capsys):
    code = main(["run", "--workflow", str(tmp_path / "nope.yaml"), "--out", str(tmp_path / "out")])

    err = capsys.readouterr().err
    assert code == 2
    assert "nope.yaml" in err
    assert err.count("\n") == 1


def test_unusable_output_path_is_reported(tmp_path, capsys):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("steps: [{id: a}]\n", encoding="utf-8")
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("", encoding="utf-8")

    code = main(["run", "--workflow", str(workflow), "--out", str(blocker)])

    err = capsys.readouterr().err
    assert code == 2
    assert err.startswith("shaw: error: ")
    assert err.count("\n") == 1


def test_previously_accepted_workflows_still_run(tmp_path):
    content = (
        "name: [a, b]\n"
        "steps: [{id: a, name: 2026-01-01}, {id: yes}, {id: 'True'}, {id: 1}, {id: '1'}, {id: {x: 1}}]\n"
    )

    code, _ = run_cli(tmp_path, content)

    assert code == 0


def test_numeric_and_omitted_ids_remain_accepted(tmp_path):
    code, out_dir = run_cli(tmp_path, "id: 7\nsteps: [{id: 1}, {name: second}, {id: null}]\n")

    assert code == 0
    assert list((out_dir / "runs").glob("*.json"))
