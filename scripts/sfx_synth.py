"""Synthesize the SFX track + dark ambient bed for a project (numpy only, no samples).

Usage: python scripts/sfx_synth.py <project_dir> <words.json> <narration.wav> <out_sfx.wav>

Cues come from project.json "sfx": [[type, shot_name, offset_s], ...], timed from the
same shot table the Blender build uses (scripts/timeline.py). Levels are relative to the
narration: SFX peak 6 dB under the voice peak, bed about 26 dB under the voice RMS and
ducked while the narrator speaks. Output: 48 kHz stereo float WAV.
"""
import json
import os
import sys

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import timeline as tl  # noqa: E402

SR = 48000
rng = np.random.default_rng(7)


def lp(x, a):
    a = np.broadcast_to(np.asarray(a, dtype=float), x.shape)
    y = np.empty_like(x)
    s = 0.0
    for i in range(len(x)):
        s += a[i] * (x[i] - s)
        y[i] = s
    return y


def whoosh(d=0.45):
    n = int(d * SR)
    t = np.linspace(0, 1, n)
    x = rng.standard_normal(n)
    a = 0.02 + 0.3 * np.sin(np.pi * t) ** 2
    y = lp(x, a)
    y = y - lp(y, 0.01)
    return y * np.sin(np.pi * t) ** 1.5


def hit(d=1.4, f0=70.0, f1=38.0):
    n = int(d * SR)
    t = np.arange(n) / SR
    f = f1 + (f0 - f1) * np.exp(-t * 6)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.2)
    click = lp(rng.standard_normal(n), 0.15) * np.exp(-t * 40)
    return body + 0.5 * click


def thud():
    n = int(0.9 * SR)
    t = np.arange(n) / SR
    return hit(0.9, 95, 45) + 0.4 * lp(rng.standard_normal(n), 0.05) * np.exp(-t * 12)


def creak(d=0.9):
    n = int(d * SR)
    t = np.arange(n) / SR
    f = 110 + 40 * np.sin(2 * np.pi * 1.3 * t)
    ph = np.cumsum(f) / SR
    saw = 2 * (ph % 1) - 1
    grain = (np.sin(2 * np.pi * 14 * t) > 0.2).astype(float)
    return lp(saw * grain, 0.25) * np.sin(np.pi * t / d)


def buzz(d=0.6):
    n = int(d * SR)
    t = np.arange(n) / SR
    return lp(np.sign(np.sin(2 * np.pi * 175 * t)) * ((t % 0.2) < 0.12), 0.3)


def chime():
    n = int(1.0 * SR)
    t = np.arange(n) / SR
    tone = np.sin(2 * np.pi * 880 * t) + 0.6 * np.sin(2 * np.pi * 1320 * t) + 0.3 * np.sin(2 * np.pi * 1760 * t)
    return tone * np.exp(-t * 5) * np.minimum(t / 0.005, 1)


def riser(d=1.6):
    n = int(d * SR)
    t = np.arange(n) / SR
    s = np.sin(2 * np.pi * np.cumsum(180 + 700 * (t / d) ** 2) / SR)
    no = lp(rng.standard_normal(n), 0.05 + 0.4 * (t / d))
    return (0.5 * s + 0.7 * no) * (t / d) ** 2


def heart():
    one = hit(0.35, 60, 42)
    y = np.zeros(int(1.2 * SR))
    k = int(0.26 * SR)
    y[: len(one)] += one
    y[k:k + len(one)] += 0.7 * one
    return y


def bed(n):
    t = np.arange(n) / SR
    d = (np.sin(2 * np.pi * 41 * t) + 0.6 * np.sin(2 * np.pi * 61.7 * t + 1) + 0.3 * np.sin(2 * np.pi * 82.4 * t))
    d *= 0.7 + 0.3 * np.sin(2 * np.pi * 0.13 * t)
    spec = np.fft.rfft(rng.standard_normal(n))
    spec *= 1 / (1 + (np.fft.rfftfreq(n, 1 / SR) / 250) ** 4)
    no = np.fft.irfft(spec, n)
    return 0.6 * d / np.abs(d).max() + 0.4 * no / (np.abs(no).max() + 1e-9)


GEN = {"whoosh": whoosh, "hit": hit, "thud": thud, "creak": creak, "buzz": buzz,
       "chime": chime, "riser": riser, "heart": heart}
LVL = {"whoosh": 0.35, "hit": 0.9, "thud": 0.8, "creak": 0.55, "buzz": 0.4,
       "chime": 0.35, "riser": 0.5, "heart": 0.75}


def main():
    pdir, wpath, npath, out = sys.argv[1:5]
    proj = json.load(open(os.path.join(pdir, "project.json"), encoding="utf-8"))
    voice, vsr = sf.read(npath)
    if voice.ndim > 1:
        voice = voice.mean(1)
    dur = max(len(voice) / vsr, float(proj["duration_s"])) + 0.5
    times = tl.shot_times(dict(proj, duration_s=dur), tl.load(pdir, wpath))
    n = int(dur * SR)
    left, right = np.zeros(n), np.zeros(n)
    for typ, shot, off in proj.get("sfx", []):
        y = GEN[typ]()
        y = y / (np.abs(y).max() + 1e-9) * LVL[typ]
        s = int(max(0.0, times[shot][0] + off) * SR)
        e = min(n, s + len(y))
        pan = rng.uniform(-0.35, 0.35) if typ == "whoosh" else 0.0
        left[s:e] += y[: e - s] * (1 - pan)
        right[s:e] += y[: e - s] * (1 + pan)
    vpk = np.abs(voice).max()
    vrms = np.sqrt(np.mean(voice ** 2))
    g = 0.5 * vpk / max(np.abs(left).max(), np.abs(right).max(), 1e-9)
    left, right = left * g, right * g
    # bed ducked under the voice (voice envelope, 80 ms window, resampled to SR)
    win = max(1, int(0.08 * vsr))
    env = np.sqrt(np.convolve(voice ** 2, np.ones(win) / win, mode="same"))
    env = np.interp(np.arange(n) / SR, np.arange(len(env)) / vsr, env, right=0.0)
    duck = 1.0 - 0.5 * np.clip(env / (vrms + 1e-9), 0, 1)
    b = bed(n)
    b *= 0.05 * vrms / (np.sqrt(np.mean(b ** 2)) + 1e-9) * duck
    b[-int(0.3 * SR):] *= np.linspace(1, 0, int(0.3 * SR))
    mix = np.stack([left + b, right + b], 1).astype(np.float32)
    sf.write(out, mix, SR)
    print(f"{out}: {dur:.2f}s, {len(proj.get('sfx', []))} cues")


if __name__ == "__main__":
    main()
