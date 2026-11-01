"""Compare speech recognisers on Jarvis-style commands: accuracy (word error rate) and latency.

usage: .venv/Scripts/python scripts/stt_compare.py [audio_dir]
Without audio_dir, synthesises a test set with the TTS voices (names, app names, English words inside
Russian). With logs/audio (real recorded commands + their final transcripts), compares on the user's voice.
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))

PHRASES = [
    ("ru", "Джарвис, открой телеграм и найди Лешу."), ("ru", "Напиши Мише, что я буду через десять минут."),
    ("ru", "Что мне пишет Андрей?"), ("ru", "Открой YouTube и найди лоу фай хип хоп."),
    ("ru", "Сделай громкость тридцать процентов."), ("ru", "Поставь таймер на пять минут."),
    ("ru", "Открой Helium и найди погоду в Киеве."), ("ru", "Сверни окно Discord."),
    ("ru", "Нажми на кнопку прикрепить файл."), ("ru", "Включи следующий трек в Spotify."),
    ("ru", "Ответь папе, что я уже еду."), ("ru", "Закрой AyuGram."),
    ("en", "Jarvis, open the browser and search for the weather."), ("en", "Send a message to Mike saying I'm late."),
]


LAT2CYR = [("sh", "ш"), ("ch", "ч"), ("zh", "ж"), ("yu", "ю"), ("ya", "я"), ("ts", "ц"), ("oo", "у"), ("ee", "и"),
           ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"), ("i", "и"),
           ("j", "дж"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"), ("q", "к"), ("r", "р"),
           ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "кс"), ("y", "й"), ("z", "з")]


def norm(s: str, lang: str = "ru") -> list[str]:
    """Words for scoring: numbers spelled out, and for Russian, Latin brand names folded to Cyrillic, so
    "30%" == "тридцать процентов" and "YouTube" ~ "ютюб" are not counted as recognition errors."""
    from num2words import num2words
    s = s.lower().replace("ё", "е").replace("%", " процентов" if lang == "ru" else " percent")
    s = re.sub(r"\d+", lambda m: " " + num2words(int(m.group()), lang=lang) + " ", s)
    words = re.findall(r"\w+", s)
    if lang == "ru":
        out = []
        for w in words:
            if re.fullmatch(r"[a-z]+", w):
                for a, b in LAT2CYR:
                    w = w.replace(a, b)
            out.append(w[:5])          # compare stems: case endings and fused brand spellings do not matter
        return out
    return words


def wer(ref: str, hyp: str, lang: str = "ru") -> float:
    r, h = norm(ref, lang), norm(hyp, lang)
    d = np.zeros((len(r) + 1, len(h) + 1), int)
    d[:, 0], d[0, :] = range(len(r) + 1), range(len(h) + 1)
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1, d[i - 1, j - 1] + (r[i - 1] != h[j - 1]))
    return d[-1, -1] / max(len(r), 1)


def synth_set(out: Path) -> list[tuple[str, str, Path]]:
    from faster_qwen3_tts import FasterQwen3TTS
    from config import VOICES, TTS_MODEL
    out.mkdir(parents=True, exist_ok=True)
    items = []
    tts = None
    for i, (lang, text) in enumerate(PHRASES):
        f = out / f"{i:02d}.wav"
        if not f.exists():
            tts = tts or FasterQwen3TTS.from_pretrained(TTS_MODEL)
            wav, ref, language = VOICES[lang]
            a = np.concatenate([c for c, _, _ in tts.generate_voice_clone_streaming(
                text=text, language=language, ref_audio=str(wav), ref_text=ref.read_text(encoding="utf-8"))])
            sf.write(f, a, 24000)
        items.append((lang, text, f))
    return items


def load16(f: Path) -> np.ndarray:
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(f), "-ar", "16000", "-ac", "1", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(pcm, np.float32)


def main():
    if len(sys.argv) > 1:
        d = Path(sys.argv[1])
        items = [(m["lang"], m["text"], d / m["file"]) for m in map(json.loads, (d / "index.jsonl").open(encoding="utf-8"))]
    else:
        items = synth_set(ROOT / "scripts" / "_stt_set")
    audio = [(lang, ref, load16(f)) for lang, ref, f in items]

    import onnx_asr
    from stt import STT
    whisper = STT()
    systems = {
        "whisper-turbo (current)": lambda pcm, lang: whisper.transcribe(pcm)[0],
    }
    for name in ("gigaam-v3-e2e-rnnt", "gigaam-v3-e2e-ctc", "gigaam-multilingual-large-ctc", "nemo-parakeet-tdt-0.6b-v3"):
        try:
            m = onnx_asr.load_model(name)
            systems[name] = (lambda m: lambda pcm, lang: m.recognize(pcm, sample_rate=16000))(m)
        except Exception as e:
            print(f"skip {name}: {e}")

    print(f"{len(audio)} utterances\n")
    for name, fn in systems.items():
        fn(audio[0][2], audio[0][0])                      # warm-up
        errs, times, bad = [], [], []
        for lang, ref, pcm in audio:
            t = time.perf_counter()
            hyp = fn(pcm, lang)
            times.append((time.perf_counter() - t) * 1000)
            e = wer(ref, hyp, lang)
            errs.append(e)
            if e > 0:
                bad.append(f"      {ref!r} -> {hyp!r}")
        ru = [e for (lang, *_), e in zip(audio, errs) if lang == "ru"]
        print(f"{name:32} WER {np.mean(errs)*100:5.1f}%  (ru {np.mean(ru)*100:5.1f}%)  median {np.median(times):5.0f} ms")
        print("\n".join(bad[:6]))


if __name__ == "__main__":
    main()
