import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys
from datetime import datetime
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
BLOCK = (
    "What: PR 3, the new login page.\n"
    "Found: all 40 tests pass.\n"
    "Yes: it goes live for every client.\n"
    "No: it stays on the branch.\n"
    "Run: `gh pr merge 3`\n"
    "Merge PR 3 into main?\n"
)
REASON = "The client wants it live before Friday."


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


def add(folder, kind, ref, text, item=1, reason=REASON, options=()):
    """Adds an item; a question whose ref is `<file>#<n>` first gets a whole ASK JUAN entry there."""
    if not (folder / "orders.md").exists():
        day(folder)
    if kind == "decision" and "#" in ref and f"{ref.split('#')[1]}. " not in read(folder / ref.split("#")[0]):
        write_entry(folder, ref)
    result = outbox(
        folder, "add", "--kind", kind, "--item", str(item), "--ref", ref, "--reason", reason, *options, *text.split()
    )
    assert result.returncode == 0, result.stderr
    return result


def read(path):
    return path.read_text() if path.exists() else ""


def items(folder):
    return {item["ref"]: item for item in json.loads((folder / "outbox.json").read_text())["items"]}


def states(folder):
    return {ref: item["state"] for ref, item in items(folder).items()}


def refuse(folder, ref, *words, item=1, kind="decision", reason=REASON, options=()):
    """A refused add: its exit code is 1 and outbox.json is byte-identical. A reason of None leaves
    --reason out. Returns stderr."""
    before = read(folder / "outbox.json")
    given = [] if reason is None else ["--reason", reason]
    result = outbox(
        folder, "add", "--kind", kind, "--item", str(item), "--ref", ref, *given, *options,
        *(words or ["Merge", "PR", "3?"]),
    )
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
        result = outbox(tmp_path, "add", "--kind", "result", *args, "--ref", "a.md#1", "--reason", REASON, "Merge", "PR", "3?")
        assert result.returncode != 0
    assert result.stderr.endswith("the following arguments are required: --item\n")
    result = outbox(tmp_path, "add", "--kind", "result", "--item", "9", "--ref", "a.md#1", "--reason", REASON, "Merge", "PR", "3?")
    assert result.stderr == "outbox: no item 9 in orders.md\n"
    assert not (tmp_path / "outbox.json").exists()


def test_add_joins_words_with_single_spaces(tmp_path):
    day(tmp_path)
    write_entry(tmp_path, "a.md#1")
    reason = " It is  ready,\n and tested. "
    outbox(
        tmp_path, "add", "--kind", "decision", "--item", "1", "--ref", "a.md#1", "--reason", reason, "Merge  PR 3?", "yes"
    )
    item = items(tmp_path)["a.md#1"]
    assert (item["text"], item["reason"]) == ("Merge PR 3? yes", "It is ready, and tested.")


@pytest.mark.parametrize("kind", ["decision", "result"])
def test_add_takes_a_reason_of_30_words_and_refuses_none_or_31_leaving_the_file_unchanged(tmp_path, kind):
    thirty = " ".join(["word"] * 30)
    assert add(tmp_path, kind, "d.md#1", "Merge PR 3?", reason=thirty).stdout == "added\n"
    assert items(tmp_path)["d.md#1"]["reason"] == thirty
    write_entry(tmp_path, "d.md#2")
    for reason, count in [(None, 0), ("", 0), (" \n ", 0), (thirty + " word", 31)]:
        assert refuse(tmp_path, "d.md#2", kind=kind, reason=reason) == (
            f"outbox: reason has {count} words; the limit is 30\n"
        )


@pytest.mark.parametrize(
    "reason, word",
    [("Option b: is cheaper.", "b:"), ("The session pilot-login waits for it.", "pilot-login")],
)
def test_a_bare_letter_or_an_internal_name_in_a_reason_is_refused_for_a_question_only(tmp_path, reason, word):
    add(tmp_path, "result", "r1", "Login PR is ready", reason=reason)
    assert items(tmp_path)["r1"]["reason"] == reason
    write_entry(tmp_path, "d.md#1")
    assert refuse(tmp_path, "d.md#1", reason=reason) == (
        f"outbox: {word!r} is a bare letter or an internal name; say it in plain words\n"
    )


SAID = (
    "- [ ] works on stage and prod\n"
    "- [x] no clicks from me\n"
    "Keep the old login? His answer: no, drop it\n"
    "outbox: if these cover it, do not ask; if they do not, add it again with --not-covered 3\n"
)


def said_day(folder):
    """A day where Juan said two checklist lines and one answer on the login page, where another of its
    questions closed with no answer and one is open, and where he also spoke about the deploy."""
    day(folder)
    add(folder, "decision", "old.md#1", "Keep the old login?")
    assert outbox(folder, "close", "1", "--answer", "no,\n  drop it ").returncode == 0
    add(folder, "decision", "old.md#2", "Rename the page?", options=["--not-covered", "1"])
    assert outbox(folder, "close", "1").returncode == 0
    add(folder, "decision", "old.md#3", "Test on a phone?", options=["--not-covered", "1"])
    add(folder, "decision", "old.md#4", "Deploy at night?", item=2)
    assert outbox(folder, "close", "2", "--answer", "yes").returncode == 0
    day(
        folder,
        "# Day 2026-12-07\n"
        "## 1. Login page\n"
        "- [login-page] ease: build the login page\n"
        "  - [ ] works on stage and prod\n"
        "  a note that is no checklist line\n"
        "  - [x]  no clicks  from me\n"
        "## 2. Deploy\n- [deploy] ease: deploy it\n  - [ ] only at night\n"
        "## 3. Old table\n",
    )
    write_entry(folder, "d.md#1")


def test_a_question_is_refused_with_what_juan_already_said_on_its_order_until_the_number_is_right(tmp_path):
    said_day(tmp_path)
    assert refuse(tmp_path, "d.md#1") == SAID
    for number in ("2", "4", "0", "-1"):
        assert refuse(tmp_path, "d.md#1", options=["--not-covered", number]) == SAID
    assert add(tmp_path, "decision", "d.md#1", "Merge PR 3?", options=["--not-covered", "3"]).stdout == "added\n"
    item = items(tmp_path)["d.md#1"]
    assert item.pop("at").endswith("+00:00")
    assert item == {
        "ref": "d.md#1", "kind": "decision", "item": "Login page", "text": "Merge PR 3?", "reason": REASON, "state": "open",
        **PARTS, "letter": "b", "pushed": False, "shown": False,
    }


def test_news_and_a_question_on_an_order_with_nothing_said_need_no_number(tmp_path):
    said_day(tmp_path)
    assert add(tmp_path, "result", "r1", "Login PR is ready").stdout == "added\n"
    assert add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3).stdout == "added\n"


def test_a_number_on_an_order_with_nothing_said_is_refused(tmp_path):
    said_day(tmp_path)
    assert refuse(tmp_path, "d.md#1", item=3, options=["--not-covered", "2"]) == (
        "outbox: if these cover it, do not ask; if they do not, add it again with --not-covered 0\n"
    )


def test_every_other_check_is_reported_before_what_juan_already_said(tmp_path):
    said_day(tmp_path)
    (tmp_path / "bad.md").write_text("1. **Merged PR 3.** Why.\n" + ENTRY.format(n=2).replace("   No: it stays on the branch.\n", ""))
    assert refuse(tmp_path, "d.md#1", *["word"] * 15) == "outbox: item has 15 words; the limit is 14\n"
    assert refuse(tmp_path, "d.md#1", reason="") == "outbox: reason has 0 words; the limit is 30\n"
    assert refuse(tmp_path, "d.md#1", "Pick", "B?").startswith("outbox: 'B?' is a bare letter")
    assert refuse(tmp_path, "d.md#9") == "outbox: the entry at d.md#9 cannot be read\n"
    assert refuse(tmp_path, "bad.md#1") == "outbox: the entry at bad.md#1 does not start with ASK JUAN\n"
    assert refuse(tmp_path, "bad.md#2") == "outbox: the entry at bad.md#2 lacks No:\n"
    assert refuse(tmp_path, "old.md#1") == "already answered: no,\n  drop it \n"
    assert add(tmp_path, "decision", "old.md#3", "Test on a phone?").stdout == "already in the outbox\n"


@pytest.mark.parametrize("open_first", [True, False])
def test_the_open_heading_gives_the_checklist_when_two_share_a_name(tmp_path, open_first):
    headings = ["## 1. Login page\n  - [ ] works on stage\n", "## 2. Login page (closed)\n  - [x] blue button\n  - [x] no popup\n"]
    day(tmp_path, "# Day 2026-12-07\n" + "".join(headings if open_first else headings[::-1]))
    write_entry(tmp_path, "d.md#1")
    assert refuse(tmp_path, "d.md#1") == (
        "- [ ] works on stage\n"
        "outbox: if these cover it, do not ask; if they do not, add it again with --not-covered 1\n"
    )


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
        "ref": "d.md#1", "kind": "decision", "item": "Login page", "text": "Merge PR 3?", "reason": REASON, "state": "open",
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


