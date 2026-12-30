"""Every skill's SKILL.md has frontmatter the plugin loader can read."""
import json
import os
import pathlib
import re
import shlex
import subprocess

from pilot import keeper, outbox

SKILLS = pathlib.Path(__file__).parent.parent / "skills"
INSTRUCTIONS = SKILLS.parent / "pilot" / "instructions.md"
README = SKILLS.parent / "README.md"
GUARD_HOOK = (
    'command: python3 "${CLAUDE_PLUGIN_ROOT}/pilot/guard.py" --config ~/ease/.ease-context/pilot/workspaces.json'
    " --allow-pilot-commands"
)
OUTBOX_HOOKS = [
    f'command: python3 "${{CLAUDE_PLUGIN_ROOT}}/pilot/outbox.py" --dir ~/ease/.ease-context/pilot {check}'
    for check in ("push-check", "push-result", "prompt-check", "display-check", "stop-check")
]


def frontmatter(path):
    """The lines between the opening and closing `---` of a SKILL.md."""
    lines = path.read_text().splitlines()
    assert lines and lines[0] == "---", f"{path} does not start with ---"
    assert "---" in lines[1:], f"{path} has no closing ---"
    return lines[1 : lines.index("---", 1)]


def field(lines, key):
    """The value of the `key:` line, or None when there is none."""
    for line in lines:
        if line.startswith(f"{key}:"):
            return line[len(key) + 1 :].strip()
    return None


def test_every_skill_has_name_and_description():
    paths = sorted(SKILLS.glob("*/SKILL.md"))
    assert paths, "no skills found"
    for path in paths:
        lines = frontmatter(path)
        assert field(lines, "name") == path.parent.name, path
        assert field(lines, "description"), f"{path} has an empty description"


def test_worker_agent_runs_on_opus_and_the_others_inherit():
    models = {path.stem: field(frontmatter(path), "model") for path in (SKILLS.parent / "agents").glob("*.md")}
    assert models == {
        "worker": "opus",
        "interviewer": "inherit",
        "planner": "inherit",
        "reviewer": "inherit",
        "thread-judge": "inherit",
    }


def test_autopilot_skill_names_its_rules():
    text = (SKILLS / "autopilot" / "SKILL.md").read_text()
    for term in (
        "jev-opinion",
        "--by autopilot",
        "ASK JUAN",
        "CLAUDE_CODE_SESSION_ID",
        "cache_read_input_tokens",
        "350,000",
        "Order: handed off",
        "Handoff: <absolute path>",
        "Continue from <path>",
        "**heavy: started <command>",
        "**heavy: stopped <command>",
        "**answered: ASK JUAN <n>.**",
        "run its `Run:` command exactly as written, alone, as one Bash call",
        "draft it with `/ease:message`",
        "/ease:autopilot stop",
        "Order: taken over by Juan",
        "**taken over by Juan.**",
        "claude attach <id>",
        "no longer decides for him or asks Jev",
        "When the argument is `stop`, skip Start and follow [Stop](#stop).",
        "answer in one line, `There is no autopilot to stop.`, and change nothing",
        "What only Juan can do, such as sending a draft, signing in or creating a key, is an ASK JUAN entry too",
        "plain words that make sense read on their own, and never ask the same thing twice",
        "A job you leave running, such as a backfill or a deploy, stays watched",
    ):
        assert term in text, term
    decisions = text.split("## The decisions file")[1].split("\n## ")[0]
    for term in (
        "# Autopilot: <the order> (session <id>)",
        "$CLAUDE_CODE_SESSION_ID",
        "(session <id>, <id>)",
        "**taken over by Juan.**",
        "An ASK JUAN entry is its `<n>. **ASK JUAN: <the exact action>.**` line, then one line each for `What:`",
        "`Found:` or `Built:` (what you found, or what you built), `Yes:` (what a yes does) and `No:` (what a no does)",
        "the `Run:` line with the exact command or click when there is one, and the question last",
    ):
        assert term in decisions, term
    example = decisions[decisions.index("2. **ASK JUAN: <the exact action>.**") :].splitlines()[:7]
    assert [line.split(":")[0].strip() for line in example[1:6]] == ["What", "Found", "Yes", "No", "Run"]
    assert example[6] == "   <The question>?"


def hook_events(lines):
    """The hooks block of a frontmatter, as {event: the lines under it}."""
    events, event = {}, None
    for line in lines[lines.index("hooks:") + 1 :]:
        if not line.startswith(" "):
            break
        if re.fullmatch(r"  \w+:", line):
            event = line.strip().rstrip(":")
            events[event] = []
        else:
            events[event].append(line)
    return {event: "\n".join(body) for event, body in events.items()}


def test_pilot_skill_registers_the_five_outbox_hooks():
    events = hook_events(frontmatter(SKILLS / "pilot" / "SKILL.md"))
    assert list(events) == ["PreToolUse", "PostToolUse", "UserPromptSubmit", "MessageDisplay", "Stop"]
    command = 'command: python3 "${CLAUDE_PLUGIN_ROOT}/pilot/outbox.py" --dir ~/ease/.ease-context/pilot'
    on_push = '    - matcher: "PushNotification"\n      hooks:\n        - type: command\n          {command} {check}'
    on_every = "    - hooks:\n        - type: command\n          {command} {check}"
    assert on_push.format(command=command, check="push-check") in events["PreToolUse"]
    assert events["PostToolUse"] == on_push.format(command=command, check="push-result")
    assert events["UserPromptSubmit"] == on_every.format(command=command, check="prompt-check")
    assert events["MessageDisplay"] == on_every.format(command=command, check="display-check")
    assert events["Stop"] == on_every.format(command=command, check="stop-check")


