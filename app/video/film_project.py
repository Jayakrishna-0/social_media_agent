"""One motion-graphics film project on disk, and the local renders (Node + headless Chrome + ffmpeg).

Ported from the Fyndo content-engine (engine/render.py). Layout of ``video_runs/<execution_id>/``:

    film/                Claude Code's working folder (its cwd)
      lib/               runtime from the saas-launch-motion skill (mg.js, gsap, fonts) - read-only
      icons/             real app icons the film may use
      _example_film.html the skill's template, kept as a worked example
      film_<aspect>.html what Claude writes
      stills/            contact sheets from previews
    out/video_<aspect>.mp4
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from app.config import Settings
from app.video import tts
from app.utils.logger import get_logger

log = get_logger(__name__)

ASPECTS: dict[str, tuple[int, int]] = {"16x9": (1920, 1080), "9x16": (1080, 1920), "1x1": (1080, 1080)}
MUSIC_SUFFIXES = {".mp3", ".wav", ".m4a"}


class RenderError(Exception):
    pass


def _node() -> str:
    return shutil.which("node") or "node"


def _tail(text: str, n: int = 40) -> str:
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip("\r").startswith("frame")]
    return "\n".join(lines[-n:])


def _kill_tree(p: subprocess.Popen) -> None:
    """Stop a render and everything it started (node launches headless Chrome and ffmpeg)."""
    if p.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        p.kill()


def _first_error_line(text: str, limit: int = 160) -> str:
    """The line of a Node failure that says what went wrong (not the tail of its process dump)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in lines:
        low = ln.lower()
        if "error" in low or "not found" in low or "cannot" in low or "404" in low:
            return ln[:limit]
    return (lines[0] if lines else "unknown error")[:limit]


