"""Speech to text: GigaAM multilingual (Sber, CTC, ONNX) on the CPU.

Measured on Jarvis commands (scripts/stt_compare.py): 4.1% WER at ~150 ms, against 5.6% at ~290 ms for
whisper-large-v3-turbo on the GPU. Running on the CPU also returns ~2 GB of VRAM to the LLMs; with
the GPU full, Windows silently spills video memory to RAM and everything on it gets 10-40x slower.

The model writes Russian in Cyrillic and English in Latin, lower-case, without punctuation, so the
language of an utterance is read off the transcript itself. Names it cannot know (contacts, apps) are
snapped to a lexicon the rest of Jarvis keeps filled (see Lexicon).
"""
import difflib
import re
import threading

import numpy as np
import onnx_asr

from config import STT_MODEL
from resolve import stem, translit

# The recogniser spells the name many ways (джарвис, джарвес, джарис, жарвис, джервис, jarvis, jervis):
# a word counts as the wake word when its transliteration sounds close enough to one of these.
WAKE_FORMS = ("dzharvis", "jarvis", "zharvis", "charvis")
# Measured on saved commands: real misspellings score 0.57-1.0 ("чарлиз" 0.57, "джарлис" 0.88); ordinary
# words score up to ~0.71 ("джинсы" 0.67, "дарвин" 0.71). So the bar is low only right after the wake-word
# spotter fired (the first word almost surely IS the mangled name) and strict otherwise (hotkey).
WAKE_SIMILARITY = {True: 0.55, False: 0.72}
LEADING = {"эй", "hey", "ok", "окей", "привет", "слушай", "хей", "хэллоу", "hello", "хеллоу"}


class Lexicon:
    """Proper names worth recognising: contacts seen in the messenger, installed apps, brands.

    A recogniser without context hears "Тедди" for a contact called "Teddy" or "аюграм" for "AyuGram";
    a transcript word that sounds like a known name (same stem, or >= 0.8 similar after transliteration)
    is replaced by the name. Ordinary words are left alone: only words that are close to a name change."""

    def __init__(self):
        self.names: dict[str, str] = {}          # comparable key -> display form
        self._lock = threading.Lock()

    def add(self, names):
        with self._lock:
            for n in names:
                n = n.strip()
                if 3 <= len(n) <= 40:
                    for w in re.findall(r"[\wёЁ]+", n):
                        if len(w) >= 4:
                            self.names.setdefault(translit(stem(w)), w)

    def correct(self, text: str) -> str:
        with self._lock:
            keys = list(self.names)

        def fix(m):
            w = m.group()
            if len(w) < 4:
                return w
            k = translit(stem(w))
            if k in self.names:          # already a correct spelling of a known name (any case ending)
                return w
            best = difflib.get_close_matches(k, keys, n=1, cutoff=0.8)
            return self.names[best[0]] if best else w

        return re.sub(r"[\wёЁ]+", fix, text) if keys else text


class STT:
    def __init__(self):
        self.model = onnx_asr.load_model(STT_MODEL)
        self.lexicon = Lexicon()
        self.model.recognize(np.zeros(16000, np.float32), sample_rate=16000)   # warm up

    def transcribe(self, pcm: np.ndarray) -> tuple[str, str, bool]:
        """Returns (command without wake word, "ru"|"en", whether a wake word was heard)."""
        raw = self.raw(pcm)
        return self.finish(raw)

    def raw(self, pcm: np.ndarray) -> str:
        return self.model.recognize(pcm, sample_rate=16000).strip()

    def finish(self, raw: str, after_wake: bool = False) -> tuple[str, str, bool]:
        """after_wake: the wake-word spotter fired, so a name-like first word is the wake word."""
        text = self.lexicon.correct(raw)
        text = text[:1].upper() + text[1:]
        return strip_wake(text, after_wake), lang_of(text), heard_wake(text, after_wake)


def lang_of(text: str) -> str:
    cyr = len(re.findall(r"[а-яё]", text, re.I))
    lat = len(re.findall(r"[a-z]", text, re.I))
    return "en" if lat > 2 * cyr else "ru"     # Russian with an English brand name is still Russian


def _is_wake(word: str, lenient: bool) -> bool:
    w = translit(word.lower())
    return len(w) >= 4 and max(difflib.SequenceMatcher(None, w, f).ratio() for f in WAKE_FORMS) >= WAKE_SIMILARITY[lenient]


def _wake_at(text: str, lenient: bool):
    """End offset of the wake word if the text starts with it (one greeting word may come first)."""
    words = list(re.finditer(r"[\wёЁ]+", text))
    for i, m in enumerate(words[:2]):
        if _is_wake(m.group(), lenient):
            return m.end()
        if m.group().lower() not in LEADING:
            break
    return None


def heard_wake(text: str, lenient: bool = False) -> bool:
    return _wake_at(text, lenient) is not None


def strip_wake(text: str, lenient: bool = False) -> str:
    end = _wake_at(text, lenient)
    if end is None:
        return text
    rest = text[end:].strip(" ,.!?")
    if not rest:                  # "привет, джарвис": nothing but a greeting - let him answer it
        return text
    return rest[:1].upper() + rest[1:]
