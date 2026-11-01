"""Jarvis core: mic -> wake/VAD -> STT -> LLM+tools -> TTS, state streamed to the island over WebSocket."""
import asyncio
import ctypes
import json
import re
import logging
import sys
import time

ctypes.windll.shcore.SetProcessDpiAwareness(2)   # real pixel coordinates for screenshots / clicks

import keyboard
from websockets.asyncio.server import serve

import hands
import reflexes
from activities import Activities
from brain import Brain
from config import AUDIO_LOG, AUDIO_LOG_KEEP, HOTKEY, MIC_RATE, WS_HOST, WS_PORT
from ears import Ears
from eyes import Eyes
from mouth import Mouth
from stt import STT
from turn import unfinished

log = logging.getLogger("jarvis")
YES = ("да", "давай", "конечно", "подтверждаю", "выполняй", "ага", "ок", "окей", "угу",
       "yes", "yeah", "sure", "do it", "go ahead", "confirm", "okay", "ok")


MESSENGERS = {"ayugram.exe", "telegram.exe"}


class LexiconFeeder:
    """Feeds the recogniser's name lexicon: installed apps once, chat titles whenever the messenger is seen.
    Persisted, so names learnt in one session are recognised in the next."""

    def __init__(self, target):
        self.target = target
        self.file = AUDIO_LOG.parent.parent / "cache" / "lexicon.json"
        try:
            self.names = set(json.loads(self.file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            self.names = set()
        self.names |= set(hands.APP_ALIASES.values()) | {"YouTube", "Spotify", "Discord", "Helium", "AyuGram"}
        target.add(self.names)

    def learn_from(self, snap):
        if snap.exe.lower() not in MESSENGERS:
            return
        new = {re.split(r"[,\n]", e.name)[0] for e in snap.elements
               if e.kind in ("ListItem", "DataItem") and e.name} - self.names
        if new:
            self.names |= new
            self.target.add(new)
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(sorted(self.names), ensure_ascii=False), encoding="utf-8")


def save_command(pcm, text: str, lang: str):
    """Keep the last AUDIO_LOG_KEEP commands (audio + transcript) for evaluating recognisers on this voice."""
    import soundfile as sf
    AUDIO_LOG.mkdir(parents=True, exist_ok=True)
    name = f"{time.strftime('%Y%m%d-%H%M%S')}.wav"
    sf.write(AUDIO_LOG / name, pcm, MIC_RATE)
    with (AUDIO_LOG / "index.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"file": name, "text": text, "lang": lang}, ensure_ascii=False) + "\n")
    for old in sorted(AUDIO_LOG.glob("*.wav"))[:-AUDIO_LOG_KEEP]:
        old.unlink()


def lang_of(text: str) -> str:
    """Voice language follows the sentence itself, so Russian text is never read with the English voice."""
    cyr = len(re.findall(r"[а-яё]", text, re.I))
    lat = len(re.findall(r"[a-z]", text, re.I))
    return "ru" if cyr >= lat else "en"


class Island:
    """Broadcasts state to every connected UI; mic/speaker level is throttled to ~30 fps."""

    def __init__(self):
        self.clients = set()
        self.snapshot = {"t": "state", "s": "loading"}
        self.level = 0.0
        self.spoken = lambda: 0        # chars of the reply already voiced (karaoke)
        self.extra = lambda: []        # other snapshots a new client needs (live activities)

    async def start(self):
        async def handler(ws):
            self.clients.add(ws)
            for msg in [self.snapshot, *self.extra()]:
                await ws.send(json.dumps(msg, ensure_ascii=False))
            try:
                async for msg in ws:
                    if json.loads(msg).get("t") == "activate":
                        self.on_activate()
            finally:
                self.clients.discard(ws)
        await serve(handler, WS_HOST, WS_PORT)
        asyncio.create_task(self._levels())

    def state(self, s, **kw):
        self.snapshot = {"t": "state", "s": s, **kw}
        self._send(self.snapshot)

    def send(self, msg):
        self._send(msg)

    def _send(self, msg):
        data = json.dumps(msg, ensure_ascii=False, default=str)
        for ws in list(self.clients):
            asyncio.create_task(ws.send(data))

    async def _levels(self):
        last, last_spoken = -1.0, -1
        while True:
            await asyncio.sleep(1 / 30)
            if abs(self.level - last) > 0.01:
                last = self.level
                self._send({"t": "level", "v": round(self.level, 3)})
            if (n := self.spoken()) != last_spoken:
                last_spoken = n
                self._send({"t": "spoken", "n": n})


class Jarvis:
    def __init__(self):
        self.island = Island()
        self.island.on_activate = lambda: self.activate(preroll=False)
        self.task: asyncio.Task | None = None
        self.answer: asyncio.Future | None = None
        self.lang = "ru"
        self.voice_wake = False   # current command was started by the wake word (must be verified)
        self.live_task: asyncio.Task | None = None
        self.live = (0, "")               # (samples covered, raw transcript) of the latest live caption
        self.live_complete = False        # live caption already is a complete reflex command
        self.spec: tuple[str, asyncio.Task] | None = None   # speculative LLM step for a stable live caption
        self.live_text = ""

    def _level(self, v):
        self.island.level = v

    async def boot(self):
        self.loop = asyncio.get_running_loop()
        await self.island.start()
        self.brain = Brain(context=self.context)
        warm = asyncio.create_task(self.brain.warm())
        self.stt = await asyncio.to_thread(STT)
        self.mouth = await asyncio.to_thread(Mouth, self._level)
        await warm
        self.ears = Ears(on_wake=lambda: self.loop.call_soon_threadsafe(self.activate, True),
                         on_command=lambda pcm: self.loop.call_soon_threadsafe(self.on_command, pcm),
                         on_level=self._level)
        self.ears.muted = self.mouth.speaking
        self.ears.short_end = lambda: self.live_complete
        self.ears.dangling = lambda: unfinished(self.live_text)
        self.lexicon = LexiconFeeder(self.stt.lexicon)
        self.eyes = hands.eyes = Eyes(on_vision=lambda msg: self.loop.call_soon_threadsafe(self.island.send, msg),
                                      on_snapshot=self.lexicon.learn_from)
        self.activities = Activities(push=self.island.send, announce=self.announce)
        self.island.extra = lambda: [self.activities.snapshot()]
        self.island.spoken = self.mouth.spoken_chars
        hands.on_timer = lambda minutes, label: self.loop.call_soon_threadsafe(
            self.activities.add_timer, minutes, label)
        asyncio.create_task(self.activities.watch_media())
        keyboard.add_hotkey(HOTKEY, lambda: self.loop.call_soon_threadsafe(self.activate, False), suppress=True)
        self.ears.start()
        self.mouth.reset_progress()
        self.island.state("speaking", reply="Все системы в норме, сэр.")
        self.mouth.say("Все системы в норме, сэр.", "ru")
        self.mouth.precache(reflexes.CANNED)
        await self.idle_after_speech()

    def context(self) -> str:
        """What the LLM should know about the PC right now (runs off the event loop)."""
        from eyes import IGNORED_EXES
        snap = self.eyes.snapshot
        active = f"active window: {snap.title[:60]!r} ({snap.exe})" if snap else "active window: unknown"
        wins = [f"{title[:40]!r} ({exe})" for _, title, exe in hands._app_windows()
                if exe.lower() not in IGNORED_EXES | {"explorer.exe", "textinputhost.exe"}][:10]
        media = self.activities.media
        playing = f"; now playing: {media['title']} - {media['artist']}" if media and media["playing"] else ""
        return f"{active}; open windows: {', '.join(wins)}{playing}"

    # --- events ---

    def activate(self, preroll: bool):
        """Wake word or hotkey: interrupt whatever is happening and listen."""
        self.mouth.stop()
        self.eyes.prefetch()                  # read the active window while the user is still talking
        if self.task and not self.task.done() and not self.answer:
            log.info("interrupted the running command (new activation)")
            self.task.cancel()
        self.voice_wake = preroll
        if not preroll:
            self.ears.listen()
        self.island.state("listening")
        self.start_live()

    def start_live(self):
        if self.live_task and not self.live_task.done():
            self.live_task.cancel()
        self.live_task = asyncio.create_task(self.live_caption())

    async def live_caption(self):
        """While the user talks, re-transcribe the growing recording (~150 ms a pass on the CPU) and show it.
        The last pass doubles as the final transcript when it already covers the end of speech, and a
        caption that is a complete reflex command lets the endpointer stop listening sooner."""
        shown = ""
        self.live, self.live_complete, self.live_text = (0, ""), False, ""
        while True:
            await asyncio.sleep(0.25)
            pcm = self.ears.snapshot()
            if pcm is None:
                return
            if len(pcm) < 8000:
                continue
            raw = await asyncio.to_thread(self.stt.raw, pcm)
            self.live = (len(pcm), raw)
            text, _, _ = self.stt.finish(raw, after_wake=self.voice_wake)
            self.live_text = text
            # a shorter end-of-speech pause only when the caption is a whole command AND stopped changing:
            # "открой телеграм" mid-way through "открой телеграм и напиши Леше" must not cut the user off
            self.live_complete = bool(text) and text == shown and reflexes.match(text) is not None
            self.speculate(text, stable=text == shown)
            if text and text != shown and self.ears.snapshot() is not None:
                shown = text
                self.island.state("listening", live=text)

    def speculate(self, text: str, stable: bool):
        """Start the LLM on a caption that stopped changing, before the end-of-speech pause runs out.
        Only the decision is computed; tools run after the user has really finished (see handle)."""
        if self.spec and self.spec[0] != text:
            self.spec[1].cancel()
            self.spec = None
        if (stable and not self.spec and len(text.split()) >= 2 and not self.live_complete
                and reflexes.match(text) is None):
            self.spec = (text, asyncio.create_task(self.brain.draft(text, lang_of(text))))

    async def take_spec(self, text: str):
        """The speculative draft if it was made for exactly this text, else None (and drop it)."""
        spec, self.spec = self.spec, None
        if not spec:
            return None
        if spec[0] != text:
            spec[1].cancel()
            return None
        try:
            return await spec[1]
        except (asyncio.CancelledError, Exception):
            return None

    def on_command(self, pcm):
        if self.answer and not self.answer.done():
            self.answer.set_result(pcm)
            return
        if pcm is None:
            log.info("ignored: no speech after activation")
            self.go_idle()
            return
        self.task = asyncio.create_task(self.handle(pcm))

    def announce(self, label):
        text = f"Сэр, время вышло: {label}." if self.lang == "ru" else f"Sir, your timer is up: {label}."
        self.mouth.reset_progress()
        self.island.state("speaking", reply=text)
        self.mouth.say(text, lang_of(text))
        asyncio.create_task(self.idle_after_speech())

    # --- flow ---

    async def handle(self, pcm):
        self.ears.wake_mode()                 # "Джарвис" can interrupt while thinking
        self.island.state("thinking")
        t0 = time.time()
        if self.live_task:
            self.live_task.cancel()
        covered, raw = self.live
        reused = covered >= len(pcm) - int(0.3 * MIC_RATE)   # live pass already heard everything said
        if not reused:
            raw = await asyncio.to_thread(self.stt.raw, pcm)
        text, lang, woke = self.stt.finish(raw, after_wake=self.voice_wake)
        turn_p, silence = getattr(self.ears, "last_turn", (None, 0))
        log.info("heard [%s] %.2fs%s wake=%s turn=%s/%dms: %s", lang, time.time() - t0, " (live)" if reused else "",
                 woke, f"{turn_p:.2f}" if turn_p is not None else "-", silence, text)
        asyncio.get_running_loop().run_in_executor(None, save_command, pcm, raw, lang)
        # Vosk already heard the wake word; the recogniser often drops or mangles it ("чарлиз", nothing at all),
        # so a real command is never thrown away for that. Only a near-empty transcript is a false alarm.
        if self.voice_wake and not woke and len(text.split()) < 2:
            log.info("ignored: wake word not confirmed and nothing said (%r)", raw)
            return self.go_idle()
        if len(text) < 2:
            log.info("ignored: empty command (%r)", raw)
            return self.go_idle()
        self.lang = lang
        self.island.state("thinking", heard=text)
        self.mouth.reset_progress()
        say = lambda s: self.mouth.say(s, lang_of(s))
        ui = lambda s, **kw: self.island.state(s, heard=text, **kw)
        route = "reflex"
        try:
            reply = await self.brain.reflex(text, lang, say, ui, self.confirm)
            if reply is None:
                prepared = await self.take_spec(text)
                route = "llm (speculative)" if prepared else "llm"
                reply = await self.brain.run(text, lang, say=say, ui=ui, confirm=self.confirm, prepared=prepared)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("brain failed")
            route = "error"
            reply = "Прошу прощения, сэр, произошёл сбой." if lang == "ru" else "My apologies, sir, something failed."
            self.mouth.say(reply, lang)
            self.island.state("speaking", heard=text, reply=reply)
        log.info("replied via %s %.2fs: %s", route, time.time() - t0, reply)
        await self.idle_after_speech(follow_up=reply.endswith("?"))

    async def confirm(self, question, detail=None) -> bool:
        self.mouth.reset_progress()
        self.island.state("confirm", reply=question, detail=detail)
        self.mouth.say(question, lang_of(question))
        while self.mouth.speaking():
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.4)              # let the speaker tail die out
        self.answer = self.loop.create_future()
        self.ears.listen()
        self.start_live()
        try:
            pcm = await self.answer
        finally:
            self.answer = None
            self.ears.wake_mode()
        if pcm is None:
            return False
        text, _, _ = await asyncio.to_thread(self.stt.transcribe, pcm)
        ok = any(w in text.lower() for w in YES) and "нет" not in text.lower()
        log.info("confirm %r -> %s", text, ok)
        self.island.state("thinking")
        return ok

    async def idle_after_speech(self, follow_up=False):
        await asyncio.sleep(0.2)
        while self.mouth.speaking():
            await asyncio.sleep(0.05)
        if follow_up:
            await asyncio.sleep(0.4)          # let the speaker tail die out
            self.voice_wake = False
            self.ears.listen()
            self.island.state("listening")
            self.start_live()
        else:
            self.go_idle()

    def go_idle(self):
        self.ears.wake_mode()
        self.island.state("idle")


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout)])
    await Jarvis().boot()
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
