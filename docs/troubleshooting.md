# Troubleshooting

Run `./doctor.sh` first: it checks the toolchain, the widget, the hooks and the services, and prints PASS / WARN / FAIL per item.
Logs: `~/Library/Logs/GoriMouse/` (`widget.log` for the widget, one `<service id>.log` per service).

## The Office Board stays empty (hooks not firing)

The board only shows what the Claude Code hooks post to it, so check the chain in order:

1. **Is the board running?** `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8060/` should print `200`. If not, press Start on the Office Board card.
2. **Are the hooks installed?** `command -v claude-office-hook` should print a path (add `~/.local/bin` to your `PATH` if not) and
   `grep -c claude-office-hook ~/.claude/settings.json` should be above 0. If not, run `./install.sh --with-hooks`.
3. **Do the hooks point at the board?** `grep CLAUDE_OFFICE_API_URL ~/.claude/claude-office-config.env` must be `http://localhost:8060/api/v1/events`
   (the upstream default is port 8000, which is Meeting Assistant here).
4. **Restart the Claude Code session.** Hooks are loaded when a session starts; chats that were already open do not report.
5. **Post a test event by hand:**
   ```bash
   KEY="$(sed -n 's/^CLAUDE_OFFICE_API_KEY=//p' ~/.claude/claude-office-config.env)"
   curl -s -X POST http://127.0.0.1:8060/api/v1/events -H 'Content-Type: application/json' -H "X-API-Key: $KEY" \
     -d '{"event_type":"user_prompt_submit","session_id":"manual-test","timestamp":"2030-01-01T00:00:00Z","data":{"project_name":"manual-test"}}'
   ```
   `{"ok": true}` means the board stored it (a chat called "manual-test" appears on the board). Anything else, see the next sections.
6. A hook that cannot reach the board fails silently on purpose, so a stopped board never interrupts a chat. Events sent while it was stopped are lost.

Chats with no event for 2 hours are hidden (6 hours when they wait for you); see `stale_minutes` in `office/roles.json`.

## Hook key mismatch (the board answers 403)

When a key is configured, the board only accepts events whose `X-API-Key` header equals `CLAUDE_OFFICE_API_KEY` from
`~/.claude/claude-office-config.env`. A wrong key (or a request whose `Host` is not `127.0.0.1:<port>` / `localhost:<port>`) gets
`403 forbidden`; some tools report that as an auth error (401/403).

- The board re-reads the key file on every request, so after fixing the file no restart is needed.
- Make sure the hooks and the board use the same file: both default to `~/.claude/claude-office-config.env`.
- An empty or missing key means the receiver is open (it still only listens on 127.0.0.1).
- If you changed the port, the URL in the config must use the same port.

## Port 8060 (or 8000) is already in use

```bash
lsof -nP -iTCP:8060 -sTCP:LISTEN
```

shows who holds it. Stop that program, or move the board: start it with `OFFICE_BOARD_PORT=8070` and update, in this order,
the `ports`, `command` and `open_url` of the `office` entry in `services.json`, `CLAUDE_OFFICE_API_URL` in the hooks config, and
`pageURL` / `widgetURL` in `widget/main.swift` followed by `bash widget/build.sh` (the desktop window URL is compiled in).
A card that stays "Starting…" and then shows "Not up after 90 s" usually means the port was taken or the command failed: read `~/Library/Logs/GoriMouse/<id>.log`.

## AutoScreenshot takes blank or no screenshots (Screen Recording permission)

macOS only lets an app capture the screen after you allow it:

1. System Settings > Privacy & Security > **Screen & System Audio Recording**.
2. Switch on **AutoScreenshot** (add it with the + button if it is missing: `services/auto-screenshot/AutoScreenshot.app`).
3. Quit and reopen AutoScreenshot. After rebuilding the app (`./build.sh`) macOS may ask again because the binary changed.

The app starts in Standby: press **Start Auto Screenshot** in its window. Files go to `~/Pictures/Screenshots` unless you chose another folder.

## The GoriMouse icon is not in the menu bar

- GoriMouse has no Dock icon. Open it with `open -a GoriMouse` (or Spotlight) and look at the right side of the menu bar.
- On a crowded menu bar, or on a Mac with a notch, macOS hides the items that do not fit. Quit a few other menu bar apps or hold Cmd and drag icons closer to the clock.
- Check it is running: `pgrep -fl GoriMouse`. If not, run it from a terminal to see why: `~/Applications/GoriMouse.app/Contents/MacOS/GoriMouse`.
- Rebuild if it was never built or Swift changed: `bash widget/build.sh`.
- Panel empty? `services.json` is probably not valid JSON, or it still contains the `__GORIMOUSE_HOME__` placeholder (`./doctor.sh` tells you).
  Re-run `./install.sh` after deleting the file, or fix it by hand.

## The board lost chat titles, pins or the "open chat" button (Claude desktop file format changes)

The board reads a few files of the Claude desktop app, read-only, to find chat titles, pinned chats and the `local_...` id
that the "open chat" button needs:

- `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json`
- `~/Library/Application Support/Claude/ccd-session-presets.json`
- `~/Library/Application Support/Claude/claude_desktop_config.json` (`preferences.epitaxyPrefs["starred-local-code-sessions"]`)

These are the desktop app's internal files and can change in any release. When a field disappears, the board degrades
quietly instead of failing: titles fall back to the transcript title and then to the project name, chats count as plain
programmers, the "pinned" row stays empty, and "Copy prompt & open chat" only copies. The chat states themselves come from
the hooks and are not affected. To adapt, look at `desktop_sessions()` and `pinned_ids()` in `office/server.py`; they are
small and meant to be edited. Chats started from the CLI have no desktop file at all, which is normal.

## A service card says "Not up after 90 s" or the command fails

- Read `~/Library/Logs/GoriMouse/<id>.log`: it holds the output of the `command`.
- `command not found` for node, npm, python: commands run through `zsh -lc`, which reads `~/.zprofile` but **not** `~/.zshrc`. Use absolute paths or `source` your setup inside the command.
- Meeting Assistant needs its virtualenv and `.env`: run `./install.sh` once.
- The service listens on a different port than `ports` says: fix `ports` in `services.json`.