def test_pilot_skill_names_its_rules():
    path = SKILLS / "pilot" / "SKILL.md"
    assert field(frontmatter(path), "disable-model-invocation") == "true"
    hooks = "\n".join(frontmatter(path))
    for line in (GUARD_HOOK, *OUTBOX_HOOKS, "\n  Stop:\n"):
        assert line in hooks, line
    text = path.read_text()
    for term in (
        "orders.md",
        "approvals.json",
        "pilot-*",
        "act only on `pilot-*` sessions and the sessions Juan handed over, which `orders.md` names by id, and only read every other session",
        "Take over <session>, <goal>",
        "env -i HOME=\"$HOME\" PATH=\"$PATH\" USER=\"$USER\" LOGNAME=\"$LOGNAME\" CLAUDE_CONFIG_DIR=<dir> claude --bg --resume <sessionId> \"<message>\"",
        "Never add other flags",
        "(session <sessionId>)",
        "Tell <session> <message>",
        "give back <session>",
        "never stop an interactive session",
        "Press ← or type /bg in that window, then tell me again.",
        "with the session's name and id",
        "## Talking to Juan",
        "How long is your judgment: keep it short and plain.",
        "A wake that finds nothing new sends nothing",
        "2. Re-read `~/ease/.ease-context/pilot/instructions.md` and follow it. Every wake re-reads it",
        "If it exists without `instructions.md`, copy `<skill base dir>/../../pilot/instructions.md` into it.",
        "exactly the output of `outbox.py compose`",
        "The whole entry is never in it: it comes only when Juan asks.",
        "outbox.py add --kind decision --item <n> --ref <file>#<n>",
        "run `outbox.py drop <file>#<n>` for each `answered: ASK JUAN <n>` entry",
        "Never add from a file whose title names no driven session.",
        "add each ASK JUAN entry that has no matching `answered: ASK JUAN <n>` entry",
        "`outbox.py drop --file <its decisions file>`",
        "`outbox.py list` maps each number and letter to its open question",
        'Then close each answered question with his answer in his words, as in `outbox.py close <n> --answer "<his words>"`',
        "`add` refuses that question again with `already answered: <his words>`",
        "`close <n>` alone is refused, naming the letters, when the item has several open questions.",
        "Tell me when <X> is done",
        "outbox.py add --kind result",
        "The reply still names every open question and all the news, each by its marker and order name, like `🔳 3 Login page`.",
        "A new question joins the list and is never asked alone",
        "there is no one-message-at-a-time rule",
        "News stays until a reply to a message Juan typed has shown it, and, while Remote Control is on, until it was pushed too.",
        "whether they are true, clear and enough to decide is the job of whoever writes the entry",
        "`🔳 <n>` for an open order",
        "`✅ <n>` for a closed one",
        "`🔳 8.a` and `🔳 8.b`; a letter stays until its question closes, and a lone question shows none",
        "Never start a line with digits and a dot",
        "On a turn Juan did not type, `display-check` hides everything you write",
        "fires one push at the end of the wake",
        "12. Reply as [Talking to Juan](#talking-to-juan) says. On a turn Juan typed, answer him and name every open question and all the news. On any other turn, write the output of `outbox.py compose` when a question or result is new, and nothing when none is.",
        'run `outbox.py remote-control ~/.claude-ease "$CLAUDE_CODE_SESSION_ID"`',
        "On `on`, send one PushNotification whose message is the push text",
        "On `off`, send no PushNotification: your reply is all.",
        "on an unpushed-item news line from the watcher, which means the last push was not sent: push again",
        "refuses every PushNotification while Remote Control is off",
        "records the push as sent only when the tool answered that it sent it",
        "`add` copies the entry's `What:`, `Found:` or `Built:`, `Yes:` and `No:` lines, its `Run:` line and its question",
        "send it back to its worker with [Sending a message](#sending-a-message), naming what `add` said is missing",
        "A question the pilot asks itself is an ASK JUAN entry in its own `decisions.md`",
        "Closed items, finished work Juan did not ask about, worker starts and restarts and quiet wakes send no push.",
        "These three lines are chat only, never a push.",
        "All five hooks allow everything outside the pilot session",
        "not even \"nothing new\"",
        "never say what you are about to do",
        "Show sessions",
        "--disallowedTools AskUserQuestion",
        "/ease:autopilot",
        "jev-opinion",
        "ASK JUAN",
        "/ease:pilot stop",
        "caffeinate.pid",
        "counts as order `<slug>`'s worker",
        "size unknown",
        "cache_read_input_tokens",
        "Order: handed off",
        "Order: taken over by Juan",
        "# taken over by Juan <YYYY-MM-DD HH:MM>: <line>",
        "never restarts, messages, stops or replaces that session again",
        "It is not a restart and not a handoff.",
        "Continue from <path>",
        "pilot-<slug>-<n>",
        "<original name>-<n>",
        "does not count toward the 3-restart limit",
        "within 60 seconds",
        "handoffs/pilot.md",
        'python3 "<skill base dir>/../../pilot/watcher.py" --dir ~/ease/.ease-context/pilot',
        "3. Take the inbox with `outbox.py take`",
        "News that comes during a busy wake lands in a new `inbox.txt` and ends the watcher, and the next wake handles it.",
        "survive a watcher restart",
        "A line that starts with `#` is a done or paused order",
        "A new ASK JUAN, `heavy: started` or `answered: ASK JUAN` line",
        "`heavy: stopped` is not news, and neither is any line in a file whose title names no driven session.",
        "Never kill the watcher for this: its exit would wake you.",
        "echo <sessionId> >> ~/ease/.ease-context/pilot/watcher.pause",
        "rm -f ~/ease/.ease-context/pilot/watcher.pause",
        "the `Run:` command of the entry at the item's ref, when it has one",
        "as one plain JSON string, exactly as written",
        "Never take the action yourself: only the workers' guard reads `approvals.json`",
        "first pause the watcher as [Waking](#waking) says",
        "The watcher pause and the `started a copy` rule of Sending a message apply as is.",
        "that move is from one ended state to another and is not news, so the watcher keeps running",
        "run_in_background",
        "watcher.pid",
        "kill -0",
        "done, stopped, blocked, failed, waiting or idle",
        "Moves between busy and working are not news, and neither is a move from one ended state to another, such as idle or blocked to stopped after `claude stop`.",
        "A last message's ending is its last line that starts with `Order: `, wherever that line stands in the message; a message with no such line has no ending.",
        "(a background shell command, a background subagent or a watch) with no later <task-notification> naming its task id",
        "A worker whose last message has no ending ended unfinished, and its restart counts toward the 3-restart limit.",
        "A handoff adds no outbox item and asks Juan nothing.",
        "Any other waiting, blocked or idle worker is stopped first with `claude stop <id>`, before its successor or restart starts",
        "each next wakeup is set to 1 hour (3600 seconds)",
        "The tick still starts the watcher only when none is running, then wakes.",
        "Every tick checks every open order's worker by the watcher's rule, even when the inbox is empty.",
        "A worker that is idle with nothing pending gets its successor by step 6 or its restart by step 7",
        "`session <name> (<id>) is stuck: idle on a pending wait for 15 minutes`",
        "On that wake, stop it with `claude stop` while its id is in the pause file below",
        "log it as stuck in `decisions.md`",
        "`outbox item <ref> is still unpushed after 10 minutes`",
        "A busy worker is never touched and never counts as stuck.",
        "The time since the last decisions entry is read but never acted on.",
        "import watcher; print(\"pending\" if watcher.pending(sys.argv[2], sys.argv[3]) else \"nothing pending\")' \"<skill base dir>/../../pilot\" <config_dir> <sessionId>",
        ".ease-context/handoffs/*-decisions.md",
        "**Weigh the load.**",
        "run `ps` on its process tree: `ps -A -o pid=,ppid=,rss=,%cpu=,command=`, walked from that pid",
        "Decide by judgment; no number triggers an action.",
        "send it a slow-down request with [Sending a message](#sending-a-message): `claude stop <id>`, wait 10 seconds, then the exact resume command",
        "names the lighter way, such as rerun the tests with `--maxWorkers=1`",
        "a stale `.git/index.lock`",
        "A stop is always followed at once by the resume; nothing is paused.",
        "Never stop an interactive session or any session that is not `pilot-*` or handed over in `orders.md`.",
        "Do not ask the same session again until it has a new heavy entry.",
        "with the session's name, the reason and the heavy entry it answers",
        "that no managed session noted or owns",
        "stop nothing, log it in `decisions.md`, and tell Juan in one line, once.",
        "Each request to slow down is exactly one line naming the session and the request.",
        "Unmanaged load is one line.",
        "A wake that finds nothing heavy sends nothing about resources.",
        "Starts still follow `max_workers` only.",
        "How's the computer?",
        "11. Measure your own size",
        GUARD_HOOK,
        *OUTBOX_HOOKS,
        "--allow-pilot-commands",
        "pilot.session",
        "permissionMode",
        "reads again once a second, for up to 10 seconds, before it prints `unknown`",
        "Type /rc to reach it from your phone",
        "The pilot is already running",
        "Pilot is full. Type /ease:pilot stop, then /clear, then /ease:pilot.",
        'env -i HOME="$HOME" PATH="$PATH" USER="$USER" LOGNAME="$LOGNAME" CLAUDE_CONFIG_DIR=<config_dir> claude --bg -n pilot-<slug> --permission-mode auto --disallowedTools AskUserQuestion --settings ~/ease/.ease-context/pilot/worker-settings.json --model <fable|opus> "/ease:load-context <project>',
        'claude --bg -n pilot-<slug> --permission-mode auto --disallowedTools AskUserQuestion --settings ~/ease/.ease-context/pilot/worker-settings.json --model <fable|opus> "/ease:load-context <project>',
        'env -i HOME="$HOME" PATH="$PATH" USER="$USER" LOGNAME="$LOGNAME" CLAUDE_CONFIG_DIR=<dir> claude --bg -n <original name>-<n> --permission-mode auto --disallowedTools AskUserQuestion --model <fable|opus> "/ease:load-context <project>',
        'CLAUDE_CONFIG_DIR=<config_dir> claude -p "/usage" --no-session-persistence`, once per workspace per wake.',
        "The output has three lines, `Current session`, `Current week (all models)` and `Current week (Fable)`, each with a percent used and a reset time.",
        "The first of these rules that holds picks the model:",
        "1. The Fable week is at 100 percent: opus.",
        "2. Juan's words on the order, its goal or a checklist line, name a model: that model.",
        "3. The Fable week is at 90 percent or more: opus.",
        "4. The order still has thinking to do (research, analysis, a diagnosis of an unknown cause, a design, or its ticket and plan are not yet approved): fable.",
        "5. Anything else, and any doubt: opus.",
        "So a new order with no model named starts with `--model fable` while the Fable week is under 90 percent, and a successor or restart of an order whose plan is approved and that has no thinking left, or any start you are in doubt about, has `--model opus`.",
        "An order can name fable or opus only, and a full name such as Opus 5.5 maps to its alias.",
        "Another model is not a named model: the rest of the rule decides, and you tell Juan so in one chat line.",
        "The model is not stored on the order line. A live order changes model only through a handoff.",
        "A model Juan named is the start's model while the Fable week is under 100 percent.",
        "At 100 percent the start is on Opus whatever he named.",
        "At 90 to 99 percent with none named it is on Opus even with thinking to do.",
        "When his named model puts a start on Fable at 90 percent or more, save one news item that names the percent and the reset time",
        'outbox.py add --kind result --item <n> --ref <decisions.md>#<n> --reason "You named Fable for it. The Fable week is at <percent> percent and resets <reset time>." "<order name> started on Fable"',
        "is not news either, with one exception: the news item of [The model of a fresh start](#the-model-of-a-fresh-start), for a start on Fable at 90 percent or more.",
        "The fresh session takes its model from [The model of a fresh start](#the-model-of-a-fresh-start).",
        "named `pilot-<slug>-<n>`, with its model from [The model of a fresh start](#the-model-of-a-fresh-start).",
        "with the command below and its model from [The model of a fresh start](#the-model-of-a-fresh-start).",
        "a prompt right after `AskUserQuestion` is read as a tool name, and the session starts with no prompt.",
        "ignoring --session-id", "the shell does not expand `~` after `=` in an argument to `env`", "a session that is busy, idle or even done still counts as running",
        "add \"build in a worktree\" to the worker's goal",
        "Do the same when you can't tell.",
        "When an order is to answer a PR's review comments and another live session may be using that repo, hold the order until the repo is free.",
        "draft it with `/ease:message`",
    ):
        assert term in text, term


