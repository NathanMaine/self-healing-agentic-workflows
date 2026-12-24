from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None

# Longest id or name, counted in characters of JSON. It also keeps nesting at 500 levels or fewer.
MAX_JSON_LENGTH = 1000
# How much of an ignored key, and how many of them, a warning repeats.
MAX_WARNING_KEY_LENGTH = 50
MAX_WARNING_KEYS = 20
# Warnings about ignored keys printed for one file.
MAX_WARNINGS = 20


class _Rejected(ValueError):
    """Raised by the parsers' hooks with a message that is ready to show."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _Rejected(f"duplicate key '{key}'")
        result[key] = value
    return result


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

        def compose_mapping_node(self, anchor):
            node = super().compose_mapping_node(anchor)
            seen = set()
            for key, _ in node.value:
                if isinstance(key, yaml.ScalarNode):
                    if (key.tag, key.value) in seen:
                        raise _Rejected(f"duplicate key '{key.value}' at line {key.start_mark.line + 1}")
                    seen.add((key.tag, key.value))
            return node

        def flatten_mapping(self, node):
            for key, _ in node.value:
                if key.tag == "tag:yaml.org,2002:merge":
                    raise _Rejected(f"YAML merge keys (<<) are not supported (line {key.start_mark.line + 1})")
            super().flatten_mapping(node)


def _read_structured_file(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"} and yaml is not None:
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


def _json_key(value: Any, where: str) -> str:
    """Encode an id or name as strict JSON, since it has to survive into the artifacts."""
    length = 0
    try:
        # Measured piece by piece, so that measuring stops at the limit however large the value is.
        for chunk in json.JSONEncoder(ensure_ascii=False, allow_nan=False).iterencode(value):
            length += len(chunk)
            if length > MAX_JSON_LENGTH:
                break
        if length <= MAX_JSON_LENGTH:
            return json.dumps(value, allow_nan=False)  # escaped exactly as the artifacts will be
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"{where} cannot be stored as JSON") from exc
    raise ValueError(f"{where} is longer than {MAX_JSON_LENGTH} characters as JSON")


def _normalize_steps(steps: list[Any]) -> list[dict]:
    normalized: list[dict] = []
    seen: set[str] = set()
    for idx, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise ValueError(f"step {idx} must be an object")
        step = {k: v for k, v in step.items() if not (k == "id" and v is None)}
        step.setdefault("id", f"step-{idx}")
        key = _json_key(step["id"], f"step {idx} 'id'")
        if key in seen:
            raise ValueError(f"duplicate step id '{step['id']}'")
        seen.add(key)
        normalized.append(step)
    return normalized


def _ignored_key_warnings(where: str, data: dict, supported: set[str]) -> list[str]:
    ignored = sorted(str(key) for key in data if key not in supported)
    if not ignored:
        return []
    names = [key if len(key) <= MAX_WARNING_KEY_LENGTH else f"{key[:MAX_WARNING_KEY_LENGTH]}..."
             for key in ignored[:MAX_WARNING_KEYS]]
    if len(ignored) > MAX_WARNING_KEYS:
        names.append(f"and {len(ignored) - MAX_WARNING_KEYS} more")
    return [f"{where}: ignoring unsupported keys: {', '.join(names)}"]


def load_workflow(path: Path) -> Dict[str, Any]:
    data = _read_structured_file(path)
    if not isinstance(data, dict):
        raise ValueError("Workflow file must contain an object")
    steps = data.get("steps")
    if steps is not None and not isinstance(steps, list):
        raise ValueError("'steps' must be a list")
    if not steps:
        raise ValueError("Workflow requires at least one step")
    for key in ("id", "name"):
        _json_key(data.get(key), f"workflow '{key}'")
    normalized = _normalize_steps(steps)
    warnings = _ignored_key_warnings("workflow", data, {"id", "name", "steps"})
    hidden = 0
    for step in normalized:
        found = _ignored_key_warnings(f"step '{step['id']}'", step, {"id", "name"})
        if len(warnings) < MAX_WARNINGS:
            warnings += found
        else:
            hidden += len(found)
    if hidden:
        warnings.append(f"{hidden} more warnings not shown")
    return {
        "id": "workflow" if data.get("id") is None else data["id"],
        "name": "Workflow" if data.get("name") is None else data["name"],
        "steps": normalized,
        "warnings": warnings,
    }
