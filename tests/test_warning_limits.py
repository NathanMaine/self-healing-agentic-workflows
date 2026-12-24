"""Warnings about ignored keys stay short however many keys or steps a file has."""
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1] / "src"))

from shaw.cli import main


def run_cli(tmp_path, capsys, content):
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text(content, encoding="utf-8")
    code = main(["run", "--workflow", str(workflow), "--out", str(tmp_path / "out")])
    return code, capsys.readouterr().err


def test_a_warning_lists_only_the_first_ignored_keys(tmp_path, capsys):
    keys = ", ".join(f"k{i:03d}: 1" for i in range(100))

    _, err = run_cli(tmp_path, capsys, f"steps: [{{id: a, {keys}}}]\n")

    assert "ignoring unsupported keys: k000, k001" in err
    assert "k019, and 80 more" in err
    assert "k020" not in err


def test_a_long_ignored_key_is_shortened_in_the_warning(tmp_path, capsys):
    _, err = run_cli(tmp_path, capsys, f"? {'x' * 5000}\n: 1\nsteps: [{{id: a}}]\n")

    assert f"ignoring unsupported keys: {'x' * 50}...\n" in err


def test_only_the_first_warnings_are_printed(tmp_path, capsys):
    steps = "".join(f"  - {{id: s{i}, retries: 1}}\n" for i in range(50))

    code, err = run_cli(tmp_path, capsys, f"steps:\n{steps}")

    assert code == 0
    assert err.count("ignoring unsupported keys") == 20
    assert "30 more warnings not shown" in err
