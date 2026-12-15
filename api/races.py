"""Durable, server-timed multiplayer rounds for Prompt Circuit."""
import asyncio
import json
import secrets
import time
import uuid
from typing import Annotated, Literal

from anyio import from_thread
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from . import accounts, circuit_management, store
from .circuit_bank import SKILLS, BRIEFS
from .circuit_questions import QUESTIONS, TUTORIAL

router = APIRouter(prefix="/v1/races", dependencies=[Depends(accounts.require_candidate)])
RaceToken = Annotated[str | None, Header(alias="X-Race-Token")]
Candidate = Annotated[dict, Depends(accounts.require_candidate)]
Car = Literal["formula", "wedge", "rally"]
Difficulty = Literal["easy", "medium", "hard"]
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
ROOM_SECONDS = 7200
RULESET = 2
GATES = len(SKILLS)
TIMING = {"first": 5, "interval": 20, "window": 17, "duration": 119}
WINDOWS = {"easy": 25, "medium": 35, "hard": 50}
FIRST_GATE = 3
GATE_BREAK = 4
FINISH_STRETCH = 12
HEARTBEAT = 6


class SavedSeat(BaseModel):
    code: str = Field(pattern=r"^[2-9A-HJ-NP-Z]{6}$")
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class RaceHistory(BaseModel):
    previous: list[SavedSeat] = Field(default_factory=list, max_length=16)


class RacerName(RaceHistory):
    name: str = Field(max_length=24)
    car: Car

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value):
        name = " ".join(value.split())
        if not 2 <= len(name) <= 24:
            raise ValueError("Enter a driver name with 2 to 24 characters.")
        return name


class HostSetup(RacerName):
    difficulty: Difficulty = "easy"


class CarChoice(BaseModel):
    car: Car


class Removal(BaseModel):
    player: str = Field(pattern=r"^[0-9a-f]{32}$")


class Answer(BaseModel):
    gate: int = Field(ge=0, lt=GATES)
    choice: int = Field(ge=0, le=2)


def seat(payload, account):
    token = secrets.token_urlsafe(32)
    return {"id": uuid.uuid4().hex, "account": account, "name": payload.name, "car": payload.car,
            "token": accounts.digest(token), "answers": {}, "seen": recently_seen(payload.previous)}, token


def find_participant(room, token):
    identity = accounts.digest(token)
    return next((p for p in room["players"] if secrets.compare_digest(p["token"], identity)), None)


def participant(room, token):
    if not token or len(token) > 100:
        raise HTTPException(401, "Join this room to continue.")
    player = find_participant(room, token)
    if not player:
        raise HTTPException(403, "This race seat is no longer available.")
    return player


def read_room(conn, code):
    row = conn.execute(store.sql("SELECT data, revision FROM race_rooms WHERE code = ?"), (code.upper(),)).fetchone()
    if not row:
        raise HTTPException(404, "Room not found. Check your race code.")
    room = json.loads(row[0])
    if room.get("closed"):
        raise HTTPException(410, "The host closed this room.")
    if room.get("ruleset") != RULESET:
        raise HTTPException(410, "This room was created on an earlier circuit. Create a new room to race.")
    if time.time() >= room["created"] + ROOM_SECONDS:
        raise HTTPException(410, "This race room has expired.")
    return room, row[1]


def load_room(code):
    with store.db() as conn:
        return read_room(conn, code)


def mutate(request, code, edit):
    with store.db() as conn:
        for _ in range(12):
            room, revision = read_room(conn, code)
            player, changed = edit(room)
            if not changed:
                return room, revision, player
            written = conn.execute(store.sql("""
                UPDATE race_rooms SET data = ?, revision = revision + 1 WHERE code = ? AND revision = ?
            """), (json.dumps(room), room["code"], revision)).rowcount
            if written:
                revision += 1
                if store.DATABASE_URL:
                    conn.execute("SELECT pg_notify('proofloop_race_changes', %s)", (f'{room["code"]}:{revision}',))
                break
        else:
            raise HTTPException(409, "The room changed. Try again.")
    from_thread.run_sync(request.app.state.race_updates.publish, room["code"], revision, room)
    return room, revision, player


