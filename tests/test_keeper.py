import importlib.util
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

KEEPER = Path(__file__).resolve().parent.parent / "pilot" / "keeper.py"
LABEL = "technology.ease.pilot-keeper"
TARGET = f"gui/{os.getuid()}/{LABEL}"
# Keeps the loaded agents in loaded.json. The file `stuck` makes bootout fail, and `failures` holds how many
# more bootstraps fail.
FAKE_LAUNCHCTL = """#!{python}
import json, pathlib, plistlib, sys

folder = pathlib.Path(__file__).parent
store = folder / "loaded.json"
loaded = json.loads(store.read_text()) if store.exists() else []
command, target, *rest = sys.argv[1:]
if command == "bootout":
    if target not in loaded:
        sys.exit("Boot-out failed: 3: No such process")
    if (folder / "stuck").exists():
        sys.exit("Boot-out failed: 36: Operation now in progress")
    loaded.remove(target)
elif command == "bootstrap":
    failures = int((folder / "failures").read_text()) if (folder / "failures").exists() else 0
    (folder / "failures").write_text(str(max(failures - 1, 0)))
    target += "/" + plistlib.loads(pathlib.Path(rest[0]).read_bytes())["Label"]
    if failures or target in loaded:
        sys.exit("Bootstrap failed: 5: Input/output error\\nTry re-running the command as root")
    loaded.append(target)
elif command == "print":
    sys.exit(0 if target in loaded else 113)
store.write_text(json.dumps(loaded))
"""

# Logs each call to calls.jsonl next to it. What it prints is the next text of its kind in answers.json, where
# the last text of a kind repeats and a text starting with `exit ` or `hang ` also fails or never ends. The
# kinds are agents, stop, resume (--bg --resume), start (--bg -n) and prompt (-p). It lists the sessions of
# $CLAUDE_CONFIG_DIR/agents.json, where a stop marks its session stopped with no pid and a wake marks it busy with
# one and writes the message to its transcript.
# A start lists a new busy session a0000001, a0000002 and so on, unless its text starts with `exit ` or `unlisted `.
# While the file `stuck` is there, a stop changes nothing.
FAKE_CLAUDE = """#!{python}
import json, os, pathlib, sys, time

args = sys.argv[1:]
folder = pathlib.Path(__file__).parent
kind = {{"--resume": "resume", "-n": "start"}}[args[1]] if args[0] == "--bg" else args[0].replace("-p", "prompt")
if kind != "agents":
    with open(folder / "calls.jsonl", "a") as file:
        file.write(json.dumps({{"args": args, "cwd": os.getcwd(), "env": dict(os.environ)}}) + "\\n")
listing = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) / "agents.json"
sessions = json.loads(listing.read_text())
defaults = {{"agents": json.dumps(sessions), "prompt": "SENT",
            "resume": "woke session " + args[-2][:8] if len(args) > 1 else ""}}
new_id = f"a{{sum(s['id'].startswith('a000') for s in sessions) + 1:07d}}"
defaults["start"] = f"backgrounded: {{new_id}} (pilot)\\n  claude attach {{new_id}}"
answers = json.loads((folder / "answers.json").read_text())
texts = answers.get(kind) or [defaults.get(kind, "")]
if len(texts) > 1:
    answers[kind] = texts[1:]
    (folder / "answers.json").write_text(json.dumps(answers))
text = texts[0]
if kind == "prompt":
    print("Warning: sign in again soon", file=sys.stderr)
print(text, flush=True)
for session in sessions:
    if kind == "stop" and session["id"] == args[1] and not (folder / "stuck").exists():
        session.update(state="stopped", status=None, pid=None)
    if kind == "resume" and "woke session " + session["id"] in text:
        session.update(state="working", status="busy", pid=5151)
        for path in listing.parent.glob(f"projects/*/{{session['sessionId']}}.jsonl"):
            with open(path, "a") as file:
                file.write(json.dumps({{"type": "user", "message": {{"content": args[-1]}}}}) + "\\n")
if kind == "start" and not text.startswith(("exit ", "unlisted ")):
    sessions.append({{"id": new_id, "sessionId": new_id + "-0000-0000-0000-000000000000", "name": args[2],
                     "kind": "background", "cwd": os.getcwd(), "startedAt": int(time.time() * 1000),
                     "state": "working", "status": "busy", "pid": 6161}})
if kind in ("stop", "resume", "start"):
    listing.write_text(json.dumps(sessions))
if text.startswith("hang "):
    time.sleep(30)
sys.exit(1 if text.startswith("exit ") else 0)
"""


class Setup:
    """A temporary HOME with a pilot folder, an installed plugin and a fake `launchctl` first on PATH."""

    def __init__(self, root):
        self.root = root
        self.home = root / "home"
        self.dir = self.home / "pilot folder"
        self.dir.mkdir(parents=True)
        self.agents = self.home / "Library" / "LaunchAgents"
        self.plist = self.agents / f"{LABEL}.plist"
        self.installed = self.home / ".claude-ease" / "plugins" / "installed_plugins.json"
        self.installed.parent.mkdir(parents=True)
        self.bin = root / "bin"
        self.bin.mkdir()
        script = self.bin / "launchctl"
        script.write_text(FAKE_LAUNCHCTL.format(python=sys.executable))
        script.chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}"}

    def keeper(self, command):
        args = [sys.executable, str(KEEPER), "--dir", "~/pilot folder", command]
        return subprocess.run(args, env=self.env, capture_output=True, text=True)

    def loaded(self):
        return json.loads((self.bin / "loaded.json").read_text())

    def agent(self):
        return plistlib.loads(self.plist.read_bytes())

    def install(self, version, code):
        """Make a plugin folder whose keeper.py is `code`, and name it as the user's install."""
        plugin = self.root / "plugins" / version
        (plugin / "pilot").mkdir(parents=True)
        (plugin / "pilot" / "keeper.py").write_text(code)
        entries = [
            {"scope": "project", "installPath": "/nowhere"},
            {"scope": "user", "installPath": str(plugin)},
        ]
        self.installed.write_text(json.dumps({"plugins": {"ease@ease-technology": entries}}))

    def launch(self):
        """Run the plist's own command as launchd does, with only its environment."""
        agent = self.agent()
        env = {"HOME": str(self.home), **agent["EnvironmentVariables"]}
        return subprocess.run(agent["ProgramArguments"], cwd="/", env=env, capture_output=True, text=True)


def load_keeper():
    spec = importlib.util.spec_from_file_location("keeper", KEEPER)
    keeper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(keeper)
    return keeper


@pytest.fixture
def setup(tmp_path):
    return Setup(tmp_path)


def test_on_twice_leaves_one_agent_and_one_plist(setup):
    for _ in range(2):
        result = setup.keeper("on")
        assert result.returncode == 0, result.stderr
        assert setup.loaded() == [TARGET]
        assert list(setup.agents.iterdir()) == [setup.plist]


def test_plist_content(setup):
    setup.install("1.2.3", "")
    setup.keeper("on")
    agent = setup.agent()
    log = str(setup.dir / "keeper.log")
    assert agent["Label"] == LABEL
    assert agent["StartInterval"] == 60
    assert agent["StandardOutPath"] == agent["StandardErrorPath"] == log
    assert agent["AbandonProcessGroup"] is True
    assert agent["EnvironmentVariables"] == {"PATH": setup.env["PATH"]}
    text = setup.plist.read_text()
    assert "1.2.3" not in text
    assert str(KEEPER.parent) not in text


