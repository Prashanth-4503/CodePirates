"use client";

import Image from "next/image";
import { DoodleLoading } from "../../components/doodle-loading";
import Link from "next/link";
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronDown,
  Copy,
  Flag,
  GraduationCap,
  History,
  LogOut,
  Radio,
  UserMinus,
  Users,
  Waypoints,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Logo } from "../../components/identity";
import { requestWhenReady } from "../../components/types";
import { CourseScene, RaceArena, ReviewChoices, TutorialArena } from "./arena";
import {
  assetRoot,
  carInfo,
  cars,
  difficulties,
  duelLaps,
  type CarId,
  type Difficulty,
  type FrameSource,
  type RaceHistoryEntry,
  type TutorialQuestion,
} from "./race-model";
import { loadRaceHistory, useRaceRoom } from "./use-race-room";

type RaceController = ReturnType<typeof useRaceRoom>;
type EntryMode = "host" | "join";
const levels = Object.keys(difficulties) as Difficulty[];
const raceDate = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

function RecentRaces() {
  const [races, setRaces] = useState<RaceHistoryEntry[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function refresh() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      setRaces(await loadRaceHistory());
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <details
      className="pc-history"
      onToggle={(event) => {
        if (event.target === event.currentTarget && event.currentTarget.open)
          void refresh();
      }}
    >
      <summary>
        <span>
          <History size={18} /> Recent races
        </span>
        <ChevronDown size={18} />
      </summary>
      <div className="pc-history-content">
        <p>Results and prompt feedback for races played in this browser.</p>
        {busy && <DoodleLoading label="Loading race history…" />}
        {error && (
          <p role="alert">
            {error}{" "}
            <button
              type="button"
              className="pc-text-button"
              onClick={() => void refresh()}
            >
              Retry
            </button>
          </p>
        )}
        {!busy && !error && races?.length === 0 && (
          <p>Finished races will appear here.</p>
        )}
        {races?.map((result) => (
          <details key={result.id} className="pc-history-race">
            <summary>
              <span>
                <strong>vs. {result.opponent}</strong>
                <small>{raceDate.format(result.finished * 1000)}</small>
              </span>
              <span className="pc-level-tag">
                {difficulties[result.difficulty].label}
              </span>
              <span className="pc-history-score">
                <strong>
                  {result.score}–{result.opponent_score}
                </strong>
                <small>
                  {result.score > result.opponent_score
                    ? "Win"
                    : result.score < result.opponent_score
                      ? "Loss"
                      : "Tie"}
                </small>
              </span>
              <ChevronDown size={16} />
            </summary>
            <div className="pc-review">
              <ReviewChoices receipts={result.receipts} />
            </div>
          </details>
        ))}
      </div>
    </details>
  );
}

function CarPicker({
  car,
  onSelect,
  disabled,
}: {
  car: CarId;
  onSelect: (car: CarId) => void;
  disabled?: boolean;
}) {
  return (
    <div className="pc-car-picker" aria-label="Choose a car">
      {cars.map((item) => (
        <button
          type="button"
          key={item.id}
          disabled={disabled}
          className="pc-car-card"
          onClick={() => onSelect(item.id)}
          aria-pressed={car === item.id}
        >
          <Image
            src={assetRoot + item.id + ".webp"}
            alt=""
            width={600}
            height={350}
            unoptimized
          />
          <span>
            <strong>{item.name}</strong>
            <small>{item.style}</small>
          </span>
          {car === item.id && (
            <Check
              size={15}
              className="pc-selection-check"
              aria-label="Selected"
            />
          )}
        </button>
      ))}
    </div>
  );
}

