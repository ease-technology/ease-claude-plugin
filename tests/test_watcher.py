import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

WATCHER = Path(__file__).resolve().parent.parent / "pilot" / "watcher.py"
PILOT = "99999999-9999-9999-9999-999999999999"
WORKER = "11111111-1111-1111-1111-111111111111"
HANDED = "22222222-2222-2222-2222-222222222222"
OLD = "33333333-3333-3333-3333-333333333333"
OWN = "44444444-4444-4444-4444-444444444444"
FAKE_CLAUDE = """#!{python}
import os, pathlib, sys
sys.stdout.write((pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"]) / "agents.json").read_text())
"""


class Setup:
    """A pilot folder, one workspace and its config folder, read by a fake `claude`."""

    def __init__(self, root):
        self.dir = root / "pilot"
        self.ws = root / "ws"
        self.config = root / "config"
        for folder in (self.dir, self.ws / ".ease-context" / "handoffs", self.config):
            folder.mkdir(parents=True)
        workspace = {"name": "ws", "path": str(self.ws), "config_dir": str(self.config)}
        (self.dir / "workspaces.json").write_text(json.dumps({"workspaces": [workspace]}))
        (self.dir / "pilot.session").write_text(PILOT + "\n")
        self.orders()
        self.agents()

    def orders(self, text="# Orders\n"):
        (self.dir / "orders.md").write_text(text)

    def timers(self, text):
        (self.dir / "timers.md").write_text(text)

    def agents(self, *sessions):
        """Each session is (sessionId, name, state) or (sessionId, name, state, status)."""
        listed = []
        for i, n, s, *status in sessions:
            entry = {"id": i[:8], "sessionId": i, "name": n, "state": s}
            if status:
                entry["status"] = status[0]
            listed.append(entry)
        (self.config / "agents.json").write_text(json.dumps(listed))

    def transcript(self, session_id, *lines):
        folder = self.config / "projects" / "x"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session_id}.jsonl"
        path.write_text("".join(line + "\n" for line in lines))
        return path

    def decisions(self, name, title_id, *lines):
        path = self.ws / ".ease-context" / "handoffs" / f"{name}-decisions.md"
        path.write_text(f"# Autopilot: goal (session {title_id})\n" + "".join(line + "\n" for line in lines))
        return path

    def start(self, *args):
        return subprocess.Popen(
            [sys.executable, str(WATCHER), "--dir", str(self.dir), "--interval", "0.05", *args],
            env={**os.environ, "CLAUDE_CODE_SESSION_ID": PILOT},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    def baseline(self, *args):
        """Start a watcher and wait until it saved its first snapshot."""
        (self.dir / "watcher-state.json").unlink(missing_ok=True)
        watcher = self.start(*args)
        deadline = time.time() + 10
        while not (self.dir / "watcher-state.json").exists():
            assert time.time() < deadline, "no snapshot saved"
            time.sleep(0.02)
        return watcher


def minute(at):
    return at.strftime("%Y-%m-%d %H:%M")


def due_daily():
    """A `daily` schedule whose slot was one minute ago, and that slot."""
    at = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=1)
    return f"daily {at:%H:%M}", at


def inbox(setup):
    return (setup.dir / "inbox.txt").read_text().splitlines()


def append(path, line):
    with open(path, "a") as file:
        file.write(line + "\n")


def still_running(watcher):
    time.sleep(0.6)
    return watcher.poll() is None


def finish(watcher):
    out, err = watcher.communicate(timeout=10)
    assert watcher.returncode == 0, err
    return out


