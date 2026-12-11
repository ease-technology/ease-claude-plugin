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


ENTRY = (
    "{n}. **ASK JUAN: merge PR 3.**\n"
    "   What: PR 3, the new login page.\n"
    "   Found: all 40 tests pass.\n"
    "   Yes: it goes live for every client.\n"
    "   No: it stays on the branch.\n"
    "   Run: `gh pr merge 3`\n"
    "   Merge PR 3 into main?\n"
)
PARTS = {
    "what": "PR 3, the new login page.",
    "found": "all 40 tests pass.",
    "yes": "it goes live for every client.",
    "no": "it stays on the branch.",
    "run": "`gh pr merge 3`",
    "question": "Merge PR 3 into main?",
}


def outbox(folder, *args):
    """Runs the outbox inside the folder, so a ref like d.md#1 names a file there."""
    return subprocess.run(
        [sys.executable, str(OUTBOX), "--dir", str(folder), *args], capture_output=True, text=True, cwd=folder
    )


def day(folder, text=DAY):
    (folder / "orders.md").write_text(text)


def write_entry(folder, ref, text=ENTRY):
    """Appends the entry of ref <file>#<n> to its file in the folder."""
    name, number = ref.split("#")
    with open(folder / name, "a") as file:
        file.write(text.format(n=number))


def add(folder, kind, ref, text, item=1):
    """Adds an item; a question whose ref is `<file>#<n>` first gets a whole ASK JUAN entry there."""
    if not (folder / "orders.md").exists():
        day(folder)
    if kind == "decision" and "#" in ref and f"{ref.split('#')[1]}. " not in read(folder / ref.split("#")[0]):
        write_entry(folder, ref)
    result = outbox(folder, "add", "--kind", kind, "--item", str(item), "--ref", ref, *text.split())
    assert result.returncode == 0, result.stderr
    return result


def read(path):
    return path.read_text() if path.exists() else ""


def items(folder):
    return {item["ref"]: item for item in json.loads((folder / "outbox.json").read_text())["items"]}


def states(folder):
    return {ref: item["state"] for ref, item in items(folder).items()}


def refuse(folder, ref, *words, item=1):
    """A refused add of a question: its exit code is 1 and outbox.json is byte-identical. Returns stderr."""
    before = read(folder / "outbox.json")
    result = outbox(folder, "add", "--kind", "decision", "--item", str(item), "--ref", ref, *(words or ["Merge", "PR", "3?"]))
    assert result.returncode == 1, result.stdout
    assert read(folder / "outbox.json") == before
    return result.stderr


def test_add_takes_14_words_and_refuses_15_leaving_the_file_unchanged(tmp_path):
    assert add(tmp_path, "decision", "a.md#1", " ".join(["word"] * 14)).stdout == "added\n"
    write_entry(tmp_path, "a.md#2")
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
        result = outbox(tmp_path, "add", "--kind", "result", *args, "--ref", "a.md#1", "Merge", "PR", "3?")
        assert result.returncode != 0
    assert result.stderr.endswith("the following arguments are required: --item\n")
    result = outbox(tmp_path, "add", "--kind", "result", "--item", "9", "--ref", "a.md#1", "Merge", "PR", "3?")
    assert result.stderr == "outbox: no item 9 in orders.md\n"
    assert not (tmp_path / "outbox.json").exists()


def test_add_joins_words_with_single_spaces(tmp_path):
    day(tmp_path)
    write_entry(tmp_path, "a.md#1")
    outbox(tmp_path, "add", "--kind", "decision", "--item", "1", "--ref", "a.md#1", "Merge  PR 3?", "yes")
    assert outbox(tmp_path, "compose").stdout == "1 need you\n1. Login page: Merge PR 3? yes\n"


