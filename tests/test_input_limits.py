import json
import os
import subprocess
import sys
import tracemalloc
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw.cli import main


def run_cli(tmp_path, content, suffix=".yaml"):
    workflow = tmp_path / f"workflow{suffix}"
    workflow.write_text(content, encoding="utf-8")
    out_dir = tmp_path / "out"
    return main(["run", "--workflow", str(workflow), "--out", str(out_dir)]), out_dir


def assert_rejected(code, out_dir, err, expected):
    assert code == 2
    assert err.startswith("shaw: error: ")
    assert expected in err
    assert err.count("\n") == 1
    assert not out_dir.exists()


def nested(depth):
    return "[" * depth + "]" * depth


@pytest.mark.parametrize(
    ("template", "where"),
    [
        ('{{"id": {}, "steps": [{{"id": "a"}}]}}', "workflow 'id'"),
        ('{{"name": {}, "steps": [{{"id": "a"}}]}}', "workflow 'name'"),
        ('{{"steps": [{{"id": {}}}]}}', "step 1 'id'"),
    ],
)
def test_ids_and_names_are_limited_to_1000_json_characters(tmp_path, capsys, template, where):
    # The two quotes count, so 998 characters is the longest plain string.
    at_limit = tmp_path / "at-limit"
    at_limit.mkdir()
    code, _ = run_cli(at_limit, template.format(json.dumps("x" * 998)), ".json")
    assert code == 0
    capsys.readouterr()

    code, out_dir = run_cli(tmp_path, template.format(json.dumps("x" * 999)), ".json")

    assert_rejected(code, out_dir, capsys.readouterr().err, f"{where} is longer than 1000 characters")


def test_deepest_id_within_the_limit_is_recorded_and_deeper_ones_are_rejected(tmp_path, capsys):
    at_limit = tmp_path / "at-limit"
    at_limit.mkdir()
    code, out_dir = run_cli(at_limit, f'{{"steps": [{{"id": {nested(500)}}}]}}', ".json")
    assert code == 0
    assert list((out_dir / "runs").glob("*.json"))
    capsys.readouterr()

    code, out_dir = run_cli(tmp_path, f'{{"steps": [{{"id": {nested(501)}}}]}}', ".json")
    assert_rejected(code, out_dir, capsys.readouterr().err, "step 1 'id' is longer than 1000 characters")

    # On Python 3.12 this depth used to end in a traceback, exit 1 and no record. Older versions
    # already refuse it while parsing, so only the outcome is checked, not the wording.
    code, out_dir = run_cli(tmp_path, f'{{"steps": [{{"id": {nested(990)}}}]}}', ".json")
    assert_rejected(code, out_dir, capsys.readouterr().err, "workflow.json: ")


def test_ids_that_are_identical_in_the_record_are_duplicates(tmp_path, capsys):
    # A surrogate pair and the character it spells are written to the artifacts the same way.
    content = 'steps:\n  - id: "\\uD83D\\uDE00"\n  - id: "\\U0001F600"\n'

    code, out_dir = run_cli(tmp_path, content)

    assert_rejected(code, out_dir, capsys.readouterr().err, "duplicate step id")


def test_alias_expansion_is_rejected_before_it_is_built(tmp_path, capsys):
    levels = ["a0: &a0 [x,x,x,x,x,x,x,x,x,x]"]
    levels += [f"a{i}: &a{i} [{','.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 6)]
    content = "\n".join([*levels, "name: *a5", "steps: [{id: a}]"]) + "\n"

    tracemalloc.start()
    try:
        code, out_dir = run_cli(tmp_path, content)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert_rejected(code, out_dir, capsys.readouterr().err, "workflow 'name' is longer than 1000 characters")
    assert peak < 3_000_000


@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_workflow_is_read_as_utf8_whatever_the_locale(tmp_path, suffix):
    workflow = tmp_path / f"workflow{suffix}"
    workflow.write_bytes('{"name": "Zo\u00eb caf\u00e9", "steps": [{"id": "d\u00e9ploiement"}]}'.encode())
    script = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shaw.cli import main\n"
        "raise SystemExit(main(['run', '--workflow', sys.argv[2], '--out', sys.argv[3]]))\n"
    )
    # A non-UTF-8 locale, with Python's own switch to UTF-8 turned off.
    env = {**os.environ, "LC_ALL": "C", "PYTHONCOERCECLOCALE": "0"}
    command = [sys.executable, "-B", "-X", "utf8=0", "-c", script, str(SRC_ROOT), str(workflow), str(tmp_path / "out")]

    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30, check=False)

    assert result.returncode == 0, result.stderr
    [run_file] = (tmp_path / "out" / "runs").glob("*.json")
    record = json.loads(run_file.read_text(encoding="utf-8"))
    assert record["workflow_name"] == "Zo\u00eb caf\u00e9"
    assert record["events"][0]["step_id"] == "d\u00e9ploiement"


def test_measuring_stops_at_the_limit(tmp_path, capsys):
    # A date cannot be stored as JSON. It comes after the limit, so it must never be reached.
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(f"name: [{'x' * 2000}, 2026-01-01]\nsteps: [{{id: a}}]\n", encoding="utf-8")

    assert main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")]) == 2

    assert "'name' is longer than 1000 characters" in capsys.readouterr().err
