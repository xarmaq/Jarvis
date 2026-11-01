"""LLM agent: runs tool calls, then hands the short final answer to TTS sentence by sentence."""
import asyncio
import json
import logging
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import comtypes
import ollama

import hands
import reflexes
from config import CONFIRM_DANGEROUS, DEEP_MODEL, GROUNDING_MODEL, HISTORY_TTL_S, LLM_MODEL, MODEL_OPTIONS

log = logging.getLogger("jarvis")

# Static on purpose: everything that changes per turn (time, windows, language) goes into the user message,
# so Ollama keeps the system prompt + tool schemas (~4k tokens) in its KV cache and skips that prefill.
SYSTEM = """You are J.A.R.V.I.S., Tony Stark's AI butler, running locally on the user's Windows 11 PC and controlling it.
Personality: calm, loyal, polite, a touch of dry British wit. Call the user "сэр" (Russian) / "sir" (English).

SPEECH: your words are spoken aloud. One short sentence, about twelve words at most; two only when a question needs it. No markdown, lists, emojis, URLs or code. Reply only in the language given in the context line; never mix languages.

ACTING - the most important rules:
1. When the user asks for anything on the computer, DO it with tools at once. Never answer "I don't see it", "there is no such", "please clarify" before you have looked: read_screen, click or open_chat first. Search; do not ask.
2. Never say you did something unless a tool did it in this turn and returned success. Your memory of earlier turns is not proof: check the screen.
3. Pass `app` to click / type_into / read_screen / type_text when the user names an app or it is obvious (messages -> "telegram", sites -> "browser"); otherwise they act on the active window from the context line. Never type into Jarvis or a window the user did not mean.
4. When a tool fails, try another way (another wording for click, ui_elements to look around, read_screen to see what happened). Give up only after two different attempts, and say what you saw.
5. Use people's and things' names exactly as the user said them (a different case ending is fine: "Леше" -> "Леша"). Never invent surnames or details.
6. Your first reply to any request about the computer is a tool call, never words. Speak only after the tools
   have run, in the past tense ("Отправил, сэр.", "Готово, сэр."). Never "Открою…", "Сейчас сделаю…".

The user's PC:
- browser / интернет / сайты / поиск = Helium. web_search and open_url open Helium by themselves; to just open the browser use open_app("browser"). open_url only takes real site addresses - never guess one from an app name.
- телеграм / Telegram / сообщения = AyuGram. To message someone use send_message (one call does everything). To read a chat use read_chat. To open one, open_chat.
- Minimise / maximise windows with window_control; close_app only when told to close.
- An app that is not installed (open_app says "not found") has a website: open it in the browser right away
  (Spotify -> open.spotify.com, Discord -> discord.com/app, YouTube Music -> music.youtube.com). Do not ask.
- Never ask "shall I / могу ли я / нужно ли" for the obvious next step of what the user asked. Ask only when
  the request is truly ambiguous (two different people match a name).
- Web pages in Helium: click / type_into / read_screen / ui_elements with app="browser" act on the page itself
  (its DOM): exact and instant, icon buttons included ("Play", "Like"). ui_elements(app="browser") lists what
  can be clicked, read_screen(app="browser") gives the page text. After a click, check with read_screen.
Seeing and doing in apps: read_screen reads any window instantly. click("description") presses anything visible, in any language: it searches the UI tree and then the screen itself. type_into("field", text) fills a field. ui_elements lists what can be clicked when you need to explore."""

SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")
CONFIRM_TEXT = {
    "close_app": ("закрыть {name}", "close {name}"),
    "run_powershell": ("выполнить команду в PowerShell", "run a PowerShell command"),
    "power": ("{action} компьютера", "{action} the computer"),
    "delete_path": ("удалить {path} в корзину", "move {path} to the Recycle Bin"),
}
POWER_RU = {"shutdown": "выключение", "restart": "перезагрузку", "sleep": "сон", "lock": "блокировку"}


def speakable(text: str) -> str:
    return re.sub(r"[*#`_>\[\]]", "", text).strip()