def test_duplicate_ref_is_a_no_op(tmp_path):
    add(tmp_path, "decision", "a.md#1", "Merge PR 3?")
    outbox(tmp_path, "close", "1")
    before = (tmp_path / "outbox.json").read_bytes()
    result = add(tmp_path, "decision", "a.md#1", "Something else")
    assert result.stdout == "already in the outbox\n"
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_a_question_is_stored_whole_and_outlives_its_file(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?")
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    (tmp_path / "d.md").unlink()
    item = items(tmp_path)["d.md#1"]
    assert item.pop("at").endswith("+00:00")
    assert item == {
        "ref": "d.md#1", "kind": "decision", "item": "Login page", "text": "Merge PR 3?", "state": "open",
        **PARTS, "pushed": False, "shown": False,
    }


def test_a_built_line_a_missing_run_line_and_a_long_question_are_stored_as_written(tmp_path):
    day(tmp_path)
    (tmp_path / "d.md").write_text(
        "# Autopilot: login (session abc)\n\n"
        "1. **Something else.** Why.\n"
        "2. ASK JUAN: deploy the login page.\n"
        "What: the login page,\n  on stage since Monday.\n"
        "Built: the page and its tests.\n"
        "Yes: clients see it today.\n"
        "No: it waits for the next release.\n"
        "\nDeploy it today?\nThe release is on Friday.\n"
        "3. **heavy: started the tests.**\n"
        "Yes: not part of entry 2.\n"
    )
    add(tmp_path, "decision", "d.md#2", "Deploy the login page today?")
    item = items(tmp_path)["d.md#2"]
    assert {key: item.get(key) for key in ("what", "found", "built", "yes", "no", "run", "question")} == {
        "what": "the login page, on stage since Monday.",
        "found": None,
        "built": "the page and its tests.",
        "yes": "clients see it today.",
        "no": "it waits for the next release.",
        "run": None,
        "question": "Deploy it today?\nThe release is on Friday.",
    }


@pytest.mark.parametrize(
    "ref, text, error",
    [
        ("missing.md#1", None, "outbox: the entry at missing.md#1 cannot be read\n"),
        ("d.md#2", ENTRY, "outbox: the entry at d.md#2 cannot be read\n"),
        ("d.md", ENTRY, "outbox: the entry at d.md cannot be read\n"),
        ("d.md#1", "{n}. **Merged PR 3.** Why.\n", "outbox: the entry at d.md#1 does not start with ASK JUAN\n"),
        ("d.md#1", ENTRY.replace("   What: PR 3, the new login page.\n", ""), "outbox: the entry at d.md#1 lacks What:\n"),
        ("d.md#1", ENTRY.replace("Found: all 40 tests pass.", "Found:"), "outbox: the entry at d.md#1 lacks Found: or Built:\n"),
        ("d.md#1", ENTRY.replace("Yes: it goes live for every client.", "Yes:  "), "outbox: the entry at d.md#1 lacks Yes:\n"),
        ("d.md#1", ENTRY.replace("   No: it stays on the branch.\n", ""), "outbox: the entry at d.md#1 lacks No:\n"),
        ("d.md#1", "{n}. **ASK JUAN: merge PR 3.** Run: `gh pr merge 3`\n", "outbox: the entry at d.md#1 lacks What:, Found: or Built:, Yes:, No:\n"),
    ],
)
def test_a_question_whose_entry_is_unreadable_or_not_whole_is_refused(tmp_path, ref, text, error):
    add(tmp_path, "decision", "other.md#1", "Drop the old table?", item=3)
    if text:
        (tmp_path / "d.md").write_text(text.format(n=1))
    assert refuse(tmp_path, ref) == error


def test_a_result_stores_its_entry_word_for_word_when_the_ref_can_be_read(tmp_path):
    day(tmp_path)
    (tmp_path / "d.md").write_text("1. **Told Juan when the deploy is done.**\n   It finished at 14:02,  with 3 warnings.\n2. Next.\n")
    add(tmp_path, "result", "d.md#1", "Deploy finished")
    add(tmp_path, "result", "r1", "Login PR is ready", item=2)
    stored = items(tmp_path)
    assert stored["d.md#1"]["entry"] == "**Told Juan when the deploy is done.**\n   It finished at 14:02,  with 3 warnings."
    assert "entry" not in stored["r1"]
    for item in stored.values():
        assert (item["state"], item["pushed"], item["shown"], item["at"][-6:]) == ("open", False, False, "+00:00")
    assert [item["text"] for item in stored.values()] == ["Deploy finished", "Login PR is ready"]


def letters(folder):
    return {ref: item.get("letter") for ref, item in items(folder).items()}


def test_a_second_question_is_accepted_and_the_questions_of_one_item_get_letters(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=2)
    add(tmp_path, "decision", "d.md#2", "Keep the backup?", item=4)
    assert letters(tmp_path) == {"d.md#1": None, "d.md#2": None}
    add(tmp_path, "decision", "d.md#3", "Drop the old table?", item=2)
    assert letters(tmp_path) == {"d.md#1": "a", "d.md#2": None, "d.md#3": "b"}
    assert states(tmp_path) == {"d.md#1": "open", "d.md#2": "open", "d.md#3": "open"}
    assert outbox(tmp_path, "compose").stdout == (
        "3 need you\n2. Deploy: Merge PR 3?\n2. Deploy: Drop the old table?\n4. Backup: Keep the backup?\n"
    )


def test_a_letter_never_changes_and_a_new_question_takes_the_one_after_the_highest_open(tmp_path):
    for number in (1, 2, 3):
        add(tmp_path, "decision", f"d.md#{number}", "Merge PR 3?")
    assert outbox(tmp_path, "close", "1.a").returncode == 0
    assert outbox(tmp_path, "close", "1.c").returncode == 0
    add(tmp_path, "decision", "d.md#4", "Merge PR 3?")
    assert letters(tmp_path) == {"d.md#1": "a", "d.md#2": "b", "d.md#3": "c", "d.md#4": "c"}
    assert outbox(tmp_path, "close", "1.b", "1.c").returncode == 0
    add(tmp_path, "decision", "d.md#5", "Merge PR 3?")
    assert letters(tmp_path)["d.md#5"] is None


def test_later_is_not_a_command(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?")
    result = outbox(tmp_path, "later")
    assert result.returncode == 2
    assert "invalid choice: 'later'" in result.stderr
    assert states(tmp_path) == {"d.md#1": "open"}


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
    write_entry(tmp_path, "d.md#1")
    assert refuse(tmp_path, "d.md#1", *text.split()) == (
        f"outbox: {word!r} is a bare letter or an internal name; say it in plain words\n"
    )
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
    add(tmp_path, "decision", "d.md#1", text)


def test_compose_lists_the_items_in_his_order_with_his_numbers_and_names(tmp_path):
    add(tmp_path, "result", "r1", "Login PR is ready", item=2)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=3)
    add(tmp_path, "result", "r2", "Deploy finished", item=1)
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=2)
    assert outbox(tmp_path, "compose").stdout == (
        "4 need you\n1. Login page: Deploy finished\n2. Deploy: Drop the old table?\n"
        "2. Deploy: Login PR is ready\n3. Old table: Merge PR 3?\n"
    )


