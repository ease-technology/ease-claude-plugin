#!/usr/bin/env python3
"""The pilot's keeper: a launchd user agent that runs every minute, outside every Claude session.

Usage: keeper.py --dir <pilot folder> [--label <label>] [--installed <installed_plugins.json>] on|off|run

on writes ~/Library/LaunchAgents/<label>.plist and loads it, replacing an agent that is already loaded.
When the load fails it deletes the plist, prints one line and exits 1. The plist holds no plugin version
or folder: its command reads installed_plugins.json on every run and runs the installed plugin's keeper.py,
so a plugin update needs no plist edit.

off unloads the agent and deletes the plist. It exits 1 with one line when the agent is still loaded.

run is one keeper run, which launchd starts. It does nothing when <dir>/pilot.session is missing or empty, or
while <dir>/watcher.pause is fresh, and it checks both again before every command that changes a session. It
has a worker part and a pilot part, and an error in one does not stop the other. An error is printed with its
time and traceback and exits 1; launchd sends all output to <dir>/keeper.log.

The worker part resumes each limited worker, as watcher.py defines it, once the resetsAt of its cut has
passed. It stops the worker first when it is listed with a pid, because resuming a running session starts a
copy. The resume worked when claude prints `woke session <id>`; the worker is then left alone for 5 minutes,
and being on the same cut after that is a failure. Any other output, an error or a timeout is a failure too,
and a copy it started is recorded and stopped, again on every later run that still lists it as a background
session with a pid. A failure is tried again, on a later run when the command itself failed, until the third
one for the same resetsAt; the watcher's poll then reports the worker. The record is <dir>/keeper.json, whose
shape is in watcher.py.

The pilot part finds the pilot's session in the workspace named `ease`. From the second run in a row on with
the pilot not busy and no watcher running, it does the watcher's poll, so a timer still lands in inbox.txt.
A watcher runs only when the process of <dir>/watcher.pid is a watcher.py of this folder. When the sessions
cannot be read, the part only sets its counts back to 0. The pilot is busy while it is in a turn, as watcher.py
defines it, so a pilot cut by a limit is not busy even while its own watcher keeps it listed as busy.

News waits while inbox.txt or inbox.taken has a line. From the second run in a row on with the pilot not busy,
the part then wakes a pilot that is listed with a pid, and tries again every 5 minutes while news waits. After
an account-wide cut it waits for the resetsAt. A wake is a short haiku session that sends the pilot one message.
It was sent when claude exits 0 and its answer starts with SENT. A sent wake counts as completed at the next try,
also when the pilot gave no answer or an API error, such as a full context: only a wake that a usage limit cut
does not count. The completed wakes are counted until a new line arrives; one more copy of a waiting line is not
new, because the watcher repeats some lines.

In place of the wake, the part starts a fresh pilot, a background session named `pilot`, when the pilot is not
running, when the Fable-only limit cut it (the new one then runs on Opus and no reset is waited for), or when 3
completed wakes left the same lines waiting. A start is a try like a wake. When the pilot of that last case
answers its start or a later wake, or completes 3 with no answer, and the lines still wait, the keeper is quiet
until a new line arrives.

A start first stops the last pilot the keeper started, when it still runs, and gives up when that fails. No
other session is ever stopped, so an old window stays open. pilot.session gets the new session's id only while
it still holds the old one. In every other case, also when launchd ends the run, the new session is stopped.

Standard library only, and valid on Python 3.9.
"""
import argparse
import json
import os
import plistlib
import re
import shlex
import signal
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import watcher  # noqa: E402

