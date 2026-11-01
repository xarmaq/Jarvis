import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stt import Lexicon, heard_wake, lang_of, strip_wake  # noqa: E402


@pytest.fixture
def lexicon():
    lx = Lexicon()
    lx.add(["Teddy", "AyuGram", "Леша", "Мама", "Spotify", "андрей нотнизикс"])
    return lx


@pytest.mark.parametrize("heard, fixed", [
    ("что пишет тедди", "что пишет Teddy"),
    ("открой аюграм", "открой AyuGram"),
    ("включи спотифай", "включи Spotify"),
    ("что пишет нотнизекс", "что пишет нотнизикс"),
])
def test_misheard_names_snap_to_known_ones(lexicon, heard, fixed):
    assert lexicon.correct(heard) == fixed


@pytest.mark.parametrize("text", ["напиши маме привет", "мышь сломалась", "сделай громкость тридцать"])
def test_ordinary_words_and_correct_case_forms_are_untouched(lexicon, text):
    assert lexicon.correct(text) == text


def test_language_follows_the_script():
    assert lang_of("джарвис открой телеграм") == "ru"
    assert lang_of("jarvis open the browser") == "en"
    assert lang_of("открой youtube") == "ru"


@pytest.mark.parametrize("heard, command", [
    ("джарвис открой телеграм", "Открой телеграм"),
    ("Джарвес как дела", "Как дела"),
    ("Джарис открой телеграм", "Открой телеграм"),
    ("жарвис громкость 30", "Громкость 30"),
    ("Hey Jervis, play", "Play"),
    ("хэллоу джарс", "хэллоу джарс"),
    ("привет джарвис", "привет джарвис"),
])
def test_wake_word_spellings_are_recognised_and_stripped(heard, command):
    assert heard_wake(heard, lenient=True)
    assert strip_wake(heard, lenient=True) == command


@pytest.mark.parametrize("heard, command", [
    ("чарлиз напиши в избранное как дела", "Напиши в избранное как дела"),
    ("джарлис напиши андрею что тебе надо", "Напиши андрею что тебе надо"),
])
def test_badly_mangled_wake_word_is_stripped_after_the_spotter_fired(heard, command):
    assert strip_wake(heard, lenient=True) == command


@pytest.mark.parametrize("text", ["открой телеграм", "сделай громкость", "джинсы купи", "дарвин книга"])
def test_ordinary_words_are_not_the_wake_word(text):
    assert not heard_wake(text)
