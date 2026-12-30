#!/usr/bin/env python3
"""The pilot's watcher: polls the managed sessions and the driven decisions files, and exits on news.

Run as `watcher.py --dir <pilot folder> [--interval 60]`. It writes its pid to <dir>/watcher.pid, polls at
once and then every interval, and exits silently once <dir>/pilot.session does not hold
$CLAUDE_CODE_SESSION_ID. That is checked before the pid is written too, so a watcher of an old window never
replaces the new pilot's pid. Standard library only.

One poll is poll_once, which any process may call. It holds a lock on <dir>/watcher.lock from loading the
snapshot to saving it, so polls run one at a time and each piece of news is found by only one of them.

Managed sessions are the `pilot-*` sessions and the sessions that uncommented `- ... (session <id>)`
lines in <dir>/orders.md name, read with `claude agents --json --all` for each config_dir in
<dir>/workspaces.json. A `(session <id>)` on an indented line counts for the order line above it, but
only when that line is an uncommented top-level `- ` line; ids under a `#` line are ignored. A session
whose orders.md line starts with `# taken over by Juan` is never managed, whatever its name; other
commented lines only stop naming their session. A decisions file
(<workspace>/.ease-context/handoffs/*-decisions.md) is driven when its first line holds the id of a
managed session. News is:
  - a managed session whose state moves into done, stopped, blocked, failed, waiting or idle from none
    of those, including a session not seen before;
  - a new ASK JUAN, `heavy: started` or `answered: ASK JUAN` line in a driven decisions file.
A session missing from a poll keeps its last known state. `heavy: stopped` lines are never news.

A session is idle when `claude agents` lists its status as idle and its state is not one of the ended
states above. It counts as working instead while its transcript (<config_dir>/projects/*/<sessionId>.jsonl)
has a background task it started with no later <task-notification> naming that <task-id>. The start texts
are a background shell command (`Command running in background with ID: <id>`), a shell command moved to
the background after a timeout (`moved to the background (ID: <id>)`) or as a task (`moved to the
background as task <id>`), a background subagent (`Async agent launched successfully` with its
`agentId: <id>`) and a watch (`Monitor started (task <id>`). A foreground subagent's agentId does not
count, since it never gets a task-notification. A missing or unreadable transcript means nothing is pending.

The snapshot is loaded from <dir>/watcher-state.json at the start of every poll and saved there at its end,
so a restarted watcher still finds what happened while none ran. With no saved snapshot, or an unreadable
one, the poll only takes a baseline. The sessions orders.md names count as driven even when `claude agents`
cannot list them.

A worker is limited when an account-wide usage limit cut it, so the keeper can resume it at the reset. It is
the latest session (highest startedAt) of an uncommented `- [<slug>] ` order line in orders.md, by the name and
id rule of a moving item below. It is a managed background session that is not in a turn, and the last
assistant line of its transcript is a `five_hour` or `seven_day` cut with a readable resetsAt, whatever
background task is pending. Its state is `limited`, which is not ended, not stuck and not news. Any other
cut, such as the Fable-only `seven_day_overage_included`, makes no worker limited. A session in a turn after
an account-wide cut was resumed and is working, even when its listed state is still an ended one.

A session is in a turn when it is listed busy, unless the last user or assistant line of its transcript is an
API error, which a limit is too. `claude agents` also lists a session as busy while only a background task it
started still runs, and a resume, a wake or a message writes its user line after the error at once. A managed
session that is listed busy, was cut by any limit and is not in a turn counts as idle in every rule here.

The keeper's record, <dir>/keeper.json, where a missing or unreadable file counts as empty, holds
  {"resumes": {<sessionId>: {"resets_at", "failures", "woke_at"}}, "copies": [<8-character ids>],
   "not_busy": <keeper runs in a row>, "no_watcher": <keeper runs in a row>,
   "wake": null or {"session", "lines", "tried_at", "sent", "completed", "fresh", "quiet"},
   "pilot": null or {"id", "at"}}.
`wake` is about the news that waits for the pilot `session`: its lines, the time of the last try to wake or
start a pilot, whether that try worked, and how many completed ones left those lines waiting. `fresh` and
`quiet` are false until completed wakes that did not help led to a fresh pilot, which starts the count again,
and until the keeper gave up on those lines. `pilot` is the last pilot the keeper started: its 8-character id,
null while it is not known, and the time of that start.
A cut session with 3 failures for the resetsAt of its cut is no longer limited but ended, with its listed
state or, when that is not an ended one, idle. That is news once, as `session <name> (<id>) is <state>: its
resume after the limit failed 3 times`. A session whose id starts with one of `copies` is a copy a failed
resume left behind, and is never managed.

A managed session is stuck when it is idle on a pending wait, as above, and its transcript has not changed
for 15 minutes or more. That is news once, as `session <name> (<id>) is stuck: idle on a pending wait for
15 minutes`. The snapshot keeps `stuck`, the ids already reported; an id leaves it when the transcript
changes or the session is no longer idle on a pending wait, so each such stretch gives one line. A session
missing from a poll keeps its id there. Stuck sessions are checked on every poll; the baseline poll reports
nothing.

While <dir>/watcher.pause exists and is under 5 minutes old, the watcher does not poll. Each line of it is a
session id whose state the next poll takes as known, without news, so the pilot's own `claude stop` and
wake never wake the pilot. The watcher keeps running through the pause, so no task exit wakes it either.

Each news line is appended to <dir>/inbox.txt before the snapshot is saved, so a kill between the two
writes repeats news rather than losing it. After a poll, if inbox.txt has a line, the watcher
prints its first line and exits 0, so a leftover inbox ends a new watcher on its first poll.

Timers live in <dir>/timers.md, where a missing file counts as empty. One timer per line:
  - [<slug>] <schedule> <workspace>: <words>
with ` (last <YYYY-MM-DD HH:MM>)` appended on recurring lines. The schedule is `daily HH:MM`,
`weekdays HH:MM`, `<monday..sunday> HH:MM` or `once YYYY-MM-DD HH:MM`, all in local time, and the
workspace is a `name` in workspaces.json. Lines starting with `#` and blank lines are ignored. Any other
line that does not match, names an unknown workspace, is recurring without `(last ...)` or holds a time
that does not parse is unreadable. A timer's slot is its latest scheduled time at or before the poll.
A recurring timer is due when its slot is after its last and is not the slot saved as fired for its slug;
a once timer is due when its slot has come and is not the saved fired slot. Several missed slots
therefore give one firing. Timer news, with <now> the poll time as YYYY-MM-DD HH:MM, is:
  - `timer [<slug>] fired at <now>, since <last>` for a due recurring timer;
  - `timer [<slug>] fired at <now>` for a due once timer;
  - `timer [<slug>] skipped at <now>: its order is still open` instead, for a due recurring timer whose
    slug has an uncommented `- [<slug>] ` line in orders.md;
  - `timer line unreadable: <line>` once for each unreadable line.
The snapshot keeps `timers`, each slug's last fired or skipped slot, and `unreadable`, the lines already
reported. Timers are checked on every poll, the baseline poll included.

The items of Juan's day are the `## <n>. <name>` headings of orders.md, each holding the lines below it
up to the next heading. An open item is paused when a line under it starts with `# paused ` and it has no
uncommented `- [<slug>] ` order line; a paused item is never lost. Any other open item is in one of three
states:
  - moving: an uncommented `- [<slug>] ` order line under it has a managed session that has not ended,
    a limited one included, named `pilot-<slug>` or `pilot-<slug>-<n>`, or named by a `(session <id>)` on
    that line or the indented lines under it;
  - waiting on Juan: <dir>/outbox.json has an open question (a decision whose state is open, or one of
    the old states new, sent and later) whose `item` is the item's name;
  - waiting on a time: a `# waits until <YYYY-MM-DD HH:MM>: ` line under it names a time still to come.
An item in none of them on two polls in a row is news, once, as `item <n>. <name> is not moving, not
waiting on Juan and not waiting on a time`. A closed item, whose heading ends with ` (closed)`, that still
has an open question is news once, as `item <n>. <name> closed with a question still open`. When two
headings share a name and one of them is open, the open one is the item: the closed one is never reported.
The snapshot keeps `lost`, the polls in a row each item has been lost, and `closed_open`, by item name.
Items are checked on every poll; the baseline poll counts but reports nothing.

An unpushed item is an open item of <dir>/outbox.json, a question or a result, whose `pushed` is false.
While Remote Control is on, an unpushed item whose `at`, or whose last such news, is 10 minutes or more ago
is news, as `outbox item <ref> is still unpushed after 10 minutes`, so it comes again every 10 minutes. An
item with no readable `at` counts as that old. Remote Control is read from the pilot's own transcript, the
id in <dir>/pilot.session under the config_dirs of workspaces.json, by outbox.remote_control_on; with no
such transcript it is off. With Remote Control off, or nothing unpushed, there is no line. The snapshot
keeps `unpushed`, the last news time of each ref that is still unpushed. Unpushed items are checked on
every poll; the baseline poll reports nothing.

A finished line is an indented `- [x] <words>` line under a `## <n>. <name>` heading. It has its news saved
when outbox.json has a result of that item, open or closed, whose `at` is later than 10 minutes before the
poll that first saw the line finished; a result with no readable `at` does not count. A line with no such
result on two polls is news, once, as `item <n>. <name> has a finished line with no news saved: <words>`.
The snapshot keeps `finished`, by the words of each line seen: the time it was first seen while it waits for
its second poll, then null, which is settled and never news. Words stay there when their line or the whole
file is gone, or its item is renumbered or renamed, and leave only when the same words are a `- [ ] ` line
and no finished one. Finished lines are checked on every poll; with no saved snapshot, or one with no
`finished`, the poll settles every line already finished. An unreadable outbox.json leaves `finished` as it is.
"""
import argparse
import contextlib
import fcntl
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import outbox  # noqa: E402


