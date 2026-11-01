"""Agent evaluation: does Jarvis pick the right actions? Real LLMs and real tool schemas, fake tool bodies.

usage: .venv/Scripts/python scripts/agent_eval.py
Each scenario is a spoken request plus a check over the tool calls the agent made. Tools are replaced by
fakes that return what the real ones would, so nothing is clicked, typed or sent.
"""
import asyncio
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

import brain  # noqa: E402
import hands  # noqa: E402

SCREEN = ("Window: Папа (AyuGram.exe)\nПапа\nМы выезжаем из магазина\nКупи хлеб по дороге\n"
          "Write a message...")
SPOTIFY = ("Window: Spotify - Web Player - Helium (chrome.exe)\nHome\nSearch\nYour Library\nLiked Songs\n"
           "Playlist • 245 songs\nRecently played\nPlay\nNow playing bar")
FAKE = {
    "send_message": lambda contact, text, app="telegram": f"Sent to {contact.title()}: «{text}»",
    "open_chat": lambda contact, app="telegram": f"Opened chat '{contact.title()}'.",
    "read_chat": lambda contact="", app="telegram": SCREEN,
    "read_screen": lambda app="": SPOTIFY if app in ("browser", "helium") else SCREEN,
    "click": lambda target, app="", double=False: f"Clicked '{target}' [Button].",
    "type_into": lambda target, text, submit=False, app="": f"Entered text into '{target}'.",
    "open_app": lambda name: f"App '{name}' not found." if "spotify" in name.lower() else f"Opened {name}.",
    "web_search": lambda query, site="google": f"Searching {site} for {query} in Helium.",
    "open_url": lambda url: f"Opened {url} in Helium.",
}


def called(calls, name, **must):
    return any(c["tool"] == name and all(str(v).lower() in str(c["args"].get(k, "")).lower() for k, v in must.items())
               for c in calls)


SCENARIOS = [
    # from the live log: Spotify is not installed -> open the web player without asking
    ("включи музыку в спотифай", lambda c: called(c, "open_url", url="spotify")),
    # from the live log: it read the screen, said "Сейчас включу их." and stopped
    ("посмотри и включи мои любимые треки в спотифай в браузере",
     lambda c: called(c, "click", target="liked") or called(c, "click", target="любим") or called(c, "click", target="play")),
    ("напиши папе привет", lambda c: called(c, "send_message", contact="пап", text="привет")),
    ("найди Лешу и напиши ему: что тебе надо?", lambda c: called(c, "send_message", contact="леш", text="что тебе надо")),
    ("что мне пишет папа?", lambda c: called(c, "read_chat", contact="пап") or called(c, "read_screen")),
    ("открой чат с Андреем", lambda c: called(c, "open_chat", contact="андре")),
    ("нажми на кнопку прикрепить файл", lambda c: called(c, "click", target="прикреп")),
    ("найди в интернете курс биткоина", lambda c: called(c, "web_search", query="биткоин")),
    ("открой хелиум и найди погоду в Киеве",
     lambda c: called(c, "web_search", query="погод") or called(c, "open_url", url="погод")),
    ("объясни что мне пишет папа", lambda c: called(c, "read_chat") or called(c, "read_screen")),
    ("прочитай что написано на экране", lambda c: called(c, "read_screen")),
    ("ответь папе что я буду через час", lambda c: called(c, "send_message", contact="пап", text="час")),
]


async def main():
    logging.basicConfig(level=logging.INFO, format="        %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    hands.BY_NAME = {**hands.BY_NAME, **FAKE}
    b = brain.Brain(context=lambda: "active window: 'Claude' (claude.exe); open windows: 'Claude' (claude.exe), 'AyuGram' (AyuGram.exe)")
    await b.warm()
    passed = 0
    for text, check in SCENARIOS:
        b.history = []
        steps: list = []

        def ui(state, **kw):
            if kw.get("steps") is not None:
                steps[:] = kw["steps"]

        t = time.perf_counter()
        reply = await b.run(text, "ru", say=lambda s: None, ui=ui, confirm=None)
        dt = time.perf_counter() - t
        ok = check(steps)
        passed += ok
        calls = ", ".join(f"{s['tool']}({', '.join(f'{k}={v!r}' for k, v in s['args'].items())})" for s in steps)
        print(f"{'PASS' if ok else 'FAIL'} {dt:5.1f}s  {text!r}\n        {calls or '(no tools)'} -> {reply!r}")
    print(f"\n{passed}/{len(SCENARIOS)} passed")


if __name__ == "__main__":
    asyncio.run(main())