def stop(watcher):
    watcher.kill()
    watcher.communicate()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Put a fake `claude` first on PATH that prints $CLAUDE_CONFIG_DIR/agents.json."""
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    script = bin_folder / "claude"
    script.write_text(FAKE_CLAUDE.format(python=sys.executable))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_folder}:{os.environ['PATH']}")
    return Setup(tmp_path)


def test_heavy_stopped_is_not_news_and_heavy_started_is(setup):
    setup.agents((WORKER, "pilot-login", "busy"))
    path = setup.decisions("login", WORKER, "1. **Started.** login page")
    watcher = setup.baseline()
    assert int((setup.dir / "watcher.pid").read_text()) == watcher.pid
    append(path, "2. **heavy: stopped** tests done")
    assert still_running(watcher)
    append(path, "3. **heavy: started** jest with 8 workers")
    assert finish(watcher) == f"new entry {path}:3. **heavy: started** jest with 8 workers\n"


def test_ask_juan_in_a_file_not_driven_is_not_news(setup):
    setup.agents((WORKER, "pilot-login", "busy"), (OWN, "Juan's own", "busy"))
    own = setup.decisions("own", OWN)
    driven = setup.decisions("login", WORKER)
    watcher = setup.baseline()
    append(own, "1. **ASK JUAN: merge PR 3?** Run: gh pr merge 3")
    assert still_running(watcher)
    append(driven, "1. **answered: ASK JUAN 4.** yes")
    assert finish(watcher) == f"new entry {driven}:1. **answered: ASK JUAN 4.** yes\n"


def test_paused_session_moving_to_stopped_is_not_reported(setup):
    setup.orders(f"- [fix] ws: fix it (session {HANDED})\n")
    setup.agents((WORKER, "pilot-login", "busy"), (HANDED, "Fixing", "busy"))
    watcher = setup.baseline()
    pause = setup.dir / "watcher.pause"
    pause.write_text(HANDED + "\n")
    setup.agents((WORKER, "pilot-login", "busy"), (HANDED, "Fixing", "stopped"))
    assert still_running(watcher)
    pause.unlink()
    assert still_running(watcher)
    setup.agents((WORKER, "pilot-login", "failed"), (HANDED, "Fixing", "stopped"))
    assert finish(watcher) == f"session pilot-login ({WORKER}) is failed\n"


def test_stale_pause_file_is_ignored(setup):
    setup.agents((WORKER, "pilot-login", "busy"))
    watcher = setup.baseline()
    pause = setup.dir / "watcher.pause"
    pause.write_text(WORKER + "\n")
    old = time.time() - 600
    os.utime(pause, (old, old))
    setup.agents((WORKER, "pilot-login", "stopped"))
    assert finish(watcher) == f"session pilot-login ({WORKER}) is stopped\n"


def test_corrupt_snapshot_is_treated_as_missing(setup):
    setup.agents((WORKER, "pilot-login", "busy"))
    path = setup.decisions("login", WORKER, "1. **ASK JUAN: merge PR 3?** Run: gh pr merge 3")
    (setup.dir / "watcher-state.json").write_text("{not json")
    watcher = setup.start()
    deadline = time.time() + 10
    while (setup.dir / "watcher-state.json").read_text() == "{not json":
        assert time.time() < deadline, "no snapshot saved"
        time.sleep(0.02)
    assert still_running(watcher)
    append(path, "2. **ASK JUAN: merge PR 4?** Run: gh pr merge 4")
    assert finish(watcher) == f"new entry {path}:2. **ASK JUAN: merge PR 4?** Run: gh pr merge 4\n"


def test_order_session_counts_as_driven_when_claude_agents_fails(setup):
    setup.orders(f"- [fix] ws: fix it (session {HANDED})\n")
    (setup.config / "agents.json").write_text("not json")
    path = setup.decisions("fix", HANDED, "1. **ASK JUAN: old ask?** Run: gh pr merge 1")
    watcher = setup.baseline()
    setup.agents((HANDED, "Fixing", "busy"))
    assert still_running(watcher)
    append(path, "2. **ASK JUAN: new ask?** Run: gh pr merge 2")
    assert finish(watcher) == f"new entry {path}:2. **ASK JUAN: new ask?** Run: gh pr merge 2\n"


def test_event_while_no_watcher_runs_is_reported_on_the_next_first_poll(setup):
    setup.agents((WORKER, "pilot-login", "busy"))
    path = setup.decisions("login", WORKER)
    watcher = setup.baseline()
    (setup.dir / "pilot.session").write_text(OWN + "\n")
    assert finish(watcher) == ""
    (setup.dir / "pilot.session").write_text(PILOT + "\n")
    append(path, "1. **ASK JUAN: drop the old table?** Run: psql -c 'drop table old'")
    line = f"new entry {path}:1. **ASK JUAN: drop the old table?** Run: psql -c 'drop table old'"
    assert finish(setup.start()) == line + "\n"
    assert (setup.dir / "inbox.txt").read_text() == line + "\n"
    assert finish(setup.start()) == line + "\n"


def test_commented_order_session_is_ignored(setup):
    setup.orders(
        "# Orders\n"
        f"- [live] ws: goal (session {HANDED})\n"
        f"# done 2026-11-14: [old] ws: goal (session {OLD})\n"
    )
    setup.agents((HANDED, "Live", "busy"), (OLD, "Old", "busy"))
    watcher = setup.baseline()
    setup.agents((HANDED, "Live", "busy"), (OLD, "Old", "stopped"))
    assert still_running(watcher)
    setup.agents((HANDED, "Live", "waiting"), (OLD, "Old", "stopped"))
    assert finish(watcher) == f"session Live ({HANDED}) is waiting\n"


def test_session_taken_over_by_juan_is_ignored(setup):
    setup.orders(
        "# Orders\n"
        f"- [live] ws: goal (session {HANDED})\n"
        f"# taken over by Juan 2026-12-02 10:00: - [x] ws: goal (session {WORKER})\n"
    )
    setup.agents((HANDED, "Live", "busy"), (WORKER, "pilot-x", "busy"))
    path = setup.decisions("x", WORKER)
    watcher = setup.baseline()
    setup.agents((HANDED, "Live", "busy"), (WORKER, "pilot-x", "waiting"))
    append(path, "1. **ASK JUAN: merge it?** Run: gh pr merge 1")
    assert still_running(watcher)
    setup.agents((HANDED, "Live", "waiting"), (WORKER, "pilot-x", "waiting"))
    assert finish(watcher) == f"session Live ({HANDED}) is waiting\n"


def test_indented_session_id_counts_for_its_order(setup):
    setup.orders(f"- [v5-qa] ws: QA walk\n  - [ ] (session {HANDED})\n")
    setup.agents((HANDED, "QA walk", "busy"))
    path = setup.decisions("qa", HANDED)
    watcher = setup.baseline()
    append(path, "1. **ASK JUAN: merge it?** Run: gh pr merge 1")
    assert finish(watcher) == f"new entry {path}:1. **ASK JUAN: merge it?** Run: gh pr merge 1\n"
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.baseline()
    setup.agents((HANDED, "QA walk", "waiting"))
    assert finish(watcher) == f"session QA walk ({HANDED}) is waiting\n"


def test_indented_session_id_under_a_comment_is_ignored(setup):
    setup.orders(f"# done 2026-12-02: - [v5-qa] ws: QA walk\n  - [ ] (session {HANDED})\n")
    setup.agents((HANDED, "QA walk", "busy"))
    path = setup.decisions("qa", HANDED)
    watcher = setup.baseline()
    setup.agents((HANDED, "QA walk", "waiting"))
    append(path, "1. **ASK JUAN: merge it?** Run: gh pr merge 1")
    assert still_running(watcher)
    stop(watcher)
    assert not (setup.dir / "inbox.txt").exists()


IDLE = f"session pilot-login ({WORKER}) is idle\n"


def test_idle_with_nothing_pending_is_news_once(setup):
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    watcher = setup.baseline()
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert finish(watcher) == IDLE
    assert (setup.dir / "inbox.txt").read_text() == IDLE
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def test_idle_on_a_pending_background_task_is_not_news(setup):
    path = setup.transcript(WORKER, '{"content": "Command running in background with ID: b1"}')
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    watcher = setup.baseline()
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert still_running(watcher)
    assert not (setup.dir / "inbox.txt").exists()
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    assert still_running(watcher)
    append(path, '{"content": "<task-notification><task-id>b1</task-id>"}')
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert finish(watcher) == IDLE


def test_idle_on_a_pending_background_subagent_is_not_news(setup):
    path = setup.transcript(
        WORKER,
        '{"content": "Done. agentId: f1 (use SendMessage to continue)"}',
        '{"content": "Async agent launched successfully. agentId: a1 (internal ID x)"}',
    )
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    watcher = setup.baseline()
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert still_running(watcher)
    assert not (setup.dir / "inbox.txt").exists()
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    assert still_running(watcher)
    append(path, '{"content": "<task-notification><task-id>a1</task-id>"}')
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert finish(watcher) == IDLE


def test_idle_then_stopped_or_done_is_not_news(setup):
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    watcher = setup.baseline()
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert finish(watcher) == IDLE
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    setup.agents((WORKER, "pilot-login", "stopped", "idle"))
    assert still_running(watcher)
    setup.agents((WORKER, "pilot-login", "done", "idle"))
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def test_unreadable_transcript_counts_as_idle(setup):
    (setup.config / "projects" / "x" / f"{WORKER}.jsonl").mkdir(parents=True)
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    watcher = setup.baseline()
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert finish(watcher) == IDLE


FIRED = r"timer \[standup\] fired at \d{4}-\d{2}-\d{2} \d{2}:\d{2}"


def test_due_daily_timer_fires_since_its_last(setup):
    schedule, at = due_daily()
    last = minute(at - timedelta(hours=24))
    setup.timers(f"# Timers\n\n- [standup] {schedule} ws: run the standup (last {last})\n")
    assert re.fullmatch(FIRED + f", since {last}\n", finish(setup.start()))


def test_missed_runs_fire_once_and_a_restart_does_not_repeat(setup):
    schedule, at = due_daily()
    last = minute(at - timedelta(days=3))
    setup.timers(f"- [standup] {schedule} ws: run the standup (last {last})\n")
    finish(setup.start())
    lines = inbox(setup)
    assert len(lines) == 1 and re.fullmatch(FIRED + f", since {last}", lines[0])
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def test_once_timer_fires_once_across_a_restart(setup):
    at = datetime.now() - timedelta(minutes=1)
    setup.timers(f"- [launch] once {minute(at)} ws: check the launch\n")
    assert re.fullmatch(r"timer \[launch\] fired at \d{4}-\d{2}-\d{2} \d{2}:\d{2}\n", finish(setup.start()))
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def test_commented_timer_never_fires(setup):
    schedule, at = due_daily()
    setup.timers(f"# - [standup] {schedule} ws: run the standup (last {minute(at - timedelta(days=1))})\n")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert not (setup.dir / "inbox.txt").exists()


def test_unreadable_line_is_reported_once_and_good_timers_still_fire(setup):
    schedule, at = due_daily()
    last = minute(at - timedelta(days=1))
    bad = f"- [broken] daily 25:00 ws: never (last {last})"
    setup.timers(f"{bad}\n- [standup] {schedule} ws: run the standup (last {last})\n")
    finish(setup.start())
    unreadable, fired = inbox(setup)
    assert unreadable == f"timer line unreadable: {bad}"
    assert re.fullmatch(FIRED + f", since {last}", fired)
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def test_due_timer_with_its_order_open_is_skipped_once(setup):
    schedule, at = due_daily()
    setup.orders("# Orders\n- [standup] ws: run the standup\n")
    setup.timers(f"- [standup] {schedule} ws: run the standup (last {minute(at - timedelta(days=1))})\n")
    out = finish(setup.start())
    assert re.fullmatch(
        r"timer \[standup\] skipped at \d{4}-\d{2}-\d{2} \d{2}:\d{2}: its order is still open\n", out
    )
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def load_watcher():
    spec = importlib.util.spec_from_file_location("watcher", WATCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pending_expands_a_tilde_config_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / ".claude-souk" / "projects" / "x"
    folder.mkdir(parents=True)
    (folder / f"{WORKER}.jsonl").write_text('{"content": "Command running in background with ID: b1"}\n')
    assert load_watcher().pending("~/.claude-souk", WORKER)


def test_slot_walks_back_to_the_latest_scheduled_time():
    slot = load_watcher().slot
    saturday, wednesday = datetime(2026, 11, 28, 12, 0), datetime(2026, 11, 25, 12, 0)
    assert slot("weekdays 08:00", saturday) == datetime(2026, 11, 27, 8, 0)
    assert slot("monday 08:00", wednesday) == datetime(2026, 11, 23, 8, 0)
    assert slot("once 2026-11-29 08:00", saturday) is None


def day_folder(tmp_path, orders, questions=()):
    """A pilot folder with orders.md and an outbox holding (item name, kind, state) entries.

    A fourth element is a dict of more fields for the entry, like at and pushed."""
    (tmp_path / "orders.md").write_text(orders)
    items = [{"ref": f"r{i}", "kind": kind, "item": name, "text": "?", "state": state, **(more[0] if more else {})}
             for i, (name, kind, state, *more) in enumerate(questions)]
    (tmp_path / "outbox.json").write_text(json.dumps({"items": items}))
    return tmp_path


NOW = datetime(2026, 12, 7, 12, 0)
DAY = f"""# Day 2026-12-07
max_workers: 8
## 1. Login page
- [login] ws: build the login page
## 2. QA walk
- [v5-qa] ws: walk the plays
  - [ ] (session {HANDED})
