# Instructions for AI agents

This file is for coding agents (Claude Code, Codex, Cursor, ...). If the user says **"install this repo on my computer"**
(or similar), follow the playbook below. Everything is macOS-only. Ask the user in their own language; keep questions short.

## What this repo is
GoriMouse: a macOS menu bar widget with a control panel for local services, a pixel-art "Office Board" that shows what
your Claude Code chats are doing, a local Meeting Assistant (Gemini transcription) and AutoScreenshot. Read `README.md` for the
user-facing description. Do not modify files outside this folder except as listed in "Side effects".

## Install playbook
1. **Check the machine** (do not install anything yet): `uname -s` must be `Darwin`; `command -v swiftc python3 git`;
   optional: `uv` (hooks), `ffmpeg` (Meeting Assistant). If `swiftc` is missing, tell the user to run `xcode-select --install`
   (it opens a GUI installer; wait for them). If `uv`/`ffmpeg` are missing, offer `brew install uv ffmpeg`.
2. **Ask which parts they want** (one question, multi-select, defaults in bold):
   - **Widget + Office Board** (always)
   - **Claude Code hooks** (**yes**; this is what makes the Office Board show chats)
   - **Meeting Assistant** (yes if they record meetings; needs a free Gemini key)
   - **AutoScreenshot** (yes/no)
   - Start GoriMouse at login (**no**)
3. **Ask for explicit consent before the hooks step.** It edits `~/.claude/settings.json` (adds 11 hook entries) and writes
   `~/.claude/claude-office-config.env`. The installer backs up `settings.json` first. Do not pass `--with-hooks` without a clear yes.
4. **Run the installer** from the repo root with the matching flags, for example:
   `./install.sh --with-hooks` (add `--no-meeting`, `--no-screenshot`, `--login-item` as chosen). It is idempotent.
5. **Verify**: run `./doctor.sh`. Fix every FAIL. WARNs about Meeting Assistant's empty `GEMINI_API_KEY` or a not-yet-running
   Office Board are expected right after install.
6. **Tell the user what to do next** (do not do it for them unless asked):
   - Restart already-open Claude Code sessions so they load the hooks.
   - Click the gauge icon in the menu bar, press Start on "Office Board", open http://127.0.0.1:8060/.
   - For Meeting Assistant: get a free key at https://aistudio.google.com/apikey and put it in
     `services/meeting-assistant/.env` as `GEMINI_API_KEY=`. Never print or log the contents of any `.env` file.
7. If macOS asks for Screen Recording permission for AutoScreenshot, explain it is needed to take screenshots and
   that the user must grant it in System Settings > Privacy & Security.

## Side effects of the installer (so you can report them)
- Builds `~/Applications/GoriMouse.app` (ad-hoc signed).
- Creates `~/Library/Application Support/GoriMouse/services.json` (the services the widget controls).
- Meeting Assistant: `services/meeting-assistant/processor/.venv` and `services/meeting-assistant/.env` (random password and token, empty Gemini key, mode 600).
- With `--with-hooks`: clones https://github.com/paulrobello/claude-office (pinned commit) into `~/.local/share/gorimouse/vendor`,
  runs its hooks installer (uv tool `claude-office-hooks`, edits `~/.claude/settings.json`, writes `~/.claude/claude-office-config.env`),
  then points `CLAUDE_OFFICE_API_URL` at `http://localhost:8060/api/v1/events`.
- With `--login-item`: a LaunchAgent `io.github.nathanwidjaja10.gorimouse`.
- Nothing is started automatically; services start only when the user presses Start in the panel.

## Add the user's own website or dev server
When the user says "add my site/project to GoriMouse": ask for the folder, the command that starts it, and the port. Then run
`python3 scripts/add-service.py --id <slug> --name "<Name>" --command 'cd <folder> && exec <start command>' --port <port>`.
The widget re-reads the config within 2 seconds. Details and examples: `docs/add-your-site.md`.

## Uninstall
`./uninstall.sh` (app, login item, config), `--hooks` (also remove the Claude Code hooks), `--purge` (also delete data and `.env`).
Ask before using `--hooks` or `--purge`.

## Rules
- Never commit or print secrets (`.env`, `~/.claude/claude-office-config.env`).
- Do not run `sudo`. Nothing here needs it.
- Do not change the ports (8060 Office Board, 8000 Meeting Assistant) without also updating `services.json` and the hook URL.
- Credit: the hook client belongs to Paul Robello (MIT). Keep `NOTICE.md` and `third_party/` intact.
