#!/usr/bin/env python3
"""The pilot's outbox: the questions and results for Juan, each tied to an item of his day.

Run as `outbox.py --dir <pilot folder> <command>`. The state lives in <dir>/outbox.json as
{"items": [...], "sent": [{at, text}, ...]}; a missing file counts as empty. Every item has ref,
kind, item, text, reason, state, at (the UTC time it was added), pushed and shown. `item` is the name
of the item's `## <n>. <name>` heading in <dir>/orders.md, so its number is looked up there and
survives a renumbered day. `text` is the short line of at most 14 words, and `reason` has at most 30.
For a decision, `text` is the question and `reason` is why it is asked; for a result, `text` is what
happened and `reason` is what it means for Juan. Items saved before reasons were stored have none and
print as their one short line everywhere. `state` is open or closed; the old states new, sent and
later are read as open. Every write goes to a temp file and then os.replace. Standard library only.

A decision (a question) is the ASK JUAN entry at its ref <file>#<n>: the text of <file> from the line
that starts with `<n>. ` up to the next numbered entry. The entry starts with ASK JUAN, after an
optional `**`, and holds the lines `What:`, `Found:` or `Built:`, `Yes:`, `No:` and an optional `Run:`,
then the question, which is the text after the last of those lines. The item stores them whole as
what, found or built, yes, no, run and question, so the file is not read again. A result stores the
text at its ref word for word as entry, when the ref can be read.

When an item has several open questions they are lettered in the order added: the second question
gives the first one `a` and takes `b`, and a later one takes the letter after the highest open one.
A letter is stored on the item and never changes. A lone question has none.

  add --kind decision|result --item <n> --ref <ref> --reason "<words>" [--not-covered <N>] <short line...>
                                           refuses an empty short line or one of 15 or more words, a
                                           missing or empty reason or one of 31 or more words, and an
                                           item number not in orders.md. For a question it also refuses
                                           a bare letter or an internal name in the short line or the
                                           reason, and an entry that cannot be read, does not start
                                           with ASK JUAN, or lacks one of the four lines. A ref that
                                           was closed with an answer is refused with `already answered:
                                           <answer>`; any other ref already in the outbox changes
                                           nothing. A question that passes all of this is still refused
                                           while N, 0 when not given, is not the number of lines Juan
                                           already said on the order, and those lines are printed:
                                           its indented `- [ ] ` and `- [x] ` lines in orders.md, then
                                           each of its answered questions with his answer. If they cover
                                           the question, do not ask it; if they do not, add it again with
                                           that number. A result never needs N
  compose                                  the list: every open item with its reason, or nothing
  show <n>|<n>.<letter>                    the order's items whole: its newest result, open or closed,
                                           and its open questions; <n>.<letter> is that question alone
  list                                     the open items, one line each, with kind, ref and state
  rundown                                  one entry per order of the day: its open items, or its state
  close <n>|<n>.<letter>... [--answer "<words>"]
                                           closes the open question of each item n and stores the
                                           answer on it. <n> alone is refused, naming the letters,
                                           when the item has several open questions
  drop <ref>... | drop --file <path>       closes refs, or every ref starting with <path>#
  take                                     prints the waiting news and keeps it in inbox.taken
  stop-check                               Stop hook
  prompt-check                             UserPromptSubmit hook
  display-check                            MessageDisplay hook
  push-check                               PreToolUse hook for PushNotification
  push-result                              PostToolUse hook for PushNotification
  remote-control <config_dir> <session_id> prints on or off for that session's transcript

The first line of every item and order that code prints starts with the marker of its order: `🔳 <n>`
for an open order, paused ones included, and `✅ <n>` for one whose heading ends with ` (closed)`, with
`.<letter>` after the number for a lettered question. When two headings share a name, the open one is
the order. A paused order, as watcher.py reads it, has `, paused` after its name. An item whose order is
not in orders.md has the marker `🔳` with no number. None of these lines starts with digits and a dot.

The short line of an item is `<marker> <name>: <text>`. compose prints each open item on two lines,
with one blank line between items. A question is `<marker> <name>: <reason>` with its text on the
next line, and a result is its short line with its reason on the next line. An item with no reason is
its short line alone. The results come first and then the questions, each group in Juan's order and an
order's questions by letter. It prints nothing only when no item is open, changes no state, and reads
only outbox.json and orders.md.

show prints items whole, as blocks with one blank line between them, and changes no state.
  - A result is its short line, then its stored entry word for word.
  - A question is the line `<marker> <name>`, then its What:, Found: or Built:, Yes: and No: lines,
    its Run: line when it has one, and the question last. A question saved with no stored parts is
    its short line alone.

The push text is the line `<N> need you`, where N is the number of open items, then the short line of
each one, in the order of compose.

rundown prints one entry per `## <n>. <name>` heading of orders.md, in file order. An order with open
items, closed and paused orders included, is all of them, exactly as compose prints them. Any other
order is the line `<marker> <name>: <state>`, where the state is the first of these that holds: closed;
paused; waits until <time>; moving; not moving. In place of moving or not moving stands the order's
newest result, when it has one, as compose prints it. When two headings share a name, the items and
results are only under the one that is the order. An entry of more than one line has a blank line before
and after it. Paused, waiting on a time and moving are read as watcher.py reads them, with the sessions
of <dir>/watcher-state.json; a missing or unreadable snapshot means no session is moving.

take hands the news of <dir>/inbox.txt to the pilot. When $CLAUDE_CODE_SESSION_ID is not the content of
<dir>/pilot.session it changes nothing, says so on stderr and exits 1. Otherwise, under the watcher's
lock, it appends inbox.txt to <dir>/inbox.taken and then deletes inbox.txt, so a kill between the two
repeats lines and never loses them. It prints all of inbox.taken, with the lines a turn that was cut
left there. Then it writes the current turn's prompt id to <dir>/taken.turn: the promptId of the last
`user` line that has one in this session's transcript, found under the config_dirs of
<dir>/workspaces.json. With no transcript it leaves taken.turn as it is. stop-check deletes both files
when that turn ends.

The five hooks read the hook JSON on stdin; their shapes are in docs/pilot-hooks-spike.md. Each one
allows everything, with exit 0 and no output, in a session whose id is not the content of
<dir>/pilot.session, and on any error, such as a state file it cannot read.
  - stop-check looks in the reply, last_assistant_message, for the marker of every open item and never
    compares words. A marker must appear at least as many times as there are open items with it,
    because news and a question of one order share theirs; `🔳 1` is not found in `🔳 10` or `🔳 1.a`,
    nor the `🔳` of an order not in orders.md in `🔳 1`. typed is read from <dir>/turn.json; a missing
    or unreadable file counts as untyped. Before any rule, also with no open item, a prompt_id that
    differs from the stored one stores a typed turn, as in display-check. The first of these rules
    that holds decides:
      1. No item is open: it passes.
      2. The turn is not typed and no open item has shown false: it passes.
      3. Every marker appears often enough: it passes and every open item is marked shown. On a typed
         turn every open result is also closed, except one with pushed false while Remote Control is
         on. Nothing else closes a result but drop, so news shown on a wake or pushed stays in the list.
      4. stop_hook_active is true: it passes and changes no state, so a stop it blocked is never
         blocked a second time.
      5. Anything else: it blocks the stop. The reason names the missing markers, with `(<found> of
         <needed>)` when a marker is needed more than once, and holds the whole list.
    A stop it does not block, also because it cannot read outbox.json, ends the turn: when taken.turn
    is the hook's prompt_id, inbox.taken and taken.turn are deleted. A blocked stop deletes nothing.
  - prompt-check writes <dir>/turn.json as {"typed", "prompt_id", "displayed"}: typed is false when
    the prompt starts with `<task-notification>`, the turn a background task's exit starts, or holds
    `ease pilot backstop tick`, as the pilot's backstop loop and the keeper's wake do, and displayed, the
    list this turn last showed, starts empty. An untyped prompt with the same prompt_id as a stored
    typed turn is a notification landing in the middle of it, and leaves the file as it is. It does
    not run for a turn a `!` command starts; display-check and stop-check store that one. It never
    blocks.
  - display-check first compares its prompt_id with the stored one. When both are non-empty and
    differ, a `!` command of Juan started the turn, and it stores that turn in turn.json as typed,
    with the new prompt_id and an empty displayed. The keeper starts a pilot with a turn.json whose
    prompt_id is null and whose keeper is that session's id: the first prompt_id seen in that session
    is stored as an untyped turn, in any other session as a typed one, and keeper is dropped either
    way. It returns no replacement on a typed turn, nor when it cannot read turn.json. On an untyped
    turn it replaces every batch with nothing, except a final batch that comes while an open item has
    shown false and compose differs from displayed: that batch is replaced by exactly the output of
    compose, which is stored as displayed. final ends each message, not the turn, so a list that grew since an earlier
    message is shown again, and a reply repeated after a stop-check block does not show it twice.
  - push-check refuses (exit 2) every push while Remote Control is off, every push while no open
    item has pushed false, and any push that is not exactly the push text, which it then names. It
    records nothing.
  - push-result records a push only when the tool's answer has `pushSent: true`: every open item
    whose short line the message held is marked pushed, and the message is appended to `sent`. It
    closes nothing. Any other answer records nothing, so the same push is accepted again.
Remote Control is off when the transcript's last remote_session_change url is not a claude.ai
session link, when there is no such line, or when the transcript cannot be read.
"""
import argparse
import glob
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import watcher  # noqa: E402

