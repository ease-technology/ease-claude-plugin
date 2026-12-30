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
# $CLAUDE_CONFIG_DIR/agents.json, where a stop marks its session stopped with no pid and a wake marks it busy with one.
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
answers = json.loads((folder / "answers.json").read_text())
texts = answers.get(kind) or [defaults.get(kind, "")]
if len(texts) > 1:
    answers[kind] = texts[1:]
    (folder / "answers.json").write_text(json.dumps(answers))
text = texts[0]
if kind == "prompt":
    print("Warning: sign in again soon", file=sys.stderr)
print(text, flush=True)
if text.startswith("hang "):
    time.sleep(30)
for session in sessions:
    if kind == "stop" and session["id"] == args[1]:
        session.update(state="stopped", status=None, pid=None)
    if kind == "resume" and "woke session " + session["id"] in text:
        session.update(state="working", status="busy", pid=5151)
if kind in ("stop", "resume"):
    listing.write_text(json.dumps(sessions))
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


def test_off_exits_1_with_one_line_when_the_agent_is_still_loaded(setup):
    setup.keeper("on")
    (setup.bin / "stuck").touch()
    result = setup.keeper("off")
    assert result.returncode == 1
    assert result.stderr.startswith(f"keeper: {LABEL} is still loaded")
    assert result.stderr.count("\n") == 1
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
        "not_busy": 0, "no_watcher": 0, "wake": None,
    }
    assert after == before
    evening.run(RESET + 600)
    assert evening.commands() == []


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
    assert subprocess.run(watcher, capture_output=True, text=True, timeout=30).stdout == line + "\n"
    assert evening.inbox() == [line]


@pytest.mark.parametrize("script, suffix", [("other.py", ""), ("watcher.py", "-2")])
def test_a_watcher_pid_of_another_process_counts_as_no_watcher(evening, start, script, suffix):
    evening.rest()
    other = start("-c", "import time; time.sleep(60)", script, "--dir", f"{evening.dir}{suffix}")
    (evening.dir / "watcher.pid").write_text(f"{other.pid}\n")
    evening.run()
    evening.run(RESET + 60)
    assert len(evening.inbox()) == 1


def test_a_running_watcher_gives_no_keeper_poll_and_a_dead_one_does(evening, start):
    evening.rest()
    timers = evening.dir / "timers.md"
    text = timers.read_text()
    timers.unlink()
    process = start(str(KEEPER.parent / "watcher.py"), "--dir", str(evening.dir))
    deadline = time.time() + 30
    while not (evening.dir / "watcher-state.json").exists() and time.time() < deadline:
        time.sleep(0.05)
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


def answer(evening, minute, **more):
    """Write the pilot's last assistant line, `minute` minutes after RESET, in the transcript's own time format."""
    at = datetime.fromtimestamp(RESET + 60 * minute, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    line = {"type": "assistant", "timestamp": at, **more}
    (evening.config / "projects" / "x" / f"{PILOT}.jsonl").write_text(json.dumps(line) + "\n")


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


def test_a_wake_the_pilot_answered_is_completed(news):
    assert wakes(news, 0, 1) == [1]
    answer(news, 2)
    assert wakes(news, 6) == [6]
    assert news.record()["wake"]["completed"] == 1
    # No answer since the second wake.
    assert wakes(news, 11) == [11]
    assert news.record()["wake"]["completed"] == 1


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


@pytest.mark.parametrize("line, completed", [("another line", 0), (NEWS, 0), (None, 2)])
def test_a_new_line_starts_the_completed_count_again(news, line, completed):
    keeper = {"wake": {"session": PILOT, "lines": [NEWS], "tried_at": RESET, "sent": True, "completed": 1,
                       "fresh": True, "quiet": True}}
    (news.dir / "keeper.json").write_text(json.dumps(keeper))
    answer(news, 1)
    # A take that moves the known line to inbox.taken brings no new line.
    (news.dir / "inbox.txt").rename(news.dir / "inbox.taken")
    if line:
        (news.dir / "inbox.txt").write_text(line + "\n")
    assert wakes(news, 4, 5) == [5]
    record = news.record()["wake"]
    assert (record["completed"], record["fresh"], record["quiet"]) == (completed, not line, not line)


def test_another_pilot_starts_a_new_record(news):
    assert wakes(news, 0, 1) == [1]
    news.pilot = news.worker(OTHER, kind="interactive", pid=4343)
    news.list()
    (news.dir / "pilot.session").write_text(OTHER + "\n")
    news.run(RESET + 120)
    call, = news.commands()
    assert "uds:/tmp/cc-socks/4343.sock" in call[1]
    assert news.record()["wake"]["session"] == OTHER
