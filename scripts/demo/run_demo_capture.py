"""Run real workflows on made-up data and record it as screenshots, GIFs and an MP4.

Every command shown is really run, in a temporary copy of examples/orders-report with a minimal environment.
IDs, hashes and times are the real ones; only local paths are shortened. The recording is made in docs/demo.partial/ and leak-scanned there. It replaces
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
EXAMPLE = REPO / "examples" / "orders-report"
HARNESS = Path(__file__).with_name("harness.html")
OUT = REPO / "docs" / "demo"
TIMEOUT = 120
GIF_LIMIT, VIDEO_LIMIT = 8_000_000, 10_000_000
MEDIA = (("screenshots", "*.png"), ("gifs", "*.gif"), ("videos", "*.mp4"))
LOAD, VALIDATE, EXECUTE, WRITE, APPEND = range(5)
ALL_STAGES = [LOAD, VALIDATE, EXECUTE, WRITE, APPEND]

# Rejected before anything runs. The good first step would leave a file behind if it ran.
WORKFLOWS = {
    "bad-last-step.yaml": "steps:\n  - {id: first, run: [touch, first-step-ran.txt]}\n  - {id: last, run: rm -rf data}\n",
    "duplicate-key.yaml": "steps:\n  - {id: a, run: [echo, shown], run: [echo, hidden]}\n",
    "misspelled.yaml": "steps:\n  - {id: a, run: [echo, hi], max_attemps: 3}\n",
    "octal.yaml": "steps:\n  - {id: a, run: [echo, hi], timeout_s: 010}\n",
    "alias.yaml": "steps:\n  - {id: a, run: &cmd [echo, hi]}\n  - {id: b, run: *cmd}\n",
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
        shutil.copytree(EXAMPLE, root, dirs_exist_ok=True)
        for folder in ("inbox", "published", "rejected"):
            (root / folder).mkdir()
        (root / "home").mkdir()
        (root / "tmp").mkdir()
        for name, text in WORKFLOWS.items():
            (root / "rejected" / name).write_text(text, encoding="utf-8")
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

    def scrub(self, text: str) -> str:
        """Drop colour codes and local paths."""
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
        for path in (str(self.root.resolve()), str(self.root), str(REPO)):
            text = text.replace(path, ".")
        return text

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
        return self.python("-m", "shaw", "run", "--workflow", workflow, "--out", out, must=must, **kwargs)

    def show(self, *argv: str, **kwargs) -> Command:
        return self.run(list(argv), " ".join(argv), **kwargs)

    def runs(self) -> list[Path]:
        """Oldest first."""
        return sorted((self.root / "out" / "runs").glob("*.json"), key=lambda path: path.stat().st_mtime_ns)

    def last(self) -> dict:
        return json.loads(self.runs()[-1].read_text(encoding="utf-8"))

    def evidence(self) -> list[str]:
        return (self.root / "out" / "evidence.jsonl").read_text(encoding="utf-8").splitlines()


def check(condition: bool, claim: str) -> None:
    """Stop rather than record a caption over output that does not bear it out."""
    if not condition:
        raise SystemExit(f"demo claim not borne out: {claim}")


def storyboard(ws: Workspace) -> list[Scene]:
    """Run every command once, in order, and keep what it really printed."""
    scenes = [Scene(
        "overview", "A workflow of real commands",
        "Each step names a program to run. The first may be tried up to 8 times, because its input arrives late.",
        [ws.python("-m", "shaw", "run", "--help", must="--workflow"), ws.show("cat", "workflow.yaml", stages=[LOAD])],
    )]

    published = ws.root / "published" / "report.txt"
    before = ws.show("ls", "inbox", "published", note="# both folders are empty: nothing delivered, nothing published")
    check(not published.exists() and not list((ws.root / "inbox").iterdir()), "both folders start empty")
    late = "sleep 2; cp orders.csv inbox/orders.csv"
    delivery = subprocess.Popen(["sh", "-c", late], cwd=ws.root, env=ws.env)
    run = ws.shaw("workflow.yaml", stages=ALL_STAGES)
    check(delivery.wait(TIMEOUT) == 0, "the orders are delivered")
    attempts = [(event["step_id"], event["status"]) for event in ws.last()["events"]]
    failures = attempts.count(("collect", "failure"))
    check(failures > 0 and attempts[failures:] == [(step, "success") for step in ("collect", "build", "publish")]
          and ws.last()["simulated"] is False, "real failures are followed by a real recovery")
    check(published.read_text(encoding="utf-8").endswith("220.00\n"), "the report adds up the delivered orders")
    scenes.append(Scene(
        "self-healing-run", "A real failure that heals",
        "The orders arrive while the run is under way. cp really fails until they do, and is tried again.",
        [before, Command(f"({late}) &", [], note="# another process delivers the file about 2 seconds from now"), run,
         ws.python("show_run.py", stages=[EXECUTE]),
         ws.show("cat", "published/report.txt", note="# made by the commands in the workflow")],
    ))

    [journal] = (ws.root / "out" / "runs").glob("*.journal.jsonl")
    entries = [json.loads(line)["event"] for line in journal.read_text(encoding="utf-8").splitlines()]
    check(entries[0] == "run_started" and entries[-1] == "run_finished", "the journal covers the whole run")
    scenes.append(Scene(
        "journal", "The journal: written as it happens",
        "One line is flushed to disk before and after every attempt, so even a run that is cut short leaves a trace.",
        [ws.show("cat", journal.relative_to(ws.root).as_posix(), stages=[EXECUTE, WRITE])],
    ))

    record = ws.runs()[0]
    [line] = map(json.loads, ws.evidence())
    hashes = [ws.show("shasum", "-a", "256", path) for path in ("workflow.yaml", record.relative_to(ws.root).as_posix())]
    check([command.lines[0].split()[0] for command in hashes] == [line["input_sha256"], line["run_file_sha256"]],
          "the evidence line names the exact input and run file")
    hashes[0].note = "# an independent tool gives the same two hashes: input_sha256, then run_file_sha256"
    scenes.append(Scene(
        "evidence", "Checking the evidence with another tool",
        "Each run adds one line to evidence.jsonl. It names the input and the run file by SHA-256.",
        [ws.show("cat", "out/evidence.jsonl", stages=[APPEND]), *hashes],
    ))

    report = published.read_bytes()
    damage = ws.show("cp", "orders-damaged.csv", "inbox/orders.csv", note="# this delivery has a word where an amount belongs")
    run = ws.shaw("workflow.yaml", expect=1, must="step 'build' failed", stages=ALL_STAGES)
    check(ws.last()["events"][-1]["status"] == "skipped" and published.read_bytes() == report,
          "publish is skipped and the published report is unchanged")
    scenes.append(Scene(
        "stopped-run", "A failure that must not heal",
        "Damaged data stops the run with exit 1. The publish step is skipped, so the good report stays in place.",
        [damage, run, ws.python("show_run.py", stages=[EXECUTE]),
         ws.show("cat", "published/report.txt", note="# still the report from the good run")],
    ))

    slow = ws.show("cat", "too-slow.yaml", stages=[LOAD])
    run = ws.shaw("too-slow.yaml", expect=1, must="step 'wait-forever' failed", stages=ALL_STAGES)
    check(ws.last()["events"][0]["reason"] == "timeout", "the time limit ends the command")
    scenes.append(Scene(
        "time-limit", "A command that never ends",
        "The time limit stops the command and the helper it left in the background.",
        [slow, run, ws.python("show_run.py", stages=[EXECUTE]),
         ws.run(["pgrep", "-f", "sleep 31536"], "pgrep -f 'sleep 31536'", expect=1, exit=1,
                note="# exit 1 from pgrep means that no such process is left")],
    ))

    known = ws.runs(), ws.evidence()
    rejected = [ws.shaw(f"rejected/{name}", expect=2, must=message, stages=[VALIDATE]) for name, message in (
        ("bad-last-step.yaml", "step 2 'run' must be a list of strings"),
        ("duplicate-key.yaml", "duplicate key 'run'"),
        ("misspelled.yaml", "unsupported key 'max_attemps'"),
        ("octal.yaml", "plain decimal digits"),
        ("alias.yaml", "YAML aliases are not supported"),
    )]
    check((ws.runs(), ws.evidence()) == known and not (ws.root / "first-step-ran.txt").exists(),
          "rejected files run nothing and write nothing")
    unwritable = ws.root / "blocked"
    unwritable.write_text("a file where a folder is needed\n", encoding="utf-8")
    scenes.append(Scene(
        "guardrails", "Nothing runs unless everything is right",
        "The whole file is checked, and the output folder tried, before the first command. Exit 2 means nothing was run.",
        [ws.show("cat", "rejected/bad-last-step.yaml", stages=[LOAD], note="# the first step is fine, the last is not"),
         *rejected,
         ws.shaw("workflow.yaml", expect=2, out="blocked", must="nothing was run", stages=[WRITE],
                 note="# 'blocked' is a regular file, so the run could not be recorded"),
         ws.run(["ls", "first-step-ran.txt"], "ls first-step-ran.txt", expect=1 if sys.platform == "darwin" else 2, must="No such file",
                note="# the good first step was not run either")],
    ))

    scenes.append(Scene(
        "verification", "Verification",
        "The project test suite, then every record the demo produced.",
        [ws.python("-m", "pytest", "-q", "-p", "no:cacheprovider", must=" passed", cwd=REPO,
                   note="# run from the repository root"),
         ws.show("find", "out", "-type", "f", stages=[WRITE, APPEND])],
    ))
    return scenes


def play(page, scene: Scene, position: str, blocklist, transcript: list[str]) -> None:
    page.evaluate("([t, c, n]) => scene(t, c, n)", [scene.title, scene.caption, position])
    page.wait_for_timeout(900)
    for command in scene.commands:
        page.evaluate("([s, bad]) => stage(s, bad)", [command.stages, bool(command.exit)])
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
                    for name, slug in (("02-self-healing-run", "self-healing-run"), ("03-stopped-run", "stopped-run"),
                                       ("04-time-limit", "time-limit"), ("05-guardrails", "guardrails"))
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
