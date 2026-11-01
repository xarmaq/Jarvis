"""End-of-turn detection: has the user finished speaking, or only paused?

A fixed silence threshold is a bad trade: short cuts people off mid-sentence ("открой телеграм… и напиши"),
long makes every command wait. Smart Turn v3 (Pipecat, BSD-2, 8 MB ONNX, ~20 ms on the CPU, Russian among
its 23 languages) reads intonation and rhythm from the audio and estimates whether the turn is complete.

On Jarvis commands it is confident and right on finished phrases (0.90-0.99) but, measured on commands
with a 600 ms pause in the middle, it also called 5 of 6 of those pauses "complete" (0.84-0.98). So it is
paired with a cheap linguistic check on the live caption: a text ending in a preposition, conjunction or
a verb still waiting for its object ("поставь таймер на", "напиши ему", "открой") is not finished,
whatever the intonation says.
"""
import re

import numpy as np
import onnxruntime as ort
from transformers import WhisperFeatureExtractor

from config import ROOT

MODEL = ROOT / "models" / "smart-turn-v3.2-cpu.onnx"
WINDOW_S = 8
RATE = 16000

# (probability the turn is complete, silence in ms after which the command ends)
STEPS = [(0.97, 400), (0.80, 650), (0.0, 1000)]
HOLD_MS = 1100       # caption obviously unfinished

DANGLING = re.compile(
    r"\b(и|а|но|или|что|чтобы|если|когда|на|в|во|с|со|к|ко|по|за|из|у|о|об|от|до|для|про|под|над|при|через|"
    r"потом|затем|ещё|еще|ему|ей|им|мне|там|это|эту|этот|"
    r"открой|запусти|напиши|отправь|ответь|найди|поищи|включи|поставь|нажми|сделай|покажи|скажи|перейди|"
    r"and|or|but|to|for|with|the|a|an|of|in|on|at|that|then|open|send|write|find|play|set)$", re.I)


def unfinished(caption: str) -> bool:
    """True when the words so far clearly need a continuation."""
    words = re.findall(r"[\wёЁ]+", caption.lower())
    return bool(words) and DANGLING.search(words[-1]) is not None


class TurnDetector:
    def __init__(self):
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 2
        self.session = ort.InferenceSession(str(MODEL), sess_options=opts)
        self.features = WhisperFeatureExtractor(chunk_length=WINDOW_S)

    def complete(self, pcm: np.ndarray) -> float:
        """Probability that the speech in pcm (float32, 16 kHz) is a finished turn."""
        a = pcm[-WINDOW_S * RATE:]
        a = np.concatenate([np.zeros(WINDOW_S * RATE - len(a), np.float32), a])   # model wants left padding
        f = self.features(a, sampling_rate=RATE, return_tensors="np", do_normalize=True).input_features
        return float(self.session.run(None, {"input_features": f.astype(np.float32)})[0].ravel()[0])


def pause_needed(probability: float) -> int:
    """How much trailing silence ends a turn the model rates this complete."""
    return next(ms for p, ms in STEPS if probability >= p)
