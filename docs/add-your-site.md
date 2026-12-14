# Add your own site or dev server to GoriMouse

Every card in the GoriMouse panel is one entry in a small JSON file. Add an entry and you get a Start button, a
speedometer of the CPU and RAM your project uses, a Stop button and (optionally) an Open button.

- Config file: `~/Library/Application Support/GoriMouse/services.json` (override with the `GORIMOUSE_CONFIG` environment variable).
- The widget re-reads it every 2 seconds, so edits show up without restarting anything or rebuilding the app.
- If the file is not valid JSON the panel goes empty until you fix it (`python3 -m json.tool < services.json` finds the typo).
- Service logs (the output of your command) are in `~/Library/Logs/GoriMouse/<id>.log`.

## The quick way: `scripts/add-service.py`

```bash
python3 scripts/add-service.py --id mysite --name "My site" \
  --command 'cd ~/proj/my-site && exec npm run dev' \
  --port 5173 --open-url http://localhost:5173
```

It validates the id and ports, saves the old file as `services.json.bak`, and prints the entry it wrote. Run it again with the
same `--id` to update an entry (only the options you pass change). Add `--dry-run` to preview. `--help` lists every option:
`--detail`, `--stop-command`, `--kill-match`, `--measure-match`, `--open-after-start`, `--ollama-unload`, `--config`.

## The fields

Top level:

| Field | Meaning |
|---|---|
| `threshold_percent` | A card (and the menu bar icon) turns red above this share of the laptop. Default 20. |
| `gauge_max_percent` | The speedometer needle is full at this share. Default 50. |
| `services` | The list of cards, in the order shown. |

One service:

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Short unique name (`mysite`). Names the log file. The id `office` is special: the desktop Office Board window reloads when that service comes up. |
| `name` | yes | Title on the card. |
| `detail` | no | One-line description under the title. |
| `ports` | see below | TCP ports the service listens on. A listener on any of them means "running", and **Stop ends the whole process tree of whatever listens there**. |
| `command` | yes | Shell command that starts the service. It runs through `/bin/zsh -lc` in its own session (so it keeps running if GoriMouse quits), output goes to the log. End it with `exec` so the real program replaces the shell. The card waits up to 90 s for the port to open. |
| `open_url` | no | The Open button opens this URL. Leave it out and the button is hidden. |
| `open_after_start` | no | `true`: the Start button reads "Start & open" and opens `open_url` once the service is up. Default `false`. |
| `kill_match` | see below | Command-line patterns of the processes that are this service. They count as "running" and are stopped by Stop. |
| `measure_match` | no | Extra processes counted in the gauge but **not** stopped (for example `["ollama"]`). |
| `stop_command` | no | A clean-shutdown command run (zsh -lc, 40 s at most) before the generic kill, for example `docker compose down`. |
| `ollama_unload` | no | `true`: Stop also unloads every Ollama model from memory (Ollama itself keeps running). |

A service needs **at least one of `ports` or `kill_match`**, otherwise the card cannot tell whether it is running. With
`ports` the card is "running" while the port is open. Without ports (a desktop app, a worker) it is "running" while a process
matching `kill_match` exists.

### Matching rules (`kill_match`, `measure_match`)

- Matching is case-insensitive against the full command line (see it with `ps -axo pid,command`).
- A plain pattern matches if it appears anywhere in the command line: `"server.mjs"`.
- `a&&b` needs **both** parts to appear: `"My App&&main.py"` matches `python /x/My App/main.py` but not a process that only mentions one of them.
- A part starting with `^` must match the **start** of the command line: `"^/path/to/App.app/Contents/MacOS/App"`. Use it so
  that an editor or compiler that merely has your path in its arguments is not mistaken for the app.
- A process whose command line contains `GoriMouse` is never matched, so the widget can not stop itself.
- Stop sends SIGTERM to the matching processes and everything they started, waits 3 s, then SIGKILLs what is left.

## Example 1: a Vite or Next.js dev server

```json
{
  "id": "my-app",
  "name": "My app (Vite)",
  "detail": "Dev server, port 5173",
  "ports": [5173],
  "command": "cd ~/projects/my-app && exec npm run dev",
  "open_url": "http://localhost:5173",
  "open_after_start": true
}
```

Next.js is the same with port `3000`. If the log says `npm: command not found` or `node: command not found`, your Node
install is set up in `~/.zshrc` (nvm, for example), which a non-interactive shell does not read. Put the setup in the command:
`"command": "source ~/.nvm/nvm.sh && cd ~/projects/my-app && exec npm run dev"`.

## Example 2: a Python `http.server`

```json
{
  "id": "docs-preview",
  "name": "Docs preview",
  "detail": "Static files from ~/projects/docs/build, port 8090",
  "ports": [8090],
  "command": "cd ~/projects/docs/build && exec python3 -m http.server 8090 --bind 127.0.0.1",
  "open_url": "http://127.0.0.1:8090/"
}
```

## Example 3: a Docker Compose app (with `stop_command`)

```json
{
  "id": "shop",
  "name": "Shop (Docker Compose)",
  "detail": "web + db containers, http://localhost:8080",
  "command": "cd ~/projects/shop && exec docker compose up",
  "kill_match": ["^docker compose up"],
  "stop_command": "cd ~/projects/shop && docker compose down",
  "open_url": "http://localhost:8080"
}
```

Two details matter here:

- **Do not list the container's port in `ports`.** The process that owns a published Docker port is Docker Desktop's own
  backend, and Stop would try to kill it. Detect the service by its foreground `docker compose up` command instead
  (`kill_match`), and let `stop_command` shut the containers down properly.
- Check what `ps` shows for your command: run `ps -axo command | grep "compose up"` while it is up and adjust the `^` pattern if
  the line starts differently (for example with a full path such as `/usr/local/bin/docker compose up`).

## Ready-to-paste prompt for an AI agent

Copy this into Claude Code (or any coding agent) opened in the GoriMouse folder, and fill in the path:

```text
Add my project at <path> to GoriMouse.

Read docs/add-your-site.md and AGENTS.md first. Then:
1. Look at the project (package.json, Makefile, docker-compose.yml, README) and work out the command that starts its dev
   server and the TCP port it listens on. If either is unclear, ask me.
2. Run: python3 scripts/add-service.py --id <short-slug> --name "<Readable name>" --command 'cd <path> && exec <start command>' --port <port> --open-url http://localhost:<port>
   (for a Docker Compose app follow Example 3: no --port, use --kill-match and --stop-command instead).
3. Show me the entry the script printed. Do not start the service yourself: I will press Start in the GoriMouse panel.
4. If a command needs tools from my shell setup (nvm, pyenv), mention it and use the absolute path or source the setup in the command.
Do not edit any other file and do not touch ~/.claude.
```
