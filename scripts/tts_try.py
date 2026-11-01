import sys, numpy as np, soundfile as sf
from faster_qwen3_tts import FasterQwen3TTS
m = FasterQwen3TTS.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-Base")
rt = open("voices/jarvis_ru.txt", encoding="utf-8").read()
text = "Слушаюсь, сэр. Открываю браузер и включаю вашу любимую музыку. Погода в Киеве сегодня солнечная, плюс двенадцать."
for _ in range(2):
    a = np.concatenate([c for c, sr, _ in m.generate_voice_clone_streaming(text=text, language="Russian", ref_audio="voices/jarvis_ru.wav", ref_text=rt, chunk_size=8)])
sf.write("voices/try_ru_x1.0.wav", a, 24000); print(len(a)/24000)