MAX_WORDS = 14
MAX_REASON = 30
SESSION_LINK = "https://claude.ai/code/session_"
BACKSTOP = "ease pilot backstop tick"
STOP_REASON = (
    "Missing from your reply: {missing}. Write the reply again with every open item by its marker and order "
    "name, one marker for each item, in your own words or copied from this list:\n{items}"
)
NUMBERED = re.compile(r"\d+\. ")
LABELS = ("What", "Found", "Built", "Yes", "No", "Run")
LABEL = re.compile(rf"({'|'.join(LABELS)}):\s*(.*)")
CHECKLIST = re.compile(r"\s+- \[[ x]\] ")
TARGET = re.compile(r"(\d+)(?:\.([a-z]))?")
SLUG = re.compile(r"\[([a-z0-9]+(?:-[a-z0-9]+)+)\]")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
FILE = re.compile(r"\.(md|json|jsonl|py|txt|log|sh|ts|js|vue|go|yml|yaml|toml|csv|html|sql)(#\d+)?$")


def load(folder):
    try:
        with open(os.path.join(folder, "outbox.json")) as file:
            state = json.load(file)
    except FileNotFoundError:
        return {"items": []}
    for item in state["items"]:
        if item["state"] in ("new", "sent", "later"):
            item.setdefault("pushed", item["state"] != "new")
            item["state"] = "open"
    return state