def _example(user, calls, results, answer):
    """A worked request, as chat messages: teaches the fast model to act first and talk after."""
    out = [{"role": "user", "content": f"[context] reply language: Russian; active window: 'Claude' (claude.exe)\n[user] {user}"},
           {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls]}]
    out += [{"role": "tool", "content": r, "tool_name": n} for (n, _), r in zip(calls, results)]
    return out + [{"role": "assistant", "content": answer}]


# Part of the static prefix (cached by Ollama together with SYSTEM and the tool schemas).
EXAMPLES = [
    *_example("напиши маме что я задержусь", [("send_message", {"contact": "мама", "text": "Я задержусь", "app": "telegram"})],
              ["Sent to Мама: «Я задержусь»"], "Отправил, сэр."),
    *_example("что пишет Лена?", [("read_chat", {"contact": "Лена", "app": "telegram"})],
              ["Window: Лена (AyuGram.exe)\nЛена\nТы придёшь сегодня?"], "Лена спрашивает, придёте ли вы сегодня, сэр."),
    *_example("открой браузер и найди рецепт борща",
              [("web_search", {"query": "рецепт борща", "site": "google"})],
              ["Searching google for рецепт борща in Helium."], "Готово, сэр."),
    *_example("нажми кнопку настройки", [("click", {"target": "кнопка настройки", "app": ""})],
              ["Clicked 'Settings' [Button] in claude.exe."], "Готово, сэр."),
]

ACTION_REQUEST = re.compile(
    r"\b(открой|запусти|закрой|найди|поищи|напиши|отправь|ответь|нажми|кликни|выбери|включи|выключи|сверни|"
    r"разверни|прочитай|прочти|покажи|перейди|зайди|скачай|удали|переключи|поставь|сделай|посмотри|проверь|"
    r"что (?:он|она|там|мне) пиш\w*|open|launch|close|find|search|write|send|reply|click|press|select|"
    r"play|read|show|go to|check)\b", re.I)
CLAIMS_DONE = re.compile(r"\b(готово|сделано|отправ\w*|открыва\w*|открыл\w*|нажал\w*|написал\w*|ищу|"
                         r"done|sent|opened|opening|clicked)\b", re.I)
# Measured with scripts/agent_eval.py: the 9B with one-call skills gets compound app tasks right in ~1.5 s,
# the 35B gets the same answers in 8-12 s. So the big model is used only where judgement matters, and as
# the escalation when the fast one stalls (see the guard in run()).
DEEP_REQUEST = re.compile(r"\b(придумай|объясни|почему|сравни|проанализируй|разберись|реши|посоветуй|"
                          r"explain|why|compare|figure out|advise)\w*", re.I)

# "Открою поиск, сэр." after one step: a promise instead of the work
# "Сейчас включу их." / "Попробую ещё раз." - first-person future: a promise, not a result
PROMISES = re.compile(
    r"\b(сейчас (?:я )?\w+[уюи]\b|попробую|давайте я|минутку|секундочку|включу|открою|найду|сделаю|напишу|отправлю|поищу|нажму|"
    r"запущу|поставлю|переключу|проверю|посмотрю|прочитаю|закрою|сверну|перейду|займусь|покажу|отвечу|"
    r"скачаю|удалю|выберу|введу|кликну|загружу|продолжу|i will|i'll|let me|going to|one moment)\b", re.I)
# "Могу открыть веб-версию?" / "Нужно ли мне закрыть окно?" - asking leave for the obvious next step
ASKS_LEAVE = re.compile(
    r"\b(могу ли|могу я|могу (?:открыть|включить|найти|запустить|закрыть)|нужно ли|надо ли|хотите,? чтобы я|"
    r"хотите ли|открыть ли|включить ли|shall i|should i|do you want me|would you like me)\b[^?]*\?", re.I)
GUARD = ("(system) You answered without using any tool, but the user asked you to act. Do it now with the "
         "tools: look (read_screen), search (click / open_chat) or act. Do not ask, do not say it is not there.")
UNFINISHED = ("(system) You promised to do something but stopped. Finish every part of the user's request now "
              "with tools, then confirm in one short sentence.")
