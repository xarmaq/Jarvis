import sys, time, torch, numpy as np, soundfile as sf
from faster_qwen3_tts import FasterQwen3TTS
name = sys.argv[1]
t=time.time(); m = FasterQwen3TTS.from_pretrained(f"Qwen/Qwen3-TTS-12Hz-{name}-Base"); print("load", time.time()-t)
for lang, ref, text in [("Russian","ru","Слушаюсь, сэр. Открываю браузер и включаю вашу любимую музыку."),
                        ("English","en","Of course, sir. Opening the browser and playing your favourite music.")]:
    rt = open(f"voices/jarvis_{ref}.txt", encoding="utf-8").read()
    for i in range(3):
        t=time.time(); first=None; chunks=[]
        for audio, sr, timing in m.generate_voice_clone_streaming(text=text, language=lang, ref_audio=f"voices/jarvis_{ref}.wav", ref_text=rt, chunk_size=8):
            if first is None: first=time.time()-t
            chunks.append(audio)
        a=np.concatenate(chunks); el=time.time()-t
        print(name, lang, f"TTFA {first:.2f}s total {el:.2f}s audio {len(a)/sr:.2f}s RTF {el/(len(a)/sr):.2f}")
    sf.write(f"voices/test_fast_{name}_{ref}.wav", a, sr)
print("vram GB", torch.cuda.max_memory_allocated()/1e9)