## 3. Deploy
- [deploy] ws: deploy it
## 4. Backfill
# waits until 2026-12-07 19:05: - [backfill] ws: run the backfill
## 5. Report
# waits until 2026-12-07 08:00: - [report] ws: write the report
## 6. Pricing
- [pricing] ws: fix the prices
## 7. Old thing (closed)
# done 2026-12-07 10:00: - [old] ws: old thing
## 8. Summary
- [summary] ws: summarize
"""
SESSIONS = {
    WORKER: {"name": "pilot-login-2", "state": "working"},
    HANDED: {"name": "souk-qa", "state": "busy"},
    OLD: {"name": "pilot-pricing", "state": "done"},
    OWN: {"name": "pilot-deploy", "state": "idle"},
}


def test_an_item_in_none_of_the_three_states_is_news_on_the_second_poll_once(tmp_path):
    items = load_watcher().items
    folder = day_folder(tmp_path, DAY, [("Deploy", "decision", "later"), ("Summary", "result", "new")])
    news, state = items(folder, None, SESSIONS, NOW)
    assert news == []
    assert state == {"lost": {"Report": 1, "Pricing": 1, "Summary": 1}, "closed_open": []}
    news, state = items(folder, state, SESSIONS, NOW)
    assert news == [
        "item 5. Report is not moving, not waiting on Juan and not waiting on a time",
        "item 6. Pricing is not moving, not waiting on Juan and not waiting on a time",
        "item 8. Summary is not moving, not waiting on Juan and not waiting on a time",
    ]
    news, state = items(folder, state, SESSIONS, NOW)
    assert news == []
    assert state["lost"] == {"Report": 3, "Pricing": 3, "Summary": 3}
    news, state = items(folder, state, {**SESSIONS, OLD: {"name": "pilot-pricing-3", "state": "busy"}}, NOW)
    assert state["lost"] == {"Report": 4, "Summary": 4}


def test_each_open_question_state_counts_as_waiting_on_juan(tmp_path):
    items = load_watcher().items
    orders = "## 1. Login page\n## 2. Deploy\n## 3. Report\n## 4. Summary\n"
    questions = [("Login page", "decision", "new"), ("Deploy", "decision", "sent"),
                 ("Report", "decision", "later"), ("Summary", "decision", "closed"),
                 ("Backup", "decision", "open")]
    news, state = items(day_folder(tmp_path, orders + "## 5. Backup\n", questions), None, {}, NOW)
    assert state["lost"] == {"Summary": 1}


def test_an_item_closed_with_its_question_open_is_news_once(tmp_path):
    items = load_watcher().items
    folder = day_folder(tmp_path, "## 1. Login page\n## 2. Deploy (closed)\n", [("Login page", "decision", "sent")])
    news, state = items(folder, {}, {}, NOW)
    assert news == []
    (folder / "orders.md").write_text("## 1. Login page (closed)\n## 2. Deploy (closed)\n")
    news, state = items(folder, state, {}, NOW)
    assert news == ["item 1. Login page closed with a question still open"]
    news, state = items(folder, state, {}, NOW)
    assert news == []
    assert state == {"lost": {}, "closed_open": ["Login page"]}


def test_orders_with_no_items_report_nothing_and_an_unreadable_outbox_has_no_questions(tmp_path):
    items = load_watcher().items
    folder = day_folder(tmp_path, "# Orders\n- [login] ws: build it\n")
    assert items(folder, {}, {}, NOW) == ([], {"lost": {}, "closed_open": []})
    (folder / "outbox.json").write_text("{not json")
    (folder / "orders.md").write_text("## 1. Login page\n")
    news, state = items(folder, {"lost": {"Login page": 1}}, {}, NOW)
    assert news == ["item 1. Login page is not moving, not waiting on Juan and not waiting on a time"]


def test_the_watcher_reports_a_lost_item_within_two_polls_and_once(setup):
    setup.orders("# Day 2026-12-07\n## 1. Login page\n- [login] ws: build the login page\n")
    setup.agents((WORKER, "pilot-login", "busy"))
    watcher = setup.baseline()
    assert still_running(watcher)
    setup.orders("# Day 2026-12-07\n## 1. Login page\n- [login-v2] ws: build the login page\n")
    assert finish(watcher) == "item 1. Login page is not moving, not waiting on Juan and not waiting on a time\n"
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def test_a_paused_order_with_no_open_question_is_never_lost(tmp_path):
    watcher = load_watcher()
    orders = (
        "## 1. Login page\n# paused 2026-12-07 10:00: - [login] ws: build the login page\n"
        "## 2. Deploy\n# paused 2026-12-07 10:00: - [deploy] ws: deploy it\n- [deploy-2] ws: deploy it again\n"
        "## 3. Old thing (closed)\n# paused 2026-12-07 09:00: - [old] ws: old thing\n"
    )
    assert [(name, paused) for _, name, _, _, paused in watcher.day(orders)] == [
        ("Login page", True), ("Deploy", False), ("Old thing", False),
    ]
    folder = day_folder(tmp_path, orders)
    news, state = watcher.items(folder, None, {}, NOW)
    for _ in range(3):
        news, state = watcher.items(folder, state, {}, NOW)
        assert not any("Login page" in line for line in news)
    assert state["lost"] == {"Deploy": 4}


def test_the_open_heading_wins_over_a_closed_one_of_the_same_name(tmp_path):
    items = load_watcher().items
    orders = "## 1. Deploy (closed)\n# done 2026-12-07 10:00: - [deploy] ws: deploy it\n## 2. Deploy\n{order}"
    folder = day_folder(tmp_path, orders.format(order=""), [("Deploy", "decision", "open")])
    news, state = items(folder, {}, {}, NOW)
    assert (news, state) == ([], {"lost": {}, "closed_open": []})
    (folder / "outbox.json").write_text(json.dumps({"items": []}))
    news, state = items(folder, state, {}, NOW)
    news, state = items(folder, state, {}, NOW)
    assert news == ["item 2. Deploy is not moving, not waiting on Juan and not waiting on a time"]
    (folder / "orders.md").write_text(orders.format(order="- [deploy-2] ws: deploy it again\n"))
    news, state = items(folder, state, {OWN: {"name": "pilot-deploy-2", "state": "busy"}}, NOW)
    assert (news, state) == ([], {"lost": {}, "closed_open": []})


STUCK = f"session pilot-login ({WORKER}) is stuck: idle on a pending wait for 15 minutes\n"


def age(path, minutes):
    at = time.time() - minutes * 60
    os.utime(path, (at, at))


def test_a_worker_idle_on_a_pending_wait_for_15_minutes_is_news_once_per_stretch(setup):
    path = setup.transcript(WORKER, '{"content": "Command running in background with ID: b1"}')
    age(path, 14)
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    watcher = setup.baseline()
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    assert still_running(watcher)
    age(path, 16)
    assert finish(watcher) == STUCK
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    append(path, '{"content": "still waiting"}')
    assert still_running(watcher)
    assert inbox(setup) == []
    age(path, 16)
    assert finish(watcher) == STUCK


def test_a_stuck_worker_that_stops_waiting_can_be_reported_again(setup):
    path = setup.transcript(WORKER, '{"content": "Command running in background with ID: b1"}')
    age(path, 16)
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    watcher = setup.baseline()
    assert finish(watcher) == STUCK
    assert json.loads((setup.dir / "watcher-state.json").read_text())["stuck"] == [WORKER]
    (setup.dir / "inbox.txt").write_text("")
    setup.agents((WORKER, "pilot-login", "working", "busy"))
    watcher = setup.start()
    assert still_running(watcher)
    assert json.loads((setup.dir / "watcher-state.json").read_text())["stuck"] == []
    setup.agents((WORKER, "pilot-login", "working", "idle"))
    age(path, 16)
    assert finish(watcher) == STUCK


def test_a_busy_worker_or_one_with_nothing_pending_is_never_stuck(setup):
    waiting = setup.transcript(WORKER, '{"content": "Command running in background with ID: b1"}')
    done = setup.transcript(HANDED, '{"content": "nothing in the background"}')
    age(waiting, 60)
    age(done, 60)
    setup.agents((WORKER, "pilot-login", "working", "busy"), (HANDED, "pilot-qa", "idle", "idle"))
    watcher = setup.baseline()
    assert still_running(watcher)
    stop(watcher)
    assert not (setup.dir / "inbox.txt").exists()


CLAUDE_URL = "https://claude.ai/code/session_01abc"
UTC_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def stamp(at):
    return at.isoformat(timespec="seconds")


def remote_control(setup, url):
    """The pilot's own transcript, whose last remote_session_change links url."""
    setup.transcript(PILOT, json.dumps({"type": "attachment", "attachment": {"type": "remote_session_change", "url": url}}))


