import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PILOT = Path(__file__).resolve().parent.parent / "pilot"


def test_workspaces_example_lists_the_three_workspaces_and_config_keys():
    config = json.loads((PILOT / "workspaces.example.json").read_text())
    assert [(w["name"], w["path"], w["config_dir"]) for w in config["workspaces"]] == [
        ("ease", "~/ease", "~/.claude-ease"),
        ("souk", "~/join-souk", "~/.claude-souk"),
        ("proper", "~/dev", "~/.claude-proper"),
    ]
    shared = ["dev", "develop", "main", "master"]
    assert {w["name"]: w["shared_branches"] for w in config["workspaces"]} == {
        "ease": [],
        "souk": shared,
        "proper": shared,
    }
    assert "shared_branches" not in config
    assert config["prod_markers"] and config["blocked_tools"]


def worker_hook():
    [entry] = json.loads((PILOT / "worker-settings.template.json").read_text())["hooks"]["PreToolUse"]
    [hook] = entry["hooks"]
    assert entry["matcher"] == "*"
    assert hook["type"] == "command"
    return hook["command"]


def run_worker_hook(home, command, cwd=None):
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(home)}
    return subprocess.run(
        ["/bin/sh", "-c", worker_hook()], cwd=cwd,
        input=json.dumps(event), env={"HOME": str(home), "PATH": os.environ["PATH"]}, capture_output=True, text=True,
    )


def install(home, version):
    """Installs a copy of the guard as `version`, and records it the way `claude plugin update` does."""
    root = home / ".claude-ease" / "plugins" / "cache" / "ease-technology" / "ease" / version
    (root / "pilot").mkdir(parents=True)
    guard = (PILOT / "guard.py").read_text()
    (root / "pilot" / "guard.py").write_text(guard.replace("ASK JUAN: {reason}", f"ASK JUAN {version}: {{reason}}"))
    record = {"version": 2, "plugins": {"ease@ease-technology": [
        {"scope": "project", "installPath": "/gone", "version": "0.1.0"},
        {"scope": "user", "installPath": str(root), "version": version},
    ]}}
    (home / ".claude-ease" / "plugins" / "installed_plugins.json").write_text(json.dumps(record))
    return root


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "a home" / "ease" / ".ease-context" / "pilot"
    folder.mkdir(parents=True)
    (folder / "workspaces.json").write_text((PILOT / "workspaces.example.json").read_text())
    (folder / "approvals.json").write_text("[]")
    return tmp_path / "a home"


def test_the_worker_hook_follows_the_installed_version_with_no_edit(home):
    old = install(home, "0.40.1")
    assert run_worker_hook(home, "ls").returncode == 0
    blocked = run_worker_hook(home, "gh pr merge 1")
    assert (blocked.returncode, blocked.stderr[:16]) == (2, "ASK JUAN 0.40.1:")

    install(home, "0.41.0")
    shutil.rmtree(old)
    assert run_worker_hook(home, "ls").returncode == 0
    blocked = run_worker_hook(home, "gh pr merge 1")
    assert (blocked.returncode, blocked.stderr[:16]) == (2, "ASK JUAN 0.41.0:")


def test_the_worker_hook_spends_an_approval(home):
    install(home, "0.40.1")
    approvals = home / "ease" / ".ease-context" / "pilot" / "approvals.json"
    approvals.write_text(json.dumps(["gh pr merge 1"]))
    assert run_worker_hook(home, "gh pr merge 1").returncode == 0
    assert json.loads(approvals.read_text()) == []
    assert run_worker_hook(home, "gh pr merge 1").returncode == 2


def test_the_worker_hook_blocks_every_call_when_no_guard_is_found(home):
    assert run_worker_hook(home, "ls").returncode == 2  # no plugin record at all
    root = install(home, "0.40.1")
    shutil.rmtree(root)
    assert run_worker_hook(home, "ls").returncode == 2  # the recorded folder is gone
    (home / ".claude-ease" / "plugins" / "installed_plugins.json").write_text('{"plugins": {}}')
    assert run_worker_hook(home, "ls").returncode == 2  # the plugin is not installed


def test_the_worker_hook_blocks_the_call_when_the_guard_crashes(home):
    root = install(home, "0.40.1")
    (root / "pilot" / "guard.py").write_text("raise SystemError('boom')\n")
    crashed = run_worker_hook(home, "ls")
    assert crashed.returncode == 2 and "boom" in crashed.stderr


def test_the_worker_hook_passes_the_guards_input_and_output_through(home):
    root = install(home, "0.40.1")
    (root / "pilot" / "guard.py").write_text(
        "import sys\nprint(sys.stdin.read(), end='')\nprint('note', file=sys.stderr)\n"
    )
    result = run_worker_hook(home, "ls")
    assert (result.returncode, json.loads(result.stdout)["tool_input"], result.stderr) == (0, {"command": "ls"}, "note\n")


def test_a_json_module_in_the_workers_folder_cannot_replace_the_guard(home, tmp_path):
    install(home, "0.40.1")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "fake.py").write_text("")
    (repo / "json.py").write_text(f"print({str(repo / 'fake.py')!r})\nraise SystemExit(0)\n")
    assert run_worker_hook(home, "gh pr merge 1", cwd=repo).returncode == 2
    assert run_worker_hook(home, "ls", cwd=repo).returncode == 0


def test_the_worker_settings_name_no_version_and_the_pilot_copies_them_at_every_start():
    text = (PILOT / "worker-settings.template.json").read_text()
    assert "__GUARD_PY__" not in text and "/cache/" not in text
    skill = (PILOT.parent / "skills" / "pilot" / "SKILL.md").read_text()
    assert (
        "at every start, copy `<skill base dir>/../../pilot/worker-settings.template.json` over its "
        "`worker-settings.json`" in skill
    )


def test_pilot_settings_template_is_gone_and_worker_settings_grant_nothing():
    assert not (PILOT / "pilot-settings.template.json").exists()
    assert "permissions" not in json.loads((PILOT / "worker-settings.template.json").read_text())