def test_compose_takes_the_number_from_the_day_as_it_is_now(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=2)
    day(tmp_path, "# Day 2026-12-08\n## 1. Deploy (closed)\n## 2. Login page\n")
    assert outbox(tmp_path, "compose").stdout == "1 need you\n1. Deploy: Merge PR 3?\n"
    day(tmp_path, "# Day 2026-12-09\n## 1. Something else\n")
    assert outbox(tmp_path, "compose").stdout == "1 need you\nDeploy: Merge PR 3?\n"


def test_compose_leaves_out_closed_items_and_prints_nothing_when_none_is_open(tmp_path):
    assert outbox(tmp_path, "compose").stdout == ""
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    outbox(tmp_path, "drop", "d.md#1")
    assert outbox(tmp_path, "compose").stdout == "1 need you\n3. Old table: Drop the old table?\n"
    outbox(tmp_path, "drop", "d.md#2")
    assert outbox(tmp_path, "compose").stdout == ""


def write_sent(folder):
    """An outbox saved before states were open and closed: two sent questions and a closed result."""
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
        "1. Login page: Merge PR 3? [decision] d2 (open)\n3. Old table: Drop the old table? [decision] d1 (open)\n"
    )


def test_close_by_item_number_closes_that_items_question(tmp_path):
    write_sent(tmp_path)
    result = outbox(tmp_path, "close", "3")
    assert result.returncode == 0, result.stderr
    assert states(tmp_path) == {"d1": "closed", "d2": "open", "r1": "closed"}