function Entry({
  race,
  car,
  onSelect,
  difficulty,
  setDifficulty,
  startTutorial,
  tutorialPending,
  tutorialError,
}: {
  race: RaceController;
  car: CarId;
  onSelect: (car: CarId) => void;
  difficulty: Difficulty;
  setDifficulty: (difficulty: Difficulty) => void;
  startTutorial: () => void;
  tutorialPending: boolean;
  tutorialError: string;
}) {
  const [mode, setMode] = useState<EntryMode>("host");
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const joinField = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!race.invite) return;
    setMode("join");
    setCode(race.invite);
    if (window.location.hash === "#grid")
      joinField.current?.scrollIntoView({ block: "center" });
  }, [race.invite]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void race.enter(
      name.trim(),
      car,
      difficulty,
      mode === "join" ? code : undefined,
    );
  }

  return (
    <>
      <section className="pc-cover" aria-labelledby="pc-title">
        <div className="pc-hero-copy">
          <h1 id="pc-title">
            Prompt
            <br />
            Circuit.
          </h1>
          <p>Better prompts make faster laps.</p>
          <div className="pc-hero-actions">
            <button
              className="pc-primary"
              type="button"
              onClick={startTutorial}
              disabled={tutorialPending}
            >
              <GraduationCap size={19} />{" "}
              {tutorialPending ? "Opening tutorial…" : "Start solo tutorial"}
            </button>
            <a href="#grid" className="pc-secondary">
              Race a friend <ArrowRight size={17} />
            </a>
          </div>
          {tutorialPending && (
            <DoodleLoading label="Setting up your practice lap…" />
          )}
          {tutorialError && (
            <p className="pc-error" role="alert">
              {tutorialError}
            </p>
          )}
        </div>
        <figure className="pc-hero-track">
          <Image
            src={assetRoot + "course.webp"}
            alt="A 3D white racecourse with an elevated loop and a starting gantry"
            width={1200}
            height={765}
            unoptimized
            priority
          />
          <figcaption>
            <Flag size={16} /> <strong>Solstice Circuit</strong>
            <span>{duelLaps} laps</span>
          </figcaption>
        </figure>
      </section>
      {race.resume && (
        <aside className="pc-resume" aria-label="Your saved race seat">
          <span>
            <Radio size={17} /> Your seat in <strong>{race.resume.code}</strong>{" "}
            is saved for this tab.
          </span>
          <button
            type="button"
            className="pc-text-button"
            onClick={() => race.openSeat(race.resume!)}
          >
            Resume room <ArrowRight size={16} />
          </button>
        </aside>
      )}
      <div className="pc-garage" id="grid">
        <section className="pc-garage-cars" aria-labelledby="pc-garage-title">
          <header>
            <h2 id="pc-garage-title">Choose your car</h2>
            <p>Every car has the same pace. The prompts make the difference.</p>
          </header>
          <CarPicker car={car} onSelect={onSelect} disabled={!!race.busy} />
        </section>
        <section className="pc-entry" aria-label="Duel entry">
          <div className="pc-entry-switch" aria-label="Host or join a race">
            <button
              type="button"
              aria-pressed={mode === "host"}
              onClick={() => setMode("host")}
            >
              <Flag size={16} /> Host a duel
            </button>
            <button
              type="button"
              aria-pressed={mode === "join"}
              onClick={() => setMode("join")}
            >
              <Users size={16} /> Join with code
            </button>
          </div>
          <form onSubmit={submit}>
            <label htmlFor="pc-name">Driver name</label>
            <input
              id="pc-name"
              autoComplete="nickname"
              value={name}
              minLength={2}
              maxLength={24}
              placeholder="e.g. Nightshift"
              required
              onChange={(event) => setName(event.target.value)}
            />
            {mode === "join" && (
              <>
                <label htmlFor="pc-code">Room code</label>
                <input
                  id="pc-code"
                  className="pc-mono"
                  ref={joinField}
                  value={code}
                  onChange={(event) =>
                    setCode(
                      event.target.value
                        .toUpperCase()
                        .replace(/[^2-9A-HJ-NP-Z]/g, "")
                        .slice(0, 6),
                    )
                  }
                  minLength={6}
                  maxLength={6}
                  autoComplete="off"
                  autoCapitalize="characters"
                  placeholder="G7R3QL"
                  required
                />
              </>
            )}
            {mode === "host" && (
              <fieldset
                className="pc-difficulty"
                aria-describedby="pc-difficulty-guide"
                disabled={!!race.busy}
              >
                <legend>Difficulty</legend>
                <div>
                  {levels.map((level) => (
                    <label key={level}>
                      <input
                        type="radio"
                        name="difficulty"
                        value={level}
                        checked={level === difficulty}
                        onChange={() => setDifficulty(level)}
                      />
                      <span>{difficulties[level].label}</span>
                    </label>
                  ))}
                </div>
                <p id="pc-difficulty-guide">
                  {difficulties[difficulty].description}
                </p>
              </fieldset>
            )}
            {race.error && (
              <p className="pc-error" role="alert">
                {race.error}
              </p>
            )}
            <button
              className="pc-primary"
              type="submit"
              disabled={
                !!race.busy ||
                name.trim().length < 2 ||
                (mode === "join" && code.length !== 6)
              }
            >
              {race.busy
                ? "Connecting…"
                : mode === "host"
                  ? "Create room"
                  : "Join room"}{" "}
              <ArrowRight size={17} />
            </button>
          </form>
        </section>
      </div>
      <p className="pc-format">
        <Users size={16} /> Two drivers <span />
        <Waypoints size={16} /> Five prompt gates <span />
        <Flag size={16} /> Best total wins
      </p>
      <RecentRaces />
    </>
  );
}

