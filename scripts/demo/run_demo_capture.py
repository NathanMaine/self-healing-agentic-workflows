"""Run the real CLI against synthetic data and record it as screenshots, GIFs and an MP4.

Everything runs in a temporary directory with a minimal environment. The CLI has no server,
so no port is opened. The recording is made in docs/demo.partial/ and leak-scanned there. It replaces
the files in docs/demo/ only if the scan passes.

    pip install -e ".[dev]" -r scripts/demo/requirements.txt
    python -m playwright install chromium
    python scripts/demo/run_demo_capture.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import leak_scan

REPO = leak_scan.REPO
HARNESS = Path(__file__).with_name("harness.html")
OUT = REPO / "docs" / "demo"
TIMEOUT = 120
GIF_LIMIT, VIDEO_LIMIT = 8_000_000, 10_000_000
MEDIA = (("screenshots", "*.png"), ("gifs", "*.gif"), ("videos", "*.mp4"))
LOAD, VALIDATE, EXECUTE, WRITE, APPEND = range(5)
ALL_STAGES = [LOAD, VALIDATE, EXECUTE, WRITE, APPEND]

WORKFLOWS = {
    "acme-onboarding.yaml": """\
id: acme-onboarding
name: Acme onboarding (synthetic)
steps:
  - id: create-account
    name: Create account for alex.rivera@acme.example
  - id: notify-reviewer
    name: Notify reviewer Jordan Taylor
""",
    "acme-report.json": """\
{"id": "acme-report", "name": "Acme weekly report (synthetic)",
 "steps": [{"id": "collect-usage", "name": "Collect usage for demo_tok_000000"}]}
