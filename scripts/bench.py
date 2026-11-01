"""Latency of each perception/decision path on the current foreground window.

usage: .venv/Scripts/python scripts/bench.py
Prints median ms per path. "before" columns are the measurements of the previous implementation
(naive UIA WalkControl, screenshot -> general VLM, every command through the LLM).
"""
import ctypes
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))
ctypes.windll.shcore.SetProcessDpiAwareness(2)

import grounding  # noqa: E402
import reflexes  # noqa: E402
from eyes import OCR, Eyes, grab  # noqa: E402

BEFORE = {"reflex": "≈1000 (LLM)", "ui_list": "3000", "read": "5800 (VLM)", "click": "—"}


def med(fn, n=5):
    times = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times)


def main():
    eyes = Eyes()
    time.sleep(1.5)
    snap = eyes.fresh()
    print(f"window: {snap.exe}, {len(snap.elements)} elements\n")
    rows = [
        ("reflex", "command parse (no LLM)", med(lambda: reflexes.match("сделай громкость тридцать"), 50)),
        ("ui_list", "clickable elements, warm cache", med(lambda: eyes.fresh().interactive())),
        ("ui_list_cold", "clickable elements, cold UIA walk", med(lambda: eyes.call(eyes._refresh), 3)),
        ("read", "visible text via UIA", med(lambda: eyes.fresh().texts())),
        ("ocr", "visible text via Windows OCR (ru+en)", med(lambda: OCR().read(snap.rect), 3)),
    ]
    target = next((e.name for e in snap.interactive() if e.name and len(e.name) > 3), "the close button")
    rows.append(("click", "Holo3.1 pixel grounding (1600px)",
                 med(lambda: grounding.locate(grab(snap.rect, max_w=1600), target), 3)))
    print(f"{'path':14} {'what':40} {'now, ms':>9}  before, ms")
    for key, what, ms in rows:
        print(f"{key:14} {what:40} {ms:9.1f}  {BEFORE.get(key, '')}")


if __name__ == "__main__":
    main()
