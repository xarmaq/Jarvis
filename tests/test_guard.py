import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

import resolve  # noqa: E402
from brain import DO_IT, GUARD, UNFINISHED, nudge_for  # noqa: E402


# (reply, tools were used, user asked for an action) -> nudge
@pytest.mark.parametrize("reply, acted, wants, expected", [
    ("Вижу ваши любимые треки в плейлисте Liked Songs. Сейчас включу их.", True, True, UNFINISHED),
    ("Попробую ещё раз, сэр.", True, True, UNFINISHED),
    ("Открою Хелиум и поищу погоду в Киеве, сэр.", True, True, UNFINISHED),
    ("Сэр, Spotify не установлен. Я могу открыть веб-версию в браузере?", True, True, DO_IT),
    ("Нужно ли мне закрыть это окно и открыть Spotify заново?", True, True, DO_IT),
    ("Отправил сообщение папе, сэр.", False, True, GUARD),           # claims it, no tool ran
    ("Такого контакта нет, сэр.", False, True, GUARD),
])
def test_promises_and_excuses_are_pushed_back(reply, acted, wants, expected):
    assert nudge_for(reply, acted, wants) == expected


@pytest.mark.parametrize("reply, acted, wants", [
    ("Готово, сэр.", True, True),
    ("Сейчас 18:05, сэр.", False, False),
    ("Поставил таймер на одну минуту, сэр.", True, True),
    ("Папа пишет, что они выезжают из магазина.", True, True),
    ("Всё отлично, сэр. Чем могу помочь?", False, False),
    ("Нашёл двух Андреев: Андрей Петров или Андрей Нотнизикс?", True, True),
])
def test_real_answers_are_spoken(reply, acted, wants):
    assert nudge_for(reply, acted, wants) is None


@dataclass
class El:
    name: str
    kind: str
    rect: tuple = (0, 0, 10, 10)


def test_button_beats_container_with_a_similar_name():
    spotify = [El("Now playing bar", "Group"), El("Play", "Button"), El("Playlist", "Link")]
    assert resolve.find(spotify, "Play").name == "Play"


def test_button_beats_dialog_title_text():
    dialog = [El("Restore pages?", "Text"), El("Restore", "Button"), El("Close", "Button")]
    assert resolve.find(dialog, "Restore").name == "Restore"
