from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LLM_MODEL = "qwen3.5:9b"          # also used for screen vision
DEEP_MODEL = "qwen3.6:35b-a3b"     # MoE, 3B active: multi-step app tasks and anything the fast model fumbles
# Per-model Ollama options. They must never change between calls (a different num_ctx/num_gpu reloads the model).
# The MoE keeps only 4 layers on the GPU: with STT+TTS+9B+Holo resident, more makes Ollama evict the others
# or fail CUDA init (measured: 4 layers -> all four models resident, ~2.4 s per agent step, 19-24 tok/s).
MODEL_OPTIONS = {
    "qwen3.5:9b": {"num_ctx": 12288},
    "qwen3.6:35b-a3b": {"num_ctx": 12288, "num_gpu": 4},
    "ahmadwaqar/holo-3.1:4b": {"num_ctx": 8192},
}
GROUNDING_MODEL = "ahmadwaqar/holo-3.1:4b"   # H Company Holo3.1-4B: where to click on a screenshot
STT_MODEL = "gigaam-multilingual-large-ctc"   # onnx-asr id; CPU (see stt.py for the measurements)
TTS_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
VOSK_MODELS = [(ROOT / "models" / "vosk-model-small-ru-0.22", "джарвис"),
               (ROOT / "models" / "vosk-model-small-en-us-0.15", "jarvis")]

# what the user means by generic names
BROWSER = "Helium"
APP_ALIASES = {
    "browser": BROWSER, "браузер": BROWSER, "chrome": BROWSER, "google chrome": BROWSER, "web browser": BROWSER,
    "telegram": "AyuGram", "телеграм": "AyuGram", "телеграмм": "AyuGram", "tg": "AyuGram",
}

VOICES = {
    "ru": (ROOT / "voices" / "jarvis_ru.wav", ROOT / "voices" / "jarvis_ru.txt", "Russian"),
    "en": (ROOT / "voices" / "jarvis_en.wav", ROOT / "voices" / "jarvis_en.txt", "English"),
}

CONFIRM_DANGEROUS = False      # True: shutdown, PowerShell, deleting, closing apps wait for a spoken "да"

SPEED = {"ru": 1.0, "en": 1.0}   # speaking-rate multiplier per language (pitch unchanged)

WS_HOST, WS_PORT = "127.0.0.1", 8765
HOTKEY = "ctrl+space"

MIC_RATE = 16000
# end of a command: trailing silence picked by the turn model (turn.py STEPS: 350 / 600 / 1000 ms)
SILENCE_END_SHORT_MS = 450  # ... when the live caption is a complete, stable reflex command ("громкость 30")
NO_SPEECH_TIMEOUT_S = 5   # listening gives up if nothing is said
MAX_COMMAND_S = 20
HISTORY_TTL_S = 300
AUDIO_LOG = ROOT / "logs" / "audio"   # recent commands, for scripts/stt_compare.py on the user's own voice
AUDIO_LOG_KEEP = 200       # forget the conversation after 5 idle minutes