def in_order(text, *terms):
    """Assert that each term is in the text, after the one before it."""
    at = 0
    for term in terms:
        assert term in text[at:], term
        at = text.index(term, at) + len(term)


def test_pilot_skill_turns_the_keeper_on_and_off():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    starting = text[text.index("## Starting and stopping") : text.index("### Setup")]
    start, stop = starting.split("- **`/ease:pilot stop`**: ")
    start, by_keeper = start.split("- **`/ease:pilot keeper`** ")
    command = 'python3 "<skill base dir>/../../pilot/keeper.py" --dir ~/ease/.ease-context/pilot'
    in_order(
        start,
        "the pilot lasts until `/ease:pilot stop`. Closing the window no longer ends it",
        "  7. Start the watcher and the backstop loop",
        "with this command alone in its own call",
        f"{command} on\n",
        "  8. Answer in one line",
        "When the keeper command of step 7 failed, the same line also says 'The keeper did not load, so timers and limited workers are not kept while the pilot is cut.'",
    )
    in_order(
        stop,
        "with this command alone in its own call",
        f"{command} off\n",
        "Then end the backstop loop",
        'kill "$(cat ~/ease/.ease-context/pilot/watcher.pid)"',
        "rm -f ",
        "/taken.turn ",
        "/pilot.session\n",
    )
    in_order(
        by_keeper,
        "is sent only by the keeper",
        "first wait for that",
        "pilot.session 2>/dev/null)",
        "When it does not print `handed over`, start nothing, change nothing and end the turn",
        "then run one wake from [Waking](#waking) in the same turn",
        "Skip step 4.",
        "In step 5, never write `pilot.session` and stop no session",
        "In step 7, start the watcher and the backstop loop, but never run `keeper.py ... on`",
    )
    assert "> ~/ease/.ease-context/pilot/pilot.session" not in by_keeper
    assert command not in by_keeper


