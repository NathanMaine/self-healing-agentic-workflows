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
        ('{{"id": {}, "steps": [{{"id": "a", "run": ["echo"]}}]}}', "workflow 'id'"),
        ('{{"name": {}, "steps": [{{"id": "a", "run": ["echo"]}}]}}', "workflow 'name'"),
        ('{{"steps": [{{"id": {}, "run": ["echo"]}}]}}', "step 1 'id'"),
        ('{{"steps": [{{"id": "a", "name": {}, "run": ["echo"]}}]}}', "step 1 'name'"),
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


def test_the_limit_counts_a_non_ascii_character_once(tmp_path):
    # Written to the run file this is 11,978 characters. The limit is on the text before that escaping.
    code, _ = run_cli(tmp_path, f'{{"steps": [{{"id": "{chr(0x1F600) * 998}", "run": ["echo"]}}]}}', ".json")

    assert code == 0


# 501 levels is past the old size limit. At 990 Python 3.12 used to end in a traceback, exit 1 and no record.
@pytest.mark.parametrize("depth", [1, 501, 990])
def test_nested_ids_are_rejected_without_a_traceback(tmp_path, capsys, depth):
    code, out_dir = run_cli(tmp_path, f'{{"steps": [{{"id": {nested(depth)}}}]}}', ".json")

    # Older versions refuse the deepest one while parsing, so only the outcome is checked there.
    assert_rejected(code, out_dir, capsys.readouterr().err, "workflow.json: ")


def test_ids_that_are_identical_in_the_record_are_duplicates(tmp_path, capsys):
    # A surrogate pair and the character it spells are written to the artifacts the same way.
    content = 'steps:\n  - id: "\\uD83D\\uDE00"\n    run: [echo]\n  - id: "\\U0001F600"\n    run: [echo]\n'

    code, out_dir = run_cli(tmp_path, content)

    assert_rejected(code, out_dir, capsys.readouterr().err, "duplicate step id")


def test_alias_expansion_is_rejected_before_it_is_built(tmp_path, capsys):
    levels = ["a0: &a0 [x,x,x,x,x,x,x,x,x,x]"]
    levels += [f"a{i}: &a{i} [{','.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 6)]
    content = "\n".join([*levels, "name: *a5", "steps: [{id: a, run: [echo]}]"]) + "\n"

    tracemalloc.start()
    try:
        code, out_dir = run_cli(tmp_path, content)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert_rejected(code, out_dir, capsys.readouterr().err, "YAML aliases are not supported")
    assert peak < 3_000_000


@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_workflow_is_read_as_utf8_whatever_the_locale(tmp_path, suffix):
    workflow = tmp_path / f"workflow{suffix}"
    workflow.write_bytes('{"name": "Zo\u00eb caf\u00e9", "steps": [{"id": "d\u00e9ploiement", "run": ["echo"]}]}'.encode())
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