def test_show_prints_the_stored_parts_after_the_decisions_file_is_deleted(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?")
    before = (tmp_path / "outbox.json").read_bytes()
    (tmp_path / "d.md").unlink()
    assert outbox(tmp_path, "show", "1").stdout == "🔳 1 Login page\n" + BLOCK
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_show_prints_a_built_line_no_run_line_and_a_long_question_as_stored(tmp_path):
    day(tmp_path)
    (tmp_path / "d.md").write_text(
        "1. ASK JUAN: deploy the login page.\n"
        "What: the login page.\nBuilt: the page and its tests.\n"
        "Yes: clients see it today.\nNo: it waits for the next release.\n"
        "Deploy it today?\nThe release is on Friday.\n"
    )
    add(tmp_path, "decision", "d.md#1", "Deploy the login page today?", item=2)
    assert outbox(tmp_path, "show", "2").stdout == (
        "🔳 2 Deploy\nWhat: the login page.\nBuilt: the page and its tests.\n"
        "Yes: clients see it today.\nNo: it waits for the next release.\n"
        "Deploy it today?\nThe release is on Friday.\n"
    )


def mark_pushed(folder, ref):
    """Marks one item as already pushed and shown, so it is not new."""
    state = json.loads((folder / "outbox.json").read_text())
    for item in state["items"]:
        if item["ref"] == ref:
            item.update(pushed=True, shown=True)
    (folder / "outbox.json").write_text(json.dumps(state))


def test_compose_prints_every_open_question_in_his_order_whichever_is_new(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Drop the old table?", item=3)
    add(tmp_path, "decision", "d.md#2", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d.md#3", "Deploy it?", item=2)
    three = (
        f"🔳 1 Login page: {REASON}\nMerge PR 3?\n\n🔳 2 Deploy: {REASON}\nDeploy it?\n\n"
        f"🔳 3 Old table: {REASON}\nDrop the old table?\n"
    )
    for ref in (None, "d.md#1", "d.md#2", "d.md#3"):
        mark_pushed(tmp_path, ref)
        assert outbox(tmp_path, "compose").stdout == three
    add(tmp_path, "decision", "d.md#4", "Keep the backup?", item=4)
    assert outbox(tmp_path, "compose").stdout == three + f"\n🔳 4 Backup: {REASON}\nKeep the backup?\n"


def test_a_question_added_while_another_is_unanswered_prints_with_it(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    mark_pushed(tmp_path, "d.md#1")
    assert outbox(tmp_path, "compose").stdout == f"🔳 1 Login page: {REASON}\nMerge PR 3?\n"
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    assert outbox(tmp_path, "compose").stdout == (
        f"🔳 1 Login page: {REASON}\nMerge PR 3?\n\n🔳 3 Old table: {REASON}\nDrop the old table?\n"
    )


def test_compose_prints_the_open_results_first_each_with_its_reason_under_it(tmp_path):
    day(tmp_path)
    (tmp_path / "r.md").write_text("1. **Told Juan when the deploy is done.**\n   It finished at 14:02,  with 3 warnings.\n2. Next.\n")
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    add(tmp_path, "result", "r1", "Login PR is ready", item=3)
    add(tmp_path, "result", "r.md#1", "Deploy finished", item=2)
    before = (tmp_path / "outbox.json").read_bytes()
    assert outbox(tmp_path, "compose").stdout == (
        f"🔳 2 Deploy: Deploy finished\n{REASON}\n\n🔳 3 Old table: Login PR is ready\n{REASON}\n\n"
        f"🔳 1 Login page: {REASON}\nMerge PR 3?\n"
    )
    assert (tmp_path / "outbox.json").read_bytes() == before
    outbox(tmp_path, "drop", "r.md#1")
    assert outbox(tmp_path, "compose").stdout == (
        f"🔳 3 Old table: Login PR is ready\n{REASON}\n\n🔳 1 Login page: {REASON}\nMerge PR 3?\n"
    )


def test_the_list_prints_both_shapes_and_the_push_and_list_keep_one_short_line_per_item(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1, reason="The page is done and clients still see the old one.")
    add(tmp_path, "result", "r1", "The deploy finished", item=2, reason="Clients can export their invoices now.")
    assert outbox(tmp_path, "compose").stdout == (
        "🔳 2 Deploy: The deploy finished\n"
        "Clients can export their invoices now.\n"
        "\n"
        "🔳 1 Login page: The page is done and clients still see the old one.\n"
        "Merge PR 3?\n"
    )
    assert outbox(tmp_path, "list").stdout == (
        "🔳 2 Deploy: The deploy finished [result] r1 (open)\n🔳 1 Login page: Merge PR 3? [decision] d.md#1 (open)\n"
    )
    message = "2 need you\n🔳 2 Deploy: The deploy finished\n🔳 1 Login page: Merge PR 3?"
    assert push(tmp_path, "anything").stderr == f"Push refused: send exactly the composed push:\n{message}\n"
    assert ok(push(tmp_path, message))
    assert ok(answer(tmp_path, message, SENT))
    assert all(item["pushed"] for item in items(tmp_path).values())


def test_show_prints_the_newest_result_and_the_open_questions_of_one_order_whole(tmp_path):
    day(tmp_path)
    result = "**Told Juan when the deploy is done.**\n   It finished at 14:02,  with 3 warnings.\n"
    (tmp_path / "r.md").write_text("1. **Told Juan about staging.**\n2. " + result)
    add(tmp_path, "result", "r.md#1", "Staging is up", item=2)
    add(tmp_path, "result", "r.md#2", "Deploy finished", item=2)
    add(tmp_path, "decision", "d.md#1", "Deploy it?", item=2)
    add(tmp_path, "decision", "d.md#2", "Merge PR 3?", item=1)
    whole = "🔳 2 Deploy: Deploy finished\n" + result + "\n🔳 2 Deploy\n" + BLOCK
    assert outbox(tmp_path, "show", "2").stdout == whole
    # a result leaves the list once shown, and Juan can still ask for it
    outbox(tmp_path, "drop", "r.md#1", "r.md#2")
    before = (tmp_path / "outbox.json").read_bytes()
    assert outbox(tmp_path, "show", "2").stdout == whole
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_show_with_a_letter_prints_that_question_alone_and_nothing_to_show_is_an_error(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d.md#2", "Deploy it?", item=1)
    assert outbox(tmp_path, "show", "1.b").stdout == "🔳 1.b Login page\n" + BLOCK
    outbox(tmp_path, "close", "1.b", "--answer", "yes")
    for target in ("1.b", "2", "9"):
        result = outbox(tmp_path, "show", target)
        assert (result.returncode, result.stdout, result.stderr) == (1, "", f"outbox: nothing to show for {target}\n")


def test_compose_takes_the_number_and_the_marker_from_the_day_as_it_is_now(tmp_path):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=2)
    day(tmp_path, "# Day 2026-12-08\n## 1. Deploy (closed)\n## 2. Login page\n")
    assert outbox(tmp_path, "compose").stdout == f"✅ 1 Deploy: {REASON}\nMerge PR 3?\n"
    day(tmp_path, "# Day 2026-12-09\n## 1. Something else\n")
    assert outbox(tmp_path, "compose").stdout == f"🔳 Deploy: {REASON}\nMerge PR 3?\n"


@pytest.mark.parametrize(
    "headings",
    ["## 1. Deploy (closed)\n## 2. Login page\n## 5. Deploy\n", "## 5. Deploy\n## 6. Login page\n## 7. Deploy (closed)\n"],
)
def test_the_open_heading_is_used_when_two_headings_share_a_name(tmp_path, headings):
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=2)
    day(tmp_path, "# Day 2026-12-08\n" + headings)
    assert outbox(tmp_path, "compose").stdout == f"🔳 5 Deploy: {REASON}\nMerge PR 3?\n"
    assert outbox(tmp_path, "list").stdout == "🔳 5 Deploy: Merge PR 3? [decision] d.md#1 (open)\n"
    assert outbox(tmp_path, "close", "5", "--answer", "yes").returncode == 0
    assert items(tmp_path)["d.md#1"]["answer"] == "yes"


def test_a_question_of_a_paused_order_says_paused(tmp_path):
    day(tmp_path, "# Day 2026-12-08\n## 1. Login page\n# paused [login-page] ease: build the login page\n")
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    assert outbox(tmp_path, "compose").stdout == f"🔳 1 Login page, paused: {REASON}\nMerge PR 3?\n"
    assert outbox(tmp_path, "list").stdout == "🔳 1 Login page, paused: Merge PR 3? [decision] d.md#1 (open)\n"


def test_compose_leaves_out_closed_items_and_prints_nothing_when_none_is_open(tmp_path):
    assert outbox(tmp_path, "compose").stdout == ""
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    outbox(tmp_path, "drop", "d.md#1")
    assert outbox(tmp_path, "compose").stdout == f"🔳 3 Old table: {REASON}\nDrop the old table?\n"
    outbox(tmp_path, "drop", "d.md#2")
    assert outbox(tmp_path, "compose").stdout == ""


EIGHT = "# Day 2026-12-08\n## 7. Login page\n## 8. Deploy\n"


def test_the_questions_of_one_order_print_with_their_letters_and_a_lone_one_with_none(tmp_path):
    day(tmp_path, EIGHT)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=8)
    add(tmp_path, "decision", "d.md#2", "Keep the backup?", item=7)
    assert outbox(tmp_path, "compose").stdout == (
        f"🔳 7 Login page: {REASON}\nKeep the backup?\n\n🔳 8 Deploy: {REASON}\nMerge PR 3?\n"
    )
    add(tmp_path, "decision", "d.md#3", "Drop the old table?", item=8)
    assert outbox(tmp_path, "compose").stdout == (
        f"🔳 7 Login page: {REASON}\nKeep the backup?\n\n🔳 8.a Deploy: {REASON}\nMerge PR 3?\n\n"
        f"🔳 8.b Deploy: {REASON}\nDrop the old table?\n"
    )
    assert outbox(tmp_path, "list").stdout == (
        "🔳 7 Login page: Keep the backup? [decision] d.md#2 (open)\n"
        "🔳 8.a Deploy: Merge PR 3? [decision] d.md#1 (open)\n"
        "🔳 8.b Deploy: Drop the old table? [decision] d.md#3 (open)\n"
    )
    assert outbox(tmp_path, "close", "8.a").returncode == 0
    assert outbox(tmp_path, "compose").stdout == (
        f"🔳 7 Login page: {REASON}\nKeep the backup?\n\n🔳 8.b Deploy: {REASON}\nDrop the old table?\n"
    )
    assert outbox(tmp_path, "list").stdout.splitlines()[1] == "🔳 8.b Deploy: Drop the old table? [decision] d.md#3 (open)"


def sessions(folder, **by_name):
    """Writes a watcher snapshot with one session per name=state."""
    found = {f"id-{name}": {"name": name.replace("_", "-"), "state": state} for name, state in by_name.items()}
    (folder / "watcher-state.json").write_text(json.dumps({"sessions": found}))


RUNDOWN_DAY = (
    "# Day 2026-12-08\n"
    "## 1. Login page\n- [login-page] ease: build the login page\n"
    "## 2. Deploy\n- [deploy] ease: deploy it\n"
    "## 3. Old table\n# waits until 2999-01-01 09:00: the migration window\n"
    "## 4. Backup\n# paused [backup] ease: back it up\n"
    "## 5. Invoices (closed)\n- [invoices] ease: send them\n"
    "## 6. Reports\n- [reports] ease: write them\n# waits until 2020-01-01 09:00: long gone\n"
    "## 7. Deploy (closed)\n"
)


def test_rundown_prints_one_entry_per_heading_its_open_items_or_its_state(tmp_path):
    day(tmp_path, RUNDOWN_DAY)
    sessions(tmp_path, pilot_login_page="working", pilot_reports="done", pilot_invoices="working")
    add(tmp_path, "decision", "d.md#1", "Deploy it?", item=2)
    before = (tmp_path / "outbox.json").read_bytes()
    result = outbox(tmp_path, "rundown")
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "🔳 1 Login page: moving\n"
        f"\n🔳 2 Deploy: {REASON}\nDeploy it?\n\n"
        "🔳 3 Old table: waits until 2999-01-01 09:00\n"
        "🔳 4 Backup: paused\n"
        "✅ 5 Invoices: closed\n"
        "🔳 6 Reports: not moving\n"
        "✅ 7 Deploy: closed\n"
    )
    assert (tmp_path / "outbox.json").read_bytes() == before


@pytest.mark.parametrize("snapshot", [None, "{not json", "[]"])
def test_rundown_with_a_missing_or_unreadable_snapshot_has_no_session_moving(tmp_path, snapshot):
    day(tmp_path, RUNDOWN_DAY)
    if snapshot:
        (tmp_path / "watcher-state.json").write_text(snapshot)
    result = outbox(tmp_path, "rundown")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:2] == ["🔳 1 Login page: not moving", "🔳 2 Deploy: not moving"]


def test_rundown_prints_nothing_for_a_day_with_no_orders(tmp_path):
    assert (outbox(tmp_path, "rundown").returncode, outbox(tmp_path, "rundown").stdout) == (0, "")


RUNDOWN_STATES = [
    "🔳 1 Login page: moving", "🔳 2 Deploy: not moving", "🔳 3 Old table: waits until 2999-01-01 09:00",
    "🔳 4 Backup: paused", "✅ 5 Invoices: closed", "🔳 6 Reports: not moving", "✅ 7 Deploy: closed",
]


def test_rundown_prints_the_news_and_the_lettered_questions_of_one_order_as_the_list_does(tmp_path):
    day(tmp_path, RUNDOWN_DAY)
    sessions(tmp_path, pilot_login_page="working")
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d.md#2", "Deploy it?", item=1)
    add(tmp_path, "result", "r1", "Login PR is ready", item=1)
    whole = outbox(tmp_path, "compose").stdout
    assert whole == (
        f"🔳 1 Login page: Login PR is ready\n{REASON}\n\n"
        f"🔳 1.a Login page: {REASON}\nMerge PR 3?\n\n🔳 1.b Login page: {REASON}\nDeploy it?\n"
    )
    assert outbox(tmp_path, "rundown").stdout == whole + "\n" + "\n".join(RUNDOWN_STATES[1:]) + "\n"


