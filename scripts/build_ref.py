"""Concatenate chosen spans into one reference clip and transcribe it exactly.

usage: python build_ref.py <audio> <lang> <out.wav> <start-end> [<start-end> ...]
Writes out.wav (24 kHz mono) and out.txt (transcript used as ref_text).
"""
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel

src, lang, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
sr = 24000
pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", src, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                     capture_output=True, check=True).stdout
audio = np.frombuffer(pcm, np.float32)
gap = np.zeros(int(0.12 * sr), np.float32)


def tighten(x, max_pause=0.15):
    """Drop leading/trailing silence and shorten pauses inside a line to max_pause."""
    win = int(0.02 * sr)
    env = np.convolve(np.abs(x), np.ones(win) / win, "same")
    voiced = env > 0.08 * env.max()
    out, quiet = [], 0
    for i in range(0, len(x), win):
        if voiced[i:i + win].any():
            quiet = 0
            out.append(x[i:i + win])
        else:
            quiet += win
            if quiet <= max_pause * sr and out:
                out.append(x[i:i + win])
    return np.concatenate(out)


parts = []
for span in sys.argv[4:]:
    a, b = map(float, span.split("-"))
    parts += [tighten(audio[int(a * sr): int(b * sr)]), gap]
clip = np.concatenate(parts)
clip = clip / (np.abs(clip).max() + 1e-6) * 0.9
sf.write(out, clip, sr)

model = WhisperModel("large-v3-turbo", device="cuda", compute_type="float16")
clip16 = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(out), "-ar", "16000", "-f", "f32le", "-"],
                        capture_output=True, check=True).stdout
segs, _ = model.transcribe(np.frombuffer(clip16, np.float32), language=lang)
text = " ".join(s.text.strip() for s in segs)
out.with_suffix(".txt").write_text(text, encoding="utf-8")
print(f"{len(clip) / sr:.1f}s", text)