def test_pilot_skill_waits_for_the_keepers_hand_over(tmp_path):
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    [wait] = [line.strip() for line in text.splitlines() if "handed over" in line and line.strip().startswith("for i in")]
    seconds = int(re.search(r"seq (\d+)", wait).group(1))
    # The session can begin when the start command does, so the wait covers the command and the looks after it,
    # and it stays under the Bash tool's 120 seconds.
    assert keeper.START_WINDOW < seconds < 120
    folder = tmp_path / "ease" / ".ease-context" / "pilot"
    folder.mkdir(parents=True)
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "CLAUDE_CODE_SESSION_ID": "new"}
    for holder, printed in ((None, ""), ("old", ""), ("new", "handed over\n")):
        if holder:
            (folder / "pilot.session").write_text(holder + "\n")
        command = wait.replace(f"seq {seconds}", "seq 1")
        result = subprocess.run(["bash", "-c", command], env=env, capture_output=True, text=True)
        assert (result.stdout, result.stderr) == (printed, ""), holder


def test_pilot_skill_takes_over_from_a_background_pilot():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    in_order(
        text,
        "  4. If `pilot.session` holds `$CLAUDE_CODE_SESSION_ID`, or holds an id",
        "lists as not done and that is not a background session named `pilot`, answer in one line 'The pilot is already running.' and start nothing.",
        "When the live one is a background session named `pilot`, which the keeper started, go on",
        "  5. Record this session as the pilot",
        'echo "$CLAUDE_CODE_SESSION_ID" > ~/ease/.ease-context/pilot/pilot.session',
        "only after `pilot.session` is written",
        "stop each other background session named `pilot`",
        "`CLAUDE_CONFIG_DIR=~/.claude-ease claude stop <id>`",
        "  6. If",
    )
    assert "old background session" not in text