function Lobby({ race }: { race: RaceController }) {
  const room = race.room!;
  const player = room.players.find((driver) => driver.id === room.you.id)!;
  const host = room.host === player.id;
  const inviteInput = useRef<HTMLInputElement>(null);
  const [copied, setCopied] = useState(false);
  const frame: FrameSource = useRef(() => ({
    cars: [],
    focus: "",
    view: "track",
  }));
  frame.current = () => ({
    cars: room.players.map((driver) => ({
      ...driver,
      progress: 0,
      boosting: false,
    })),
    focus: player.id,
    view: "track",
  });

  async function copyLink() {
    const input = inviteInput.current;
    if (!input) return;
    try {
      await navigator.clipboard.writeText(input.value);
      setCopied(true);
    } catch {
      input.select();
    }
  }

  return (
    <>
      <header className="pc-arena-head">
        <div>
          <button
            className="pc-text-button"
            type="button"
            onClick={race.toGarage}
          >
            <ArrowLeft size={15} /> Garage
          </button>
          <h1>Starting grid</h1>
        </div>
        <div className="pc-race-status">
          <span className="pc-level-tag">
            {difficulties[room.difficulty ?? "easy"].label}
          </span>
          <span className="pc-live">
            <Radio size={16} /> {race.connected ? "Live lobby" : "Connecting…"}
          </span>
        </div>
      </header>
      <div className="pc-lobby">
        <section
          className="pc-lobby-track"
          aria-label="Solstice Circuit preview"
        >
          <CourseScene frame={frame} preview />
          <div className="pc-lobby-track-label">
            <Flag size={17} /> Solstice Circuit <span>{duelLaps} laps</span>
          </div>
        </section>
        <section className="pc-lobby-controls" aria-labelledby="pc-room-code">
          <h2 id="pc-room-code">Room code</h2>
          <strong className="pc-invite-code">{room.code}</strong>
          <div className="pc-invite">
            <input
              aria-label="Race invite link"
              ref={inviteInput}
              readOnly
              value={`${location.origin}/games?join=${room.code}#grid`}
              onFocus={(event) => event.currentTarget.select()}
            />
            <button
              type="button"
              className="pc-secondary"
              onClick={() => void copyLink()}
            >
              <Copy size={15} /> {copied ? "Copied" : "Copy link"}
            </button>
          </div>
          <ol className="pc-lineup" aria-label="Starting drivers">
            {[0, 1].map((index) => {
              const driver = room.players[index];
              return (
                <li key={index}>
                  {driver ? (
                    <>
                      <Image
                        src={assetRoot + driver.car + ".webp"}
                        alt=""
                        width={600}
                        height={350}
                        unoptimized
                      />
                      <div>
                        <strong>{driver.name}</strong>
                        <span>{carInfo(driver.car).name}</span>
                      </div>
                      <small>
                        {room.host === driver.id
                          ? "Host"
                          : driver.id === player.id
                            ? "You"
                            : "Ready"}
                      </small>
                      {host && driver.id !== player.id && (
                        <button
                          type="button"
                          className="pc-text-button pc-remove-driver"
                          disabled={!!race.busy}
                          aria-label={"Remove " + driver.name + " from the grid"}
                          onClick={() =>
                            void race.command("kick", { player: driver.id })
                          }
                        >
                          <UserMinus size={15} />{" "}
                          {race.busy === "kick" ? "Removing…" : "Remove"}
                        </button>
                      )}
                    </>
                  ) : (
                    <p>Waiting for a second driver</p>
                  )}
                </li>
              );
            })}
          </ol>
          {race.error && (
            <p className="pc-error" role="alert">
              {race.error}
            </p>
          )}
          {host ? (
            <button
              type="button"
              className="pc-primary"
              disabled={room.players.length !== 2 || !!race.busy}
              onClick={() => void race.command("start")}
            >
              <Flag size={17} />{" "}
              {race.busy === "start" ? "Starting…" : "Start race"}
            </button>
          ) : (
            <p className="pc-wait">
              <Radio size={15} /> Waiting for the host to start.
            </p>
          )}
          <button
            type="button"
            className="pc-secondary"
            disabled={!!race.busy}
            onClick={() => void race.command("leave")}
          >
            <LogOut size={15} />{" "}
            {race.busy === "leave"
              ? "Leaving…"
              : host
                ? "Leave and close room"
                : "Leave room"}
          </button>
        </section>
      </div>
      <section className="pc-lobby-garage" aria-label="Change your car">
        <h2>Your car</h2>
        <CarPicker
          car={player.car}
          disabled={!!race.busy}
          onSelect={(car) => void race.command("car", { car })}
        />
      </section>
    </>
  );
}