def write(folder, name, data):
    os.makedirs(folder, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=folder, suffix=".tmp", delete=False) as file:
        json.dump(data, file, indent=2)
    os.replace(file.name, os.path.join(folder, name))


def save(folder, state):
    write(folder, "outbox.json", state)


def orders(folder):
    try:
        with open(os.path.join(folder, "orders.md")) as file:
            return file.read()
    except FileNotFoundError:
        return ""


def entry(ref):
    """The text of the entry at ref <file>#<n>, without its `<n>. `, or None when it cannot be read."""
    path, _, number = ref.rpartition("#")
    if not number.isdigit():
        return None
    try:
        with open(path) as file:
            lines = file.read().splitlines()
    except (OSError, ValueError):
        return None
    start = next((index for index, text in enumerate(lines) if text.startswith(f"{number}. ")), None)
    if start is None:
        return None
    end = next((index for index in range(start + 1, len(lines)) if NUMBERED.match(lines[index])), len(lines))
    return "\n".join(lines[start:end])[len(number) + 2 :].rstrip()


def parts(text):
    """An entry's labelled lines that have text, by lowercase label, and its question: the text after
    the last labelled line. A line between two labelled lines continues the one above it."""
    found, loose, last = {}, [], None
    for text_line in text.splitlines()[1:]:
        match = LABEL.fullmatch(text_line.strip())
        if not match:
            loose.append(text_line.strip())
            continue
        if last:
            found[last] = " ".join(filter(None, [found.get(last), *loose]))
        last, loose = match[1].lower(), []
        found[last] = match[2]
    found = {label: value for label, value in found.items() if value}
    found["question"] = "\n".join(loose).strip()
    return found


