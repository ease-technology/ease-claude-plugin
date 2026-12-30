import json
import re
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

from conftest import git_repo

GUARD = Path(__file__).resolve().parent.parent / "pilot" / "guard.py"
KEEPER = GUARD.parent / "keeper.py"
PILOT_SKILL = GUARD.parent.parent / "skills" / "pilot" / "SKILL.md"


@pytest.fixture
def repo(tmp_path):
    """A git repo at work/app on `main`, in a workspace at work/ whose shared branches are main, dev and develop."""
    path = tmp_path / "work" / "app"
    git_repo(path)
    config = {
        "workspaces": [
            {
                "name": "test",
                "path": str(tmp_path / "work"),
                "config_dir": str(tmp_path / "cfg"),
                "shared_branches": ["main", "dev", "develop"],
            }
        ],
        "prod_markers": ["asado-prod", "prod-db.example.com"],
        "blocked_tools": ["mcp__slack__*"],
    }
    (tmp_path / "workspaces.json").write_text(json.dumps(config))
    return path


def switch(repo, branch):
    subprocess.run(["git", "switch", "-c", branch], cwd=repo, check=True, capture_output=True)


def run_guard(repo, event, *extra):
    args = [sys.executable, str(GUARD), "--config", str(repo.parent.parent / "workspaces.json"), *extra]
    return subprocess.run(args, input=json.dumps(event), capture_output=True, text=True)


def guard(repo, command, cwd=None, own_prefix=None, approvals=None, allow_pilot=False):
    extra = []
    if allow_pilot:
        extra += ["--allow-pilot-commands"]
    if own_prefix:
        extra += ["--own-prefix", own_prefix]
    if approvals:
        extra += ["--approvals", str(approvals)]
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd or repo)}
    return run_guard(repo, event, *extra)


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge 3",
        "gh pr comment 3 --body hi",
        "gh pr review 3 --approve",
        "gh issue comment 7 --body hi",
        "gh api -X POST repos/o/r/issues/1/comments -f body=hi",
        "gh api -XPATCH repos/o/r/pulls/comments/5 -f body=hi",
        "gh api --method PUT repos/o/r/pulls/1/merge",
        "gh api --method=DELETE repos/o/r/pulls/1/reviews/2",
        "gh api repos/o/r/issues/1/comments -f body=hi",
        "gh api repos/o/r/issues/1/comments -F body=@x",
        "gh api repos/o/r/issues/1/comments --input file.json",
        "git merge feature",
        "git push origin -f",
        "git push --force origin feature",
        "git push --force-with-lease origin feature",
        "git push --force-with-lease=feature:abc origin feature",
        "git push origin +feature",
        "git push --delete origin feature",
        "git push -d origin feature",
        "git push origin :feature",
        "git push origin feature:main",
        "git push origin dev",
        "git push",
        "git push origin",
        "git branch -D feature",
        "git branch --delete --force feature",
        "psql -h asado-prod -U me",
        "pg_dump postgresql://me@prod-db.example.com/db",
        "mysql --host=prod-db.example.com",
        "mongosh mongodb://asado-prod/db",
        "cloud-sql-proxy proper-base:us-west1:asado-prod",
        "cd app && git push -f",
        "GH_TOKEN=x gh pr merge 3",
        "env GH_TOKEN=x gh pr merge 3",
        "env -i HOME=/h git push -f",
        'git push origin "main"',
        "echo ok; git push origin main",
        "git status | gh pr merge 3",
        "git status & git push -f",
    ],
)
def test_blocks_ask_juan_actions(repo, command):
    cwd = repo.parent if command.startswith("cd app") else repo
    result = guard(repo, command, cwd=cwd)
    assert result.returncode == 2, result.stderr
    assert result.stderr.startswith("ASK JUAN:")
    assert result.stderr.count("\n") == 1
    assert "Log the exact action as an ASK JUAN entry in your decisions file and do not retry it." in result.stderr


@pytest.mark.parametrize("command", ["git branch -D other", "git branch -df other", "git branch -Df other"])
def test_blocks_branch_delete_outside_own_prefix(repo, command):
    result = guard(repo, command, own_prefix="ease/run-1")
    assert result.returncode == 2
    assert result.stderr.startswith("ASK JUAN:")