def test_pilot_skill_leaves_limited_workers_to_the_keeper():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    waking = text[text.index("## Waking") : text.index("## Each wake")]
    in_order(
        waking,
        "The keeper, `pilot/keeper.py`, is a script that launchd runs every minute",
        "arrives as a message from another Claude session that holds `ease pilot backstop tick`",
        "handle it as the backstop's own tick",
        "A worker whose state in `watcher-state.json` is `limited`",
        "`limited` is not an ended state",
        "Never stop it, never replace it, and never write a `# waits until` line or a timer for it.",
        "A limited worker is left to the keeper, also when it looks idle.",
        "1. Check `pilot.session`. If it does not hold `$CLAUDE_CODE_SESSION_ID`, this window is no longer the pilot: start no watcher, end the backstop loop, handle no news and send nothing. The wake ends here.",
        "3. Take the inbox with `outbox.py take`",
        "skip a taken line that `decisions.md` already logs as handled",
    )
    assert "inbox.taken 2>/dev/null" not in text
    in_order(
        text[text.index("## Each wake") :],
        "\n3. ",
        "it belongs to the keeper, so never stop or replace it",
        "\n7. ",
        "only for a cut the keeper does not take: the Fable-only limit, another type, no readable reset, or a resume that failed 3 times.",
        "\n8. ",
        "and so does a limited one, whatever its listed state",
        "### The model of a fresh start",
        "an order whose worker is limited keeps its order line, with no `# waits until` line",
    )


def test_readme_describes_the_keeper():
    text = README.read_text()
    for term in (
        "`technology.ease.pilot-keeper`",
        "`keeper.log` in the pilot folder",
        "the pilot never stops it, replaces it or writes a `# waits until` line for it",
        "the pilot skips a taken line that `decisions.md` already logs as handled",
        "Closing the window no longer ends the pilot, only `/ease:pilot stop` does.",
        "your window takes over and that session is stopped",
    ):
        assert term in text, term
    assert "Closing the window stops the pilot" not in text


def test_plugin_version():
    assert json.loads((SKILLS.parent / ".claude-plugin" / "plugin.json").read_text())["version"] == "0.41.0"


def test_pilot_skill_holds_starts_at_the_limits():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    model = text[text.index("### The model of a fresh start") : text.index("### The pilot's own questions")]
    for term in (
        "When `Current session` or `Current week (all models)` is at 90 percent or more, no session starts for that order.",
        "Its line in `orders.md` becomes `# waits until <reset time>: <line>`, backed by a `once` timer",
        "The reset time is written as `YYYY-MM-DD HH:MM` in local time",
        "a reset printed without a year is the next such date.",
        "When both are at 90 percent or more, the order waits for the later reset.",
        "The start made after the reset is the same start, so a successor keeps its `Continue from <path>` line.",
        "When the read fails, or one of the three lines is missing or has no percent, no session starts in that workspace",
        "the pilot adds one ASK JUAN question for the workspace, not one per start.",
        "placed under the item of the first order it holds, and overnight it waits for the morning message like every question",
        '"Start the ease sessions on Opus without reading the limits?"',
        "After his yes, every start there carries `--model opus` until a read works again.",
        "After his no, none starts there until a read works again.",
        "When the watcher reports an item held by this gate as lost, start nothing and ask nothing more.",
    ):
        assert term in model, term
    steps = text[text.index("## Each wake") : text.index("### The model of a fresh start")]
    for term in (
        "A worker whose last message is a usage-limit message is restarted by the rule and the first gate of [The model of a fresh start](#the-model-of-a-fresh-start), and that restart does not count toward the 3-restart limit.",
        "That prompt is a wake, so it takes no model and no limit gate.",
        "Start none while a usage-limit message from the last hour is in a worker's last message.",
        "That sentence is the gate only for the Opus starts made after Juan's yes while the limits cannot be read; every other start follows the two gates of [The model of a fresh start](#the-model-of-a-fresh-start).",
    ):
        assert term in steps, term
    follow_ups = text[text.index("### The pilot's own follow-ups") : text.index("## Juan's rules")]
    for term in (
        "the words name that start, such as `start order <slug>`, and for a successor they also hold its `Continue from <path>` line.",
        "the pilot turns the `# waits until` line back into its order line and makes that same start, with a new limits read.",
    ):
        assert term in follow_ups, term


