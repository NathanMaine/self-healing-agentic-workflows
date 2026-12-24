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

    def record(browser, scenes, picks, video_dir, blocklist, transcript, screenshots=None):
        if screenshots:
            (screenshots / "02-new.png").write_bytes(b"new")
        return Path("raw.webm"), 0.0

    monkeypatch.setattr(demo, "record", record)
    monkeypatch.setattr(demo, "encode", lambda ffmpeg, source, lead_in, target: target.write_bytes(b"new"))
    monkeypatch.setattr(leak_scan, "scan", lambda transcript, **kwargs: (scan_problems, {}, set()))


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


def test_nothing_is_removed_until_the_new_recording_has_passed_the_scan(media, monkeypatch):
    # A terminated or killed process runs no cleanup, so the old files have to stay put until the end.
    fake_recording(monkeypatch, scan_problems=[])
    at_scan_time = []

    def scan(transcript, **kwargs):
        at_scan_time.append(contents(media))
        return [], {}, set()

    monkeypatch.setattr(leak_scan, "scan", scan)
    before = contents(media)

    assert demo.main() == 0

    assert at_scan_time == [before]


def test_leftovers_of_a_killed_capture_are_not_published(media, monkeypatch):
    fake_recording(monkeypatch, scan_problems=[])
    leftover = media.parent / "demo.partial" / "gifs" / "half-written.gif"
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"half")

    assert demo.main() == 0

    assert "gifs/half-written.gif" not in contents(media)
    assert [path.name for path in media.parent.iterdir()] == ["demo"]


def test_the_scan_judges_the_new_recording_not_the_one_it_replaces(media, monkeypatch):
    real_scan = leak_scan.scan
    fake_recording(monkeypatch, scan_problems=[])
    monkeypatch.setattr(leak_scan, "scan", real_scan)
    monkeypatch.setattr(leak_scan, "REPO", media.parents[1])
    monkeypatch.setattr(leak_scan, "_git", lambda *args, **kwargs: "")
    monkeypatch.setattr(leak_scan.shutil, "which", lambda name: None)  # no OCR or ffprobe on fake files
    # Assembled here so that this file does not itself look like a leak.
    (media / "gifs" / "01-hero-walkthrough.gif").write_bytes(("/Us" + "ers/somebody/notes").encode())

    assert demo.main() == 0

    assert (media / "gifs" / "01-hero-walkthrough.gif").read_bytes() == b"new"


@pytest.mark.parametrize("name", ["notes.md", "videos/old-take.webm", "gifs/sub/extra.gif"])
def test_a_leak_in_a_file_that_is_not_replaced_still_fails_the_scan(media, monkeypatch, name):
    real_scan = leak_scan.scan
    fake_recording(monkeypatch, scan_problems=[])
    monkeypatch.setattr(leak_scan, "scan", real_scan)
    monkeypatch.setattr(leak_scan, "REPO", media.parents[1])
    monkeypatch.setattr(leak_scan, "_git", lambda *args, **kwargs: "")
    monkeypatch.setattr(leak_scan.shutil, "which", lambda name: None)
    (media / name).parent.mkdir(parents=True, exist_ok=True)
    (media / name).write_bytes(("/Us" + "ers/somebody/notes").encode())

    assert demo.main() == 1


def test_a_recording_with_missing_files_does_not_replace_anything(media, monkeypatch):
    # Such as a second capture clearing the shared folder while this one was still scanning.
    fake_recording(monkeypatch, scan_problems=[])

    def scan(transcript, **kwargs):
        demo.shutil.rmtree(media.parent / "demo.partial")
        return [], {}, set()

    monkeypatch.setattr(leak_scan, "scan", scan)
    before = contents(media)

    with pytest.raises(SystemExit, match="incomplete"):
        demo.main()

    assert contents(media) == before


@pytest.mark.parametrize("missing", ["screenshots", "gifs", "videos"])
def test_one_missing_kind_of_media_stops_publishing(media, missing):
    staging = media.parent / "demo.partial"
    for name in MEDIA:
        (staging / name).parent.mkdir(parents=True, exist_ok=True)
        if not name.startswith(missing):
            (staging / name).write_bytes(b"new")
    before = contents(media)

    with pytest.raises(SystemExit, match="incomplete"):
        demo.publish(staging)

    assert contents(media) == before


def test_local_paths_are_removed_from_what_is_shown(tmp_path):
    workspace = demo.Workspace(tmp_path)

    shown = workspace.scrub(f"{tmp_path}/out and {tmp_path.resolve()}/out and {demo.REPO}/src")

    assert shown == "./out and ./out and ./src"


class FakePage:
    """Stands in for a browser page: what is on screen, and whether it overflows the frame."""

    def __init__(self, on_screen, clipped=False):
        self.on_screen, self.clipped = on_screen, clipped

    def evaluate(self, script, argument=None):
        if script == "document.body.innerText":
            return self.on_screen
        return self.clipped if "scrollHeight" in script else None

    def wait_for_timeout(self, milliseconds):
        pass


@pytest.mark.parametrize(
    ("page", "complaint"),
    [
        (FakePage("saved to /Us" + "ers/somebody/out"), "refusing to capture"),
        (FakePage("all fine", clipped=True), "does not fit"),
    ],
    ids=["leak-on-screen", "clipped-output"],
)
def test_a_scene_that_must_not_be_recorded_stops_the_capture(page, complaint):
    transcript = []

    with pytest.raises(SystemExit, match=complaint):
        demo.play(page, demo.Scene("s", "t", "c", []), "1 / 1", [], transcript)

    assert transcript == []


def test_a_clean_scene_joins_the_transcript():
    transcript = []

    demo.play(FakePage("all fine"), demo.Scene("s", "t", "c", []), "1 / 1", [], transcript)

    assert transcript == ["all fine"]


def test_scrub_gives_the_run_file_hash_a_stable_placeholder(tmp_path):
    # It differs on every run. The input hash does not, so it stays as recorded.
    workspace = demo.Workspace(tmp_path)
    line = '{{"input_sha256": "{}", "run_file_sha256": "{}"}}'

    first = workspace.scrub(line.format("a" * 64, "b" * 64))
    second = workspace.scrub(line.format("a" * 64, "c" * 64))

    assert first == line.format("a" * 64, "f" * 48 + "0" * 15 + "1")
    assert second == line.format("a" * 64, "f" * 48 + "0" * 15 + "2")