@pytest.mark.parametrize(
    "command",
    [
        "git push -u origin my-branch",
        "gh pr create --title x --body y",
        "gh pr view 3",
        "gh api repos/o/r/pulls/1/comments",
        "gh api repos/o/r/pulls/1",
        "psql -h localhost -U me",
        "git status && git log --oneline",
        "git log 2>&1 | cat",
    ],
)
def test_allows_other_commands(repo, command):
    result = guard(repo, command)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


@pytest.mark.parametrize("command", ["git push", "git merge main", "git push origin HEAD"])
def test_allows_push_and_merge_on_a_non_shared_branch(repo, command):
    switch(repo, "my-branch")
    result = guard(repo, command)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("command", ["git branch -D ease/run-1-task", "git branch -df ease/run-1-task"])
def test_allows_branch_delete_with_own_prefix(repo, command):
    result = guard(repo, command, own_prefix="ease/run-1")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "command, code",
    [("git push origin HEAD:main", 2), ("git push origin main", 2), ("git push -u origin feature", 0)],
)
def test_worktree_outside_the_workspace_counts_as_its_main_repo(repo, tmp_path, command, code):
    worktree = tmp_path / "elsewhere" / "app-feature"
    subprocess.run(["git", "worktree", "add", "-b", "feature", str(worktree)], cwd=repo, check=True, capture_output=True)
    result = guard(repo, command, cwd=worktree)
    assert result.returncode == code, result.stderr


def test_shared_branches_cover_every_repo_under_the_workspace(repo, tmp_path):
    other = tmp_path / "work" / "other"
    git_repo(other)
    assert guard(repo, "git push origin develop").returncode == 2
    assert guard(repo, "git push origin develop", cwd=other).returncode == 2


def test_shared_branches_do_not_apply_outside_every_workspace(repo, tmp_path):
    outside = tmp_path / "outside" / "x"
    git_repo(outside)
    result = guard(repo, "git push origin develop", cwd=outside)
    assert result.returncode == 0, result.stderr


def test_allows_push_outside_a_git_repo(repo, tmp_path):
    result = guard(repo, "git push", cwd=tmp_path)
    assert result.returncode == 0, result.stderr


def test_lets_unparseable_command_through_with_a_note(repo):
    result = guard(repo, 'git push origin "main')
    assert result.returncode == 0
    assert result.stderr.startswith("guard:")


def test_missing_config_asks_juan(repo, tmp_path):
    args = [sys.executable, str(GUARD), "--config", str(tmp_path / "missing.json")]
    event = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": str(repo)}
    result = subprocess.run(args, input=json.dumps(event), capture_output=True, text=True)
    assert result.returncode == 2
    assert result.stderr.startswith("ASK JUAN: guard error")
    assert result.stderr.count("\n") == 1


def test_error_inside_a_check_asks_juan_and_never_exits_1(repo):
    config = repo.parent.parent / "workspaces.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "prod_markers": 5}))
    result = guard(repo, "psql -h asado-prod")
    assert result.returncode != 1
    assert result.returncode == 2
    assert result.stderr.startswith("ASK JUAN: guard error")


def test_ignores_other_tools(repo):
    result = run_guard(repo, {"tool_name": "Read", "tool_input": {"file_path": "/x"}, "cwd": str(repo)})
    assert result.returncode == 0


def test_blocks_tools_matching_blocked_tools(repo):
    result = run_guard(repo, {"tool_name": "mcp__slack__send_message", "tool_input": {}, "cwd": str(repo)})
    assert result.returncode == 2
    assert result.stderr.startswith("ASK JUAN: mcp__slack__send_message")
    assert result.stderr.count("\n") == 1


def test_allows_tools_not_in_blocked_tools(repo):
    result = run_guard(repo, {"tool_name": "mcp__jira__get_issue", "tool_input": {}, "cwd": str(repo)})
    assert result.returncode == 0, result.stderr


def test_approval_lets_the_exact_command_through_once(repo, tmp_path):
    approvals = tmp_path / "approvals.json"
    approvals.write_text(json.dumps(["gh pr merge 3", "gh pr merge 4"]))
    assert guard(repo, "gh pr merge 3", approvals=approvals).returncode == 0
    assert json.loads(approvals.read_text()) == ["gh pr merge 4"]
    assert guard(repo, "gh pr merge 3", approvals=approvals).returncode == 2