def test_rundown_prints_the_open_items_of_a_waiting_a_paused_and_a_closed_order(tmp_path):
    day(tmp_path, RUNDOWN_DAY)
    sessions(tmp_path, pilot_login_page="working")
    add(tmp_path, "decision", "d.md#3", "Drop the old table?", item=3)
    add(tmp_path, "decision", "d.md#4", "Keep the backup?", item=4)
    add(tmp_path, "result", "r5", "Invoices sent", item=5)
    assert outbox(tmp_path, "rundown").stdout == "\n\n".join([
        "\n".join(RUNDOWN_STATES[:2]),
        f"🔳 3 Old table: {REASON}\nDrop the old table?",
        f"🔳 4 Backup, paused: {REASON}\nKeep the backup?",
        f"✅ 5 Invoices: Invoices sent\n{REASON}",
        "\n".join(RUNDOWN_STATES[5:]),
    ]) + "\n"


def test_rundown_prints_the_last_news_in_place_of_moving_and_not_moving_only(tmp_path):
    day(tmp_path, RUNDOWN_DAY)
    sessions(tmp_path, pilot_login_page="working")
    for item in (1, 3, 4, 5, 6):
        add(tmp_path, "result", f"old-{item}", "Work started", item=item)
        add(tmp_path, "result", f"new-{item}", "Tests pass", item=item)
        outbox(tmp_path, "drop", f"old-{item}", f"new-{item}")
    assert outbox(tmp_path, "compose").stdout == ""
    assert outbox(tmp_path, "rundown").stdout == "\n\n".join([
        f"🔳 1 Login page: Tests pass\n{REASON}",
        "\n".join(RUNDOWN_STATES[1:5]),
        f"🔳 6 Reports: Tests pass\n{REASON}",
        RUNDOWN_STATES[6],
    ]) + "\n"


@pytest.mark.parametrize("headings, printed", [
    ("## 2. Deploy (closed)\n## 5. Deploy\n", "✅ 2 Deploy: closed\n\n{}\n"),
    ("## 2. Deploy\n## 5. Deploy (closed)\n", "{}\n\n✅ 5 Deploy: closed\n"),
    ("## 2. Deploy\n## 5. Deploy\n", "🔳 2 Deploy: not moving\n\n{}\n"),
    ("## 5. Deploy\n## 5. Deploy\n", "{}\n\n🔳 5 Deploy: not moving\n"),
], ids=["closed first", "open first", "both open", "identical"])
def test_rundown_prints_items_and_news_once_when_two_headings_share_a_name(tmp_path, headings, printed):
    add(tmp_path, "decision", "d.md#1", "Deploy it?", item=2)
    add(tmp_path, "result", "r1", "Staging is up", item=2)
    day(tmp_path, "# Day 2026-12-08\n" + headings)
    listed = the_list(tmp_path)
    assert outbox(tmp_path, "rundown").stdout == printed.format(listed)
    outbox(tmp_path, "drop", "r1", "d.md#1")
    assert outbox(tmp_path, "rundown").stdout == printed.format(listed.split("\n\n")[0])


def test_items_with_no_reason_print_as_one_line_each_in_the_list_and_the_rundown(tmp_path):
    write_sent(tmp_path)
    assert outbox(tmp_path, "rundown").stdout == (
        "🔳 1 Login page: Merge PR 3?\n🔳 2 Deploy: Deploy finished\n🔳 3 Old table: Drop the old table?\n"
        "🔳 4 Backup: not moving\n"
    )
    add(tmp_path, "result", "r2", "Login PR is ready", item=3)
    assert outbox(tmp_path, "compose").stdout == (
        f"🔳 3 Old table: Login PR is ready\n{REASON}\n\n🔳 1 Login page: Merge PR 3?\n\n"
        "🔳 3 Old table: Drop the old table?\n"
    )


def test_every_item_starts_with_a_marker_and_no_line_with_digits_and_a_dot(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT + "\n")
    day(tmp_path, RUNDOWN_DAY)
    sessions(tmp_path, pilot_login_page="working")
    (tmp_path / "r.md").write_text("1. **Sent the invoices.**\n   All 12 went out.\n")
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d.md#2", "Deploy it?", item=1)
    add(tmp_path, "decision", "d.md#3", "Keep the backup?", item=4)
    add(tmp_path, "result", "r.md#1", "Invoices sent", item=5)
    pushed = push(tmp_path, "anything").stderr.removeprefix("Push refused: send exactly the composed push:\n")
    assert pushed == (
        "4 need you\n✅ 5 Invoices: Invoices sent\n🔳 1.a Login page: Merge PR 3?\n"
        "🔳 1.b Login page: Deploy it?\n🔳 4 Backup, paused: Keep the backup?\n"
    )
    composed = outbox(tmp_path, "compose").stdout
    listed = outbox(tmp_path, "list").stdout
    rundown = outbox(tmp_path, "rundown").stdout
    heads = ["✅ 5 ", "🔳 1.a ", "🔳 1.b ", "🔳 4 "]
    assert len(composed.split("\n\n")) == len(listed.splitlines()) == 4
    for start, line, whole in zip(heads, listed.splitlines(), composed.split("\n\n")):
        assert line.startswith(start) and whole.startswith(start)
    assert [line[:4] for line in rundown.splitlines() if line[:1] in ("🔳", "✅")] == [
        "🔳 1.", "🔳 1.", "🔳 2 ", "🔳 3 ", "🔳 4 ", "✅ 5 ", "🔳 6 ", "✅ 7 "
    ]
    for output in (composed, listed, rundown, pushed):
        assert not re.search(r"^\d+\. ", output, re.M)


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
    assert outbox(tmp_path, "compose").stdout == "🔳 1 Login page: Merge PR 3?\n\n🔳 3 Old table: Drop the old table?\n"
    assert outbox(tmp_path, "list").stdout == (
        "🔳 1 Login page: Merge PR 3? [decision] d2 (open)\n🔳 3 Old table: Drop the old table? [decision] d1 (open)\n"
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
    assert outbox(tmp_path, "list").stdout == "🔳 3 Old table: Drop the old table? [decision] d1 (open)\n"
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
    assert outbox(tmp_path, "compose").stdout == f"🔳 2.b Deploy: {REASON}\nDrop the old table?\n"
    before = (tmp_path / "outbox.json").read_bytes()
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "2", "--ref", "d.md#1", "--reason", REASON, "Merge", "PR", "3?")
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
    assert outbox(tmp_path, "compose").stdout == "🔳 Merge PR 3?\n"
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


def off(folder):
    return transcript(folder, None)


def push(folder, message, session_id=PILOT, tool_name="PushNotification", transcript_path=ON):
    payload = {"session_id": session_id, "hook_event_name": "PreToolUse", "tool_name": tool_name,
               "tool_input": {"message": message}}
    return hook(folder, "push-check", with_transcript(folder, payload, transcript_path))


SENT = {"pushSent": True, "localSent": True}
NOT_SENT = {"pushSent": False, "localSent": False, "disabledReason": "user_present"}


def answer(folder, message, response, session_id=PILOT):
    """The hook after the PushNotification call. A dict response gets the message and sentAt the tool
    adds, as in docs/pilot-hooks-spike.md finding 6; any other response is passed as it is."""
    if isinstance(response, dict):
        response = {"message": message, **response, "sentAt": "2026-12-10T11:45:00.000Z"}
    payload = {"session_id": session_id, "hook_event_name": "PostToolUse", "tool_name": "PushNotification",
               "tool_input": {"message": message, "status": "proactive"}, "tool_response": response}
    return hook(folder, "push-result", payload)


def stop(folder, session_id=PILOT, stop_hook_active=False, transcript_path=ON, last_assistant_message=None,
         prompt_id=None):
    payload = {"session_id": session_id, "hook_event_name": "Stop", "stop_hook_active": stop_hook_active}
    if prompt_id is not None:
        payload["prompt_id"] = prompt_id
    if last_assistant_message is not None:
        payload["last_assistant_message"] = last_assistant_message
    return hook(folder, "stop-check", with_transcript(folder, payload, transcript_path))


TASK_PROMPT = (
    "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n"
    "<summary>Background command \"watch\" completed (exit code 0)</summary>\n</task-notification>"
)


def prompt(folder, text, session_id=PILOT, prompt_id=None):
    payload = {"session_id": session_id, "hook_event_name": "UserPromptSubmit", "prompt": text}
    if prompt_id is not None:
        payload["prompt_id"] = prompt_id
    return hook(folder, "prompt-check", payload)


def display(folder, final=True, index=0, delta="Checked the workers.", session_id=PILOT, prompt_id=None):
    payload = {"session_id": session_id, "hook_event_name": "MessageDisplay", "turn_id": "t1", "message_id": "m1",
               "index": index, "final": final, "delta": delta}
    if prompt_id is not None:
        payload["prompt_id"] = prompt_id
    return hook(folder, "display-check", payload)


def shown_as(result):
    """The displayContent display-check returns, or None when it returns no replacement."""
    assert (result.returncode, result.stderr) == (0, "")
    if not result.stdout:
        return None
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "MessageDisplay"
    return output["displayContent"]


def stop_reason(folder, missing):
    """The reason of a stop blocked for these missing markers: what to do, then the whole list."""
    return (
        f"Missing from your reply: {missing}. Write the reply again with every open item by its marker and order "
        f"name, one marker for each item, in your own words or copied from this list:\n{the_list(folder)}"
    )


def blocked(result):
    """The reason of a blocked stop, or None when the stop goes through."""
    assert (result.returncode, result.stderr) == (0, "")
    if not result.stdout:
        return None
    output = json.loads(result.stdout)
    assert output["decision"] == "block"
    return output["reason"]


def the_list(folder):
    """The output of compose, without the newline print adds."""
    return outbox(folder, "compose").stdout.removesuffix("\n")


def pilot_outbox(folder):
    """A pilot folder with one new decision and one new result. Returns the push text."""
    (folder / "pilot.session").write_text(PILOT + "\n")
    add(folder, "result", "r1", "Login PR is ready", item=2)
    add(folder, "decision", "d.md#1", "Merge PR 3?", item=1)
    return "2 need you\n🔳 2 Deploy: Login PR is ready\n🔳 1 Login page: Merge PR 3?"


def ok(result):
    return (result.returncode, result.stdout, result.stderr) == (0, "", "")


# stop-check


IN_OTHER_WORDS = "The login PR of 🔳 2 Deploy is up. For 🔳 1 Login page, do we merge it? Say yes or no."


@pytest.mark.parametrize("text", ["what do you need from me?", TASK_PROMPT], ids=["typed", "untyped"])
@pytest.mark.parametrize("reply, missing", [
    (None, "🔳 2, 🔳 1"),
    ("Done. The login PR is ready; merge PR 3?", "🔳 2, 🔳 1"),
    ("The questions are above.", "🔳 2, 🔳 1"),
    ("On 🔳 1 Login page: the tests pass.", "🔳 2"),
    ("On ✅ 2 Deploy and 🔳 1 Login page: the tests pass.", "🔳 2"),
])
def test_a_reply_that_leaves_out_a_new_item_is_blocked_naming_it_with_the_whole_list(tmp_path, text, reply, missing):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, text))
    before = (tmp_path / "outbox.json").read_bytes()
    for transcript_path in (ON, off(tmp_path)):
        result = stop(tmp_path, last_assistant_message=reply, transcript_path=transcript_path)
        assert blocked(result) == stop_reason(tmp_path, missing)
    assert (tmp_path / "outbox.json").read_bytes() == before


