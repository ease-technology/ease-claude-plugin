#!/usr/bin/env python3
"""PreToolUse hook that blocks the ASK JUAN actions.

Reads the hook JSON on stdin. A blocked call exits 2 with one `ASK JUAN:` line on stderr;
anything else exits 0. Any error inside the guard also exits 2 with one `ASK JUAN: guard error` line,
except a command that cannot be parsed, which is let through with a note. Standard library only.

With --allow-pilot-commands, a Bash call that is not blocked and is only the pilot's `claude stop`,
wake, worker start or keeper on/off (see pilot_command) gets an explicit allow decision as JSON on stdout.
The worker start names --model fable or --model opus right before the prompt.
"""
import argparse
import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys

ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}
DB_CLIENTS = {"psql", "pg_dump", "mysql", "mongosh", "cloud-sql-proxy"}
GH_API_VALUE_OPTIONS = {
    "-f", "--raw-field", "-F", "--field", "-H", "--header", "--input", "-q", "--jq",
    "-t", "--template", "--hostname", "--cache", "-p", "--preview",
}
PUSH_VALUE_OPTIONS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
CLEAN_ENV = ["env", "-i", "HOME=$HOME", "PATH=$PATH", "USER=$USER", "LOGNAME=$LOGNAME"]
WORKER_FLAGS = [
    "--permission-mode", "auto", "--disallowedTools", "AskUserQuestion",
    "--settings", "~/ease/.ease-context/pilot/worker-settings.json",
]
WORKER_MODELS = {"fable", "opus"}
KEEPER = os.path.join(os.path.dirname(os.path.realpath(__file__)), "keeper.py")
KEEPER_FLAGS = ["--dir", "~/ease/.ease-context/pilot"]
PILOT_NAME = re.compile(r"pilot-[A-Za-z0-9-]+")
SHELL_EXPANDED = set("{}*?[#")
PILOT_ALLOW = {
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "allow",
        "permissionDecisionReason": "pilot stop, wake, worker start or keeper on/off",
    }
}


def split_commands(command):
    """Split on &&, ||, ;, |, & and newlines that are outside quotes.

    A single & that belongs to a redirect (2>&1, >&2, &>file) does not split.
    """
    pieces, current, quote, i = [], [], None, 0
    while i < len(command):
        char = command[i]
        if quote:
            current.append(char)
            if char == "\\" and quote == '"' and i + 1 < len(command):
                current.append(command[i + 1])
                i += 1
            elif char == quote:
                quote = None
        elif char == "\\" and i + 1 < len(command):
            current.append(char + command[i + 1])
            i += 1
        elif char in "'\"":
            quote = char
            current.append(char)
        elif char in ";|\n" or command.startswith("&&", i) or (
            char == "&" and command[i - 1 : i] not in (">", "<") and command[i + 1 : i + 2] != ">"
        ):
            pieces.append("".join(current))
            current = []
            if command.startswith("&&", i):
                i += 1
        else:
            current.append(char)
        i += 1
    pieces.append("".join(current))
    return [piece for piece in pieces if piece.strip()]


def unquoted_expansion(piece):
    """Whether the raw piece has an unquoted brace, glob or comment character.

    shlex keeps such a token whole, but bash and zsh can turn it into several arguments or drop it.
    """
    quote, i = None, 0
    while i < len(piece):
        char = piece[i]
        if quote:
            if char == "\\" and quote == '"':
                i += 1
            elif char == quote:
                quote = None
        elif char == "\\":
            i += 1
        elif char in "'\"":
            quote = char
        elif char in SHELL_EXPANDED:
            return True
        i += 1
    return False


def plain(token):
    """A filled-in value the shell passes on as is: no expansion, and not taken for a flag."""
    return bool(token) and not token.startswith("-") and not set("$`") & set(token)


def config_dir(token):
    return token.startswith("CLAUDE_CONFIG_DIR=") and plain(token.split("=", 1)[1])


def pilot_piece(tokens):
    """Which pilot form these tokens are: "cd", "stop", "wake", "worker", "keeper", or None."""
    if len(tokens) == 2 and tokens[0] == "cd" and plain(tokens[1]):
        return "cd"
    stop = tokens[1:] if tokens and config_dir(tokens[0]) else tokens
    if len(stop) == 3 and stop[:2] == ["claude", "stop"] and plain(stop[2]):
        return "stop"
    if (
        len(tokens) == 5
        and tokens[0] == "python3"
        and plain(tokens[1])
        and os.path.isabs(tokens[1])
        and os.path.realpath(tokens[1]) == KEEPER
        and tokens[2:4] == KEEPER_FLAGS
        and tokens[4] in ("on", "off")
    ):
        return "keeper"
    if tokens[:6] != CLEAN_ENV or len(tokens) < 7 or not config_dir(tokens[6]):
        return None
    if not tokens[6].split("=", 1)[1].startswith("/"):
        return None  # under env -i the shell leaves ~ unexpanded, so the config folder must be absolute
    rest = tokens[7:]
    if len(rest) == 5 and rest[:3] == ["claude", "--bg", "--resume"] and plain(rest[3]) and plain(rest[4]):
        return "wake"
    if (
        len(rest) == 13
        and rest[:3] == ["claude", "--bg", "-n"]
        and PILOT_NAME.fullmatch(rest[3])
        and rest[4:10] == WORKER_FLAGS
        and rest[10] == "--model"
        and rest[11] in WORKER_MODELS
        and plain(rest[12])
    ):
        return "worker"
    return None