def headings(text):
    """Each order of watcher.day by its name, from the `## <n>. <name>` headings of orders.md. When two
    headings share a name, the open one is used."""
    return {order[1]: order for order in sorted(watcher.day(text), key=lambda order: not order[2])}


def numbers(text):
    """Each order's (number, closed, paused) by its name."""
    return {name: (number, closed, paused) for name, (number, _, closed, _, paused) in headings(text).items()}


def said(state, orders_text, name):
    """What Juan already said on the order with this name, one line each: its checklist lines in
    orders.md, then its answered questions, each with his answer."""
    checklist = [text for text in headings(orders_text)[name][3] if CHECKLIST.match(text)]
    answered = [
        f"{item['text']} His answer: {item['answer']}"
        for item in state["items"]
        if item.get("item") == name and item["kind"] == "decision" and item["state"] == "closed" and item.get("answer")
    ]
    return [" ".join(text.split()) for text in checklist + answered]


def internal(text, orders_text):
    """The first word of a question that is a bare letter or an internal name, or None.

    A bare letter is a one-letter word other than a, A and I. An internal name is a `pilot-` session
    name, an order slug from orders.md, a session id, or a file name or path."""
    slugs = set(SLUG.findall(orders_text))
    for word in text.split():
        bare = word.strip("()[]{}\"'.,;:!?")
        if len(bare) == 1 and bare.isalpha() and bare not in ("a", "A", "I"):
            return word
        if (
            bare.lower().startswith("pilot-")
            or bare in slugs
            or UUID.search(bare)
            or FILE.search(bare)
            or bare.startswith(("~/", "./"))
            or (bare.startswith("/") and "/" in bare[1:])
        ):
            return word
    return None


def open_items(state, by_name):
    """Open items: the results, then the questions, each in order of number and then letter; items
    whose order is not in orders.md come last in their group."""
    items = [item for item in state["items"] if item["state"] == "open"]
    return sorted(
        items,
        key=lambda item: (
            item["kind"] == "decision",
            by_name.get(item.get("item"), (float("inf"),))[0],
            item.get("letter", ""),
        ),
    )


def marker(number, closed, letter=None):
    """`🔳 <n>` for an open order and `✅ <n>` for a closed one, with `.<letter>` for a lettered
    question, and the sign alone for an order that is not in orders.md."""
    sign = "✅" if closed else "🔳"
    if number is None:
        return sign
    return f"{sign} {number}.{letter}" if letter else f"{sign} {number}"


def marker_of(item, by_name):
    number, closed, _ = by_name.get(item.get("item"), (None, False, False))
    return marker(number, closed, item.get("letter"))


def missing(items, by_name, reply):
    """The markers that the reply holds fewer times than there are items with them, each followed by
    `(<found> of <needed>)` when it is needed more than once."""
    short = []
    for mark, needed in Counter(marker_of(item, by_name) for item in items).items():
        longer = r"\d|\.[a-z]" if mark[-1].isalnum() else r" ?\d"  # what would make it another marker
        found = len(re.findall(f"{re.escape(mark)}(?!{longer})", reply))
        if found < needed:
            short.append(f"{mark} ({found} of {needed})" if needed > 1 else mark)
    return short


def head(item, by_name):
    """The item's marker and the name of its order, with `, paused` for a paused order."""
    name = item.get("item")
    paused = by_name.get(name, (None, False, False))[2]
    start = marker_of(item, by_name)
    return f"{start} {name}{', paused' if paused else ''}" if name else start


def line(item, by_name):
    """The short line `<marker> <name>: <text>`, or `<marker> <text>` for an item saved before
    items had names."""
    return f"{head(item, by_name)}{': ' if item.get('item') else ' '}{item['text']}"


def listed(item, by_name):
    """The item as the list prints it: a question's reason and then its text, or a result's text and
    then its reason, on two lines. An item with no reason is its short line."""
    reason = item.get("reason")
    if not reason:
        return line(item, by_name)
    if item["kind"] == "decision":
        return f"{head(item, by_name)}: {reason}\n{item['text']}"
    return f"{line(item, by_name)}\n{reason}"


