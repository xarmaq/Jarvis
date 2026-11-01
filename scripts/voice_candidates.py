"""Cut candidate Jarvis reference clips out of downloaded compilations.

usage: python voice_candidates.py <audio> <lang ru|en> <out_dir>
Writes <out_dir>/<n>.wav + candidates.json (text, start, end) for lines that
look like Jarvis (EN: whole compilation is Jarvis; RU: lines addressing "сэр").
"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel

src, lang, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
wav = out / "_full.wav"
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", "24000", str(wav)], check=True)
audio, sr = sf.read(wav)
pcm16 = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(wav), "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True).stdout

model = WhisperModel("large-v3-turbo", device="cuda", compute_type="float16")
segments, _ = model.transcribe(np.frombuffer(pcm16, np.float32), language=lang, vad_filter=True, word_timestamps=False)

cands = []
for s in segments:
    dur = s.end - s.start
    text = s.text.strip()
    if not (2.5 <= dur <= 14) or s.no_speech_prob > 0.3 or s.avg_logprob < -0.5:
        continue
    if lang == "ru" and "сэр" not in text.lower():
        continue
    chunk = audio[int(s.start * sr): int(s.end * sr)]
    # crude cleanliness score: speech energy vs quietest 10% (music bed raises the floor)
    frames = np.abs(chunk[: len(chunk) // 480 * 480]).reshape(-1, 480).mean(1)
    snr = float(np.percentile(frames, 90) / (np.percentile(frames, 10) + 1e-5))
    cands.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": text, "snr": round(snr, 1)})

cands.sort(key=lambda c: -c["snr"])
for i, c in enumerate(cands[:12]):
    c["file"] = f"{i:02d}.wav"
    sf.write(out / c["file"], audio[int(c["start"] * sr): int(c["end"] * sr)], sr)
(out / "candidates.json").write_text(json.dumps(cands[:12], ensure_ascii=False, indent=1), encoding="utf-8")
wav.unlink()
for c in cands[:12]:
    print(c["file"], c["snr"], f'{c["end"] - c["start"]:.1f}s', c["text"])
