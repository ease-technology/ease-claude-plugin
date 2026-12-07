#!/usr/bin/env python3
"""The pilot's outbox: the open questions and results for Juan, each tied to an item of his day.

Run as `outbox.py --dir <pilot folder> <command>`. The state lives in <dir>/outbox.json as
{"items": [{ref, kind, item, text, state}], "sent": [{at, text}, ...]}; a missing file counts as
empty. `item` is the name of the item's `## <n>. <name>` heading in <dir>/orders.md, so its number
is looked up there and survives a renumbered day. A decision (a question) is new until a push sends
it, then sent, then closed; `later` turns sent questions into later ones, which stay open. A result
is closed by the push that sends it. Every write goes to a temp file and then os.replace.
Standard library only.

  add --kind decision|result --item <n> --ref <ref> <text...>
                                           refuses an item of 15 or more words, an item number not in
                                           orders.md, and for a question: a bare letter, an internal
                                           name, or a second open question for the same item
  compose                                  the next message, or nothing
  list                                     the open items, by item number
  close <n>...                             closes the open question of each item n
  later                                    Juan is done with the current message
  drop <ref>... | drop --file <path>       closes refs, or every ref starting with <path>#
  push-check                               PreToolUse hook for PushNotification
  stop-check                               Stop hook
  remote-control <config_dir> <session_id> prints on or off for that session's transcript

One message goes out at a time: compose prints nothing while no item is new or a sent question is
still open. Otherwise it prints the line `<N> need you`, then one line per open item,
`<n>. <name>: <text>`, in item order, an item's question before its results.

Both hooks read the hook JSON on stdin and allow everything in a session whose id is not the
content of <dir>/pilot.session. push-check refuses (exit 2) any push that is not exactly the
composed push, every push while compose prints nothing, and every push while Remote Control is off;
the exact push is recorded as sent. stop-check blocks the stop while compose prints a message. While
Remote Control is off, stop-check instead records a reply that contains the composed push as the push.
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
from datetime import datetime, timezone

MAX_WORDS = 14
OPEN = ("new", "sent", "later")
SESSION_LINK = "https://claude.ai/code/session_"
HEADING = re.compile(r"^## (\d+)\. (.+?)( \(closed\))?$")
SLUG = re.compile(r"\[([a-z0-9]+(?:-[a-z0-9]+)+)\]")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
FILE = re.compile(r"\.(md|json|jsonl|py|txt|log|sh|ts|js|vue|go|yml|yaml|toml|csv|html|sql)(#\d+)?$")


def load(folder):
    try:
        with open(os.path.join(folder, "outbox.json")) as file:
            return json.load(file)
    except FileNotFoundError:
        return {"items": []}


def save(folder, state):
    os.makedirs(folder, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=folder, suffix=".tmp", delete=False) as file:
        json.dump(state, file, indent=2)
    os.replace(file.name, os.path.join(folder, "outbox.json"))


def orders(folder):
    try:
        with open(os.path.join(folder, "orders.md")) as file:
            return file.read()
    except FileNotFoundError:
        return ""


def numbers(text):
    """Each item's number by its name, from the `## <n>. <name>` headings of orders.md."""
    found = {}
    for heading in text.splitlines():
        match = HEADING.match(heading)
        if match:
            found[match[2]] = int(match[1])
    return found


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
    """Open items in item order, an item's question before its results; items not in orders.md last."""
    items = [item for item in state["items"] if item["state"] in OPEN]
    return sorted(items, key=lambda item: (by_name.get(item.get("item"), float("inf")), item["kind"] != "decision"))


def line(item, by_name):
    """`<n>. <name>: <text>`, without the number when the item is not in orders.md, and the text alone
    for an item saved before items had names."""
    name = item.get("item")
    number = by_name.get(name)
    if not name:
        return item["text"]
    return f"{number}. {name}: {item['text']}" if number else f"{name}: {item['text']}"


def compose(state, orders_text):
    """The next message, or "" while no item is new or a sent question is still open."""
    if not has_new(state) or any(item["state"] == "sent" for item in state["items"]):
        return ""
    by_name = numbers(orders_text)
    items = open_items(state, by_name)
    return "\n".join([f"{len(items)} need you"] + [line(item, by_name) for item in items])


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


def has_new(state):
    return any(item["state"] == "new" for item in state["items"])


def record_push(state, text):
    """Mark the composed push as sent: open decisions become sent and results closed."""
    for item in state["items"]:
        if item["state"] in OPEN:
            item["state"] = "sent" if item["kind"] == "decision" else "closed"
    state.setdefault("sent", []).append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "text": text})