def block(item, by_name):
    """The item whole: a result's short line and stored entry, or a question's marker line, labelled
    lines and question. A question with no stored parts is its short line."""
    if item["kind"] != "decision":
        return "\n".join(filter(None, [line(item, by_name), item.get("entry")]))
    if "what" not in item:
        return line(item, by_name)
    labelled = [f"{label}: {item[label.lower()]}" for label in LABELS if item.get(label.lower())]
    return "\n".join(filter(None, [head(item, by_name), *labelled, item.get("question")]))


def compose(state, orders_text):
    """The list: every open item with its reason, one blank line between them, or "" when none is open."""
    by_name = numbers(orders_text)
    return "\n\n".join(listed(item, by_name) for item in open_items(state, by_name))


def show(state, orders_text, number, letter):
    """The newest result and the open questions of order <number> whole, or only the question with
    this letter. "" when there is none."""
    by_name = numbers(orders_text)
    mine = [item for item in state["items"] if by_name.get(item.get("item"), (None,))[0] == number]
    results = [item for item in mine if item["kind"] != "decision"][-1:]
    asked = [item for item in open_items({"items": mine}, by_name) if item["kind"] == "decision"]
    chosen = [item for item in asked if item.get("letter") == letter] if letter else results + asked
    return "\n\n".join(block(item, by_name) for item in chosen)


def push_text(state, orders_text):
    """The push: `<N> need you`, then the short line of each of the N open items."""
    by_name = numbers(orders_text)
    items = open_items(state, by_name)
    return "\n".join([f"{len(items)} need you", *(line(item, by_name) for item in items)])


def rundown(folder, state, orders_text):
    """One entry per heading of orders.md, in file order: the order's open items as the list prints them,
    or else one line with its state, where its newest result replaces moving and not moving."""
    sessions = (watcher.load_saved(os.path.join(folder, "watcher-state.json")) or {}).get("sessions", {})
    now = datetime.now()
    by_name, chosen = numbers(orders_text), headings(orders_text)
    entries = []
    for order in watcher.day(orders_text):
        number, name, closed, lines, paused = order
        mine = []
        if chosen.get(name) == order:
            del chosen[name]  # so an identical second heading does not print them again
            mine = [item for item in state["items"] if item.get("item") == name]
        still_open = open_items({"items": mine}, by_name)
        results = [item for item in mine if item["kind"] != "decision"]
        until = next((watcher.WAITS.match(text)[1] for text in lines if watcher.waiting([text], now)), None)
        if closed:
            status = "closed"
        elif paused:
            status = "paused"
        elif until:
            status = f"waits until {until}"
        else:
            status = "moving" if watcher.moving(lines, sessions) else "not moving"
        if still_open:
            entries.append("\n\n".join(listed(item, by_name) for item in still_open))
        elif results and status in ("moving", "not moving"):
            entries.append(listed(results[-1], by_name))
        else:
            entries.append(f"{marker(number, closed)} {name}: {status}")
    text = "".join(entries[:1])
    for above, below in zip(entries, entries[1:]):
        text += ("\n\n" if "\n" in above + below else "\n") + below
    return text


def close_refs(state, refs):
    for item in state["items"]:
        if item["ref"] in refs:
            item["state"] = "closed"


def is_pilot(folder, hook):
    try:
        with open(os.path.join(folder, "pilot.session")) as file:
            pilot = file.read().strip()
    except FileNotFoundError:
        return False
    return bool(pilot) and hook.get("session_id") == pilot


