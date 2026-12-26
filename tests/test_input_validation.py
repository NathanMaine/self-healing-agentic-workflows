import json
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
        ("steps: !!bool abc\n", "not valid YAML"),
        ("steps: !!int ''\n", "not valid YAML"),
        ("steps: !!timestamp abc\n", "not valid YAML"),
        ("steps: " + "[" * 5000, "not valid YAML"),
        ('steps: [{id: "a\\nb", run: [echo]}, {id: "a\\nb", run: [echo]}]\n', "duplicate step id 'a\\nb'"),
        ("steps: [{id: a, run: [echo]}, {id: a, run: [echo]}]\n", "duplicate step id 'a'"),
        ("steps: [{id: step-2, run: [echo]}, {name: unnamed, run: [echo]}]\n", "duplicate step id 'step-2'"),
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
    workflow.write_text("steps: [{id: a, run: [echo]}]\n", encoding="utf-8")
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("", encoding="utf-8")

    code = main(["run", "--workflow", str(workflow), "--out", str(blocker)])

    err = capsys.readouterr().err
    assert code == 2
    assert err.startswith("shaw: error: ")
    assert err.count("\n") == 1


# Each value with what YAML makes of it. None of them is the text that was written.
NOT_TEXT = [
    ("on", "a boolean"),
    ("NO", "a boolean"),
    ("012", "a number"),
    ("1:30", "a number"),
    ("1_000", "a number"),
    ("7", "a number"),
    (".nan", "a number"),
    (".inf", "a number"),
    (f"0x{'f' * 5000}", "a number"),
    ("2026-01-01", "a date"),
    ("2026-01-01 10:00:00", "a date"),
    ("!!binary aGk=", "binary data"),
    ("null", "null"),
    ("~", "null"),
    ("", "null"),
    ("[a, b]", "a list"),
    ("{x: 1}", "an object"),
]
FIELDS = [
    ("id: {}\nsteps: [{{id: a, run: [echo]}}]\n", "workflow 'id'"),
    ("name: {}\nsteps: [{{id: a, run: [echo]}}]\n", "workflow 'name'"),
    ("steps:\n  - id: {}\n", "step 1 'id'"),
    ("steps:\n  - id: a\n    name: {}\n", "step 1 'name'"),
]


def assert_one_error(tmp_path, capsys, content, expected, suffix=".yaml"):
    code, out_dir = run_cli(tmp_path, content, suffix)

    err = capsys.readouterr().err
    assert code == 2
    assert err.startswith("shaw: error: ")
    assert expected in err
    assert err.count("\n") == 1
    assert not out_dir.exists()


@pytest.mark.parametrize(("value", "kind"), NOT_TEXT, ids=[value[:12] or "blank" for value, _ in NOT_TEXT])
@pytest.mark.parametrize(("template", "where"), FIELDS, ids=[where for _, where in FIELDS])
def test_ids_and_names_must_be_text(tmp_path, capsys, template, where, value, kind):
    assert_one_error(tmp_path, capsys, template.format(value), f"{where} must be a string, not {kind}")


@pytest.mark.parametrize(("template", "where"), FIELDS, ids=[where for _, where in FIELDS])
def test_ids_and_names_must_not_be_empty(tmp_path, capsys, template, where):
    assert_one_error(tmp_path, capsys, template.format('""'), f"{where} must not be empty")


@pytest.mark.parametrize("value", ["7", "1.5", "true", "null", "[]", "{}"])
def test_json_ids_must_be_text_too(tmp_path, capsys, value):
    content = f'{{"steps": [{{"id": {value}}}]}}'

    assert_one_error(tmp_path, capsys, content, "step 1 'id' must be a string", ".json")


@pytest.mark.parametrize("value", ["on", "7", "2026-01-01"])
def test_the_error_says_to_quote_a_value_yaml_retyped(tmp_path, capsys, value):
    assert_one_error(tmp_path, capsys, f"steps: [{{id: {value}}}]\n", "(put it in quotes to use it as text)")


# Quoting a blank value would only trade one error for another, so the advice is different.
@pytest.mark.parametrize("value", ["", "null", "~"])
def test_the_error_for_a_blank_value_says_to_fill_it_in_or_remove_it(tmp_path, capsys, value):
    content = f"steps:\n  - id: a\n    name: {value}\n"

    assert_one_error(tmp_path, capsys, content, "not null (give it a value or remove the key)")


def test_spaces_in_an_id_or_name_are_kept(tmp_path):
    code, out_dir = run_cli(tmp_path, 'id: " w "\nname: " W "\nsteps: [{id: " a ", run: [echo]}]\n')

    assert code == 0
    [run_file] = (out_dir / "runs").glob("*.json")
    record = json.loads(run_file.read_text(encoding="utf-8"))
    assert (record["workflow_id"], record["workflow_name"], record["events"][0]["step_id"]) == (" w ", " W ", " a ")


def test_quoted_values_are_recorded_as_written(tmp_path):
    content = (
        'id: "0010"\nname: "NO"\n'
        'steps: [{id: "on", run: [echo]}, {id: "012", run: [echo]}, {id: "1:30", run: [echo]}, {id: "1_000", run: [echo]}, {id: "null", run: [echo]}]\n'
    )

    code, out_dir = run_cli(tmp_path, content)

    assert code == 0
    [run_file] = (out_dir / "runs").glob("*.json")
    record = json.loads(run_file.read_text(encoding="utf-8"))
    assert (record["workflow_id"], record["workflow_name"]) == ("0010", "NO")
    recorded = [event["step_id"] for event in record["events"] if event["status"] == "success"]
    assert recorded == ["on", "012", "1:30", "1_000", "null"]


def test_omitted_ids_and_names_get_defaults(tmp_path):
    code, out_dir = run_cli(tmp_path, "steps: [{id: a, run: [echo]}, {name: second, run: [echo]}]\n")

    assert code == 0
    [run_file] = (out_dir / "runs").glob("*.json")
    record = json.loads(run_file.read_text(encoding="utf-8"))
    assert [event["step_id"] for event in record["events"]] == ["a", "step-2"]