LABEL = "technology.ease.pilot-keeper"
INSTALLED = "~/.claude-ease/plugins/installed_plugins.json"
INTERVAL = 60
TRIES = 5  # a bootstrap can fail right after an unload, so `on` tries again each second
UNLOAD_TRIES = 30  # seconds: launchd gives a run that ends 20 to clean up, and lists the agent until then
CLAUDE_TIMEOUT = 60
STOP_WAIT = 10  # a stop finishes after `claude stop` returns
WOKE_WAIT = 5 * 60
QUIET_RUNS = 2  # one run can fall in the short gap between two turns or two watchers
WAKE_WAIT = 5 * 60  # between two tries to wake or start a pilot
WAKES = 3  # completed wakes that leave the same lines waiting, before a fresh pilot
FIND_TRIES = 10  # looks for the new session in the session list, a second apart
START_WINDOW = CLAUDE_TIMEOUT + FIND_TRIES  # seconds in which the session of a start with no known id began
FABLE_LIMIT = "seven_day_overage_included"
WAKE = (
    "Send one message with the SendMessage tool. The recipient is exactly `{address}`; use no other recipient, "
    "also when the send fails. The message is exactly `ease pilot backstop tick: run the pilot's wake steps`. "
    "Then answer with only SENT when the tool sent it, or with `Not sent.` and the exact error when it did not."
)
START = "/ease:pilot keeper"
GO_ON = (
    "A usage limit cut this session, and that limit has now reset. Go on with your order from where you stopped: "
    "check what the interrupted step left behind, finish that step, and continue."
)
SHORT_ID = re.compile(r"(?<![\w/-])([0-9a-f]{8})(?:-[0-9a-f]{4}){0,3}(?:-[0-9a-f]{12})?(?![\w/-])")
FIND_KEEPER = (
    "import json, sys; "
    'print(next(e for e in json.load(open(sys.argv[1]))["plugins"]["ease@ease-technology"] if e["scope"] == "user")'
    '["installPath"] + "/pilot/keeper.py")'
)