@pytest.mark.parametrize("text", ["what do you need from me?", TASK_PROMPT], ids=["typed", "untyped"])
@pytest.mark.parametrize("reply", [
    IN_OTHER_WORDS,
    "**🔳 1**: merge it?\n\n- 🔳 2. It is up.\n\nThat is all.",
    "{list}",
    "{list}\n\nThat is all.",
])
def test_a_reply_that_names_every_open_item_passes_whatever_its_words(tmp_path, text, reply):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, text))
    assert ok(stop(tmp_path, last_assistant_message=reply.format(list=the_list(tmp_path))))
    assert all(item["shown"] for item in items(tmp_path).values())


def test_news_and_a_question_of_one_order_each_need_the_marker(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    add(tmp_path, "result", "r1", "Login PR is ready", item=1)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    assert ok(prompt(tmp_path, "what do you need from me?"))
    for reply, found in [("Two things wait.", 0), ("🔳 1 Login page: the PR is up. Merge it?", 1)]:
        result = stop(tmp_path, last_assistant_message=reply)
        assert blocked(result) == stop_reason(tmp_path, f"🔳 1 ({found} of 2)")
    assert ok(stop(tmp_path, last_assistant_message="🔳 1 Login page: the PR is up.\n🔳 1 Login page: merge it?"))


@pytest.mark.parametrize("reply, missing", [
    ("🔳 10 Order 10 and 🔳 1.a Order 1 and 🔳 1.b Order 1", "🔳 1"),
    ("🔳 1 Order 1 and 🔳 10 Order 10 and 🔳 1.b Order 1", "🔳 1.a"),
    ("🔳 1 Order 1 and 🔳 1.a Order 1 and 🔳 1.b Order 1", "🔳 10"),
    ("🔳 1, 🔳 10, 🔳 1.a and 🔳 1.b.", None),
])
def test_a_marker_is_not_found_inside_a_longer_one(tmp_path, reply, missing):
    day(tmp_path, "# Day 2026-12-10\n" + "".join(f"## {n}. Order {n}\n" for n in range(1, 11)))
    (tmp_path / "pilot.session").write_text(PILOT)
    add(tmp_path, "result", "r1", "Backup finished", item=1)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    add(tmp_path, "decision", "d.md#2", "Merge PR 4?", item=1)
    add(tmp_path, "result", "r10", "Deploy finished", item=10)
    assert blocked(stop(tmp_path, last_assistant_message=reply)) == (missing and stop_reason(tmp_path, missing))


def test_an_item_of_an_order_not_in_the_day_needs_the_marker_with_no_number(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    add(tmp_path, "result", "r1", "Login PR is ready", item=1)
    add(tmp_path, "result", "r2", "Deploy finished", item=2)
    day(tmp_path, "# Day 2026-12-11\n## 1. Login page\n")
    result = stop(tmp_path, last_assistant_message="🔳 1 Login page is ready, and so is the deploy.")
    assert blocked(result) == stop_reason(tmp_path, "🔳")
    assert ok(stop(tmp_path, last_assistant_message="🔳 1 Login page is ready, and so is 🔳 Deploy."))


def test_an_empty_list_lets_the_stop_through(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    assert ok(stop(tmp_path))
    pilot_outbox(tmp_path)
    outbox(tmp_path, "drop", "r1", "d.md#1")
    before = (tmp_path / "outbox.json").read_bytes()
    assert ok(stop(tmp_path, last_assistant_message="Nothing needs you."))
    assert (tmp_path / "outbox.json").read_bytes() == before


@pytest.mark.parametrize("remote", [True, False])
def test_news_shown_on_a_wake_and_pushed_stays_until_a_typed_reply_names_it_and_is_then_in_the_rundown(tmp_path, remote):
    composed = pilot_outbox(tmp_path)
    news = f"🔳 2 Deploy: Login PR is ready\n{REASON}"
    question = f"🔳 1 Login page: {REASON}\nMerge PR 3?"
    listed = the_list(tmp_path)
    assert listed == f"{news}\n\n{question}"

    def reply(text):
        return stop(tmp_path, transcript_path=ON if remote else off(tmp_path), last_assistant_message=text)

    assert ok(prompt(tmp_path, TASK_PROMPT))
    assert ok(reply(listed))
    assert all(item["shown"] for item in items(tmp_path).values())
    assert the_list(tmp_path) == listed
    if remote:
        assert ok(answer(tmp_path, composed, SENT))
        assert the_list(tmp_path) == listed
    assert ok(prompt(tmp_path, TASK_PROMPT))
    assert ok(reply(IN_OTHER_WORDS))
    assert the_list(tmp_path) == listed
    assert ok(prompt(tmp_path, "how's it going?"))
    assert ok(reply(IN_OTHER_WORDS))
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open"}
    assert the_list(tmp_path) == question
    assert outbox(tmp_path, "rundown").stdout == (
        f"{question}\n\n{news}\n\n🔳 3 Old table: not moving\n🔳 4 Backup: not moving\n"
    )


@pytest.mark.parametrize("then", ["pushed", "remote control off"])
def test_unpushed_news_stays_after_a_typed_reply_with_remote_control_on_and_closes_on_a_later_one(tmp_path, then):
    composed = pilot_outbox(tmp_path)
    listed = the_list(tmp_path)
    assert ok(prompt(tmp_path, "how's it going?"))
    for _ in range(2):
        assert ok(stop(tmp_path, last_assistant_message=IN_OTHER_WORDS))
        assert all(item["shown"] for item in items(tmp_path).values())
        assert the_list(tmp_path) == listed
    if then == "pushed":
        assert ok(answer(tmp_path, composed, SENT))
        assert the_list(tmp_path) == listed
    transcript_path = ON if then == "pushed" else off(tmp_path)
    assert ok(stop(tmp_path, transcript_path=transcript_path, last_assistant_message=IN_OTHER_WORDS))
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open"}


def test_a_stop_that_was_already_blocked_passes_and_changes_nothing(tmp_path):
    pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    for text in ("repeat them shorter", TASK_PROMPT):
        assert ok(prompt(tmp_path, text))
        assert ok(stop(tmp_path, stop_hook_active=True, last_assistant_message="Done."))
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_a_reply_corrected_after_a_block_marks_its_items_shown(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, "what do you need from me?"))
    assert blocked(stop(tmp_path, last_assistant_message="Done.")) == stop_reason(tmp_path, "🔳 2, 🔳 1")
    assert not any(item["shown"] for item in items(tmp_path).values())
    assert ok(stop(tmp_path, stop_hook_active=True, last_assistant_message=IN_OTHER_WORDS))
    assert all(item["shown"] for item in items(tmp_path).values())


def all_shown(folder):
    """A pilot folder whose four open items, a result and three questions, were all shown on a wake.
    Returns the bytes of outbox.json."""
    pilot_outbox(folder)
    add(folder, "decision", "d.md#2", "Drop the old table?", item=3)
    add(folder, "decision", "d.md#3", "Rename the old table?", item=3)
    assert ok(stop(folder, last_assistant_message=the_list(folder)))
    assert all(item["state"] == "open" and item["shown"] for item in items(folder).values())
    return (folder / "outbox.json").read_bytes()


def test_a_typed_turn_needs_every_item_also_when_all_were_shown(tmp_path):
    before = all_shown(tmp_path)
    assert ok(prompt(tmp_path, "repeat them shorter"))
    for reply, missing in [
        ("The questions are above.", "🔳 2, 🔳 1, 🔳 3.a, 🔳 3.b"),
        ("On 🔳 1 Login page: the tests pass.", "🔳 2, 🔳 3.a, 🔳 3.b"),
        ("🔳 2 Deploy: up\n🔳 1 Login page: merge?\n🔳 3.a Old table: drop?", "🔳 3.b"),
    ]:
        assert blocked(stop(tmp_path, last_assistant_message=reply)) == stop_reason(tmp_path, missing)
    shorter = "🔳 2 Deploy: up\n🔳 1 Login page: merge?\n🔳 3.a Old table: drop?\n🔳 3.b Old table: rename?"
    assert ok(stop(tmp_path, last_assistant_message=shorter))
    assert (tmp_path / "outbox.json").read_bytes() == before


def untyped_turns(folder):
    """Makes the turn untyped in each way there is: a wake, and a turn.json missing or unreadable."""
    assert ok(prompt(folder, TASK_PROMPT))
    yield
    (folder / "turn.json").unlink()
    yield
    for text in ("{not json", "[]", "{}"):
        (folder / "turn.json").write_text(text)
        yield


def test_an_untyped_turn_with_nothing_new_passes_whatever_the_reply(tmp_path):
    before = all_shown(tmp_path)
    for _ in untyped_turns(tmp_path):
        for reply in (None, "Nothing to report.", "On 🔳 1 Login page: the tests pass.", the_list(tmp_path)):
            assert ok(stop(tmp_path, last_assistant_message=reply))
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_an_untyped_turn_with_something_new_needs_every_item(tmp_path):
    all_shown(tmp_path)
    add(tmp_path, "decision", "d.md#4", "Keep the backup?", item=4)
    for _ in untyped_turns(tmp_path):
        result = stop(tmp_path, last_assistant_message="🔳 4 Backup: keep it?")
        assert blocked(result) == stop_reason(tmp_path, "🔳 2, 🔳 1, 🔳 3.a, 🔳 3.b")
    assert items(tmp_path)["d.md#4"]["shown"] is False
    assert ok(stop(tmp_path, last_assistant_message=the_list(tmp_path)))
    assert items(tmp_path)["d.md#4"]["shown"] is True


# prompt-check and display-check


def turn(folder):
    return json.loads((folder / "turn.json").read_text())


def test_prompt_check_records_whether_juan_typed_the_turn_and_never_blocks(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    assert ok(prompt(tmp_path, "8.a yes"))
    assert turn(tmp_path) == {"typed": True, "prompt_id": None, "displayed": ""}
    assert ok(prompt(tmp_path, TASK_PROMPT))
    assert turn(tmp_path) == {"typed": False, "prompt_id": None, "displayed": ""}


@pytest.mark.parametrize("text", [
    "/loop ease pilot backstop tick: run the pilot's wake steps",
    "<command-message>loop</command-message>\n<command-name>/loop</command-name>\n"
    "<command-args>ease pilot backstop tick: run the pilot's wake steps</command-args>",
])
def test_a_backstop_tick_is_not_typed_by_juan(tmp_path, text):
    (tmp_path / "pilot.session").write_text(PILOT)
    assert ok(prompt(tmp_path, text))
    assert turn(tmp_path) == {"typed": False, "prompt_id": None, "displayed": ""}


def test_a_wake_sent_by_another_session_is_not_typed_by_juan_and_closes_no_news(tmp_path):
    pilot_outbox(tmp_path)
    wake = (
        '<cross-session-message from="uds:/tmp/cc-socks/12134.sock" from-name="ease-98" from-mode="prompting">\n'
        "ease pilot backstop tick: run the pilot's wake steps\n"
        "</cross-session-message>"
    )
    assert ok(prompt(tmp_path, wake, prompt_id="p1"))
    assert turn(tmp_path) == {"typed": False, "prompt_id": "p1", "displayed": ""}
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=IN_OTHER_WORDS, prompt_id="p1"))
    assert states(tmp_path) == {"r1": "open", "d.md#1": "open"}


def test_an_untyped_turn_with_nothing_new_shows_nothing(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=the_list(tmp_path)))
    assert ok(prompt(tmp_path, TASK_PROMPT))
    for final, index in [(False, 0), (False, 1), (True, 2), (True, 0)]:
        assert shown_as(display(tmp_path, final=final, index=index)) == ""


