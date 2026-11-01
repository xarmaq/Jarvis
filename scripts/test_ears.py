import sys, time, threading, numpy as np, subprocess, soundfile as sf
sys.path.insert(0, "core")
from faster_qwen3_tts import FasterQwen3TTS
from ears import Ears, BLOCK
from stt import STT
tts = FasterQwen3TTS.from_pretrained("Qwen/Qwen3-TTS-12Hz-0.6B-Base")
rt = open("voices/jarvis_en.txt", encoding="utf-8").read()
def speech(text):
    a = np.concatenate([c for c, sr, _ in tts.generate_voice_clone_streaming(text=text, language="Russian", ref_audio="voices/jarvis_en.wav", ref_text=rt)])
    sf.write("scripts/_t.wav", a, 24000)
    pcm = subprocess.run(["ffmpeg","-loglevel","error","-i","scripts/_t.wav","-ar","16000","-f","s16le","-"],capture_output=True).stdout
    return np.frombuffer(pcm, np.int16)
stt = STT()
for text in ["Джарвис, сколько сейчас времени?", "Привет, как у тебя дела сегодня?", "Джарвис", "Jarvis, open the browser please."]:
    ev = {"wake": None, "cmd": None}; done = threading.Event()
    def on_cmd(pcm): ev.__setitem__("cmd", pcm); done.set()
    ears = Ears(on_wake=lambda: ev.__setitem__("wake", time.time()), on_command=on_cmd, on_level=lambda v: None)
    threading.Thread(target=ears._loop, daemon=True).start()
    sig = np.concatenate([np.zeros(16000, np.int16), speech(text), np.zeros(16000 * 2, np.int16)])
    t0 = time.time()
    for i in range(0, len(sig) - BLOCK, BLOCK):
        ears.q.put(sig[i:i + BLOCK]); time.sleep(0.08)
        if done.is_set(): break
    done.wait(6)
    heard = stt.transcribe(ev["cmd"]) if ev["cmd"] is not None else None
    print(f"{text!r}: wake={'yes' if ev['wake'] else 'no'} cmd={heard}")