def _run(
    cmd: list[str], cwd: Path, timeout: float,
    procs: Optional[set] = None, on_line: Optional[Callable[[str], None]] = None,
) -> str:
    """Run a tool to completion, streaming its output (for progress) and killable via ``procs``."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}  # vo.py prints the narration text
    try:
        # stdin=DEVNULL: ffmpeg (started by the renderer) otherwise reads an inherited pipe and can hang forever
        p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", env=env)
    except FileNotFoundError as exc:
        raise RenderError(f"{cmd[0]} not found: install it and make sure it is on PATH") from exc
    timed_out = threading.Event()

    def on_timeout() -> None:
        timed_out.set()
        _kill_tree(p)

    timer = threading.Timer(timeout, on_timeout)
    timer.daemon = True
    timer.start()
    if procs is not None:
        procs.add(p)
    lines: list[str] = []
    try:
        for line in p.stdout:  # the renderer ends progress lines with \r: split those too
            for part in line.replace("\r", "\n").splitlines():
                lines.append(part)
                if on_line is not None:
                    on_line(part)
        p.wait()
    finally:
        timer.cancel()
        if procs is not None:
            procs.discard(p)
    out = "\n".join(lines)
    if timed_out.is_set():
        raise RenderError(f"timed out after {timeout:.0f}s")
    # "[page error]" / "[console]" lines are JavaScript errors in the film: treat them as failures.
    js_errors = [ln for ln in lines if ln.startswith(("[page error]", "[console]"))]
    if p.returncode != 0 or js_errors:
        raise RenderError(_tail(out, 60))
    return out


class _RenderProgress:
    """Log "frame N/M" renderer output every 20 %, so a long render visibly moves in the server log."""

    def __init__(self, label: str):
        self.label, self.next_pct, self.started = label, 20, time.monotonic()

    def __call__(self, line: str) -> None:
        m = re.search(r"frame (\d+)/(\d+)", line)
        if not m or not int(m.group(2)):
            return
        pct = 100 * int(m.group(1)) // int(m.group(2))
        if pct >= self.next_pct:
            log.info("  %s: %d%% (frame %s/%s, %.0f s)", self.label, pct, m.group(1), m.group(2), time.monotonic() - self.started)
            self.next_pct = (pct // 20 + 1) * 20


def probe_seconds(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out)


def _shrink(src: Path, dst: Path, width: int = 1600) -> None:
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-vf", f"scale='min({width},iw)':-2", "-q:v", "4", str(dst)],
        check=True,
    )


class FilmProject:
    def __init__(self, settings: Settings, run_id: str, aspect: str, style: str = "launch", sfx: bool = True):
        if aspect not in ASPECTS:
            raise ValueError(f"Unknown aspect {aspect}; use one of {list(ASPECTS)}")
        self.s = settings
        self.aspect = aspect
        self.style = style
        self.sfx = sfx  # False: the renderer drops every sfx/ cue, whatever the film places
        self.voice_provider: Optional[str] = None  # "gemini" / "edge", chosen by the check before the session
        self.use_brand = True  # False when the post is not about the brand: no logo, brand file or claims
        self.font: Optional[str] = None  # @fontsource-variable font for the film (the post's brand); None = video_brand_font
        self.site_brand: Optional[dict] = None  # look read from the post's website: {theme, accent, bg, ink, font}
        self.site_kit: Optional[dict] = None  # the post's brand when it is not ours: {name, url, logo, theme}
        self.dir = settings.video_runs_dir / run_id
        self.film = self.dir / "film"
        self.out = self.dir / "out"
        self._procs: set[subprocess.Popen] = set()  # running node/python tools, killed on cancel

    @property
    def size(self) -> tuple[int, int]:
        return ASPECTS[self.aspect]

    @property
    def html(self) -> Path:
        return self.film / f"film_{self.aspect}.html"

    @property
    def video(self) -> Path:
        return self.out / f"video_{self.aspect}.mp4"

    def music_files(self) -> list[Path]:
        d = self.s.music_dir
        return sorted(p for p in d.glob("*") if p.suffix.lower() in MUSIC_SUFFIXES) if d.exists() else []

    # ------------------------------------------------------------ scaffold
    def scaffold(self) -> None:
        new = self.s.film_skill_dir / "engine" / "new.mjs"
        if not new.exists():
            raise RenderError(f"Film scaffolder not found at {new} (set FILM_SKILL_DIR)")
        if not self.s.renderer_script.exists():
            raise RenderError(f"Renderer not found at {self.s.renderer_script}")
        self.out.mkdir(parents=True, exist_ok=True)
        default = self.s.video_brand_font
        font = self.font or default
        cmd = [_node(), str(new), str(self.film)]
        try:
            _run(cmd + (["--font", font] if font else []), cwd=new.parent, timeout=300)
        except RenderError as exc:
            if not self.font or self.font == default:
                raise
            log.info("  brand font '%s' not available (%s); using '%s'", self.font, _first_error_line(str(exc)), default or "Inter")
            self.font = None
            _run(cmd + (["--font", default] if default else []), cwd=new.parent, timeout=300)
        template = self.film / "film.html"
        if template.exists():  # keep it as a worked example; Claude writes its own file next to it
            template.replace(self.film / "_example_film.html")
        icons = self.film / "icons"
        icons.mkdir(exist_ok=True)
        for svg in self.s.icons_dir.glob("*.svg") if self.s.icons_dir.exists() else []:
            shutil.copy2(svg, icons / svg.name)
        logo = self.s.brand_dir / "fyndo-logo.png"  # official logo, used on the end card as logo.png
        if self.use_brand and logo.exists():  # only on posts about the brand
            shutil.copy2(logo, self.film / "logo.png")
        sfx = self.film / "sfx"
        sfx.mkdir(exist_ok=True)
        for f in self.sfx_files():
            shutil.copy2(f, sfx / f.name)
        if self.style != "launch":
            self.copy_social_kit()

    @property
    def social(self) -> bool:
        return self.style != "launch"

    def copy_social_kit(self) -> None:
        """saas-social-posts: kit.css/kit.js next to the film, its clips as _example_<name>.html."""
        tpl = self.s.social_skill_dir / "templates" / "video"
        if not tpl.is_dir():
            raise RenderError(f"Social video templates not found at {tpl} (set SOCIAL_SKILL_DIR or use the launch style)")
        self.film.mkdir(parents=True, exist_ok=True)
        for f in tpl.iterdir():
            if f.suffix in (".css", ".js"):
                shutil.copy2(f, self.film / f.name)
            elif f.suffix == ".html":
                shutil.copy2(f, self.film / f"_example_{f.name}")

    def sfx_files(self) -> list[Path]:
        d = self.s.sfx_dir
        return sorted(p for p in d.glob("*") if p.suffix.lower() in MUSIC_SUFFIXES) if d.exists() else []

    # ------------------------------------------------------------ voice-over
    def voiceover(self, script: str, voice: str, max_lines: int = 12) -> str:
        """Write vo.txt ("id | line" per line) and synthesise each line with Gemini TTS (app/video/tts.py).

        Produces vo/<id>.wav and vo.js (window.VO with real durations) next to the film, the same files
        the skill's vo.py makes. Returns a per-line duration table.
        """
        lines: list[tuple[str, str]] = []
        for raw in script.splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("#"):
                continue
            if "|" not in raw:
                raise RenderError(f"Voice-over line without 'id | text': {raw[:80]}")
            vid, text = (x.strip() for x in raw.split("|", 1))
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", vid) or not text:
                raise RenderError(f"Bad voice-over line (id must be letters/digits/_-, text not empty): {raw[:80]}")
            lines.append((vid, text[:400]))
        if not lines:
            raise RenderError("The voice-over script is empty")
        if len(lines) > max_lines:
            raise RenderError(f"At most {max_lines} voice-over lines")
        (self.film / "vo.txt").write_text("".join(f"{i} | {t}\n" for i, t in lines), encoding="utf-8")
        try:
            return tts.synthesize(self.s, self.film, lines, voice, self.voice_provider)
        except (tts.TTSError, subprocess.CalledProcessError) as exc:
            raise RenderError(str(exc)) from exc

    # ------------------------------------------------------------ renders
    def _require_html(self) -> None:
        if not self.html.exists():
            raise RenderError(f"{self.html.name} does not exist yet; write it first.")

    def sheet(self, times: Optional[str] = None) -> tuple[str, Path]:
        """Stills (one per scene, or at the given film times "0.3,4,7.7") plus a contact sheet, scaled down."""
        self._require_html()
        times = (times or "").replace(" ", "")
        if times and not re.fullmatch(r"\d+(\.\d+)?(,\d+(\.\d+)?){0,11}", times):
            raise RenderError("times must be up to 12 film times in seconds, comma separated, e.g. 0.3,4,7.7")
        w, h = self.size
        log_text = _run(
            [_node(), str(self.s.renderer_script), str(self.html), "--w", str(w), "--h", str(h), "--stills", times or "scenes"],
            cwd=self.film, timeout=600, procs=self._procs,
        )
        sheet = self.film / "stills" / "sheet.jpg"
        if not sheet.exists():
            raise RenderError("The renderer produced no contact sheet:\n" + _tail(log_text))
        small = self.film / "stills" / f"sheet_{self.aspect}_small.jpg"
        _shrink(sheet, small)
        return _tail(log_text, 30), small

    def render(self, music: Optional[str] = None) -> tuple[str, float]:
        self._require_html()
        w, h = self.size
        self.out.mkdir(parents=True, exist_ok=True)
        cmd = [_node(), str(self.s.renderer_script), str(self.html), "--w", str(w), "--h", str(h),
               "--fps", str(self.s.video_fps), "-o", str(self.video)]
        track = self._music(music)
        if track:
            cmd += ["--audio", str(track)]
        if not self.sfx:
            cmd += ["--no-sfx"]
        log.info("  video render started (%s, %dx%d)", self.aspect, w, h)
        log_text = _run(cmd, cwd=self.film, timeout=1800, procs=self._procs, on_line=_RenderProgress("video render"))
        return _tail(log_text, 4), probe_seconds(self.video)

    def _music(self, name: Optional[str]) -> Optional[Path]:
        files = self.music_files()
        if not files:
            return None
        if name:
            for f in files:
                if f.name == name:
                    return f
            raise RenderError(f"music '{name}' not found; available: {[f.name for f in files]}")
        return files[0]

    # async wrappers: renders take minutes and must not block the event loop
    def kill(self) -> None:
        for p in list(self._procs):
            _kill_tree(p)

    async def _in_thread(self, fn: Callable, *args):
        try:
            return await asyncio.to_thread(fn, *args)
        except asyncio.CancelledError:  # server stopping / session cancelled: do not leave renders running
            self.kill()
            raise

    def capture_screens(self, urls: list[str]) -> list[dict]:
        """Screenshots of the product's real pages into film/shots/ (renderer/screenshot.mjs).
        Returns [{"file", "url", "title"}]; the film shows them instead of drawing the product's UI."""
        import json as _json

        script = self.s.renderer_script.parent / "screenshot.mjs"
        if not urls or not script.exists():
            return []
        out = self.film / "shots"
        log_text = _run([_node(), str(script), str(out), *urls, "--max", str(self.s.video_screenshots_per_page)],
                        cwd=script.parent, timeout=240, procs=self._procs)
        shots = []
        for line in log_text.splitlines():
            if line.startswith("{"):
                try:
                    shot = _json.loads(line)
                except ValueError:
                    continue
                if isinstance(shot.get("brand"), dict):  # the site's look (first page that loaded)
                    self.site_brand = shot["brand"]
                    continue
                if (out / shot.get("file", "")).is_file():
                    shots.append(shot)
        return shots

    async def acapture_screens(self, urls: list[str]) -> list[dict]:
        return await self._in_thread(self.capture_screens, urls)

    async def ascaffold(self) -> None:
        await self._in_thread(self.scaffold)

    async def avoiceover(self, script: str, voice: str, max_lines: int = 12) -> str:
        return await self._in_thread(self.voiceover, script, voice, max_lines)

    async def asheet(self, times: Optional[str] = None) -> tuple[str, Path]:
        return await self._in_thread(self.sheet, times)

    async def arender(self, music: Optional[str] = None) -> tuple[str, float]:
        return await self._in_thread(self.render, music)
