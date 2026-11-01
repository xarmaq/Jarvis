import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

import resolve  # noqa: E402


@dataclass
class El:
    name: str
    kind: str
    rect: tuple = (0, 0, 10, 10)


# names as AyuGram (Qt, English UI) exposes them over UI Automation
AYUGRAM = [
    El("Main menu", "Button"), El("Search", "Edit", (124, 50, 1168, 102)),
    El("Search messages", "Button"), El("Sender", "DataItem"),
    El("Saved Messages, karma, Premium, Pinned, https://…", "ListItem"),
    El("Папа, Premium, Pinned, Мы выезжаем из магазина, Received, Вс", "ListItem"),
    El("Леша, Not seen, ??, at 18:26", "ListItem"),
    El("андрей нотнизикс, Premium, Суппорт этот, Received, at 16:06", "ListItem"),
    El("Send", "Button"), El("Attach files", "Button"),
    El("Write a message...", "Edit", (1253, 1472, 2428, 1515)),
]


@pytest.mark.parametrize("said, expected", [
    ("папа", "Папа"), ("папе", "Папа"), ("контакт папы", "Папа"),
    ("Лешу", "Леша"), ("Андрею", "андрей нотнизикс"),
    ("поле ввода", "Write a message..."), ("поле для сообщения", "Write a message..."),
    ("строку поиска", "Search"), ("кнопку отправить", "Send"),
    ("избранное", "Saved Messages"), ("меню", "Main menu"), ("прикрепить файл", "Attach files"),
])
def test_spoken_descriptions_find_the_element(said, expected):
    el = resolve.find(AYUGRAM, said)
    assert el is not None and el.name.startswith(expected)


def test_unknown_thing_is_not_invented():
    assert resolve.find(AYUGRAM, "кнопка лайка") is None


def test_russian_stems():
    assert resolve.stem("папе") == resolve.stem("папа") == resolve.stem("папу")
