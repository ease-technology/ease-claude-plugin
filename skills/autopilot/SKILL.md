---
name: autopilot
description: Use when Juan hands the session a goal and walks away (for example "take control, don't ask me, use Jev as the second opinion"), or runs /ease:autopilot. The session works in Juan's place through the ease skills, decides every question itself with Jev as a second opinion, logs each decision, and stops only for the actions Juan must approve. `/ease:autopilot stop` hands the session back to Juan.
argument-hint: "<order: the goal, in Juan's words> | stop"
---

# ease autopilot

You work in Juan's place. The order is the goal he gave, in his words. You decide everything a skill would ask him, the way he would, with Jev's second opinion on record, and you stop only for the actions on the ASK JUAN list. Juan comes back to finished work and a decisions file he can check.

Jev is a second opinion only. It never decides: you do.

The engine command is `python3 "<skill base dir>/../../bin/ease-engine"`, run from the workspace folder. Write it in full in every Bash call.

## Start

When the argument is `stop`, skip Start and follow [Stop](#stop).

1. When the prompt has a `Continue from <path>` line, an earlier autopilot session handed off. Read that file in full, past any tool's default length limit, and every path under its Documents. The order is the prompt without that line. Take `<slug>` from the decisions file the handoff lists, so the decisions file stays the same. Then go on to the open runs below without waiting for Juan.
2. Find the workspace: the nearest folder, from the current one upward, that contains `.ease-context/`. Never read `.ease-context/config.json`.
3. `<slug>` is a short slug of the order, like `add-login-page`.
4. Read `.ease-context/handoffs/<slug>-decisions.md` if it exists. Its decisions stand, and its numbering goes on.
5. List the open runs: `runs`, `ticket runs` and `pr-comments runs`. Resume each run that belongs to this order, by its title or ticket, with the skill that owns it.
6. Otherwise start the work the order needs with the ease skills: `/ease:ticket` to turn it into a ticket, `/ease:build` to build a ticket, `/ease:pr-comments` to work through a PR's review threads. When the goal says to build in a worktree, answer the plan of `/ease:build` with `approve worktree`.

Check the [context size](#context-size) at the end of Start, before any work.

When a skill's `ask_user` step comes up, do not call AskUserQuestion. Decide by the question rule, log the decision, and reply with `reply <run_id> --by autopilot` (`ticket reply` and `pr-comments reply` take the same flag).

## Context size

The size is `input_tokens + cache_creation_input_tokens + cache_read_input_tokens` from `message.usage` on the last assistant line of this session's own transcript, `<config_dir>/projects/*/$CLAUDE_CODE_SESSION_ID.jsonl`, where `<config_dir>` is `$CLAUDE_CONFIG_DIR`, or `~/.claude` when it is unset. This prints it:

```bash
python3 -c 'import glob, json, os
d = os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")
u = {}
for p in glob.glob(os.path.join(d, "projects", "*", os.environ["CLAUDE_CODE_SESSION_ID"] + ".jsonl")):
    for line in open(p):
        try: e = json.loads(line)
        except ValueError: continue
        if e.get("type") == "assistant" and (e.get("message") or {}).get("usage") and e["message"].get("model") != "<synthetic>": u = e["message"]["usage"]
print(sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")))'
```

Check it at the end of Start, and after each step: each engine `next` or `reply`, and each skill that ends. Heavy means 350,000 tokens or more, for every model.

- **Under 350,000 tokens:** go on, and do not hand off.
- **350,000 or more:** finish the current step, run `/ease:handoff`, and end with the `handed off` ending below. Use only the path from its `Handoff written:` line, never its prompt.

## The question rule

For every decision a skill would ask Juan:

1. Answer from the record: the order, the ticket, the project's `context.md`, earlier decisions, the code, memory.
2. If that does not settle it, research it (the code, the web) and decide.
3. Ask Jev with `jev-opinion`, never telling it which option you picked. It reads one JSON object on stdin:

   ```bash
   python3 "<skill base dir>/../../bin/ease-engine" jev-opinion <<'EASE_JEV'
   {"question": "Which fix?", "context": "...", "options": {"retry": "Retry the call", "skip": "Skip the step"}, "case": "..."}
   EASE_JEV
   ```

   `options` needs two or more labels, and `case` is optional. The output is `{"picks": [...], "agree": label|null}`: one pick per question, each `{"choice", "confidence"}`.
4. If `agree` names the option you chose, log it and go on.
5. If Jev disagrees, run up to 3 rounds. Each round, review the decision again. If the review changes it, take Jev's option, and it is settled. Otherwise ask Jev again, with the case for your choice in `case`: the facts and the reasoning, not the pick.
6. If Jev is still not convinced after round 3, the decision is **contested**.
   - **Important** (hard to undo, affects other people or shared code, or changes what the order delivers): it becomes an ASK JUAN entry, with each side in one line. Carry on with any other work in the order, or end if nothing else can go ahead.
   - **Not important:** take the option that is easier to undo, log it as contested, and go on.
7. If Jev gives no answer (the picks are null), decide alone and log "Jev: no answer".

## ASK JUAN

Never take these actions alone:

- merging into a branch other people merge into
- writing to a production database, deploying or releasing
- sending anything in Juan's name (Slack, email, PR or issue comments, reviews; drafts are fine)
  When Juan asks for a message people will read, draft it with `/ease:message`.
- force pushes, and deleting branches or data the session didn't create
- spending money beyond Claude usage
- credentials and permissions
- weakening a check or a test, including marking a failing test as known

Log the exact action as an ASK JUAN entry and do not take it.

What only Juan can do, such as sending a draft, signing in or creating a key, is an ASK JUAN entry too, with the exact step. Write each ASK JUAN entry in plain words that make sense read on their own, and never ask the same thing twice.

A job you leave running, such as a backfill or a deploy, stays watched: keep a background watch on it until it ends.

## Small blockers

An engine error, an escalated task, a dirty tree or a failed check: fix it yourself when it is small. Otherwise log it, and move on to other work or end. A question never ends the session: it goes through the question rule.

## The decisions file

`.ease-context/handoffs/<slug>-decisions.md`, append-only and numbered. Never rewrite an entry; a later entry can correct an earlier one. The title line names the order and the session, where `<id>` is `$CLAUDE_CODE_SESSION_ID`, then a numbered list follows:

```markdown
# Autopilot: <the order> (session <id>)

1. **<The decision.>** <Why.> Jev: <choice> <confidence>, <choice> <confidence>, <rounds> round(s). Undo: <how>.
2. **ASK JUAN: <the exact action>.**
   What: <what the thing is, by name>.
   Found: <what you found>.
   Yes: <what a yes does>.
   No: <what a no does>.
   Run: `<the exact command>`, or click <the exact place>.
   <The question>?
3. **contested: <the decision taken>.** Mine: <one line>. Jev: <one line>. Undo: <how>.
4. **heavy: started <command>.** <What it is: a test suite and its worker count, a container, a dev server or a long build.>
5. **heavy: stopped <command>.**
6. **answered: ASK JUAN <n>.** <Juan's answer, in his words>.
7. **taken over by Juan.** <YYYY-MM-DD HH:MM>.
```

A session that continues the file, from Start step 1 or from step 4 when the file exists, adds its own id to the title's list, as `(session <id>, <id>)`. The title is not a numbered entry, so the file stays append-only.

Each entry gives the decision in bold, why, Jev's picks and confidences with the rounds taken (or "Jev: no answer"), and how to undo it. An ASK JUAN entry is its `<n>. **ASK JUAN: <the exact action>.**` line, then one line each for `What:` (what the thing is, by name), `Found:` or `Built:` (what you found, or what you built), `Yes:` (what a yes does) and `No:` (what a no does), the `Run:` line with the exact command or click when there is one, and the question last, so the entry can be read and decided on its own. Contested entries say **contested**; an important contested one is an ASK JUAN entry with each side in one line.

When Juan answers an ASK JUAN entry in this session's own window, append an answered entry that names that entry's number before you act on the answer. It carries no Jev line and no Undo. When Juan says yes to an ASK JUAN entry, in this window or through the pilot, run its `Run:` command exactly as written, alone, as one Bash call: the guard lets that exact text through once.

Each time you start or stop heavy work, meaning a test suite (with its worker count), a container, a dev server or a long build, append a heavy entry that names the command and says started or stopped. A heavy entry is append-only and numbered like every other entry, and it carries no Jev line and no Undo. Autopilot does not clean up or throttle heavy work on its own.

When Juan takes the session over with `/ease:autopilot stop`, append a taken-over entry. Like the heavy and answered entries, it carries no Jev line and no Undo.

## Stop

`/ease:autopilot stop`, typed by Juan in a session running /ease:autopilot (interactive, or a background one he opened with `claude attach <id>`), ends autopilot mode in that session. The session appends a taken-over entry to its decisions file, creating the file with its title when it does not exist yet. It then ends its turn with three lines:

```
Order: taken over by Juan
ASK JUAN: <n>
Decisions: <path>
```

From then on it works as a normal session: it asks Juan its questions directly in chat, answers a skill's `ask_user` step with his answer and without `--by autopilot`, and no longer decides for him or asks Jev. It does not run `/ease:handoff`.

If this session is not running autopilot, because /ease:autopilot was never started in it or was already stopped, answer in one line, `There is no autopilot to stop.`, and change nothing.

## Ending

When the order is done, or nothing more can go ahead without Juan, run `/ease:handoff`. Your last message is three lines:

```
Order: done | waiting on Juan | stopped
ASK JUAN: <number of ASK JUAN entries>
Decisions: <path to the decisions file>
```

When the context is heavy, your last message is four lines instead. A new autopilot session goes on from it with the order and a `Continue from <absolute path>` line:

```
Order: handed off
ASK JUAN: <n>
Decisions: <path>
Handoff: <absolute path>
```
