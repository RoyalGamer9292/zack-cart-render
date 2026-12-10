"""Word-level timestamps for the narration with faster-whisper (local, free).

Usage:
    python scripts/word_timing.py narration.wav words.json [--model small.en]
"""
import argparse
import json
import subprocess
import sys

import numpy as np
from faster_whisper import WhisperModel


def load_16k(path: str) -> np.ndarray:
    """Decode with FFmpeg (avoids PyAV version clashes) to mono float32 16 kHz."""
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
    )
    return np.frombuffer(raw, dtype=np.float32)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("audio")
    p.add_argument("out")
    p.add_argument("--model", default="small.en")
    a = p.parse_args()

    model = WhisperModel(a.model, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(load_16k(a.audio), word_timestamps=True, language="en")
    words = [
        {"w": w.word.strip(), "t0": round(w.start, 3), "t1": round(w.end, 3)}
        for seg in segments
        for w in (seg.words or [])
    ]
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(words, f, indent=1)
    end = words[-1]["t1"] if words else 0.0
    print(f"{a.out}: {len(words)} words, speech ends at {end:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
