import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

import hands  # noqa: E402
import reflexes  # noqa: E402


@pytest.fixture(autouse=True)
def installed_apps(monkeypatch):
    known = {"телеграм", "telegram", "хелиум", "helium"}
    monkeypatch.setattr(hands, "find_app", lambda name: "x.lnk" if name in known else None)


@pytest.mark.parametrize("text, calls", [
    ("Громкость 30.", [("set_volume", {"percent": 30})]),
    ("сделай громкость тридцать", [("set_volume", {"percent": 30})]),
    ("Громкость ниже.", [("change_volume", {"delta": -10})]),
    ("потише на двадцать", [("change_volume", {"delta": -20})]),
    ("прибавь громкость на тридцать", [("change_volume", {"delta": 30})]),
    ("выключи звук", [("mute", {"on": True})]),
    ("пауза", [("media", {"action": "play_pause"})]),
    ("следующий трек", [("media", {"action": "next"})]),
    ("Яркость на 70 процентов", [("set_brightness", {"percent": 70})]),
    ("Поставь таймер на 5 минут", [("set_timer", {"minutes": 5.0, "label": ""})]),
    ("таймер на 1 минуту 30 секунд", [("set_timer", {"minutes": 1.5, "label": ""})]),
    ("таймер на полчаса", [("set_timer", {"minutes": 30.0, "label": ""})]),
    ("Открой телеграм", [("open_app", {"name": "телеграм"})]),
    ("Джарвис, открой хелиум, пожалуйста", [("open_app", {"name": "хелиум"})]),
    ("открой ютуб", [("open_url", {"url": "youtube.com"})]),
    ("закрой телеграм", [("close_app", {"name": "телеграм"})]),
    ("сверни всё", [("press_keys", {"keys": "win+d"})]),
    ("найди на ютубе lofi hip hop", [("web_search", {"query": "lofi hip hop", "site": "youtube"})]),
    ("Volume 40", [("set_volume", {"percent": 40})]),
    ("set a timer for 10 minutes", [("set_timer", {"minutes": 10.0, "label": ""})]),
    ("open telegram", [("open_app", {"name": "telegram"})]),
])
def test_reflex_executes_known_commands(text, calls):
    r = reflexes.match(text)
    assert r and r.calls == calls


@pytest.mark.parametrize("text", [
    "открой хелиум и найди погоду",      # compound: needs planning
    "что он там пишет?",                  # needs perception + reasoning
    "открой фотошоп",                     # not installed: LLM decides what to do
    "напиши Андрею привет",
    "как дела?",
])
def test_everything_else_goes_to_the_llm(text):
    assert reflexes.match(text) is None


def test_time_reply_needs_no_tools():
    r = reflexes.match("который час")
    assert r.calls == [] and "сэр" in r.say("ru")


def test_numbers_in_words():
    assert reflexes.number("сорок пять") == 45
    assert reflexes.number("twenty five") == 25
    assert reflexes.duration_minutes("2 часа") == 120
