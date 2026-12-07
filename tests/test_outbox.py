import itertools
import json
import subprocess
import sys
from pathlib import Path

import pytest

OUTBOX = Path(__file__).resolve().parent.parent / "pilot" / "outbox.py"
DAY = (
    "# Day 2026-12-07\n"
    "## 1. Login page\n- [login-page] ease: build the login page\n"
    "## 2. Deploy\n- [deploy] ease: deploy it\n"
    "## 3. Old table\n"
    "## 4. Backup\n"
)


def outbox(folder, *args):
    return subprocess.run(
        [sys.executable, str(OUTBOX), "--dir", str(folder), *args], capture_output=True, text=True
    )


def day(folder, text=DAY):
    (folder / "orders.md").write_text(text)


def add(folder, kind, ref, text, item=1):
    if not (folder / "orders.md").exists():
        day(folder)
    result = outbox(folder, "add", "--kind", kind, "--item", str(item), "--ref", ref, *text.split())
    assert result.returncode == 0, result.stderr
    return result


def states(folder):
    return {item["ref"]: item["state"] for item in json.loads((folder / "outbox.json").read_text())["items"]}


def test_add_takes_14_words_and_refuses_15_leaving_the_file_unchanged(tmp_path):
    assert add(tmp_path, "decision", "a.md#1", " ".join(["word"] * 14)).stdout == "added\n"
    before = (tmp_path / "outbox.json").read_bytes()
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "2", "--ref", "a.md#2", *["word"] * 15)
    assert result.returncode != 0
    assert result.stderr == "outbox: item has 15 words; the limit is 14\n"
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_add_refuses_an_empty_item(tmp_path):
    day(tmp_path)
    result = outbox(tmp_path, "add", "--kind", "result", "--item", "1", "--ref", "a.md#1")
    assert result.returncode == 1
    assert result.stderr == "outbox: item has 0 words; the limit is 14\n"
    assert not (tmp_path / "outbox.json").exists()


def test_add_needs_an_item_of_the_day(tmp_path):
    day(tmp_path)
    for args in (["--item", "9"], []):
        result = outbox(tmp_path, "add", "--kind", "decision", *args, "--ref", "a.md#1", "Merge", "PR", "3?")
        assert result.returncode != 0
    assert result.stderr.endswith("the following arguments are required: --item\n")
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "9", "--ref", "a.md#1", "Merge", "PR", "3?")
    assert result.stderr == "outbox: no item 9 in orders.md\n"
    assert not (tmp_path / "outbox.json").exists()


def test_add_joins_words_with_single_spaces(tmp_path):
    day(tmp_path)
    outbox(tmp_path, "add", "--kind", "decision", "--item", "1", "--ref", "a.md#1", "Merge  PR 3?", "yes")
    assert outbox(tmp_path, "compose").stdout == "1 need you\n1. Login page: Merge PR 3? yes\n"


def test_duplicate_ref_is_a_no_op(tmp_path):
    add(tmp_path, "decision", "a.md#1", "Merge PR 3?")
    outbox(tmp_path, "close", "1")
    before = (tmp_path / "outbox.json").read_bytes()
    result = add(tmp_path, "decision", "a.md#1", "Something else")
    assert result.stdout == "already in the outbox\n"
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_an_item_has_at_most_one_open_question(tmp_path):
    add(tmp_path, "decision", "d1", "Merge PR 3?")
    before = (tmp_path / "outbox.json").read_bytes()
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "1", "--ref", "d2", "Drop", "the", "table?")
    assert result.returncode == 1
    assert result.stderr == "outbox: item 1 already has an open question\n"
    assert (tmp_path / "outbox.json").read_bytes() == before
    add(tmp_path, "result", "r1", "Login PR is ready")
    assert outbox(tmp_path, "close", "1").returncode == 0
    add(tmp_path, "decision", "d2", "Drop the table?")


@pytest.mark.parametrize(
    "text, word",
    [
        ("Pick A or B?", "B?"),
        ("Option b: retry the call?", "b:"),
        ("Restart pilot-login now?", "pilot-login"),
        ("Merge login-page into dev?", "login-page"),
        ("Read plan.md first?", "plan.md"),
        ("Approve /w/a-decisions.md#7 now?", "/w/a-decisions.md#7"),
        ("Open ~/ease/notes now?", "~/ease/notes"),
        ("Stop 11111111-1111-1111-1111-111111111111 now?", "11111111-1111-1111-1111-111111111111"),
    ],
)
def test_a_question_with_a_bare_letter_or_an_internal_name_is_refused(tmp_path, text, word):
    day(tmp_path)
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "1", "--ref", "d1", *text.split())
    assert result.returncode == 1
    assert result.stderr == f"outbox: {word!r} is a bare letter or an internal name; say it in plain words\n"
    assert not (tmp_path / "outbox.json").exists()


