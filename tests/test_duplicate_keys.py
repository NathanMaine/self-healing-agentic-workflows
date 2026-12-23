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
    ("content", "suffix", "key"),
    [
        ("steps:\n  - id: build\nsteps:\n  - id: deploy\n", ".yaml", "steps"),
        ("steps:\n  - id: a\n    id: b\n", ".yaml", "id"),
        ("id: one\nid: two\nsteps: [{id: a}]\n", ".yml", "id"),
        ('{"steps": [{"id": "build"}], "steps": [{"id": "deploy"}]}', ".json", "steps"),
        ('{"steps": [{"id": "a", "id": "b"}]}', ".json", "id"),
        ("a: &a {steps: [{id: build}]}\nb: &b {steps: [{id: deploy}]}\n<<: *a\n<<: *b\n", ".yaml", "<<"),
        ("x: &x {id: a}\ny: &y {id: b}\nsteps:\n  - <<: *x\n    <<: *y\n", ".yaml", "<<"),
    ],
)
def test_duplicate_keys_are_rejected_instead_of_dropping_data(tmp_path, capsys, content, suffix, key):
    code, out_dir = run_cli(tmp_path, content, suffix)

    err = capsys.readouterr().err
    assert code == 2
    assert f"duplicate key '{key}'" in err
    assert err.count("\n") == 1
    assert not out_dir.exists()


def test_yaml_merge_keys_may_still_be_overridden(tmp_path):
    content = (
        "defaults: &base {name: from-base}\n"
        "middle: &middle {<<: *base, name: from-middle}\n"
        "steps: [{<<: *middle, id: a, name: from-step}, {<<: [*middle, *base], id: b}]\n"
    )

    code, out_dir = run_cli(tmp_path, content)

    assert code == 0
    [run_file] = (out_dir / "runs").glob("*.json")
    events = json.loads(run_file.read_text(encoding="utf-8"))["events"]
    assert [e["step_id"] for e in events] == ["a", "a", "b"]


def test_python_object_tags_stay_blocked(tmp_path):
    marker = tmp_path / "executed"

    code, _ = run_cli(tmp_path, f"steps: !!python/object/apply:os.system ['touch {marker}']\n")

    assert code == 2
    assert not marker.exists()