def test_close_an_item_with_no_open_question_changes_nothing(tmp_path):
    write_sent(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    for number in ("2", "9"):
        result = outbox(tmp_path, "close", "1", number)
        assert result.returncode == 1
        assert result.stderr == f"outbox: item {number} has no open question\n"
    assert (tmp_path / "outbox.json").read_bytes() == before


@pytest.mark.parametrize("old", ["new", "sent", "later"])
def test_the_old_states_are_read_as_open(tmp_path, old):
    day(tmp_path)
    saved = [{"ref": "d1", "kind": "decision", "item": "Old table", "text": "Drop the old table?", "state": old}]
    (tmp_path / "outbox.json").write_text(json.dumps({"items": saved}))
    assert outbox(tmp_path, "list").stdout == "3. Old table: Drop the old table? [decision] d1 (open)\n"
    add(tmp_path, "result", "r1", "Login PR is ready", item=2)
    assert states(tmp_path) == {"d1": "open", "r1": "open"}
    assert items(tmp_path)["d1"]["pushed"] == (old != "new")


def test_close_stores_the_answer_and_the_question_is_never_asked_again(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=2)
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=2)
    result = outbox(tmp_path, "close", "2.a", "--answer", "yes, merge")
    assert result.returncode == 0, result.stderr
    stored = items(tmp_path)
    assert (stored["d.md#1"]["state"], stored["d.md#1"]["answer"]) == ("closed", "yes, merge")
    assert stored["d.md#2"]["state"] == "open" and "answer" not in stored["d.md#2"]
    assert outbox(tmp_path, "compose").stdout == "1 need you\n2. Deploy: Drop the old table?\n"
    before = (tmp_path / "outbox.json").read_bytes()
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "2", "--ref", "d.md#1", "Merge", "PR", "3?")
    assert (result.returncode, result.stdout, result.stderr) == (1, "", "already answered: yes, merge\n")
    assert (tmp_path / "outbox.json").read_bytes() == before
    assert add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=2).stdout == "already in the outbox\n"


def test_close_by_number_alone_closes_a_lone_question_and_refuses_several(tmp_path):
    for number in (1, 2):
        add(tmp_path, "decision", f"d.md#{number}", "Merge PR 3?", item=2)
    add(tmp_path, "decision", "d.md#3", "Keep the backup?", item=4)
    before = (tmp_path / "outbox.json").read_bytes()
    result = outbox(tmp_path, "close", "4", "2", "--answer", "yes")
    assert result.returncode == 1
    assert result.stderr == "outbox: item 2 has several open questions: 2.a, 2.b\n"
    for target, error in [("2.c", "outbox: item 2.c has no open question\n"), ("4.a", "outbox: item 4.a has no open question\n")]:
        result = outbox(tmp_path, "close", target)
        assert (result.returncode, result.stderr) == (1, error)
    assert outbox(tmp_path, "close", "2.").returncode == 2
    assert (tmp_path / "outbox.json").read_bytes() == before
    assert outbox(tmp_path, "close", "4", "2.a").returncode == 0
    assert states(tmp_path) == {"d.md#1": "closed", "d.md#2": "open", "d.md#3": "closed"}
    assert outbox(tmp_path, "close", "2", "--answer", "no").returncode == 0
    assert items(tmp_path)["d.md#2"]["answer"] == "no"


def test_drop_by_ref(tmp_path):
    add(tmp_path, "result", "/w/a-decisions.md#7", "Merge PR 3?", item=1)
    add(tmp_path, "result", "/w/a-decisions.md#8", "Drop the old table?", item=3)
    result = outbox(tmp_path, "drop", "/w/a-decisions.md#7")
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert states(tmp_path) == {"/w/a-decisions.md#7": "closed", "/w/a-decisions.md#8": "open"}