def gate_opens(index):
    return TIMING["first"] + index * TIMING["interval"]


def gate_closes(index):
    return gate_opens(index) + TIMING["window"]


def schedule_for(room):
    return room.get("schedule") or [[gate_opens(i), gate_closes(i)] for i in range(GATES)]


def finish_at(room, schedule):
    return schedule[-1][1] + FINISH_STRETCH if "schedule" in room else TIMING["duration"]


def active_gate(schedule, elapsed):
    return next((index for index, (opens, closes) in enumerate(schedule)
                 if opens <= elapsed < closes), None)


def room_questions(room):
    # Rooms opened before difficulties were introduced keep their original scoring.
    return room.get("questions", QUESTIONS)


def verified_history(references):
    if not references:
        return
    keys = list(dict.fromkeys(ref.code for ref in references))
    placeholders = ", ".join("?" for _ in keys)
    with store.db() as conn:
        rooms = dict(conn.execute(store.sql(
            f"SELECT code, data FROM race_rooms WHERE code IN ({placeholders})"
        ), keys).fetchall())
    reported = set()
    for reference in references:
        data = rooms.get(reference.code)
        if not data:
            continue
        room = json.loads(data)
        if room.get("ruleset") != RULESET or room["starts"] is None:
            continue
        viewer = find_participant(room, reference.token)
        if viewer and viewer["id"] not in reported:
            reported.add(viewer["id"])
            yield room, viewer


def recently_seen(references):
    now = time.time()
    seen = {}
    for room, _ in verified_history(references):
        for question, (offset, _) in zip(room_questions(room), schedule_for(room)):
            opened = room["starts"] + offset
            if opened <= now and (key := question.get("id")):
                seen[key] = max(seen.get(key, 0), opened)
    return seen


def assign_questions(room, bank):
    randomizer = secrets.SystemRandom()
    seen = {}
    for player in room["players"]:
        for key, opened in player.pop("seen", {}).items():
            seen[key] = max(seen.get(key, 0), opened)
    selected = []
    for skill in SKILLS:
        variants = [question for question in bank if question["skill"] == skill]
        # Random among unseen choices. Once a skill is exhausted, bring back its oldest question.
        shuffled = randomizer.sample(variants, len(variants))
        choice = min(shuffled, key=lambda question: seen.get(question["id"], 0))
        selected.append({**choice, "skill": skill})
    randomizer.shuffle(selected)
    room["questions"] = selected
    room["orders"] = [randomizer.sample(range(3), 3) for _ in selected]


def options(room, gate):
    return [room_questions(room)[gate]["choices"][index] for index in room["orders"][gate]]


def award(room, player, gate):
    choice = player["answers"].get(str(gate))
    return options(room, gate)[choice]["points"] if choice is not None else 0


def receipt(room, player, gate, full=False):
    question = room_questions(room)[gate]
    choices = options(room, gate)
    best = max(choices, key=lambda choice: choice["points"])
    chosen = player["answers"].get(str(gate))
    choice = choices[chosen] if chosen is not None else None
    result = {"index": gate, "skill": question["skill"], "task": question["task"],
              "points": choice["points"] if choice else 0,
              "best": best["text"], "selected": choice["text"] if choice else None,
              "feedback": choice["feedback"] if choice else "This gate closed before you chose a prompt.",
              "best_feedback": best["feedback"]}
    if full:
        result.update(options=choices, selected_index=chosen)
    return result


