#!/usr/bin/env python3
"""The pilot's keeper: a launchd user agent that runs every minute, outside every Claude session.

Usage: keeper.py --dir <pilot folder> [--label <label>] [--installed <installed_plugins.json>] on|off|run

on writes ~/Library/LaunchAgents/<label>.plist and loads it, replacing an agent that is already loaded.
When the load fails it deletes the plist, prints one line and exits 1. The plist holds no plugin version
or folder: its command reads installed_plugins.json on every run and runs the installed plugin's keeper.py,
so a plugin update needs no plist edit.

off unloads the agent and deletes the plist. It exits 1 with one line when the agent is still loaded.

run is one keeper run, which launchd starts. It does nothing when <dir>/pilot.session is missing or empty.
An error is printed with its time and traceback and exits 1; launchd sends all output to <dir>/keeper.log.

Standard library only, and valid on Python 3.9.
"""
import argparse
import os
import plistlib
import shlex
import signal
import subprocess
import sys
import time
import traceback
from datetime import datetime

LABEL = "technology.ease.pilot-keeper"
INSTALLED = "~/.claude-ease/plugins/installed_plugins.json"
INTERVAL = 60
TRIES = 5  # launchd can still be unloading the agent when bootout returns, so on and off try again each second
FIND_KEEPER = (
    "import json, sys; "
    'print(next(e for e in json.load(open(sys.argv[1]))["plugins"]["ease@ease-technology"] if e["scope"] == "user")'
    '["installPath"] + "/pilot/keeper.py")'
)


def launchctl(*args):
    return subprocess.run(["launchctl", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True)


def domain():
    return f"gui/{os.getuid()}"


def loaded(label):
    return launchctl("print", f"{domain()}/{label}").returncode == 0


def until(check):
    """Call `check` up to TRIES times, a second apart, until it is true. Returns whether it was."""
    for attempt in range(TRIES):
        if attempt:
            time.sleep(1)
        if check():
            return True
    return False


def plist_path(label):
    return os.path.expanduser(f"~/Library/LaunchAgents/{label}.plist")


def delete_plist(label):
    try:
        os.remove(plist_path(label))
    except FileNotFoundError:
        pass


def agent(folder, label, installed):
    """The plist's content."""
    find = shlex.join(["python3", "-I", "-c", FIND_KEEPER, installed])
    options = shlex.join(["--dir", folder, "--label", label, "--installed", installed, "run"])
    log = os.path.join(folder, "keeper.log")
    return {
        "Label": label,
        "ProgramArguments": ["/bin/sh", "-c", f'keeper=$({find}) && exec python3 "$keeper" {options}'],
        "StartInterval": INTERVAL,
        "EnvironmentVariables": {"PATH": os.environ["PATH"]},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "AbandonProcessGroup": True,  # a background session the keeper starts outlives the run
    }


def on(folder, label, installed):
    path = plist_path(label)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as file:
        plistlib.dump(agent(folder, label, installed), file)
    launchctl("bootout", f"{domain()}/{label}")
    error = ""

    def bootstrap():
        nonlocal error
        result = launchctl("bootstrap", domain(), path)
        error = " ".join(result.stderr.split())
        return result.returncode == 0

    if until(bootstrap) and loaded(label):
        return 0
    launchctl("bootout", f"{domain()}/{label}")
    delete_plist(label)
    print(f"keeper: {label} did not load: {error or 'launchctl does not list it'}", file=sys.stderr)
    return 1


def off(label):
    result = launchctl("bootout", f"{domain()}/{label}")
    delete_plist(label)
    if until(lambda: not loaded(label)):
        return 0
    print(f"keeper: {label} is still loaded: {' '.join(result.stderr.split())}", file=sys.stderr)
    return 1


def pilot_session(folder):
    """The pilot's session id, or "" when there is no pilot."""
    try:
        with open(os.path.join(folder, "pilot.session")) as file:
            return file.read().strip()
    except FileNotFoundError:
        return ""


def run(folder):
    """One keeper run."""
    if not pilot_session(folder):
        return


def terminate(signum, frame):
    """Leave through SystemExit, so subprocess.run kills a claude command in flight."""
    sys.exit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", required=True)
    parser.add_argument("--label", default=LABEL)
    parser.add_argument("--installed", default=INSTALLED)
    parser.add_argument("command", choices=["on", "off", "run"])
    options = parser.parse_args()
    folder = os.path.abspath(os.path.expanduser(options.dir))
    installed = os.path.abspath(os.path.expanduser(options.installed))

    if options.command == "on":
        return on(folder, options.label, installed)
    if options.command == "off":
        return off(options.label)
    signal.signal(signal.SIGTERM, terminate)
    try:
        run(folder)
    except Exception:
        print(f"{datetime.now().isoformat(timespec='seconds')} keeper run failed\n{traceback.format_exc()}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