def test_drop_by_file_closes_every_ref_of_that_file(tmp_path):
    add(tmp_path, "result", "/w/a-decisions.md#7", "Merge PR 3?", item=1)
    add(tmp_path, "result", "/w/a-decisions.md#8", "Drop the old table?", item=2)
    add(tmp_path, "result", "/w/a-decisions.md.bak#1", "Keep the backup?", item=3)
    add(tmp_path, "result", "/w/b-decisions.md#1", "Rename the repo?", item=4)
    result = outbox(tmp_path, "drop", "--file", "/w/a-decisions.md")
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert states(tmp_path) == {
        "/w/a-decisions.md#7": "closed",
        "/w/a-decisions.md#8": "closed",
        "/w/a-decisions.md.bak#1": "open",
        "/w/b-decisions.md#1": "open",
    }


def test_an_item_saved_without_a_name_still_composes(tmp_path):
    day(tmp_path)
    items = [{"ref": "old", "kind": "decision", "text": "Merge PR 3?", "state": "new"}]
    (tmp_path / "outbox.json").write_text(json.dumps({"items": items, "last_push": []}))
    assert outbox(tmp_path, "compose").stdout == "1 need you\nMerge PR 3?\n"
    add(tmp_path, "decision", "d.md#1", "Drop the old table?")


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
    add(folder, "decision", "d.md#1", "Merge PR 3?", item=1)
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
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open"}
    assert items(tmp_path)["d.md#1"]["pushed"] is True
    assert [entry["text"] for entry in state["sent"]] == [composed]
    assert state["sent"][0]["at"]


def test_every_push_is_refused_while_no_item_is_new(tmp_path):
    composed = pilot_outbox(tmp_path)
    assert push(tmp_path, composed).returncode == 0
    for message in [composed, "1 need you\n1. Login page: Merge PR 3?", "Worker started"]:
        result = push(tmp_path, message)
        assert result.returncode == 2
        assert result.stderr == "Push refused: nothing to send, because no item is new.\n"


def test_a_new_item_goes_out_at_once_with_the_unanswered_question(tmp_path):
    composed = pilot_outbox(tmp_path)
    assert push(tmp_path, composed).returncode == 0
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    both = "2 need you\n1. Login page: Merge PR 3?\n3. Old table: Drop the old table?"
    assert json.loads(stop(tmp_path).stdout) == {"decision": "block", "reason": ON_REASON + both}
    assert push(tmp_path, "1 need you\n3. Old table: Drop the old table?").returncode == 2
    assert push(tmp_path, both).returncode == 0
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open", "d.md#2": "open"}
    assert (stop(tmp_path).returncode, stop(tmp_path).stdout) == (0, "")


def test_push_is_refused_with_an_empty_outbox(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    result = push(tmp_path, "Worker restarted")
    assert result.returncode == 2
    assert result.stderr == "Push refused: nothing to send, because no item is new.\n"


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
    """The state without its times: the `at` of every item and of every sent message."""
    return {key: [{k: v for k, v in entry.items() if k != "at"} for entry in entries] for key, entries in state.items()}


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
    assert states(chat) == {"r1": "closed", "d.md#1": "open"}
    assert [entry["text"] for entry in state["sent"]] == [composed]
    assert state["sent"][0]["at"]
    assert without_at(state) == without_at(json.loads((real / "outbox.json").read_text()))
    assert outbox(chat, "list").stdout == "1. Login page: Merge PR 3? [decision] d.md#1 (open)\n"
    assert outbox(chat, "close", "1").returncode == 0
    assert states(chat) == {"r1": "closed", "d.md#1": "closed"}


def test_remote_control_on_later_pushes_every_open_item(tmp_path):
    composed = pilot_outbox(tmp_path)
    assert stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=composed).stdout == ""
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    later = "2 need you\n1. Login page: Merge PR 3?\n3. Old table: Drop the old table?"
    result = stop(tmp_path)
    assert json.loads(result.stdout) == {"decision": "block", "reason": ON_REASON + later}
    result = push(tmp_path, later)
    assert result.returncode == 0, result.stderr
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open", "d.md#2": "open"}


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
