"""Pixel grounding: "where on this window is <target>?" answered by a GUI-specialised VLM.

Holo3.1-4B (H Company, Apache-2.0, Qwen3.5 base) is trained for element localisation and replies with
{"x", "y"} normalised to 0-1000 of the image it was given. The general LLM is the fallback.
"""
import json
import logging
import time

import ollama
from pydantic import BaseModel, Field

from config import GROUNDING_MODEL, LLM_MODEL, MODEL_OPTIONS

log = logging.getLogger("jarvis")


class Click(BaseModel):
    x: int = Field(ge=0, le=1000, description="X coordinate as integer in [0, 1000]")
    y: int = Field(ge=0, le=1000, description="Y coordinate as integer in [0, 1000]")


SCHEMA = Click.model_json_schema()
PROMPT = ("Localize an element on the GUI image according to the provided target and output a click position.\n"
          f" * You must output a valid JSON following the format: {json.dumps(SCHEMA)}\n"
          " Your target is:\n{target}")


def locate(image_b64: str, target: str) -> tuple[float, float] | None:
    """Returns the target's centre as fractions (0-1) of the image, or None."""
    for model in (GROUNDING_MODEL, LLM_MODEL):
        t0 = time.perf_counter()
        try:
            r = ollama.chat(model=model, format=SCHEMA, think=False, keep_alive=-1,
                            options={**MODEL_OPTIONS[model], "temperature": 0, "num_predict": 40},
                            messages=[{"role": "user", "content": PROMPT.replace("{target}", target), "images": [image_b64]}])
            p = Click.model_validate_json(r.message.content)
        except Exception as e:  # model missing or malformed reply: try the next one
            log.info("grounding %s failed: %s", model, e)
            continue
        log.info("grounding %s: %r -> (%d, %d) in %.0f ms", model, target, p.x, p.y, (time.perf_counter() - t0) * 1000)
        return p.x / 1000, p.y / 1000
    return None