DO_IT = ("(system) Do not ask permission for the obvious next step of what the user asked - do it now with the "
         "tools (for example, an app that is not installed: open its website in the browser).")
REPEATED = ("You already did exactly this a moment ago and it did not get the job done. Do something different: "
            "ui_elements to see what can actually be clicked, read_screen to see the state, or another target.")
NUDGES = (GUARD, UNFINISHED, DO_IT)

# One-shot commands whose tool result says everything: after it succeeds Jarvis answers with a pre-rendered
# phrase instead of a second LLM call (~0.5 s). A tool only counts as "the whole request" when the request
# asks for exactly that kind of thing, so "включи любимые треки" -> open_url is NOT finished by opening a site.
FINISHERS = {
    "send_message": (r"напиш|отправ|ответ|write|send|reply|text", "sent"),
    "open_app": (r"откр|запуст|open|launch|start", "open"),
    "open_url": (r"откр|зайди|open|go to", "open"),
    "close_app": (r"закр|close|quit", "close"),
    "web_search": (r"найди|поищи|загугли|погугли|search|find|google|look up", "search"),
    "set_timer": (r"таймер|напомни|timer|remind", "timer"),
    "media": (r"пауз|продолж|следующ|предыдущ|дальше|pause|resume|next|previous|skip", "done"),
    "set_volume": (r"громк|звук|volume", "done"), "change_volume": (r"громк|звук|тише|громче|volume|louder|quieter", "done"),
    "mute": (r"звук|mute", "done"), "set_brightness": (r"ярк|brightness", "done"),
    "window_control": (r"сверн|разверн|minimi|maximi|restore", "done"),
}
COMPOUND = re.compile(r"\b(и|потом|затем|после|а также|and|then|after)\b", re.I)


def finisher(text: str, steps: list) -> str | None:
    """REPLIES key when this one successful tool call fully answers the request, else None."""
    if len(steps) != 1 or steps[0]["status"] != "done" or COMPOUND.search(text):
        return None
    if len(ACTION_REQUEST.findall(text)) > 1:
        return None
    pattern, reply = FINISHERS.get(steps[0]["tool"], (None, None))
    return reply if pattern and re.search(pattern, text, re.I) else None


def nudge_for(content: str, acted: bool, wants_action: bool) -> str | None:
    """Why a final answer must not be spoken yet, as the message that pushes the model on, or None."""
    if not acted and (wants_action or CLAIMS_DONE.search(content)):
        return GUARD
    if wants_action and ASKS_LEAVE.search(content):
        return DO_IT
    if PROMISES.search(content):
        return UNFINISHED
    return None