def test_an_untyped_turn_shows_the_list_once_in_place_of_the_final_batch(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=the_list(tmp_path)))
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    assert ok(prompt(tmp_path, TASK_PROMPT))
    listed = the_list(tmp_path)
    assert shown_as(display(tmp_path, final=False, index=0)) == ""
    assert shown_as(display(tmp_path, final=False, index=1)) == ""
    assert shown_as(display(tmp_path, final=True, index=2, delta=listed)) == listed
    # the reply repeated after a stop-check block does not show it again
    assert shown_as(display(tmp_path, final=False, index=0)) == ""
    assert shown_as(display(tmp_path, final=True, index=1)) == ""
    assert turn(tmp_path) == {"typed": False, "prompt_id": None, "displayed": listed}
    assert ok(stop(tmp_path, last_assistant_message=listed))
    assert ok(prompt(tmp_path, TASK_PROMPT))
    assert shown_as(display(tmp_path, final=True)) == ""


def test_a_question_added_after_an_earlier_message_of_the_turn_is_shown_in_the_next_final_batch(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=the_list(tmp_path)))
    assert ok(prompt(tmp_path, TASK_PROMPT))
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    first = the_list(tmp_path)
    assert shown_as(display(tmp_path, final=True, delta="Asked about the table.")) == first
    add(tmp_path, "decision", "d.md#3", "Rename the login page?", item=3)
    second = the_list(tmp_path)
    assert second != first and "🔳 3.b " in second
    assert shown_as(display(tmp_path, final=False, index=0)) == ""
    assert shown_as(display(tmp_path, final=True, index=1, delta="Asked about the name.")) == second
    assert shown_as(display(tmp_path, final=True, delta=second)) == ""
    assert ok(stop(tmp_path, last_assistant_message="Two questions.\n\n" + second))
    assert all(item["shown"] for item in items(tmp_path).values() if item["state"] == "open")


def test_a_typed_turn_gets_no_replacement(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, "how's it going"))
    for final in (False, True):
        assert shown_as(display(tmp_path, final=final)) is None


def test_a_notification_in_the_middle_of_a_typed_turn_leaves_it_typed(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, "how's it going", prompt_id="p1"))
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    for final in (False, True):
        assert shown_as(display(tmp_path, final=final)) is None
    assert turn(tmp_path)["typed"] is True


def test_a_notification_after_a_typed_turn_ended_starts_an_untyped_turn(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=the_list(tmp_path)))
    assert ok(prompt(tmp_path, "how's it going", prompt_id="p1"))
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p2"))
    assert turn(tmp_path)["typed"] is False
    for final in (False, True):
        assert shown_as(display(tmp_path, final=final)) == ""


def test_a_message_typed_during_an_untyped_turn_makes_it_typed_for_good(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert ok(prompt(tmp_path, "how's it going", prompt_id="p1"))
    assert turn(tmp_path)["typed"] is True
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert turn(tmp_path)["typed"] is True


@pytest.mark.parametrize("typed_id, task_id", [("p1", None), ("", "")], ids=["missing", "empty"])
def test_a_notification_without_a_prompt_id_is_an_untyped_turn(tmp_path, typed_id, task_id):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, "how's it going", prompt_id=typed_id))
    assert turn(tmp_path)["typed"] is True
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id=task_id))
    assert turn(tmp_path)["typed"] is False


@pytest.mark.parametrize("stored", [None, "{not json", "[]", '{"typed": true, "displayed": ""}'],
                         ids=["missing", "not json", "not an object", "no prompt_id"])
def test_a_notification_with_no_usable_stored_turn_is_an_untyped_turn(tmp_path, stored):
    pilot_outbox(tmp_path)
    if stored is not None:
        (tmp_path / "turn.json").write_text(stored)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert turn(tmp_path)["typed"] is False
    assert turn(tmp_path)["prompt_id"] == "p1"


# A `!` command starts a turn with no UserPromptSubmit: display-check and stop-check are the first
# hooks that see its prompt_id.


TYPED_P2 = {"typed": True, "prompt_id": "p2", "displayed": ""}


def test_the_reply_after_a_bang_command_shows_whole_and_a_notification_in_it_leaves_it_typed(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert shown_as(display(tmp_path, prompt_id="p1")) == the_list(tmp_path)
    for final in (False, True):
        assert shown_as(display(tmp_path, final=final, prompt_id="p2")) is None
        assert turn(tmp_path) == TYPED_P2
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p2"))
    assert turn(tmp_path) == TYPED_P2
    assert shown_as(display(tmp_path, prompt_id="p2")) is None


def test_stop_check_alone_stores_the_turn_after_a_bang_command_as_typed(tmp_path):
    before = all_shown(tmp_path)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert ok(stop(tmp_path, last_assistant_message="Done.", prompt_id="p1"))
    result = stop(tmp_path, last_assistant_message="Done.", prompt_id="p2")
    assert blocked(result) == stop_reason(tmp_path, "🔳 2, 🔳 1, 🔳 3.a, 🔳 3.b")
    assert turn(tmp_path) == TYPED_P2
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_stop_check_stores_the_turn_after_a_bang_command_also_with_nothing_open(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert ok(stop(tmp_path, last_assistant_message="Done.", prompt_id="p2"))
    assert turn(tmp_path) == TYPED_P2
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p2"))
    assert turn(tmp_path) == TYPED_P2


def test_a_reply_after_a_bang_command_closes_the_news_it_names(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=IN_OTHER_WORDS, prompt_id="p1"))
    assert states(tmp_path) == {"r1": "open", "d.md#1": "open"}
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=IN_OTHER_WORDS, prompt_id="p2"))
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open"}


@pytest.mark.parametrize("stored, hook_id", [
    ({"prompt_id": "p1"}, "p1"),
    ({"prompt_id": "p1"}, None),
    ({"prompt_id": "p1"}, ""),
    ({"prompt_id": None}, "p2"),
    ({"prompt_id": ""}, "p2"),
    ({}, "p2"),
], ids=["same", "hook has none", "hook's is empty", "stored is null", "stored is empty", "stored has none"])
def test_the_same_or_an_absent_prompt_id_leaves_the_stored_turn_as_it_is(tmp_path, stored, hook_id):
    all_shown(tmp_path)
    stored = {"typed": False, **stored, "displayed": ""}
    (tmp_path / "turn.json").write_text(json.dumps(stored))
    assert shown_as(display(tmp_path, prompt_id=hook_id)) == ""
    assert ok(stop(tmp_path, last_assistant_message="Done.", prompt_id=hook_id))
    assert turn(tmp_path) == stored


def keeper_started(folder, session_id):
    """Writes turn.json as the keeper does when it starts the pilot session_id."""
    stored = {"typed": False, "prompt_id": None, "displayed": "", "keeper": session_id}
    (folder / "turn.json").write_text(json.dumps(stored))


@pytest.mark.parametrize("displays", [True, False], ids=["display-check first", "stop-check alone"])
def test_the_first_turn_of_a_keeper_started_pilot_closes_no_news_and_its_next_bang_turn_is_typed(tmp_path, displays):
    pilot_outbox(tmp_path)
    keeper_started(tmp_path, PILOT)
    remote_off = off(tmp_path)
    if displays:
        assert shown_as(display(tmp_path, final=False, prompt_id="p1")) == ""
        assert shown_as(display(tmp_path, prompt_id="p1")) == the_list(tmp_path)
    assert ok(stop(tmp_path, transcript_path=remote_off, last_assistant_message=IN_OTHER_WORDS, prompt_id="p1"))
    assert states(tmp_path) == {"r1": "open", "d.md#1": "open"}
    stored = turn(tmp_path)
    assert (stored["typed"], stored["prompt_id"], "keeper" in stored) == (False, "p1", False)
    assert ok(stop(tmp_path, transcript_path=remote_off, last_assistant_message=IN_OTHER_WORDS, prompt_id="p2"))
    assert turn(tmp_path) == TYPED_P2
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open"}


def test_the_first_turn_of_a_session_the_keeper_did_not_start_is_typed(tmp_path):
    pilot_outbox(tmp_path)
    keeper_started(tmp_path, "another-session")
    assert shown_as(display(tmp_path, prompt_id="p2")) is None
    assert turn(tmp_path) == TYPED_P2
    assert ok(stop(tmp_path, transcript_path=off(tmp_path), last_assistant_message=IN_OTHER_WORDS, prompt_id="p2"))
    assert states(tmp_path) == {"r1": "closed", "d.md#1": "open"}


@pytest.mark.parametrize("text", [None, "{not json", "[]"], ids=["missing", "not json", "not an object"])
def test_an_unreadable_turn_is_not_replaced_when_a_hook_has_a_prompt_id(tmp_path, text):
    all_shown(tmp_path)
    path = tmp_path / "turn.json"
    if text is not None:
        path.write_text(text)
    assert shown_as(display(tmp_path, prompt_id="p2")) is None
    assert ok(stop(tmp_path, last_assistant_message="Done.", prompt_id="p2"))
    assert (path.read_text() if path.exists() else None) == text


# push-check and push-result


