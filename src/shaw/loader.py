from __future__ import annotations

import contextlib
import datetime
import hashlib
import io
import json
import os
import re
from pathlib import Path
from typing import Any, Dict

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None

# Longest id or name, counted in characters of JSON, quotes included.
MAX_JSON_LENGTH = 1000
COMMAND_FORM = 'a list of strings, such as ["echo", "hello"]'
MAX_FILE_BYTES = 1024 * 1024
MAX_STEPS = 100
# Lowest and highest value of each whole number a step can set.
STEP_NUMBERS = {"timeout_s": (1, 3600), "max_attempts": (1, 10), "retry_delay_s": (0, 300)}
STEP_DEFAULTS = {"timeout_s": 60, "max_attempts": 1, "retry_delay_s": 0}
MAX_SHOWN_KEY_LENGTH = 50  # how much of an unsupported key an error repeats


class _Rejected(ValueError):
    """Raised by the parsers' hooks with a message that is ready to show."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _Rejected(f"duplicate key '{key}'")
        result[key] = value
    return result


def _has_surrogate(text: str) -> bool:
    return any("\ud800" <= ch <= "\udfff" for ch in text)


if yaml is not None:

    class _UniqueKeyLoader(yaml.SafeLoader):
        """SafeLoader that refuses repeated keys, aliases and merge keys.

        A repeated key would silently keep only the last value. An alias repeats earlier content, so a short
        file could stand for gigabytes.
        """

        def get_event(self):
            # Refused as the event is read, so nothing is built from it and nesting costs no extra stack.
            event = super().get_event()
            if isinstance(event, yaml.events.AliasEvent):
                raise _Rejected(f"YAML aliases are not supported (line {event.start_mark.line + 1})")
            return event

        def construct_scalar(self, node):
            if isinstance(node, yaml.MappingNode):  # YAML would use the value of its "=" key and drop the rest
                raise _Rejected(f"an object cannot stand for a single value (line {node.start_mark.line + 1})")
            value = super().construct_scalar(node)
            if isinstance(value, str) and _has_surrogate(value):
                # JSON escapes such as "\ud83d\ude00" are one character. The YAML parser leaves them as two halves.
                with contextlib.suppress(UnicodeDecodeError):
                    return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            return value

        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep=deep)
            if len(mapping) < len(node.value):
                # Compared as read, not as written, because tags and number formats can spell one key in many ways.
                seen = set()
                for key_node, _ in node.value:
                    key = self.construct_object(key_node, deep=True)
                    if key in seen:
                        shown = key_node.value if isinstance(key_node, yaml.ScalarNode) else key
                        raise _Rejected(f"duplicate key '{shown}' at line {key_node.start_mark.line + 1}")
                    seen.add(key)
            for key_node, value_node in node.value:
                # YAML reads 010 as 8 and 1:30 as 90.
                if (key_node.value in STEP_NUMBERS and value_node.tag == "tag:yaml.org,2002:int"
                        and not re.fullmatch("[-+]?(0|[1-9][0-9]*)", value_node.value)):
                    raise _Rejected(f"'{key_node.value}' must be written in plain decimal digits "
                                    f"(line {value_node.start_mark.line + 1})")
            return mapping

        def flatten_mapping(self, node):
            for key, _ in node.value:
                if key.tag == "tag:yaml.org,2002:merge":
                    raise _Rejected(f"YAML merge keys (<<) are not supported (line {key.start_mark.line + 1})")
            super().flatten_mapping(node)


def _read_structured_file(path: Path) -> tuple[Any, str]:
    """Parse the file. Also return the SHA-256 of the bytes that were parsed."""
    with path.open("rb") as f:
        if hasattr(os, "get_blocking") and not os.get_blocking(f.fileno()):
            raise OSError("the input is non-blocking, so part of it could be taken for the whole")
        raw = f.read(MAX_FILE_BYTES + 1)  # read once, so that the hash and the parse cannot see different files
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError(f"the file is larger than {MAX_FILE_BYTES // 1024 ** 2} MiB")
    text = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8").read()  # line endings as read_text gives them
    return _parse(text, path), hashlib.sha256(raw).hexdigest()


def _parse(text: str, path: Path) -> Any:
    if path.suffix.lower() in {".yaml", ".yml"} and yaml is not None:
        hidden = re.search("[\x85\u2028\u2029]", text)
        if hidden:  # it would end a comment, so a command that looks commented out would run
            raise ValueError(f"line {text.count(chr(10), 0, hidden.start()) + 1} contains the invisible line break "
                             f"U+{ord(hidden[0]):04X}")
        try:
            return yaml.load(text, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
        except _Rejected:
            raise
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
            raise ValueError(f"not valid YAML{where}") from exc
        except Exception as exc:  # PyYAML also leaks KeyError, IndexError, RecursionError, etc.
            raise ValueError(f"not valid YAML ({type(exc).__name__})") from exc
    try:
        return json.loads(text, object_pairs_hook=_unique_object)
    except json.JSONDecodeError as exc:
        raise ValueError(f"not valid JSON: {exc}") from exc
    except RecursionError as exc:
        raise ValueError("not valid JSON: nested too deeply") from exc


# What a parser can make of a value, as the error names it. Checked in order: a boolean is also an int.
_KINDS = (
    (type(None), "null"),
    (bool, "a boolean"),
    ((int, float), "a number"),
    (datetime.date, "a date"),
    (bytes, "binary data"),
    (list, "a list"),
    (dict, "an object"),
)


def _check_string(value: Any, where: str) -> None:
    if not isinstance(value, str):
        kind = next((name for types, name in _KINDS if isinstance(value, types)), "another type")
        if value is None:  # quoting a blank value would only make it empty
            hint = " (give it a value or remove the key)"
        else:
            hint = "" if isinstance(value, (list, dict)) else " (put it in quotes to use it as text)"
        raise ValueError(f"{where} must be a string, not {kind}{hint}")
    if _has_surrogate(value):
        raise ValueError(f"{where} contains half of a surrogate pair, which is not a character")


def _check_text(value: Any, where: str) -> None:
    """An id or name is recorded as written, so it has to have been read as text."""
    _check_string(value, where)
    if not value:
        raise ValueError(f"{where} must not be empty")
    if len(json.dumps(value, ensure_ascii=False)) > MAX_JSON_LENGTH:
        raise ValueError(f"{where} is longer than {MAX_JSON_LENGTH} characters as JSON")


def _check_command(run: Any, where: str) -> None:
    if not isinstance(run, list) or not run:
        raise ValueError(f"{where} must be {COMMAND_FORM}")
    for number, item in enumerate(run, start=1):
        _check_string(item, f"{where} item {number}")
        if "\0" in item:
            raise ValueError(f"{where} item {number} contains a NUL character")
    if not run[0]:
        raise ValueError(f"{where} item 1 must not be empty")


def _normalize_steps(steps: list[Any]) -> list[dict]:
    normalized: list[dict] = []
    seen: set[str] = set()
    for idx, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise ValueError(f"step {idx} must be an object")
        step = {"id": f"step-{idx}", **STEP_DEFAULTS, **step}
        for field in ("id", "name"):
            if field in step:
                _check_text(step[field], f"step {idx} '{field}'")
        _check_keys(f"step {idx}", step, {"id", "name", "run", *STEP_NUMBERS})
        if "run" not in step:
            raise ValueError(f"step {idx} needs 'run', {COMMAND_FORM}")
        _check_command(step["run"], f"step {idx} 'run'")
        for field, (low, high) in STEP_NUMBERS.items():
            # type() rather than isinstance(), because True is an int
            if field in step and not (type(step[field]) is int and low <= step[field] <= high):
                raise ValueError(f"step {idx} '{field}' must be a whole number from {low} to {high}")
        written = json.dumps(step["id"])  # two ids that are written the same way are one id in the record
        if written in seen:
            raise ValueError(f"duplicate step id '{step['id']}'")
        seen.add(written)
        normalized.append(step)
    return normalized


def _check_keys(where: str, data: dict, supported: set[str]) -> None:
    for key in data:
        if key not in supported:
            shown = str(key) if len(str(key)) <= MAX_SHOWN_KEY_LENGTH else f"{str(key)[:MAX_SHOWN_KEY_LENGTH]}..."
            raise ValueError(f"{where} has an unsupported key '{shown}'")


def load_workflow(path: Path) -> Dict[str, Any]:
    data, input_sha256 = _read_structured_file(path)
    if not isinstance(data, dict):
        raise ValueError("Workflow file must contain an object")
    steps = data.get("steps")
    if steps is not None and not isinstance(steps, list):
        raise ValueError("'steps' must be a list")
    if not steps:
        raise ValueError("Workflow requires at least one step")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"the workflow has {len(steps)} steps; the limit is {MAX_STEPS}")
    for key in ("id", "name"):
        if key in data:
            _check_text(data[key], f"workflow '{key}'")
    _check_keys("the workflow", data, {"id", "name", "steps"})
    normalized = _normalize_steps(steps)
    return {
        "id": data.get("id", "workflow"),
        "name": data.get("name", "Workflow"),
        "input_sha256": input_sha256,
        "steps": normalized,
    }
