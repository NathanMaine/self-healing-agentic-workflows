"""A demo capture that does not finish must leave the committed media as it was."""
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "scripts" / "demo"))

import leak_scan
import run_demo_capture as demo

MEDIA = ("screenshots/01-overview.png", "gifs/01-hero-walkthrough.gif", "videos/01-hero-walkthrough.mp4")


@pytest.fixture
def media(tmp_path, monkeypatch):
    """Point the capture at a throwaway folder that already holds earlier media."""
    out = tmp_path / "docs" / "demo"
    for name in MEDIA:
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(b"previous")
    monkeypatch.setattr(demo, "REPO", tmp_path)
    monkeypatch.setattr(demo, "OUT", out)
    monkeypatch.setattr(leak_scan, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(leak_scan, "build_blocklist", list)
    return out


def contents(out):
    return {path.relative_to(out).as_posix(): path.read_bytes() for path in out.rglob("*") if path.is_file()}


def fake_recording(monkeypatch, scan_problems):
    """Stand in for the browser and ffmpeg, which CI does not have."""
    playwright = MagicMock()
    monkeypatch.setitem(sys.modules, "playwright", playwright)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", playwright.sync_api)
    scenes = [demo.Scene(slug, slug, "", []) for slug in ("guardrails", "write-safety")]
    monkeypatch.setattr(demo, "storyboard", lambda workspace: scenes)
    monkeypatch.setattr(demo, "record", lambda *args, **kwargs: (Path("raw.webm"), 0.0))
    monkeypatch.setattr(demo, "encode", lambda ffmpeg, source, lead_in, target: target.write_bytes(b"new"))
    monkeypatch.setattr(leak_scan, "scan", lambda transcript: (scan_problems, {}, set()))


def test_a_failed_demo_step_keeps_the_previous_media(media, monkeypatch):
    def fail(workspace):
        raise SystemExit("demo step failed")

    fake_recording(monkeypatch, scan_problems=[])
    monkeypatch.setattr(demo, "storyboard", fail)
    before = contents(media)

    with pytest.raises(SystemExit, match="demo step failed"):
        demo.main()

    assert contents(media) == before


def test_a_failed_leak_scan_keeps_the_previous_media(media, monkeypatch):
    fake_recording(monkeypatch, scan_problems=["docs: something local"])
    before = contents(media)

    assert demo.main() == 1

    assert contents(media) == before


def test_a_finished_capture_replaces_the_previous_media(media, monkeypatch):
    fake_recording(monkeypatch, scan_problems=[])

    assert demo.main() == 0

    assert set(contents(media).values()) == {b"new"}
    assert "screenshots/01-overview.png" not in contents(media)