def view(room, revision, player, now=None):
    now = time.time() if now is None else now
    elapsed = now - room["starts"] if room["starts"] is not None else None
    schedule = schedule_for(room)
    difficulty = room.get("difficulty", "easy")
    window = WINDOWS[difficulty]
    timing = ({"first": FIRST_GATE, "interval": window + GATE_BREAK, "window": window,
               "duration": finish_at(room, schedule)} if "schedule" in room else TIMING)
    state = ("lobby" if elapsed is None else "countdown" if elapsed < 0 else
             "results" if elapsed >= timing["duration"] else "racing")
    gate_index = active_gate(schedule, elapsed) if elapsed is not None else None
    closed = [i for i, (_, closes) in enumerate(schedule) if elapsed is not None and elapsed >= closes]
    gate = None
    if gate_index is not None:
        question = room_questions(room)[gate_index]
        gate = {"index": gate_index, "skill": question["skill"], "task": question["task"],
                "opens": room["starts"] + schedule[gate_index][0],
                "closes": room["starts"] + schedule[gate_index][1],
                "brief": question.get("brief") or BRIEFS.get(question["skill"], ""),
                "choices": [choice["text"] for choice in options(room, gate_index)]}
    players = []
    for lane, racer in enumerate(room["players"]):
        awards = [award(room, racer, index) for index in closed]
        players.append({"id": racer["id"], "name": racer["name"], "car": racer["car"], "lane": lane,
                        "score": sum(awards), "boosts": awards,
                        "answered": gate_index is not None and str(gate_index) in racer["answers"]})
    winners = []
    if state == "results":
        best = max(driver["score"] for driver in players)
        winners = [driver["id"] for driver in players if driver["score"] == best]
    return {"code": room["code"], "sequence": revision, "state": state, "now": now,
            "starts": room["starts"], "host": room["host"], "players": players,
            "timing": timing, "difficulty": difficulty,
            "gate_count": GATES, "last_close": schedule[-1][1], "schedule": room.get("schedule"),
            "gate": gate, "winners": winners,
            "you": {"id": player["id"],
                    "locked_choice": player["answers"].get(str(gate_index)) if gate_index is not None else None,
                    "receipts": [receipt(room, player, index, full=state == "results") for index in closed]}}


@router.get("/tutorial")
def tutorial():
    return TUTORIAL


@router.get("/time")
async def server_time():
    return {"now": time.time()}


@router.post("/history")
def history(payload: RaceHistory, request: Request):
    accounts.limit(request, "race-history", 40, 300)
    now = time.time()
    results = []
    for room, player in verified_history(payload.previous):
        finished = room["starts"] + finish_at(room, schedule_for(room))
        if finished > now:
            continue
        opponent = next(p for p in room["players"] if p["id"] != player["id"])
        receipts = [receipt(room, player, index, full=True) for index in range(GATES)]
        results.append({"id": player["id"], "code": room["code"],
                        "difficulty": room.get("difficulty", "easy"), "finished": finished,
                        "opponent": opponent["name"], "score": sum(row["points"] for row in receipts),
                        "opponent_score": sum(award(room, opponent, index) for index in range(GATES)),
                        "receipts": receipts})
    return sorted(results, key=lambda result: result["finished"], reverse=True)


@router.post("", status_code=201)
def create(payload: HostSetup, request: Request, user: Candidate):
    with store.db() as connection:
        if not circuit_management.read_settings(connection)["enabled"]:
            raise HTTPException(409, "ProofLoop has paused new Circuit duels. You can still take a solo practice lap.")
    accounts.limit(request, "race-create", 8, 600)
    player, token = seat(payload, user["id"])
    for _ in range(8):
        code = "".join(secrets.choice(ALPHABET) for _ in range(6))
        room = {"code": code, "ruleset": RULESET, "created": time.time(), "starts": None, "host": player["id"],
                "difficulty": payload.difficulty, "questions": [],
                "players": [player]}
        with store.db() as conn:
            written = conn.execute(store.sql("INSERT INTO race_rooms (code, data) VALUES (?, ?) ON CONFLICT (code) DO NOTHING"),
                                   (code, json.dumps(room))).rowcount
        if written:
            return {"token": token, "room": view(room, 0, player)}
    raise HTTPException(503, "Could not create a room. Try again.")