PAUSE_LIMIT = 300
STUCK_AFTER = 15 * 60
UNPUSHED_AFTER = timedelta(minutes=10)
NEWS_BEFORE = timedelta(minutes=10)
ACCOUNT_LIMITS = ("five_hour", "seven_day")
RESUME_TRIES = 3
ENDED = {"done", "stopped", "blocked", "failed", "waiting", "idle"}
SESSION = re.compile(r"\(session ([0-9a-f-]{36})\)")
TAKEN = re.compile(r"^# taken over by Juan .*\(session ([0-9a-f-]{36})\)", re.M)
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ENTRY = re.compile(r"^\d+\. \*\*(ASK JUAN|heavy: started|answered: ASK JUAN)")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
TIMER = re.compile(
    r"^- \[([^\]\s]+)\] ((?:daily|weekdays|" + "|".join(DAYS) + r"|once \d{4}-\d{2}-\d{2}) \d{1,2}:\d{2})"
    r" ([^\s:]+): (.+?)(?: \(last (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2})\))?$"
)
MINUTE = "%Y-%m-%d %H:%M"
STARTS = (
    re.compile(r"Command running in background with ID: (\w+)"),
    re.compile(r"moved to the background \(ID: (\w+)\)"),
    re.compile(r"moved to the background as task (\w+)"),
    re.compile(r"Async agent launched successfully[^\n]*?agentId: (\w+)"),
    re.compile(r"Monitor started \(task (\w+)"),
)
TASK_ID = re.compile(r"<task-id>(\w+)</task-id>")
HEADING = re.compile(r"^## (\d+)\. (.+?)( \(closed\))?$")
ORDER = re.compile(r"^- \[([^\]\s]+)\] ")
WAITS = re.compile(r"^# waits until (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}): ")
CHECK = re.compile(r"^\s+- \[([ x])\] (.*\S)")
QUESTION = ("open", "new", "sent", "later")


