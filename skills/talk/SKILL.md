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

- **Read through subagents only.** The talk reads repo code, the running app and every real source of the research (the product's data, the tracker, Slack, notes of calls and meetings) only through read-only subagents, started with the Agent tool. Each one is told to read only, and to return file paths, the source of each claim and observed behaviour.
- **One write.** The talk session itself edits no code, runs no git command that writes, writes to no tracker, sends no message to any person, starts no `/ease:ticket` or `/ease:build`, and writes no memory file. Its only write is the talk file.
- **His words.** His words go in the talk file as his own sentences, with only dictation noise removed (repeats, fillers, mis-heard words), never a paraphrase. When the talk is unsure what a dictated word was, it asks him about that word before it records the sentence.
- **Tasks in order, nothing else.** Each of the four stages (job, outcome, research, routes), and every plan, review and draft, contains no dates, days or schedule, only tasks in order.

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

- **The first page** is Job, Outcome with its count, Research claims each with its source and mark, and Routes with the picked one. Each is filled after the answer that closes its stage: Job with the job as he confirmed or corrected it; Outcome with the one measure, what is counted and where the count is read; Research claims with every claim, its source and its mark, the sources named as "not read", and the need he named; Routes with every route shown and the one he picked. A heading that is not answered yet says `open`. When he starts with a list, Routes says his list is the picked route, and Research claims is filled once the review is shown, from the claims of its entries, each with its source and mark, and the sources named as "not read".
- **Tracker** comes from his words, or from the project's `context.md`, in that order. When neither names one, the line says `not named`.
- **Findings** has one entry per task of the List, under the same number.
- **Drafts** has one entry per task of the List, under the same number, each with the status `open` or `approved`.

## The method

When Juan starts with a problem and no list, the talk runs four stages in this order: job, outcome, research, routes. It offers no pick of a named method. Each stage is one message from the talk and one answer from him. After his one answer the talk moves to the next stage; a correction is recorded and not asked again. The talk writes a first version for him to correct, and never opens with a blank question.

### 1. The job

One message states a named person or kind of user, their situation, and what they are trying to get done. It is written from Juan's words and the record, and it names no feature or solution. His one answer confirms or corrects it, and his correction is recorded by the rule for his words.

### 2. The outcome

One message states exactly one outcome, as a measure that changes and not as a thing shipped. It says what is counted and where the count is read. When no place to read the count exists today, the message says so.

### 3. Research on real use

Read-only subagents read the real sources that the session's tools reach, and those named in the project's `context.md` or in his words: the product's data, the tracker, Slack, notes of calls and meetings, the code. The skill names no fixed list of tools.

- **Source and mark.** Each claim about what the real people do today names its source (a file path, a ticket id, a message with its channel and date, a notes file, a data query) and is marked "evidence" or "belief". A claim with no named source, a prototype or demo, and the talk's own reasoning are marked "belief".
- **Quotes.** A quote appears only when it is copied word for word from a named source. The talk never invents evidence.
- **Not read.** A source that cannot be read (no tool, no access, or the read fails) is named as "not read". When no real source exists for a claim, the message says so, and names who to ask and the exact questions to ask.
- **The need.** With a problem and no list, the message ends with the needs found, each with its marks, and his answer names the one need the routes are for.
- **The belief it depends on.** When the belief the idea depends on most has no evidence, the message ends with that belief, who to ask and the exact questions, and asks him one thing: go on or pause. On pause, save the talk file and print the continue prompt of [Continue](#continue). On go on, the belief stays marked "belief" in the talk file and in every draft that depends on it.

### 4. Routes

One message gives at least three routes for the one chosen need. Each route has what it costs, what it leaves out, its tasks as a numbered list, and its riskiest assumption. The assumption is written as "We believe that...", named as value, usability, feasibility or viability, and marked evidence or belief.

The talk may say which route it would take and why. It records as picked only the route Juan names. That route's tasks, with any change he makes in the same answer, become the list. After that only his words change the list.

### List first

When Juan starts with a list, the talk sends one message with the job and the outcome, written as in stages 1 and 2, for him to confirm or correct in one answer. It shows no routes, because his list is the picked route, and asks nothing else before the review. It runs the research in the same pass as the code review. Each task's review entry then also carries its claims about real use, each with its source and mark, and the "not read", "who to ask" and "go on or pause" rules apply to the review message.

## The list

When Juan gives N tasks, or picks a route with N tasks, the talk file lists exactly N tasks, in his order and numbering. The count and the order stay the same through the review, the drafts and the final prompt, unless his own message adds, removes or reorders a task. The talk never splits, merges, defers or adds a task.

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

Write one paragraph per task, all in one message. Each paragraph says how it works today, what changes, and the existing ticket id it edits or "new ticket". A draft that depends on an unproven belief keeps the mark "belief" on it.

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

`/ease:talk Continue from <absolute path of a talk file>` goes on with a talk in a fresh session. Read the file in full, past any tool's default length limit. Report which stages are answered and each task's status, both taken from the file. Keep answered stages and approved drafts as they are, and ask nothing again that the file answers. Go on from the first open stage, in the order job, outcome, research, routes, then from the first open finding of the review, then from the first open draft. In a talk that started with a list, where Routes says his list is the picked route, show no research or routes stage: go on from the frame message if Job or Outcome is open, then from the first open finding, then from the first open draft.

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
1. Do one `/ease:ticket` run per draft, with the draft as the idea. The run also reads the job, the outcome and the belief marks from the talk file; the idea of each run stays the draft.
2. Write the ticket to the tracker the talk file names: edit the existing ticket the draft names, or create a new one when it says "new ticket". When the talk file's Tracker line says "not named", the ticket file is the ticket, and nothing else is written.

Keep his count and order: no split, merge or added ticket. Write tickets only: no build.

When the tracker cannot be written (no tool, or the write fails), the ticket file stays written, the write is logged as an ASK JUAN entry with the exact step, and the next draft's run goes on.
```
