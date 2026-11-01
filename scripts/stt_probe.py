import sys, time, subprocess, numpy as np
sys.path.insert(0, "core")
from stt import STT
pcm = np.frombuffer(subprocess.run(["ffmpeg","-loglevel","error","-i","scripts/_ru.wav","-ar","16000","-f","f32le","-"],capture_output=True).stdout, np.float32)
s = STT()
for _ in range(3):
    t = time.perf_counter(); r = s.transcribe(pcm); dt = time.perf_counter() - t
print(f"transcribe {dt*1000:.0f} ms -> {r}")
