"""Microphone: wake word (Vosk grammar spotting) and command capture (Silero VAD)."""
import json
import queue
import threading
import time

import numpy as np
import sounddevice as sd
import torch
import vosk
from silero_vad import load_silero_vad

from config import MAX_COMMAND_S, MIC_RATE, NO_SPEECH_TIMEOUT_S, SILENCE_END_SHORT_MS, VOSK_MODELS
from turn import HOLD_MS, STEPS, TurnDetector, pause_needed

FIRST_CHECK_MS = STEPS[0][1]      # ask the turn model once the shortest possible pause has passed
RECHECK_MS = 150

BLOCK = 1280             # 80 ms
VAD_CHUNK = 512          # silero wants 32 ms at 16 kHz
PREROLL_BLOCKS = 12      # ~1 s kept so "Джарвис, открой..." said in one breath is not cut


class Ears:
    """States: 'wake' (spot wake word), 'record' (capture one command), 'mute'."""

    def __init__(self, on_wake, on_command, on_level):
        self.on_wake, self.on_command, self.on_level = on_wake, on_command, on_level
        self.muted = lambda: False          # set by main: True while Jarvis is speaking
        self.short_end = lambda: False      # set by main: True when what was said is already a whole command
        self.dangling = lambda: False       # set by main: True when the live caption clearly is unfinished
        self._was_muted = False
        self.q: queue.Queue[np.ndarray] = queue.Queue()
        self.mode = "wake"
        vosk.SetLogLevel(-1)
        # RU model hears "Джарвис", EN model hears the English "Jarvis"
        self.vosk_models = [(vosk.Model(str(path)), word) for path, word in VOSK_MODELS]
        self.vad = load_silero_vad(onnx=True)
        self.turn = TurnDetector()
        self._new_rec()
        self.preroll: list[np.ndarray] = []
        self._lock = threading.Lock()

    def _new_rec(self):
        self.recs = []
        for model, word in self.vosk_models:
            rec = vosk.KaldiRecognizer(model, MIC_RATE, json.dumps([word, "[unk]"], ensure_ascii=False))
            rec.SetWords(True)
            self.recs.append((rec, word))

    def start(self):
        self.stream = sd.InputStream(samplerate=MIC_RATE, channels=1, dtype="int16", blocksize=BLOCK,
                                     callback=lambda d, *_: self.q.put(d[:, 0].copy()))
        self.stream.start()
        threading.Thread(target=self._loop, daemon=True).start()

    def listen(self, include_preroll=False):
        """Start capturing a command now (hotkey, follow-up, confirmation)."""
        with self._lock:
            self._rec_buf = list(self.preroll) if include_preroll else []
            self._speech_started = False
            self._silence_ms = 0
            self._turn_p, self._turn_at = None, 0
            self._t0 = time.time()
            self._vad_rest = np.zeros(0, np.float32)
            self.vad.reset_states()
            self.mode = "record"

    def snapshot(self):
        """Audio of the command recorded so far (float32), or None when not recording."""
        with self._lock:
            if self.mode != "record" or not self._rec_buf:
                return None
            return np.concatenate(self._rec_buf).astype(np.float32) / 32768

    def wake_mode(self):
        with self._lock:
            self._new_rec()
            self.mode = "wake"

    def _loop(self):
        while True:
            block = self.q.get()
            level = float(np.sqrt(np.mean((block.astype(np.float32) / 32768) ** 2)))
            self.preroll = (self.preroll + [block])[-PREROLL_BLOCKS:]
            with self._lock:
                mode = self.mode
            if mode == "record":
                self.on_level(min(1.0, level * 12))
                self._record(block)
            elif mode == "wake":
                if self.muted():
                    self._was_muted = True
                    continue
                if self._was_muted:            # forget half-heard audio of our own voice
                    self._was_muted = False
                    self._new_rec()
                self._spot(block)

    def _spot(self, block):
        data = block.tobytes()
        for rec, word in self.recs:
            if rec.AcceptWaveform(data):
                hit = any(w["word"] == word and w.get("conf", 1) > 0.6
                          for w in json.loads(rec.Result()).get("result", []))
            else:
                hit = word in json.loads(rec.PartialResult()).get("partial", "")
            if hit:
                self.listen(include_preroll=True)
                self.on_wake()
                return

    def _record(self, block):
        audio = block.astype(np.float32) / 32768
        self._rec_buf.append(block)
        buf = np.concatenate([self._vad_rest, audio])
        n = len(buf) // VAD_CHUNK
        for i in range(n):
            p = self.vad(torch.from_numpy(buf[i * VAD_CHUNK:(i + 1) * VAD_CHUNK]), MIC_RATE).item()
            if p > 0.5:
                self._speech_started = True
                self._silence_ms = 0
                self._turn_p = None              # still talking: any earlier verdict is stale
            elif self._speech_started:
                self._silence_ms += 32
        self._vad_rest = buf[n * VAD_CHUNK:]

        elapsed = time.time() - self._t0
        pause = STEPS[-1][1]
        if self._speech_started and self._silence_ms >= FIRST_CHECK_MS:
            if self._turn_p is None or self._silence_ms - self._turn_at >= RECHECK_MS:
                pcm = np.concatenate(self._rec_buf).astype(np.float32) / 32768
                self._turn_p, self._turn_at = self.turn.complete(pcm), self._silence_ms
            pause = pause_needed(self._turn_p)
        if self.dangling():
            pause = max(pause, HOLD_MS)
        elif self.short_end():
            pause = min(pause, SILENCE_END_SHORT_MS)
        done = (self._speech_started and self._silence_ms >= pause) or elapsed > MAX_COMMAND_S
        if done and self._speech_started:
            self.last_turn = (self._turn_p, self._silence_ms)   # for the log
        if not self._speech_started and elapsed > NO_SPEECH_TIMEOUT_S:
            self.mode = "mute"
            self.on_command(None)
        elif done:
            self.mode = "mute"
            pcm = np.concatenate(self._rec_buf).astype(np.float32) / 32768
            self.on_command(pcm)
