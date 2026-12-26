"""An alias repeats earlier content, so a short file could ask for any amount of memory and output."""
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(PROJECT_ROOT / "src"))

from shaw.cli import main


def run_cli(tmp_path, capsys, content):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(content, encoding="utf-8")
    code = main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")])
    return code, capsys.readouterr().err


def assert_rejected(tmp_path, code, err, expected):
    assert code == 2
    assert err.startswith("shaw: error: ")
    assert expected in err
    assert err.count("\n") == 1
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    ("content", "line"),
    [
        ("s: &s {k: 1}\nsteps: [*s, *s]\n", 2),
        ("d: &d [x]\nsteps: [{id: *d, run: [echo]}]\n", 2),
        ("a: &a a\nname: *a\nsteps: [{id: s, run: [echo]}]\n", 2),
        ("b: &b {id: s}\nsteps: [{<<: *b}]\n", 2),
        ("a: &a [*a]\nsteps: [{id: s, run: [echo]}]\n", 1),
        # An alias to an anchor that does not exist is still an alias.
        ("steps: [*nothing]\n", 1),
    ],
    ids=["repeated-step", "inside-an-id", "scalar", "merged", "itself", "undefined"],
)
def test_yaml_aliases_are_rejected(tmp_path, capsys, content, line):
    code, err = run_cli(tmp_path, capsys, content)

    assert_rejected(tmp_path, code, err, f"YAML aliases are not supported (line {line})")


@pytest.mark.parametrize(
    "content",
    ["steps: [{<<: {id: a, run: [echo]}}]\n", "steps: [{<<: [{id: a, run: [echo]}, {name: b}]}]\n", "<<: {steps: [{id: a, run: [echo]}]}\n"],
    ids=["inline", "inline-list", "top-level"],
)
def test_yaml_merge_keys_are_rejected_even_without_an_alias(tmp_path, capsys, content):
    code, err = run_cli(tmp_path, capsys, content)

    assert_rejected(tmp_path, code, err, "YAML merge keys (<<) are not supported (line 1)")


@pytest.mark.parametrize(
    "content",
    ["steps: [&unused {id: a, run: [echo]}]\n", "steps: [{id: a, run: [echo, '<<']}]\n", "steps: [{id: a, name: '*b <<', run: [echo]}]\n"],
    ids=["anchor-alone", "quoted-merge-sign", "text-that-looks-like-one"],
)
def test_what_only_looks_like_an_alias_or_merge_still_loads(tmp_path, capsys, content):
    code, err = run_cli(tmp_path, capsys, content)

    assert code == 0, err


def test_a_quoted_merge_key_is_an_ordinary_key(tmp_path, capsys):
    code, err = run_cli(tmp_path, capsys, "steps: [{id: a, '<<': 1, run: [echo]}]\n")

    assert_rejected(tmp_path, code, err, "step 1 has an unsupported key '<<'")


def test_required_pyyaml_stays_at_or_above_6_0_5():
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    requirements = re.findall(r'"PyYAML([^"]*)"', pyproject)

    assert requirements
    for requirement in requirements:
        floor = re.fullmatch(r">=(\d+)\.(\d+)\.(\d+)", requirement)
        assert floor, requirement
        assert tuple(map(int, floor.groups())) >= (6, 0, 5), requirement