def read(path, default=""):
    try:
        with open(path) as file:
            return file.read()
    except FileNotFoundError:
        return default


def save(folder, state, name="watcher-state.json"):
    """Write `state` to <folder>/<name> through a temporary file, so a reader never sees half of it."""
    with tempfile.NamedTemporaryFile("w", dir=folder, suffix=".tmp", delete=False) as file:
        json.dump(state, file, indent=2)
    os.replace(file.name, os.path.join(folder, name))


def read_sessions(config_dir):
    """The sessions `claude agents --json --all` lists for one config folder, or None when the read fails."""
    try:
        result = subprocess.run(
            ["claude", "agents", "--json", "--all"],
            env={**os.environ, "CLAUDE_CONFIG_DIR": config_dir},
            capture_output=True, text=True, timeout=60,
        )
        sessions = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if not isinstance(sessions, list):
        return None
    return [s for s in sessions if isinstance(s, dict) and s.get("sessionId")]


def listed_sessions(config_dir):
    """The sessions of read_sessions, or [] when the read fails."""
    return read_sessions(config_dir) or []


def transcripts(config_dir, session_id):
    """The paths of the session's transcript under one config folder."""
    return glob.glob(os.path.join(os.path.expanduser(config_dir), "projects", "*", session_id + ".jsonl"))


