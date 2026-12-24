"""YAML merge keys copy entries, so a short file must not be able to ask for millions of them."""
import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from shaw.cli import main


def run_cli(tmp_path, capsys, content):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(content, encoding="utf-8")
    code = main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")])
    return code, capsys.readouterr().err


def merged_into_every_step(keys, steps):
    mapping = ", ".join(f"k{i}: 1" for i in range(keys))
    return f"base: &b {{{mapping}}}\nsteps:\n" + "".join(f"  - {{<<: *b, id: s{i}}}\n" for i in range(steps))


@pytest.mark.parametrize(
    "content",
    [
        merged_into_every_step(keys=1001, steps=100),
        # One mapping that names the same source many times copies it once but reads it every time.
        "a: &a {" + ", ".join(f"k{i}: 1" for i in range(1000)) + "}\n"
        "steps: [{id: s, <<: [" + ", ".join(["*a"] * 101) + "]}]\n",
        # Each level merges the one before, so the copies add up although every mapping is small.
        "a0: &a0 {" + ", ".join(f"k{i}: 1" for i in range(500)) + "}\n"
        + "".join(f"a{i}: &a{i} {{<<: *a{i - 1}}}\n" for i in range(1, 202))
        + "steps: [{id: s}]\n",
        # An empty mapping copies nothing, but every reference to it still has to be visited.
        "e: &e {}\nl: &l [" + ", ".join(["*e"] * 400) + "]\nx: [" + ", ".join(["{<<: *l}"] * 400) + "]\n"
        "steps: [{id: s}]\n",
    ],
    ids=["many-steps", "repeated-source", "chain", "empty-sources"],
)
def test_a_merge_that_copies_too_much_is_rejected(tmp_path, capsys, content):
    code, err = run_cli(tmp_path, capsys, content)

    assert code == 2
    assert "merge keys pull in more than 100000 entries" in err
    assert not (tmp_path / "out").exists()


def test_merges_up_to_the_limit_still_load(tmp_path, capsys):
    code, _ = run_cli(tmp_path, capsys, merged_into_every_step(keys=1000, steps=100))

    assert code == 0
    [run_file] = (tmp_path / "out" / "runs").glob("*.json")
    assert json.loads(run_file.read_text(encoding="utf-8"))["events"][-1]["step_id"] == "s99"


def test_a_warning_lists_only_the_first_ignored_keys(tmp_path, capsys):
    keys = ", ".join(f"k{i:03d}: 1" for i in range(100))

    _, err = run_cli(tmp_path, capsys, f"steps: [{{id: a, {keys}}}]\n")

    assert "ignoring unsupported keys: k000, k001" in err
    assert "k019, and 80 more" in err
    assert "k020" not in err


def test_a_long_ignored_key_is_shortened_in_the_warning(tmp_path, capsys):
    _, err = run_cli(tmp_path, capsys, f"? {'x' * 5000}\n: 1\nsteps: [{{id: a}}]\n")

    assert f"ignoring unsupported keys: {'x' * 50}...\n" in err


@pytest.mark.parametrize(
    "content",
    [
        "a: &a {k: 1, <<: *a}\nsteps: [{id: s, <<: *a}]\n",
        "a: &a {<<: &b {<<: *a, j: 2}, k: 1}\nsteps: [{id: s, <<: [*a, *b]}]\n",
    ],
    ids=["merges-itself", "merge-each-other"],
)
def test_circular_merges_load_as_they_do_in_pyyaml(tmp_path, capsys, content):
    code, err = run_cli(tmp_path, capsys, content)

    assert code == 0, err
    expected = sorted(key for key in yaml.safe_load(content)["steps"][0] if key != "id")
    assert f"step 's': ignoring unsupported keys: {', '.join(expected)}\n" in err


def test_only_the_first_warnings_are_printed(tmp_path, capsys):
    steps = "".join(f"  - {{id: s{i}, retries: 1}}\n" for i in range(50))

    code, err = run_cli(tmp_path, capsys, f"steps:\n{steps}")

    assert code == 0
    assert err.count("ignoring unsupported keys") == 20
    assert "30 more warnings not shown" in err