def remote_control_on(path):
    """True when the last remote_session_change in the transcript at path links a claude.ai session."""
    url = None
    try:
        with open(path, errors="replace") as file:
            for entry_line in file:
                try:
                    entry = json.loads(entry_line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get("type") != "attachment":
                    continue
                attachment = entry.get("attachment")
                if isinstance(attachment, dict) and attachment.get("type") == "remote_session_change":
                    url = attachment.get("url")
    except (OSError, TypeError):
        return False
    return isinstance(url, str) and url.startswith(SESSION_LINK)


def current_turn(folder, hook):
    """The turn of turn.json. When the hook runs with another prompt_id, the turn started with no
    UserPromptSubmit, so it is stored and returned as a new turn: untyped when it is the first turn of
    the pilot the keeper started, whose id is turn.json's keeper, else typed, after a `!` command."""
    with open(os.path.join(folder, "turn.json")) as file:
        turn = json.load(file)
    prompt_id = hook.get("prompt_id")
    keeper = turn.get("keeper")
    if prompt_id and (keeper or turn.get("prompt_id")) and prompt_id != turn.get("prompt_id"):
        typed = not keeper or keeper != hook.get("session_id")
        turn = {"typed": typed, "prompt_id": prompt_id, "displayed": ""}
        write(folder, "turn.json", turn)
    return turn


def stop_block(folder, hook):
    """The reason to block this stop, or None when it passes. Marks and closes what the reply showed."""
    try:
        typed = current_turn(folder, hook)["typed"] is True
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        typed = False
    state = load(folder)
    orders_text = orders(folder)
    by_name = numbers(orders_text)
    items = open_items(state, by_name)
    if not items:
        return None
    if not typed and all(item.get("shown") for item in items):
        return None
    short = missing(items, by_name, hook.get("last_assistant_message") or "")
    if not short:
        remote = remote_control_on(hook.get("transcript_path"))
        for item in items:
            item["shown"] = True
            if typed and item["kind"] != "decision" and (item.get("pushed") or not remote):
                item["state"] = "closed"
        save(folder, state)
        return None
    if hook.get("stop_hook_active"):
        return None
    return STOP_REASON.format(missing=", ".join(short), items=compose(state, orders_text))


def stop_check(folder, hook):
    try:
        reason = stop_block(folder, hook)
    except Exception:  # state it cannot read never blocks a stop
        reason = None
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))
    else:
        forget_taken(folder, hook.get("prompt_id"))
    return 0


def forget_taken(folder, prompt_id):
    """Deletes the taken news when the turn that ends, prompt_id, is the one that took it."""
    if prompt_id and watcher.read(os.path.join(folder, "taken.turn")) == prompt_id:
        for name in ("inbox.taken", "taken.turn"):
            os.remove(os.path.join(folder, name))


def current_prompt(folder, session_id):
    """The promptId of the last `user` line that has one in the session's transcript, or None."""
    try:
        workspaces = json.loads(watcher.read(os.path.join(folder, "workspaces.json")))["workspaces"]
        paths = [path for w in workspaces for path in watcher.transcripts(w["config_dir"], session_id)]
        with open(paths[0], errors="replace") as file:
            lines = file.readlines()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None
    for text in reversed(lines):
        try:
            found = json.loads(text)
        except ValueError:
            continue
        if isinstance(found, dict) and found.get("type") == "user" and found.get("promptId"):
            return found["promptId"]
    return None


def take(folder, session_id):
    if not watcher.is_pilot(folder, session_id):
        print("outbox: this session is not the pilot; it takes no news", file=sys.stderr)
        return 1
    inbox, taken = os.path.join(folder, "inbox.txt"), os.path.join(folder, "inbox.taken")
    with watcher.locked(folder):
        with open(taken, "a") as file:
            file.write(watcher.read(inbox))
        if os.path.exists(inbox):
            os.remove(inbox)
        print(watcher.read(taken), end="", flush=True)
    prompt_id = current_prompt(folder, session_id)
    if prompt_id:
        with open(os.path.join(folder, "taken.turn"), "w") as file:
            file.write(prompt_id)
    return 0


def prompt_check(folder, hook):
    prompt = str(hook.get("prompt") or "")
    typed = not (prompt.startswith("<task-notification>") or BACKSTOP in prompt)
    prompt_id = hook.get("prompt_id")
    if not typed and prompt_id:
        try:
            with open(os.path.join(folder, "turn.json")) as file:
                turn = json.load(file)
            if turn["typed"] is True and turn["prompt_id"] == prompt_id:
                return 0
        except (OSError, ValueError, TypeError, KeyError):
            pass
    write(folder, "turn.json", {"typed": typed, "prompt_id": prompt_id, "displayed": ""})
    return 0


def display_check(folder, hook):
    turn = current_turn(folder, hook)
    if turn["typed"]:
        return 0
    state = load(folder)
    content = ""
    unshown = any(item["state"] == "open" and not item.get("shown") for item in state["items"])
    if hook.get("final") and unshown:
        text = compose(state, orders(folder))
        if text != turn.get("displayed"):
            content = text
            write(folder, "turn.json", {**turn, "displayed": text})
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "MessageDisplay", "displayContent": content}}))
    return 0