def pilot_command(command):
    """True when the command is only the pilot's `claude stop`, wake, worker start or keeper on/off, with optional
    `cd <dir>` pieces.

    The keeper form is `python3 <path> --dir ~/ease/.ease-context/pilot on` or `off`, where <path> is absolute and
    resolves to the keeper.py next to this file.
    The worker start names --model fable or --model opus right before the prompt.
    Unquoted < > ( ) are split off as their own tokens, so a redirect or subshell never matches a form,
    and an unquoted { } * ? [ # refuses the whole command, since the shell would not pass it on as one argument.
    """
    forms = []
    for piece in split_commands(command):
        if unquoted_expansion(piece):
            return False
        lexer = shlex.shlex(piece, posix=True, punctuation_chars="<>()")
        lexer.whitespace_split, lexer.commenters = True, ""
        try:
            forms.append(pilot_piece(list(lexer)))
        except ValueError:
            return False
    return bool(forms) and None not in forms and any(form != "cd" for form in forms)


class Unparseable(Exception):
    """shlex could not split a piece of the command."""


def git_output(folder, *args):
    try:
        result = subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True)
    except OSError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


class Guard:
    def __init__(self, config, own_prefix):
        self.workspaces = [
            (os.path.realpath(os.path.expanduser(workspace["path"])), set(workspace.get("shared_branches", [])))
            for workspace in config["workspaces"]
        ]
        self.prod_markers = [marker for marker in config.get("prod_markers", []) if marker]
        self.own_prefix = own_prefix

    def shared_branches(self, folder):
        """The shared branches of the workspace holding this folder's main repo; a worktree counts as its main repo."""
        common_dir = git_output(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common_dir is None:
            return set()
        main_repo = os.path.realpath(os.path.dirname(common_dir))
        for path, branches in self.workspaces:
            if main_repo == path or main_repo.startswith(path + os.sep):
                return branches
        return set()

    def current_branch(self, folder):
        return git_output(folder, "rev-parse", "--abbrev-ref", "HEAD")

    def check_command(self, command, folder):
        """The reason the first blocked simple command is blocked, or None."""
        for piece in split_commands(command):
            try:
                tokens = shlex.split(piece)
            except ValueError as error:
                raise Unparseable(error) from error
            while tokens and (ASSIGNMENT.match(tokens[0]) or tokens[0] == "env"):
                if tokens.pop(0) == "env":
                    while tokens and tokens[0].startswith("-"):
                        tokens.pop(0)
            if not tokens:
                continue
            if tokens[0] == "cd":
                target = os.path.expanduser(tokens[1] if len(tokens) > 1 else "~")
                folder = os.path.join(folder, target)
                continue
            reason = self.check(tokens, folder)
            if reason:
                return reason
        return None

    def check(self, tokens, folder):
        program, args = os.path.basename(tokens[0]), tokens[1:]
        if program == "gh":
            return self.check_gh(args)
        if program == "git":
            while len(args) > 1 and args[0] in ("-C", "-c"):
                if args[0] == "-C":
                    folder = os.path.join(folder, os.path.expanduser(args[1]))
                args = args[2:]
            if args and args[0] == "merge":
                return self.check_merge(folder)
            if args and args[0] == "push":
                return self.check_push(args[1:], folder)
            if args and args[0] == "branch":
                return self.check_branch_delete(args[1:])
        if program in DB_CLIENTS:
            for arg in args:
                for marker in self.prod_markers:
                    if marker in arg:
                        return f"{program} against production ({marker})"
        return None

    def check_gh(self, args):
        if args[:2] == ["pr", "merge"]:
            return "gh pr merge merges a pull request"
        if args[:2] in (["pr", "comment"], ["pr", "review"], ["issue", "comment"]):
            return f"gh {args[0]} {args[1]} posts on GitHub"
        if args[:1] == ["api"]:
            method, path, fields, rest = None, None, False, args[1:]
            while rest:
                arg = rest.pop(0)
                if arg in ("-f", "-F", "--field", "--raw-field", "--input") or arg.startswith(
                    ("-f", "-F", "--field=", "--raw-field=", "--input=")
                ):
                    fields = True
                if arg in ("-X", "--method"):
                    method = rest.pop(0) if rest else None
                elif arg.startswith("--method="):
                    method = arg.split("=", 1)[1]
                elif arg.startswith("-X"):
                    method = arg[2:]
                elif arg in GH_API_VALUE_OPTIONS:
                    rest = rest[1:]
                elif not arg.startswith("-") and path is None:
                    path = arg
            if method is None and fields:
                method = "POST"
            if (method or "").upper() in WRITE_METHODS and path and re.search(r"comments|reviews|merge", path):
                return f"gh api {method.upper()} {path} writes to GitHub"
        return None

    def check_merge(self, folder):
        branch = self.current_branch(folder)
        if branch in self.shared_branches(folder):
            return f"git merge on shared branch {branch}"
        return None

    def check_push(self, args, folder):
        positional, rest = [], list(args)
        while rest:
            arg = rest.pop(0)
            if arg in PUSH_VALUE_OPTIONS:
                rest = rest[1:]
            elif arg in ("-f", "--force") or arg.startswith("--force-with-lease"):
                return "forced git push"
            elif arg in ("-d", "--delete"):
                return "git push that deletes a remote branch"
            elif arg.startswith("-") and not arg.startswith("--") and len(arg) > 2:
                if "f" in arg:
                    return "forced git push"
                if "d" in arg:
                    return "git push that deletes a remote branch"
            elif not arg.startswith("-"):
                positional.append(arg)
        refspecs = positional[1:]
        shared = self.shared_branches(folder)
        for refspec in refspecs:
            if refspec.startswith("+"):
                return f"forced git push ({refspec})"
            if refspec.startswith(":"):
                return f"git push that deletes remote branch {refspec[1:]}"
            destination = refspec.split(":", 1)[-1].removeprefix("refs/heads/")
            if destination == "HEAD":
                destination = self.current_branch(folder)
            if destination in shared:
                return f"git push to shared branch {destination}"
        if not refspecs:
            branch = self.current_branch(folder)
            if branch in shared:
                return f"git push from shared branch {branch}"
        return None

    def check_branch_delete(self, args):
        long_flags = {arg for arg in args if arg.startswith("--")}
        letters = {letter for arg in args if arg.startswith("-") and not arg.startswith("--") for letter in arg[1:]}
        forced_delete = "D" in letters or (
            ("d" in letters or "--delete" in long_flags) and ("f" in letters or "--force" in long_flags)
        )
        if not forced_delete:
            return None
        for name in (arg for arg in args if not arg.startswith("-")):
            if not self.own_prefix or not name.startswith(self.own_prefix):
                return f"git branch -D of {name}, which this session did not create"
        return None


def use_approval(path, command):
    """Spend a one-time approval: remove the exact command from the JSON list and say whether it was there."""
    try:
        with open(path) as file:
            text = file.read()
    except FileNotFoundError:
        return False
    try:
        approvals = json.loads(text) if text.strip() else []
    except json.JSONDecodeError:
        approvals = None
    if not isinstance(approvals, list):
        print(f"guard: approvals file {path} is not a JSON list, approving nothing", file=sys.stderr)
        return False
    if command not in approvals:
        return False
    approvals.remove(command)
    with open(path, "w") as file:
        json.dump(approvals, file)
    return True


def ask_juan(reason):
    print(
        f"ASK JUAN: {reason}. Log the exact action as an ASK JUAN entry in your decisions file and do not retry it.",
        file=sys.stderr,
    )
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--approvals")
    parser.add_argument("--own-prefix")
    parser.add_argument("--allow-pilot-commands", action="store_true")
    options = parser.parse_args()

    try:
        with open(options.config) as file:
            config = json.load(file)
        event = json.load(sys.stdin)
        tool = event.get("tool_name", "")
        if tool != "Bash":
            if any(fnmatch.fnmatchcase(tool, pattern) for pattern in config.get("blocked_tools", [])):
                return ask_juan(f"{tool} is a blocked tool")
            return 0
        command = (event.get("tool_input") or {}).get("command", "")
        folder = event.get("cwd") or os.getcwd()

        try:
            reason = Guard(config, options.own_prefix).check_command(command, folder)
        except Unparseable as error:
            print(f"guard: could not parse the command ({error}), letting it through", file=sys.stderr)
            return 0
        if not reason:
            if options.allow_pilot_commands and pilot_command(command):
                print(json.dumps(PILOT_ALLOW))
            return 0
        if options.approvals and use_approval(options.approvals, command):
            return 0
        return ask_juan(reason)
    except Exception as error:
        return ask_juan(f"guard error ({type(error).__name__}: {error})")


if __name__ == "__main__":
    sys.exit(main())