@pytest.mark.parametrize(
    "text",
    [
        "Pilot is full. Type /ease:pilot stop, then /clear, then /ease:pilot.",
        "A worker failed to start. Try again?",
        "Run the new tests on stage, or wait for a build?",
        "Deploy to dev/prod now? I checked it.",
    ],
)
def test_a_plain_question_is_added(tmp_path, text):
    add(tmp_path, "decision", "d1", text)


def test_compose_lists_the_items_in_his_order_with_his_numbers_and_names(tmp_path):
    add(tmp_path, "result", "r1", "Login PR is ready", item=2)
    add(tmp_path, "decision", "d1", "Merge PR 3?", item=3)
    add(tmp_path, "result", "r2", "Deploy finished", item=1)
    add(tmp_path, "decision", "d2", "Drop the old table?", item=2)
    assert outbox(tmp_path, "compose").stdout == (
        "4 need you\n1. Login page: Deploy finished\n2. Deploy: Drop the old table?\n"
        "2. Deploy: Login PR is ready\n3. Old table: Merge PR 3?\n"
    )


def test_compose_takes_the_number_from_the_day_as_it_is_now(tmp_path):
    add(tmp_path, "decision", "d1", "Merge PR 3?", item=2)
    day(tmp_path, "# Day 2026-12-08\n## 1. Deploy (closed)\n## 2. Login page\n")
    assert outbox(tmp_path, "compose").stdout == "1 need you\n1. Deploy: Merge PR 3?\n"
    day(tmp_path, "# Day 2026-12-09\n## 1. Something else\n")
    assert outbox(tmp_path, "compose").stdout == "1 need you\nDeploy: Merge PR 3?\n"


