# GoriMouse

A small macOS menu bar toolbox for people who run a lot of local things (and a lot of Claude Code chats):

- **Control panel**: one card per local service with a start button, a live resource speedometer (turns red above 20 % of your laptop) and a stop button.
- **Office Board**: a pixel-art office where every Claude Code chat is a little character that works, thinks, waits for you, or sleeps. It sits on your desktop as a widget.
- **Meeting Assistant**: records a browser-tab meeting (or an uploaded file), transcribes it with Gemini, and writes a summary, decisions and action items.
- **AutoScreenshot**: takes a screenshot every N seconds into a folder you choose.
- **Your own websites**: add any local dev server or site to the panel so you can start, watch and stop it from the menu bar.

<p align="center"><img src="docs/screenshots/office-board.png" alt="Office Board" width="640"></p>
<p align="center"><img src="docs/screenshots/control-panel.png" alt="Control panel" width="360"></p>

macOS only (Swift/AppKit). Developed and tested on Apple Silicon with macOS 26; Intel Macs and older macOS versions are untested.

## Install with an AI agent (recommended)

Open this repository in Claude Code, Codex, Cursor or any coding agent and say:

> **install this repo on my computer**

The agent reads [`AGENTS.md`](AGENTS.md), checks your machine, asks which parts you want, asks for your consent before touching `~/.claude/settings.json`, installs, and verifies with `./doctor.sh`.

Don't have the repo yet? Tell the agent: *"clone https://github.com/nathanwidjaja10/gorimouse and install it on my computer"*.

## Install by hand

Requirements: macOS, Xcode Command Line Tools (`xcode-select --install`), Python 3.9+ (3.12+ for Meeting Assistant). For the Claude Code hooks add `git` and [`uv`](https://docs.astral.sh/uv/) (`brew install uv`). For Meeting Assistant add `ffmpeg` (`brew install ffmpeg`).

```bash
git clone https://github.com/nathanwidjaja10/gorimouse.git
cd gorimouse
./install.sh --with-hooks     # drop --with-hooks if you do not want the Claude Code hooks
./doctor.sh
```

What `install.sh` does is listed in [`AGENTS.md`](AGENTS.md#side-effects-of-the-installer-so-you-can-report-them). Options: `--no-meeting`, `--no-screenshot`, `--login-item`, `--no-open`, `--help`.

Then:
1. Restart any open Claude Code sessions (so they load the hooks).
2. Click the gauge icon in the menu bar, press **Start** on *Office Board*, and open <http://127.0.0.1:8060/> (or look at the desktop widget).
3. Meeting Assistant: get a free key at <https://aistudio.google.com/apikey> and put it in `services/meeting-assistant/.env` as `GEMINI_API_KEY=`. Without a key you can still try the UI with `DRY_RUN=1`.

## Use it

| What | How |
|---|---|
| Open the control panel | Click the gauge icon in the menu bar |
| Start / stop a service | Start and Stop buttons on its card. Stop sends SIGTERM to the whole process tree and SIGKILL after 3 s |
| Red card | The service uses more than 20 % of your laptop (the larger of CPU and RAM). Change `threshold_percent` in the config |
| Window options (zoom, always on top) | Right-click the menu bar icon |
| Focus view of the office | The desktop window loads `/#focus`; the same view is the "Focus" button on the page |

The widget never starts a service by itself. Services started from a terminal are detected by their port and can be stopped from the panel too.

### Add your own website
Any command + port becomes a card:

```bash
python3 scripts/add-service.py --id myapp --name "My app" \
  --command 'cd ~/projects/myapp && exec npm run dev' --port 5173
```

Or tell your agent: *"add my project at ~/projects/myapp to GoriMouse"*. Full guide with examples: [`docs/add-your-site.md`](docs/add-your-site.md).

### Office Board in short
- One character per Claude Code chat, one character kind per project (human, cat, robot, bunny, bear, frog), configurable in `office/roles.json`.
- States: working (tool name in a bubble), thinking, **waiting** (red `!` for a permission, yellow `?` for a question you must answer), done, idle. Chats silent for 2 h disappear.
- Click a character for a pop-up with quick prompts that you can copy and paste into the chat. Pinned chats of the Claude desktop app are shown as chips.
- Read-only: it listens on 127.0.0.1 only, never calls the network, and only reads (never writes) the Claude desktop app's session files to learn titles and pins.
- `python3 office/server.py --demo` runs it with fake chats (used for the screenshots, handy to try it without hooks).
More in [`office/README.md`](office/README.md).

## Layout

```
widget/     the menu bar app (Swift): main.swift, Core.swift, Panel.swift, icons, build.sh
office/     Office Board server (Python stdlib) + page (canvas) + roles.json
services/
  meeting-assistant/   FastAPI app, Gemini transcription, web UI, tests
  auto-screenshot/     small SwiftUI app
scripts/    add-service.py
docs/       add-your-site.md, troubleshooting.md, screenshots
install.sh  doctor.sh  uninstall.sh  AGENTS.md  NOTICE.md
```

## Uninstall

```bash
./uninstall.sh            # app, login item, services config
./uninstall.sh --hooks    # also the Claude Code hooks (settings.json is backed up first)
./uninstall.sh --purge    # also Meeting Assistant data/.env and the Office Board database
```

## Limits (honest list)
- Meeting Assistant's real Gemini calls and real tab capture from Meet/Zoom were not exercised end-to-end by the author on every setup; automated tests run offline. Tab capture works in desktop Chrome/Edge only.
- The Office Board reads internal files of the Claude desktop app (session presets, titles, pins). If a future app version changes their format, chats still appear but titles and pins may be missing.
- The Claude Code hook client is installed from upstream at a pinned commit; if upstream changes its installer, `install.sh` may need an update.
- Windows and Linux are not supported.

## Credits and license
The Claude Code hook client and the original idea of a pixel office for Claude Code come from
[**Claude Office Visualizer** by Paul Robello](https://github.com/paulrobello/claude-office) (MIT). This repo does not bundle that code; it installs it from upstream. See [`NOTICE.md`](NOTICE.md).

GoriMouse is released under the MIT license, © 2026 Jonathan Albertus Widjaja. Indonesian version: [`README.id.md`](README.id.md).