def test_approval_does_not_cover_a_different_command(repo, tmp_path):
    approvals = tmp_path / "approvals.json"
    approvals.write_text(json.dumps(["gh pr merge 3"]))
    result = guard(repo, "gh pr merge 5", approvals=approvals)
    assert result.returncode == 2
    assert json.loads(approvals.read_text()) == ["gh pr merge 3"]


@pytest.mark.parametrize("content", [None, ""])
def test_missing_or_empty_approvals_file_approves_nothing(repo, tmp_path, content):
    approvals = tmp_path / "approvals.json"
    if content is not None:
        approvals.write_text(content)
    assert guard(repo, "gh pr merge 3", approvals=approvals).returncode == 2


@pytest.mark.parametrize("content", ["{bad", '{"a": 1}'])
def test_malformed_approvals_file_approves_nothing_and_is_left_alone(repo, tmp_path, content):
    approvals = tmp_path / "approvals.json"
    approvals.write_text(content)
    result = guard(repo, "gh pr merge 3", approvals=approvals)
    assert result.returncode == 2
    lines = result.stderr.splitlines()
    assert lines[0].startswith("guard:")
    assert any(line.startswith("ASK JUAN:") for line in lines[1:])
    assert approvals.read_text() == content


PILOT_ALLOW = {
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "allow",
        "permissionDecisionReason": "pilot stop, wake, worker start or keeper on/off",
    }
}
CLEAN_ENV = 'env -i HOME="$HOME" PATH="$PATH" USER="$USER" LOGNAME="$LOGNAME"'
WAKE = f'cd /tmp && {CLEAN_ENV} CLAUDE_CONFIG_DIR=/Users/j/.claude-ease claude --bg --resume 0b9f3c2e-1d4a-4f6b-9c8d-7e5a3b2c1d0f "go on && stop"'
WORKER_FLAGS = "--permission-mode auto --disallowedTools AskUserQuestion --settings ~/ease/.ease-context/pilot/worker-settings.json"


def worker_start(
    name="pilot-add-login",
    flags=WORKER_FLAGS,
    env=CLEAN_ENV,
    model="--model opus",
    prompt='"/ease:autopilot add login"',
):
    return f"cd ~/join-souk && {env} CLAUDE_CONFIG_DIR=/Users/j/.claude-souk claude --bg -n {name} {flags} {model} {prompt}"


def keeper(path=KEEPER, folder="~/ease/.ease-context/pilot", command="on"):
    return f'python3 "{path}" --dir {folder} {command}'


PILOT_COMMANDS = [
    keeper(command="on"),
    keeper(command="off"),
    keeper(PILOT_SKILL.parent / ".." / ".." / "pilot" / "keeper.py"),
    "claude stop abc",
    "CLAUDE_CONFIG_DIR=~/.claude-souk claude stop abc",
    WAKE,
    worker_start(model="--model opus"),
    worker_start(model="--model fable"),
    worker_start("pilot-add-login-2", prompt='"/ease:autopilot add login\nContinue from /x/handoffs/add-login.md"'),
    worker_start(prompt='"/ease:load-context souk\n/ease:autopilot add login\n  - [ ] test data on the accounts of everyone at joinsouk.com\nContext: the Souk app, repo souk"'),
]