def unpushed_folder(setup, *minutes_ago):
    """The pilot folder with one unpushed question per age, r0, r1, ..., and a pushed one and a closed one."""
    questions = [("Deploy", "decision", "open", {"at": stamp(UTC_NOW - timedelta(minutes=m)), "pushed": False})
                 for m in minutes_ago]
    old = {"at": stamp(UTC_NOW - timedelta(hours=2))}
    questions += [("Deploy", "decision", "open", {**old, "pushed": True}),
                  ("Deploy", "result", "closed", {**old, "pushed": False})]
    return day_folder(setup.dir, "## 1. Deploy\n", questions)


def test_an_item_unpushed_for_10_minutes_is_news_and_again_every_10_minutes(setup):
    unpushed = load_watcher().unpushed
    remote_control(setup, CLAUDE_URL)
    folder = unpushed_folder(setup, 10, 9)
    assert unpushed(folder, None, UTC_NOW) == ([], {"unpushed": {}})
    news, state = unpushed(folder, {}, UTC_NOW)
    assert news == ["outbox item r0 is still unpushed after 10 minutes"]
    assert state == {"unpushed": {"r0": stamp(UTC_NOW)}}
    news, state = unpushed(folder, state, UTC_NOW + timedelta(minutes=1))
    assert news == ["outbox item r1 is still unpushed after 10 minutes"]
    news, state = unpushed(folder, state, UTC_NOW + timedelta(minutes=9))
    assert news == []
    news, state = unpushed(folder, state, UTC_NOW + timedelta(minutes=10))
    assert news == ["outbox item r0 is still unpushed after 10 minutes"]
    assert state == {"unpushed": {"r0": stamp(UTC_NOW + timedelta(minutes=10)), "r1": stamp(UTC_NOW + timedelta(minutes=1))}}