def unchanged(config_dir, session_id):
    """The seconds since the session's transcript last changed, or 0 when it cannot be read."""
    try:
        return time.time() - max(os.path.getmtime(path) for path in transcripts(config_dir, session_id))
    except (OSError, ValueError):
        return 0


def pending(config_dir, session_id):
    """True when the session's transcript has a background task it started and no task-notification ended."""
    started, ended = set(), set()
    try:
        for path in transcripts(config_dir, session_id):
            with open(path) as file:
                text = file.read()
            for pattern in STARTS:
                started.update(pattern.findall(text))
            ended.update(TASK_ID.findall(text))
    except (OSError, ValueError):
        return False
    return bool(started - ended)


def last_line(config_dir, session_id, *types):
    """The last line of one of `types` in the session's transcript, subagents' lines aside, or None."""
    try:
        path = max(transcripts(config_dir, session_id), key=os.path.getmtime)
        with open(path) as file:
            lines = file.readlines()
    except (OSError, ValueError):
        return None
    for text in reversed(lines):
        try:
            line = json.loads(text)
        except ValueError:
            continue
        if isinstance(line, dict) and line.get("type") in types and not line.get("isSidechain"):
            return line
    return None


def in_turn(config_dir, session):
    """True when the listed session is busy with a turn, and not only with a background task after a cut one."""
    if session.get("status") != "busy":
        return False
    line = last_line(config_dir, session["sessionId"], "user", "assistant") or {}
    return line.get("isApiErrorMessage") is not True


def cut(config_dir, session_id):
    """The (rateLimitType, resetsAt) of the usage limit that cut the session, or None when none did.

    The session is cut when the last assistant line of its transcript is a limit error. resetsAt is None when
    it is not a positive number."""
    line = last_line(config_dir, session_id, "assistant") or {}
    limits = line.get("quotaLimits")
    if line.get("isApiErrorMessage") is not True or line.get("error") != "rate_limit":
        return None
    if not limits or not isinstance(limits, dict):
        return None
    resets_at = limits.get("resetsAt")
    readable = type(resets_at) in (int, float) and resets_at > 0
    return limits.get("rateLimitType"), resets_at if readable else None


def account_reset(config_dir, session_id):
    """The resetsAt of the account-wide limit that cut the session, or None."""
    kind, resets_at = cut(config_dir, session_id) or (None, None)
    return resets_at if kind in ACCOUNT_LIMITS else None


def load_keeper(folder):
    """The keeper's record in keeper.json, empty when the file is missing or unreadable."""
    empty = {"resumes": {}, "copies": [], "not_busy": 0, "no_watcher": 0, "wake": None, "pilot": None}
    return {**empty, **(load_saved(os.path.join(folder, "keeper.json")) or {})}


def gave_up(keeper, session_id, resets_at):
    """True when the keeper failed to resume the session 3 times after this same resetsAt."""
    resume = keeper["resumes"].get(session_id, {})
    return resume.get("resets_at") == resets_at and resume.get("failures", 0) >= RESUME_TRIES


def is_copy(keeper, session_id):
    """True for a copy of a worker that a failed resume started."""
    return session_id.startswith(tuple(keeper["copies"]))


