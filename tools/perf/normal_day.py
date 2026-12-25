"""A normal day on a served workspace (S-1205): Today's whole opening, saving a to-do and Today's list refreshing, each
timed on a real open page and over HTTP, with nothing coming in or with one message every three to four minutes.

    uv run python -m tools.perf.normal_day <copy of a seeded workspace> 8890 --minutes 30 [--arrivals] [--out <folder>]

The tool starts the app (`tools/perf/serve_seeded.py`, with its worker, its request log and its steps), keeps Today and
the to-dos screen open in a browser for the whole run (`tools/perf/normal_day_pages.mjs`), opens Today afresh in its own
page for each timed opening (`tools/perf/browser_today.mjs`) and stops only the app it started. It changes nothing in
the app: a message arrives by being written into the first watched folder and read by the app's own "read now" route.

Every sample is one line of `samples.jsonl` (what, start, end, its figures). With arrivals each message is one line of
`arrivals.jsonl`: when the file was written, when the app was asked to read it, when the read answered (the app has
taken the message in), when its request finished, and when the open page settled after it. A sample is "during an
arrival" when its time overlaps an arrival's window, from the read being asked for until the request has finished and
the page's reads for it have answered; every other sample is "between arrivals" (`classify`, `window_end`).
`normal_day_summary.py` gives p50 and p95 for each."""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import random
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

from tests.free_space import refuse_when_low
from tools.perf import process_stats

TOKEN = "e2e-token"
REPO = Path(__file__).resolve().parents[2]
#: A message arrives every 180 to 240 seconds.
ARRIVAL_GAP_S = (180.0, 240.0)
#: The pause before each sample, as a person clicks.
PAUSE_S = (4.0, 8.0)
#: The reads Today's page makes when its list refreshes after an event (seen on the open page, `normal_day_pages.mjs`
#: dump), in the order the page asks; the first is the list itself.
REFRESH_READS = (
    "/api/today/queue",
    "/api/status",
    "/api/plugin-today",
    "/api/stages/requests",
    "/api/views",
    "/api/notifications/waiting",
    "/api/changes/any",
    "/api/waiting",
    "/api/today/agenda",
    "/api/today/learning",
    "/api/brief",
    "/api/today/arrived",
    "/api/handled/counts",
    "/api/today/acquisition",
    "/api/week-ahead",
    "/api/brief?form=monday",
)
#: What a write refetches (as `tools/perf/measure.py` does).
WRITE_REFETCH = ("/api/today/queue", "/api/today/todo", "/api/status")
#: The browser makes at most this many requests at a time to one host.
BROWSER_CONNECTIONS = 6
#: A request is finished when it has left these states.
OPEN_STATES = ("queued", "running")
#: The fewest samples of each kind a run takes, however long that is (the brief: 12 saves and refreshes on the page, 30
#: over HTTP; the openings are the 13 of the first batch and the loop's).
MINIMUMS = {"launch": 13, "save": 12, "refresh": 12, "http_write": 30, "http_refresh": 30}
#: The figures a launch reports.
OPENING = ("launchDrawnMs", "launchFirstScreenMs", "launchReadyMs", "backReadyMs")


# ---- the pure parts -----------------------------------------------------------------------------------------------


def arrival_gaps(seed: int, count: int) -> list[float]:
    """The seconds between one message and the next: each from 180 to 240, the same for the same seed."""
    rng = random.Random(seed)
    return [round(rng.uniform(*ARRIVAL_GAP_S), 1) for _ in range(count)]


def arrival_times(seed: int, count: int, first: float = 60.0) -> list[float]:
    """When each message arrives, in seconds from the start: the first after `first`, then each gap later."""
    at, out = first, []
    for gap in arrival_gaps(seed, count):
        out.append(round(at, 1))
        at += gap
    return out


def pauses(seed: int, count: int) -> list[float]:
    rng = random.Random(seed)
    return [round(rng.uniform(*PAUSE_S), 2) for _ in range(count)]