def test_compose_leaves_out_closed_items_and_prints_nothing_when_none_is_open(tmp_path):
    assert outbox(tmp_path, "compose").stdout == ""
    add(tmp_path, "decision", "d1", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d2", "Drop the old table?", item=3)
    outbox(tmp_path, "drop", "d1")
    assert outbox(tmp_path, "compose").stdout == "1 need you\n3. Old table: Drop the old table?\n"
    outbox(tmp_path, "drop", "d2")
    assert outbox(tmp_path, "compose").stdout == ""


def write_sent(folder):
    """An outbox whose last message sent two questions and a result."""
    day(folder)
    items = [
        {"ref": "d1", "kind": "decision", "item": "Old table", "text": "Drop the old table?", "state": "sent"},
        {"ref": "d2", "kind": "decision", "item": "Login page", "text": "Merge PR 3?", "state": "sent"},
        {"ref": "r1", "kind": "result", "item": "Deploy", "text": "Deploy finished", "state": "closed"},
    ]
    (folder / "outbox.json").write_text(json.dumps({"items": items}))


def test_list_prints_the_open_items_by_his_numbers(tmp_path):
    write_sent(tmp_path)
    assert outbox(tmp_path, "list").stdout == (
        "1. Login page: Merge PR 3? [decision] d2 (sent)\n3. Old table: Drop the old table? [decision] d1 (sent)\n"
    )


def test_close_by_item_number_closes_that_items_question(tmp_path):
    write_sent(tmp_path)
    result = outbox(tmp_path, "close", "3")
    assert result.returncode == 0, result.stderr
    assert states(tmp_path) == {"d1": "closed", "d2": "sent", "r1": "closed"}


def test_close_an_item_with_no_open_question_changes_nothing(tmp_path):
    write_sent(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    for number in ("2", "9"):
        result = outbox(tmp_path, "close", "1", number)
        assert result.returncode == 1
        assert result.stderr == f"outbox: item {number} has no open question\n"
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_one_message_at_a_time(tmp_path):
    write_sent(tmp_path)
    add(tmp_path, "decision", "d3", "Keep the backup?", item=4)
    add(tmp_path, "result", "r2", "Login PR is ready", item=2)
    assert outbox(tmp_path, "compose").stdout == ""
    outbox(tmp_path, "close", "3")
    assert outbox(tmp_path, "compose").stdout == ""
    outbox(tmp_path, "close", "1")
    assert outbox(tmp_path, "compose").stdout == (
        "2 need you\n2. Deploy: Login PR is ready\n4. Backup: Keep the backup?\n"
    )


def test_later_lets_the_next_message_go_with_the_open_questions_in_it(tmp_path):
    write_sent(tmp_path)
    assert outbox(tmp_path, "later").returncode == 0
    assert states(tmp_path) == {"d1": "later", "d2": "later", "r1": "closed"}
    assert outbox(tmp_path, "compose").stdout == ""
    add(tmp_path, "decision", "d3", "Keep the backup?", item=4)
    assert outbox(tmp_path, "compose").stdout == (
        "3 need you\n1. Login page: Merge PR 3?\n3. Old table: Drop the old table?\n4. Backup: Keep the backup?\n"
    )
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "1", "--ref", "d4", "Rename", "the", "page?")
    assert result.stderr == "outbox: item 1 already has an open question\n"


def test_drop_by_ref(tmp_path):
    add(tmp_path, "decision", "/w/a-decisions.md#7", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "/w/a-decisions.md#8", "Drop the old table?", item=3)
    result = outbox(tmp_path, "drop", "/w/a-decisions.md#7")
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert states(tmp_path) == {"/w/a-decisions.md#7": "closed", "/w/a-decisions.md#8": "new"}


def test_drop_by_file_closes_every_ref_of_that_file(tmp_path):
    add(tmp_path, "decision", "/w/a-decisions.md#7", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "/w/a-decisions.md#8", "Drop the old table?", item=2)
    add(tmp_path, "decision", "/w/a-decisions.md.bak#1", "Keep the backup?", item=3)
    add(tmp_path, "decision", "/w/b-decisions.md#1", "Rename the repo?", item=4)
    result = outbox(tmp_path, "drop", "--file", "/w/a-decisions.md")
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert states(tmp_path) == {
        "/w/a-decisions.md#7": "closed",
        "/w/a-decisions.md#8": "closed",
        "/w/a-decisions.md.bak#1": "new",
        "/w/b-decisions.md#1": "new",
    }


def test_an_item_saved_without_a_name_still_composes(tmp_path):
    day(tmp_path)
    items = [{"ref": "old", "kind": "decision", "text": "Merge PR 3?", "state": "new"}]
    (tmp_path / "outbox.json").write_text(json.dumps({"items": items, "last_push": []}))
    assert outbox(tmp_path, "compose").stdout == "1 need you\nMerge PR 3?\n"
    add(tmp_path, "decision", "d1", "Drop the old table?")


PILOT = "pilot-session-1"


def hook(folder, command, payload):
    return subprocess.run(
        [sys.executable, str(OUTBOX), "--dir", str(folder), command],
        input=json.dumps(payload), capture_output=True, text=True,
    )


CLAUDE_URL = "https://claude.ai/code/session_abc"
TRANSCRIPTS = itertools.count(1)
ON = object()  # the default transcript_path: a fresh transcript with Remote Control on


def transcript(folder, url, attachment=True):
    """A transcript with a user line and, when attachment is True, a remote_session_change to url."""
    path = Path(folder) / f"transcript-{next(TRANSCRIPTS)}.jsonl"
    lines = [{"type": "user", "message": {"role": "user", "content": "hi"}}]
    if attachment:
        lines.append({"type": "attachment", "attachment": {"type": "remote_session_change", "url": url}})
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return str(path)


def with_transcript(folder, payload, transcript_path):
    """Adds transcript_path to the payload; None leaves the key out."""
    if transcript_path is ON:
        transcript_path = transcript(folder, CLAUDE_URL)
    if transcript_path is not None:
        payload["transcript_path"] = transcript_path
    return payload


def push(folder, message, session_id=PILOT, tool_name="PushNotification", transcript_path=ON):
    payload = {"session_id": session_id, "hook_event_name": "PreToolUse", "tool_name": tool_name,
               "tool_input": {"message": message}}
    return hook(folder, "push-check", with_transcript(folder, payload, transcript_path))


def stop(folder, session_id=PILOT, stop_hook_active=False, transcript_path=ON, last_assistant_message=None):
    payload = {"session_id": session_id, "hook_event_name": "Stop", "stop_hook_active": stop_hook_active}
    if last_assistant_message is not None:
        payload["last_assistant_message"] = last_assistant_message
    return hook(folder, "stop-check", with_transcript(folder, payload, transcript_path))


def pilot_outbox(folder):
    """A pilot folder with one new decision and one new result."""
    (folder / "pilot.session").write_text(PILOT + "\n")
    add(folder, "result", "r1", "Login PR is ready", item=2)
    add(folder, "decision", "d1", "Merge PR 3?", item=1)
    return "2 need you\n1. Login page: Merge PR 3?\n2. Deploy: Login PR is ready"


def test_push_with_wrong_text_is_refused_with_the_composed_push(tmp_path):
    composed = pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    result = push(tmp_path, "Hey, PR 3 is waiting for you to merge it")
    assert result.returncode == 2
    assert result.stderr == f"Push refused: send exactly the composed push:\n{composed}\n"
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_exact_push_passes_and_is_recorded_as_sent(tmp_path):
    composed = pilot_outbox(tmp_path)
    result = push(tmp_path, composed)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "" and result.stderr == ""
    state = json.loads((tmp_path / "outbox.json").read_text())
    assert states(tmp_path) == {"r1": "closed", "d1": "sent"}
    assert [entry["text"] for entry in state["sent"]] == [composed]
    assert state["sent"][0]["at"]


def test_every_push_is_refused_while_no_item_is_new(tmp_path):
    composed = pilot_outbox(tmp_path)
    assert push(tmp_path, composed).returncode == 0
    for message in [composed, "1 need you\n1. Login page: Merge PR 3?", "Worker started"]:
        result = push(tmp_path, message)
        assert result.returncode == 2
        assert result.stderr == "Push refused: nothing to send, because no item is new or Juan has not answered the last message.\n"


def test_a_new_item_waits_while_the_last_message_has_an_open_question(tmp_path):
    composed = pilot_outbox(tmp_path)
    assert push(tmp_path, composed).returncode == 0
    add(tmp_path, "decision", "d2", "Drop the old table?", item=3)
    result = stop(tmp_path)
    assert (result.returncode, result.stdout) == (0, "")
    result = push(tmp_path, "1 need you\n3. Old table: Drop the old table?")
    assert result.returncode == 2
    assert result.stderr == "Push refused: nothing to send, because no item is new or Juan has not answered the last message.\n"
    assert outbox(tmp_path, "close", "1").returncode == 0
    assert push(tmp_path, "1 need you\n3. Old table: Drop the old table?").returncode == 0


def test_push_is_refused_with_an_empty_outbox(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    result = push(tmp_path, "Worker restarted")
    assert result.returncode == 2
    assert result.stderr == "Push refused: nothing to send, because no item is new or Juan has not answered the last message.\n"


def test_push_check_lets_other_tools_through(tmp_path):
    pilot_outbox(tmp_path)
    result = push(tmp_path, "anything", tool_name="Bash")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_push_check_error_is_one_refusal_line(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    (tmp_path / "outbox.json").write_text("{not json")
    result = push(tmp_path, "anything")
    assert result.returncode == 2
    assert result.stderr.startswith("Push refused: outbox error (")
    assert result.stderr.count("\n") == 1


def test_stop_is_blocked_while_a_new_item_exists_and_passes_once_sent(tmp_path):
    composed = pilot_outbox(tmp_path)
    for active in [False, True]:
        result = stop(tmp_path, stop_hook_active=active)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {
            "decision": "block",
            "reason": "The outbox has an unsent new item. Call PushNotification with exactly this message:\n"
            + composed,
        }
    assert push(tmp_path, composed).returncode == 0
    result = stop(tmp_path)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_stop_check_error_lets_the_stop_through(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    (tmp_path / "outbox.json").write_text("{not json")
    result = stop(tmp_path)
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr


def test_hooks_allow_everything_outside_the_pilot_session(tmp_path):
    pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    for result in [push(tmp_path, "anything", session_id="other"), stop(tmp_path, session_id="other")]:
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    (tmp_path / "pilot.session").unlink()
    for result in [push(tmp_path, "anything"), stop(tmp_path)]:
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert (tmp_path / "outbox.json").read_bytes() == before


REMOTE_CONTROL_REFUSAL = (
    "Push refused: Remote Control is off, so send no push. "
    "End your reply with exactly the output of outbox.py compose.\n"
)
OFF_REASON = "Remote Control is off, so send no PushNotification. End your reply with exactly this text:\n"
ON_REASON = "The outbox has an unsent new item. Call PushNotification with exactly this message:\n"

OFF_TRANSCRIPTS = {
    "url null": lambda folder: transcript(folder, None),
    "other url": lambda folder: transcript(folder, "https://example.com/code/session_abc"),
    "no line": lambda folder: transcript(folder, None, attachment=False),
    "missing file": lambda folder: str(folder / "missing.jsonl"),
    "no transcript_path": lambda folder: None,
}


def off(folder):
    return transcript(folder, None)


def without_at(state):
    return {**state, "sent": [{key: value for key, value in entry.items() if key != "at"} for entry in state["sent"]]}


@pytest.mark.parametrize("off_transcript", OFF_TRANSCRIPTS.values(), ids=OFF_TRANSCRIPTS.keys())
def test_push_is_refused_while_remote_control_is_off(tmp_path, off_transcript):
    composed = pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    result = push(tmp_path, composed, transcript_path=off_transcript(tmp_path))
    assert result.returncode == 2
    assert result.stderr == REMOTE_CONTROL_REFUSAL
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_remote_control_off_stop_asks_for_the_push_in_the_reply_and_passes_once_it_is_there(tmp_path):
    composed = pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    result = stop(tmp_path, transcript_path=off(tmp_path))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"decision": "block", "reason": OFF_REASON + composed}
    assert (tmp_path / "outbox.json").read_bytes() == before
    result = stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message="Two things need you.\n" + composed)
    assert (result.returncode, result.stdout) == (0, "")
    result = stop(tmp_path, transcript_path=off(tmp_path))
    assert (result.returncode, result.stdout) == (0, "")


def test_chat_push_is_recorded_like_a_real_push(tmp_path):
    chat, real = tmp_path / "chat", tmp_path / "real"
    chat.mkdir()
    real.mkdir()
    composed = pilot_outbox(chat)
    assert pilot_outbox(real) == composed
    assert stop(chat, transcript_path=off(chat), last_assistant_message="Two things need you.\n" + composed).stdout == ""
    assert push(real, composed).returncode == 0
    state = json.loads((chat / "outbox.json").read_text())
    assert states(chat) == {"r1": "closed", "d1": "sent"}
    assert [entry["text"] for entry in state["sent"]] == [composed]
    assert state["sent"][0]["at"]
    assert without_at(state) == without_at(json.loads((real / "outbox.json").read_text()))
    assert outbox(chat, "list").stdout == "1. Login page: Merge PR 3? [decision] d1 (sent)\n"
    assert outbox(chat, "close", "1").returncode == 0
    assert states(chat) == {"r1": "closed", "d1": "closed"}


def test_remote_control_on_later_pushes_every_open_item(tmp_path):
    composed = pilot_outbox(tmp_path)
    assert stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=composed).stdout == ""
    add(tmp_path, "decision", "d2", "Drop the old table?", item=3)
    assert stop(tmp_path).stdout == ""
    assert outbox(tmp_path, "later").returncode == 0
    later = "2 need you\n1. Login page: Merge PR 3?\n3. Old table: Drop the old table?"
    result = stop(tmp_path)
    assert json.loads(result.stdout) == {"decision": "block", "reason": ON_REASON + later}
    result = push(tmp_path, later)
    assert result.returncode == 0, result.stderr
    assert states(tmp_path) == {"r1": "closed", "d1": "sent", "d2": "sent"}


def test_remote_control_command_reads_the_session_transcript(tmp_path):
    project = tmp_path / "projects" / "-x"
    project.mkdir(parents=True)
    for url, attachment, expected in [(CLAUDE_URL, True, "on\n"), (None, True, "off\n"), (None, False, "off\n")]:
        Path(transcript(project, url, attachment)).replace(project / "abc.jsonl")
        result = outbox(tmp_path, "remote-control", str(tmp_path), "abc")
        assert (result.returncode, result.stdout) == (0, expected), result.stderr
    result = outbox(tmp_path, "remote-control", str(tmp_path), "missing")
    assert (result.returncode, result.stdout) == (0, "off\n"), result.stderr


def test_stop_check_error_lets_the_stop_through_while_remote_control_is_off(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    (tmp_path / "outbox.json").write_text("{not json")
    result = stop(tmp_path, transcript_path=off(tmp_path))
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr
