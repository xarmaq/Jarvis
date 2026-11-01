"""Text to speech: Qwen3-TTS voice clone (CUDA graphs), streamed straight to the speakers."""
import queue
import threading

import numpy as np
import sounddevice as sd
from faster_qwen3_tts import FasterQwen3TTS

from audiotsm import wsola
from audiotsm.io.array import ArrayReader, ArrayWriter

from config import SPEED, TTS_MODEL, VOICES


def _tempo(chunks, speed):
    """Streaming WSOLA: change speaking rate without changing pitch."""
    tsm, out = wsola(1, speed=speed), ArrayWriter(1)

    def drain():
        data = out.data[0]
        out._data = []
        return data

    for c in chunks:
        r = ArrayReader(c[None, :])
        finished = False
        while not (finished and r.empty):
            tsm.read_from(r)
            _, finished = tsm.write_to(out)
        yield drain()
    finished = False
    while not finished:
        _, finished = tsm.flush_to(out)
    yield drain()


class Mouth:
    def __init__(self, on_level):
        self.on_level = on_level
        self.tts = FasterQwen3TTS.from_pretrained(TTS_MODEL)
        self.voices = {k: (str(w), t.read_text(encoding="utf-8").strip(), lang) for k, (w, t, lang) in VOICES.items()}
        self.sr = 24000
        for k in self.voices:                      # captures CUDA graphs + caches both voice prompts
            for _ in self._stream("Готов." if k == "ru" else "Ready.", k):
                pass
        self.jobs: queue.Queue = queue.Queue()
        self.cache: dict[tuple[str, str], np.ndarray] = {}   # pre-rendered canned phrases
        self._to_cache: queue.Queue = queue.Queue()          # rendered only while nothing is being said
        self.buf = np.zeros(0, np.float32)
        self.buf_lock = threading.Lock()
        self.generation = 0                         # bumped by stop() to drop queued / in-flight speech
        self.busy = threading.Event()
        # karaoke bookkeeping: which sentence is audible and how far into it we are
        self.timeline: list[dict] = []              # {chars, start, n, done} per sentence, in sample units
        self.queued = 0                             # samples ever queued since reset
        self.played = 0                             # samples ever played since reset
        self.out = sd.OutputStream(samplerate=self.sr, channels=1, dtype="float32", blocksize=960,
                                   callback=self._play)
        self.out.start()
        threading.Thread(target=self._worker, daemon=True).start()

    def _stream(self, text, lang):
        wav, ref_text, language = self.voices[lang]
        chunks = (np.asarray(audio, np.float32) for audio, _, _ in self.tts.generate_voice_clone_streaming(
            text=text, language=language, ref_audio=wav, ref_text=ref_text, chunk_size=8))
        speed = SPEED.get(lang, 1.0)
        yield from chunks if speed == 1.0 else _tempo(chunks, speed)

    def precache(self, phrases: list[str]):
        for p in phrases:
            self._to_cache.put((p, "ru" if any("а" <= c <= "я" for c in p.lower()) else "en"))

    def say(self, text: str, lang: str):
        self.busy.set()
        self.jobs.put((self.generation, text, lang))

    def stop(self):
        self.generation += 1
        with self.buf_lock:
            self.buf = np.zeros(0, np.float32)
        self.reset_progress()

    def reset_progress(self):
        with self.buf_lock:
            self.timeline, self.queued, self.played = [], 0, 0

    def spoken_chars(self) -> int:
        """How many characters of the current reply (sentences joined by spaces) have been voiced."""
        with self.buf_lock:
            total = 0
            for e in self.timeline:
                if self.played <= e["start"]:
                    break
                # until a sentence is fully generated, guess its length from the text (~65 ms per char)
                n = e["n"] if e["done"] else max(e["n"], e["chars"] * 0.065 * self.sr)
                total += round(e["chars"] * min(1.0, (self.played - e["start"]) / max(n, 1)))
            return total

    def speaking(self) -> bool:
        with self.buf_lock:
            pending = len(self.buf)
        return pending > 0 or not self.jobs.empty() or self.busy.is_set()

    def _worker(self):
        while True:
            try:
                gen, text, lang = self.jobs.get(timeout=0.2)
            except queue.Empty:
                if not self._to_cache.empty():
                    text, lang = self._to_cache.get()
                    self.cache[(text, lang)] = np.concatenate(list(self._stream(text, lang)))
                continue
            if gen == self.generation:
                with self.buf_lock:
                    entry = {"chars": len(text) + 1, "start": self.queued, "n": 0, "done": False}
                    self.timeline.append(entry)
                cached = self.cache.get((text, lang))
                for chunk in ([cached] if cached is not None else self._stream(text, lang)):
                    if gen != self.generation:
                        break
                    with self.buf_lock:
                        self.buf = np.concatenate([self.buf, chunk])
                        self.queued += len(chunk)
                        entry["n"] += len(chunk)
                entry["done"] = True
            if self.jobs.empty():
                self.busy.clear()

    def _play(self, outdata, frames, *_):
        with self.buf_lock:
            n = min(frames, len(self.buf))
            outdata[:n, 0] = self.buf[:n]
            outdata[n:, 0] = 0
            self.buf = self.buf[n:]
            self.played += n
        self.on_level(min(1.0, float(np.sqrt(np.mean(outdata[:, 0] ** 2))) * 6) if n else 0.0)