class Brain:
    def __init__(self, context=lambda: ""):
        self.client = ollama.AsyncClient()
        self.context = context          # live system state for the prompt, supplied by main
        self.history: list = []
        self.last = 0.0
        self.pool = ThreadPoolExecutor(1, initializer=comtypes.CoInitialize)   # UIA/pycaw need COM

    async def ensure_ollama(self):
        """Ollama's tray app may not be running (it timed out on slow GPU discovery); start the server ourselves."""
        try:
            await self.client.ps()
            return
        except Exception:
            pass
        exe = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Ollama" / "ollama.exe"
        subprocess.Popen([str(exe), "serve"], creationflags=0x08000000,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(120):
            await asyncio.sleep(0.5)
            try:
                await self.client.ps()
                return
            except Exception:
                pass
        raise RuntimeError("Ollama did not start")

    async def warm(self):
        await self.ensure_ollama()
        # same num_ctx as chat(), otherwise Ollama reloads the model on the first real request
        # strictly one after another, small models first: parallel loads race for VRAM and crash CUDA init
        for model in (LLM_MODEL, GROUNDING_MODEL, DEEP_MODEL):
            try:
                await self.client.generate(model=model, prompt="", keep_alive=-1, options=MODEL_OPTIONS[model])
            except Exception as e:
                log.warning("could not load %s: %s", model, e)
        # prime the KV cache with the static prefix (system prompt + examples + ~4k tokens of tool schemas):
        # otherwise the first real request pays that prefill, 15-18 s on the CPU-offloaded 35B
        for model in (LLM_MODEL, DEEP_MODEL):
            t0 = time.time()
            try:
                await self._complete(model, [{"role": "system", "content": SYSTEM}, *EXAMPLES,
                                             {"role": "user", "content": "[context] reply language: Russian\n[user] привет"}])
                log.info("primed %s prompt cache in %.1fs", model, time.time() - t0)
            except Exception as e:
                log.warning("could not prime %s: %s", model, e)

    async def reflex(self, text: str, lang: str, say, ui, confirm) -> str | None:
        """System 1: execute a recognised command without the LLM. Returns the reply, or None to defer."""
        r = reflexes.match(text)
        if not r:
            return None
        steps = []
        for name, args in r.calls:
            step = {"tool": name, "args": args, "status": "running"}
            steps.append(step)
            _, step["status"] = await self._call(name, args, lang, steps, ui, confirm)
            if step["status"] == "error":
                return None                       # let the agent recover with its own judgement
        card = next((st.get("card") for st in reversed(steps) if st.get("card")), None)
        reply = r.say(lang, card)
        say(reply)
        ui("speaking", reply=reply, steps=steps, mode="reflex")
        if time.time() - self.last > HISTORY_TTL_S:
            self.history = []
        self.history = self._trim([*self.history, {"role": "user", "content": text},
                                   {"role": "assistant", "content": reply}])
        self.last = time.time()
        return reply

    async def prepare(self, text: str, lang: str) -> dict:
        """The prompt for a turn. Side-effect free, so it can be built speculatively."""
        history = self.history if time.time() - self.last <= HISTORY_TTL_S else []
        context = (f"[context] reply language: {'Russian' if lang == 'ru' else 'English'}; "
                   f"time: {datetime.now():%A %d %B %Y, %H:%M}; {await asyncio.to_thread(self.context)}")
        msgs = [{"role": "system", "content": SYSTEM}, *EXAMPLES, *history,
                {"role": "user", "content": f"{context}\n[user] {text}"}]
        return {"text": text, "msgs": msgs, "model": DEEP_MODEL if DEEP_REQUEST.search(text) else LLM_MODEL}

    async def draft(self, text: str, lang: str) -> dict:
        """Speculative first step, started while the user is still finishing the sentence: the LLM decides
        what to do, but nothing is executed. If the final transcript matches, run() starts from it."""
        p = await self.prepare(text, lang)
        p["first"] = await self._complete(p["model"], p["msgs"])
        return p

    async def run(self, text: str, lang: str, say, ui, confirm, prepared: dict | None = None):
        """say(sentence) queues speech; ui(state, **kw) updates the island; confirm(question) -> bool.
        prepared: a draft() for this exact text, whose first LLM step is reused."""
        p = prepared if prepared and prepared["text"] == text else await self.prepare(text, lang)
        msgs, model, first = p["msgs"], p["model"], p.get("first")
        wants_action = bool(ACTION_REQUEST.search(text))
        reply, steps, pushes, done = "", [], 0, set()
        for _ in range(10):
            try:
                content, calls = first or await self._complete(model, msgs)
                first = None
            except ollama.ResponseError as e:
                if model == LLM_MODEL:
                    raise
                log.warning("%s failed (%s), continuing on %s", model, e, LLM_MODEL)
                model = LLM_MODEL
                content, calls = await self._complete(model, msgs)
            msgs.append({"role": "assistant", "content": content,
                         "tool_calls": [c.model_dump() for c in calls] or None})
            if not calls and pushes < 3:
                # it talked instead of acting ("такого нет", "уточните", "отправлено" with no tool), stopped half
                # way with a promise ("Сейчас включу"), or asked leave for the obvious. Push back before anything
                # is spoken. Pushes stay on the same model: a nudge costs ~1 s on the 9B, while handing a long
                # half-done turn to the CPU-offloaded 35B measured 20-30 s (agent_eval).
                push = nudge_for(content, bool(steps), wants_action)
                if push:
                    log.info("guard: %s for %r (%s said %r)", {GUARD: "idle", UNFINISHED: "promise", DO_IT: "asked leave"}[push],
                             text, model, content[:80])
                    pushes += 1
                    msgs.append({"role": "user", "content": push})
                    continue
            if not calls:
                # only the final answer is spoken; text written alongside tool calls is narration
                for sentence in filter(None, map(speakable, SENTENCE_END.split(content))):
                    reply += sentence + " "
                    say(sentence)
                ui("speaking", reply=reply.strip(), steps=steps)
                break
            for call in calls:
                name, args = call.function.name, dict(call.function.arguments or {})
                key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
                if key in done and name not in ("read_screen", "read_chat", "ui_elements"):
                    # the same click twice in a row is a loop, not a plan: make it rethink instead of repeating
                    log.info("loop: %s %s repeated", name, args)
                    msgs.append({"role": "tool", "content": REPEATED, "tool_name": name})
                    continue
                done.add(key)
                step = {"tool": name, "args": args, "status": "running"}
                steps.append(step)
                result, step["status"] = await self._call(name, args, lang, steps, ui, confirm)
                msgs.append({"role": "tool", "content": str(result)[:3000], "tool_name": name})
            if key := finisher(text, steps):
                # the tool result is the answer: speak a pre-rendered confirmation instead of asking the LLM
                reply = reflexes.Reflex(reply=key).say(lang)
                msgs.append({"role": "assistant", "content": reply})
                say(reply)
                ui("speaking", reply=reply, steps=steps)
                break
            ui("thinking", steps=steps)
        self.last = time.time()
        log.info("llm turn on %s: %d tool calls, %d guard pushes", model, len(steps), pushes)
        self.history = self._trim([m for m in msgs[1 + len(EXAMPLES):] if m.get("content") not in NUDGES])
        return reply.strip()

    async def _complete(self, model, msgs):
        content, calls = "", []
        stream = await self.client.chat(model=model, messages=msgs, tools=hands.TOOLS, stream=True, think=False,
                                        keep_alive=-1, options={**MODEL_OPTIONS[model], "temperature": 0.2,
                                                                "num_predict": 200})
        async for part in stream:
            calls += part.message.tool_calls or []
            content += part.message.content or ""
        return content, calls

    async def _call(self, name, args, lang, steps, ui, confirm):
        """Runs one tool; returns (result for the model, step status for the island)."""
        log.info("tool %s %s", name, args)
        fn = hands.BY_NAME.get(name)
        if not fn:
            return f"Unknown tool {name}.", "error"
        ui("acting", tool=name, args=args, steps=steps)
        if CONFIRM_DANGEROUS and getattr(fn, "dangerous", False):
            ru, en = CONFIRM_TEXT[name]
            a = dict(args)
            if name == "power" and lang == "ru":
                a["action"] = POWER_RU.get(a.get("action"), a.get("action"))
            what = (ru if lang == "ru" else en).format(**a) if "{" in ru else (ru if lang == "ru" else en)
            q = f"Подтвердите {what}, сэр?" if lang == "ru" else f"Shall I {what}, sir?"
            if not await confirm(q, detail=args):
                return "The user said no. Do not do it; just acknowledge in a few words.", "declined"
            ui("acting", tool=name, args=args, steps=steps)
        hands.CARD = None
        try:
            result = await asyncio.get_running_loop().run_in_executor(self.pool, lambda: fn(**args))
            if hands.CARD:
                steps[-1]["card"] = hands.CARD
            log.info("  -> %s", str(result)[:200])
            failed = str(result).startswith(("No ", "Could not", "App '")) or "not found" in str(result)
            return result, "error" if failed else "done"
        except Exception as e:  # tools touch the real system; report, let the model recover
            return f"Error: {type(e).__name__}: {e}", "error"

    @staticmethod
    def _trim(msgs, keep=24):
        msgs = msgs[-keep:]
        while msgs and msgs[0]["role"] != "user":
            msgs.pop(0)
        return msgs
