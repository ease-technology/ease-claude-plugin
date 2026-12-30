import importlib.util
import json
import os
import plistlib
import signal
import subprocess
import sys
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


@pytest.mark.parametrize("content", [None, "", "99999999-9999-9999-9999-999999999999\n"])
def test_run_is_silent_and_changes_nothing(setup, content):
    if content is not None:
        (setup.dir / "pilot.session").write_text(content)
    before = sorted(setup.dir.iterdir())
    result = setup.keeper("run")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert sorted(setup.dir.iterdir()) == before


def test_sigterm_kills_the_command_in_flight(setup, monkeypatch):
    spec = importlib.util.spec_from_file_location("keeper", KEEPER)
    keeper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(keeper)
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
