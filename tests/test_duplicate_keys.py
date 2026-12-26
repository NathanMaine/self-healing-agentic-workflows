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
    ("content", "suffix", "error"),
    [
        ("steps:\n  - id: build\nsteps:\n  - id: deploy\n", ".yaml", "duplicate key 'steps'"),
        ("steps:\n  - id: a\n    id: b\n", ".yaml", "duplicate key 'id'"),
        ("id: one\nid: two\nsteps: [{id: a}]\n", ".yml", "duplicate key 'id'"),
        ('{"steps": [{"id": "build"}], "steps": [{"id": "deploy"}]}', ".json", "duplicate key 'steps'"),
        ('{"steps": [{"id": "a", "id": "b"}]}', ".json", "duplicate key 'id'"),
        ("<<: {steps: [{id: build}]}\n<<: {steps: [{id: deploy}]}\n", ".yaml", "YAML merge keys (<<) are not supported"),
        ("steps:\n  - <<: {id: a}\n    <<: {id: b}\n", ".yaml", "YAML merge keys (<<) are not supported"),
    ],
)
def test_duplicate_keys_are_rejected_instead_of_dropping_data(tmp_path, capsys, content, suffix, error):
    code, out_dir = run_cli(tmp_path, content, suffix)

    err = capsys.readouterr().err
    assert code == 2
    assert error in err
    assert err.count("\n") == 1
    assert not out_dir.exists()


def test_python_object_tags_stay_blocked(tmp_path):
    marker = tmp_path / "executed"

    code, _ = run_cli(tmp_path, f"steps: !!python/object/apply:os.system ['touch {marker}']\n")

    assert code == 2
    assert not marker.exists()