def test_an_unpushed_result_and_an_old_new_item_are_news(setup):
    unpushed = load_watcher().unpushed
    remote_control(setup, CLAUDE_URL)
    at = {"at": stamp(UTC_NOW - timedelta(minutes=30))}
    folder = day_folder(setup.dir, "## 1. Deploy\n", [
        ("Deploy", "result", "open", {**at, "pushed": False}),
        ("Deploy", "decision", "new", at),
        ("Deploy", "decision", "sent", at),
        ("Deploy", "decision", "open", {"pushed": False}),
    ])
    news, state = unpushed(folder, {}, UTC_NOW)
    assert news == [f"outbox item {ref} is still unpushed after 10 minutes" for ref in ("r0", "r1", "r3")]


def test_with_remote_control_off_or_nothing_unpushed_there_is_no_unpushed_news(setup):
    unpushed = load_watcher().unpushed
    told = {"unpushed": {"r0": stamp(UTC_NOW - timedelta(minutes=30))}}
    folder = unpushed_folder(setup, 60)
    assert unpushed(folder, told, UTC_NOW) == ([], told)
    remote_control(setup, "")
    assert unpushed(folder, told, UTC_NOW) == ([], told)
    remote_control(setup, CLAUDE_URL)
    assert unpushed(unpushed_folder(setup), told, UTC_NOW) == ([], {"unpushed": {}})
    (folder / "outbox.json").unlink()
    assert unpushed(folder, told, UTC_NOW) == ([], {"unpushed": {}})
    (folder / "outbox.json").write_text("{not json")
    assert unpushed(folder, told, UTC_NOW) == ([], {"unpushed": {}})


def test_the_watcher_reports_an_unpushed_item_after_the_baseline_poll(setup):
    remote_control(setup, CLAUDE_URL)
    at = stamp(datetime.now(timezone.utc) - timedelta(minutes=11))
    day_folder(setup.dir, "## 1. Deploy\n", [("Deploy", "decision", "open", {"at": at, "pushed": False})])
    assert finish(setup.baseline()) == "outbox item r0 is still unpushed after 10 minutes\n"
    assert inbox(setup) == ["outbox item r0 is still unpushed after 10 minutes"]
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