def order_lines(lines):
    """Each uncommented `- [<slug>] ` line in `lines` as (slug, session ids on it and its indented lines)."""
    slug, ids = None, set()
    for line in lines:
        if not line[:1].isspace():
            if slug:
                yield slug, ids
            order = ORDER.match(line)
            slug, ids = order[1] if order else None, set()
        ids.update(SESSION.findall(line))
    if slug:
        yield slug, ids


def works_on(slug, ids, session_id, name):
    """True when a session belongs to the order line `slug` that names the session ids `ids`."""
    return session_id in ids or bool(re.fullmatch(rf"pilot-{re.escape(slug)}(-\d+)?", name or ""))


def limited_workers(text, listed, keeper):
    """The workers an account-wide limit cut and the keeper may resume, each with its config_dir and resetsAt.

    `text` is orders.md, `listed` the (config_dir, session) pairs of every workspace and `keeper` its record."""
    taken = set(TAKEN.findall(text))
    orders = list(order_lines(text.splitlines()))
    # `pilot-login-2` is the second worker of `login`, unless there is an order `login-2`.
    first_workers = {f"pilot-{slug}": slug for slug, _ in orders}
    found = {}
    for slug, ids in orders:
        workers = [
            (config_dir, s) for config_dir, s in listed
            if works_on(slug, ids, s["sessionId"], s.get("name")) and not is_copy(keeper, s["sessionId"])
            and (s["sessionId"] in ids or first_workers.get(s.get("name"), slug) == slug)
        ]
        if not workers:
            continue
        config_dir, s = max(workers, key=lambda worker: worker[1].get("startedAt") or 0)
        session_id = s["sessionId"]
        if session_id in taken or s.get("kind") != "background" or in_turn(config_dir, s):
            continue
        resets_at = account_reset(config_dir, session_id)
        if resets_at and not gave_up(keeper, session_id, resets_at):
            found[session_id] = {**s, "config_dir": config_dir, "resetsAt": resets_at}
    return list(found.values())


def entries(workspaces, managed):
    """Every tracked `<file>:<line>` in the decisions files whose first line names a managed session."""
    found = []
    for workspace in workspaces:
        pattern = os.path.join(os.path.expanduser(workspace["path"]), ".ease-context", "handoffs", "*-decisions.md")
        for path in sorted(glob.glob(pattern)):
            lines = read(path).splitlines()
            if lines and set(UUID.findall(lines[0])) & managed:
                found += [f"{path}:{line}" for line in lines[1:] if ENTRY.match(line)]
    return found


def order_ids(text):
    """The session ids on uncommented top-level `- ` lines of orders.md and on the indented lines under them."""
    ids, top = set(), ""
    for line in text.splitlines():
        if not line[:1].isspace():
            top = line
        if top.startswith("- "):
            ids.update(SESSION.findall(line))
    return ids


