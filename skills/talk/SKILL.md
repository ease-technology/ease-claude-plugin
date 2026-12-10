---
name: talk
description: Juan's live product talk. It goes from the job and real use to a review of each task, and ends in approved ticket drafts and one prompt for a fresh session that writes the tickets. User-invoked only, as /ease:talk.
argument-hint: "<a problem, or a list of tasks> | Continue from <absolute path of a talk file>"
disable-model-invocation: true
---

# ease talk

A talk with Juan about what to build. It ends in one approved draft per task and one prompt that a fresh session uses to write the tickets. The talk file is the record, and it is the only thing the talk writes.

## Start

Find the workspace: the current folder, or the nearest folder above it, that contains `.ease-context/`. If there is none, say so in one line, write nothing and stop. Never read `.ease-context/config.json`: it holds the API key.

Work out the project from his words; never ask him to name it. The projects are the folders in `.ease-context/projects/`: read each one's `project.json` (its repo names) and `context.md`. Pick the project whose name, repos or context match what he said. If two projects fit equally well, ask him which one.

`<slug>` is a short lowercase-hyphenated slug of his first message, like `faster-invoice-review`.

When his message is `Continue from <absolute path of a talk file>`, follow [Continue](#continue) instead.

## Rules

- **Read through subagents only.** The talk reads repo code, the running app and every real source only through read-only subagents, started with the Agent tool. Each one is told to read only, and to return file paths and observed behaviour.
- **One write.** The talk session itself edits no code, runs no git command that writes, writes to no tracker, sends no message to any person, starts no `/ease:ticket` or `/ease:build`, and writes no memory file. Its only write is the talk file.
- **His words.** His words go in the talk file as his own sentences, with only dictation noise removed (repeats, fillers, mis-heard words), never a paraphrase. When the talk is unsure what a dictated word was, it asks him about that word before it records the sentence.
- **Tasks in order, nothing else.** Every stage, plan, review and draft contains no dates, days or schedule, only tasks in order.

## The talk file

The path is `<workspace>/.ease-context/handoffs/<slug>-talk.md`. Run `mkdir -p` on its folder first. Rewrite the file after each of Juan's answers, so it always holds the whole talk.

```markdown
# Talk: <slug>

Project: <project>
Tracker: <the tracker he named, or the one in the project's context.md, or "not named">

## Job
open

## Outcome
open

## Research claims
open

## Routes
open

## List
1. <task 1, in his own sentences>
2. ...

## Findings
### 1. <task 1>
<the review entry for this task, or "open">

## Drafts
### 1. <task 1> · <open | approved>
<the draft paragraph for this task>
```

- **The first page** is Job, Outcome with its count, Research claims each with its source and mark, and Routes with the picked one. A heading that is not answered yet says `open`.
- **Tracker** comes from his words, or from the project's `context.md`, in that order. When neither names one, the line says `not named`.
- **Findings** has one entry per task of the List, under the same number.
- **Drafts** has one entry per task of the List, under the same number, each with the status `open` or `approved`.

## The list

When Juan gives N tasks, the talk file lists exactly N tasks, in his order and numbering. The count and the order stay the same through the review, the drafts and the final prompt, unless his own message adds, removes or reorders a task. The talk never splits, merges, defers or adds a task.

## Review

The review has one entry per task. Each entry is written in full sentences that say how it works today, give one real example taken from the code or the data, and tie it to his own words for that task, quoting them. So no entry is a one-line summary.

Each entry names at least one file path or observed app behaviour as evidence, and states exactly one of these:

- live in production
- merged but not deployed
- on a pushed branch
- only local
- not built

A claim that could not be checked is marked "not checked", never stated as fact.

## Drafts

Measure the [context size](#context-size) before the first draft.

Write one paragraph per task, all in one message. Each paragraph says how it works today, what changes, and the existing ticket id it edits or "new ticket".

- **Approvals are plain chat.** He approves or sends back a draft in his own words, and no question tool is used.
- **Sent back.** When he approves some drafts and sends others back, only the ones sent back are rewritten. An approved draft's text in the talk file is never changed afterwards.
- **Asked too early.** When he asks for the prompt, or asks to write the tickets, while at least one draft is open, name the open drafts in one line and print no prompt. This holds also when some drafts are already approved.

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

It is measured before the first draft, and again before the final prompt. Heavy means 350,000 tokens or more, for every model.

- **Before the first draft, at 350,000 or more:** say so in one line, and print the continue prompt of [Continue](#continue) in place of drafting.
- **Before the final prompt, at 350,000 or more:** say so in one line, and print the final prompt.

## Continue

`/ease:talk Continue from <absolute path of a talk file>` goes on with a talk in a fresh session. Read the file in full, past any tool's default length limit. Report which stages are answered and each task's status, both taken from the file. Keep answered stages and approved drafts as they are, and go on from the first open stage or draft.

The continue prompt is one fenced `text` block that holds exactly this command, with the talk file's absolute path and never `~`:

```text
/ease:talk Continue from <absolute path of a talk file>
```

## The final prompt

When the last open draft is approved, measure the [context size](#context-size), then print the prompt alone inside a single fenced `text` block, and stop. Add no summary, question or offer after the block: his next move is copy and paste.

Copy this template word for word and fill in only the path:

```text
/ease:autopilot Write the tickets of the talk file <absolute path of the talk file>.

Read the talk file in full first. Then, for each draft under Drafts, in his order:
1. Do one `/ease:ticket` run per draft, with the draft as the idea.
2. Write the ticket to the tracker the talk file names: edit the existing ticket the draft names, or create a new one when it says "new ticket".

Keep his count and order: no split, merge or added ticket. Write tickets only: no build.

When the tracker cannot be written (no tool, or the write fails), the ticket file stays written, the write is logged as an ASK JUAN entry with the exact step, and the next draft's run goes on.
```