DONE = "## 1. Login page\n- [login] ws: build the login page\n  - [x] put the page live\n"
NO_NEWS = "item 1. Login page has a finished line with no news saved: put the page live"
SETTLED = {"finished": {"put the page live": None}}


def news_item(minutes_ago, kind="result", name="Login page", state="open"):
    return name, kind, state, {"at": stamp(UTC_NOW - timedelta(minutes=minutes_ago))}


def two_polls(tmp_path, *before, between=()):
    """The news of the two polls, a minute apart, that see DONE finished, and the state after them."""
    finished = load_watcher().finished
    first, state = finished(day_folder(tmp_path, DONE, before), {"finished": {}}, UTC_NOW)
    second, state = finished(day_folder(tmp_path, DONE, [*before, *between]), state, UTC_NOW + timedelta(minutes=1))
    return first, second, state


def test_a_finished_line_with_no_news_is_reported_on_the_second_poll_once(tmp_path):
    finished = load_watcher().finished
    folder = day_folder(tmp_path, DONE.replace("[x]", "[ ]"))
    assert finished(folder, {"finished": {}}, UTC_NOW) == ([], {"finished": {}})
    folder = day_folder(tmp_path, DONE)
    news, state = finished(folder, {"finished": {}}, UTC_NOW)
    assert (news, state) == ([], {"finished": {"put the page live": stamp(UTC_NOW)}})
    news, state = finished(folder, state, UTC_NOW + timedelta(minutes=1))
    assert (news, state) == ([NO_NEWS], SETTLED)
    assert finished(folder, state, UTC_NOW + timedelta(minutes=2)) == ([], SETTLED)


@pytest.mark.parametrize("state", ["open", "closed"])
def test_a_result_from_10_minutes_before_or_between_the_polls_prevents_the_news(tmp_path, state):
    assert two_polls(tmp_path, news_item(9, state=state)) == ([], [], SETTLED)
    assert two_polls(tmp_path, between=[news_item(-0.5, state=state)]) == ([], [], SETTLED)


def test_the_second_poll_measures_from_the_first_one(tmp_path):
    assert two_polls(tmp_path, between=[news_item(9.5)]) == ([], [], SETTLED)


@pytest.mark.parametrize("item", [
    news_item(11),
    news_item(1, kind="decision"),
    news_item(1, name="Deploy"),
    ("Login page", "result", "open"),
    ("Login page", "result", "open", {"at": "yesterday"}),
])
def test_an_old_result_a_question_or_another_orders_result_does_not_prevent_the_news(tmp_path, item):
    assert two_polls(tmp_path, item) == ([], [NO_NEWS], SETTLED)


def test_a_renumbered_or_renamed_order_is_not_finished_news(tmp_path):
    finished = load_watcher().finished
    for heading in ("## 4. Login page\n", "## 1. Sign in page\n"):
        folder = day_folder(tmp_path, DONE.replace("## 1. Login page\n", heading))
        for _ in range(2):
            assert finished(folder, SETTLED, UTC_NOW) == ([], SETTLED)


def test_lines_finished_before_the_first_poll_or_a_0_38_1_snapshot_are_not_news(tmp_path):
    finished = load_watcher().finished
    folder = day_folder(tmp_path, DONE)
    old = {"sessions": {}, "entries": [], "stuck": [], "timers": {}, "unreadable": [], "lost": {},
           "closed_open": [], "unpushed": {}}
    for saved in (None, old):
        assert finished(folder, saved, UTC_NOW) == ([], SETTLED)
    assert finished(folder, SETTLED, UTC_NOW) == ([], SETTLED)


def test_a_reopened_line_finished_again_is_new(tmp_path):
    finished = load_watcher().finished
    reopened = DONE.replace("[x]", "[ ]")
    assert finished(day_folder(tmp_path, DONE + reopened), SETTLED, UTC_NOW) == ([], SETTLED)
    news, state = finished(day_folder(tmp_path, reopened), SETTLED, UTC_NOW)
    assert (news, state) == ([], {"finished": {}})
    folder = day_folder(tmp_path, DONE)
    news, state = finished(folder, state, UTC_NOW)
    assert news == []
    assert finished(folder, state, UTC_NOW) == ([NO_NEWS], SETTLED)


def test_an_emptied_and_restored_orders_file_is_not_finished_news(tmp_path):
    finished = load_watcher().finished
    folder = day_folder(tmp_path, "")
    assert finished(folder, SETTLED, UTC_NOW) == ([], SETTLED)
    (folder / "orders.md").unlink()
    assert finished(folder, SETTLED, UTC_NOW) == ([], SETTLED)
    day_folder(tmp_path, DONE)
    assert finished(folder, SETTLED, UTC_NOW) == ([], SETTLED)


def test_an_unreadable_outbox_gives_no_finished_news_and_keeps_the_state(tmp_path):
    finished = load_watcher().finished
    folder = day_folder(tmp_path, DONE)
    (folder / "outbox.json").write_text("{not json")
    for state in ({"finished": {}}, {"finished": {"put the page live": stamp(UTC_NOW)}}):
        assert finished(folder, state, UTC_NOW) == ([], state)


def test_the_watcher_reports_a_finished_line_with_no_news_once_across_a_restart(setup):
    setup.agents((WORKER, "pilot-login", "busy"))
    setup.orders("## 1. Login page\n- [login] ws: build it\n  - [x] old line\n  - [ ] put the page live\n")
    watcher = setup.baseline()
    assert still_running(watcher)
    setup.orders("## 1. Login page\n- [login] ws: build it\n  - [x] old line\n  - [x] put the page live\n")
    assert finish(watcher) == NO_NEWS + "\n"
    assert inbox(setup) == [NO_NEWS]
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def once_timer(setup):
    """A due once timer, with a saved baseline that has not fired it."""
    setup.agents((WORKER, "pilot-login", "busy"))
    load_watcher().poll_once(str(setup.dir), set())
    setup.timers(f"- [backfill] once {minute(datetime.now() - timedelta(minutes=1))} ws: run the backfill\n")


