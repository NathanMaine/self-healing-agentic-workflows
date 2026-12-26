"""Scan the demo assets and docs for local identifiers and secrets.

The blocklist is built from this machine at run time and is never written to disk.
Findings name the category and location only, never the matched value.

    python scripts/demo/leak_scan.py
"""
from __future__ import annotations

import getpass
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TEXT_TARGETS = ("README.md", "docs", "examples", "scripts/demo")
BANNER = "real execution"  # harness.html shows it on every frame
MEDIA_SUFFIXES = {".png", ".gif", ".mp4", ".webm"}
PNG_CHUNKS_KEPT = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"}

PATTERNS = {
    "api key": r"\bsk-[A-Za-z0-9_-]{8,}",
    "github token": r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}",
    "hugging face token": r"\bhf_[A-Za-z0-9]{20,}",
    "google api key": r"AIza[0-9A-Za-z_-]{30,}",
    "slack token": r"xox[abprs]-[A-Za-z0-9-]{10,}",
    "aws access key": r"AKIA[0-9A-Z]{16}",
    "bearer token": r"Bearer\s+[A-Za-z0-9._~+/-]{16,}",
    "jwt": r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    # Includes the 100.64/10 range that VPN overlays use. A trailing full stop must not hide an address.
    "private network address": r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|"
                               r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?!\.?\d)",
    "private ipv6 address": r"(?<![0-9A-Fa-f:])(?:f[cd][0-9a-fA-F]{2}|fe80):[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4})+",
    "local home path": r"(?:/Users/|/home/|[A-Za-z]:\\{1,2}Users\\{1,2})[A-Za-z0-9._-]+",
    # RFC 2606 names are allowed; everything else that looks like an address is reported.
    "non-reserved email": r"[A-Za-z0-9._%+-]+@(?!(?:[A-Za-z0-9-]+\.)*(?:example\.(?:com|net|org)|example|test|invalid)(?![A-Za-z0-9-]|\.[A-Za-z0-9]))[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}",
}


def _git(*args: str, ok: tuple[int, ...] = (0,)) -> str:
    result = subprocess.run(["git", "--no-pager", *args], cwd=REPO, capture_output=True, text=True, timeout=30,
                            check=False)
    if result.returncode not in ok:
        raise RuntimeError(f"git {args[0]} failed, so the scan cannot be trusted: {result.stderr.strip()}")
    return result.stdout


def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
    except ImportError:
        return None
    return imageio_ffmpeg.get_ffmpeg_exe()


def local_identifiers() -> list[tuple[str, str]]:
    # git config exits 1 when a value is unset.
    name, email = (_git("config", key, ok=(0, 1)).strip() for key in ("user.name", "user.email"))
    host = socket.gethostname()
    values = [
        ("os user name", getpass.getuser()),
        ("home directory", str(Path.home())),
        ("hostname", host),
        ("short hostname", host.split(".")[0]),
        ("path above the repo", str(REPO.parent)),
        ("git user name", name),
        ("git user name without spaces", name.replace(" ", "")),
        ("git user email", email),
        ("git email local part", email.split("@")[0]),
    ]
    for env_file in REPO.glob(".env*"):
        for line in env_file.read_text(errors="replace").splitlines():
            key, sep, value = line.partition("=")
            if not sep or key.lstrip().startswith("#"):
                continue
            # With and without an inline comment, since either may be what leaked.
            for candidate in {value.strip(), value.split(" #")[0].strip()}:
                candidate = candidate.strip("\"'")
                if len(candidate) >= 6:
                    values.append(("value from an env file", candidate))
    return [(label, value) for label, value in values if value]


def build_blocklist() -> list[tuple[str, str]]:
    # Very short values would match ordinary words; report() says how many were left out.
    return [(label, value) for label, value in local_identifiers() if len(value) >= 4]


# A short user name also sits inside ordinary words, so these only count when they stand alone.
WHOLE_WORD = {"os user name", "git email local part"}


def _contains(lowered: str, label: str, value: str) -> bool:
    if label not in WHOLE_WORD:
        return value.lower() in lowered
    return re.search(rf"(?<![a-z0-9]){re.escape(value.lower())}(?![a-z0-9])", lowered) is not None


def find_leaks(text: str, blocklist: list[tuple[str, str]], min_match: int = 0) -> list[str]:
    lowered = text.lower()
    found = [label for label, value in blocklist if _contains(lowered, label, value)]
    found += [label for label, pattern in PATTERNS.items()
              if any(len(m[0]) >= min_match for m in re.finditer(pattern, text))]
    return found


def png_chunks(data: bytes):
    offset = 8
    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        yield data[offset + 4:offset + 8], data[offset:offset + 12 + length]
        offset += 12 + length


def strip_png(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[:8] + b"".join(raw for kind, raw in png_chunks(data) if kind in PNG_CHUNKS_KEPT))