""",
    "duplicate-id.yaml": "id: acme-dup\nsteps:\n  - {id: notify, name: Email Alex}\n  - {id: notify, name: Email Jordan}\n",
    "duplicate-key.yaml": "id: acme-dup\nsteps:\n  - {id: first, name: Would be lost}\nsteps:\n  - {id: second, name: Would win}\n",
    "broken.yaml": "id: acme-broken\nsteps: [\n",
    "extra-keys.yaml": "id: acme-extra\nsteps:\n  - {id: sync, name: Sync records, retries: 3}\n",
    "alias-bomb.yaml": "\n".join(
        ["a0: &a0 [x,x,x,x,x,x,x,x,x,x]"]
        + [f"a{i}: &a{i} [{','.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 6)]
        + ["name: *a5", "steps: [{id: sync}]", ""]
    ),
    "latin1.yaml": "id: acme-latin1\nname: Caf\u00e9 sync\nsteps: [{id: sync}]\n".encode("latin-1"),
}


@dataclass
class Command:
    display: str
    lines: list[str]
    exit: int | None = None
    stages: list[int] = field(default_factory=list)
    note: str = ""


@dataclass
class Scene:
    slug: str
    title: str
    caption: str
    commands: list[Command]


class Workspace:
    """A throwaway directory in which the demo commands really run."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "workflows").mkdir()
        (root / "home").mkdir()
        (root / "tmp").mkdir()
        for name, text in WORKFLOWS.items():
            data = text if isinstance(text, bytes) else text.encode("utf-8")
            (root / "workflows" / name).write_bytes(data)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(root / "home"),
            "TMPDIR": str(root / "tmp"),
            "LANG": "en_US.UTF-8",
            "PYTHONPATH": str(REPO / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "CI": "1",
            "NO_UPDATE_NOTIFIER": "1",
            "COLUMNS": "100",
        }
        self.placeholders: dict[str, str] = {}

    def scrub(self, text: str) -> str:
        """Drop colour codes and local paths, and give run IDs, run file hashes and timestamps stable placeholders."""
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
        for path in (str(self.root.resolve()), str(self.root), str(REPO)):
            text = text.replace(path, ".")

        def placeholder(template: str):
            def sub(match: re.Match) -> str:
                seen = self.placeholders.setdefault(match[0], "")
                if not seen:
                    n = sum(1 for v in self.placeholders.values() if v.startswith(template[:8])) + 1
                    seen = self.placeholders[match[0]] = template.format(n)
                return seen

            return sub

        text = re.sub(r'(?<="run_file_sha256": ")[0-9a-f]{64}', placeholder("f" * 48 + "{:016d}"), text)
        text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}",
                      placeholder("00000000-0000-4000-8000-{:012d}"), text)
        return re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+\+00:00",
                      placeholder("2026-01-15T09:00:{:02d}+00:00"), text)

    def run(self, argv: list[str], display: str, *, expect: int = 0, must: str = "", cwd: Path | None = None,
            **kwargs) -> Command:
        result = subprocess.run(
            argv, cwd=cwd or self.root, env=self.env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=TIMEOUT, check=False,
        )
        if result.returncode != expect or must not in result.stdout:
            raise SystemExit(f"demo step {display!r}: wanted exit {expect} and {must!r}, "
                             f"got exit {result.returncode}:\n{self.scrub(result.stdout)}")
        return Command(display, self.scrub(result.stdout).splitlines(), **kwargs)

    def python(self, *args: str, expect: int = 0, **kwargs) -> Command:
        command = self.run([sys.executable, *args], "python " + " ".join(args), expect=expect, **kwargs)
        command.exit = expect
        return command

    def shaw(self, workflow: str, *, out: str = "out", must: str = "Evidence appended to", **kwargs) -> Command:
        return self.python("-m", "shaw", "run", "--workflow", f"workflows/{workflow}", "--out", out,
                           must=must, **kwargs)

    def cat(self, relative: str, **kwargs) -> Command:
        return self.run(["cat", relative], f"cat {self.scrub(relative)}", **kwargs)

    def listing(self, **kwargs) -> Command:
        command = self.run(["find", "out", "-type", "f"], "find out -type f | sort", **kwargs)
        command.lines.sort()  # after substitution, so the order matches the placeholders shown
        return command

    def runs(self) -> list[Path]:
        return sorted((self.root / "out" / "runs").glob("*.json"))

    def evidence(self) -> list[str]:
        return (self.root / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()


def check(condition: bool, claim: str) -> None:
    """Stop rather than record a caption over output that does not bear it out."""
    if not condition:
        raise SystemExit(f"demo claim not borne out: {claim}")


def storyboard(ws: Workspace) -> list[Scene]:
    """Run every command once, in order, and keep what it really printed."""
    scenes = [Scene(
        "overview", "shaw: a workflow runner with an auditable record",
        "One command loads a workflow, validates it, simulates it, then writes a run file and an evidence line.",
        [ws.python("-m", "shaw", "run", "--help", must="--workflow"),
         ws.cat("workflows/acme-onboarding.yaml", stages=[LOAD])],
    )]

    run = ws.shaw("acme-onboarding.yaml", stages=ALL_STAGES)
    scenes.append(Scene(
        "run-workflow", "Run a workflow",
        "Input: a YAML file. Output: one run file, one evidence line, and exit code 0.",
        [run, ws.listing(stages=[WRITE, APPEND])],
    ))

    check(len(ws.runs()) == 1 and len(ws.evidence()) == 1, "one run writes one run file and one evidence line")
    record = ws.runs()[0]
    data = json.loads(record.read_text(encoding="utf-8"))
    check([(e["status"], e["attempt"]) for e in data["events"]] == [("failure", 1), ("success", 2), ("success", 1)]
          and data["success"] is True and data["simulated"] is True, "a simulated failure is followed by recovery")
    scenes.append(Scene(
        "run-record", "The run record: a failure, then a recovery",
        "The first attempt of the first step is failed on purpose. The retry is recorded next to it.",
        [ws.cat(record.relative_to(ws.root).as_posix(), stages=[EXECUTE, WRITE])],
    ))

    second = ws.shaw("acme-report.json", stages=ALL_STAGES)
    check(len(ws.evidence()) == 2, "each run adds exactly one evidence line")
    scenes.append(Scene(
        "evidence-log", "JSON input and the append-only evidence log",
        "JSON workflows work the same way. Each run adds exactly one line to evidence.jsonl.",
        [second, ws.cat("out/evidence.jsonl", stages=[APPEND])],
    ))

    before = ws.runs(), ws.evidence()
    rejected = [
        ws.shaw("duplicate-id.yaml", expect=2, must="duplicate step id 'notify'", stages=[VALIDATE]),
        ws.shaw("duplicate-key.yaml", expect=2, must="duplicate key 'steps'", stages=[VALIDATE]),
        ws.shaw("broken.yaml", expect=2, must="not valid YAML", stages=[LOAD]),
        ws.shaw("latin1.yaml", expect=2, must="can't decode byte", stages=[LOAD]),
        ws.shaw("alias-bomb.yaml", expect=2, must="YAML aliases are not supported", stages=[LOAD],
                note="# a few hundred bytes of YAML aliases that stand for a million items"),
    ]
    check((ws.runs(), ws.evidence()) == before, "rejected files write nothing")
    scenes.append(Scene(
        "guardrails", "Validation guardrails",
        "Ambiguous, oversized or unreadable input is rejected with exit 2 and writes nothing. Ignored keys are reported.",
        [*rejected,
         ws.listing(note="# the five rejected files added nothing"),
         ws.shaw("extra-keys.yaml", must="ignoring unsupported keys: retries", stages=ALL_STAGES)],
    ))

    log = ws.root / "out" / "evidence.jsonl"
    fragment = '{"run_id": "interrupted-wri'
    with log.open("a", encoding="utf-8") as f:
        f.write(fragment)
    third = ws.shaw("acme-report.json", stages=ALL_STAGES)
    check(ws.evidence()[-2] == fragment and json.loads(ws.evidence()[-1])["workflow_id"] == "acme-report",
          "the half-written line stays apart from the next record")
    tail = ws.run(["tail", "-n", "3", "out/evidence.jsonl"], "tail -n 3 out/evidence.jsonl", stages=[APPEND])
    (ws.root / "blocked").write_text("a file where a directory is needed\n", encoding="utf-8")
    third.note = "# fault injection: a half-written line was left at the end of evidence.jsonl"
    scenes.append(Scene(
        "write-safety", "Recovering from a torn write, failing loudly on a bad one",
        "A new record never glues onto a half-written line. An unwritable output is an error, not a success.",
        [third, tail,
         ws.shaw("acme-onboarding.yaml", expect=2, out="blocked", must="cannot write artifacts", stages=[WRITE],
                 note="# 'blocked' is a regular file, so the output cannot be written")],
    ))

    scenes.append(Scene(
        "verification", "Verification",
        "The project test suite, then every artifact the demo produced.",
        [ws.python("-m", "pytest", "-q", "-p", "no:cacheprovider", must=" passed", cwd=REPO,
                   note="# run from the repository root"),
         ws.listing(stages=[WRITE, APPEND])],
    ))
    return scenes


def play(page, scene: Scene, position: str, blocklist, transcript: list[str]) -> None:
    page.evaluate("([t, c, n]) => scene(t, c, n)", [scene.title, scene.caption, position])
    page.wait_for_timeout(900)
    for command in scene.commands:
        page.evaluate("([s, bad]) => stage(s, bad)", [command.stages, command.exit == 2])
        if command.note:
            page.evaluate("t => note(t)", command.note)
        page.evaluate("prompt_()")
        for start in range(0, len(command.display), 4):
            page.evaluate("c => type_(c)", command.display[start:start + 4])
            page.wait_for_timeout(22)
        page.wait_for_timeout(250)
        page.evaluate("enter()")
        for line in command.lines:
            page.evaluate("l => output(l)", line)
            page.wait_for_timeout(25)
        if command.exit is not None:
            page.evaluate("c => exitCode(c)", command.exit)
        page.wait_for_timeout(700)
    # Every milestone: nothing local on screen, and nothing clipped out of the picture.
    text = page.evaluate("document.body.innerText")
    leaks = leak_scan.find_leaks(text, blocklist)
    if leaks:
        raise SystemExit(f"scene {scene.slug}: refusing to capture, found {leaks}")
    if page.evaluate("(() => { const t = document.getElementById('term'); return t.scrollHeight > t.clientHeight; })()"):
        raise SystemExit(f"scene {scene.slug}: output does not fit in the frame")
    transcript.append(text)
    page.wait_for_timeout(1500)


def record(browser, scenes: list[Scene], picks: list[int], video_dir: Path, blocklist,
           transcript: list[str], screenshots: Path | None = None) -> tuple[Path, float]:
    """Play the picked scenes in a fresh context. Returns the raw video and its blank lead-in."""
    context = browser.new_context(
        viewport={"width": 1280, "height": 720}, device_scale_factor=2, color_scheme="dark",
        record_video_dir=str(video_dir), record_video_size={"width": 1280, "height": 720},
    )
    opened = time.monotonic()
    page = context.new_page()
    page.goto(HARNESS.as_uri())
    page.evaluate("([t, c, n]) => scene(t, c, n)", [scenes[picks[0]].title, scenes[picks[0]].caption, ""])
    page.wait_for_timeout(200)
    lead_in = time.monotonic() - opened
    for index in picks:
        play(page, scenes[index], f"{index + 1} / {len(scenes)}", blocklist, transcript)
        if screenshots:
            shot = screenshots / f"{index + 1:02d}-{scenes[index].slug}.png"
            page.screenshot(path=str(shot))
            leak_scan.strip_png(shot)
    context.close()
    return Path(page.video.path()), lead_in


def encode(ffmpeg: str, source: Path, lead_in: float, target: Path) -> None:
    head = [ffmpeg, "-y", "-v", "error", "-ss", f"{lead_in:.2f}", "-i", str(source), "-an",
            "-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact"]
    if target.suffix == ".gif":
        palette = ("fps=12,scale=960:-2:flags=lanczos,split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
                   "[s1][p]paletteuse=dither=bayer:bayer_scale=5")
        body = ["-vf", palette, "-loop", "0", "-flags:v", "+bitexact"]
    else:
        # filter_units drops the SEI block in which x264 records its build and settings.
        body = ["-c:v", "libx264", "-preset", "slow", "-crf", "23", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", "-flags:v", "+bitexact", "-bsf:v", "filter_units=remove_types=6",
                "-metadata:s:v", "encoder="]
    subprocess.run([*head, *body, str(target)], check=True, timeout=600)
    limit = GIF_LIMIT if target.suffix == ".gif" else VIDEO_LIMIT
    if target.stat().st_size >= limit:
        raise SystemExit(f"{target.name} is {target.stat().st_size} bytes, over the {limit} limit")


def capture(ffmpeg: str, out: Path) -> int:
    """Record the demo into out and leak-scan it. Returns the scan status."""
    # Imported here so that the tests can load this module without Playwright installed.
    from playwright.sync_api import sync_playwright

    blocklist = leak_scan.build_blocklist()
    screenshots, gifs, videos = (out / folder for folder, _ in MEDIA)
    for folder in (screenshots, gifs, videos):
        folder.mkdir(parents=True)

    transcript: list[str] = []
    with tempfile.TemporaryDirectory(prefix="platform-demo-") as tmp:
        root = Path(tmp)
        (root / "workspace").mkdir()
        scenes = storyboard(Workspace(root / "workspace"))
        slugs = [scene.slug for scene in scenes]
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                hero = record(browser, scenes, list(range(len(scenes))), root / "video", blocklist,
                              transcript, screenshots)
                clips = {
                    name: record(browser, scenes, [slugs.index(slug)], root / "video", blocklist, transcript)
                    for name, slug in (("02-validation-guardrails", "guardrails"), ("03-write-safety", "write-safety"))
                }
            finally:
                browser.close()
        encode(ffmpeg, *hero, videos / "01-hero-walkthrough.mp4")
        for name, clip in {"01-hero-walkthrough": hero, **clips}.items():
            encode(ffmpeg, *clip, gifs / f"{name}.gif")

    for path in sorted(out.rglob("*.*")):
        print(f"{path.stat().st_size:>10,}  {(OUT / path.relative_to(out)).relative_to(REPO)}")
    # The files being replaced are left out: a problem in one must not block the recording that fixes it.
    replaced = frozenset(path for folder, pattern in MEDIA for path in (OUT / folder).glob(pattern))
    return leak_scan.report(*leak_scan.scan("\n".join(transcript), skip=replaced))


def publish(staging: Path) -> None:
    """Move a finished recording over the previous one. Each file is replaced in one step."""
    if not all(any((staging / folder).glob(pattern)) for folder, pattern in MEDIA):
        raise SystemExit("the recording is incomplete: docs/demo/ was left as it was")
    fresh = {path.relative_to(staging) for path in staging.rglob("*") if path.is_file()}
    for relative in fresh:
        (OUT / relative).parent.mkdir(parents=True, exist_ok=True)
        (staging / relative).replace(OUT / relative)
    for folder, pattern in MEDIA:
        for old in (OUT / folder).glob(pattern):
            if old.relative_to(OUT) not in fresh:
                old.unlink()


def main() -> int:
    ffmpeg = leak_scan.find_ffmpeg()
    if not ffmpeg:
        raise SystemExit("ffmpeg is required: install it, or `pip install imageio-ffmpeg`")
    # Record beside docs/demo/ and change nothing there until the scan passes, because a process that
    # is terminated or killed cannot clean up after itself.
    staging = OUT.with_name(OUT.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)  # left by a run that was killed
    try:
        status = capture(ffmpeg, staging)
        if status == 0:
            publish(staging)
        else:
            print("the scan failed: docs/demo/ was left as it was")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return status


if __name__ == "__main__":
    sys.exit(main())
