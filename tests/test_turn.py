import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from turn import HOLD_MS, pause_needed, unfinished  # noqa: E402
from brain import finisher  # noqa: E402


@pytest.mark.parametrize("caption", ["поставь таймер на", "напиши ему", "открой", "найди Лешу и",
                                     "напиши Мише что", "send a message to"])
def test_captions_that_need_a_continuation(caption):
    assert unfinished(caption)


@pytest.mark.parametrize("caption", ["Поставь таймер на 5 минут", "открой телеграм", "напиши папе привет",
                                     "play the next song"])
def test_finished_captions(caption):
    assert not unfinished(caption)


def test_confident_model_ends_sooner_than_unsure_one():
    assert pause_needed(0.99) < pause_needed(0.85) < pause_needed(0.3) < HOLD_MS


def done(tool):
    return [{"tool": tool, "args": {}, "status": "done"}]


@pytest.mark.parametrize("text, steps, reply", [
    ("напиши папе привет", done("send_message"), "sent"),
    ("открой телеграм", done("open_app"), "open"),
    ("найди погоду в Киеве", done("web_search"), "search"),
    ("сделай звук потише", done("change_volume"), "done"),
])
def test_one_step_commands_finish_without_a_second_llm_call(text, steps, reply):
    assert finisher(text, steps) == reply


@pytest.mark.parametrize("text, steps", [
    ("включи мои любимые треки", done("open_url")),          # opening the site is not playing music
    ("открой хелиум и найди погоду", done("open_app")),      # compound: more to do
    ("что мне пишет папа", done("read_chat")),               # the answer is in the tool result
    ("напиши папе привет", [{"tool": "send_message", "args": {}, "status": "error"}]),
])
def test_everything_else_still_goes_back_to_the_llm(text, steps):
    assert finisher(text, steps) is None