def _printable_strings(data: bytes) -> str:
    return "\n".join(run.decode("ascii") for run in re.findall(rb"[\x20-\x7e]{6,}", data))


def _ocr(image: Path) -> str:
    return subprocess.run(
        ["tesseract", str(image), "stdout"], capture_output=True, text=True, timeout=120, check=True
    ).stdout


def _scan_media(path: Path, blocklist, problems: list[str], counts: dict, skipped: set[str]) -> None:
    data = path.read_bytes()
    where = str(path.relative_to(REPO))
    # Compressed data produces short accidental email-like matches, so patterns need 8 characters here.
    # Blocklist values still match exactly, and on-screen text is checked without this floor.
    found = find_leaks(_printable_strings(data), blocklist, min_match=8)
    problems += [f"{where}: {label} in binary strings" for label in found]
    counts["media files (binary strings)"] += 1
    if path.suffix == ".png":
        extra = {kind for kind, _ in png_chunks(data)} - PNG_CHUNKS_KEPT
        if extra:
            problems.append(f"{where}: unexpected PNG metadata chunks {sorted(extra)}")
    if path.suffix == ".gif" and b"\x21\xfe" in data[:2048]:
        problems.append(f"{where}: GIF comment block in header")
    if path.suffix in {".mp4", ".webm"} and not shutil.which("ffprobe"):
        skipped.add("video container tags (ffprobe not found)")
    elif path.suffix in {".mp4", ".webm"}:
        tags = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "default=nw=1", str(path)],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout
        # The MP4 container requires these; anything else is descriptive metadata.
        allowed = ("TAG:major_brand=", "TAG:minor_version=", "TAG:compatible_brands=", "TAG:language=und",
                   "TAG:handler_name=VideoHandler", "TAG:vendor_id=[0]")
        problems += [f"{where}: unexpected container tag {t.split('=')[0]}" for t in tags.splitlines()
                     if t and not t.startswith(allowed)]
        counts["video containers (ffprobe tags)"] += 1
    if not shutil.which("tesseract"):
        skipped.add("OCR of images and frames (tesseract not found)")
        return
    ffmpeg = find_ffmpeg()
    if path.suffix != ".png" and not ffmpeg:
        skipped.add("OCR of GIF and video frames (ffmpeg not found)")
        return
    with tempfile.TemporaryDirectory(prefix="platform-demo-ocr-") as tmp:
        if path.suffix == ".png":
            frames = [path]
        else:
            subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-vf", "fps=1/2,scale=1600:-2",
                            f"{tmp}/f%03d.png"], check=True, timeout=300)
            frames = sorted(Path(tmp).glob("f*.png"))
        read = "\n".join(_ocr(frame) for frame in frames)
        counts["images and frames (OCR)"] += len(frames)
    # The banner is on every frame, so not reading it means OCR saw nothing and proves nothing.
    if frames and BANNER not in read.lower():
        problems.append(f"{where}: OCR could not read the banner, so OCR coverage is not established")
    problems += [f"{where}: {label} in OCR text" for label in find_leaks(read, blocklist)]


def scan(transcript: str = "", skip: frozenset[Path] = frozenset()) -> tuple[list[str], dict, set[str]]:
    blocklist = build_blocklist()
    problems: list[str] = []
    skipped: set[str] = set()
    counts = {"text files": 0, "media files (binary strings)": 0, "video containers (ffprobe tags)": 0,
              "images and frames (OCR)": 0, "blocklist entries": len(blocklist), "patterns": len(PATTERNS),
              "identifiers too short to match": len(local_identifiers()) - len(blocklist)}
    for target in TEXT_TARGETS:
        root = REPO / target
        for path in ([root] if root.is_file() else sorted(root.rglob("*"))):
            if not path.is_file() or "__pycache__" in path.parts or path in skip:
                continue
            if path.suffix in MEDIA_SUFFIXES:
                _scan_media(path, blocklist, problems, counts, skipped)
            else:
                problems += [f"{path.relative_to(REPO)}: {label}" for label in find_leaks(path.read_text(), blocklist)]
                counts["text files"] += 1
    problems += [f"git diff: {label}" for label in find_leaks(_git("diff", "HEAD"), blocklist)]
    problems += [f"capture transcript: {label}" for label in find_leaks(transcript, blocklist)]
    if not counts["media files (binary strings)"]:
        problems.append("docs: no media files were found to scan")
    return problems, counts, skipped


def report(problems: list[str], counts: dict, skipped: set[str]) -> int:
    for key, value in counts.items():
        print(f"  {key}: {value}")
    for problem in problems:
        print(f"LEAK {problem}")
    for check in sorted(skipped):
        print(f"SKIPPED {check}")
    clean = "clean, but with skipped checks" if skipped else "clean"
    print(f"leak scan: {'FAILED' if problems else clean}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(report(*scan()))
