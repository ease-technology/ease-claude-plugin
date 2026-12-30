# Pilot hooks spike: seven facts about hooks and pushes

Findings 1 to 6 were checked on 2026-12-10 with Claude Code 2.1.345, in one interactive session (not `claude -p`)
started in a temp folder outside this repo. Remote Control was off, and no phone push was sent.

Findings 1 and 2 are positive, so the build goes on.

## How it was checked

- A throwaway plugin, loaded with `--plugin-dir`, held one skill. The skill's frontmatter
  declared `MessageDisplay`, `UserPromptSubmit`, `Stop`, and `PreToolUse`, `PostToolUse` and
  `PostToolUseFailure` with the matcher `PushNotification`. Every hook appended its stdin JSON
  to a log file. The `MessageDisplay` hook also answered
  `{"hookSpecificOutput":{"hookEventName":"MessageDisplay","displayContent":""}}` when the
  batch held the marker `HIDEME`, and printed nothing otherwise.
- The session ran in a pseudo-terminal and its screen was rendered to text, so "the screen
  showed" below means that rendered screen.
- The session ran with `--setting-sources project,local`, so the user's own hooks and installed
  plugins did not load, and the folder's `.claude/settings.json` set
  `"remoteControlAtStartup": false`. The mobile push setting from the user's settings was
  therefore not loaded either.
- Long values in the logged JSON below are cut with `...`. Nothing else is changed.

The source for every shape that was not observed is the Claude Code hooks reference,
https://code.claude.com/docs/en/hooks (read on 2026-12-10). Tasks 5 and 6 take those shapes
from there.

## 1. An empty `displayContent` hides the text: yes

A message whose only batch got `displayContent: ""` left nothing on screen, not even the
bullet. The prompt asked for the word `HIDEME-ONE`. The hook received:

```json
{"hook_event_name":"MessageDisplay","turn_id":"5ba9bb89-...","message_id":"72eb7361-...","index":0,"final":true,"delta":"HIDEME-ONE"}
```

The screen showed the prompt followed directly by the turn footer:

```
❯ Reply with exactly the word made by joining HIDE and ME-ONE, nothing else.

✻ Cooked for 1s · done 8:16 PM
```

Before the skill was invoked, the same kind of prompt showed `⏺ HIDEME-ZERO`, so the hook is
what hid it.

One batch of a longer message can be hidden on its own. A four-line reply came as three
batches, and only the second got the empty replacement:

```json
{"index":0,"final":false,"delta":"ALPHA-VISIBLE\n"}
{"index":1,"final":false,"delta":"HIDEME-TWO\n"}
{"index":2,"final":true,"delta":"GAMMA-VISIBLE\nDELTA-VISIBLE"}
```

The screen showed:

```
⏺ ALPHA-VISIBLE
  GAMMA-VISIBLE
  DELTA-VISIBLE
```

The hidden text stays in the transcript: the `Stop` hook of the first turn logged
`"last_assistant_message":"HIDEME-ONE"`.

## 2. `MessageDisplay` runs when declared in skill frontmatter: yes

The hook was declared only in the skill's frontmatter:

```yaml
hooks:
  MessageDisplay:
    - hooks:
        - type: command
          command: /tmp/pilot-spike/plugin/log.sh MessageDisplay
```

It did not run before the skill was invoked: the first turn of the session left no log file.
It ran from the skill's own first reply onward. The first logged call, in full:

```json
{"session_id":"d453b20c-3980-4933-8338-45ee03da5309","transcript_path":"/Users/.../d453b20c-3980-4933-8338-45ee03da5309.jsonl","cwd":"/private/tmp/pilot-spike/proj","scratchpad_dir":"/private/tmp/claude-501/s/816628844012/scratchpad","prompt_id":"0012c2cf-7993-4eab-8629-c3cf78b8481e","hook_event_name":"MessageDisplay","turn_id":"e6297236-f066-4aab-a0b1-5c3cb34e33a9","message_id":"b3e8eef8-102e-4f7f-810f-d7775327151b","index":0,"final":true,"delta":"SPIKE-LOADED"}
```

The other hooks in the same frontmatter ran too (`UserPromptSubmit`, `Stop`, `PreToolUse`,
`PostToolUse`).

### Input fields that tell the final batch from earlier ones (for task 5)

- `final` is `true` on the last batch of a message and `false` before it. `index` counts the
  batches of that message from 0. `message_id` is the same for every batch of one message.