def test_pilot_skill_moves_running_sessions_between_models():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    waking = text[text.index("## Waking") : text.index("## Each wake")]
    for term in (
        "On every tick, also read the limits of each workspace that has a running managed session, as [The model of a fresh start](#the-model-of-a-fresh-start) says.",
        "When the Fable week is at 90 percent or more, ask each running Fable session to hand off, as that part says, except one whose order Juan named Fable for.",
        "No running session is stopped or reported for the session limit or the all-models week.",
        "When the limits cannot be read on a tick, ask no running session to hand off.",
    ):
        assert term in waking, term
    steps = text[text.index("## Each wake") : text.index("### The model of a fresh start")]
    for term in (
        "A busy worker is never touched, except by a slow-down request in step 10 or a request to hand off from [The model of a fresh start](#the-model-of-a-fresh-start).",
        "Log the old session, the new session, the new session's model and, in a few words, the rule that picked it, and the old session's token count from [Context size](#context-size) in `decisions.md`.",
        "9. Log every start, stop and restart in `decisions.md`, with the session name and the reason. The line of each start, successor and restart also names the model and, in a few words, the rule that picked it.",
    ):
        assert term in steps, term
    model = text[text.index("### The model of a fresh start") : text.index("### The pilot's own questions")]
    for term in (
        "When Juan names a model for a running order and the rule now picks a model other than the one its session runs on, ask that session to hand off: with [Sending a message](#sending-a-message), ask it to finish its step, run `/ease:handoff` and end `Order: handed off`.",
        "Step 6 of [Each wake](#each-wake) then starts the successor by the rule. This holds for every managed session, handed-over ones included.",
    ):
        assert term in model, term
    sending = text[text.index("## Sending a message") : text.index("## Talking to Juan")]
    assert "A wake never takes `--model`: the session keeps the model saved at its start, and a wake with a flag starts a copy without its name, permission mode or guard." in sending
    words = text[text.index("## Juan's words") : text.index("## Waking")]
    assert "its model, read from `message.model` on the last assistant line of its transcript, skipping `<synthetic>` lines as [Context size](#context-size) does, or `model unknown` when it cannot be read," in words


def test_pilot_skill_talks_to_juan_by_name_and_reason():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    talking = text[text.index("## Talking to Juan") : text.index("## Your own handoff")]
    for term in (
        "Answer him first, in your own words.",
        "Tell the one being discussed any way that helps, and normally copy the others from `outbox.py compose`.",
        "If he asks for shorter, make it shorter.",
        "never point at an older message, and never name a question without its reason",
        "With something new, the reply is the output of `outbox.py compose`, and nothing else.",
        "A question is its reason, then the question. News is what happened, then what it means for Juan.",
        "A wake that shows it or a push that holds it never closes it. After that, `outbox.py rundown` shows it.",
        "The reason has at most 30 words, and the short line at most 14.",
        "what Juan needs to decide, and what is already live or done when that could be confused",
    ):
        assert term in talking, term
    for term in (
        "This hook does not run for a turn that a `!` command of Juan's starts",
        "looks in your reply for the marker of every open question and result, and never compares words",
        "It already blocked this turn once: it passes and changes nothing.",
        "marks the news and questions the push held as pushed, and never closes them",
        "It already holds the list, so never repeat the list after it.",
        "If his yes covers the step, do not ask",
        "except that you close nothing: this entry was never added",
        "An earlier yes covers an entry only when Juan's own words plainly name that step, and you log those words in `decisions.md`; when there is any doubt, ask.",
        "add it again with `--not-covered <N>`",
        "when two entries only make sense together, add only the first, with its reason and question worded to cover both, and log in `decisions.md` which entries it covers",
        "his answer counts for each of them, with each entry's own `Run:` line",
        "When something Juan asked for is live, done or broken, save it as news in that same wake, also when a wake brought it",
        "whenever you mark a line of his `[x]`",
        "`item <n>. <name> has a finished line with no news saved: <words>`. On that wake, save the missing news",
    ):
        assert term in text, term


def test_pilot_instructions_name_the_same_rules():
    text = INSTRUCTIONS.read_text()
    for term in (
        "answer him first, in your own words",
        "if he asks for shorter, make it shorter",
        "names every open question and all the news, each by its marker and order name",
        "never point at an older message, and never name a question without its reason",
        "write nothing when nothing is new; when something is new, the reply is the output of `outbox.py compose`",
        "A question is its reason, then the question.",
        "If his yes covers the step, do not ask; it covers it only when his own words plainly name that step, and you log those words in `decisions.md`. When there is any doubt, ask: add it again with `--not-covered <N>`.",
        "Related steps are one question",
        "with each entry's own Run: line",
        "is live, done or broken, save it as news in that same wake",
        "News stays in the list until a reply to a message Juan typed has shown it.",
        "so the list is not repeated after it",
        "While Remote Control is on and an item is new, send one PushNotification with the push text; while it is off, send none.",
    ):
        assert term in text, term


def test_readme_names_the_same_rules():
    text = README.read_text()
    for term in (
        "`add` refuses an item with no reason, a reason over 30 words or a short line over 14",
        "`add` refuses a new question on it the first time and shows your earlier words",
        "two lines per item with a blank line between items",
        "checks only the markers, one for each open item, and never compares words",
        "at most once per turn",
        "News stays in the list until a reply to a message you typed has shown it",
        "A wake or a push alone never removes it.",
        "a finished `- [x]` line of your list with no news saved for its order",
        "its last news, when it has any, stands in place of moving or not moving",
        "It does not run after a `!` command of yours",
        '`claude --bg -n pilot-<slug> --permission-mode auto --disallowedTools AskUserQuestion --settings ~/ease/.ease-context/pilot/worker-settings.json --model <fable|opus> "<prompt>"`',
        "When the session limit or the all-models week is at 90% or more, the start waits until the reset",
    ):
        assert term in text, term