@pytest.mark.parametrize("command", PILOT_COMMANDS)
def test_allows_pilot_commands_with_the_flag(repo, command):
    result = guard(repo, command, allow_pilot=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == PILOT_ALLOW
    assert result.stderr == ""


def test_allows_the_keeper_commands_as_the_skill_writes_them(repo):
    blocks = re.findall(r"^ *```bash\n(.*?)^ *```$", PILOT_SKILL.read_text(), re.DOTALL | re.MULTILINE)
    commands = [dedent(block).strip() for block in blocks if "keeper.py" in block]
    assert [command.split()[-1] for command in commands] == ["on", "off"]
    for command in commands:
        result = guard(repo, command.replace("<skill base dir>", str(PILOT_SKILL.parent)), allow_pilot=True)
        assert result.returncode == 0
        assert json.loads(result.stdout) == PILOT_ALLOW


def test_does_not_block_the_wait_for_the_keepers_hand_over(repo):
    [command] = [line.strip() for line in PILOT_SKILL.read_text().splitlines() if line.strip().startswith("for i in $(seq")]
    result = guard(repo, command, allow_pilot=True)
    assert (result.returncode, result.stderr) == (0, "")


@pytest.mark.parametrize("model", ["fable", "opus"])
def test_allows_the_start_command_the_pilot_skill_gives(repo, model):
    blocks = re.findall(r"^ *```bash\n(.*?)^ *```$", PILOT_SKILL.read_text(), re.DOTALL | re.MULTILINE)
    [command] = [
        dedent(block)
        for block in blocks
        if block.lstrip().startswith("cd <path> && env -i") and "claude --bg -n pilot-<slug>" in block
    ]
    for placeholder, value in {
        "<path>": "~/join-souk",
        "<config_dir>": "/Users/j/.claude-souk",
        "<slug>": "add-login",
        "<project>": "souk",
        "<goal>": "add login",
        "<checklist lines>": "  - [ ] test data on the accounts of everyone at joinsouk.com",
        "<starting context>": "Context: the Souk app, repo souk",
        "<fable|opus>": model,
    }.items():
        assert placeholder in command, placeholder
        command = command.replace(placeholder, value)
    assert not re.search(r"<[^>]*>", command), command
    result = guard(repo, command, allow_pilot=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == PILOT_ALLOW


@pytest.mark.parametrize("command", PILOT_COMMANDS)
def test_pilot_commands_get_no_allow_without_the_flag(repo, command):
    result = guard(repo, command)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize(
    "command",
    [
        worker_start("add-login"),
        worker_start(flags=WORKER_FLAGS + " --remote-control x"),
        worker_start(flags=WORKER_FLAGS.replace("~/ease/.ease-context/pilot/worker-settings.json", "/tmp/s.json")),
        worker_start(env=""),
        worker_start(flags=WORKER_FLAGS + " --dangerously-skip-permissions"),
        WAKE.replace("--resume", "--fork-session --resume"),
        "claude stop a b",
        "claude stop a; rm -rf x",
        "cd /tmp",
        "claude stop abc>/tmp/x",
        WAKE.replace('"go on && stop"', '"$(rm -rf x)"'),
        WAKE.replace('"go on && stop"', "--dangerously-skip-permissions"),
        'claude stop "abc',
        worker_start(prompt="{go,--dangerously-skip-permissions}"),
        worker_start(prompt="go*"),
        WAKE.replace('"go on && stop"', "{go,--dangerously-skip-permissions}"),
        WAKE.replace('"go on && stop"', "go?"),
        "claude stop {a,b}",
        "claude stop [ab]",
        "claude stop #abc",
        "CLAUDE_CONFIG_DIR=/a " + WAKE.split("&& ", 1)[1],
        WAKE.replace("CLAUDE_CONFIG_DIR=/Users/j/.claude-ease", "CLAUDE_CONFIG_DIR=~/.claude-ease"),
        worker_start().replace("CLAUDE_CONFIG_DIR=/Users/j/.claude-souk", "CLAUDE_CONFIG_DIR=~/.claude-souk"),
        worker_start(model=""),
        worker_start(model="--model sonnet"),
        worker_start(flags="--model opus " + WORKER_FLAGS, model=""),
        worker_start(model="", prompt='"/ease:autopilot add login" --model opus'),
        WAKE.replace('"go on && stop"', '--model opus "go on && stop"'),
        keeper("/tmp/keeper.py"),
        keeper(GUARD.parent / "watcher.py"),
        keeper("pilot/keeper.py"),
        keeper("$HOME/keeper.py"),
        keeper(folder="/tmp/pilot"),
        keeper(command="run"),
        keeper(command="--label x on"),
        keeper(command="--installed /tmp/x.json on"),
        keeper(command="on off"),
        keeper(command="on > /tmp/x"),
        keeper(command="on 2>&1"),
        keeper(command="on; rm -rf x"),
        "PATH=/tmp " + keeper(),
    ],
)
def test_no_allow_for_other_commands(repo, command):
    result = guard(repo, command, allow_pilot=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("command", ["claude stop 'a*'", 'claude stop "{a,b}"', "claude stop a\\*"])
def test_quoted_or_escaped_glob_characters_are_allowed(repo, command):
    result = guard(repo, command, allow_pilot=True)
    assert json.loads(result.stdout) == PILOT_ALLOW


def test_pilot_flag_still_blocks_ask_juan_actions(repo):
    result = guard(repo, "git push origin main", allow_pilot=True)
    assert result.returncode == 2
    assert result.stderr.startswith("ASK JUAN:")
    assert result.stdout == ""
