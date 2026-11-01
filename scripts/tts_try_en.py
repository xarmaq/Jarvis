import numpy as np, soundfile as sf
from faster_qwen3_tts import FasterQwen3TTS
m = FasterQwen3TTS.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-Base")
rt = open("voices/jarvis_en.txt", encoding="utf-8").read()
text = "Of course, sir. Opening the browser and playing your favourite playlist. It's twelve degrees and sunny outside."
for _ in range(2):
    a = np.concatenate([c for c, sr, _ in m.generate_voice_clone_streaming(text=text, language="English", ref_audio="voices/jarvis_en.wav", ref_text=rt, chunk_size=8)])
sf.write("voices/try_en.wav", a, 24000)