def launchctl(*args):
    return subprocess.run(["launchctl", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True)


def domain():
    return f"gui/{os.getuid()}"


def loaded(label):
    return launchctl("print", f"{domain()}/{label}").returncode == 0


def until(check, tries):
    """Call `check` up to `tries` times, a second apart, until it is true. Returns whether it was."""
    for attempt in range(tries):
        if attempt:
            time.sleep(1)
        if check():
            return True
    return False


def plist_path(label):
    return os.path.expanduser(f"~/Library/LaunchAgents/{label}.plist")


def delete_plist(label):
    try:
        os.remove(plist_path(label))
    except FileNotFoundError:
        pass


def agent(folder, label, installed):
    """The plist's content."""
    find = shlex.join(["python3", "-I", "-c", FIND_KEEPER, installed])
    options = shlex.join(["--dir", folder, "--label", label, "--installed", installed, "run"])
    log = os.path.join(folder, "keeper.log")
    return {
        "Label": label,
        "ProgramArguments": ["/bin/sh", "-c", f'keeper=$({find}) && exec python3 "$keeper" {options}'],
        "StartInterval": INTERVAL,
        "EnvironmentVariables": {"PATH": os.environ["PATH"]},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "AbandonProcessGroup": True,  # a background session the keeper starts outlives the run
    }


def on(folder, label, installed):
    path = plist_path(label)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as file:
        plistlib.dump(agent(folder, label, installed), file)
    launchctl("bootout", f"{domain()}/{label}")
    until(lambda: not loaded(label), UNLOAD_TRIES)
    error = ""

    def bootstrap():
        nonlocal error
        result = launchctl("bootstrap", domain(), path)
        error = " ".join(result.stderr.split())
        return result.returncode == 0

    if until(bootstrap, TRIES) and loaded(label):
        return 0
    launchctl("bootout", f"{domain()}/{label}")
    delete_plist(label)
    print(f"keeper: {label} did not load: {error or 'launchctl does not list it'}", file=sys.stderr)
    return 1


def off(label):
    result = launchctl("bootout", f"{domain()}/{label}")
    delete_plist(label)
    if until(lambda: not loaded(label), UNLOAD_TRIES):
        return 0
    print(f"keeper: {label} is still loaded: {' '.join(result.stderr.split())}", file=sys.stderr)
    return 1


def pilot_session(folder):
    """The pilot's session id, or "" when there is no pilot."""
    try:
        with open(os.path.join(folder, "pilot.session")) as file:
            return file.read().strip()
    except FileNotFoundError:
        return ""


def log(text):
    print(f"{datetime.now().isoformat(timespec='seconds')} {text}", file=sys.stderr)


def may_act(folder):
    """True while there is a pilot and it has not paused the watcher."""
    return bool(pilot_session(folder)) and watcher.paused(folder) is None


def claude(cwd, config_dir, *args, stderr=subprocess.STDOUT):
    """Run one claude command. Returns whether it exited 0 in time, and what it printed.

    With `stderr` None, its errors go to the keeper's own log and are not in what is returned.

    The environment is only what the login needs, because other Claude variables make a resume start a copy."""
    env = {name: os.environ[name] for name in ("HOME", "PATH", "USER", "LOGNAME") if name in os.environ}
    env["CLAUDE_CONFIG_DIR"] = os.path.abspath(config_dir)
    try:
        result = subprocess.run(
            ["claude", *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=stderr, timeout=CLAUDE_TIMEOUT,
        )
    except subprocess.TimeoutExpired as error:
        log(f"claude {args[0]} timed out")
        return False, (error.output or b"").decode(errors="replace")
    except OSError as error:
        log(f"claude {args[0]} did not run: {error}")
        return False, ""
    return result.returncode == 0, result.stdout.decode(errors="replace")


def resume_worker(folder, worker, known, now, wait):
    """Resume one limited worker whose limit has reset. `known` holds the short ids of the listed sessions."""
    session_id, cwd, config_dir = worker["sessionId"], worker["cwd"], worker["config_dir"]
    short_id, name = worker.get("id") or session_id[:8], worker.get("name") or "worker"
    keeper = watcher.load_keeper(folder)
    record = keeper["resumes"].get(session_id)
    if not record or record["resets_at"] != worker["resetsAt"]:
        record = {"resets_at": worker["resetsAt"], "failures": 0, "woke_at": None}
    keeper["resumes"][session_id] = record

    woke_at = record["woke_at"]
    if (woke_at is not None and now - woke_at < WOKE_WAIT) or not may_act(folder):
        return
    if woke_at is not None:
        record.update(failures=record["failures"] + 1, woke_at=None)
        watcher.save(folder, keeper, "keeper.json")
        log(f"{name} ({session_id}) is still on the same cut after its resume")
        if watcher.gave_up(keeper, session_id, worker["resetsAt"]):
            return

    if worker.get("pid"):
        claude(cwd, config_dir, "stop", short_id)
        wait(STOP_WAIT)
    if not may_act(folder):
        return
    ok, output = claude(cwd, config_dir, "--bg", "--resume", session_id, GO_ON)
    own = {short_id, session_id[:8]}
    copies = []
    if ok and any(f"woke session {short}" in output for short in own):
        record["woke_at"] = now
    else:
        record["failures"] += 1
        copies = sorted(set(SHORT_ID.findall(output)) - own - known)
        keeper["copies"] += [copy for copy in copies if copy not in keeper["copies"]]
        log(f"{name} ({session_id}) was not resumed: {' '.join(output.split())}")
    watcher.save(folder, keeper, "keeper.json")
    for copy in copies:
        if may_act(folder):
            claude(cwd, config_dir, "stop", copy)


def load_workspaces(folder):
    return json.loads(watcher.read(os.path.join(folder, "workspaces.json")))["workspaces"]


def resume_workers(folder, now, wait):
    """The worker part of a run."""
    config_dirs = [os.path.expanduser(workspace["config_dir"]) for workspace in load_workspaces(folder)]
    listed = [(config_dir, s) for config_dir in config_dirs for s in watcher.listed_sessions(config_dir)]
    known = {short for _, s in listed for short in (s.get("id"), s["sessionId"][:8])}
    keeper = watcher.load_keeper(folder)
    for config_dir, s in listed:
        running = s.get("kind") == "background" and s.get("pid")
        if running and watcher.is_copy(keeper, s["sessionId"]) and may_act(folder):
            claude(s.get("cwd"), config_dir, "stop", s.get("id") or s["sessionId"][:8])
    orders = watcher.read(os.path.join(folder, "orders.md"))
    for worker in watcher.limited_workers(orders, listed, keeper):
        if worker["resetsAt"] <= now:
            resume_worker(folder, worker, known, now, wait)


def watcher_runs(folder):
    """True when the process of watcher.pid is alive and is a watcher of this folder.

    A pid left behind can belong to any other process by now, so its command is read too."""
    pid = watcher.read(os.path.join(folder, "watcher.pid")).strip()
    if not pid.isdigit():
        return False
    command = subprocess.run(
        ["ps", "-ww", "-p", pid, "-o", "command="], stdin=subprocess.DEVNULL, capture_output=True, text=True,
    ).stdout
    return "watcher.py" in command and bool(re.search(re.escape(folder) + r"/?(\s|$)", command))


def waiting_news(folder):
    """The non-blank lines of inbox.taken and inbox.txt, read under the lock because `take` moves lines."""
    with watcher.locked(folder):
        text = [watcher.read(os.path.join(folder, name)) for name in ("inbox.taken", "inbox.txt")]
    return [line for part in text for line in part.splitlines() if line.strip()]


def wake_record(record, pilot_id, lines):
    """The wake record that follows `record` when `lines` wait for the pilot, or None when none do."""
    if not lines:
        return None
    if not record or record["session"] != pilot_id:
        return {"session": pilot_id, "lines": lines, "tried_at": None, "sent": False, "completed": 0,
                "fresh": False, "quiet": False}
    new_line = set(lines) - set(record["lines"])
    # The last wake was not about the new line, so it does not count for these lines either.
    reset = {"sent": False, "completed": 0, "fresh": False, "quiet": False} if new_line else {}
    return {**record, "lines": lines, **reset}


def answer(config_dir, session_id, since):
    """What the session said after `since`: "answered", "cut" by a usage limit, or "none", also for another error."""
    line = watcher.last_line(config_dir, session_id, "assistant") or {}
    at = str(line.get("timestamp")).replace("Z", "+00:00")  # Python 3.9 does not read the Z
    if not watcher.later(at, datetime.fromtimestamp(since, timezone.utc)):
        return "none"
    if not line.get("isApiErrorMessage"):
        return "answered"
    return "cut" if line.get("error") == "rate_limit" else "none"


def running(sessions, session_id):
    """The listed session with that full id when it runs, or None."""
    return next((s for s in sessions if s["sessionId"] == session_id and s.get("pid")), None)


def listed_id(session):
    """The session's 8-character id, which `claude stop` takes."""
    return session.get("id") or session["sessionId"][:8]


def started_session(sessions, start):
    """The session of `start`, the keeper's last start of a pilot as keeper.json holds it, or None.

    A start whose output gave no id, or that was killed, is found by its name and the time it began."""
    for s in sessions if start else []:
        if s.get("kind") != "background":
            continue
        if start["id"]:
            if listed_id(s) == start["id"]:
                return s
        elif s.get("name") == "pilot" and 0 <= (s.get("startedAt") or 0) / 1000 - start["at"] <= START_WINDOW:
            return s
    return None


def stop_last_pilot(workspace, keeper, sessions, wait):
    """Stop the last pilot the keeper started, when it still runs. Returns the sessions listed after that, or
    None when it may still run."""
    config_dir = os.path.expanduser(workspace["config_dir"])
    last = started_session(sessions, keeper["pilot"])
    if not last or not last.get("pid"):
        return sessions
    claude(os.path.expanduser(workspace["path"]), config_dir, "stop", listed_id(last))
    wait(STOP_WAIT)
    sessions = watcher.read_sessions(config_dir)
    if sessions is None or (started_session(sessions, keeper["pilot"]) or {}).get("pid"):
        log(f"no pilot was started: the last one ({listed_id(last)}) did not stop")
        return None
    return sessions


def hand_over(folder, new_id):
    """Make `new_id` the pilot. turn.json comes first, so its first turn is never read as typed by Juan."""
    watcher.save(folder, {"typed": False, "prompt_id": None, "displayed": "", "keeper": new_id}, "turn.json")
    path = os.path.join(folder, "pilot.session")
    with open(path + ".tmp", "w") as file:
        file.write(new_id + "\n")
    os.replace(path + ".tmp", path)


def start_pilot(folder, workspace, keeper, pilot_id, sessions, model, wait):
    """Start a background pilot in place of `pilot_id`. Returns its full id, or None when it did not take over.

    `keeper` is the loaded record, `sessions` the listed ones and `model` the extra model options."""
    path, config_dir = os.path.expanduser(workspace["path"]), os.path.expanduser(workspace["config_dir"])
    sessions = stop_last_pilot(workspace, keeper, sessions, wait)
    if sessions is None or not may_act(folder) or pilot_session(folder) != pilot_id:
        return None
    known = {listed_id(s) for s in sessions}
    # Saved before the command, so a later run also finds the session of a run killed during it.
    start = keeper["pilot"] = {"id": None, "at": time.time()}
    watcher.save(folder, keeper, "keeper.json")

    def find():
        session = started_session(watcher.listed_sessions(config_dir), start)
        if session and not start["id"]:
            start["id"] = listed_id(session)
            watcher.save(folder, keeper, "keeper.json")
        return session

    session, output = None, ""
    try:
        _, output = claude(path, config_dir, "--bg", "-n", "pilot", "--permission-mode", "auto", *model, START)
        start["id"] = next((short for short in SHORT_ID.findall(output) if short not in known), None)
        watcher.save(folder, keeper, "keeper.json")
        for attempt in range(FIND_TRIES):
            if attempt:
                wait(1)
            session = find()
            if session:
                break
        if session and pilot_session(folder) == pilot_id:
            hand_over(folder, session["sessionId"])
            return session["sessionId"]
        return None
    finally:  # also on the SystemExit of terminate, when `/ease:pilot stop` unloads the agent during a start
        if not session or pilot_session(folder) != session["sessionId"]:
            log(f"the new pilot ({start['id']}) did not take over: {' '.join(output.split())}")
            if start["id"] or find():
                claude(path, config_dir, "stop", start["id"])


def wake_pilot(workspace, pilot):
    """Send the running pilot one message through a short haiku session. Returns whether it was sent."""
    ok, output = claude(
        os.path.expanduser(workspace["path"]), os.path.expanduser(workspace["config_dir"]),
        "-p", WAKE.format(address=f"uds:/tmp/cc-socks/{pilot['pid']}.sock"),
        "--model", "haiku", "--no-session-persistence", "--allowedTools", "SendMessage,ListAgents", stderr=None,
    )
    sent = ok and output.strip().startswith("SENT")
    if not sent:
        log(f"the pilot ({pilot['sessionId']}) was not woken: {' '.join(output.split())}")
    return sent


def deliver_news(folder, workspace, pilot_id, sessions, now, wait):
    """Wake the pilot, or start a fresh one, when news waits and a try is due."""
    config_dir = os.path.expanduser(workspace["config_dir"])
    pilot = running(sessions, pilot_id)
    keeper = watcher.load_keeper(folder)
    before = keeper["wake"]
    record = keeper["wake"] = wake_record(before, pilot_id, waiting_news(folder))
    if record != before:
        watcher.save(folder, keeper, "keeper.json")
    if not record or record["quiet"] or keeper["not_busy"] < QUIET_RUNS:
        return
    if record["tried_at"] is not None and now - record["tried_at"] < WAKE_WAIT:
        return
    if (watcher.account_reset(config_dir, pilot_id) or 0) > now:
        return
    if not may_act(folder) or pilot_session(folder) != pilot_id:
        return
    said = answer(config_dir, pilot_id, record["tried_at"]) if record["sent"] else "cut"
    if said != "cut":
        record["completed"] += 1
    if record["fresh"] and (said == "answered" or record["completed"] >= WAKES):
        record.update(sent=False, quiet=True)
        watcher.save(folder, keeper, "keeper.json")
        log("a fresh pilot left the same news waiting; the keeper is quiet until a new line arrives")
        return
    # Saved before the try too, so a run killed during it still counts as one.
    record.update(tried_at=now, sent=False)
    watcher.save(folder, keeper, "keeper.json")
    fable_cut = (watcher.cut(config_dir, pilot_id) or (None,))[0] == FABLE_LIMIT
    stuck = record["completed"] >= WAKES
    if pilot and not fable_cut and not stuck:
        record["sent"] = wake_pilot(workspace, pilot)
    else:
        model = ["--model", "opus"] if fable_cut else []
        new_id = start_pilot(folder, workspace, keeper, pilot_id, sessions, model, wait)
        if new_id:
            record.update(session=new_id, sent=True)
            if stuck:
                record.update(completed=0, fresh=True)
    watcher.save(folder, keeper, "keeper.json")


def tend_pilot(folder, now, wait):
    """The pilot part of a run."""
    ease = next(workspace for workspace in load_workspaces(folder) if workspace["name"] == "ease")
    config_dir = os.path.expanduser(ease["config_dir"])
    sessions = watcher.read_sessions(config_dir)
    if not may_act(folder):
        return
    pilot_id = pilot_session(folder)
    pilot = running(sessions or [], pilot_id)
    busy = pilot and watcher.in_turn(config_dir, pilot)
    keeper = watcher.load_keeper(folder)
    before = keeper["not_busy"], keeper["no_watcher"]
    not_busy = 0 if sessions is None or busy else before[0] + 1
    no_watcher = 0 if not not_busy or watcher_runs(folder) else before[1] + 1
    if (not_busy, no_watcher) != before:
        keeper.update(not_busy=not_busy, no_watcher=no_watcher)
        watcher.save(folder, keeper, "keeper.json")
    if no_watcher >= QUIET_RUNS:
        watcher.poll_once(folder, set(), now)
    if sessions is not None:
        deliver_news(folder, ease, pilot_id, sessions, now, wait)


def run(folder, now=None, wait=time.sleep):
    """One keeper run at `now`, in epoch seconds, by default the time each part starts. Returns the exit code."""
    if not may_act(folder):
        return 0
    code = 0
    for part in (resume_workers, tend_pilot):
        try:
            part(folder, time.time() if now is None else now, wait)
        except Exception:
            log(f"keeper run failed\n{traceback.format_exc()}")
            code = 1
    return code


def terminate(signum, frame):
    """Leave through SystemExit, so subprocess.run kills a claude command in flight."""
    sys.exit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", required=True)
    parser.add_argument("--label", default=LABEL)
    parser.add_argument("--installed", default=INSTALLED)
    parser.add_argument("command", choices=["on", "off", "run"])
    options = parser.parse_args()
    folder = os.path.abspath(os.path.expanduser(options.dir))
    installed = os.path.abspath(os.path.expanduser(options.installed))

    if options.command == "on":
        return on(folder, options.label, installed)
    if options.command == "off":
        return off(options.label)
    signal.signal(signal.SIGTERM, terminate)
    try:
        return run(folder)
    except Exception:
        log(f"keeper run failed\n{traceback.format_exc()}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
