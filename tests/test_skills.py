"""Every skill's SKILL.md has frontmatter the plugin loader can read."""
import pathlib
import re

SKILLS = pathlib.Path(__file__).parent.parent / "skills"
GUARD_HOOK = (
    'command: python3 "${CLAUDE_PLUGIN_ROOT}/pilot/guard.py" --config ~/ease/.ease-context/pilot/workspaces.json'
    " --allow-pilot-commands"
)
OUTBOX_HOOKS = [
    f'command: python3 "${{CLAUDE_PLUGIN_ROOT}}/pilot/outbox.py" --dir ~/ease/.ease-context/pilot {check}'
    for check in ("push-check", "stop-check")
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
    ):
        assert term in decisions, term


def test_pilot_skill_names_its_rules():
    path = SKILLS / "pilot" / "SKILL.md"
    assert field(frontmatter(path), "disable-model-invocation") == "true"
    hooks = "\n".join(frontmatter(path))
    for line in (GUARD_HOOK, *OUTBOX_HOOKS, '- matcher: "PushNotification"', "\n  Stop:\n"):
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
        "at most 3 short lines",
        "A wake that finds nothing new sends nothing",
        "2. Re-read `~/ease/.ease-context/pilot/instructions.md` and follow it. Every wake re-reads it",
        "If it exists without `instructions.md`, copy `<skill base dir>/../../pilot/instructions.md` into it.",
        "exactly the output of `outbox.py compose`",
        "outbox.py add --kind decision --item <n> --ref <file>#<n>",
        "run `outbox.py drop <file>#<n>` for each `answered: ASK JUAN <n>` entry",
        "Never add from a file whose title names no driven session.",
        "add each ASK JUAN entry that has no matching `answered: ASK JUAN <n>` entry",
        "`outbox.py drop --file <its decisions file>`",
        "`outbox.py list` maps each number to its item",
        "`outbox.py close 1 2`. Questions held behind his message go out by step 12",
        "Tell me when <X> is done",
        "outbox.py add --kind result",
        "Every push is exactly the composed push",
        "It is sent once, at the end of the wake.",
        'run `outbox.py remote-control ~/.claude-ease "$CLAUDE_CODE_SESSION_ID"`',
        "On `off`, send no PushNotification and end your reply with exactly the output of `outbox.py compose`",
        "While Remote Control is off, the push goes in chat instead",
        "refuses every PushNotification while Remote Control is off",
        "Closed items, finished work Juan did not ask about, worker starts and restarts and quiet wakes send no push.",
        "These three lines are chat only, never a push.",
        "Both hooks allow everything outside the pilot session",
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
        "mv ~/ease/.ease-context/pilot/inbox.txt ~/ease/.ease-context/pilot/inbox.taken 2>/dev/null && cat ~/ease/.ease-context/pilot/inbox.taken",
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
        "While `orders.md` has an uncommented order line, each next wakeup is set to 10 minutes (600 seconds); when it has none, to 1 hour (3600 seconds).",
        "The tick still starts the watcher only when none is running, then wakes.",
        "Every tick checks every open order's worker by the watcher's rule, even when the inbox is empty.",
        "A worker that is idle with nothing pending gets its successor by step 6 or its restart by step 7",
        "whose transcript has had no new line for 15 minutes or more (its file modification time), is stuck",
        "logged as stuck in `decisions.md`",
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
        'env -i HOME="$HOME" PATH="$PATH" USER="$USER" LOGNAME="$LOGNAME" CLAUDE_CONFIG_DIR=<config_dir> claude --bg -n pilot-<slug> --permission-mode auto --disallowedTools AskUserQuestion --settings ~/ease/.ease-context/pilot/worker-settings.json',
        "claude --bg -n pilot-<slug> --permission-mode auto --disallowedTools AskUserQuestion --settings ~/ease/.ease-context/pilot/worker-settings.json",
        'env -i HOME="$HOME" PATH="$PATH" USER="$USER" LOGNAME="$LOGNAME" CLAUDE_CONFIG_DIR=<dir> claude --bg -n <original name>-<n>',
        "ignoring --session-id", "the shell does not expand `~` after `=` in an argument to `env`", "a session that is busy, idle or even done still counts as running",
        "add \"build in a worktree\" to the worker's goal",
        "Do the same when you can't tell.",
        "When an order is to answer a PR's review comments and another live session may be using that repo, hold the order until the repo is free.",
        "draft it with `/ease:message`",
    ):
        assert term in text, term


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
        "**waiting on Juan:** it has one open question in the outbox",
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
        "Every line you send him, a question, a result or a status line, is `<n>. <name>: …`",
        "It never uses a bare letter, a session name or a file name",
        "One message goes out at a time",
        "run `outbox.py later`",
        "one line per item, in his order",
        "12. When `outbox.py compose` prints a message",
    ):
        assert term in text, term
    assert "Closing the day." not in text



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
        "5. Handle every taken line: `timer` lines first, with [Timers](#timers), then [Each wake](#each-wake) runs.",
        "## Timers",
        "`- [<slug>] <workspace>: <goal>, since <since>. Report only what needs Juan, each as one ASK JUAN entry"
        " with no Run: command; when nothing does, write none.`",
        "`max_workers`, usage-limit holds, the worktree rule and the 60-second start check all apply.",
        "a timer order has no checklist lines",
        "set the recurring line's `last` to the `fired at` time, or comment a once line out as `# done <time>: <line>`",
        "is logged in `decisions.md` and changes nothing: no order or worker starts, and the line's `last` stays",
        "is logged in `decisions.md`, and Juan is told in one chat line.",
        "A timer order is the `orders.md` line whose slug matches a `timers.md` line.",
        "When its worker's ending is `Order: done` or `Order: waiting on Juan`, the order is closed",
        "log in `decisions.md` that the run ended and how many ASK JUAN entries it wrote",
        "A run with no entries adds no outbox item and sends no push.",
        "Once added, they stay open in every composed push until answered.",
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