def test_two_polls_started_together_fire_a_once_timer_one_time(setup, monkeypatch):
    once_timer(setup)
    watcher = load_watcher()
    listed = watcher.listed_sessions

    def slow(config_dir):
        time.sleep(0.3)
        return listed(config_dir)

    monkeypatch.setattr(watcher, "listed_sessions", slow)
    with ThreadPoolExecutor(2) as pool:
        for poll in [pool.submit(watcher.poll_once, str(setup.dir), set()) for _ in range(2)]:
            assert poll.result() == set()
    [line] = inbox(setup)
    assert line.startswith("timer [backfill] fired at ")


def test_a_watcher_started_after_a_poll_does_not_repeat_its_timer(setup):
    once_timer(setup)
    load_watcher().poll_once(str(setup.dir), set())
    assert len(inbox(setup)) == 1
    (setup.dir / "inbox.txt").write_text("")
    watcher = setup.start()
    assert still_running(watcher)
    stop(watcher)
    assert inbox(setup) == []


def test_poll_once_reads_the_timers_at_the_given_time(setup):
    setup.agents()
    at = datetime(2026, 1, 5, 9, 0)
    setup.timers("- [backfill] once 2026-01-05 09:00 ws: run the backfill\n")
    watcher = load_watcher()
    watcher.poll_once(str(setup.dir), set(), at.timestamp() - 60)
    assert not (setup.dir / "inbox.txt").exists()
    watcher.poll_once(str(setup.dir), set(), at.timestamp())
    assert inbox(setup) == ["timer [backfill] fired at 2026-01-05 09:00"]


def test_a_watcher_whose_session_is_not_the_pilot_leaves_the_pid(setup):
    (setup.dir / "pilot.session").write_text(OWN + "\n")
    (setup.dir / "watcher.pid").write_text("123\n")
    assert finish(setup.start()) == ""
    assert (setup.dir / "watcher.pid").read_text() == "123\n"
    assert not (setup.dir / "watcher-state.json").exists()


def test_a_failed_session_read_is_not_an_empty_list(setup):
    watcher = load_watcher()
    config = str(setup.config)
    setup.agents()
    assert (watcher.read_sessions(config), watcher.listed_sessions(config)) == ([], [])
    for text in ("not json", "null", "{}"):
        (setup.config / "agents.json").write_text(text)
        assert (watcher.read_sessions(config), watcher.listed_sessions(config)) == (None, [])


RESET = 1798570800
LOGIN = "# Orders\n## 1. Login page\n- [login] ws: build the login page\n"


def cut_line(kind="five_hour", resets_at=RESET, **more):
    """A transcript line shaped like the one Claude Code writes when a usage limit cuts a session."""
    return json.dumps({
        "isSidechain": False,
        "type": "assistant",
        "message": {
            "model": "<synthetic>", "role": "assistant",
            "content": [{"type": "text", "text": "You've hit your 5-hour limit"}],
        },
        "apiError": "usage_limit_reached",
        "error": "rate_limit",
        "isApiErrorMessage": True,
        "quotaLimits": {"status": "rejected", "resetsAt": resets_at, "rateLimitType": kind},
        **more,
    })


def answer(**more):
    return json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-6"}, **more})


def worker(session_id=WORKER, name="pilot-login", state="blocked", **more):
    return {"id": session_id[:8], "sessionId": session_id, "name": name, "state": state,
            "kind": "background", "startedAt": 1000, **more}


def listing(setup, *sessions):
    (setup.config / "agents.json").write_text(json.dumps(sessions))


def record(setup, failures, resets_at=RESET, copies=()):
    resumes = {WORKER: {"resets_at": resets_at, "failures": failures, "woke_at": None}}
    (setup.dir / "keeper.json").write_text(json.dumps({"resumes": resumes, "copies": list(copies)}))


def polled(setup, times=1):
    """Poll `times` times. Returns the inbox lines and each session's state after the last poll."""
    watcher = load_watcher()
    for _ in range(times):
        watcher.poll_once(str(setup.dir), set())
    state = json.loads((setup.dir / "watcher-state.json").read_text())
    lines = inbox(setup) if (setup.dir / "inbox.txt").exists() else []
    return lines, {i: s["state"] for i, s in state["sessions"].items()}


@pytest.fixture
def working(setup):
    """The login order with its worker seen working by a first poll."""
    setup.orders(LOGIN)
    listing(setup, worker(state="working", status="busy"))
    assert polled(setup) == ([], {WORKER: "working"})
    return setup


def test_cut_reads_the_last_assistant_line(setup):
    cut = load_watcher().cut
    config = str(setup.config)
    assert cut(config, WORKER) is None
    user = json.dumps({"type": "user", "message": {}})
    for lines, expected in [
        ([answer(), cut_line(), user, "null", '{"type": "cost-state"}', '{"type": "assis'], ("five_hour", RESET)),
        ([cut_line("seven_day"), answer(isSidechain=True)], ("seven_day", RESET)),
        ([cut_line(), answer()], None),
        ([answer(), cut_line(isSidechain=True)], None),
        ([cut_line(error="overloaded")], None),
        ([cut_line(isApiErrorMessage=False)], None),
        ([cut_line(quotaLimits=None)], None),
        ([cut_line(resets_at=None)], ("five_hour", None)),
        ([cut_line(resets_at=0)], ("five_hour", None)),
        ([cut_line(resets_at=True)], ("five_hour", None)),
        ([cut_line(resets_at="1798570800")], ("five_hour", None)),
        ([user], None),
    ]:
        setup.transcript(WORKER, *lines)
        assert cut(config, WORKER) == expected, lines


