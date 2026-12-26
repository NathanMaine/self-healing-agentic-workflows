"""The leak scan decides whether recorded media is published, so its checks are tested here.

Every sample is assembled at run time, so that the scan of the diff does not report this file.
"""
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1] / "scripts" / "demo"))

import leak_scan

SECRETS = {
    "api key": "sk-" + "a1" * 12,
    "github token": "ghp_" + "b2" * 15,
    "hugging face token": "hf_" + "c3" * 12,
    "google api key": "AIza" + "d4" * 17,
    "slack token": "xoxb-" + "1234567890-abc",
    "aws access key": "AKIA" + "E5F6" * 4,
    "bearer token": "Bearer " + "f7g8" * 5,
    "jwt": ".".join(["eyJ" + "h9" * 6, "eyJ" + "i0" * 6, "sig" * 4]),
    "private key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "private network address": "192." + "168.1.20",
    "private ipv6 address": "fd12:" + "3456:789a::1",
    "local home path": "/Us" + "ers/somebody",
    "non-reserved email": "someone@" + "corp.io",
}


def test_every_pattern_has_a_sample():
    assert set(SECRETS) == set(leak_scan.PATTERNS)


@pytest.mark.parametrize("label", sorted(SECRETS))
def test_each_kind_of_secret_is_found(label):
    assert label in leak_scan.find_leaks(f"before {SECRETS[label]} after", [])


@pytest.mark.parametrize(
    ("label", "sample"),
    [
        ("github token", "github_" + "pat_" + "j1" * 11),
        ("private network address", "10." + "0.0.7."),  # a full stop must not hide it
        ("private network address", "172." + "16.0.1"),
        ("private network address", "172." + "31.255.1"),
        ("private network address", "100." + "64.0.1"),
        ("private network address", "100." + "127.0.1"),
        ("private ipv6 address", "fe80" + "::1:2"),
        ("local home path", "/ho" + "me/somebody"),
        ("local home path", "C:\\Us" + "ers\\somebody"),
    ],
)
def test_other_forms_are_found(label, sample):
    assert label in leak_scan.find_leaks(sample, [])


@pytest.mark.parametrize(
    "text",
    ["8.8.8.8", "172.32.0.1", "100.63.0.1", "alex@acme.example", "reviewer@example.com", "sk-short",
     "task-manager-settings", "demo_tok_000000"],
)
def test_public_and_synthetic_values_are_not_reported(text):
    assert leak_scan.find_leaks(text, []) == []


def test_a_local_identifier_is_found_whatever_its_case():
    assert leak_scan.find_leaks("built on MyHost today", [("hostname", "myhost")]) == ["hostname"]


def test_a_short_user_name_only_counts_as_a_whole_word():
    blocklist = [("os user name", "sam")]

    assert leak_scan.find_leaks("a sample", blocklist) == []
    assert leak_scan.find_leaks("owner: Sam.", blocklist) == ["os user name"]