def test_on_tries_again_while_the_old_agent_is_unloading(setup):
    (setup.bin / "failures").write_text("1")
    result = setup.keeper("on")
    assert result.returncode == 0, result.stderr
    assert setup.loaded() == [TARGET]


def test_on_and_off_wait_for_a_run_that_is_still_cleaning_up(setup, monkeypatch):
    """launchd lists the agent, and refuses to load it again, until its ended run has cleaned up."""
    keeper, clock, state = load_keeper(), [0], {"loaded": True, "gone_at": None}

    def launchctl(command, *args):
        if state["gone_at"] is not None and clock[0] >= state["gone_at"]:
            state.update(loaded=False, gone_at=None)
        code = 0
        if command == "bootout" and state["loaded"]:
            state["gone_at"] = clock[0] + 20
        elif command == "bootstrap":
            code = 5 if state["loaded"] else 0
            state["loaded"] = True
        elif command == "print":
            code = 0 if state["loaded"] else 113
        return subprocess.CompletedProcess(args, code, "", "")

    monkeypatch.setenv("HOME", str(setup.home))
    monkeypatch.setattr(keeper, "launchctl", launchctl)
    monkeypatch.setattr(keeper.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    assert keeper.on(str(setup.dir), LABEL, str(setup.installed)) == 0
    assert setup.plist.exists() and clock[0] == 20
    assert keeper.off(LABEL) == 0
    assert not setup.plist.exists() and clock[0] == 40


def test_failed_load_deletes_the_plist_and_exits_1_with_one_line(setup):
    (setup.bin / "failures").write_text("99")
    result = setup.keeper("on")
    assert result.returncode == 1
    assert result.stderr.startswith(f"keeper: {LABEL} did not load: Bootstrap failed: 5")
    assert result.stderr.count("\n") == 1
    assert not setup.plist.exists()


def test_off_unloads_the_agent_and_deletes_the_plist(setup):
    setup.keeper("on")
    result = setup.keeper("off")
    assert result.returncode == 0, result.stderr
    assert setup.loaded() == []
    assert not setup.plist.exists()


def test_off_with_nothing_loaded_succeeds(setup):
    result = setup.keeper("off")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def test_off_exits_1_with_one_line_when_the_agent_is_still_loaded(setup, monkeypatch, capsys):
    setup.keeper("on")
    (setup.bin / "stuck").touch()
    for name, value in setup.env.items():
        monkeypatch.setenv(name, value)
    keeper = load_keeper()
    monkeypatch.setattr(keeper.time, "sleep", lambda seconds: None)
    assert keeper.off(LABEL) == 1
    error = capsys.readouterr().err
    assert error.startswith(f"keeper: {LABEL} is still loaded")
    assert error.count("\n") == 1
    assert not setup.plist.exists()


def test_a_plugin_update_needs_no_plist_edit(setup):
    setup.install("1", "import sys; print('one', sys.argv[1:])")
    setup.keeper("on")
    before = setup.plist.read_bytes()
    options = ["--dir", str(setup.dir), "--label", LABEL, "--installed", str(setup.installed), "run"]
    assert setup.launch().stdout == f"one {options}\n"
    setup.install("2", "import sys; print('two', sys.argv[1:])")
    assert setup.launch().stdout == f"two {options}\n"
    assert setup.plist.read_bytes() == before


def test_a_missing_plugin_is_an_error_on_stderr(setup):
    setup.keeper("on")
    before = setup.plist.read_bytes()
    result = setup.launch()
    assert result.returncode != 0
    assert "installed_plugins.json" in result.stderr
    assert setup.plist.read_bytes() == before


def test_a_raised_error_is_on_stderr_with_its_time(setup):
    setup.install("1", KEEPER.read_text())
    for name in ("watcher.py", "outbox.py"):
        shutil.copy(KEEPER.parent / name, setup.root / "plugins" / "1" / "pilot")
    setup.keeper("on")
    before = setup.plist.read_bytes()
    (setup.dir / "pilot.session").mkdir()
    result = setup.launch()
    assert result.returncode == 1
    first, *rest = result.stderr.splitlines()
    assert first[:2] == "20" and first.endswith(" keeper run failed")
    assert rest[0].startswith("Traceback")
    assert "IsADirectoryError" in result.stderr
    assert setup.plist.read_bytes() == before


@pytest.mark.parametrize("content", [None, ""])
def test_run_is_silent_and_changes_nothing(setup, content):
    if content is not None:
        (setup.dir / "pilot.session").write_text(content)
    (setup.dir / "workspaces.json").write_text('{"workspaces": []}')
    before = sorted(setup.dir.iterdir())
    result = setup.keeper("run")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert sorted(setup.dir.iterdir()) == before


def test_sigterm_kills_the_command_in_flight(setup, monkeypatch):
    keeper = load_keeper()
    pid_file = setup.root / "child.pid"
    child = f"echo $$ > '{pid_file}'; sleep 0.5; kill -TERM {os.getpid()}; exec sleep 30"
    monkeypatch.setattr(keeper, "run", lambda folder: subprocess.run(["/bin/sh", "-c", child]))
    monkeypatch.setattr(sys, "argv", ["keeper.py", "--dir", str(setup.dir), "run"])
    handler = signal.getsignal(signal.SIGTERM)
    try:
        with pytest.raises(SystemExit) as stopped:
            keeper.main()
    finally:
        signal.signal(signal.SIGTERM, handler)
    assert stopped.value.code == 128 + signal.SIGTERM
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


PILOT = "99999999-9999-9999-9999-999999999999"
WORKER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
RESET = 1798570800
COPY = "note: session 11111111 is already running in the background, so this started a copy as abcdef12."
ORDERS = "# Orders\n## 1. Login page\n- [login] ease: build the login page\n"


class Evening(Setup):
    """A pilot folder with one workspace, a busy pilot and one order, whose worker a 5-hour limit cut, on a set
    clock."""

    def __init__(self, root, monkeypatch):
        super().__init__(root)
        self.keeper = load_keeper()
        self.config = self.home / "config"
        self.ws = self.home / "ws"
        for folder in (self.config / "projects" / "x", self.ws):
            folder.mkdir(parents=True)
        script = self.bin / "claude"
        script.write_text(FAKE_CLAUDE.format(python=sys.executable))
        script.chmod(0o755)
        self.answers()
        workspace = {"name": "ease", "path": str(self.ws), "config_dir": "~/config"}
        (self.dir / "workspaces.json").write_text(json.dumps({"workspaces": [workspace]}))
        (self.dir / "pilot.session").write_text(PILOT + "\n")
        (self.dir / "orders.md").write_text(ORDERS)
        self.pilot = self.worker(PILOT, name="pilot", kind="interactive", status="busy", pid=4242)
        self.list(self.worker())
        self.cut(WORKER)
        self.clean = {**self.env, "USER": "juan", "LOGNAME": "juan"}
        for name, value in {**self.clean, "CLAUDE_CODE_SESSION_ID": PILOT, "CLAUDECODE": "1"}.items():
            monkeypatch.setenv(name, value)

    def answers(self, **texts):
        (self.bin / "answers.json").write_text(json.dumps(texts))

    def worker(self, session_id=WORKER, **more):
        return {"id": session_id[:8], "sessionId": session_id, "name": "pilot-login", "kind": "background",
                "cwd": str(self.ws), "startedAt": 1000, "state": "working", "status": "idle", "pid": 5151, **more}

    def list(self, *sessions):
        """List the pilot and `sessions`."""
        (self.config / "agents.json").write_text(json.dumps([self.pilot, *sessions]))

    def rest(self, **pilot):
        """Leave only the pilot, not busy, with no order and a once timer due at RESET."""
        self.pilot.update(status="idle", **pilot)
        self.list()
        (self.dir / "orders.md").write_text("")
        due = datetime.fromtimestamp(RESET).strftime("%Y-%m-%d %H:%M")
        (self.dir / "timers.md").write_text(f"- [report] once {due} ease: send the report\n")

    def cut(self, session_id, kind="five_hour", resets_at=RESET):
        line = {"type": "assistant", "error": "rate_limit", "isApiErrorMessage": True,
                "quotaLimits": {"resetsAt": resets_at, "rateLimitType": kind}}
        (self.config / "projects" / "x" / f"{session_id}.jsonl").write_text(json.dumps(line) + "\n")

    def wait(self, seconds):
        with open(self.bin / "calls.jsonl", "a") as file:
            file.write(json.dumps({"args": ["wait", seconds]}) + "\n")

    def run(self, now=RESET):
        return self.keeper.run(str(self.dir), now, self.wait)

    def calls(self):
        """The claude commands and the waits since the last look, listings aside."""
        path = self.bin / "calls.jsonl"
        found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        path.unlink(missing_ok=True)
        return found

    def commands(self):
        return [call["args"] for call in self.calls()]

    def record(self):
        return json.loads((self.dir / "keeper.json").read_text())

    def files(self):
        return {path.name: path.read_bytes() for path in self.dir.iterdir()}

    def poll(self):
        """One watcher poll. Returns every inbox line so far."""
        self.keeper.watcher.poll_once(str(self.dir), set())
        return self.inbox()

    def inbox(self):
        path = self.dir / "inbox.txt"
        return path.read_text().splitlines() if path.exists() else []


@pytest.fixture
def evening(tmp_path, monkeypatch):
    return Evening(tmp_path, monkeypatch)


def resume(evening, session_id=WORKER):
    return ["--bg", "--resume", session_id, evening.keeper.GO_ON]


STOP = ["stop", WORKER[:8]]
WAIT = ["wait", 10]


@pytest.mark.parametrize("session", [None, "", "\n"])
def test_with_no_pilot_a_run_changes_nothing(evening, session):
    (evening.dir / "pilot.session").unlink()
    if session is not None:
        (evening.dir / "pilot.session").write_text(session)
    before = evening.files()
    assert evening.run() == 0
    assert (evening.files(), evening.calls()) == (before, [])


def test_a_fresh_pause_holds_the_run_and_a_stale_one_does_not(evening):
    pause = evening.dir / "watcher.pause"
    pause.write_text(WORKER + "\n")
    before = evening.files()
    assert evening.run() == 0
    assert (evening.files(), evening.calls()) == (before, [])
    old = time.time() - 301
    os.utime(pause, (old, old))
    evening.run()
    assert evening.commands() == [STOP, WAIT, resume(evening)]


def test_a_worker_is_resumed_under_its_own_id_once_its_limit_reset(evening):
    (evening.dir / "watcher.lock").touch()
    before = evening.files()
    assert evening.run(RESET - 1) == 0
    assert (evening.files(), evening.calls()) == (before, [])
    assert evening.run(RESET) == 0
    calls = evening.calls()
    assert [call["args"] for call in calls] == [STOP, WAIT, resume(evening)]
    for call in (calls[0], calls[2]):
        added_by_the_system = {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
        env = {name: value for name, value in call["env"].items() if name not in added_by_the_system}
        assert env == {**evening.clean, "CLAUDE_CONFIG_DIR": str(evening.config)}
        assert os.path.realpath(call["cwd"]) == os.path.realpath(evening.ws)
    # Only the keeper's own record is new: no decision and no restart count.
    after = evening.files()
    assert json.loads(after.pop("keeper.json")) == {
        "resumes": {WORKER: {"resets_at": RESET, "failures": 0, "woke_at": RESET}}, "copies": [],
        "not_busy": 0, "no_watcher": 0, "wake": None, "pilot": None,
    }
    assert after == before
    evening.run(RESET + 600)
    assert evening.commands() == []


def test_the_worker_of_an_order_named_like_a_second_worker_hides_no_other(evening):
    second = evening.worker(OTHER, name="pilot-login-2", startedAt=2000)
    evening.list(evening.worker(), second)
    evening.cut(OTHER)
    evening.run()
    assert [command[2] for command in evening.commands() if command[0] == "--bg"] == [OTHER]
    (evening.dir / "orders.md").write_text(ORDERS + "- [login-2] ease: build the second login page\n")
    evening.list(evening.worker(), second)
    evening.run(RESET + 60)
    assert [command[2] for command in evening.commands() if command[0] == "--bg"] == [WORKER]


@pytest.mark.parametrize("state", ["stopped", "done", "blocked"])
def test_a_worker_with_no_pid_is_resumed_without_a_stop_or_a_wait(evening, state):
    evening.list(evening.worker(state=state, status=None, pid=None))
    evening.run()
    assert evening.commands() == [resume(evening)]


def test_a_woken_worker_is_left_alone_for_5_minutes_then_counts_a_failure(evening):
    evening.run()
    evening.list(evening.worker())  # listed as before, and its transcript still ends in the cut
    evening.calls()
    evening.run(RESET + 299)
    assert evening.commands() == []
    evening.run(RESET + 300)
    assert evening.commands() == [STOP, WAIT, resume(evening)]
    assert evening.record()["resumes"][WORKER] == {"resets_at": RESET, "failures": 1, "woke_at": RESET + 300}


def test_a_cut_worker_listed_busy_for_a_background_task_is_resumed_once(evening):
    evening.list(evening.worker(status="busy"))
    assert at(evening, -1) == []
    assert at(evening, 0) == [STOP, resume(evening)]
    # It is busy with its new turn, past the 5 minutes and with no answer yet.
    assert at(evening, *range(1, 12)) == []
    assert evening.record()["resumes"][WORKER] == {"resets_at": RESET, "failures": 0, "woke_at": RESET}


def test_a_worker_somebody_else_resumed_is_left_alone(evening):
    evening.list(evening.worker(status="busy"))
    transcript(evening, WORKER, {"type": "user"})
    assert at(evening, *range(10)) == []


def test_a_new_reset_starts_from_0_failures(evening):
    evening.answers(resume=["exit 1", "exit 1", "woke session 11111111"])
    for minute in range(3):
        evening.run(RESET + 60 * minute)
    evening.calls()
    evening.cut(WORKER, resets_at=RESET + 18000)
    evening.list(evening.worker())
    evening.run(RESET + 17999)
    assert evening.commands() == []
    evening.run(RESET + 18000)
    assert evening.commands() == [STOP, WAIT, resume(evening)]
    assert evening.record()["resumes"][WORKER]["failures"] == 0


def test_a_copy_is_stopped_and_ignored_and_3_failures_give_one_line(evening):
    evening.list(evening.worker(status="busy"))
    assert evening.poll() == []
    evening.list(evening.worker())
    evening.answers(resume=[COPY, "Not logged in"])
    evening.run()
    assert evening.commands() == [STOP, WAIT, resume(evening), ["stop", "abcdef12"]]
    assert evening.record()["copies"] == ["abcdef12"]
    copy = evening.worker("abcdef12-0000-0000-0000-000000000000", startedAt=2000)
    evening.cut(copy["sessionId"])
    evening.list(evening.worker(state="stopped", status=None, pid=None), copy)
    for minute, stops in ((1, [["stop", "abcdef12"]]), (2, [])):
        assert evening.poll() == []
        evening.run(RESET + 60 * minute)
        assert evening.commands() == [*stops, resume(evening)]
    line = f"session pilot-login ({WORKER}) is stopped: its resume after the limit failed 3 times"
    assert evening.poll() == [line]
    evening.run(RESET + 180)
    assert evening.commands() == []
    assert [found for found in evening.poll() if found.startswith("session ")] == [line]


def test_a_copy_whose_first_stop_failed_is_stopped_on_the_next_run(evening):
    evening.answers(resume=[COPY, "woke session 11111111"], stop=["", "exit 1", ""])
    evening.run()
    assert evening.commands() == [STOP, WAIT, resume(evening), ["stop", "abcdef12"]]
    copy = evening.worker("abcdef12-0000-0000-0000-000000000000", startedAt=2000, status="busy")
    evening.list(evening.worker(state="stopped", status=None, pid=None), copy)
    evening.run(RESET + 60)
    assert evening.commands() == [["stop", "abcdef12"], resume(evening)]
    evening.run(RESET + 120)
    assert evening.commands() == []


@pytest.mark.parametrize("copy", [
    {"kind": "interactive", "state": None}, {"state": "done", "pid": None}, {"state": "blocked", "pid": None},
])
def test_an_interactive_or_an_ended_copy_gets_no_stop(evening, copy):
    evening.answers(resume=[COPY, "woke session 11111111"])
    evening.run()
    evening.calls()
    evening.list(evening.worker(status="busy"), evening.worker("abcdef12-0000-0000-0000-000000000000", **copy))
    transcript(evening, WORKER, {"type": "user"})  # the worker is in a new turn
    evening.run(RESET + 60)
    assert evening.commands() == []


def test_the_third_failure_after_a_wake_gives_no_other_resume(evening):
    for minutes in (0, 5, 10):
        evening.run(RESET + 60 * minutes)
        assert evening.commands() == [STOP, WAIT, resume(evening)]
        evening.list(evening.worker())
    evening.run(RESET + 900)
    assert evening.commands() == []
    assert evening.record()["resumes"][WORKER]["failures"] == 3


def test_only_a_new_id_is_a_copy(evening):
    evening.list(evening.worker(), evening.worker(OTHER, name="Juan's own"))
    evening.answers(resume=[f"exit 22222222 {WORKER} is in /runs/20261230-x, started a copy as abcdef12"])
    evening.run()
    assert evening.record()["copies"] == ["abcdef12"]
    assert evening.commands()[3:] == [["stop", "abcdef12"]]


@pytest.mark.parametrize("answer", ["exit woke session 11111111", "hang woke session 11111111", None])
def test_an_error_or_a_timeout_is_one_failure(evening, monkeypatch, answer):
    if answer is None:
        evening.list(evening.worker(cwd=str(evening.root / "gone")))
    else:
        monkeypatch.setattr(evening.keeper, "CLAUDE_TIMEOUT", 1)
        evening.answers(resume=[answer])
    assert evening.run() == 0
    assert evening.record()["resumes"][WORKER] == {"resets_at": RESET, "failures": 1, "woke_at": None}


@pytest.mark.parametrize("kind, resets_at", [
    ("seven_day_overage_included", RESET), ("something_new", RESET), ("five_hour", None),
])
def test_any_other_cut_gets_no_stop_and_no_resume(evening, kind, resets_at):
    evening.cut(WORKER, kind, resets_at)
    evening.run(RESET + 60)
    assert evening.calls() == []


def test_an_interactive_session_or_a_commented_out_order_gets_no_stop_and_no_resume(evening):
    evening.list(evening.worker(kind="interactive"))
    evening.run()
    evening.list(evening.worker())
    (evening.dir / "orders.md").write_text(ORDERS.replace("- [login]", "# done: - [login]"))
    evening.run()
    assert evening.calls() == []


@pytest.mark.parametrize("change", ["pause", "stop"])
def test_a_pause_or_a_pilot_stop_during_the_wait_holds_the_resume(evening, change):
    def wait(seconds):
        if change == "pause":
            (evening.dir / "watcher.pause").touch()
        else:
            (evening.dir / "pilot.session").unlink()

    assert evening.keeper.run(str(evening.dir), RESET, wait) == 0
    assert evening.commands() == [STOP]
    assert not (evening.dir / "keeper.json").exists()


def test_an_error_in_one_part_is_logged_and_the_other_part_still_runs(evening, monkeypatch, capsys):
    ran = []

    def fail(folder, now, wait):
        raise ValueError("the worker part broke")

    monkeypatch.setattr(evening.keeper, "tend_pilot", lambda folder, now, wait: ran.append(now))
    with monkeypatch.context() as patch:
        patch.setattr(evening.keeper, "resume_workers", fail)
        assert evening.run() == 1
    assert ran == [RESET]
    assert re.match(r"20\S+ keeper run failed\nTraceback[^$]*the worker part broke", capsys.readouterr().err)
    monkeypatch.setattr(evening.keeper, "tend_pilot", fail)
    assert evening.run() == 1
    assert evening.commands() == [STOP, WAIT, resume(evening)]


@pytest.fixture
def start():
    """Start a process that is killed after the test."""
    started = []

    def popen(*args):
        started.append(subprocess.Popen([sys.executable, *args], stdout=subprocess.DEVNULL))
        return started[-1]

    yield popen
    for process in started:
        process.kill()
        process.wait()


@pytest.mark.parametrize("pilot", [{}, {"pid": None}])
def test_a_timer_due_with_no_watcher_lands_once_on_the_second_run(evening, pilot):
    evening.rest(**pilot)
    line = "timer [report] fired at " + datetime.fromtimestamp(RESET + 60).strftime("%Y-%m-%d %H:%M")
    evening.run()
    assert evening.inbox() == []
    for minute in (1, 2, 3):
        evening.run(RESET + 60 * minute)
        assert evening.inbox() == [line]
    watcher = [sys.executable, str(KEEPER.parent / "watcher.py"), "--dir", str(evening.dir)]
    # The keeper started a new pilot when the old one was not running.
    env = {**os.environ, "CLAUDE_CODE_SESSION_ID": (evening.dir / "pilot.session").read_text().strip()}
    assert subprocess.run(watcher, env=env, capture_output=True, text=True, timeout=30).stdout == line + "\n"
    assert evening.inbox() == [line]


@pytest.mark.parametrize("script, suffix", [("other.py", ""), ("watcher.py", "-2")])
def test_a_watcher_pid_of_another_process_counts_as_no_watcher(evening, start, script, suffix):
    evening.rest()
    other = start("-c", "import time; time.sleep(60)", script, "--dir", f"{evening.dir}{suffix}")
    (evening.dir / "watcher.pid").write_text(f"{other.pid}\n")
    evening.run()
    evening.run(RESET + 60)
    assert len(evening.inbox()) == 1


def start_watcher(evening, start):
    """Start the pilot's own watcher and wait until its first poll is saved."""
    process = start(str(KEEPER.parent / "watcher.py"), "--dir", str(evening.dir))
    deadline = time.time() + 30
    while not (evening.dir / "watcher-state.json").exists() and time.time() < deadline:
        time.sleep(0.05)
    return process


def test_a_running_watcher_gives_no_keeper_poll_and_a_dead_one_does(evening, start):
    evening.rest()
    timers = evening.dir / "timers.md"
    text = timers.read_text()
    timers.unlink()
    process = start_watcher(evening, start)
    timers.write_text(text)
    for minute in range(3):
        evening.run(RESET + 60 * minute)
    assert process.poll() is None
    assert evening.inbox() == []
    assert (evening.record()["not_busy"], evening.record()["no_watcher"]) == (3, 0)
    process.kill()
    process.wait()
    evening.run(RESET + 180)
    assert evening.inbox() == []
    evening.run(RESET + 240)
    assert len(evening.inbox()) == 1


@pytest.mark.parametrize("why", ["busy", "failed read"])
def test_a_busy_pilot_or_a_failed_read_gives_no_poll_and_starts_the_count_again(evening, why):
    evening.rest()
    evening.run()
    assert (evening.record()["not_busy"], evening.record()["no_watcher"]) == (1, 1)
    if why == "busy":
        evening.pilot["status"] = "busy"
        evening.list()
    else:
        evening.answers(agents=["exit 1"])
    for minute in (1, 2, 3):
        evening.run(RESET + 60 * minute)
        assert (evening.record()["not_busy"], evening.record()["no_watcher"]) == (0, 0)
    evening.answers()
    evening.pilot["status"] = "idle"
    evening.list()
    evening.run(RESET + 240)
    assert evening.inbox() == []
    assert not (evening.dir / "watcher-state.json").exists()
    evening.run(RESET + 300)
    assert len(evening.inbox()) == 1


NEWS = "session pilot-login is done"
SEND = ["--model", "haiku", "--no-session-persistence", "--allowedTools", "SendMessage,ListAgents"]


@pytest.fixture
def news(evening):
    """An evening with an idle pilot, no order, no timer and one line in inbox.txt."""
    evening.rest()
    (evening.dir / "timers.md").unlink()
    (evening.dir / "inbox.txt").write_text(NEWS + "\n")
    return evening


def wakes(evening, *minutes):
    """The minutes after RESET, of `minutes`, whose run sent a wake."""
    found = []
    for minute in minutes:
        evening.run(RESET + 60 * minute)
        found += [minute for command in evening.commands() if command[0] == "-p"]
    return found


def answer(evening, minute, session_id=PILOT, **more):
    """Write the session's last assistant line, `minute` minutes after RESET, in the transcript's own time format."""
    at = datetime.fromtimestamp(RESET + 60 * minute, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    line = {"type": "assistant", "timestamp": at, **more}
    (evening.config / "projects" / "x" / f"{session_id}.jsonl").write_text(json.dumps(line) + "\n")


@pytest.mark.parametrize("name", ["inbox.txt", "inbox.taken"])
def test_waiting_news_wakes_an_idle_pilot_on_the_second_run(news, name):
    (news.dir / "inbox.txt").rename(news.dir / name)
    news.run()
    assert news.calls() == []
    news.run(RESET + 60)
    call, = news.calls()
    prompt = call["args"][1]
    assert call["args"] == ["-p", prompt, *SEND]
    assert "`uds:/tmp/cc-socks/4242.sock`" in prompt
    assert "`ease pilot backstop tick: run the pilot's wake steps`" in prompt
    assert call["env"]["CLAUDE_CONFIG_DIR"] == str(news.config)
    assert "CLAUDE_CODE_SESSION_ID" not in call["env"] and "CLAUDECODE" not in call["env"]
    assert os.path.realpath(call["cwd"]) == os.path.realpath(news.ws)
    assert news.record()["wake"] == {
        "session": PILOT, "lines": [NEWS], "tried_at": RESET + 60, "sent": True, "completed": 0,
        "fresh": False, "quiet": False,
    }


def test_a_wake_is_repeated_after_5_minutes_and_not_sooner(news):
    assert wakes(news, *range(12)) == [1, 6, 11]


@pytest.mark.parametrize("kind", ["five_hour", "seven_day"])
def test_an_account_wide_cut_delays_the_wake_until_its_reset(news, kind):
    news.cut(PILOT, kind, RESET + 180)
    assert wakes(news, 0, 1, 2) == []
    news.run(RESET + 179)
    assert news.commands() == []
    assert wakes(news, 3) == [3]


def test_no_news_gives_no_wake_and_clears_the_record(news):
    assert wakes(news, 0, 1) == [1]
    (news.dir / "inbox.txt").write_text("\n  \n")
    assert wakes(news, 2, 7) == []
    assert news.record()["wake"] is None


@pytest.mark.parametrize("pilot", [{"status": "busy"}, {"pid": None}])
def test_a_busy_or_a_closed_pilot_gives_no_wake(news, pilot):
    news.pilot.update(pilot)
    news.list()
    assert wakes(news, *range(8)) == []


def test_a_busy_run_starts_the_two_runs_again(news):
    news.run()
    news.pilot["status"] = "busy"
    news.list()
    news.run(RESET + 60)
    news.pilot["status"] = "idle"
    news.list()
    assert wakes(news, 2, 3) == [3]


@pytest.mark.parametrize("line, woken", [
    (None, [1]), ({"type": "user", "isSidechain": True}, [1]), ({"type": "user"}, []), ({"type": "assistant"}, []),
])
def test_a_cut_pilot_listed_busy_is_woken_unless_a_new_turn_began(news, line, woken):
    news.pilot["status"] = "busy"
    news.list()
    news.cut(PILOT)
    if line:
        transcript(news, PILOT, line)
    assert wakes(news, 0, 1, 2) == woken


def test_a_wake_the_pilot_answered_is_completed(news):
    assert wakes(news, 0, 1) == [1]
    answer(news, 2)
    assert wakes(news, 6) == [6]
    assert news.record()["wake"]["completed"] == 1


@pytest.mark.parametrize("error", [None, "invalid_request"])
def test_a_pilot_that_never_answers_or_only_errors_is_replaced_and_then_left_quiet(news, error):
    found = []
    for minute in range(60):
        commands = at(news, minute)
        found += [(minute, command[0]) for command in commands]
        if commands:
            update(news, session(news), status="idle")
            if error:
                answer(news, minute + 1, session(news), isApiErrorMessage=True, error=error)
    # The fresh pilot gets its start and two wakes too.
    assert found == [(1, "-p"), (6, "-p"), (11, "-p"), (16, "--bg"), (21, "-p"), (26, "-p")]
    assert news.record()["wake"]["quiet"] is True


def test_a_repeated_line_does_not_start_the_completed_count_again(news):
    found = []
    for minute in range(17):
        found += [(minute, command[0]) for command in at(news, minute)]
        if minute % 10 == 9:
            with open(news.dir / "inbox.txt", "a") as file:
                file.write(NEWS + "\n")
    assert found == [(1, "-p"), (6, "-p"), (11, "-p"), (16, "--bg")]


def test_a_cut_wake_is_not_completed(news):
    assert wakes(news, 0, 1) == [1]
    answer(news, 2, isApiErrorMessage=True, error="rate_limit",
           quotaLimits={"resetsAt": RESET + 600, "rateLimitType": "five_hour"})
    assert wakes(news, *range(2, 11)) == [10]
    assert news.record()["wake"]["completed"] == 0


@pytest.mark.parametrize("text", ["exit 1", "exit SENT", "Not sent. The exact error was SENT", "", "hang SENT"])
def test_a_failed_wake_is_not_completed_and_is_tried_again_after_5_minutes(news, monkeypatch, text):
    news.answers(prompt=[text])
    news.run()
    with monkeypatch.context() as patch:
        if text.startswith("hang "):
            patch.setattr(news.keeper, "CLAUDE_TIMEOUT", 1)
        assert wakes(news, 1) == [1]
    assert news.record()["wake"]["sent"] is False
    answer(news, 2)
    news.answers()
    assert wakes(news, 2, 5, 6) == [6]
    assert news.record()["wake"]["completed"] == 0


@pytest.mark.parametrize("line, woken", [("another line", [5]), (NEWS, []), (None, [])])
def test_only_a_new_line_ends_the_quiet_and_starts_the_completed_count_again(news, line, woken):
    keeper = {"wake": {"session": PILOT, "lines": [NEWS], "tried_at": RESET, "sent": True, "completed": 1,
                       "fresh": True, "quiet": True}}
    (news.dir / "keeper.json").write_text(json.dumps(keeper))
    answer(news, 1)
    # A take that moves the known line to inbox.taken brings no new line.
    (news.dir / "inbox.txt").rename(news.dir / "inbox.taken")
    if line:
        (news.dir / "inbox.txt").write_text(line + "\n")
    assert wakes(news, 4, 5) == woken
    record = news.record()["wake"]
    assert (record["completed"], record["fresh"], record["quiet"]) == (0 if woken else 1, not woken, not woken)


def test_another_pilot_starts_a_new_record(news):
    assert wakes(news, 0, 1) == [1]
    news.pilot = news.worker(OTHER, kind="interactive", pid=4343)
    news.list()
    (news.dir / "pilot.session").write_text(OTHER + "\n")
    news.run(RESET + 120)
    call, = news.commands()
    assert "uds:/tmp/cc-socks/4343.sock" in call[1]
    assert news.record()["wake"]["session"] == OTHER


FIRST, SECOND = (f"a000000{n}-0000-0000-0000-000000000000" for n in (1, 2))
START = ["--bg", "-n", "pilot", "--permission-mode", "auto", "/ease:pilot keeper"]
OPUS = [*START[:-1], "--model", "opus", START[-1]]


def close(evening, session_id=PILOT):
    """End the session, so it is listed with no pid."""
    update(evening, session_id, state="stopped", status=None, pid=None)


def update(evening, session_id, **change):
    """Change what the session list says of one session, the ones a start added included."""
    listing = evening.config / "agents.json"
    sessions = json.loads(listing.read_text())
    for session in sessions:
        if session["sessionId"] == session_id:
            session.update(change)
    listing.write_text(json.dumps(sessions))


def running(evening):
    """The ids of the listed sessions with a pid."""
    return [s["sessionId"] for s in json.loads((evening.config / "agents.json").read_text()) if s.get("pid")]


def session(evening):
    return (evening.dir / "pilot.session").read_text().strip()


def at(evening, *minutes):
    """The commands of the runs at these minutes after RESET, waits aside."""
    for minute in minutes:
        evening.run(RESET + 60 * minute)
    return [command for command in evening.commands() if command[0] != "wait"]


@pytest.mark.parametrize("listed", [True, False], ids=["ended", "not listed"])
def test_news_and_no_running_pilot_start_one_background_pilot(news, listed):
    close(news)
    if not listed:
        (news.config / "agents.json").write_text("[]")
    assert at(news, 0) == []
    news.run(RESET + 60)
    call, = news.calls()
    assert call["args"] == START
    assert os.path.realpath(call["cwd"]) == os.path.realpath(news.ws)
    assert call["env"]["CLAUDE_CONFIG_DIR"] == str(news.config)
    assert "CLAUDE_CODE_SESSION_ID" not in call["env"] and "CLAUDECODE" not in call["env"]
    assert session(news) == FIRST
    assert json.loads((news.dir / "turn.json").read_text()) == {
        "typed": False, "prompt_id": None, "displayed": "", "keeper": FIRST,
    }
    record = news.record()
    assert record["pilot"]["id"] == FIRST[:8]
    assert record["wake"] == {"session": FIRST, "lines": [NEWS], "tried_at": RESET + 60, "sent": True,
                              "completed": 0, "fresh": False, "quiet": False}
    assert not list(news.dir.glob("*.tmp"))
    # It is busy with its first turn, then clears the news and ends.
    assert at(news, 2, 7) == []
    (news.dir / "inbox.txt").unlink()
    close(news, FIRST)
    assert at(news, 8, 9, 20) == []


def test_no_news_or_an_account_wide_cut_starts_no_pilot(news):
    close(news)
    news.cut(PILOT, "five_hour", RESET + 600)
    assert at(news, *range(10)) == []
    assert at(news, 10) == [START]
    close(news, FIRST)
    (news.dir / "inbox.txt").unlink()
    assert at(news, 15, 16, 17) == []


def test_a_failed_start_is_tried_again_after_5_minutes(news):
    close(news)
    news.answers(start=["exit Not logged in", "backgrounded"])
    assert at(news, 0, 1) == [START]
    assert session(news) == PILOT
    assert not (news.dir / "turn.json").exists()
    assert (news.record()["wake"]["sent"], news.record()["wake"]["completed"]) == (False, 0)
    assert at(news, 2, 3, 4, 5) == []
    # The second start prints no id, so its session is found by its name.
    assert at(news, 6) == [START]
    assert (session(news), news.record()["pilot"]["id"]) == (FIRST, FIRST[:8])


def test_a_start_that_times_out_still_hands_over_to_the_session_it_started(news, monkeypatch):
    close(news)
    news.answers(start=["hang on"])
    news.run()
    monkeypatch.setattr(news.keeper, "CLAUDE_TIMEOUT", 1)
    news.run(RESET + 60)
    assert (session(news), running(news)) == (FIRST, [FIRST])


def test_a_new_session_that_is_never_listed_is_stopped(news):
    close(news)
    news.answers(start=["unlisted a0000001"])
    news.run()
    news.run(RESET + 60)
    assert news.commands() == [START, *[["wait", 1]] * 9, ["stop", FIRST[:8]]]
    assert session(news) == PILOT


def test_other_sessions_are_never_taken_for_the_new_one_or_stopped(news):
    close(news)
    update(news, PILOT, name="pilot", kind="background")
    older = news.worker(OTHER, name="pilot", startedAt=int(time.time() * 1000) - 5000)
    listing = news.config / "agents.json"
    listing.write_text(json.dumps([*json.loads(listing.read_text()), older]))
    news.answers(start=["exit 22222222 is already named pilot"])
    assert at(news, 0, 1, 6) == [START, START]
    assert (session(news), running(news)) == (PILOT, [OTHER])


def test_a_cut_start_is_woken_after_the_reset_and_a_closed_one_is_replaced(news):
    close(news)
    assert at(news, 0, 1) == [START]
    answer(news, 2, FIRST, isApiErrorMessage=True, error="rate_limit",
           quotaLimits={"resetsAt": RESET + 1200, "rateLimitType": "five_hour"})
    update(news, FIRST, status="idle")
    assert at(news, *range(2, 20)) == []
    command, = at(news, 20)
    assert command[0] == "-p" and "uds:/tmp/cc-socks/6161.sock" in command[1]
    assert news.record()["wake"]["completed"] == 0
    close(news, FIRST)
    assert at(news, 25) == [START]
    assert (session(news), running(news)) == (SECOND, [SECOND])


def test_the_last_started_pilot_is_stopped_before_the_next_start(news):
    close(news)
    assert at(news, 0, 1) == [START]
    news.cut(FIRST, "seven_day_overage_included", RESET + 86400)
    update(news, FIRST, status="idle")
    (news.bin / "stuck").touch()
    assert at(news, 5, 6, 7) == [["stop", FIRST[:8]]]
    assert (session(news), running(news)) == (FIRST, [FIRST])
    (news.bin / "stuck").unlink()
    assert at(news, 11) == [["stop", FIRST[:8]], OPUS]
    assert (session(news), running(news)) == (SECOND, [SECOND])


def test_the_session_of_a_run_killed_during_its_start_is_stopped_before_the_next_start(news):
    close(news)
    began = time.time() - 300
    (news.dir / "keeper.json").write_text(json.dumps({"pilot": {"id": None, "at": began}}))
    left = news.worker(OTHER, name="pilot", startedAt=int(began * 1000) + 2000)
    listing = news.config / "agents.json"
    listing.write_text(json.dumps([*json.loads(listing.read_text()), left]))
    assert at(news, 0, 1) == [["stop", OTHER[:8]], START]
    assert running(news) == [FIRST]


def test_a_run_ended_by_launchd_during_its_start_stops_the_new_session(news):
    close(news)
    news.run()
    news.answers(start=["unlisted a0000001"])

    def wait(seconds):
        raise SystemExit(143)

    with pytest.raises(SystemExit):
        news.keeper.run(str(news.dir), RESET + 60, wait)
    assert news.commands() == [START, ["stop", FIRST[:8]]]


def test_a_fable_only_cut_starts_a_pilot_on_opus_before_the_reset_and_leaves_the_old_window(news):
    news.cut(PILOT, "seven_day_overage_included", RESET + 86400)
    assert at(news, 0, 1) == [OPUS]
    assert (session(news), running(news)) == (FIRST, [PILOT, FIRST])


def test_3_completed_wakes_give_one_fresh_pilot_then_silence_until_a_new_line(news):
    found = []
    for minute in range(40):
        commands = at(news, minute)
        found += [(minute, command[0]) for command in commands]
        if commands:
            update(news, session(news), status="idle")
            answer(news, minute + 1, session(news))
    assert found == [(1, "-p"), (6, "-p"), (11, "-p"), (16, "--bg")]
    assert (session(news), running(news)) == (FIRST, [PILOT, FIRST])
    record = news.record()["wake"]
    assert (record["fresh"], record["quiet"]) == (True, True)
    close(news, FIRST)
    assert at(news, 40, 41, 50) == []
    with open(news.dir / "inbox.txt", "a") as file:
        file.write("another line\n")
    assert at(news, 51) == [START]


def test_a_fresh_pilot_whose_start_was_cut_is_woken_before_the_silence(news):
    wake = {"session": PILOT, "lines": [NEWS], "tried_at": RESET, "sent": False, "completed": 3,
            "fresh": False, "quiet": False}
    (news.dir / "keeper.json").write_text(json.dumps({"wake": wake}))
    news.answers(start=["exit 1", ""])
    assert at(news, 4, 5, 10) == [START, START]
    assert news.record()["wake"]["fresh"] is True
    update(news, FIRST, status="idle")
    news.cut(FIRST, "five_hour", RESET + 1200)
    assert [command[0] for command in at(news, 15, 16, 20)] == ["-p"]
    answer(news, 21, FIRST)
    assert at(news, 25, 30) == []
    assert news.record()["wake"]["quiet"] is True


def test_the_old_window_takes_no_news_and_its_watcher_exits(news, start):
    (news.dir / "inbox.txt").rename(news.dir / "inbox.taken")
    news.cut(PILOT, "seven_day_overage_included")
    script = str(KEEPER.parent / "watcher.py")
    old = start(script, "--dir", str(news.dir), "--interval", "1")
    deadline = time.time() + 30
    while not (news.dir / "watcher-state.json").exists() and time.time() < deadline:
        time.sleep(0.05)
    assert at(news, 0, 1) == [OPUS]
    assert old.wait(timeout=30) == 0
    (news.dir / "watcher.pid").unlink()
    assert start(script, "--dir", str(news.dir)).wait(timeout=30) == 0
    assert not (news.dir / "watcher.pid").exists()
    before = news.files()
    outbox = [sys.executable, str(KEEPER.parent / "outbox.py"), "--dir", str(news.dir), "take"]
    result = subprocess.run(outbox, capture_output=True, text=True)
    assert (result.returncode, result.stdout) == (1, "")
    assert news.files() == before


def test_the_first_turn_of_the_new_pilot_closes_no_news(news):
    (news.dir / "orders.md").write_text("## 1. Login page\n")
    item = {"ref": "r1", "kind": "result", "item": "Login page", "text": "The PR is ready", "reason": "Merge it.",
            "state": "open", "at": "2026-12-29T19:00:00+00:00", "pushed": True, "shown": False}
    (news.dir / "outbox.json").write_text(json.dumps({"items": [item]}))
    close(news)
    assert at(news, 0, 1) == [START]
    hook = {"session_id": session(news), "hook_event_name": "Stop", "prompt_id": "p1", "stop_hook_active": False,
            "last_assistant_message": "🔳 1 Login page: The PR is ready"}
    outbox = [sys.executable, str(KEEPER.parent / "outbox.py"), "--dir", str(news.dir), "stop-check"]
    result = subprocess.run(outbox, input=json.dumps(hook), capture_output=True, text=True)
    assert (result.returncode, result.stdout) == (0, "")
    item, = json.loads((news.dir / "outbox.json").read_text())["items"]
    assert (item["state"], item["shown"]) == ("open", True)


@pytest.mark.parametrize("content", [None, OTHER + "\n"], ids=["removed", "changed"])
def test_a_pilot_session_that_changes_during_the_start_stays_and_the_new_session_is_stopped(
        news, monkeypatch, content):
    close(news)
    news.run()
    path = news.dir / "pilot.session"
    real = news.keeper.claude

    def claude(cwd, config_dir, *args, **options):
        result = real(cwd, config_dir, *args, **options)
        if args[0] == "--bg":
            path.write_text(content) if content else path.unlink()
        return result

    monkeypatch.setattr(news.keeper, "claude", claude)
    news.run(RESET + 60)
    assert news.commands() == [START, ["stop", FIRST[:8]]]
    assert running(news) == []
    assert (path.read_text() if path.exists() else None) == content
    assert not (news.dir / "turn.json").exists()


# The whole evening: the keeper every minute, the real watcher and outbox code, and a pilot that takes its news


def transcript(evening, session_id, line):
    with open(evening.config / "projects" / "x" / f"{session_id}.jsonl", "a") as file:
        file.write(json.dumps(line) + "\n")


def outbox(evening, session_id, command, hook=None):
    """Run outbox.py as the pilot's session does. Returns what it printed."""
    result = subprocess.run(
        [sys.executable, str(KEEPER.parent / "outbox.py"), "--dir", str(evening.dir), command],
        input=json.dumps(hook or {}), capture_output=True, text=True,
        env={**os.environ, "CLAUDE_CODE_SESSION_ID": session_id},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def take(evening, prompt_id):
    """The pilot begins the turn `prompt_id` and takes the news. Returns the lines it got."""
    transcript(evening, session(evening), {"type": "user", "promptId": prompt_id})
    return outbox(evening, session(evening), "take").splitlines()


def end_turn(evening, prompt_id, now):
    """The pilot's turn ends normally at `now`, which leaves it idle."""
    at = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    transcript(evening, session(evening), {"type": "assistant", "timestamp": at})
    hook = {"session_id": session(evening), "hook_event_name": "Stop", "prompt_id": prompt_id}
    assert outbox(evening, session(evening), "stop-check", hook) == ""
    update(evening, session(evening), status="idle")


def fired(now):
    return "timer [report] fired at " + datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M")


def waiting(evening):
    return evening.keeper.waiting_news(str(evening.dir))


def dead_pid():
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


def test_replay_of_2026_12_29(evening):
    def clock(text):
        return datetime.strptime(f"2026-12-29 {text}", "%Y-%m-%d %H:%M").timestamp()

    (evening.dir / "timers.md").write_text("- [report] once 2026-12-29 19:52 ease: send the report\n")
    (evening.dir / "watcher.pid").write_text(f"{dead_pid()}\n")
    evening.list(evening.worker(status="busy"))
    evening.keeper.watcher.poll_once(str(evening.dir), set(), clock("19:01"))
    evening.pilot["status"] = "idle"
    evening.list(evening.worker())
    for session_id in (WORKER, PILOT):
        evening.cut(session_id, resets_at=int(clock("19:50")))

    commands, landed, taken = [], [], []
    for minute in range(90):
        now = clock("19:02") + 60 * minute
        time_of_run = datetime.fromtimestamp(now).strftime("%H:%M")
        assert evening.run(now) == 0
        landed += [(time_of_run, line) for line in evening.inbox()]
        for command in evening.commands():
            commands.append((time_of_run, command[0] if command[0] == "-p" else command))
            if command[0] == "-p":
                taken += take(evening, f"wake-{minute}")
                end_turn(evening, f"wake-{minute}", now + 20)
    assert commands == [("19:50", STOP), ("19:50", WAIT), ("19:50", resume(evening)), ("19:52", "-p")]
    line = "timer [report] fired at 2026-12-29 19:52"
    assert (landed, taken) == ([("19:52", line)], [line])
    assert not (evening.dir / "inbox.taken").exists()


def test_a_timer_due_after_the_window_was_closed_reaches_one_new_pilot(evening):
    evening.rest()
    assert at(evening, -3, -2) == []
    close(evening)
    assert at(evening, -1) == []
    assert at(evening, 0) == [START]
    assert (session(evening), running(evening)) == (FIRST, [FIRST])
    assert take(evening, "first") == [fired(RESET)]
    end_turn(evening, "first", RESET + 20)
    assert at(evening, *range(1, 20)) == []
    assert waiting(evening) == []


def cut_after_take(evening, start, kind, resets_at):
    """A turn takes the due timer line, starts the pilot's watcher and is cut, which leaves the pilot listed busy."""
    evening.rest()
    command, = at(evening, 0, 1)
    assert command[0] == "-p"
    line = fired(RESET + 60)
    assert take(evening, "cut") == [line]
    process = start_watcher(evening, start)
    update(evening, PILOT, status="busy")
    assert at(evening, 2) == []
    evening.cut(PILOT, kind, resets_at)  # no Stop hook runs
    assert (evening.inbox(), waiting(evening)) == ([], [line])
    return line, process


def test_news_of_a_turn_cut_right_after_take_is_taken_again_and_cleared(evening, start):
    line, process = cut_after_take(evening, start, "five_hour", RESET + 1200)
    assert at(evening, *range(3, 20)) == []
    command, = at(evening, 20)
    assert command[0] == "-p"
    assert take(evening, "again") == [line]
    assert at(evening, *range(21, 28)) == []  # still in that turn
    end_turn(evening, "again", RESET + 1680)
    assert waiting(evening) == []
    assert at(evening, *range(28, 40)) == []
    assert process.poll() is None


def test_news_of_a_turn_a_fable_only_limit_cut_after_take_goes_to_one_opus_pilot(evening, start):
    line, process = cut_after_take(evening, start, "seven_day_overage_included", RESET + 86400)
    assert at(evening, 3, 4, 5) == []  # within 5 minutes of the last wake
    assert process.poll() is None
    assert at(evening, 6) == [OPUS]
    assert take(evening, "first") == [line]
    end_turn(evening, "first", RESET + 380)
    assert waiting(evening) == []
    assert at(evening, *range(7, 20)) == []


def test_after_a_mac_restart_the_work_goes_on(evening, start):
    evening.rest()
    (evening.dir / "orders.md").write_text(ORDERS + "- [search] ease: build the search\n")
    boot = RESET + 600
    # Before the restart the login worker works, and a limit has cut the search worker until 10 minutes after the
    # boot. The timer comes due while the Mac is off.
    (evening.config / "projects" / "x" / f"{WORKER}.jsonl").unlink()
    evening.cut(OTHER, resets_at=boot + 600)
    search = evening.worker(OTHER, name="pilot-search")
    evening.list(evening.worker(status="busy"), search)
    evening.keeper.watcher.poll_once(str(evening.dir), set(), RESET - 600)
    assert evening.inbox() == []

    # As listed on 2026-12-30 after a forced restart: workers `failed` with no status or pid, and no pilot.
    sessions = [evening.worker(state="failed"), {**search, "state": "failed"}]
    for listed in sessions:
        del listed["status"], listed["pid"]
    (evening.config / "agents.json").write_text(json.dumps(sessions))
    other = start("-c", "import time; time.sleep(60)")
    (evening.dir / "watcher.pid").write_text(f"{other.pid}\n")

    assert at(evening, 10) == []
    assert at(evening, 11) == [START]
    news = [f"session pilot-login ({WORKER}) is failed", fired(boot + 60)]
    assert take(evening, "first") == news
    end_turn(evening, "first", boot + 80)
    assert at(evening, *range(12, 20)) == []
    assert at(evening, 20) == [resume(evening, OTHER)]
    assert at(evening, *range(21, 40)) == []
    assert waiting(evening) == []
    assert running(evening) == [OTHER, FIRST]
