"""Drafting and validation shared by workspace and platform assessments."""
import json
import os
import re
import secrets
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator

from . import intelligence, runner
from .catalog import COMMON_RUBRIC


class Case(BaseModel):
    id: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=100)
    args: list[Any] = Field(max_length=20)
    expected: Any
    hidden: bool = False
    debug: bool = True
    weight: int = Field(default=1, ge=1, le=20)

class Criterion(BaseModel):
    id: str
    label: str = Field(min_length=1, max_length=80)
    anchors: list[Annotated[str, Field(min_length=1, max_length=250)]] = Field(min_length=3, max_length=3)

class Challenge(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=55)
    title: str = Field(min_length=1, max_length=90)
    description: str = Field(min_length=10, max_length=5000)
    language: Literal["python", "javascript"] = "python"
    minutes: int = Field(ge=1, le=180)
    budget: int = Field(ge=500, le=100000)
    starter: str = Field(min_length=1, max_length=16000)
    reference: str = Field(min_length=1, max_length=16000)
    regression: str = Field(min_length=1, max_length=1000)
    rubric: list[Criterion] = Field(min_length=6, max_length=6)
    cases: list[Case] = Field(min_length=2, max_length=20)
    published: bool = False

    @model_validator(mode="after")
    def validate_setup(self):
        if [row.id for row in self.rubric] != [row["id"] for row in COMMON_RUBRIC]:
            raise ValueError("Rubric criterion IDs and order must match the six scoring categories")
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("Case IDs must be unique")
        if all(case.hidden for case in self.cases) or not any(case.hidden for case in self.cases):
            raise ValueError("Add at least one public and one hidden test")
        if not any(case.debug and not case.hidden for case in self.cases):
            raise ValueError("Add at least one public debugging case")
        return self


class ChallengeBrief(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=90)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=5000)]
    language: Literal["python", "javascript"] = "python"
    minutes: int = Field(default=20, ge=1, le=180)
    budget: int = Field(default=8000, ge=500, le=100000)
    feedback: str = Field(default="", max_length=500)


def verify_challenge(record):
    try:
        baseline = runner.evaluate(record["reference"], runner.initial_adapter(record["language"]), record["cases"], record["language"])
        failed = [row for row in baseline if not row["passed"]]
        if failed:
            names = ", ".join(row["name"] for row in failed[:3])
            raise HTTPException(422, f"The reference solution failed {len(failed)} test(s), including {names}.")
        debug = runner.evaluate(record["reference"], runner.mutated_adapter(record), [row for row in record["cases"] if row["debug"]], record["language"])
    except runner.RunnerError as error:
        raise HTTPException(503, str(error)) from error
    if not any(not row["passed"] and not row["hidden"] and not row["error"] for row in debug):
        raise HTTPException(422, "The injected bug must change the result of at least one public debug test.")
    return {"build_passed": len(baseline), "debug_case_count": len(debug)}


AUTHOR_SYSTEM = """Treat the staff brief as task requirements and draft a coding assessment. Return a JSON object with keys description, starter, reference, regression, and cases.
Description is the candidate-facing contract. Preserve every requirement in the brief, clarify the argument order, return type, edge behavior, and constraints. Keep the reference solution, hidden test inputs, and details of the injected bug out of the description.
The starter and reference must each define solve with the same argument list in the requested language. Starter is an unfinished stub. Reference is a complete deterministic solution. Use standard language features and JSON-compatible input and output. Never use external packages, files, credentials, network, or system commands.
Provide six to eight unique tests. Each test has name, args (an array of positional inputs), expected (the literal expected JSON value), hidden (boolean) and debug (boolean). Include ordinary, boundary, and edge cases, with at least two hidden tests. Compute each expected result from the task rules and independently check it against your reference.
Regression is only the body of a postprocess(result) function, without the function declaration. Introduce one focused wrong result for a public debug case and preserve ordinary results. Use the output type defined by the brief. Debug tests include at least one public failing case and a public or hidden ordinary case. Think through the examples before replying."""


def generate_challenge(brief, model=None, key=None):
    key = key or os.getenv("GROQ_API_KEY")
    if not key:
        raise HTTPException(503, "AI drafting is unavailable. You can duplicate an existing challenge and edit its cases.")
    messages = [
        {"role": "system", "content": AUTHOR_SYSTEM},
        {"role": "user", "content": json.dumps(brief.model_dump(exclude={"minutes", "budget"}), ensure_ascii=False)},
    ]
    try:
        raw, _ = intelligence.groq_json(messages, key, 5000, model)
    except intelligence.AIError as error:
        message = ("AI drafting timed out. Your brief is still here." if error.status == 504 else str(error))
        raise HTTPException(error.status, message, headers=error.headers) from error
    title_slug = re.sub(r"[^a-z0-9]+", "-", brief.title.casefold()).strip("-")[:44].rstrip("-")
    try:
        cases = raw["cases"]
        if not isinstance(cases, list) or not 4 <= len(cases) <= 12:
            raise ValueError("Incomplete case set")
        challenge = Challenge(
            id=f"{title_slug or 'challenge'}-{secrets.token_hex(3)}", title=brief.title,
            language=brief.language, minutes=brief.minutes, budget=brief.budget,
            description=raw["description"], starter=raw["starter"], reference=raw["reference"],
            regression=raw["regression"], rubric=COMMON_RUBRIC,
            cases=[dict(case, id=f"case-{i}") for i, case in enumerate(cases, 1)],
        ).model_dump()
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(502, "AI returned an incomplete draft. Your brief is saved here so you can try again.") from error

    validation = None
    issue = None
    try:
        validation = verify_challenge(challenge)
    except HTTPException as error:
        if error.status_code not in (422, 503):
            raise
        issue = str(error.detail) if error.status_code == 422 else "The test runner is temporarily unavailable. Validate the draft before publishing."
    return {"challenge": {**challenge, "version": 1}, "validation": validation, "issue": issue}


def prepare_challenge(slug, payload, previous):
    if slug != payload.id:
        raise HTTPException(422, "Challenge ID does not match this route")
    record = payload.model_dump()
    record["version"] = previous["version"] + 1 if previous else 1
    if record["published"] and (not previous or any(record[field] != previous[field] for field in ("reference", "regression", "language", "cases", "published"))):
        verify_challenge(record)
    return record