def test_pilot_rules_hold_no_replaced_rule():
    for path in (SKILLS / "pilot" / "SKILL.md", INSTRUCTIONS, README):
        text = path.read_text()
        for term in (
            "3 short lines",
            "ends with exactly",
            "End your reply with",
            "ends with the list",
            "ends with the whole list",
            "the list at the end of the reply",
            "you may answer with the questions in short",
            "until a push that held it was sent",
            "A result leaves it after the reply that shows it",
            "A done order is not announced",
            "only when Juan asked to hear about it",
            "may instead give the questions in short",
            "one short line per item",
            "one line per order of the day",
            "moving, waiting on you, waits until",
        ):
            assert term not in text, f"{path.name}: {term}"


def test_every_outbox_add_example_has_a_reason_and_passes_the_limits():
    for path in (SKILLS / "pilot" / "SKILL.md", INSTRUCTIONS, README):
        examples = re.findall(r"outbox\.py (add --kind [^`]*)`", path.read_text())
        assert examples, path.name
        for example in examples:
            words = shlex.split(example)
            assert words.count("--reason") == 1, example
            reason, text = words[words.index("--reason") + 1 :]
            assert 0 < len(reason.split()) <= outbox.MAX_REASON, example
            assert 0 < len(text.split()) <= outbox.MAX_WORDS, example
            if "decision" in words:
                assert not outbox.internal(reason, "") and not outbox.internal(text, ""), example


def test_pilot_skill_manages_by_juans_rules():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    rules = text[text.index("## Juan's rules") : text.index("## Context size")]
    for term in (
        "`  - [ ] <Juan's words>`",
        "never only relayed",
        "confirm each open checklist line with evidence",
        "never checks anything itself",
        "log in as Juan",
        "an estimate it cannot back",
        "An ask reaches Juan only when there is truly no other way.",
        "in that same wake",
    ):
        assert term in rules, term


def test_pilot_skill_runs_juans_day():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    day = text[text.index("## The day") : text.index("## Juan's words")]
    for term in (
        "`# Day <YYYY-MM-DD>`",
        "`## <n>. <name>`",
        "` (closed)`",
        "`# waits until <YYYY-MM-DD HH:MM>: <line>`",
    ):
        assert term in text, term
    for term in (
        "**Morning.**",
        "Without a new list, the carried items are the list.",
        "Numbers stay the same all day.",
        "**moving:**",
        "**waiting on Juan:** it has an open question in the outbox. An item can have several",
        "**paused:** one of its orders is a `# paused <YYYY-MM-DD HH:MM>: <line>` line",
        "Paused is read from that line",
        '`outbox.py close <n> --answer "carried"`',
        "**waiting on a time:**",
        "An item in none of these is lost.",
        "joins the end of the list as the next number, in Juan's words",
        "An item closes only when its work is done and Juan owes it nothing",
        "When he says \"I'll do it\", that is its question",
        "**End of day.**",
        "closed, carried to tomorrow, or run tonight",
        "**carried**, or no answer, carries it",
        "**run tonight** is his yes for that work",
        "`# carried: <line>`",
        "**Overnight** the pilot asks nothing",
    ):
        assert term in day, term
    for term in (
        "never uses a bare letter, a session name or a file name",
        '**"rundown"** and **"How\'s it going?"** are answered with the output of `outbox.py rundown`',
        "`1 yes, 8.a no`",
    ):
        assert term in text, term
    for term in ("Closing the day.", "One message goes out at a time", "outbox.py later", '**"Later"**', "<n>. <name>: …"):
        assert term not in text, term


def test_pilot_skill_backstop_is_hourly_and_has_no_one_message_rule():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    waking = text[text.index("## Waking") : text.index("## Each wake")]
    assert "The backstop is a self-paced `/loop` with no interval, a safety net for the watcher: each next wakeup is set to 1 hour (3600 seconds)." in waking
    for term in ("(600 seconds)", "10 minutes (", "One message goes out at a time", "one message at a time", "new items wait"):
        assert term not in text, term



def test_pilot_skill_keeps_a_project_index():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    for term in (
        "~/ease/.ease-context/pilot/projects.md",
        "refresh the project index",
        "byte-identical",
        "claude --bg -n pilot-<slug>",
        '"/ease:load-context <project>',
    ):
        assert term in text, term