@pytest.mark.parametrize("kind", ["five_hour", "seven_day"])
@pytest.mark.parametrize("listed", [{}, {"state": "working", "status": "idle"}, {"state": "stopped"}])
def test_a_worker_cut_by_an_account_limit_is_limited_and_not_news(working, kind, listed):
    path = working.transcript(WORKER, '{"content": "Command running in background with ID: b1"}', cut_line(kind))
    old = time.time() - 3600
    os.utime(path, (old, old))
    listing(working, worker(**listed))
    assert polled(working, times=4) == ([], {WORKER: "limited"})
    state = json.loads((working.dir / "watcher-state.json").read_text())
    assert (state["lost"], state["stuck"]) == ({}, [])


@pytest.mark.parametrize("kind, resets_at", [
    ("seven_day_overage_included", RESET), ("something_new", RESET), (None, RESET), ("five_hour", None),
])
def test_a_worker_cut_any_other_way_is_ended_and_news(working, kind, resets_at):
    working.transcript(WORKER, cut_line(kind, resets_at))
    listing(working, worker())
    assert polled(working, times=3) == ([
        f"session pilot-login ({WORKER}) is blocked",
        "item 1. Login page is not moving, not waiting on Juan and not waiting on a time",
    ], {WORKER: "blocked"})


def test_an_interactive_session_is_never_limited(working):
    working.transcript(WORKER, cut_line())
    listing(working, worker(kind="interactive", state=None, status="idle"))
    assert polled(working) == ([f"session pilot-login ({WORKER}) is idle"], {WORKER: "idle"})


def test_the_worker_of_a_commented_out_order_is_never_limited(working):
    working.orders("# Orders\n## 1. Login page (closed)\n# done 2026-12-29: - [login] ws: build it\n")
    working.transcript(WORKER, cut_line())
    listing(working, worker())
    assert polled(working) == ([f"session pilot-login ({WORKER}) is blocked"], {WORKER: "blocked"})


def test_only_the_latest_session_of_an_order_is_limited(working):
    working.transcript(WORKER, cut_line())
    working.transcript(HANDED, cut_line())
    listing(working, worker(HANDED, "pilot-login-2", startedAt=2000), worker())
    assert polled(working) == ([f"session pilot-login ({WORKER}) is blocked"], {WORKER: "blocked", HANDED: "limited"})


def test_a_worker_its_order_names_by_id_is_limited(setup):
    setup.orders(f"- [fix] ws: fix it\n  - [ ] step (session {HANDED})\n")
    setup.transcript(HANDED, cut_line())
    watcher = load_watcher()
    session = worker(HANDED, "Fixing")
    text = (setup.dir / "orders.md").read_text()
    listed = [(str(setup.config), session)]
    assert watcher.limited_workers(text, listed, watcher.load_keeper(str(setup.dir))) == [
        {**session, "config_dir": str(setup.config), "resetsAt": RESET}
    ]


@pytest.mark.parametrize("state", ["blocked", "working"])
def test_a_busy_worker_is_limited_until_a_new_turn_begins(working, state):
    listing(working, worker(state=state, status="busy"))
    working.transcript(WORKER, cut_line())
    assert polled(working) == ([], {WORKER: "limited"})
    working.transcript(WORKER, cut_line(), json.dumps({"type": "user", "message": {}}))
    assert polled(working) == ([], {WORKER: "working"})


def test_a_busy_worker_whose_resumes_failed_is_ended(working):
    working.transcript(WORKER, cut_line())
    listing(working, worker(state="working", status="busy"))
    record(working, 3)
    line = f"session pilot-login ({WORKER}) is idle: its resume after the limit failed 3 times"
    assert polled(working) == ([line], {WORKER: "idle"})


def test_a_fable_only_cut_worker_busy_with_a_background_task_is_stuck_after_15_minutes(working):
    task = '{"content": "Command running in background with ID: b1"}'
    path = working.transcript(WORKER, task, cut_line("seven_day_overage_included"))
    listing(working, worker(state="working", status="busy"))
    assert polled(working) == ([], {WORKER: "working"})
    age(path, 15)
    line = f"session pilot-login ({WORKER}) is stuck: idle on a pending wait for 15 minutes"
    assert polled(working, times=2) == ([line], {WORKER: "working"})


def test_a_busy_worker_with_an_api_error_that_is_no_limit_is_working(working):
    working.transcript(WORKER, cut_line(error="server_error", quotaLimits=None))
    listing(working, worker(state="working", status="busy"))
    assert polled(working) == ([], {WORKER: "working"})


@pytest.mark.parametrize("listed, state", [
    ({}, "blocked"), ({"state": "working", "status": "idle"}, "idle"), ({"state": "working"}, "idle"),
])
def test_three_failed_resumes_end_the_worker_with_one_line(working, listed, state):
    working.transcript(WORKER, '{"content": "Command running in background with ID: b1"}', cut_line())
    listing(working, worker(**listed))
    record(working, 2)
    assert polled(working, times=2) == ([], {WORKER: "limited"})
    record(working, 3)
    line = f"session pilot-login ({WORKER}) is {state}: its resume after the limit failed 3 times"
    assert polled(working) == ([line], {WORKER: state})
    assert polled(working, times=3) == (
        [line, "item 1. Login page is not moving, not waiting on Juan and not waiting on a time"], {WORKER: state},
    )


def test_failures_for_an_earlier_reset_do_not_count(working):
    working.transcript(WORKER, cut_line())
    listing(working, worker())
    record(working, 3, RESET - 18000)
    assert polled(working) == ([], {WORKER: "limited"})


def test_a_copy_left_by_a_failed_resume_is_not_managed(working):
    working.transcript(WORKER, cut_line())
    listing(working, worker(), worker(OLD, startedAt=2000))
    record(working, 1, copies=[OLD[:8]])
    assert polled(working) == ([], {WORKER: "limited"})


def test_an_unreadable_keeper_record_counts_as_empty(working):
    working.transcript(WORKER, cut_line())
    listing(working, worker())
    for text in ("{not json", "[]"):
        (working.dir / "keeper.json").write_text(text)
        assert polled(working) == ([], {WORKER: "limited"})