export function PromptCircuit() {
  const race = useRaceRoom();
  const [selected, setSelected] = useState<CarId>("formula");
  const [difficulty, setDifficulty] = useState<Difficulty>("easy");
  const [tutorial, setTutorial] = useState<TutorialQuestion[]>();
  const [tutorialPending, setTutorialPending] = useState(false);
  const [tutorialError, setTutorialError] = useState("");

  async function startTutorial() {
    if (tutorialPending) return;
    setTutorialPending(true);
    setTutorialError("");
    try {
      const questions =
        await requestWhenReady<TutorialQuestion[]>("/races/tutorial");
      if (questions.length === 0)
        throw new Error("The tutorial is unavailable. Try again shortly.");
      setTutorial(questions);
      window.scrollTo(0, 0);
    } catch (failure) {
      setTutorialError((failure as Error).message);
    } finally {
      setTutorialPending(false);
    }
  }

  const room = race.room;
  return (
    <div className="pc-page">
      <header className="pc-nav pc-width">
        <Logo />
        <span>Game modes</span>
        <Link href="/workspace?view=candidate">
          My assessments <ArrowUpRight size={15} />
        </Link>
      </header>
      <main className="pc-width">
        {room ? (
          room.state === "lobby" ? (
            <Lobby key={room.code} race={race} />
          ) : (
            <RaceArena
              key={room.code}
              room={room}
              seat={race.seat}
              serverTime={race.serverTime}
              connected={race.connected}
              busy={race.busy}
              error={race.error}
              onChoose={(gate, choice) =>
                void race.command("answer", { gate, choice })
              }
              toGarage={race.toGarage}
            />
          )
        ) : race.seat ? (
          <div className="pc-loading">
            <DoodleLoading
              label={`Reconnecting to room ${race.seat.code}…`}
              centered
            />
            <button
              type="button"
              className="pc-text-button"
              onClick={race.toGarage}
            >
              <ArrowLeft size={15} /> Back to garage
            </button>
          </div>
        ) : tutorial ? (
          <TutorialArena
            questions={tutorial}
            car={selected}
            toGarage={() => setTutorial(undefined)}
          />
        ) : (
          <Entry
            race={race}
            car={selected}
            onSelect={setSelected}
            difficulty={difficulty}
            setDifficulty={setDifficulty}
            startTutorial={() => void startTutorial()}
            tutorialPending={tutorialPending}
            tutorialError={tutorialError}
          />
        )}
      </main>
      <footer className="pc-footer pc-width">
        <span>
          <Flag size={15} /> Prompt Circuit
        </span>
        <Link href="/">
          ProofLoop home <ArrowUpRight size={14} />
        </Link>
      </footer>
    </div>
  );
}