@router.post("/{code}/join")
def join(code: str, payload: RacerName, request: Request, user: Candidate):
    accounts.limit(request, "race-join", 24, 300)
    joining, token = seat(payload, user["id"])
    def edit(room):
        if room["starts"] is not None:
            raise HTTPException(409, "This race has already started.")
        if user["id"] in room.get("removed", ()):
            raise HTTPException(403, "The host removed you from this room.")
        players = room["players"]
        own = [p for p in players if p.get("account") == user["id"]]
        named = next((p for p in players if p["name"].casefold() == payload.name.casefold()), None)
        # Seat tokens live in one tab's storage. A new tab of the same account
        # reclaims its seat with a fresh token, which retires the old tab's token.
        mine = named if named and named.get("account") == user["id"] else None
        if not mine and len(players) >= 2 and len(own) == 1:
            mine = own[0]
        if mine:
            mine.update(token=joining["token"], car=payload.car)
            return mine, True
        if len(players) >= 2:
            raise HTTPException(409, "Both seats in this room are taken.")
        if named:
            raise HTTPException(409, "Choose a different driver name.")
        players.append(joining)
        return joining, True
    room, revision, player = mutate(request, code, edit)
    return {"token": token, "room": view(room, revision, player)}


@router.get("/{code}")
def snapshot(code: str, token: RaceToken = None):
    room, revision = load_room(code)
    return view(room, revision, participant(room, token))


