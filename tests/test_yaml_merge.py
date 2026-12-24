"""YAML merge keys are expanded by PyYAML, so correct results depend on the release that is installed."""
import json
import re
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
sys.path.append(str(SRC_ROOT))

from shaw.cli import main


def test_required_pyyaml_excludes_releases_that_mishandle_merge_keys():
    # 6.0.3 and older can hang on nested merges; 6.0.4 reverses the order of a merge list.
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    requirements = re.findall(r'"PyYAML([^"]*)"', pyproject)

    assert requirements
    for requirement in requirements:
        floor = re.fullmatch(r">=(\d+)\.(\d+)\.(\d+)", requirement)
        assert floor, requirement
        assert tuple(map(int, floor.groups())) >= (6, 0, 5), requirement


def test_earlier_mapping_in_a_merge_list_wins(tmp_path):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("a: &a {id: first}\nb: &b {id: second}\nsteps: [{<<: [*a, *b]}]\n", encoding="utf-8")

    assert main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")]) == 0

    [run_file] = (tmp_path / "out" / "runs").glob("*.json")
    assert {event["step_id"] for event in json.loads(run_file.read_text(encoding="utf-8"))["events"]} == {"first"}


def test_nested_merge_keys_load_quickly(tmp_path):
    levels = ["a0: &a0 {k: v}"] + [f"a{i}: &a{i} {{<<: [*a{i - 1}, *a{i - 1}]}}" for i in range(1, 30)]
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("\n".join([*levels, "steps: [{id: a}]"]) + "\n", encoding="utf-8")
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.append(sys.argv[1])\n"
        "from shaw.loader import load_workflow\n"
        "load_workflow(Path(sys.argv[2]))\n"
    )
    # A separate process, so that a release that expands every level can be stopped.
    command = [sys.executable, "-B", "-c", script, str(SRC_ROOT), str(workflow)]

    result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)

    assert result.returncode == 0, result.stderr