def poll(folder, saved, accept):
    """The news since `saved`, and the new snapshot. `saved` is None when there is no baseline."""
    workspaces = json.loads(read(os.path.join(folder, "workspaces.json")))["workspaces"]
    text = read(os.path.join(folder, "orders.md"))
    orders = order_ids(text)
    taken = set(TAKEN.findall(text))
    keeper = load_keeper(folder)

    def is_managed(session_id, name):
        if session_id in taken or is_copy(keeper, session_id):
            return False
        return (name or "").startswith("pilot-") or session_id in orders

    known = (saved or {}).get("sessions", {})
    config_dirs = [os.path.expanduser(workspace["config_dir"]) for workspace in workspaces]
    listed = [(config_dir, s) for config_dir in config_dirs for s in listed_sessions(config_dir)]
    limited = {s["sessionId"] for s in limited_workers(text, listed, keeper)}
    now, stuck, failed = {}, set(), set()
    for config_dir, s in listed:
        session_id = s["sessionId"]
        if not is_managed(session_id, s.get("name")):
            continue
        status = s.get("status")
        if status == "busy" and cut(config_dir, session_id) and not in_turn(config_dir, s):
            status = "idle"
        state = s.get("state") or status
        if session_id in limited:
            state = "limited"
        elif status == "busy":
            if state in ENDED and account_reset(config_dir, session_id):
                state = "working"
        elif session_id in keeper["resumes"] and gave_up(keeper, session_id, account_reset(config_dir, session_id)):
            failed.add(session_id)
            state = state if state in ENDED else "idle"
        elif status == "idle" and state not in ENDED:
            state = "working" if pending(config_dir, session_id) else "idle"
            if state == "working" and unchanged(config_dir, session_id) >= STUCK_AFTER:
                stuck.add(session_id)
        now[session_id] = {"name": s.get("name") or "", "state": state}
    sessions = {i: s for i, s in {**known, **now}.items() if is_managed(i, s["name"])}
    lines = entries(workspaces, set(sessions) | orders)
    snapshot = {"sessions": sessions, "entries": lines, "stuck": []}
    if saved is None:
        return [], snapshot

    reported = set(saved.get("stuck", []))
    snapshot["stuck"] = sorted(stuck | {i for i in reported if i in sessions and i not in now})
    news = []
    for session_id, s in now.items():
        was = known.get(session_id, {}).get("state")
        if s["state"] in ENDED and was not in ENDED and session_id not in accept:
            why = f": its resume after the limit failed {RESUME_TRIES} times" if session_id in failed else ""
            news.append(f"session {s['name']} ({session_id}) is {s['state']}{why}")
    news += [
        f"session {now[i]['name']} ({i}) is stuck: idle on a pending wait for 15 minutes"
        for i in sorted(stuck - reported)
    ]
    seen = set(saved.get("entries", []))
    news += [f"new entry {line}" for line in lines if line not in seen]
    return news, snapshot


def slot(schedule, now):
    """The latest time at or before `now` that `schedule` names, as a naive local datetime, or None.

    Raises ValueError when a time in `schedule` does not parse."""
    kind, clock = schedule.split(" ", 1)
    if kind == "once":
        at = datetime.strptime(clock, MINUTE)
        return at if at <= now else None
    clock = datetime.strptime(clock, "%H:%M").time()
    for back in range(8):
        day = now.date() - timedelta(days=back)
        at = datetime.combine(day, clock)
        weekday = day.weekday()
        if at <= now and (kind == "daily" or kind == DAYS[weekday] or (kind == "weekdays" and weekday < 5)):
            return at
    return None


def parse(line, names, now):
    """One timers.md line as (slug, last, slot), with `last` None on a once timer, or None when unreadable."""
    match = TIMER.match(line.rstrip())
    if not match or match[3] not in names:
        return None
    slug, schedule, _, _, last = match.groups()
    once = schedule.startswith("once ")
    if not once and last is None:
        return None
    try:
        return slug, None if once else datetime.strptime(last, MINUTE), slot(schedule, now)
    except ValueError:
        return None


def timers(folder, saved, now):
    """The timer news at `now`, and the new `timers` and `unreadable` state. `saved` is None for no baseline."""
    names = {w.get("name") for w in json.loads(read(os.path.join(folder, "workspaces.json")))["workspaces"]}
    orders = read(os.path.join(folder, "orders.md"))
    fired = dict((saved or {}).get("timers", {}))
    unreadable = list((saved or {}).get("unreadable", []))
    stamp = now.strftime(MINUTE)
    news = []
    for line in read(os.path.join(folder, "timers.md")).splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        timer = parse(line, names, now)
        if timer is None:
            if line not in unreadable:
                news.append(f"timer line unreadable: {line}")
                unreadable.append(line)
            continue
        slug, last, at = timer
        recurring = last is not None
        if at is None or (recurring and at <= last) or fired.get(slug) == at.strftime(MINUTE):
            continue
        if recurring and re.search(rf"^- \[{re.escape(slug)}\] ", orders, re.M):
            news.append(f"timer [{slug}] skipped at {stamp}: its order is still open")
        elif recurring:
            news.append(f"timer [{slug}] fired at {stamp}, since {last.strftime(MINUTE)}")
        else:
            news.append(f"timer [{slug}] fired at {stamp}")
        fired[slug] = at.strftime(MINUTE)
    return news, {"timers": fired, "unreadable": unreadable}


