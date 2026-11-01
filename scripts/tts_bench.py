import sys, time, torch, soundfile as sf
from qwen_tts import Qwen3TTSModel
name = sys.argv[1]
m = Qwen3TTSModel.from_pretrained(f"Qwen/Qwen3-TTS-12Hz-{name}-Base", device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa")
for lang, ref, text in [("Russian", "ru", "Слушаюсь, сэр. Открываю браузер и включаю вашу любимую музыку."),
                        ("English", "en", "Of course, sir. Opening the browser and playing your favourite music.")]:
    p = m.create_voice_clone_prompt(ref_audio=f"voices/jarvis_{ref}.wav", ref_text=open(f"voices/jarvis_{ref}.txt", encoding="utf-8").read())
    for i in range(2):
        t = time.time(); wavs, sr = m.generate_voice_clone(text=text, language=lang, voice_clone_prompt=p); torch.cuda.synchronize()
        el = time.time() - t; print(name, lang, f"gen {el:.2f}s audio {len(wavs[0])/sr:.2f}s RTF {el/(len(wavs[0])/sr):.2f}")
    sf.write(f"voices/test_{name}_{ref}.wav", wavs[0], sr)
print("vram GB", torch.cuda.max_memory_allocated()/1e9)
