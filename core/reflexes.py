"""Reflexes: the frequent, unambiguous commands answered without the LLM (System 1 vs System 2).

"громкость 30", "открой телеграм", "пауза", "таймер на 5 минут" are parsed with a small grammar and
executed directly: ~50 ms instead of one or two LLM round trips. Anything compound ("открой хелиум и
найди погоду") or unknown falls through to the LLM agent, so a reflex never has to be clever.
"""
import random
import re
from dataclasses import dataclass, field
from datetime import datetime

import hands

UNITS_RU = {"ноль": 0, "один": 1, "одну": 1, "одна": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
            "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12,
            "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17,
            "восемнадцать": 18, "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50,
            "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90, "сто": 100}
UNITS_EN = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
            "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
WORDS = {**UNITS_RU, **UNITS_EN}
NUM = r"(\d+|(?:(?:" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")\s*)+)"

SITES = {"ютуб": "youtube.com", "youtube": "youtube.com", "ютюб": "youtube.com", "гитхаб": "github.com",
         "github": "github.com", "гугл": "google.com", "google": "google.com", "почту": "mail.google.com",
         "почта": "mail.google.com", "gmail": "mail.google.com", "вк": "vk.com", "вконтакте": "vk.com",
         "чатгпт": "chatgpt.com", "chatgpt": "chatgpt.com", "кинопоиск": "kinopoisk.ru", "твич": "twitch.tv",
         "twitch": "twitch.tv", "реддит": "reddit.com", "reddit": "reddit.com"}

REPLIES = {
    "done": (["Готово, сэр.", "Сделано, сэр."], ["Done, sir.", "Right away, sir."]),
    "open": (["Открываю, сэр."], ["Opening, sir."]),
    "close": (["Закрываю, сэр."], ["Closing, sir."]),
    "search": (["Ищу, сэр."], ["Searching, sir."]),
    "timer": (["Таймер запущен, сэр."], ["Timer started, sir."]),
    "sent": (["Отправил, сэр."], ["Sent, sir."]),
}
# every fixed phrase is pre-rendered by the voice at boot, so reflex replies start instantly
CANNED = [p for ru, en in REPLIES.values() for p in ru + en]


@dataclass
class Reflex:
    calls: list[tuple[str, dict]] = field(default_factory=list)
    reply: str = "done"                 # REPLIES key, or a ready sentence via `text`
    text: dict | None = None            # {"ru": ..., "en": ...} for replies that carry data

    def say(self, lang: str, card: dict | None = None) -> str:
        if self.reply == "battery":
            return battery_reply(card, lang)
        if self.text:
            return self.text[lang]
        ru, en = REPLIES[self.reply]
        return random.choice(ru if lang == "ru" else en)


def number(s: str) -> int | None:
    s = s.strip()
    if s.isdigit():
        return int(s)
    total = 0
    for w in s.split():
        if w not in WORDS:
            return None
        total += WORDS[w]
    return total


def duration_minutes(s: str) -> float | None:
    s = s.replace("полчаса", "30 минут").replace("half an hour", "30 minutes")
    s = re.sub(r"^(минуту|minute)$", "1 минута", s)
    total, found = 0.0, False
    for m in re.finditer(NUM + r"\s*(секунд\w*|сек|минут\w*|мин|час\w*|seconds?|minutes?|mins?|hours?)", s):
        n = number(m.group(1))
        if n is None:
            return None
        unit = m.group(2)
        total += n / 60 if unit.startswith(("сек", "sec")) else n * 60 if unit.startswith(("час", "hour")) else n
        found = True
    return total if found else None


def normalize(text: str) -> str:
    t = text.lower().replace("ё", "е")
    t = re.sub(r"[^\w\s%]", " ", t)
    t = re.sub(r"^(джарвис|jarvis|эй|hey)\s+", "", t.strip())
    t = re.sub(r"\b(пожалуйста|please|сэр|sir)\b", "", t)
    return re.sub(r"\s+", " ", t).strip()


def match(text: str) -> Reflex | None:
    t = normalize(text)
    if not t or re.search(r"\b(и|потом|затем|and|then)\b", t):    # compound requests need planning
        return None
    for rule in RULES:
        r = rule(t)
        if r:
            return r
    return None


# ---------- rules (each returns a Reflex or None) ----------

def _volume(t):
    if m := re.fullmatch(r"(?:сделай |поставь |установи )?(?:громкость|звук|volume)(?: на| to)? " + NUM + r"(?: процент\w*| %|%| percent)?", t):
        n = number(m.group(1))
        return n is not None and Reflex([("set_volume", {"percent": n})])
    if m := re.fullmatch(r"(?:сделай )?(погромче|громче|потише|тише|louder|quieter)(?: на| by)?(?: " + NUM + r")?(?: процент\w*| percent)?", t):
        n = number(m.group(2)) if m.group(2) else 10
        sign = -1 if m.group(1) in ("потише", "тише", "quieter") else 1
        return n is not None and Reflex([("change_volume", {"delta": sign * n})])
    if m := re.fullmatch(r"(?:сделай )?(?:громкость|звук) (ниже|меньше|тише|выше|больше|громче)(?: на " + NUM + r")?(?: процент\w*)?", t):
        n = number(m.group(2)) if m.group(2) else 10
        sign = -1 if m.group(1) in ("ниже", "меньше", "тише") else 1
        return n is not None and Reflex([("change_volume", {"delta": sign * n})])
    if m := re.fullmatch(r"(убавь|прибавь|уменьши|увеличь|понизь|повысь|turn (?:it )?(?:up|down))(?: громкость| звук| volume)?(?: на| by)?(?: " + NUM + r")?(?: процент\w*| percent)?", t):
        n = number(m.group(2)) if m.group(2) else 10
        sign = -1 if m.group(1) in ("убавь", "уменьши", "понизь") or m.group(1).endswith("down") else 1
        return n is not None and Reflex([("change_volume", {"delta": sign * n})])
    if re.fullmatch(r"(?:выключи звук|без звука|замьють|mute)", t):
        return Reflex([("mute", {"on": True})])
    if re.fullmatch(r"(?:включи звук|верни звук|unmute)", t):
        return Reflex([("mute", {"on": False})])


def _media(t):
    if re.fullmatch(r"(?:пауза|поставь на паузу|останови музыку|стоп|pause|stop the music)", t):
        return Reflex([("media", {"action": "play_pause"})])
    if re.fullmatch(r"(?:продолжи|продолжай|играй|воспроизведи|play|resume)(?: музыку| music)?", t):
        return Reflex([("media", {"action": "play_pause"})])
    if re.fullmatch(r"(?:(?:включи )?следующ\w+(?: трек| песн\w+)?|дальше|скип|next(?: track| song)?|skip)", t):
        return Reflex([("media", {"action": "next"})])
    if re.fullmatch(r"(?:(?:включи )?предыдущ\w+(?: трек| песн\w+)?|previous(?: track| song)?)", t):
        return Reflex([("media", {"action": "previous"})])


def _brightness(t):
    if m := re.fullmatch(r"(?:сделай |поставь )?(?:яркость|brightness)(?: на| to)? " + NUM + r"(?: процент\w*| %|%| percent)?", t):
        n = number(m.group(1))
        return n is not None and Reflex([("set_brightness", {"percent": n})])


def _timer(t):
    if m := re.fullmatch(r"(?:поставь |заведи |установи |запусти |set )?(?:a )?(?:таймер|timer)(?: на| for)? (.+)", t):
        mins = duration_minutes(m.group(1))
        return mins and Reflex([("set_timer", {"minutes": round(mins, 2), "label": ""})], "timer")


def _time(t):
    if re.fullmatch(r"(?:сколько (?:сейчас )?времени|который час|сколько время|what time is it|what s the time)", t):
        now = datetime.now()
        return Reflex(text={"ru": f"Сейчас {now:%H:%M}, сэр.", "en": f"It's {now:%H:%M}, sir."})
    if re.fullmatch(r"(?:сколько заряда|какой заряд|заряд батареи|сколько батареи|battery(?: level)?)", t):
        return Reflex([("system_status", {})], "battery")


def _app(t):
    if m := re.fullmatch(r"(?:открой|запусти|включи|open|launch|start)\s+(?:приложение |сайт |app )?(.+)", t):
        name = m.group(1)
        if name in SITES:
            return Reflex([("open_url", {"url": SITES[name]})], "open")
        if hands.find_app(name):
            return Reflex([("open_app", {"name": name})], "open")
    if m := re.fullmatch(r"(?:закрой|выключи|close|quit)\s+(?:приложение |app )?(.+)", t):
        if hands.find_app(m.group(1)):
            return Reflex([("close_app", {"name": m.group(1)})], "close")


def _window(t):
    if re.fullmatch(r"(?:сверни (?:все|всё)(?: окна)?|покажи рабочий стол|minimize (?:all|everything)|show desktop)", t):
        return Reflex([("press_keys", {"keys": "win+d"})])
    if re.fullmatch(r"(?:сверни|minimize)(?: (?:окно|это|it|this|window))?", t):
        return Reflex([("window_control", {"title": "", "action": "minimize"})])
    if re.fullmatch(r"(?:разверни|на весь экран|maximize)(?: (?:окно|это|it|this|window))?", t):
        return Reflex([("window_control", {"title": "", "action": "maximize"})])


def _search(t):
    if m := re.fullmatch(r"(?:найди|поищи|загугли|погугли|search(?: for)?|google)\s+(?:на ютубе|в ютубе|on youtube)\s+(.+)", t):
        return Reflex([("web_search", {"query": m.group(1), "site": "youtube"})], "search")
    if m := re.fullmatch(r"(?:найди|поищи|загугли|погугли|search(?: for)?|google)\s+(?:в интернете |в гугле |в сети |online |on google )?(.+)", t):
        return Reflex([("web_search", {"query": m.group(1), "site": "google"})], "search")


RULES = [_volume, _media, _brightness, _timer, _time, _app, _window, _search]


def battery_reply(card: dict | None, lang: str) -> str:
    b = (card or {}).get("battery")
    if b is None:
        return "Батареи нет, сэр." if lang == "ru" else "There's no battery, sir."
    plug = (", заряжается" if lang == "ru" else ", charging") if card.get("charging") else ""
    return f"Заряд {b} процентов{plug}, сэр." if lang == "ru" else f"Battery at {b} percent{plug}, sir."