def day(text):
    """The `## <n>. <name>` items of orders.md as (number, name, closed, lines under the heading, paused).

    An item is paused when it is open, has a `# paused ` line and has no uncommented order line."""
    found = []
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            found.append((int(heading[1]), heading[2], bool(heading[3]), []))
        elif found:
            found[-1][3].append(line)
    return [
        (
            number, name, closed, lines,
            not closed
            and any(line.startswith("# paused ") for line in lines)
            and not any(ORDER.match(line) for line in lines),
        )
        for number, name, closed, lines in found
    ]


def moving(lines, sessions):
    """True when an uncommented order line in `lines` has a managed session that has not ended."""
    return any(
        works_on(slug, ids, session_id, s["name"]) and s["state"] not in ENDED
        for slug, ids in order_lines(lines)
        for session_id, s in sessions.items()
    )


def waiting(lines, now):
    """True when a `# waits until <time>: ` line in `lines` names a time still to come."""
    for line in lines:
        match = WAITS.match(line)
        if match:
            try:
                if datetime.strptime(match[1], MINUTE) > now:
                    return True
            except ValueError:
                continue
    return False


def items(folder, saved, sessions, now):
    """The item news at `now`, and the new `lost` and `closed_open` state. `saved` is None for no baseline."""
    try:
        questions = {
            item.get("item")
            for item in json.loads(read(os.path.join(folder, "outbox.json"), "{}")).get("items", [])
            if item.get("kind") == "decision" and item.get("state") in QUESTION
        }
    except (ValueError, AttributeError):
        questions = set()
    lost_before = (saved or {}).get("lost", {})
    closed_before = set((saved or {}).get("closed_open", []))
    lost, closed_open, news = {}, [], []
    found = day(read(os.path.join(folder, "orders.md")))
    still_open = {name for _, name, closed, _, _ in found if not closed}
    for number, name, closed, lines, on_hold in found:
        if closed:
            if name in questions and name not in still_open:
                closed_open.append(name)
                if saved is not None and name not in closed_before:
                    news.append(f"item {number}. {name} closed with a question still open")
        elif not on_hold and name not in questions and not waiting(lines, now) and not moving(lines, sessions):
            lost[name] = lost_before.get(name, 0) + 1
            if saved is not None and lost[name] == 2:
                news.append(f"item {number}. {name} is not moving, not waiting on Juan and not waiting on a time")
    return news, {"lost": lost, "closed_open": closed_open}