def test_pilot_skill_keeps_timers():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    for term in (
        "If it exists without `timers.md`, write it as `# Timers`.",
        "- `timers.md`: one timer per line in the watcher's format, like `- [souk-slack] weekdays 08:00 souk:",
        "A line starting with `#` is done or cancelled and never fires. The file starts as `# Timers`.",
        "A recurring line's `last` is set to 24 hours before its first scheduled time",
        "'In 2 hours' and similar become an absolute `once` time.",
        "Reply in one chat line naming the slug and the next time it fires.",
        '"Show timers"',
        "a once timer shows 'not run yet'",
        '"Cancel the <slug> timer"',
        "`# cancelled <YYYY-MM-DD>: <line>`",
        "`timer [<slug>] fired`, `timer [<slug>] skipped` or `timer line unreadable`",
        "5. Handle every other taken line: `timer` lines first, with [Timers](#timers), then [Each wake](#each-wake) runs.",
        "## Timers",
        "`- [<slug>] <workspace>: <goal>, since <since>. Report only what needs Juan, each as one ASK JUAN entry"
        " with no Run: command; when nothing does, write none.`",
        "`max_workers`, the model rule and the limit gates of [The model of a fresh start](#the-model-of-a-fresh-start), the worktree rule and the 60-second start check all apply.",
        "a timer order has no checklist lines",
        "set the recurring line's `last` to the `fired at` time, or comment a once line out as `# done <time>: <line>`",
        "is logged in `decisions.md` and changes nothing: no order or worker starts, and the line's `last` stays",
        "is logged in `decisions.md`, and Juan is told in one chat line.",
        "A timer order is the `orders.md` line whose slug matches a `timers.md` line.",
        "When its worker's ending is `Order: done` or `Order: waiting on Juan`, the order is closed",
        "log in `decisions.md` that the run ended and how many ASK JUAN entries it wrote",
        "A run with no entries adds no outbox item and sends no push.",
        "Once added, they stay in the list, and in every push, until answered.",
        "When the entry at the item's ref has no `Run:` command, a yes or a no is only logged in `decisions.md`"
        " and the item closed: nothing goes into `approvals.json`, and no session is told or woken.",
        "it also writes a `once` timer in that order's workspace",
        "`unpause order <slug>` or `restart order <slug>`",
        "Workers never write timers.",
    ):
        assert term in text, term


def test_message_skill_names_its_rules():
    path = SKILLS / "message" / "SKILL.md"
    assert field(frontmatter(path), "disable-model-invocation") is None
    assert field(frontmatter(path), "argument-hint")
    text = path.read_text()
    for term in (
        "never a wall",
        "no headers or bold",
        "the ask or the news first",
        "one link",
        "never sent",
        "ASK JUAN",
        "please double check that Charlie",
    ):
        assert term in text, term


def test_say_skill_names_its_rules():
    path = SKILLS / "say" / "SKILL.md"
    assert field(frontmatter(path), "disable-model-invocation") == "true"
    assert field(frontmatter(path), "argument-hint")
    text = path.read_text()
    for term in (
        "heard → used",
        "Cloud Tools",
        "Mac Whisperer",
        "`/ease:`",
        "nothing to clean",
        "compaction",
        "AskUserQuestion",
        "Is this what you want to say?",
        "**Send**",
        "**Drop**",
        "Other",
        "same turn",
    ):
        assert term in text, term


def test_talk_skill_names_its_rules():
    path = SKILLS / "talk" / "SKILL.md"
    assert field(frontmatter(path), "disable-model-invocation") == "true"
    assert field(frontmatter(path), "argument-hint")
    text = path.read_text()
    for term in (
        "his order and numbering",
        "never a paraphrase",
        "no dates, days or schedule",
        "live in production",
        "merged but not deployed",
        "on a pushed branch",
        "only local",
        "not built",
        "not checked",
        "no entry is a one-line summary",
        "one paragraph per task",
        "new ticket",
        "only the ones sent back are rewritten",
        "350,000",
        "CLAUDE_CODE_SESSION_ID",
        "one `/ease:ticket` run per draft",
        "no split, merge or added ticket",
        "no build",
        "print no prompt",
        "Continue from <absolute path of a talk file>",
        "ASK JUAN",
        "job, outcome, research, routes",
        "no pick of a named method",
        '"evidence" or "belief"',
        "word for word",
        "not read",
        "who to ask",
        "go on or pause",
        "at least three routes",
        "We believe that",
        "value, usability, feasibility or viability",
        "shows no routes",
        "same pass as the code review",
    ):
        assert term in text, term


def test_load_context_skill_names_its_rules():
    text = (SKILLS / "load-context" / "SKILL.md").read_text()
    for term in (
        "byte-identical",
        "skipped copies",
        "act on them in this same turn as the user's message",
    ):
        assert term in text, term


def test_pilot_waking_names_no_monitor():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    waking = text[text.index("## Waking") : text.index("## Each wake")]
    assert "Monitor" not in waking


def test_pilot_skill_runs_in_the_foreground_without_remote_control():
    text = (SKILLS / "pilot" / "SKILL.md").read_text()
    for term in ("--remote-control", "/ease:pilot run", "pilot-settings.json"):
        assert term not in text, term
    lines = [line for line in text.splitlines() if "claude --bg -n" in line]
    assert lines
    for line in lines:
        assert "env -i HOME=" in line.split("claude --bg -n")[0], line


def test_skills_use_worktrees_instead_of_a_workspace_limit():
    assert "at most one per workspace" not in (SKILLS / "pilot" / "SKILL.md").read_text()
    for name in ("build", "autopilot"):
        assert "`approve worktree`" in (SKILLS / name / "SKILL.md").read_text(), name


def test_skills_name_no_resource_threshold():
    number = re.compile(r"\d+(\.\d+)?\s*(GB|MB|%)|load average\D{0,5}\d", re.IGNORECASE)
    for name in ("autopilot", "pilot"):
        text = (SKILLS / name / "SKILL.md").read_text()
        match = number.search(text)
        assert not match, f"{name}: {match and match.group(0)}"
