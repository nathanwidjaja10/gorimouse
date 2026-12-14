# Office Board

A pixel-art status board for your Claude Code chats, and the receiver of their hook events. No install: Python standard library plus one HTML file.

The board only **re-implements the small receiver contract** (`POST /api/v1/events`) of
[claude-office](https://github.com/paulrobello/claude-office) by Paul Robello (MIT), whose `claude-office-hook` client is installed
separately by `install.sh --with-hooks`. See `../NOTICE.md`.

## Run it

- From GoriMouse: press Start on the **Office Board** card, then open http://127.0.0.1:8060/.
- From a terminal: `office/start.sh` (or `python3 office/server.py`).
- **Demo mode**: `office/start.sh --demo` or `OFFICE_BOARD_DEMO=1 python3 office/server.py`. It serves made-up chats and touches
  nothing real: no database, no Claude desktop files, no key file. Use it for screenshots.
- Port: `OFFICE_BOARD_PORT` (default 8060). Database: `OFFICE_DB` (default `~/.local/share/gorimouse/office.db`).

The server has to be running for new events to be recorded: the hooks (`claude-office-hook`) POST to
`http://localhost:8060/api/v1/events` (set in `~/.claude/claude-office-config.env`, `CLAUDE_OFFICE_API_URL`). When the server is down the hooks
fail silently and the events sent in the meantime are lost; your chats are never affected.

## Data and privacy

- Events are stored in `OFFICE_DB` (SQLite, WAL) and deleted automatically after `KEEP_DAYS` = 2 days (checked hourly). To wipe everything: stop the server and delete the file.
- The server **listens on 127.0.0.1 only** and never talks to the network. It rejects any `Host` other than `127.0.0.1:<port>` / `localhost:<port>`
  (so a web page cannot reach it through DNS rebinding) and, when `CLAUDE_OFFICE_API_KEY` is set in the hooks' config file, requires the same value in
  the `X-API-Key` header (a browser cannot add that header to a cross-site request, so a web page cannot inject fake events). A missing or wrong key gets
  `403`. The key file is re-read when it changes. Bodies are limited to 1 MB and validated.
- Demo mode stores nothing and ignores posted events.

## What it reads (local, read-only, never written)

1. `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json` and `ccd-session-presets.json`: the preset a chat was started from
   (`startedFromEnvironmentId`), its title and the desktop app's own session id (`local_...`).
   These are internal files of the Claude desktop app; if the format changes, every chat is simply treated as a programmer and titles fall back to
   the transcript title or the project name.
2. `claude_desktop_config.json`: the list of pinned chats (`preferences.epitaxyPrefs["starred-local-code-sessions"]`).
3. A chat's transcript tail (only files under `~/.claude/projects`, last 256 KB, cached 30 s) for its latest `custom-title`, when the desktop app has no entry for it
   (CLI or headless runs).

## Character states

`working` (a tool is running, the bubble shows the tool name), `thinking` (a prompt was sent or between tools), `waiting` (hand raised; the browser tab title
becomes "(N) Office Board"), `done` (10 minutes after a stop), `idle` (zzz). A chat with no event for 2 hours is hidden (6 hours while it waits for you).
A working or thinking chat with no event for 5 minutes is treated as interrupted and becomes idle.

`waiting` has two reasons:

- **approval** (red "!" bubble): a `permission_request` or a permission notification for an ordinary tool (Bash, Edit, ...).
- **question** (yellow "?" bubble, "waiting for your answer"): an unanswered `AskUserQuestion` / `ExitPlanMode` (Claude Code sends `pre_tool_use`, `permission_request`
  and a permission notification for these; all count as a question), or a turn that ended with a `wrap_up` card carrying an `ask`. It ends when you send a prompt.
  A question written as plain text is not detected, because the hooks do not send the reply text.

## Roles, characters and quick prompts (`roles.json`, re-read on every request)

The shipped file is deliberately plain: everyone is a `programmer`, with three neutral quick prompts.

- `default`: the role of every chat (`programmer`). The only other role is `pa` (an assistant drawn in the top-right corner with a headset and a broom).
- `presets`: Claude desktop preset name -> role. `projects`: project name (as the hook reports it) -> role. `overrides`: session id (the first 8 characters are enough) -> role.
  Order: overrides, projects, presets, default. Example: `"projects": { "my-inbox-bot": "pa" }`.
- `project_styles`: project name -> character kind (`human`, `cat`, `robot`, `bunny`, `bear`, `frog`), so a desk shows at a glance which project it belongs to.
  A project that is not listed gets a kind from a hash of its name. Individual colours still differ per chat; the `pa` and "YOU" characters are always human.
- `stale_minutes` (120) / `stale_waiting_minutes` (360): how long a quiet chat, or one still waiting for you, stays on the board. `done_minutes` (10): how long "done" shows before "idle".
- `quick_prompts`: the buttons shown in the call-a-chat pop-up for every chat. `chat_prompts`: per-chat sets, each `{ "match": ["title fragment", "local_abc123"], "prompts": [{ "label": "...", "text": "..." }] }`
  (a `match` entry is a piece of the chat title, or an id starting with `local_`; a matching entry replaces the default buttons).

`presets`, `projects`, `project_styles`, `overrides` and `chat_prompts` may all be empty.

## Room styles

The **Style** button in the header switches between *City Night* (rainy city at night, purple/teal) and *Control Room* (a rusty control room at sunset).
The choice is remembered in the browser (`localStorage`). Everything is drawn with code (`fillRect`); there are no external assets.
**Office focus** (key `F`, or `#focus` in the address) shows only the canvas, scaled to the window; this is what the desktop widget loads.

## Calling a chat back

Click a character, or a chip in the "Pinned in Claude" row. The pop-up has a prompt box, the quick buttons and **Copy prompt & open chat**. The Claude app has no deep link
that fills the prompt box of an existing chat (`claude://code/continue` only accepts `?session=`), so the prompt is copied to the clipboard and the chat is opened:
press Cmd+V, then Enter. The last draft per chat is remembered in the browser. A chat from the CLI (no desktop session file) can only be copied.

## Pinned chats

Read from the desktop app's sidebar pins. They stay listed even when the chat is idle and gone from the board.

## Subagents

Running subagents are drawn as tiny helpers beside their chat's desk (3 at most, the rest as "+N"). They are counted from the chain
`subagent_start` -> `subagent_info` -> `subagent_stop`; a foreground Agent call counts from its `pre_tool_use` until its `post_tool_use`. A subagent that never reports a stop is dropped after 60 minutes.
Background Explore agents send no start event, so they are not always visible.

## Removing it

Stop the server and delete the folder (and the database file if you want the data gone). Nothing outside it is changed.