def unpushed(folder, saved, now):
    """The unpushed-item news at `now`, an aware datetime, and the new `unpushed` state.

    `saved` is None for no baseline."""
    try:
        waiting_items = [
            item for item in outbox.load(folder)["items"] if item["state"] == "open" and not item.get("pushed")
        ]
        workspaces = json.loads(read(os.path.join(folder, "workspaces.json")))["workspaces"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return [], {"unpushed": {}}
    before = (saved or {}).get("unpushed", {})
    told = {item["ref"]: before[item["ref"]] for item in waiting_items if item["ref"] in before}
    if saved is None or not waiting_items:
        return [], {"unpushed": told}
    pilot = read(os.path.join(folder, "pilot.session")).strip()
    paths = [path for w in workspaces for path in transcripts(w["config_dir"], pilot)] if pilot else []
    if not outbox.remote_control_on(paths[0] if paths else None):
        return [], {"unpushed": told}
    news = []
    for item in waiting_items:
        ref = item["ref"]
        try:
            since = datetime.fromisoformat(told.get(ref) or item.get("at"))
            due = now - since >= UNPUSHED_AFTER
        except (TypeError, ValueError):
            due = True
        if due:
            news.append(f"outbox item {ref} is still unpushed after 10 minutes")
            told[ref] = now.isoformat(timespec="seconds")
    return news, {"unpushed": told}


def later(at, limit):
    """True when the ISO time `at` is later than `limit`, and False when it cannot be read."""
    try:
        return datetime.fromisoformat(at) > limit
    except (TypeError, ValueError):
        return False


def finished(folder, saved, now):
    """The news of finished lines at `now`, an aware datetime, and the new `finished` state.

    `saved` is None for no baseline."""
    done, undone = {}, set()
    for number, name, _, lines, _ in day(read(os.path.join(folder, "orders.md"))):
        for line in lines:
            match = CHECK.match(line)
            if match and match[1] == "x":
                done.setdefault(match[2], (number, name))
            elif match:
                undone.add(match[2])
    before = (saved or {}).get("finished")
    if before is None:
        return [], {"finished": dict.fromkeys(done)}
    try:
        results = [(i.get("item"), i.get("at")) for i in outbox.load(folder)["items"] if i.get("kind") == "result"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return [], {"finished": before}
    seen = {words: first for words, first in before.items() if words in done or words not in undone}
    news = []
    for words, (number, name) in done.items():
        first = seen.get(words)
        if words in seen and first is None:
            continue
        limit = (datetime.fromisoformat(first) if first else now) - NEWS_BEFORE
        if any(item == name and later(at, limit) for item, at in results):
            seen[words] = None
        elif first:
            news.append(f"item {number}. {name} has a finished line with no news saved: {words}")
            seen[words] = None
        else:
            seen[words] = now.isoformat(timespec="seconds")
    return news, {"finished": seen}


def load_saved(path):
    """The saved snapshot, or None when it is missing or unreadable."""
    try:
        saved = json.loads(read(path, "null"))
    except ValueError:
        return None
    return saved if isinstance(saved, dict) else None


def paused(folder):
    """The session ids in a fresh watcher.pause, or None when there is no fresh pause."""
    path = os.path.join(folder, "watcher.pause")
    try:
        if time.time() - os.path.getmtime(path) > PAUSE_LIMIT:
            return None
    except OSError:
        return None
    return set(read(path).split())


@contextlib.contextmanager
def locked(folder):
    """Hold <folder>/watcher.lock, waiting for whoever holds it."""
    with open(os.path.join(folder, "watcher.lock"), "w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def poll_once(folder, accept, now=None):
    """Poll once under the lock: append the news to inbox.txt, then save the snapshot.

    `accept` holds the session ids whose state is taken as known, and `now` is epoch seconds, by default the
    time the lock is taken. Returns the `accept` to carry into the next poll."""
    with locked(folder):
        now = time.time() if now is None else now
        local_now = datetime.fromtimestamp(now)
        utc_now = datetime.fromtimestamp(now, timezone.utc)
        saved = load_saved(os.path.join(folder, "watcher-state.json"))
        news, snapshot = poll(folder, saved, accept)
        for more, state in (
            timers(folder, saved, local_now),
            items(folder, saved, snapshot["sessions"], local_now),
            unpushed(folder, saved, utc_now),
            finished(folder, saved, utc_now),
        ):
            news += more
            snapshot.update(state)
        held = paused(folder)
        if held is not None:
            news = [line for line in news if not any(f"({i})" in line for i in held)]
        if news:
            with open(os.path.join(folder, "inbox.txt"), "a") as file:
                file.writelines(line + "\n" for line in news)
        save(folder, snapshot)
    return set() if held is None else accept | held


def is_pilot(folder, session_id):
    """True when pilot.session holds `session_id`."""
    return bool(session_id) and read(os.path.join(folder, "pilot.session")).strip() == session_id


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", required=True)
    parser.add_argument("--interval", type=float, default=60)
    options = parser.parse_args()
    folder = options.dir
    me = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not is_pilot(folder, me):
        return 0
    with open(os.path.join(folder, "watcher.pid"), "w") as file:
        file.write(f"{os.getpid()}\n")

    accept = set()
    while is_pilot(folder, me):
        held = paused(folder)
        if held is not None:
            accept |= held
            time.sleep(min(options.interval, 1))
            continue
        accept = poll_once(folder, accept)
        waiting = [line for line in read(os.path.join(folder, "inbox.txt")).splitlines() if line.strip()]
        if waiting:
            print(waiting[0])
            return 0
        deadline = time.time() + options.interval
        while time.time() < deadline:
            time.sleep(min(1, max(0, deadline - time.time())))
            accept |= paused(folder) or set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