def percentile(values: list[float], p: float) -> float:
    """The value at fraction `p` of the sorted values, the nearest-rank way (p50 of 1,2,3,4 is 2)."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


def figures(values: list[float]) -> dict[str, Any]:
    """n, p50, p95, max of a list (empty: n 0)."""
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "p50": round(statistics.median(values), 1),
        "p95": round(percentile(values, 0.95), 1),
        "max": round(max(values), 1),
    }


def window_end(reads: list[dict[str, float]], sent: float, done: float, after: float = 5.0) -> float:
    """When the open page has settled after an arrival: the last answer among the reads the page started from the
    message's read being asked for until `after` seconds past its request finishing (the burst the change set off).
    Never before the request finished."""
    ends = [r["end"] for r in reads if sent <= r["start"] <= done + after]
    return max([done, *ends])


def overlaps(start: float, end: float, window: tuple[float, float]) -> bool:
    return start <= window[1] and end >= window[0]


def classify(sample: dict[str, Any], windows: list[tuple[float, float]]) -> str:
    """ "during" when the sample's time overlaps some arrival's window, else "between"."""
    return "during" if any(overlaps(sample["start"], sample["end"], w) for w in windows) else "between"


def samples_wanted(text: str | None) -> dict[str, int]:
    """The fewest samples of each kind a run takes: every kind's own (`MINIMUMS`), or only the kinds named in
    "launch=25,save=20"."""
    if not text:
        return dict(MINIMUMS)
    wanted: dict[str, int] = {}
    for part in text.split(","):
        kind, _, count = part.partition("=")
        if kind not in MINIMUMS or not count.isdigit():
            raise ValueError(f"{part!r} is not one of {', '.join(MINIMUMS)} with a count, as launch=25")
        wanted[kind] = int(count)
    return wanted


def needs_during(counts: dict[str, int], kinds: tuple[str, ...], wanted: int = 10) -> list[str]:
    """The kinds of sample that still lack `wanted` samples during an arrival, fewest first."""
    return sorted((k for k in kinds if counts.get(k, 0) < wanted), key=lambda k: counts.get(k, 0))


# ---- the app and the pages -----------------------------------------------------------------------------------------


def call(port: int, path: str, method: str = "GET", body: Any = None) -> tuple[Any, float, float, float]:
    """One request to the app: (its JSON, start, end, milliseconds)."""
    data = None if body is None and method != "POST" else json.dumps(body if body is not None else {}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    t0 = time.time()
    p0 = time.perf_counter()
    raw = urllib.request.urlopen(req, timeout=300).read()
    ms = (time.perf_counter() - p0) * 1000
    return (json.loads(raw) if raw else None), t0, time.time(), ms


class Pages:
    """The long-lived browser process: commands out as JSON lines, answers back by id."""

    def __init__(self, port: int, log: Path) -> None:
        self.proc = subprocess.Popen(
            ["node", "tools/perf/normal_day_pages.mjs", str(port)],
            cwd=REPO,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log.open("w"),  # noqa: SIM115 - kept open for the browser process's life
            text=True,
        )
        self.next_id = 1
        self.waiting: dict[int, queue.Queue] = {}
        self.ready: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.ready.get(timeout=600)

    def _read(self) -> None:
        for line in self.proc.stdout:  # type: ignore[union-attr]
            row = json.loads(line)
            if row["id"] == 0:
                self.ready.put(row)
            else:
                self.waiting.pop(row["id"]).put(row)

    def ask(self, cmd: str, **args: Any) -> dict[str, Any]:
        number = self.next_id
        self.next_id += 1
        box: queue.Queue = queue.Queue()
        self.waiting[number] = box
        self.proc.stdin.write(json.dumps({"id": number, "cmd": cmd, **args}) + "\n")  # type: ignore[union-attr]
        self.proc.stdin.flush()  # type: ignore[union-attr]
        row = box.get(timeout=300)
        if not row.get("ok"):
            raise RuntimeError(f"{cmd}: {row.get('error')}")
        return row

    def quit(self) -> int:
        try:
            self.proc.stdin.write(json.dumps({"id": 0, "cmd": "quit"}) + "\n")  # type: ignore[union-attr]
            self.proc.stdin.flush()  # type: ignore[union-attr]
            return self.proc.wait(timeout=60)
        except Exception:  # noqa: BLE001 - stopped by its own id below
            self.proc.kill()
            return -9


def load() -> list[float]:
    return list(os.getloadavg())


def rss_mb(pid: int) -> float | None:
    return process_stats.resident_mb(pid)


def watched_folder(copy: Path) -> tuple[str, Path]:
    """The first watched source's id and its folder in the copy, from the copy's own watch settings."""
    sources = yaml.safe_load((copy / "config" / "watch.yaml").read_text(encoding="utf-8"))["sources"]
    first = sources[0]
    folder = Path(first["settings"]["path"])
    return first["id"], folder if folder.is_absolute() else copy / folder


def db_path(copy: Path) -> Path:
    found = sorted(copy.glob("*.db"))
    if not found:
        raise SystemExit(f"no database in {copy}")
    return found[0]


class Intake:
    """Messages arriving through the app's own intake, and the finishing of the request each makes."""

    def __init__(self, copy: Path, port: int) -> None:
        self.copy, self.port = copy, port
        self.source, self.folder = watched_folder(copy)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(f"file:{db_path(copy)}?mode=ro", uri=True, timeout=30, check_same_thread=False)
        self.number = 0

    def _top(self) -> int:
        row = self.db.execute("SELECT MAX(rowid) FROM records WHERE kind='request'").fetchone()
        return row[0] or 0

    def arrive(self) -> dict[str, Any]:
        """Write one message into the folder and have the app read it now. The request finishing is `finish()`."""
        self.number += 1
        base = self._top()
        text = (
            f"Subject: Re: arrival {self.number} proof schedule\n\n"
            f"Hello, this is message {self.number} from the printer at example.com. Please confirm the proof "
            f"for the spring schedule when you can. Thanks, Sender {self.number}.\n"
        )
        name = f"arrival-{self.number:04d}.txt"
        written = time.time()
        (self.folder / name).write_text(text, encoding="utf-8")
        view, sent, answered, _ = call(self.port, f"/api/watch/{self.source}/read", "POST")
        return {
            "n": self.number,
            "file": name,
            "written": written,
            "read_sent": sent,
            "read_answered": answered,
            "base_rowid": base,
            "items": (view or {}).get("items"),
        }

    def finish(self, arrival: dict[str, Any], limit: float = 60.0) -> float | None:
        """The time the request the message made has left queued and running (the assistant has answered), or None
        when no
        request appeared or it did not finish in `limit` seconds."""
        stop = time.time() + limit
        seen = False
        while time.time() < stop:
            rows = self.db.execute(
                "SELECT json_extract(data,'$.state') FROM records WHERE kind='request' AND rowid>?",
                (arrival["base_rowid"],),
            ).fetchall()
            if rows:
                seen = True
                if all(r[0] not in OPEN_STATES for r in rows):
                    return time.time()
            elif time.time() - arrival["read_answered"] > 10 and not seen:
                return None
            time.sleep(0.05)  # the clock of the measurement: how finely the finish is seen
        return None