def push_check(folder, hook):
    if hook.get("tool_name") != "PushNotification":
        return 0
    if not remote_control_on(hook.get("transcript_path")):
        print(
            "Push refused: Remote Control is off, so send no push. "
            "What is new goes in your reply.",
            file=sys.stderr,
        )
        return 2
    state = load(folder)
    if not any(item["state"] == "open" and not item.get("pushed") for item in state["items"]):
        print("Push refused: nothing to send, because no item is new.", file=sys.stderr)
        return 2
    text = push_text(state, orders(folder))
    if (hook.get("tool_input") or {}).get("message") != text:
        print(f"Push refused: send exactly the composed push:\n{text}", file=sys.stderr)
        return 2
    return 0


def push_result(folder, hook):
    if hook.get("tool_name") != "PushNotification" or hook["tool_response"].get("pushSent") is not True:
        return 0
    text = hook["tool_input"]["message"]
    state = load(folder)
    by_name = numbers(orders(folder))
    held = text.splitlines()
    for item in state["items"]:
        if item["state"] == "open" and line(item, by_name) in held:
            item["pushed"] = True
    state.setdefault("sent", []).append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "text": text})
    save(folder, state)
    return 0


HOOKS = {
    "stop-check": stop_check,
    "prompt-check": prompt_check,
    "display-check": display_check,
    "push-check": push_check,
    "push-result": push_result,
}


def run_hook(folder, check):
    """Runs a hook on the JSON of stdin. Outside the pilot session, and on any error, it allows
    everything: exit 0 with no output."""
    try:
        hook = json.load(sys.stdin)
        return check(folder, hook) if is_pilot(folder, hook) else 0
    except Exception:
        return 0


