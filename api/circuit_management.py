"""Published question bank and platform controls shared with the race service."""
import json
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import store
from .circuit_bank import BANK, SKILLS

Difficulty = Literal["easy", "medium", "hard"]
LENGTH_TELL = 1.3


class CircuitChoice(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=500)
    feedback: str = Field(min_length=1, max_length=500)


class CircuitQuestion(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    difficulty: Difficulty
    skill: str
    task: str = Field(min_length=1, max_length=700)
    brief: str | None = Field(default=None, max_length=300)
    choices: list[CircuitChoice] = Field(min_length=3, max_length=3)
    published: bool = False

    @field_validator("skill")
    @classmethod
    def known_skill(cls, value):
        if value not in SKILLS:
            raise ValueError("Choose a Circuit skill.")
        return value

    @model_validator(mode="after")
    def distinct_choices(self):
        if len({option.text.casefold() for option in self.choices}) != 3:
            raise ValueError("Each option must have different prompt text.")
        # Players learn to pick the longest prompt when the best one is always much longer.
        best, *others = (len(option.text) for option in self.choices)
        if best > LENGTH_TELL * max(others):
            raise ValueError("The best prompt is more than 30% longer than every other option. "
                             "Shorten it or add detail to an alternative so length doesn't give away the answer.")
        return self


class CircuitControls(BaseModel):
    enabled: bool


def read_settings(connection, lock=False):
    query = ("UPDATE circuit_settings SET data = data WHERE id = 1 RETURNING data" if lock
             else "SELECT data FROM circuit_settings WHERE id = 1")
    record = json.loads(connection.execute(query).fetchone()[0])
    return {"enabled": record.get("enabled", True), "overrides": record.get("overrides", {})}


def catalog(record):
    defaults = {
        question["id"]: {**question, "skill": skill, "difficulty": level, "published": True}
        for level, groups in BANK.items()
        for skill, questions in zip(SKILLS, groups)
        for question in questions
    }
    defaults.update(record["overrides"])
    return list(defaults.values())


def published_questions(level):
    with store.db() as connection:
        record = read_settings(connection)
    return [row for row in catalog(record) if row["difficulty"] == level and row["published"]]


def set_controls(payload):
    with store.db() as connection:
        record = read_settings(connection, lock=True)
        record["enabled"] = payload.enabled
        connection.execute(store.sql("UPDATE circuit_settings SET data = ? WHERE id = 1"), (json.dumps(record),))
    return payload


def save_question(slug, payload):
    if not re.fullmatch(r"[a-z0-9-]{1,60}", slug):
        raise HTTPException(422, "Invalid Circuit question ID.")
    question = {"id": slug, **payload.model_dump()}
    for option, points in zip(question["choices"], (20, 10, 0)):
        option["points"] = points
    with store.db() as connection:
        record = read_settings(connection, lock=True)
        record["overrides"][slug] = question
        active = {(row["difficulty"], row["skill"]) for row in catalog(record) if row["published"]}
        missing = next(((level, skill) for level in BANK for skill in SKILLS if (level, skill) not in active), None)
        if missing:
            level, skill = missing
            raise HTTPException(422, f"Keep at least one published {level} question for “{skill}”.")
        connection.execute(store.sql("UPDATE circuit_settings SET data = ? WHERE id = 1"), (json.dumps(record),))
    return question