def test_values_from_env_files_join_the_blocklist(tmp_path, monkeypatch):
    (tmp_path / ".env.local").write_text(
        'KEY=first-secret-value # note\n# OLD=commented-value\nOTHER="second-secret-value"\nTINY=abc\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(leak_scan, "REPO", tmp_path)
    monkeypatch.setattr(leak_scan, "_git", lambda *args, **kwargs: "")

    values = [value for label, value in leak_scan.build_blocklist() if label == "value from an env file"]

    assert {"first-secret-value", "second-secret-value"} <= set(values)
    assert "commented-value" not in values
    assert "abc" not in values


def chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def png(*extra):
    header = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
    pixels = chunk(b"IDAT", zlib.compress(b"\x00\x00"))
    return b"\x89PNG\r\n\x1a\n" + header + b"".join(extra) + pixels + chunk(b"IEND", b"")


def test_stripping_a_png_removes_its_metadata(tmp_path):
    image = tmp_path / "shot.png"
    image.write_bytes(png(chunk(b"tEXt", b"Author\x00somebody")))

    leak_scan.strip_png(image)

    assert image.read_bytes() == png()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A small git checkout with one clean image, scanned without OCR."""
    # Under a git hook, GIT_DIR points at the real repository, and the commands below would commit into it.
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)  # no hooks or signing from this machine
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "shot.png").write_bytes(png())
    (tmp_path / "notes.txt").write_text("nothing here\n", encoding="utf-8")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=Demo", "-c", "user.email=demo@example.com"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "start"]):
        subprocess.run([*git, *args], check=True, capture_output=True, timeout=30)
    monkeypatch.setattr(leak_scan, "REPO", tmp_path)
    monkeypatch.setattr(leak_scan, "local_identifiers", lambda: [("hostname", "build-box-7")])
    real_which = leak_scan.shutil.which
    monkeypatch.setattr(leak_scan.shutil, "which", lambda name: None if name != "git" else real_which(name))
    return tmp_path


def test_a_clean_checkout_passes(repo):
    assert leak_scan.scan()[0] == []


def test_uncommitted_changes_are_scanned(repo):
    (repo / "notes.txt").write_text(SECRETS["api key"] + "\n", encoding="utf-8")

    assert leak_scan.scan()[0] == ["git diff: api key"]


def test_the_capture_transcript_is_scanned(repo):
    assert leak_scan.scan("on build-box-7")[0] == ["capture transcript: hostname"]


def test_documents_and_the_bytes_of_media_are_scanned(repo):
    (repo / "docs" / "page.md").write_text(SECRETS["aws access key"], encoding="utf-8")
    (repo / "docs" / "clip.gif").write_bytes(b"GIF89a\x00" + SECRETS["github token"].encode() + b"\x00")

    assert leak_scan.scan()[0] == ["docs/clip.gif: github token in binary strings", "docs/page.md: aws access key"]


def test_png_metadata_is_reported(repo):
    (repo / "docs" / "shot.png").write_bytes(png(chunk(b"tIME", bytes(7))))

    assert leak_scan.scan()[0] == ["docs/shot.png: unexpected PNG metadata chunks [b'tIME']"]


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in tools are shell scripts")


@pytest.fixture
def tools(repo, tmp_path_factory, monkeypatch):
    """Stand-ins for tesseract, ffprobe and ffmpeg that say whatever a test sets."""
    folder = tmp_path_factory.mktemp("tools")
    scripts = {
        "tesseract": 'printf "%s" "$FAKE_OCR"',
        "ffprobe": 'printf "%s\\n" "$FAKE_TAGS"',
        "ffmpeg": 'for last; do :; done; : > "${last%/*}/f001.png"',
    }
    for name, body in scripts.items():
        (folder / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_OCR", "REAL EXECUTION")
    monkeypatch.setenv("FAKE_TAGS", "TAG:major_brand=isom")
    monkeypatch.setattr(leak_scan.shutil, "which", lambda name: str(folder / name) if name in scripts else None)


@posix_only
def test_text_read_from_an_image_is_scanned(repo, tools, monkeypatch):
    monkeypatch.setenv("FAKE_OCR", "REAL EXECUTION run on build-box-7")

    assert leak_scan.scan()[0] == ["docs/shot.png: hostname in OCR text"]


@posix_only
def test_frames_taken_from_a_recording_are_scanned(repo, tools, monkeypatch):
    (repo / "docs" / "shot.png").unlink()
    (repo / "docs" / "clip.gif").write_bytes(b"GIF89a\x00")
    monkeypatch.setenv("FAKE_OCR", "REAL EXECUTION run on build-box-7")

    assert leak_scan.scan()[0] == ["docs/clip.gif: hostname in OCR text"]


@posix_only
def test_an_image_without_the_banner_does_not_count_as_read(repo, tools, monkeypatch):
    monkeypatch.setenv("FAKE_OCR", "")

    [problem] = leak_scan.scan()[0]

    assert "OCR could not read the banner" in problem


@posix_only
def test_descriptive_video_tags_are_reported(repo, tools, monkeypatch):
    (repo / "docs" / "clip.mp4").write_bytes(b"\x00" * 8)
    monkeypatch.setenv("FAKE_TAGS", "TAG:major_brand=isom\nTAG:comment=hello")

    assert leak_scan.scan()[0] == ["docs/clip.mp4: unexpected container tag TAG:comment"]


def test_a_gif_comment_is_reported(repo):
    (repo / "docs" / "clip.gif").write_bytes(b"GIF89a\x21\xfe\x00")

    assert leak_scan.scan()[0] == ["docs/clip.gif: GIF comment block in header"]


def test_a_scan_that_finds_no_media_fails(repo):
    (repo / "docs" / "shot.png").unlink()

    assert leak_scan.scan()[0] == ["docs: no media files were found to scan"]


def test_checks_that_could_not_run_are_said_out_loud(repo, capsys):
    (repo / "docs" / "clip.mp4").write_bytes(b"\x00" * 8)

    assert leak_scan.report(*leak_scan.scan()) == 0

    printed = capsys.readouterr().out
    assert "SKIPPED OCR of images and frames" in printed
    assert "SKIPPED video container tags" in printed
    assert "leak scan: clean, but with skipped checks" in printed


def test_a_finding_fails_the_report(capsys):
    assert leak_scan.report(["somewhere: api key"], {}, set()) == 1

    assert "LEAK somewhere: api key" in capsys.readouterr().out


def test_a_scan_that_cannot_read_the_diff_stops(repo, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(repo / "not-there"))

    with pytest.raises(RuntimeError, match="cannot be trusted"):
        leak_scan.scan()


def test_this_machine_and_its_git_identity_are_blocked(monkeypatch):
    identity = {"user.name": "Casey Example", "user.email": "casey.e@example.com"}
    monkeypatch.setattr(leak_scan, "_git", lambda *args, **kwargs: identity[args[1]] + "\n")

    values = [value for _, value in leak_scan.build_blocklist()]

    assert {"Casey Example", "CaseyExample", "casey.e@example.com", "casey.e"} <= set(values)
    assert str(Path.home()) in values
    assert leak_scan.socket.gethostname() in values or len(leak_scan.socket.gethostname()) < 4