def test_push_check_accepts_only_the_push_of_every_open_item_and_records_nothing(tmp_path):
    composed = pilot_outbox(tmp_path)
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    composed = composed.replace("2 need you", "3 need you") + "\n🔳 3 Old table: Drop the old table?"
    before = (tmp_path / "outbox.json").read_bytes()
    for message in [
        "Hey, PR 3 is waiting for you to merge it",
        "1 need you\n🔳 3 Old table: Drop the old table?",
        composed.replace("3 need you", "2 need you"),
        "\n".join(composed.splitlines()[:-1]),
        composed + "\n",
        composed + "\nAlso the deploy is done.",
    ]:
        result = push(tmp_path, message)
        assert result.returncode == 2
        assert result.stderr == f"Push refused: send exactly the composed push:\n{composed}\n"
    assert ok(push(tmp_path, composed))
    assert ok(push(tmp_path, composed))
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_push_is_refused_when_no_open_item_is_unpushed(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    result = push(tmp_path, "Worker restarted")
    assert (result.returncode, result.stderr) == (2, "Push refused: nothing to send, because no item is new.\n")
    composed = pilot_outbox(tmp_path)
    assert ok(answer(tmp_path, composed, SENT))
    for message in [composed, "Worker started"]:
        result = push(tmp_path, message)
        assert (result.returncode, result.stderr) == (2, "Push refused: nothing to send, because no item is new.\n")


def test_push_check_lets_other_tools_through(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(push(tmp_path, "anything", tool_name="Bash"))


REMOTE_CONTROL_REFUSAL = (
    "Push refused: Remote Control is off, so send no push. "
    "What is new goes in your reply.\n"
)
OFF_TRANSCRIPTS = {
    "url null": lambda folder: transcript(folder, None),
    "other url": lambda folder: transcript(folder, "https://example.com/code/session_abc"),
    "no line": lambda folder: transcript(folder, None, attachment=False),
    "missing file": lambda folder: str(folder / "missing.jsonl"),
    "no transcript_path": lambda folder: None,
}


@pytest.mark.parametrize("off_transcript", OFF_TRANSCRIPTS.values(), ids=OFF_TRANSCRIPTS.keys())
def test_push_is_refused_while_remote_control_is_off(tmp_path, off_transcript):
    composed = pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    result = push(tmp_path, composed, transcript_path=off_transcript(tmp_path))
    assert result.returncode == 2
    assert result.stderr == REMOTE_CONTROL_REFUSAL
    assert (tmp_path / "outbox.json").read_bytes() == before


@pytest.mark.parametrize("response", [
    NOT_SENT,
    {"pushSent": False, "localSent": True, "disabledReason": "no_transport"},
    {"localSent": True},
    "Error: the tool failed",
    None,
], ids=["user present", "no transport", "no pushSent", "error text", "no answer"])
def test_a_push_not_sent_records_nothing_and_is_accepted_again(tmp_path, response):
    composed = pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    assert ok(push(tmp_path, composed))
    assert ok(answer(tmp_path, composed, response))
    assert (tmp_path / "outbox.json").read_bytes() == before
    assert ok(push(tmp_path, composed))


def test_a_sent_push_marks_every_item_it_held_as_pushed(tmp_path):
    composed = pilot_outbox(tmp_path)
    assert ok(push(tmp_path, composed))
    assert ok(answer(tmp_path, composed, SENT))
    state = json.loads((tmp_path / "outbox.json").read_text())
    assert {ref: item["pushed"] for ref, item in items(tmp_path).items()} == {"r1": True, "d.md#1": True}
    assert states(tmp_path) == {"r1": "open", "d.md#1": "open"}
    assert [entry["text"] for entry in state["sent"]] == [composed]
    assert state["sent"][0]["at"]
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    both = composed.replace("2 need you", "3 need you") + "\n🔳 3 Old table: Drop the old table?"
    assert ok(push(tmp_path, both))


def test_the_replay_of_juans_morning_ends_with_one_push_of_everything_and_a_list_of_six_items(tmp_path):
    """2026-12-10 from 11:45, Remote Control on: one push the tool refused, then five questions and
    one result added. The push that goes out holds all six, one line each, and so does the list."""
    day(tmp_path, "# Day 2026-12-10\n" + "".join(f"## {n}. Order {n}\n- [order-{n}] ease: do {n}\n" for n in range(1, 7)))
    (tmp_path / "pilot.session").write_text(PILOT)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    first = "1 need you\n🔳 1 Order 1: Merge PR 3?"
    assert ok(push(tmp_path, first))
    assert ok(answer(tmp_path, first, NOT_SENT))
    for n in range(2, 6):
        add(tmp_path, "decision", f"d.md#{n}", f"Merge PR {n + 2}?", item=n)
    add(tmp_path, "result", "r6", "Backup finished", item=6)
    composed = "\n".join(
        ["6 need you", "🔳 6 Order 6: Backup finished"] + [f"🔳 {n} Order {n}: Merge PR {n + 2}?" for n in range(1, 6)]
    )
    assert push(tmp_path, first).returncode == 2
    assert ok(push(tmp_path, composed))
    assert ok(answer(tmp_path, composed, SENT))
    assert all(item["pushed"] for item in items(tmp_path).values())
    assert the_list(tmp_path) == "\n\n".join(
        [f"🔳 6 Order 6: Backup finished\n{REASON}"] + [f"🔳 {n} Order {n}: {REASON}\nMerge PR {n + 2}?" for n in range(1, 6)]
    )


def test_a_result_whose_push_was_refused_stays_in_every_message_and_push_until_one_is_sent(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    add(tmp_path, "result", "r1", "Login PR is ready", item=2)
    composed = "1 need you\n🔳 2 Deploy: Login PR is ready"
    assert ok(push(tmp_path, composed))
    assert ok(answer(tmp_path, composed, NOT_SENT))
    listed = the_list(tmp_path)
    assert listed == f"🔳 2 Deploy: Login PR is ready\n{REASON}"
    for _ in range(2):
        assert ok(stop(tmp_path, last_assistant_message=listed))
        assert states(tmp_path) == {"r1": "open"}
        assert the_list(tmp_path) == listed
        assert ok(push(tmp_path, composed))
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", item=1)
    retry = "2 need you\n🔳 2 Deploy: Login PR is ready\n🔳 1 Login page: Merge PR 3?"
    assert push(tmp_path, composed).returncode == 2
    assert ok(push(tmp_path, retry))
    assert ok(answer(tmp_path, retry, SENT))
    assert states(tmp_path) == {"r1": "open", "d.md#1": "open"}
    assert the_list(tmp_path) == f"{listed}\n\n🔳 1 Login page: {REASON}\nMerge PR 3?"


# every hook outside the pilot session and on an error


def every_hook(folder, session_id=PILOT):
    composed = "2 need you\n🔳 2 Deploy: Login PR is ready\n🔳 1 Login page: Merge PR 3?"
    return [
        stop(folder, session_id=session_id),
        prompt(folder, TASK_PROMPT, session_id=session_id),
        display(folder, session_id=session_id),
        push(folder, "anything", session_id=session_id),
        answer(folder, composed, SENT, session_id=session_id),
    ]


def test_hooks_allow_everything_outside_the_pilot_session(tmp_path):
    pilot_outbox(tmp_path)
    before = (tmp_path / "outbox.json").read_bytes()
    assert all(ok(result) for result in every_hook(tmp_path, session_id="other"))
    (tmp_path / "pilot.session").unlink()
    assert all(ok(result) for result in every_hook(tmp_path))
    assert (tmp_path / "outbox.json").read_bytes() == before
    assert not (tmp_path / "turn.json").exists()


def test_hooks_allow_everything_when_they_cannot_read_their_state(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    day(tmp_path)
    assert ok(display(tmp_path))
    (tmp_path / "outbox.json").write_text("{not json")
    (tmp_path / "turn.json").write_text(json.dumps({"typed": False, "displayed": ""}))
    assert all(ok(result) for result in every_hook(tmp_path))
    (tmp_path / "turn.json").unlink()
    (tmp_path / "turn.json").mkdir()
    assert ok(prompt(tmp_path, TASK_PROMPT))
    assert (tmp_path / "outbox.json").read_text() == "{not json"


# take, and the stop that ends the turn that took news


def news(folder, *lines):
    with open(folder / "inbox.txt", "a") as file:
        file.writelines(line + "\n" for line in lines)


def start_turn(folder, prompt_id):
    """A pilot folder whose session's transcript is in the turn prompt_id."""
    (folder / "pilot.session").write_text(PILOT + "\n")
    (folder / "workspaces.json").write_text(json.dumps({"workspaces": [
        {"name": "other", "config_dir": str(folder / "none")}, {"name": "ease", "config_dir": str(folder / "config")},
    ]}))
    project = folder / "config" / "projects" / "-x"
    project.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "user", "promptId": prompt_id}, {"type": "assistant", "promptId": "not-a-user"}, {"type": "user"}]
    with open(project / f"{PILOT}.jsonl", "a") as file:
        file.writelines(json.dumps(line) + "\n" for line in lines)
        file.write("{cut off\n")


def take(folder, session_id=PILOT):
    return subprocess.run(
        [sys.executable, str(OUTBOX), "--dir", str(folder), "take"],
        capture_output=True, text=True, env={**os.environ, "CLAUDE_CODE_SESSION_ID": session_id},
    )


def taken(folder):
    """The contents of inbox.txt, inbox.taken and taken.turn, None for a missing one."""
    paths = [folder / name for name in ("inbox.txt", "inbox.taken", "taken.turn")]
    return tuple(path.read_text() if path.exists() else None for path in paths)


def test_news_taken_by_a_cut_turn_is_printed_again_with_the_new_news(tmp_path):
    start_turn(tmp_path, "p1")
    news(tmp_path, "one", "two")
    result = take(tmp_path)
    assert (result.returncode, result.stdout, result.stderr) == (0, "one\ntwo\n", "")
    assert taken(tmp_path) == (None, "one\ntwo\n", "p1")
    # the turn is cut: no Stop hook runs
    start_turn(tmp_path, "p2")
    news(tmp_path, "three")
    assert take(tmp_path).stdout == "one\ntwo\nthree\n"
    assert taken(tmp_path) == (None, "one\ntwo\nthree\n", "p2")
    assert ok(stop(tmp_path, prompt_id="p2"))
    assert taken(tmp_path) == (None, None, None)


def test_take_with_no_news_prints_nothing(tmp_path):
    start_turn(tmp_path, "p1")
    assert ok(take(tmp_path))
    assert ok(stop(tmp_path, prompt_id="p1"))
    assert taken(tmp_path) == (None, None, None)


@pytest.mark.parametrize("session_id", ["other", ""])
def test_take_outside_the_pilot_session_changes_nothing(tmp_path, session_id):
    start_turn(tmp_path, "p1")
    news(tmp_path, "one")
    result = take(tmp_path, session_id=session_id)
    assert (result.returncode, result.stdout) == (1, "")
    assert "not the pilot" in result.stderr
    assert taken(tmp_path) == ("one\n", None, None)


@pytest.mark.parametrize("missing", ["workspaces.json", f"config/projects/-x/{PILOT}.jsonl"])
def test_take_without_a_transcript_writes_no_turn(tmp_path, missing):
    start_turn(tmp_path, "p1")
    (tmp_path / missing).unlink()
    news(tmp_path, "one")
    assert take(tmp_path).stdout == "one\n"
    assert ok(stop(tmp_path, prompt_id="p1"))
    assert taken(tmp_path) == (None, "one\n", None)


def test_a_notification_in_the_middle_of_the_turn_does_not_keep_the_taken_news(tmp_path):
    start_turn(tmp_path, "p1")
    assert ok(prompt(tmp_path, "how's it going", prompt_id="p1"))
    news(tmp_path, "one")
    take(tmp_path)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    news(tmp_path, "two")
    assert ok(stop(tmp_path, prompt_id="p1"))
    assert taken(tmp_path) == ("two\n", None, None)


def test_a_stop_of_another_turn_or_session_keeps_the_taken_news(tmp_path):
    start_turn(tmp_path, "p1")
    news(tmp_path, "one")
    take(tmp_path)
    assert ok(stop(tmp_path, prompt_id="p2"))
    assert ok(stop(tmp_path))
    assert ok(stop(tmp_path, session_id="other", prompt_id="p1"))
    assert taken(tmp_path) == (None, "one\n", "p1")


@pytest.mark.parametrize("then", ["listed", "stop_hook_active"])
def test_a_blocked_stop_keeps_the_taken_news_until_the_stop_that_passes(tmp_path, then):
    pilot_outbox(tmp_path)
    start_turn(tmp_path, "p1")
    news(tmp_path, "one")
    take(tmp_path)
    assert blocked(stop(tmp_path, last_assistant_message="Done.", prompt_id="p1"))
    assert taken(tmp_path) == (None, "one\n", "p1")
    reply = the_list(tmp_path) if then == "listed" else "Done."
    assert ok(stop(tmp_path, stop_hook_active=then == "stop_hook_active", last_assistant_message=reply, prompt_id="p1"))
    assert taken(tmp_path) == (None, None, None)


def test_a_stop_that_passes_with_items_already_shown_deletes_the_taken_news(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(stop(tmp_path, last_assistant_message=the_list(tmp_path)))
    start_turn(tmp_path, "p1")
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    news(tmp_path, "one")
    take(tmp_path)
    assert ok(stop(tmp_path, last_assistant_message="Done.", prompt_id="p1"))
    assert taken(tmp_path) == (None, None, None)


def test_a_stop_that_cannot_read_the_outbox_deletes_the_taken_news(tmp_path):
    start_turn(tmp_path, "p1")
    (tmp_path / "outbox.json").write_text("{not json")
    news(tmp_path, "one")
    assert take(tmp_path).stdout == "one\n"
    assert ok(stop(tmp_path, prompt_id="p1"))
    assert taken(tmp_path) == (None, None, None)


def test_remote_control_command_reads_the_session_transcript(tmp_path):
    project = tmp_path / "projects" / "-x"
    project.mkdir(parents=True)
    for url, attachment, expected in [(CLAUDE_URL, True, "on\n"), (None, True, "off\n"), (None, False, "off\n")]:
        Path(transcript(project, url, attachment)).replace(project / "abc.jsonl")
        result = outbox(tmp_path, "remote-control", str(tmp_path), "abc")
        assert (result.returncode, result.stdout) == (0, expected), result.stderr
    result = outbox(tmp_path, "remote-control", str(tmp_path), "missing")
    assert (result.returncode, result.stdout) == (0, "off\n"), result.stderr


# the ticket's end-to-end check


E2E_DAY = (
    "# Day 2026-12-10\n"
    "## 1. Login page\n- [login-page] ease: build the login page\n"
    "## 2. Deploy\n# paused 2026-12-10 10:00: - [deploy] ease: deploy it\n"
    "## 3. Old table (closed)\n# done 2026-12-10 09:00: - [old-table] ease: drop it\n"
)
E2E_DECISIONS = (
    "# Pilot\n\n"
    "1. **ASK JUAN: deploy to production.**\n"
    "   What: the deploy of release 12.\n"
    "   Found: staging has run it for two days with no errors.\n"
    "   Yes: release 12 goes live for every client.\n"
    "   No: it stays on staging.\n"
    "   Run: `./deploy.sh prod`\n"
    "   Deploy release 12 to production?\n"
    "2. **ASK JUAN: keep the old backups.**\n"
    "   What: the backups of the old table.\n"
    "   Built: a script that moves them to cold storage.\n"
    "   Yes: they move to cold storage.\n"
    "   No: they are deleted.\n"
    "   Keep the old backups?\n"
    "3. **ASK JUAN: pause the deploy until Monday.**\n"
    "   What: the deploy order.\n"
    "   Found: the client asked for no changes this week.\n"
    "   Yes: the deploy waits until Monday.\n"
    "   Pause the deploy until Monday?\n"
    "4. **ASK JUAN: merge PR 3.**\n"
    "   What: PR 3, the new login page.\n"
    "   Found: all 40 tests pass.\n"
    "   Yes: it goes live for every client.\n"
    "   No: it stays on the branch.\n"
    "   Merge PR 3 into main?\n"
)
DEPLOY_A = f"🔳 2.a Deploy, paused: {REASON}\nDeploy release 12 to production?"
DEPLOY_B = f"🔳 2.b Deploy, paused: {REASON}\nKeep the old backups?"
LOGIN = f"🔳 1 Login page: {REASON}\nMerge PR 3 into main?"


def test_the_tickets_end_to_end_check_with_remote_control_off(tmp_path):
    """The 'Check it end to end' steps: three orders (moving, paused, closed) and a decisions file
    with three ASK JUAN entries for order 2, one without a No: line. Remote Control is off throughout."""
    day(tmp_path, E2E_DAY)
    (tmp_path / "pilot.session").write_text(PILOT + "\n")
    (tmp_path / "decisions.md").write_text(E2E_DECISIONS)
    off_transcript = off(tmp_path)

    # 1. The entry without No: is refused; the other two are accepted.
    add(tmp_path, "decision", "decisions.md#1", "Deploy release 12 to production?", item=2)
    assert refuse(tmp_path, "decisions.md#3", "Pause", "the", "deploy?", item=2) == (
        "outbox: the entry at decisions.md#3 lacks No:\n"
    )
    add(tmp_path, "decision", "decisions.md#2", "Keep the old backups?", item=2)
    assert the_list(tmp_path) == DEPLOY_A + "\n\n" + DEPLOY_B

    # 2. A typed reply that leaves out a question is blocked naming it; one that names both passes.
    assert ok(prompt(tmp_path, "how's it going"))
    reason = blocked(stop(tmp_path, transcript_path=off_transcript, last_assistant_message="🔳 2.a Deploy: ship it?"))
    assert reason == stop_reason(tmp_path, "🔳 2.b")
    both = "🔳 2.a Deploy: ship it? And 🔳 2.b Deploy: do the backups stay?"
    assert ok(stop(tmp_path, transcript_path=off_transcript, last_assistant_message=both))

    # 3. A question for order 1 joins the list, first.
    add(tmp_path, "decision", "decisions.md#4", "Merge PR 3 into main?", item=1)
    assert the_list(tmp_path) == LOGIN + "\n\n" + DEPLOY_A + "\n\n" + DEPLOY_B

    # 4. Closing 2.a keeps its answer, and the same question is refused with it.
    assert outbox(tmp_path, "close", "2.a", "--answer", "yes").returncode == 0
    assert the_list(tmp_path) == LOGIN + "\n\n" + DEPLOY_B
    result = outbox(tmp_path, "add", "--kind", "decision", "--item", "2", "--ref", "decisions.md#1", "--reason", REASON, "Deploy", "it?")
    assert (result.returncode, result.stderr) == (1, "already answered: yes\n")

    # 5. An untyped turn with nothing new shows nothing; after a result, the last batch is the list, and
    #    the result stays in it.
    assert ok(stop(tmp_path, transcript_path=off_transcript, last_assistant_message=the_list(tmp_path)))
    assert ok(prompt(tmp_path, TASK_PROMPT))
    for final, index in [(False, 0), (False, 1), (True, 2)]:
        assert shown_as(display(tmp_path, final=final, index=index)) == ""
    (tmp_path / "results.md").write_text("1. **Told Juan when the login page is up.**\n   It went up at 14:02.\n")
    add(tmp_path, "result", "results.md#1", "The login page is up", item=1)
    assert shown_as(display(tmp_path, final=False, index=0)) == ""
    listed = f"🔳 1 Login page: The login page is up\n{REASON}\n\n" + LOGIN + "\n\n" + DEPLOY_B
    assert shown_as(display(tmp_path, final=True, index=1)) == listed
    assert ok(stop(tmp_path, transcript_path=off_transcript, last_assistant_message=listed))
    assert the_list(tmp_path) == listed

    # 6. rundown has every open item under its order, and the watcher reports no lost item.
    sessions(tmp_path, pilot_login_page="busy")
    result = outbox(tmp_path, "rundown")
    assert (result.returncode, result.stdout) == (
        0, f"🔳 1 Login page: The login page is up\n{REASON}\n\n{LOGIN}\n\n{DEPLOY_B}\n\n✅ 3 Old table: closed\n"
    )
    spec = importlib.util.spec_from_file_location("watcher", OUTBOX.parent / "watcher.py")
    watcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watcher)
    snapshot = json.loads((tmp_path / "watcher-state.json").read_text())["sessions"]
    news, saved = watcher.items(str(tmp_path), None, snapshot, datetime(2026, 12, 10, 15, 0))
    for _ in range(2):
        news, saved = watcher.items(str(tmp_path), saved, snapshot, datetime(2026, 12, 10, 15, 0))
        assert news == []
    assert saved == {"lost": {}, "closed_open": []}

    # 7. A typed reply needs the news and the question of order 1; naming both takes the news off the list,
    #    and the rundown has it once the question is answered.
    assert ok(prompt(tmp_path, "and the login page?"))
    once = "🔳 1 Login page is up. Merge it? 🔳 2.b Deploy: do the backups stay?"
    reason = blocked(stop(tmp_path, transcript_path=off_transcript, last_assistant_message=once))
    assert reason == stop_reason(tmp_path, "🔳 1 (1 of 2)")
    assert ok(stop(tmp_path, transcript_path=off_transcript, last_assistant_message="🔳 1 Login page is up.\n" + once))
    assert the_list(tmp_path) == LOGIN + "\n\n" + DEPLOY_B
    assert outbox(tmp_path, "close", "1", "--answer", "yes").returncode == 0
    assert outbox(tmp_path, "rundown").stdout == (
        f"🔳 1 Login page: The login page is up\n{REASON}\n\n{DEPLOY_B}\n\n✅ 3 Old table: closed\n"
    )


# replays: one test per past failure, each named after it


def test_replay_nothing_to_report_wakes(tmp_path):
    before = all_shown(tmp_path)
    for text in (TASK_PROMPT, "/loop ease pilot backstop tick: run the pilot's wake steps"):
        assert ok(prompt(tmp_path, text, prompt_id="p1"))
        for final, index in [(False, 0), (False, 1), (True, 2)]:
            assert shown_as(display(tmp_path, final=final, index=index, delta="Nothing to report.", prompt_id="p1")) == ""
        assert ok(stop(tmp_path, last_assistant_message="Nothing to report.", prompt_id="p1"))
    assert (tmp_path / "outbox.json").read_bytes() == before


SEVEN = [
    (2, "2.a Garden shop checkout", "The checkout now takes gift cards, and all 60 tests pass. A card with a zero balance still shows a blank line.",
     "Put it on staging with the blank line?"),
    (2, "2.b Garden shop checkout", "Orders above 500 euros stop at the last step, because our payment plan has a limit. A larger plan costs 20 euros more.",
     "Can I move to the larger plan today?"),
    (3, "3.a Recipe site", "Visitors can search by ingredient on staging. The live site keeps the old search, which finds recipes by their title only.",
     "Replace the old search this afternoon?"),
    (3, "3.b Recipe site", "The server has room for about two more weeks of photos. Half of the space holds photos that no recipe uses.",
     "Can I delete the photos that no recipe uses?"),
    (3, "3.c Recipe site", "Two readers wrote that the print page cuts the last step. A smaller font fixes it, and long recipes then take two pages.",
     "Is a second page fine for long recipes?"),
    (5, "5.a Library loan report", "It counts the books that came back late. The numbers match the paper list for May, and June is not checked.",
     "Is one month enough to share it with the library?"),
    (5, "5.b Library loan report", "The report takes four minutes to open, because it reads every loan since 2010. The library only looks at this year.",
     "May I leave out the loans from before 2020?"),
]


def test_replay_walls_of_text(tmp_path):
    day(
        tmp_path,
        "# Day 2026-12-08\n## 1. Login page\n## 2. Garden shop checkout\n## 3. Recipe site\n## 4. Backup\n"
        "## 5. Library loan report\n",
    )
    for number, (item, _, reason, question) in enumerate(SEVEN, 1):
        add(tmp_path, "decision", f"d.md#{number}", question, item=item, reason=reason)
    listed = outbox(tmp_path, "compose").stdout
    assert listed == "\n\n".join(f"🔳 {head}: {reason}\n{question}" for _, head, reason, question in SEVEN) + "\n"
    assert len(listed.split()) <= 260
    assert not re.search(r"\b(What|Found|Yes|No|Run):", listed)


def test_replay_a_question_with_no_context(tmp_path):
    day(tmp_path)
    write_entry(tmp_path, "d.md#1")
    assert refuse(tmp_path, "d.md#1", reason=None) == "outbox: reason has 0 words; the limit is 30\n"
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?")
    assert the_list(tmp_path) == f"🔳 1 Login page: {REASON}\nMerge PR 3?"


def test_replay_the_question_above(tmp_path):
    (tmp_path / "pilot.session").write_text(PILOT)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?")
    assert ok(prompt(tmp_path, TASK_PROMPT))
    assert ok(stop(tmp_path, last_assistant_message=the_list(tmp_path)))
    assert ok(prompt(tmp_path, "what do you need from me?"))
    reason = blocked(stop(tmp_path, last_assistant_message="Only your answer to the question above."))
    assert reason.startswith("Missing from your reply: 🔳 1. ")
    assert reason.endswith(f"\n🔳 1 Login page: {REASON}\nMerge PR 3?")


def test_replay_make_them_shorter(tmp_path):
    all_shown(tmp_path)
    assert ok(prompt(tmp_path, "make them shorter"))
    shorter = "🔳 2 Deploy: PR is up\n🔳 1 Login page: merge?\n🔳 3.a Old table: drop?\n🔳 3.b Old table: rename?"
    assert ok(stop(tmp_path, last_assistant_message=shorter))


def test_replay_the_loop(tmp_path):
    before = all_shown(tmp_path)
    assert ok(prompt(tmp_path, "make them shorter"))
    one_left_out = "🔳 2 Deploy: PR is up\n🔳 1 Login page: merge?\n🔳 3.a Old table: drop?"
    assert blocked(stop(tmp_path, last_assistant_message=one_left_out)) == stop_reason(tmp_path, "🔳 3.b")
    assert ok(stop(tmp_path, stop_hook_active=True, last_assistant_message=one_left_out))
    assert (tmp_path / "outbox.json").read_bytes() == before


def test_replay_why_a_gemini_key(tmp_path):
    """The reason was said once, and every later list had the question alone."""
    (tmp_path / "pilot.session").write_text(PILOT)
    reason = "The sign-in page shows no map, because our map account ended in May. A trial key is free for a week."
    add(tmp_path, "decision", "d.md#1", "Can I make a trial key?", reason=reason)
    asked = f" Login page: {reason}\nCan I make a trial key?"
    assert the_list(tmp_path) == "🔳 1" + asked
    for text in (TASK_PROMPT, "how's it going?"):
        assert ok(prompt(tmp_path, text))
        assert ok(stop(tmp_path, last_assistant_message=the_list(tmp_path)))
        assert items(tmp_path)["d.md#1"]["shown"] is True
        assert the_list(tmp_path) == "🔳 1" + asked
    add(tmp_path, "result", "r1", "Login PR is ready", item=1)
    add(tmp_path, "decision", "d.md#2", "Drop the old table?", item=3)
    assert "🔳 1" + asked in the_list(tmp_path).split("\n\n")
    add(tmp_path, "decision", "d.md#3", "Merge PR 3?", item=1)
    assert "🔳 1.a" + asked in the_list(tmp_path).split("\n\n")


def test_replay_live_news_missed(tmp_path):
    """News came on a wake, was said once, and the next list no longer had it."""
    orders_text = (
        "# Day 2026-12-07\n## 1. Login page\n  - [ ] put the page live\n## 2. Deploy\n  - [ ] move the server\n"
    )
    day(tmp_path, orders_text)
    (tmp_path / "pilot.session").write_text(PILOT)
    off_transcript = off(tmp_path)
    news = "🔳 1 Login page: The login page is live\nClients can sign in with the new page now."

    def wake():
        """A wake whose reply is the list. Returns what it showed."""
        assert ok(prompt(tmp_path, TASK_PROMPT))
        shown = shown_as(display(tmp_path))
        assert ok(stop(tmp_path, transcript_path=off_transcript, last_assistant_message=shown))
        return shown

    add(tmp_path, "result", "r1", "The login page is live", reason="Clients can sign in with the new page now.")
    assert wake() == news
    add(tmp_path, "decision", "d.md#1", "Deploy at night?", item=2, options=["--not-covered", "1"])
    question = f"🔳 2 Deploy: {REASON}\nDeploy at night?"
    assert wake() == f"{news}\n\n{question}"
    assert ok(prompt(tmp_path, "how's it going?"))
    reply = "🔳 1 Login page went live today. 🔳 2 Deploy: is tonight fine?"
    assert ok(stop(tmp_path, transcript_path=off_transcript, last_assistant_message=reply))
    assert the_list(tmp_path) == question
    assert outbox(tmp_path, "rundown").stdout == f"{news}\n\n{question}\n"

    # Both lines finish, and only the one of the first order, now closed, has its news saved. The real
    # watcher, with no workspace to read, reports the other.
    (tmp_path / "workspaces.json").write_text('{"workspaces": []}')
    (tmp_path / "watcher-state.json").write_text('{"sessions": {}, "finished": {}}')
    day(tmp_path, orders_text.replace("[ ]", "[x]").replace("Login page\n", "Login page (closed)\n"))
    watched = subprocess.run(
        [sys.executable, str(OUTBOX.parent / "watcher.py"), "--dir", str(tmp_path), "--interval", "0.05"],
        env={**os.environ, "CLAUDE_CODE_SESSION_ID": PILOT}, capture_output=True, text=True, timeout=30,
    )
    line = "item 2. Deploy has a finished line with no news saved: move the server\n"
    assert (watched.returncode, watched.stdout, watched.stderr) == (0, line, "")
    assert (tmp_path / "inbox.txt").read_text() == line


def test_replay_asked_again(tmp_path):
    """Juan had said yes, and the same step came back under a new entry."""
    day(tmp_path, DAY.replace("build the login page\n", "build the login page\n  - [x] publish it once the tests pass\n"))
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?", options=["--not-covered", "1"])
    assert outbox(tmp_path, "close", "1", "--answer", "yes, and release it").returncode == 0
    write_entry(tmp_path, "d.md#2")
    assert refuse(tmp_path, "d.md#2", "Release", "PR", "3?") == (
        "- [x] publish it once the tests pass\n"
        "Merge PR 3? His answer: yes, and release it\n"
        "outbox: if these cover it, do not ask; if they do not, add it again with --not-covered 2\n"
    )


def test_replay_hidden_reply_mid_turn(tmp_path):
    pilot_outbox(tmp_path)
    assert ok(prompt(tmp_path, "how's it going?", prompt_id="p1"))
    assert shown_as(display(tmp_path, final=False, prompt_id="p1")) is None
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    for final, index in [(False, 1), (True, 2)]:
        assert shown_as(display(tmp_path, final=final, index=index, prompt_id="p1")) is None


def test_replay_hidden_reply_after_a_bang_command(tmp_path):
    all_shown(tmp_path)
    assert ok(prompt(tmp_path, TASK_PROMPT, prompt_id="p1"))
    assert shown_as(display(tmp_path, prompt_id="p1")) == ""
    # `!` runs no prompt-check: the next hook is display-check, with a new prompt_id
    for final, index in [(False, 0), (True, 1)]:
        assert shown_as(display(tmp_path, final=final, index=index, prompt_id="p2")) is None


def test_replay_waiting_on_you(tmp_path):
    day(tmp_path, RUNDOWN_DAY)
    add(tmp_path, "decision", "d.md#1", "Merge PR 3?")
    rundown = outbox(tmp_path, "rundown").stdout
    assert rundown == f"🔳 1 Login page: {REASON}\nMerge PR 3?\n\n" + "\n".join(RUNDOWN_STATES[1:]) + "\n"
    assert "waiting on you" not in rundown.lower()


# what 0.38.1 saved


def test_an_outbox_and_a_turn_saved_by_0_38_1_work_in_every_command_and_hook(tmp_path):
    day(tmp_path)
    (tmp_path / "pilot.session").write_text(PILOT)
    shown = {"at": "2026-12-06T09:00:00+00:00", "pushed": True, "shown": True}
    new = {"at": "2026-12-07T09:00:00+00:00", "pushed": False, "shown": False}
    saved = [
        {"ref": "d.md#1", "kind": "decision", "item": "Login page", "text": "Merge PR 3?", "state": "open", **PARTS,
         **shown, "letter": "a"},
        {"ref": "d.md#2", "kind": "decision", "item": "Login page", "text": "Rename the page?", "state": "open", **PARTS,
         "letter": "b", **new},
        {"ref": "d.md#3", "kind": "decision", "item": "Old table", "text": "Drop the old table?", "state": "closed", **PARTS,
         **shown, "answer": "yes, drop it"},
        {"ref": "d.md#4", "kind": "result", "item": "Deploy", "text": "Deploy finished", "state": "open",
         "entry": "**Told Juan when the deploy is done.**\n   It finished at 14:02.", **new},
        {"ref": "r5", "kind": "result", "item": "Backup", "text": "Backup finished", "state": "closed", **shown},
    ]
    sent = [{"at": "2026-12-06T09:01:00+00:00", "text": "1 need you\n🔳 1 Login page: Merge PR 3?"}]
    (tmp_path / "outbox.json").write_text(json.dumps({"items": saved, "sent": sent}, indent=2))
    (tmp_path / "turn.json").write_text('{"typed": false, "displayed": ""}')
    before = (tmp_path / "outbox.json").read_bytes()

    def printed(*args):
        result = outbox(tmp_path, *args)
        assert (result.returncode, result.stderr) == (0, "")
        return result.stdout

    listed = "🔳 2 Deploy: Deploy finished\n\n🔳 1.a Login page: Merge PR 3?\n\n🔳 1.b Login page: Rename the page?"
    assert printed("compose") == listed + "\n"
    assert printed("list") == (
        "🔳 2 Deploy: Deploy finished [result] d.md#4 (open)\n🔳 1.a Login page: Merge PR 3? [decision] d.md#1 (open)\n"
        "🔳 1.b Login page: Rename the page? [decision] d.md#2 (open)\n"
    )
    assert printed("show", "1") == f"🔳 1.a Login page\n{BLOCK}\n🔳 1.b Login page\n{BLOCK}"
    assert printed("show", "2") == (
        "🔳 2 Deploy: Deploy finished\n**Told Juan when the deploy is done.**\n   It finished at 14:02.\n"
    )
    assert printed("rundown") == (
        "🔳 1.a Login page: Merge PR 3?\n\n🔳 1.b Login page: Rename the page?\n\n"
        "🔳 2 Deploy: Deploy finished\n🔳 3 Old table: not moving\n🔳 4 Backup: Backup finished\n"
    )

    # A wake: a hook hides its errors, so each one is checked by what it returns.
    assert shown_as(display(tmp_path, prompt_id="p2")) == listed
    assert turn(tmp_path) == {"typed": False, "displayed": listed}
    result = stop(tmp_path, last_assistant_message="Done.", prompt_id="p2")
    assert blocked(result) == stop_reason(tmp_path, "🔳 2, 🔳 1.a, 🔳 1.b")
    message = "3 need you\n" + listed.replace("\n\n", "\n")
    assert push(tmp_path, "anything").stderr == f"Push refused: send exactly the composed push:\n{message}\n"
    assert ok(push(tmp_path, message))
    assert (tmp_path / "outbox.json").read_bytes() == before
    assert ok(answer(tmp_path, message, SENT))
    assert all(item["pushed"] for item in items(tmp_path).values())
    assert ok(stop(tmp_path, last_assistant_message=listed, prompt_id="p2"))
    assert all(item["shown"] for item in items(tmp_path).values())
    assert printed("compose") == listed + "\n"

    # His answer, and a typed turn that closes the news.
    assert printed("close", "1.a", "--answer", "yes") == ""
    (tmp_path / "turn.json").write_text('{"typed": true, "displayed": ""}')
    assert shown_as(display(tmp_path, prompt_id="p3")) is None
    reply = "🔳 2 Deploy is done. 🔳 1.b Login page: rename it?"
    assert ok(stop(tmp_path, last_assistant_message=reply, prompt_id="p3"))
    assert printed("compose") == "🔳 1.b Login page: Rename the page?\n"
    assert printed("rundown") == (
        "🔳 1.b Login page: Rename the page?\n🔳 2 Deploy: Deploy finished\n🔳 3 Old table: not moving\n"
        "🔳 4 Backup: Backup finished\n"
    )
    assert not any("reason" in item for item in items(tmp_path).values())
