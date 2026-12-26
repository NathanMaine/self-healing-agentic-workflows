"""What a workflow file may say about running a command. Nothing here runs one."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.append(str(SRC_ROOT))

from shaw import loader
from shaw.cli import main
from shaw.loader import load_workflow


def load(tmp_path, content, suffix=".yaml"):
    path = tmp_path / f"workflow{suffix}"
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return load_workflow(path)


def load_step(tmp_path, fields):
    fields += "" if "run:" in fields else ", run: [echo]"
    return load(tmp_path, f"steps: [{{{fields}}}]\n")["steps"][0]


def test_a_full_step_is_kept_as_written(tmp_path):
    step = load_step(tmp_path, "id: a, run: [python3, -c, '', '$HOME; rm x'], timeout_s: 30, max_attempts: 3, retry_delay_s: 2")

    assert step["run"] == ["python3", "-c", "", "$HOME; rm x"]
    assert (step["timeout_s"], step["max_attempts"], step["retry_delay_s"]) == (30, 3, 2)


@pytest.mark.parametrize("field, low, high", [("timeout_s", 1, 3600), ("max_attempts", 1, 10), ("retry_delay_s", 0, 300)])
def test_numbers_have_limits(tmp_path, field, low, high):
    for accepted in (low, high):
        assert load_step(tmp_path, f"{field}: {accepted}")[field] == accepted
    for rejected in (low - 1, high + 1):
        with pytest.raises(ValueError, match=f"step 1 '{field}' must be a whole number from {low} to {high}"):
            load_step(tmp_path, f"{field}: {rejected}")


@pytest.mark.parametrize("field", ["timeout_s", "max_attempts", "retry_delay_s"])
@pytest.mark.parametrize("value", ["yes", "'3'", "2.5", "2.0", ".inf", ".nan", "null", "[1]", "1e1"])
def test_only_whole_numbers_are_numbers(tmp_path, field, value):
    with pytest.raises(ValueError, match=f"step 1 '{field}' must be a whole number"):
        load_step(tmp_path, f"{field}: {value}")


@pytest.mark.parametrize("value", ["echo hi", "null", "7", "{a: b}", "[]"])
def test_run_must_be_a_list_with_something_in_it(tmp_path, value):
    with pytest.raises(ValueError, match="step 1 'run' must be a list of strings, such as"):
        load_step(tmp_path, f"run: {value}")


@pytest.mark.parametrize("item, kind", [("8080", "a number"), ("no", "a boolean"), ("2024-01-02", "a date"), ("null", "null"), ("[a]", "a list")])
def test_every_part_of_run_must_be_text(tmp_path, item, kind):
    with pytest.raises(ValueError, match=f"step 1 'run' item 2 must be a string, not {kind}"):
        load_step(tmp_path, f"run: [echo, {item}]")


def test_the_command_itself_must_not_be_empty(tmp_path):
    with pytest.raises(ValueError, match="step 1 'run' item 1 must not be empty"):
        load_step(tmp_path, "run: ['', hi]")


def test_a_nul_character_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="step 1 'run' item 2 contains a NUL character"):
        load_step(tmp_path, 'run: [echo, "a\\0b"]')


def test_long_arguments_are_allowed(tmp_path):
    assert load_step(tmp_path, f"run: [echo, {'x' * 5000}]")["run"][1] == "x" * 5000


@pytest.mark.parametrize("template, where", [
    ('{"id": %s, "steps": [{"run": ["echo"]}]}', "workflow 'id'"),
    ('{"name": %s, "steps": [{"run": ["echo"]}]}', "workflow 'name'"),
    ('{"steps": [{"id": %s, "run": ["echo"]}]}', "step 1 'id'"),
    ('{"steps": [{"name": %s, "run": ["echo"]}]}', "step 1 'name'"),
    ('{"steps": [{"run": ["echo", %s]}]}', "step 1 'run' item 2"),
])
@pytest.mark.parametrize("suffix", [".json", ".yaml"])
def test_half_a_character_is_rejected(tmp_path, template, where, suffix):
    # A lone surrogate is not text: jq stops reading the whole evidence log at the first one.
    with pytest.raises(ValueError, match=f"{where} contains half of a surrogate pair"):
        load(tmp_path, template % '"\\ud800"', suffix)

    pair = load(tmp_path, template % '"\\ud83d\\ude00"', suffix)  # a whole pair is one ordinary character
    assert "\U0001f600" in json.dumps(pair, ensure_ascii=False)


REPEATED, OBJECT = "duplicate key '.+' at line [123]", "an object cannot stand for a single value"


@pytest.mark.parametrize("content, message", [
    ("steps: [{run: [echo, seen]}]\n!!value steps: [{run: [echo, runs]}]\n", REPEATED),
    ("steps: [{run: [echo, seen]}]\n!!str {=: steps}: [{run: [echo, runs]}]\n", OBJECT),
    ("steps: [{run: [echo, seen], !!value run: [echo, runs]}]\n", REPEATED),
    ("steps:\n  - run: [echo, seen]\n    !!str {=: run}: [echo, runs]\n", OBJECT),
    ("steps: [{id: a, 1: x, 0x1: y}]\n", REPEATED),
    ("steps: [{id: a, yes: x, true: y}]\n", REPEATED),
])
def test_value_tag_cannot_repeat_a_key(tmp_path, content, message):
    # Otherwise a reader sees one command and another one runs.
    with pytest.raises(ValueError, match=message):
        load(tmp_path, content)


def test_a_bad_last_step_rejects_the_file(tmp_path, capsys):
    path = tmp_path / "workflow.yaml"
    path.write_text("steps: [{run: [echo, a]}, {run: [echo, b]}, {run: echo c}]\n", encoding="utf-8")

    assert main(["run", "--workflow", str(path), "--out", str(tmp_path / "out")]) == 2
    assert "step 3 'run' must be a list" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("suffix", [".yaml", ".json"])
def test_file_and_step_limits(tmp_path, suffix):
    whole = json.dumps({"steps": [{"run": ["echo"]}] * 100})
    assert len(load(tmp_path, whole, suffix)["steps"]) == 100
    with pytest.raises(ValueError, match="has 101 steps; the limit is 100"):
        load(tmp_path, json.dumps({"steps": [{"run": ["echo"]}] * 101}), suffix)

    limit = 1024 * 1024
    load(tmp_path, whole + " " * (limit - len(whole)), suffix)
    with pytest.raises(ValueError, match="larger than 1 MiB"):
        load(tmp_path, whole + " " * (limit - len(whole) + 1), suffix)


def test_the_size_limit_is_checked_before_parsing(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "_parse", lambda *args: pytest.fail("parsed"))

    with pytest.raises(ValueError, match="larger than 1 MiB"):
        load(tmp_path, b"\xff" * (1024 * 1024 + 1))


@pytest.mark.skipif(not os.path.exists("/dev/zero"), reason="needs /dev/zero")
def test_an_endless_input_is_rejected(tmp_path):
    command = [sys.executable, "-B", "-m", "shaw", "run", "--workflow", "/dev/zero", "--out", str(tmp_path / "out")]
    done = subprocess.run(command, env={**os.environ, "PYTHONPATH": str(SRC_ROOT)}, capture_output=True, text=True, timeout=20)

    assert done.returncode == 2
    assert "larger than 1 MiB" in done.stderr


@pytest.mark.parametrize("character", ["\r", "\x85", "\u2028", "\u2029"])
def test_a_line_break_that_editors_do_not_show_is_rejected(tmp_path, character):
    # YAML ends the comment there, so a command that looks commented out would run.
    content = f"steps:\n  - id: a\n    # disabled for now{character}    run: [rm, data]\n"

    with pytest.raises(ValueError, match="line 3 contains the invisible line break"):
        load(tmp_path, content)


def test_windows_line_endings_are_accepted(tmp_path):
    assert load(tmp_path, b"steps:\r\n  # note\r\n  - run: [echo, hi]\r\n")["steps"][0]["run"] == ["echo", "hi"]


def test_an_escaped_line_break_character_is_text(tmp_path):
    assert load(tmp_path, 'steps: [{run: [echo, "a\\u2028b"]}]\n')["steps"][0]["run"] == ["echo", "a\u2028b"]


@pytest.mark.parametrize("field", ["timeout_s", "max_attempts", "retry_delay_s"])
@pytest.mark.parametrize("written", ["010", "0x5", "0b11", "1_0", "1:30", "!!int 010"])
def test_a_number_in_another_notation_is_rejected(tmp_path, field, written):
    # YAML 1.1 reads 010 as 8 and 1:30 as 90.
    with pytest.raises(ValueError, match=f"'{field}' must be written in plain decimal digits"):
        load(tmp_path, f"steps: [{{run: [echo], {field}: {written}}}]\n")


@pytest.mark.parametrize("step", [
    "{run: [echo, !!str {=: first, =: second}]}",
    "{run: [echo, !!str {seen: x, =: runs}]}",
    "{run: [echo], timeout_s: !!int {=: 5}}",
])
def test_text_written_as_an_object_is_rejected(tmp_path, step):
    with pytest.raises(ValueError, match="an object cannot stand for a single value"):
        load(tmp_path, f"steps: [{step}]\n")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a named pipe")
@pytest.mark.parametrize("sent", [b"", b"steps: [{run: [echo, one]}]\n"])
def test_input_that_may_still_be_arriving_is_refused(tmp_path, monkeypatch, sent):
    # A non-blocking stdin gives what has arrived so far, which can be a valid file with steps missing.
    read_end, write_end = os.pipe()
    os.set_blocking(read_end, False)
    os.write(write_end, sent)
    monkeypatch.setattr(Path, "open", lambda self, mode: os.fdopen(read_end, mode))
    try:
        with pytest.raises(OSError, match="non-blocking"):
            load_workflow(tmp_path / "workflow.yaml")
    finally:
        os.close(write_end)
