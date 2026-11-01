"""Turning a spoken description ("поле для сообщения", "контакт папы", "кнопку отправить") into a UI element.

The UI tree of an English-language app says "Write a message…", the user says "поле ввода"; the user
says "папе" (dative), the chat is called "Папа". Matching therefore works on word stems, Russian→English
UI synonyms and transliteration, and uses words like "кнопка"/"поле" only as hints about the control type.
"""
import difflib
import re

_TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                     ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
                      "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def translit(s: str) -> str:
    return "".join(_TRANSLIT.get(c, c) for c in s.lower())

KIND_HINTS = {
    "кнопк": {"Button", "SplitButton"}, "button": {"Button", "SplitButton"},
    "пол": {"Edit", "ComboBox"}, "field": {"Edit", "ComboBox"}, "ввод": {"Edit"}, "строк": {"Edit"},
    "ссылк": {"Link"}, "link": {"Link"}, "вкладк": {"TabItem"}, "tab": {"TabItem"},
    "чат": {"ListItem", "DataItem", "TreeItem"}, "контакт": {"ListItem", "DataItem"}, "chat": {"ListItem"},
    "пункт": {"MenuItem", "ListItem"}, "меню": {"MenuItem", "Button"}, "галочк": {"CheckBox"},
}
SYNONYMS = {
    "поиск": ["search", "find", "поиск"], "найти": ["search", "find"], "искать": ["search"],
    "сообщени": ["message", "write a message", "type a message", "сообщение"], "написа": ["message", "write"],
    "отправ": ["send", "отправить"], "закр": ["close", "закрыть"], "свернут": ["minimize"],
    "назад": ["back"], "вперед": ["forward"], "настрой": ["settings", "preferences"], "меню": ["menu"],
    "обнов": ["refresh", "reload"], "главн": ["home"], "сохран": ["save"], "отмен": ["cancel"],
    "удал": ["delete", "remove"], "добав": ["add", "new"], "нов": ["new"], "профил": ["profile", "account"],
    "звон": ["call"], "прикреп": ["attach", "attachment"], "смайл": ["emoji", "sticker"], "эмодз": ["emoji"],
    "голосов": ["voice", "record"], "адресн": ["address", "search or type"], "вкладк": ["tab"],
    "избранн": ["saved messages", "favorites", "bookmarks"], "лайк": ["like"], "подписа": ["subscribe"], "войти": ["sign in", "log in"], "выйти": ["sign out", "log out"],
}
PRESSABLE = {"Button", "SplitButton", "Link", "MenuItem", "TabItem", "ListItem", "CheckBox", "Radio", "TreeItem",
             "DataItem", "Edit", "ComboBox"}
CONTAINERS = {"Group", "Pane", "Custom", "Text", "Document", "Window", "List", "TitleBar", "Other", "Image"}
FILLER = {"на", "в", "во", "по", "с", "со", "для", "и", "the", "a", "an", "on", "in", "to", "of", "button",
          "кнопка", "кнопку", "кнопке", "поле", "поля", "это", "этот", "эту", "там", "тут", "мне", "пожалуйста"}


def stem(w: str) -> str:
    """Crude Russian stemmer: drop case/number endings so "папе", "папу", "папы" all become "пап"."""
    w = w.lower()
    if re.fullmatch(r"[а-яё]+", w) and len(w) > 3:
        return re.sub(r"(ями|ами|ого|его|ому|ему|ой|ей|ую|юю|ая|яя|ое|ее|ые|ие|ом|ем|ам|ям|ах|ях|ов|ев|ы|и|а|я|у|ю|е|о|ь)$", "", w) or w
    return w


def words(s: str) -> list[str]:
    return [w for w in re.findall(r"[\wёЁ]+", s.lower()) if w]


def query_variants(description: str) -> tuple[list[list[str]], set[str] | None]:
    """Stemmed word lists to match against element names, plus control types the description hints at."""
    ws = words(description)
    kinds: set[str] = set()
    for w in ws:
        for hint, ks in KIND_HINTS.items():
            if w.startswith(hint):
                kinds |= ks
    content = [w for w in ws if w not in FILLER and not any(w.startswith(h) for h in KIND_HINTS)] or ws
    variants = [[stem(w) for w in content], [stem(translit(w)) for w in content]]
    for w in content:
        for key, syns in SYNONYMS.items():
            if w.startswith(key):
                variants += [[stem(x) for x in words(s)] for s in syns]
    return [v for v in variants if v], kinds or None


def score(name: str, variant: list[str]) -> float:
    """Fraction of query stems found in the element name (prefix match on name words), fuzzy as a fallback."""
    if not name:
        return 0.0
    name_words = [stem(w) for w in words(name)] + [stem(translit(w)) for w in words(name)]
    hits = 0.0
    for q in variant:
        if q in name_words:
            hits += 1
        elif any(n.startswith(q) or q.startswith(n) and len(n) >= 3 for n in name_words):
            hits += 0.8          # "play" inside "playing": related, but the exact word should win
        else:
            best = max((difflib.SequenceMatcher(None, q, n).ratio() for n in name_words), default=0)
            hits += best if best > 0.75 else 0
    return hits / len(variant)


def find(elements, description: str, prefer: set[str] | None = None):
    """Best element for a description, or None. `elements` are eyes.El with .name/.kind/.rect."""
    variants, kinds = query_variants(description)
    kinds = prefer or kinds
    best, best_score = None, 0.0
    for e in elements:
        s = max((score(e.name, v) for v in variants), default=0)
        if kinds:
            s += 0.15 if e.kind in kinds else -0.45
        else:
            # nothing said about the control type: things you can press beat containers and labels
            s += 0.1 if e.kind in PRESSABLE else -0.2 if e.kind in CONTAINERS else 0
        if s > best_score:
            best, best_score = e, s
    if best_score >= 0.6:
        return best
    # "поле ввода" with no matching name: the only (or lowest, i.e. composer) text box is what people mean
    if kinds and kinds & {"Edit"}:
        edits = [e for e in elements if e.kind == "Edit"]
        if edits:
            return max(edits, key=lambda e: e.rect[3])
    return None