@router.get("/{code}/events")
async def events(code: str, request: Request, token: RaceToken = None):
    # Subscribe before loading the initial revision. Commits during that read
    # are queued, including mutations made by a different API process.
    subscriptions = request.app.state.race_updates.subscribe(code.upper())
    changes = subscriptions.__enter__()
    try:
        initial, initial_revision = await asyncio.to_thread(load_room, code)
        player = participant(initial, token)
    except BaseException:
        subscriptions.__exit__(None, None, None)
        raise

    async def frames():
        room, revision = initial, initial_revision
        signature = None
        end = time.monotonic() + 150
        reconcile = time.monotonic() + HEARTBEAT
        try:
            while time.monotonic() < end:
                if room.get("closed"):
                    return
                payload = view(room, revision, participant(room, token))
                gate = payload["gate"]
                current = (revision, payload["state"], gate["index"] if gate else None, len(payload["you"]["receipts"]))
                if current != signature:
                    yield "data: " + json.dumps(payload, separators=(",", ":")) + "\n\n"
                    signature = current
                if payload["state"] == "results":
                    return

                wait = min(end, reconcile) - time.monotonic()
                if payload["starts"] is not None:
                    elapsed = time.time() - payload["starts"]
                    boundaries = [0, *(point for gate in schedule_for(room) for point in gate),
                                  payload["timing"]["duration"]]
                    # Use the snapshot time when selecting a boundary so a
                    # deadline crossed while flushing data is sent immediately.
                    sampled = payload["now"] - payload["starts"]
                    boundary = next((step for step in boundaries if step > sampled), None)
                    if boundary is not None:
                        wait = min(wait, boundary - elapsed)
                try:
                    changed_revision, changed_room = await asyncio.wait_for(changes.get(), max(0.001, wait))
                except TimeoutError:
                    if time.monotonic() >= reconcile:
                        await asyncio.to_thread(accounts.require_candidate, request)
                        room, revision = await asyncio.to_thread(load_room, code)
                        reconcile = time.monotonic() + HEARTBEAT
                        yield ": keep-alive\n\n"
                else:
                    if changed_revision > revision:
                        if changed_room is None:
                            room, revision = await asyncio.to_thread(load_room, code)
                        else:
                            room, revision = changed_room, changed_revision
        except HTTPException:
            return
        finally:
            subscriptions.__exit__(None, None, None)

    return StreamingResponse(frames(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


@router.post("/{code}/car")
def choose_car(code: str, payload: CarChoice, request: Request, token: RaceToken = None):
    def edit(room):
        player = participant(room, token)
        if room["starts"] is not None:
            raise HTTPException(409, "Cars are locked once the race starts.")
        if player["car"] == payload.car:
            return player, False
        player["car"] = payload.car
        return player, True
    room, revision, player = mutate(request, code, edit)
    return view(room, revision, player)


@router.post("/{code}/leave", status_code=204)
def leave(code: str, request: Request, token: RaceToken = None):
    def edit(room):
        player = participant(room, token)
        if room["starts"] is not None:
            raise HTTPException(409, "The race has started. Your result stays in this room.")
        if player["id"] == room["host"]:
            room["closed"] = True
        else:
            room["players"].remove(player)
        return player, True
    mutate(request, code, edit)


@router.post("/{code}/kick")
def kick(code: str, payload: Removal, request: Request, token: RaceToken = None):
    def edit(room):
        player = participant(room, token)
        if player["id"] != room["host"]:
            raise HTTPException(403, "Only the host can remove a driver.")
        if room["starts"] is not None:
            raise HTTPException(409, "Drivers can't be removed once the race starts.")
        guest = next((p for p in room["players"] if p["id"] == payload.player != room["host"]), None)
        if not guest:
            return player, False
        room["players"].remove(guest)
        # The removed account can't rejoin with the shared code. The host's own account stays welcome.
        if guest.get("account") and guest["account"] != player.get("account"):
            room.setdefault("removed", []).append(guest["account"])
        return player, True
    room, revision, player = mutate(request, code, edit)
    return view(room, revision, player)


@router.post("/{code}/start")
def start(code: str, request: Request, token: RaceToken = None):
    room, _ = load_room(code)
    participant(room, token)
    bank = circuit_management.published_questions(room.get("difficulty", "easy"))

    def edit(room):
        player = participant(room, token)
        if player["id"] != room["host"]:
            raise HTTPException(403, "Only the host can start the race.")
        if room["starts"] is not None:
            return player, False
        if len(room["players"]) != 2:
            raise HTTPException(409, "Both drivers must be on the grid.")
        if "difficulty" in room:
            assign_questions(room, bank)
        window = WINDOWS[room.get("difficulty", "easy")]
        opens = [FIRST_GATE + index * (window + GATE_BREAK) for index in range(GATES)]
        room["schedule"] = [[offset, offset + window] for offset in opens]
        room["starts"] = time.time() + 4
        return player, True
    room, revision, player = mutate(request, code, edit)
    return view(room, revision, player)


@router.post("/{code}/answer")
def answer(code: str, payload: Answer, request: Request, token: RaceToken = None):
    received = time.time()

    def edit(room):
        player = participant(room, token)
        key = str(payload.gate)
        if key in player["answers"]:
            if player["answers"][key] == payload.choice:
                return player, False
            raise HTTPException(409, "Your choice is already locked.")
        schedule = schedule_for(room)
        if room["starts"] is None or active_gate(schedule, received - room["starts"]) != payload.gate:
            raise HTTPException(409, "That gate is closed. Choose a prompt at the next gate.")
        player["answers"][key] = payload.choice
        if "schedule" in room and all(key in driver["answers"] for driver in room["players"]):
            gate = schedule[payload.gate]
            close = min(gate[1], time.time() - room["starts"] + 0.65)
            shift = gate[1] - close
            gate[1] = close
            for later in schedule[payload.gate + 1:]:
                later[0] -= shift
                later[1] -= shift
        return player, True
    room, revision, player = mutate(request, code, edit)
    return view(room, revision, player)