def target(value):
    """A close argument, `<n>` or `<n>.<letter>`, as (number, letter or None)."""
    match = TARGET.fullmatch(value)
    if not match:
        raise argparse.ArgumentTypeError(f"{value!r} is not <n> or <n>.<letter>")
    return int(match[1]), match[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    add_parser = commands.add_parser("add")
    add_parser.add_argument("--kind", required=True, choices=["decision", "result"])
    add_parser.add_argument("--item", required=True, type=int)
    add_parser.add_argument("--ref", required=True)
    add_parser.add_argument("--reason", default="")
    add_parser.add_argument("--not-covered", type=int, default=0)
    add_parser.add_argument("text", nargs="*")
    commands.add_parser("compose")
    commands.add_parser("show").add_argument("target", type=target)
    commands.add_parser("list")
    commands.add_parser("rundown")
    close_parser = commands.add_parser("close")
    close_parser.add_argument("targets", nargs="+", type=target)
    close_parser.add_argument("--answer")
    drop_parser = commands.add_parser("drop")
    drop_parser.add_argument("--file")
    drop_parser.add_argument("refs", nargs="*")
    commands.add_parser("take")
    for name in HOOKS:
        commands.add_parser(name)
    remote_parser = commands.add_parser("remote-control")
    remote_parser.add_argument("config_dir")
    remote_parser.add_argument("session_id")
    options = parser.parse_args()

    if options.command in HOOKS:
        return run_hook(options.dir, HOOKS[options.command])
    if options.command == "take":
        return take(options.dir, os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    if options.command == "remote-control":
        pattern = os.path.join(os.path.expanduser(options.config_dir), "projects", "*", f"{options.session_id}.jsonl")
        matches = glob.glob(pattern)
        print("on" if remote_control_on(matches[0] if matches else None) else "off")
        return 0

    state = load(options.dir)
    orders_text = orders(options.dir)
    by_name = numbers(orders_text)
    names = {number: name for name, (number, _, _) in by_name.items()}

    def questions(name):
        """The open questions of the item with this name, in the order added."""
        return [i for i in state["items"] if i.get("item") == name and i["kind"] == "decision" and i["state"] == "open"]

    if options.command == "add":
        text = " ".join(" ".join(options.text).split())
        count = len(text.split())
        if count == 0 or count > MAX_WORDS:
            print(f"outbox: item has {count} words; the limit is {MAX_WORDS}", file=sys.stderr)
            return 1
        reason = " ".join(options.reason.split())
        count = len(reason.split())
        if count == 0 or count > MAX_REASON:
            print(f"outbox: reason has {count} words; the limit is {MAX_REASON}", file=sys.stderr)
            return 1
        old = next((item for item in state["items"] if item["ref"] == options.ref), None)
        if old and old["state"] == "closed" and old.get("answer"):
            print(f"already answered: {old['answer']}", file=sys.stderr)
            return 1
        if old:
            print("already in the outbox")
            return 0
        name = names.get(options.item)
        if name is None:
            print(f"outbox: no item {options.item} in orders.md", file=sys.stderr)
            return 1
        item = {
            "ref": options.ref, "kind": options.kind, "item": name, "text": text, "reason": reason, "state": "open",
        }
        whole = entry(options.ref)
        if options.kind == "decision":
            word = internal(text, orders_text) or internal(reason, orders_text)
            if word:
                print(f"outbox: {word!r} is a bare letter or an internal name; say it in plain words", file=sys.stderr)
                return 1
            if whole is None:
                print(f"outbox: the entry at {options.ref} cannot be read", file=sys.stderr)
                return 1
            if not whole.removeprefix("**").startswith("ASK JUAN"):
                print(f"outbox: the entry at {options.ref} does not start with ASK JUAN", file=sys.stderr)
                return 1
            found = parts(whole)
            missing = [
                " or ".join(f"{label.capitalize()}:" for label in labels)
                for labels in (("what",), ("found", "built"), ("yes",), ("no",))
                if not any(label in found for label in labels)
            ]
            if missing:
                print(f"outbox: the entry at {options.ref} lacks {', '.join(missing)}", file=sys.stderr)
                return 1
            earlier = said(state, orders_text, name)
            if options.not_covered != len(earlier):
                advice = (
                    "outbox: if these cover it, do not ask; "
                    f"if they do not, add it again with --not-covered {len(earlier)}"
                )
                print(*earlier, advice, sep="\n", file=sys.stderr)
                return 1
            item.update(found)
            asked = questions(name)
            if asked:
                if not any(question.get("letter") for question in asked):
                    asked[0]["letter"] = "a"
                item["letter"] = chr(ord(max(question.get("letter", "a") for question in asked)) + 1)
        elif whole is not None:
            item["entry"] = whole
        item.update(at=datetime.now(timezone.utc).isoformat(timespec="seconds"), pushed=False, shown=False)
        state["items"].append(item)
        print("added")
    elif options.command == "compose":
        text = compose(state, orders_text)
        if text:
            print(text)
        return 0
    elif options.command == "show":
        text = show(state, orders_text, *options.target)
        if not text:
            number, letter = options.target
            print(f"outbox: nothing to show for {number}{'.' + letter if letter else ''}", file=sys.stderr)
            return 1
        print(text)
        return 0
    elif options.command == "rundown":
        text = rundown(options.dir, state, orders_text)
        if text:
            print(text)
        return 0
    elif options.command == "list":
        for item in open_items(state, by_name):
            print(f"{line(item, by_name)} [{item['kind']}] {item['ref']} ({item['state']})")
        return 0
    elif options.command == "close":
        chosen = []
        for number, letter in options.targets:
            asked = [question for question in questions(names.get(number)) if not letter or question.get("letter") == letter]
            if not asked:
                print(f"outbox: item {number}{'.' + letter if letter else ''} has no open question", file=sys.stderr)
                return 1
            if len(asked) > 1:
                letters = ", ".join(f"{number}.{question.get('letter')}" for question in asked)
                print(f"outbox: item {number} has several open questions: {letters}", file=sys.stderr)
                return 1
            chosen += asked
        for question in chosen:
            question["state"] = "closed"
            if options.answer is not None:
                question["answer"] = options.answer
    elif options.command == "drop":
        if not options.file and not options.refs:
            parser.error("drop needs refs or --file")
        refs = set(options.refs)
        if options.file:
            refs |= {item["ref"] for item in state["items"] if item["ref"].startswith(options.file + "#")}
        close_refs(state, refs)
    save(options.dir, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
