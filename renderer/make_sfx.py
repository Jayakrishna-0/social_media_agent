"""Build the small UI sound-effects kit the video films use (assets/sfx/*.wav).

    python renderer/make_sfx.py [out_dir]

Everything is synthesised here (numpy, seeded), so the kit is free to use and identical on every run.
To use better sounds, drop your own files with the same names into assets/sfx/: the films only
reference the names below.
"""
from __future__ import annotations

import sys
import wave
from pathlib import Path

import numpy as np

SR = 48000
rng = np.random.default_rng(7)


def t_axis(seconds: float) -> np.ndarray:
    return np.arange(int(SR * seconds)) / SR


def bandpass(x: np.ndarray, freq: np.ndarray, q: float) -> np.ndarray:
    """Time-varying biquad band-pass (RBJ cookbook), one centre frequency per sample."""
    y = np.zeros_like(x)
    x1 = x2 = y1 = y2 = 0.0
    for n in range(len(x)):
        w0 = 2 * np.pi * freq[n] / SR
        alpha = np.sin(w0) / (2 * q)
        a0 = 1 + alpha
        b0, b2 = alpha / a0, -alpha / a0
        a1, a2 = -2 * np.cos(w0) / a0, (1 - alpha) / a0
        out = b0 * x[n] + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x[n], y1, out
        y[n] = out
    return y


def lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = np.zeros_like(x)
    acc = 0.0
    for n in range(len(x)):
        acc = (1 - a) * x[n] + a * acc
        y[n] = acc
    return y


def edges(x: np.ndarray, fade_in: float = 0.003, fade_out: float = 0.02) -> np.ndarray:
    n_in, n_out = int(SR * fade_in), int(SR * fade_out)
    x = x.copy()
    if n_in:
        x[:n_in] *= np.linspace(0, 1, n_in)
    if n_out:
        x[-n_out:] *= np.linspace(1, 0, n_out)
    return x


def stereo(x: np.ndarray, pan: np.ndarray | float = 0.0) -> np.ndarray:
    """Equal-power pan: -1 left .. +1 right (scalar or per sample)."""
    p = (np.asarray(pan, float) + 1) * np.pi / 4
    return np.stack([x * np.cos(p), x * np.sin(p)], axis=1)


def whoosh(seconds: float, f_lo: float, f_hi: float, peak_at: float, q: float = 1.4) -> np.ndarray:
    t = t_axis(seconds)
    u = t / seconds
    env = np.where(u < peak_at, (u / peak_at) ** 2, ((1 - u) / (1 - peak_at)) ** 1.6)
    sweep = f_lo + (f_hi - f_lo) * np.sin(np.pi * np.clip(u / (peak_at * 2), 0, 1) / 2) ** 2
    sweep = np.where(u < peak_at, sweep, f_hi - (f_hi - f_lo) * 0.5 * ((u - peak_at) / (1 - peak_at)))
    noise = rng.standard_normal(len(t))
    body = bandpass(noise, sweep, q) + 0.35 * bandpass(noise, sweep * 2.1, q * 1.5)
    return stereo(edges(body * env), np.linspace(-0.55, 0.55, len(t)))


def pop() -> np.ndarray:
    t = t_axis(0.16)
    f = 260 + 700 * np.exp(-t * 55)
    phase = 2 * np.pi * np.cumsum(f) / SR
    tone = np.sin(phase) * np.exp(-t * 32)
    tick = rng.standard_normal(len(t)) * np.exp(-t * 900) * 0.25
    return stereo(edges(tone + tick, 0.001, 0.01))


def click(seed_gain: float = 1.0, pitch: float = 3200) -> np.ndarray:
    t = t_axis(0.045)
    noise = rng.standard_normal(len(t))
    hp = noise - lowpass(noise, 2500)
    body = (0.7 * hp + 0.5 * np.sin(2 * np.pi * pitch * t)) * np.exp(-t * 260)
    return edges(body * seed_gain, 0.0005, 0.005)


def typing(seconds: float = 1.6) -> np.ndarray:
    out = np.zeros(int(SR * seconds))
    pos = 0.02
    while pos < seconds - 0.06:
        c = click(rng.uniform(0.45, 1.0), rng.uniform(2400, 4200))
        i = int(pos * SR)
        out[i:i + len(c)] += c[: len(out) - i]
        pos += rng.uniform(0.055, 0.14) + (0.12 if rng.random() < 0.12 else 0)  # word gaps
    return stereo(out, 0.1)


def riser(seconds: float = 1.8) -> np.ndarray:
    t = t_axis(seconds)
    u = t / seconds
    noise = bandpass(rng.standard_normal(len(t)), 300 + 3700 * u ** 1.5, 2.0)
    f = 150 + 750 * u ** 2
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR) * 0.35 + np.sin(2 * np.pi * np.cumsum(f * 1.5) / SR) * 0.15
    return stereo(edges((noise + tone) * u ** 2.2, 0.01, 0.015))


def impact() -> np.ndarray:
    t = t_axis(1.3)
    f = 42 + 80 * np.exp(-t * 14)
    boom = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.2)
    thump = lowpass(rng.standard_normal(len(t)), 900) * np.exp(-t * 22) * 2.5
    return stereo(edges(np.tanh(1.6 * (boom + thump)), 0.001, 0.08))


def chime() -> np.ndarray:
    t = t_axis(1.6)
    out = np.zeros(len(t))
    for start, freq in ((0.0, 1046.5), (0.08, 1568.0)):
        tt = np.clip(t - start, 0, None)
        on = t >= start
        bell = np.sin(2 * np.pi * freq * tt) + 0.3 * np.sin(2 * np.pi * freq * 2.76 * tt) * np.exp(-tt * 6)
        out += on * bell * np.exp(-tt * 3.0)
    return stereo(edges(out, 0.002, 0.1), 0.15)


KIT = {
    "whoosh": lambda: whoosh(0.65, 350, 2600, 0.55),
    "whoosh_soft": lambda: whoosh(0.45, 300, 1300, 0.5, q=1.1),
    "pop": pop,
    "click": lambda: stereo(click()),
    "typing": typing,
    "riser": riser,
    "impact": impact,
    "chime": chime,
}
PEAK_DB = {"whoosh": -4, "whoosh_soft": -8, "pop": -5, "click": -6, "typing": -4, "riser": -5, "impact": -5, "chime": -7}


def write_wav(path: Path, data: np.ndarray, peak_db: float) -> None:
    data = data / (np.max(np.abs(data)) or 1) * 10 ** (peak_db / 20)
    pcm = (np.clip(data, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "assets" / "sfx"
    out.mkdir(parents=True, exist_ok=True)
    for name, make in KIT.items():
        data = make()
        write_wav(out / f"{name}.wav", data, PEAK_DB[name])
        print(f"  {name:<12} {len(data) / SR:4.2f}s")
    print(f"sfx kit -> {out}")


if __name__ == "__main__":
    main()
