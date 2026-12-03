"""Voice-over lines through the Gemini text-to-speech API (no local model, nothing downloaded).

Same output contract as the film skill's vo.py, so the films and the renderer need no changes:
``vo/<id>.wav`` (silence trimmed, 48 kHz) per line and ``vo.js`` -> ``window.VO = {id: {file, dur, text}}``.
Lines whose text, voice, style and model are unchanged are not synthesised again.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import time
from typing import Optional
from pathlib import Path

import httpx

from app.config import Settings
from app.utils.logger import get_logger

log = get_logger(__name__)

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TRIM = "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.03"
MAX_RETRY_WAIT = 150.0  # seconds per line; free-tier keys allow only a few TTS requests per minute


class TTSError(Exception):
    pass


def _pcm_from_wav(blob: bytes) -> tuple[bytes, int]:
    """Only the samples of a RIFF/WAV file. Treating the whole file as raw PCM plays its header and its
    trailing metadata chunk as loud clicks at the start and end of every line."""
    import struct

    if blob[8:12] != b"WAVE":
        raise TTSError("Gemini returned a RIFF file that is not WAV")
    pos, rate, fmt_ok, data = 12, 24000, False, None
    while pos + 8 <= len(blob):
        cid, size = blob[pos:pos + 4], struct.unpack("<I", blob[pos + 4:pos + 8])[0]
        body = blob[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            tag, channels, rate, _, _, bits = struct.unpack("<HHIIHH", body[:16])
            if tag != 1 or channels != 1 or bits != 16:
                raise TTSError(f"Unexpected Gemini audio format (tag {tag}, {channels} ch, {bits} bit)")
            fmt_ok = True
        elif cid == b"data":
            data = body
            if size == 0xFFFFFFFF or pos + 8 + size > len(blob):  # streaming header: no real size
                for tag in (b"LIST", b"id3 ", b"ID3"):  # stop at a trailing metadata chunk
                    cut = data.rfind(tag)
                    if cut > 0:
                        data = data[:cut]
        pos += 8 + size + (size & 1)  # chunks are word aligned
    if not fmt_ok or data is None:
        raise TTSError("Gemini WAV has no fmt/data chunk")
    return data[: len(data) // 2 * 2], rate


def _speak(settings: Settings, text: str, voice: str, max_wait: float = None) -> tuple[bytes, int]:
    """One Gemini TTS call -> (16-bit mono PCM, sample rate)."""
    if not settings.gemini_api_key:
        raise TTSError("Voice-over needs GEMINI_API_KEY in .env (or choose 'No voice-over')")
    # gemini-3.8 TTS speaks any instruction prefix aloud and rejects systemInstruction, so by default
    # only the line itself is sent; VIDEO_TTS_STYLE is for models that honour "Say ...: text".
    prompt = f"{settings.video_tts_style}: {text}" if settings.video_tts_style else text
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    url = API.format(model=settings.gemini_tts_model)
    headers = {"x-goog-api-key": settings.gemini_api_key.get_secret_value()}
    last = ""
    waited = 0.0
    for attempt in range(8):
        delay = 2.0 * (attempt + 1)
        try:
            resp = httpx.post(url, json=body, headers=headers, timeout=90)
        except httpx.HTTPError as exc:
            last = f"network error: {exc}"
        else:
            if resp.status_code == 200:
                try:
                    part = resp.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                except (KeyError, IndexError, ValueError) as exc:
                    raise TTSError(f"Gemini returned no audio: {resp.text[:300]}") from exc
                blob = base64.b64decode(part["data"])
                if blob[:4] == b"RIFF":  # newer TTS models return a WAV file, header and metadata included
                    return _pcm_from_wav(blob)
                rate = re.search(r"rate=(\d+)", part.get("mimeType", ""))
                return blob, int(rate.group(1)) if rate else 24000
            last = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if resp.status_code not in (429, 500, 502, 503, 504):
                break  # bad key, bad voice or model name: retrying will not help
            if resp.status_code == 429:  # per-minute quota: wait as long as Gemini asks (RetryInfo.retryDelay)
                hint = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', resp.text)
                delay = float(hint.group(1)) + 1 if hint else 20.0
                if "per day" in resp.text.lower() or "perday" in resp.text.lower():
                    break  # daily quota: waiting minutes will not help
        if waited + delay > (MAX_RETRY_WAIT if max_wait is None else max_wait):
            break
        log.info("  Gemini TTS busy (%s); retrying in %.0f s", last[:60], delay)
        time.sleep(delay)
        waited += delay
    raise TTSError(f"Gemini TTS failed ({settings.gemini_tts_model}, voice {voice}): {last}")


def _duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return round(float(out.strip()), 3)


# Fallback voices (Microsoft neural voices through edge-tts: free, online, no API key, nothing downloaded).
FEMALE_GEMINI = {"Kore", "Aoede", "Leda", "Zephyr"}


def edge_voice(settings: Settings, voice: str) -> str:
    return settings.video_fallback_voice_female if voice in FEMALE_GEMINI else settings.video_fallback_voice


def _speak_edge(text: str, edge: str, mp3: Path) -> None:
    """One edge-tts line to an MP3 file (runs its own event loop: called from a worker thread)."""
    import asyncio

    try:
        import edge_tts
    except ImportError as exc:
        raise TTSError("Fallback voice needs `pip install edge-tts`") from exc
    last: Exception = TTSError("no attempt")
    for attempt in range(4):  # the service now and then answers "No audio was received" to quick requests
        try:
            asyncio.run(edge_tts.Communicate(text, edge).save(str(mp3)))
            break
        except Exception as exc:  # network errors, throttling, 403 from an outdated edge-tts
            last = exc
            time.sleep(1.5 * (attempt + 1))
    else:
        raise TTSError(f"Microsoft voice failed ({edge}): {last}") from last
    if not mp3.exists() or mp3.stat().st_size == 0:
        raise TTSError(f"Microsoft voice returned no audio ({edge})")


def _to_wav(src: list[str], wav: Path) -> None:
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *src,
                    "-af", f"{TRIM},afade=t=in:d=0.005,areverse,{TRIM},afade=t=in:d=0.01,areverse", "-ar", "48000", str(wav)],
                   check=True, stdin=subprocess.DEVNULL)


def _line(settings: Settings, provider: str, text: str, voice: str, out: Path, vid: str, wav: Path) -> None:
    if provider == "gemini":
        pcm, rate = _speak(settings, text, voice)
        raw = out / f"_{vid}.pcm"
        raw.write_bytes(pcm)
        _to_wav(["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", str(raw)], wav)
        raw.unlink(missing_ok=True)
    else:
        mp3 = out / f"_{vid}.mp3"
        _speak_edge(text, edge_voice(settings, voice), mp3)
        _to_wav(["-i", str(mp3)], wav)
        mp3.unlink(missing_ok=True)


def check_voice(settings: Settings, voice: str) -> str:
    """Before a video starts: "gemini" if Gemini answers, else "edge" if the Microsoft voice works.
    Raises TTSError when neither can speak, so no Claude credits are spent on a video without narration."""
    gemini_error = "GEMINI_API_KEY is not set"
    if settings.gemini_api_key:
        try:
            _speak(settings, "Ready.", voice, 5.0)
            return "gemini"
        except TTSError as exc:
            gemini_error = str(exc)[:160]
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        try:
            _speak_edge("Ready.", edge_voice(settings, voice), Path(tmp) / "check.mp3")
        except TTSError as exc:
            raise TTSError(f"No voice available. Gemini: {gemini_error}. Microsoft: {exc}") from exc
    log.info("  Gemini voice unavailable (%s); using the Microsoft voice %s", gemini_error[:80], edge_voice(settings, voice))
    return "edge"


def synthesize(settings: Settings, film: Path, lines: list[tuple[str, str]], voice: str, provider: Optional[str] = None) -> str:
    """Write vo/<id>.wav + vo.js for ``lines`` [(id, text)]; returns a duration table for Claude.

    Gemini speaks every line; if Gemini fails on any line (quota, network), the whole script is spoken
    again with the Microsoft fallback voice so one video never mixes two voices.
    """
    out = film / "vo"
    out.mkdir(exist_ok=True)
    cache_file = out / ".cache.json"
    cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
    provider = "edge" if (provider == "edge" or not settings.gemini_api_key or cache.get("_provider") == "edge") else "gemini"

    def run(provider: str) -> None:
        for vid, text in lines:
            wav = out / f"{vid}.wav"
            key = hashlib.md5(f"{provider}|{text}|{voice}|{settings.video_tts_style}|{settings.gemini_tts_model}".encode()).hexdigest()
            if cache.get(vid) != key or not wav.exists():
                _line(settings, provider, text, voice, out, vid, wav)
                cache[vid] = key

    try:
        run(provider)
    except TTSError as exc:
        if provider != "gemini":
            raise
        log.warning("  Gemini voice failed (%s); speaking the script with the Microsoft voice instead", str(exc)[:100])
        provider = "edge"
        run(provider)
    cache["_provider"] = provider  # later edits of the script stay on the same voice
    vo, rows = {}, []
    for vid, text in lines:
        vo[vid] = {"file": f"vo/{vid}.wav", "dur": _duration(out / f"{vid}.wav"), "text": text}
        rows.append(f"  {vid:<12} {vo[vid]['dur']:5.2f}s  {text}")
    cache_file.write_text(json.dumps(cache), encoding="utf-8")
    (film / "vo.js").write_text("window.VO = " + json.dumps(vo, indent=1, ensure_ascii=False) + ";\n", encoding="utf-8")
    total = sum(v["dur"] for v in vo.values())
    who = f"Gemini {settings.gemini_tts_model}, {voice}" if provider == "gemini" else f"Microsoft {edge_voice(settings, voice)}"
    log.info("  video voice-over: %d lines, %.1f s of speech (%s)", len(lines), total, who)
    return "\n".join(rows) + f"\ntotal speech {total:.1f}s (voice: {who})"