def push_check(folder):
    try:
        hook = json.load(sys.stdin)
        if hook.get("tool_name") != "PushNotification" or not is_pilot(folder, hook):
            return 0
        if not remote_control_on(hook.get("transcript_path")):
            print(
                "Push refused: Remote Control is off, so send no push. "
                "End your reply with exactly the output of outbox.py compose.",
                file=sys.stderr,
            )
            return 2
        state = load(folder)
        text = compose(state, orders(folder))
        if not text:
            print(
                "Push refused: nothing to send, because no item is new or Juan has not answered the last message.",
                file=sys.stderr,
            )
            return 2
        if (hook.get("tool_input") or {}).get("message") != text:
            print(f"Push refused: send exactly the composed push:\n{text}", file=sys.stderr)
            return 2
        record_push(state, text)
        save(folder, state)
        return 0
    except Exception as error:
        print(f"Push refused: outbox error ({' '.join(str(error).split()) or type(error).__name__})", file=sys.stderr)
        return 2


def stop_check(folder):
    try:
        hook = json.load(sys.stdin)
        if not is_pilot(folder, hook):
            return 0
        state = load(folder)
        text = compose(state, orders(folder))
        if not text:
            return 0
        if remote_control_on(hook.get("transcript_path")):
            reason = f"The outbox has an unsent new item. Call PushNotification with exactly this message:\n{text}"
        elif text in (hook.get("last_assistant_message") or ""):
            record_push(state, text)
            save(folder, state)
            return 0
        else:
            reason = f"Remote Control is off, so send no PushNotification. End your reply with exactly this text:\n{text}"
        print(json.dumps({"decision": "block", "reason": reason}))
        return 0
    except Exception as error:
        print(f"outbox: stop-check error, stop allowed ({error})", file=sys.stderr)
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    add_parser = commands.add_parser("add")
    add_parser.add_argument("--kind", required=True, choices=["decision", "result"])
    add_parser.add_argument("--item", required=True, type=int)
    add_parser.add_argument("--ref", required=True)
    add_parser.add_argument("text", nargs="*")
    commands.add_parser("compose")
    commands.add_parser("list")
    close_parser = commands.add_parser("close")
    close_parser.add_argument("numbers", nargs="+", type=int)
    commands.add_parser("later")
    drop_parser = commands.add_parser("drop")
    drop_parser.add_argument("--file")
    drop_parser.add_argument("refs", nargs="*")
    commands.add_parser("push-check")
    commands.add_parser("stop-check")
    remote_parser = commands.add_parser("remote-control")
    remote_parser.add_argument("config_dir")
    remote_parser.add_argument("session_id")
    options = parser.parse_args()

    if options.command == "push-check":
        return push_check(options.dir)
    if options.command == "stop-check":
        return stop_check(options.dir)
    if options.command == "remote-control":
        pattern = os.path.join(os.path.expanduser(options.config_dir), "projects", "*", f"{options.session_id}.jsonl")
        matches = glob.glob(pattern)
        print("on" if remote_control_on(matches[0] if matches else None) else "off")
        return 0

    state = load(options.dir)
    orders_text = orders(options.dir)
    by_name = numbers(orders_text)
    names = {number: name for name, number in by_name.items()}

    def question(name):
        """The open question of the item with this name, or None."""
        return next(
            (i for i in state["items"] if i.get("item") == name and i["kind"] == "decision" and i["state"] in OPEN), None
        )

    if options.command == "add":
        text = " ".join(" ".join(options.text).split())
        count = len(text.split())
        if count == 0 or count > MAX_WORDS:
            print(f"outbox: item has {count} words; the limit is {MAX_WORDS}", file=sys.stderr)
            return 1
        if any(item["ref"] == options.ref for item in state["items"]):
            print("already in the outbox")
            return 0
        name = names.get(options.item)
        if name is None:
            print(f"outbox: no item {options.item} in orders.md", file=sys.stderr)
            return 1
        if options.kind == "decision":
            word = internal(text, orders_text)
            if word:
                print(f"outbox: {word!r} is a bare letter or an internal name; say it in plain words", file=sys.stderr)
                return 1
            if question(name):
                print(f"outbox: item {options.item} already has an open question", file=sys.stderr)
                return 1
        state["items"].append({"ref": options.ref, "kind": options.kind, "item": name, "text": text, "state": "new"})
        print("added")
    elif options.command == "compose":
        text = compose(state, orders_text)
        if text:
            print(text)
        return 0
    elif options.command == "list":
        for item in open_items(state, by_name):
            print(f"{line(item, by_name)} [{item['kind']}] {item['ref']} ({item['state']})")
        return 0
    elif options.command == "close":
        questions = {number: question(names.get(number)) for number in options.numbers}
        missing = [number for number, item in questions.items() if item is None]
        if missing:
            print(f"outbox: item {missing[0]} has no open question", file=sys.stderr)
            return 1
        close_refs(state, {item["ref"] for item in questions.values()})
    elif options.command == "later":
        for item in state["items"]:
            if item["state"] == "sent":
                item["state"] = "later"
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
