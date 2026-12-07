import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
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
    """A pilot folder with orders.md and an outbox holding (item name, kind, state) entries."""
    (tmp_path / "orders.md").write_text(orders)
    items = [{"ref": f"r{i}", "kind": kind, "item": name, "text": "?", "state": state}
             for i, (name, kind, state) in enumerate(questions)]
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
                 ("Report", "decision", "later"), ("Summary", "decision", "closed")]
    news, state = items(day_folder(tmp_path, orders, questions), None, {}, NOW)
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