# ---- the samples ---------------------------------------------------------------------------------------------------


class Run:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.copy = Path(args.copy).resolve()
        self.out = Path(args.out).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.port = int(args.port)
        self.samples: list[dict[str, Any]] = []
        self.arrivals: list[dict[str, Any]] = []
        self.counts: dict[str, int] = {}
        self.todo_number = 0
        self.lock = threading.Lock()
        self.exit_codes: dict[str, int] = {}
        self.person = ""
        self.signed_at = 0.0

    # -- recording
    def record(self, kind: str, start: float, end: float, **figures_: Any) -> dict[str, Any]:
        row = {"kind": kind, "start": start, "end": end, **figures_}
        with self.lock:
            self.samples.append(row)
            self.counts[kind] = self.counts.get(kind, 0) + 1
            with (self.out / "samples.jsonl").open("a") as f:
                f.write(json.dumps(row) + "\n")
        return row

    # -- the samples
    def launch(self, seed: int, runs: int = 1, pause: bool = False, tag: str = "loop") -> None:
        cmd = [
            "node",
            "tools/perf/browser_today.mjs",
            str(self.port),
            str(runs),
            "--steps",
            str(self.out / "steps.jsonl"),
        ]
        if pause:
            cmd += ["--pause", str(seed)]
        else:
            self.settle()
        began = time.time()
        done = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, env=os.environ)
        self.exit_codes[f"browser_today_{tag}_{seed}_{len(self.samples)}"] = done.returncode
        (self.out / "browser-errors.log").open("a").write(done.stderr)
        if done.returncode != 0:
            self.record("launch_error", began, time.time(), tag=tag, error=done.stderr[-300:])
            return
        for r in json.loads(done.stdout):
            self.record(
                "launch",
                r["launchStartMs"] / 1000,
                r["launchEndMs"] / 1000,
                tag=tag,
                stepsOverlappedLaunch=r.get("stepsOverlappedLaunch"),
                backStart=r["backStartMs"] / 1000,
                backEnd=r["backEndMs"] / 1000,
                **{k: r[k] for k in (*OPENING, "firstScreenReads", "backReads", "totalApiRequests")},
            )

    #: The app keeps the newest 20 signed-in sessions and every timed opening signs in as one, so the page kept open
    #: signs in again before this many openings have passed (or its own session is the oldest and is ended).
    RESIGN_AFTER_LAUNCHES = 12

    def keep_session(self) -> None:
        """Sign the open page in again when enough openings have been made since it last did."""
        launches = sum(1 for s in self.samples if s["kind"] == "launch" and s["start"] > self.signed_at)
        if launches < self.RESIGN_AFTER_LAUNCHES:
            return
        self.settle()
        row = self.pages.ask("resign")
        self.signed_at = row["end"] / 1000
        self.record("resign", row["start"] / 1000, row["end"] / 1000)

    def settle(self) -> None:
        """Let the open page finish the reads an earlier change set off, so a sample is not timed inside them."""
        self.pages.ask("quiet", ms=1500, timeout=60000)

    def save(self) -> None:
        self.settle()
        self.todo_number += 1
        row = self.pages.ask("save", text=f"Check the proof number {self.todo_number} saved on the page")
        if row.get("timedOut"):
            self.record("save_timeout", row["start"] / 1000, row["end"] / 1000)
            return
        self.record(
            "save",
            row["start"] / 1000,
            row["end"] / 1000,
            ms=row["ms"],
            answer_ms=row.get("answerMs"),
            after_answer_ms=row.get("afterAnswerMs"),
        )

    def refresh(self) -> None:
        self.settle()
        self.todo_number += 1
        row = self.pages.ask("refresh", text=f"Confirm the venue for refresh {self.todo_number}", person=self.person)
        if row.get("timedOut"):
            self.record("refresh_timeout", row["start"] / 1000, row["end"] / 1000, page_said=row.get("state"))
            return
        self.record(
            "refresh",
            row["start"] / 1000,
            row["end"] / 1000,
            ms=row["fromSentMs"],
            from_answered_ms=row["fromAnsweredMs"],
            answer_ms=row["answerMs"],
        )

    def http_write(self) -> None:
        self.settle()
        self.todo_number += 1
        body = {"text": f"Check the proof number {self.todo_number} over http", "owners": [self.person]}
        made, start, answered, write_ms = call(self.port, "/api/todos", "POST", body)
        p0 = time.perf_counter()
        with ThreadPoolExecutor(BROWSER_CONNECTIONS) as pool:
            list(pool.map(lambda u: call(self.port, u), WRITE_REFETCH))
        refetch_ms = (time.perf_counter() - p0) * 1000
        end = time.time()
        for cs in reversed(made["changesets"]):  # taken back, not part of the figure
            call(self.port, f"/api/changesets/{cs}/undo", "POST", {"ops": None})
        self.record(
            "http_write",
            start,
            end,
            write_ms=round(write_ms, 1),
            refetch_ms=round(refetch_ms, 1),
            ms=round(write_ms + refetch_ms, 1),
        )

    def http_refresh(self) -> None:
        self.settle()
        start = time.time()
        p0 = time.perf_counter()
        with ThreadPoolExecutor(BROWSER_CONNECTIONS) as pool:
            rows = list(pool.map(lambda u: call(self.port, u), REFRESH_READS))
        total = (time.perf_counter() - p0) * 1000
        self.record("http_refresh", start, time.time(), ms=round(total, 1), queue_ms=round(rows[0][3], 1))

    def sample(self, kind: str, seed: int = 0) -> None:
        """One sample of `kind`; one that fails is a line of its own (`<kind>_error`), never dropped, never a stop."""
        began = time.time()
        try:
            self.keep_session()
            {
                "launch": lambda: self.launch(seed),
                "save": self.save,
                "refresh": self.refresh,
                "http_write": self.http_write,
                "http_refresh": self.http_refresh,
            }[kind]()
        except Exception as err:  # noqa: BLE001 - recorded
            self.record(f"{kind}_error", began, time.time(), error=f"{type(err).__name__}: {err}"[:300])

    # -- the run
    def run(self) -> None:
        a = self.args
        started = time.time()
        steps, requests = self.out / "steps.jsonl", self.out / "requests.jsonl"
        for f in (steps, requests):
            f.unlink(missing_ok=True)
        meta: dict[str, Any] = {
            "copy": str(self.copy),
            "arrivals": a.arrivals,
            "minutes": a.minutes,
            "seed": a.seed,
            "cores": os.cpu_count(),
            "load_start": load(),
            "started": started,
        }
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tools.perf.serve_seeded",
                str(self.copy),
                str(self.port),
                "worker",
                f"steps={steps}",
                f"requests={requests}",
                "cpu",
            ],
            cwd=REPO,
            stdout=(self.out / "serve.log").open("w"),  # noqa: SIM115 - kept open for the app's life
            stderr=subprocess.STDOUT,
        )
        try:
            while True:
                try:
                    call(self.port, "/api/health")
                    break
                except Exception:  # noqa: BLE001 - not up yet
                    if server.poll() is not None:
                        raise SystemExit("the app did not start") from None
                    time.sleep(0.5)
            who = call(self.port, "/api/me")[0]
            self.person = who["person"]
            self.pages = Pages(self.port, self.out / "pages.log")
            meta["sizes_start"] = self.sizes()
            self.pause_rng = random.Random(a.seed)
            # 1. The whole opening, on its own: the first opening after the start, then twelve more.
            self.launch(a.seed, runs=a.batch, pause=True, tag="batch")
            # 2. The loop of samples (and the messages), once the worker has done what the start gave it.
            meta["worker_quiet_after_s"] = self.worker_quiet(steps, limit_s=a.worker_wait)
            self.loop(started, meta)
            meta["load_end"] = load()
            meta["rss_mb_end"] = rss_mb(server.pid)
            meta["sizes_end"] = self.sizes()
            dump = self.pages.ask("dump")
            (self.out / "pages-dump.json").write_text(json.dumps(dump), encoding="utf-8")
            if a.arrivals:
                self.settle_arrivals(dump)
            self.exit_codes["pages"] = self.pages.quit()
        finally:
            server.terminate()
            try:
                self.exit_codes["server"] = server.wait(timeout=30)
            except subprocess.TimeoutExpired:
                server.kill()
                self.exit_codes["server"] = -9
        meta["ended"] = time.time()
        meta["exit_codes"] = self.exit_codes
        (self.out / "run.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")

    def worker_quiet(self, steps: Path, quiet_s: float = 15.0, limit_s: float = 600.0) -> float:
        """Wait (at most `limit_s`) until no worker step has been open or ended for `quiet_s`; the seconds waited."""
        began = time.time()
        while time.time() - began < limit_s:
            rows = (
                [json.loads(x) for x in steps.read_text(encoding="utf-8").splitlines() if x.strip()]
                if steps.exists()
                else []
            )
            opened = {r["thread"]: r["begin"] for r in rows if "begin" in r}
            for r in rows:
                if "end" in r and opened.get(r["thread"]) == r["start"]:
                    opened.pop(r["thread"])
            last = max([r.get("end", r.get("begin", 0)) for r in rows] or [0])
            if not opened and time.time() - last >= quiet_s:
                break
            time.sleep(2)  # the wait for the worker to finish what the start gave it
        return round(time.time() - began, 1)

    def sizes(self) -> dict[str, Any]:
        todo = call(self.port, "/api/today/todo")[0]
        waiting = call(self.port, "/api/waiting")[0]
        changes = call(self.port, "/api/changes")[0]
        shown = self.pages.ask("counts")
        return {
            "todos_open": len(todo),
            "todos_waiting_on_you": waiting["open"]["total"],
            "waiting_changes": waiting["changed"]["total"],
            "changes_listed": len(changes) if isinstance(changes, list) else None,
            "today_lines": shown["today"]["lines"],
            "today_header": shown["today"]["header"],
        }

    def loop(self, started: float, meta: dict[str, Any]) -> None:
        a = self.args
        caps = {"save": a.cap, "refresh": a.cap, "http_write": 30, "http_refresh": 30}
        wanted = samples_wanted(a.take)
        kinds = tuple(wanted)
        plan = arrival_times(a.seed, 200) if a.arrivals else []
        intake = Intake(self.copy, self.port) if a.arrivals else None
        n_arrival = 0
        pause_list = pauses(a.seed, 100000)
        k = 0
        loop_started = time.time()
        (self.out / "load.jsonl").open("a").write(json.dumps({"t": time.time(), "load": load()}) + "\n")
        last_load = time.time()
        while True:
            elapsed = time.time() - loop_started
            enough = all(self.counts.get(kind, 0) >= n for kind, n in wanted.items())
            if a.arrivals:
                during = self.during_counts()
                done = (
                    elapsed >= a.minutes * 60
                    and enough
                    and not needs_during(during, kinds + ("arrival_refresh",))
                    and n_arrival >= a.min_arrivals
                )
                if elapsed > a.max_minutes * 60:
                    meta["stopped_by_limit"] = True
                    done = True
            else:
                done = elapsed >= a.minutes * 60 and enough
                if elapsed > a.max_minutes * 60:
                    meta["stopped_by_limit"] = True
                    done = True
            if done:
                break
            if intake and elapsed >= plan[n_arrival]:
                n_arrival += 1
                self.arrival(intake, n_arrival)
                continue
            # a sample between arrivals: the one furthest behind, never past its cap
            have = self.between_counts() if intake else self.counts
            options = [x for x in kinds if x == "launch" or have.get(x, 0) < caps[x]] or ["launch"]
            if a.take:  # a run of named kinds takes what it was asked for and no more
                options = [x for x in kinds if have.get(x, 0) < wanted[x]] or options
            kind = min(options, key=lambda x: (have.get(x, 0), kinds.index(x)))
            wait = pause_list[k]
            k += 1
            until = (loop_started + plan[n_arrival]) if intake else None
            if until is not None:
                wait = min(wait, max(0.0, until - time.time()))
            time.sleep(wait)  # a person's pause before the next click
            if intake and time.time() >= loop_started + plan[n_arrival]:
                continue
            self.sample(kind, a.seed + k)
            if time.time() - last_load > 60:
                last_load = time.time()
                (self.out / "load.jsonl").open("a").write(json.dumps({"t": last_load, "load": load()}) + "\n")

    def arrival(self, intake: Intake, n: int) -> None:
        # The message's read runs on its own thread, so the samples begin while the app is taking it in and while
        # the request it makes is worked, not after the read has answered.
        box: dict[str, Any] = {}

        def take_in() -> None:
            box["arrival"] = intake.arrive()
            box["arrival"]["n"] = n
            box["done"] = intake.finish(box["arrival"])

        watcher = threading.Thread(target=take_in, daemon=True)
        watcher.start()
        time.sleep(0.3)  # the read has been sent before the first sample starts
        chain = ["launch"] if n % 2 == 1 else ["http_write", "http_refresh", "save", "refresh"]
        for kind in chain:
            self.sample(kind, self.args.seed + 1000 + n)
        watcher.join(timeout=130)
        arrival = box.get("arrival") or {"n": n, "read_sent": None}
        finished = {"done": box.get("done")}
        arrival["chain"] = chain
        arrival["request_done"] = finished.get("done")
        self.arrivals.append(arrival)
        with (self.out / "arrivals.jsonl").open("a") as f:
            f.write(json.dumps(arrival) + "\n")

    def settle_arrivals(self, dump: dict[str, Any]) -> None:
        """Add to each arrival when the open page had settled (from the page's own log), and write the final file."""
        reads = [{"start": r["start"] / 1000, "end": r["end"] / 1000, "p": r["p"]} for r in dump["today"]]
        final = []
        for arrival in self.arrivals:
            done = arrival.get("request_done")
            if done is None:
                arrival["window"] = None
                final.append(arrival)
                continue
            end = window_end(reads, arrival["read_sent"], done)
            arrival["page_settled"] = end
            arrival["window"] = [arrival["read_sent"], end]
            queue_after = [r for r in reads if r["p"].startswith("/api/today/queue") and r["start"] >= done - 0.05]
            if queue_after:
                first = min(queue_after, key=lambda r: r["start"])
                arrival["list_refreshed_after_ms"] = round((first["end"] - done) * 1000, 1)
            seen = [c["t"] / 1000 for c in dump["todayChanges"] if c["t"] / 1000 >= done]
            if seen and seen[0] - done < 5:
                arrival["list_changed_after_ms"] = round((seen[0] - done) * 1000, 1)
            final.append(arrival)
        (self.out / "arrivals.json").write_text(json.dumps(final, indent=1), encoding="utf-8")

    def between_counts(self) -> dict[str, int]:
        return self._counts("between")

    def during_counts(self) -> dict[str, int]:
        return self._counts("during")

    def _counts(self, which: str) -> dict[str, int]:
        windows = self.windows()
        out: dict[str, int] = {}
        for s in self.samples:
            if classify(s, windows) == which:
                out[s["kind"]] = out.get(s["kind"], 0) + 1
        for a in self.arrivals:
            if which == "during" and a.get("request_done"):
                out["arrival_refresh"] = out.get("arrival_refresh", 0) + 1
        return out

    def windows(self) -> list[tuple[float, float]]:
        """The windows known while the run goes on: the message's read being asked for until its request finished and a
        second more (the final windows, with the page's own answers, are made at the end)."""
        return [(a["read_sent"], a["request_done"] + 4.0) for a in self.arrivals if a.get("request_done")]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("copy")
    p.add_argument("port")
    p.add_argument("--minutes", type=float, default=30)
    p.add_argument("--arrivals", action="store_true")
    p.add_argument("--out")
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--cap", type=int, default=24, help="the most saves and page refreshes taken between arrivals")
    p.add_argument("--batch", type=int, default=13, help="the openings taken first, on their own")
    p.add_argument("--take", help="only these samples, at least this many of each: launch=25,save=20")
    p.add_argument("--worker-wait", type=float, default=600, help="the most seconds waited for a quiet worker")
    p.add_argument("--min-arrivals", type=int, default=10)
    p.add_argument("--max-minutes", type=float, default=150)
    args = p.parse_args()
    samples_wanted(args.take)  # a mistyped kind stops the run before it starts
    args.out = args.out or str(Path(args.copy).parent / (Path(args.copy).name + "-out"))
    Run(args).run()


if __name__ == "__main__":
    refuse_when_low("The measurement")
    main()