- `final` marks the end of a **message**, not of a **turn**. A turn that said `STEP-A`, ran a
  tool, then said `STEP-B` produced two calls with the same `turn_id` and `prompt_id`, different
  `message_id`s, and `final: true` on both:

```json
{"prompt_id":"0a6e15a1-...","hook_event_name":"MessageDisplay","turn_id":"ea78bd89-...","message_id":"23fed440-...","index":0,"final":true,"delta":"STEP-A"}
{"prompt_id":"0a6e15a1-...","hook_event_name":"MessageDisplay","turn_id":"ea78bd89-...","message_id":"ec29cc57-...","index":0,"final":true,"delta":"STEP-B"}
```

- So no field in the `MessageDisplay` input says "this is the last message of the turn". The
  end of the turn was seen only by the `Stop` hook, which runs after the text is displayed and
  carries `last_assistant_message` (`"STEP-B"` for the turn above).
- `MessageDisplay` input carried no `permission_mode`. `prompt_id` and `scratchpad_dir` were
  present although the reference's field table does not list them.

## 3. Whether the Remote Control phone view honours it: not observable

Reason: the spike was not allowed to start a session with Remote Control, so no phone view
existed to look at.

The hooks reference does not answer it either. It says only this about where the replacement
applies: "MessageDisplay is display-only: the replacement text changes only what is rendered on
screen. The transcript and what Claude sees keep the original text, so Claude never sees the
replacement, and verbose mode shows the original." It does not mention Remote Control or the
phone. The Remote Control page (https://code.claude.com/docs/en/remote-control) says the
session transcript is what is stored and synced across devices while connected, and the
transcript keeps the original text. Whether the phone shows the original is therefore unknown,
not confirmed. Tasks 5 and 6 take the hook's input and output shape from the hooks reference
and must not rely on the phone hiding anything.

## 4. How a background task's exit starts a turn, and what `UserPromptSubmit` receives

A Bash command run with `run_in_background: true` exited while the session was idle. A new
turn started with no typing. The screen showed:

```
⏺ Background command "Sleep 25 seconds then echo BG-DONE" completed (exit code 0)

⏺ BG-SEEN
```

`UserPromptSubmit` ran for that turn. Its `prompt` was the task notification:

```json
{"session_id":"d453b20c-...","transcript_path":"...","cwd":"/private/tmp/pilot-spike/proj","scratchpad_dir":"...","prompt_id":"aa115bab-4ac4-4ed2-bcb6-03487a82b41d","permission_mode":"auto","hook_event_name":"UserPromptSubmit","prompt":"<task-notification>\n<task-id>blsv0o6ro</task-id>\n<tool-use-id>toolu_012TUNCPyvdZobu5qqRVkQmd</tool-use-id>\n<output-file>/private/tmp/claude-501/-private-tmp-pilot-spike-proj/d453b20c-3980-4933-8338-45ee03da5309/tasks/blsv0o6ro.output</output-file>\n<status>completed</status>\n<summary>Background command \"Sleep 25 seconds then echo BG-DONE\" completed (exit code 0)</summary>\n</task-notification>"}
```

A typed turn, for comparison:

```json
{"session_id":"d453b20c-...","transcript_path":"...","cwd":"/private/tmp/pilot-spike/proj","scratchpad_dir":"...","prompt_id":"62e13c1f-a1d9-477a-a039-106b39bd2844","permission_mode":"auto","hook_event_name":"UserPromptSubmit","prompt":"Reply with exactly the word made by joining HIDE and ME-ONE, nothing else."}
```

- The two inputs have the same fields. Only the content of `prompt` differs: the task turn's
  `prompt` starts with `<task-notification>`. No other input field tells them apart.
- The transcript does tell them apart. The user entry of the task turn has
  `"origin":{"kind":"task-notification","producer":"session-task",...}` and the typed one has
  `"origin":{"kind":"human"}`. The hook input does not carry `origin`.
- Each turn got a new `prompt_id`. In a turn that ran `UserPromptSubmit`, as both of these did,
  the `MessageDisplay` and `Stop` calls carried the same `prompt_id` as its `UserPromptSubmit`.
- Checked on 2026-12-16 with Claude Code 2.1.349: a `!` command starts a turn with no
  `UserPromptSubmit`. `MessageDisplay` and `Stop` run for that turn with a new `prompt_id`. Every
  turn a notification starts does run `UserPromptSubmit`, so a `prompt_id` first seen in
  `MessageDisplay` or `Stop` belongs to a turn Juan started.
- Checked on 2026-12-16 with Claude Code 2.1.349: `UserPromptSubmit` runs again for a
  notification in the middle of a turn, with that turn's `prompt_id`, while one that arrives
  after the turn ended gets a new `prompt_id`. A message typed during a background turn also
  carries that turn's `prompt_id`.
- The `Stop` hook of the turn that left the task running listed it:
  `"background_tasks":[{"id":"blsv0o6ro","type":"shell","status":"running","description":"Sleep 25 seconds then echo BG-DONE","command":"sleep 25; echo BG-DONE"}]`.

## 5. When `PushNotification` refuses a push, and the exact refusal text

Two refusals were observed, both with Remote Control off. In both the call itself succeeded:
`PostToolUse` ran and `PostToolUseFailure` never did.

**The terminal is active.** Called a few seconds after a typed prompt. Nothing was sent. The
text Claude received as the tool result, from the transcript:

```
Not sent — this terminal is active, so your output here already reaches the user; a separate notification would be redundant.
```

The screen showed `Not sent because you're active in this terminal.` The hook saw
`"pushSent":false,"localSent":false,"disabledReason":"user_present"`.

**Remote Control is not connected.** Called from a turn started by a background task, about
100 seconds after the last typing. A terminal notification went to the test pseudo-terminal
and the phone push was refused. The tool result text:

```
Terminal notification sent. Mobile push not sent (Remote Control inactive).
```

The screen showed `Terminal notification sent.` The hook saw
`"pushSent":false,"localSent":true,"disabledReason":"no_transport"`.

**Not observable:** a refusal while Remote Control is connected (for example with the mobile
push setting turned off), and a push that is really sent. Reason: both need a Remote Control
session, and the second needs a real push. The hooks reference does not describe
`PushNotification` results; it says of `PostToolUse` input: "The exact schema for both depends
on the tool. For a failed call, `tool_response` is the error text as a string." Two more result
texts sit next to the observed ones in the 2.1.345 binary's strings. They were read from the
binary, not seen at run time, and no `disabledReason` value is known for them:

```
Push not sent — mobile push is disabled in /config.
Terminal notification sent. Mobile push requested.
```

## 6. A hook after the `PushNotification` call sees its answer: yes, in `tool_response`

A `PostToolUse` hook with the matcher `PushNotification` ran after each call. The answer is the
object in `tool_response`. It is structured, and it does not contain the sentence Claude
receives. The first call, in full:

```json
{"session_id":"d453b20c-...","transcript_path":"...","cwd":"/private/tmp/pilot-spike/proj","scratchpad_dir":"...","prompt_id":"c2d4715e-f511-441e-aeb3-95b74e6863f9","permission_mode":"auto","effort":{"level":"medium"},"model":"claude-haiku-5-5","context_window":{"context_window_size":1000000},"hook_event_name":"PostToolUse","tool_name":"PushNotification","tool_input":{"message":"spike test","status":"proactive"},"tool_response":{"message":"spike test","pushSent":false,"localSent":false,"disabledReason":"user_present","sentAt":"2026-12-11T01:18:16.194Z"},"tool_use_id":"toolu_019nHxGqNSftWu5EnshSUiJM","duration_ms":0}
```

The second call's `tool_response`:

```json
{"message":"spike idle test","pushSent":false,"localSent":true,"disabledReason":"no_transport","sentAt":"2026-12-11T01:20:51.910Z"}
```

- `tool_response.pushSent` says whether a phone push was requested, `tool_response.localSent`
  whether a terminal notification was sent, and `tool_response.disabledReason` why the phone
  push was not sent.
- **Not observable:** the `tool_response` of a push that was sent (`pushSent: true`), because
  no real push was allowed. Whether `disabledReason` is absent or empty then is unknown. The
  hooks reference gives the surrounding `PostToolUse` shape (`tool_name`, `tool_input`,
  `tool_response`, `tool_use_id`, `duration_ms`) and says the schema of `tool_response`
  "depends on the tool"; task 6 takes the shape from there and reads `pushSent` as the one
  signal that a push went out.

## 7. A message from another session runs `UserPromptSubmit`: yes, when sent to the socket address

Checked on 2026-12-30 with Claude Code 2.1.358, in two throwaway haiku background sessions in
`~/ease`, a folder that was already trusted, because `claude --bg` refuses an untrusted one. Their
tools were turned off. A throwaway plugin skill logged `UserPromptSubmit` and `Stop` from its
frontmatter, and each session was live and idle with those hooks loaded. Both were stopped
afterwards. The messages were sent with
`claude -p "<prompt>" --model haiku --no-session-persistence --allowedTools "SendMessage,ListAgents" < /dev/null`
under `env -i` with `HOME`, `PATH`, `USER`, `LOGNAME` and `CLAUDE_CONFIG_DIR`.

### Which address reaches a session

| Address | Result |
| --- | --- |
| full session id | not sent: `No agent named '<id>' is reachable. Use ListAgents to see everyone you can message.` |
| 8-character id | not sent, the same error |
| session name | arrived, but two sessions can share a name |
| `uds:/tmp/cc-socks/<pid>.sock` | arrived |

- `<pid>` is the session's `pid` in `claude agents --json --all`. The keeper must use this socket
  address: ids do not work and a name can reach the wrong session.
- An earlier session in auto mode also received a message by name, so auto mode does not hold it.
- The sender's answer began with `SENT` after a success, sometimes followed by more text, and with
  `Not sent. The exact error was` after a failure. So a message counts as sent only when the answer
  starts with `SENT`.

### What the hooks receive

`UserPromptSubmit` ran for the message sent to the socket, with `prompt_id`
`3b104157-c327-4148-a74b-d3f42569e3a3` and this `prompt`:

```
<cross-session-message from="uds:/tmp/cc-socks/12134.sock" from-name="ease-98" from-mode="prompting">
peer check one, reply with the word OK
</cross-session-message>
```

- `Stop` then ran with the same `prompt_id`.
- In the transcript the user line has that `promptId` and `origin.kind` `"peer"`. Its content is
  `Another Claude session sent a message:`, then the block above and a note that the user did not
  type it.
- So `prompt-check` sees a wake that holds `ease pilot backstop tick` and stores it as untyped, and
  nothing has to be read from the transcript.

### Hooks after a resume

Observed earlier the same day: after `claude stop` and `claude --bg --resume <id>`, the session kept
its id but its skill hooks no longer ran.

## Real run of the keeper

Done on 2026-12-30 with Claude Code 2.1.358: this checkout's keeper under launchd, with the label
`technology.ease.pilot-keeper-test`, a temporary pilot folder, no watcher, and an idle haiku background session
with its tools off as the pilot. A `claude` wrapper refused `-n pilot`.

| Time | What happened |
| --- | --- |
| 13:17:19 | `on` exited 0, with a `once 2026-12-30 13:20` timer |
| 13:20:20 | `timer [keeper-test] fired at 2026-12-30 13:20` landed in `inbox.txt`, once, and the wake began |
| 13:20:24 | the message reached the session |
| 13:20:26 | the session answered |
| 13:20:30 | `off` exited 0, after one wake |

- Nothing was left behind: `launchctl print` does not find the label, and the plist, the session in
  `claude agents` and the folder are gone.
- The session, which had not loaded the pilot skill, answered that it does not run the wake steps because the
  message came from another session. So SKILL.md now says that the keeper's wake arrives that way and counts as
  the backstop's own tick.
- `keeper.log` held only Claude's warning that this sign-in can end from now until 2027-01-01. The keeper can wake,
  start and resume nothing after the sign-in ends, until `claude auth login`.

A follow-up run on the same day used a session with the pilot skill:

| Time | What happened |
| --- | --- |
| 13:30:53 | the keeper started a pilot with `/ease:pilot keeper` |
| 13:31:48 | by then it had taken over and logged the waiting line |
| 13:37:32 | the keeper's message reached it |
| 13:37:43 | by then it had taken and carried out the timer line |

### A session can be listed `busy` with no turn

Observed on 2026-12-30 on background and interactive sessions: a session whose turn has ended stays listed `busy`
in `claude agents` while a background task it started still runs. The pilot always has one, its watcher. So
`busy` alone does not say that a cut session works again.

The transcripts under `~/.claude-ease/projects` tell the two apart. After a limit error, a resume, a wake, a
message or a task-notification writes a user line before the new turn's first answer, and without one of these the
error stays the last user or assistant line. The one exception seen is a slash command such as `/model`, which writes
user lines and starts no turn. A session cut and then left after such a command counts as busy until its background
task ends.
