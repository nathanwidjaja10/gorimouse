# GoriMouse (menu bar widget)

A menu bar app (no Dock icon), built to `~/Applications/GoriMouse.app` by `build.sh`. Two parts:

1. **The Office Board window** on the desktop layer: the page http://127.0.0.1:8060/#focus (only the office area, which scales
   itself to the window size). The window size is capped to the visible screen area; its frame and zoom are remembered.
2. **A menu bar button** (a speedometer icon plus the highest usage figure). Click it for the control panel; right-click for the window options.

## Control panel

One card per entry in `services.json`, each with a speedometer, a Start button and a Stop button. The default config
(`services.default.json`, copied by `install.sh` into `~/Library/Application Support/GoriMouse/services.json`) has three:

| Service | What it runs | After it starts |
|---|---|---|
| Office Board | `office/server.py`, port 8060 | reloads the desktop window |
| Meeting Assistant | the FastAPI backend in `services/meeting-assistant/processor` (env from `../.env`), port 8000 | nothing opens; an Open button appears |
| AutoScreenshot | the macOS app in `services/auto-screenshot` (built on first start); it starts in Standby and captures after you press its Start button | no Open button (it has no URL); Stop quits the app |

Add your own with `python3 scripts/add-service.py ...` or by editing the file; see `docs/add-your-site.md`.

- **Speedometer** = the larger share of the laptop's resources the service uses: CPU (the CPU time of its whole process tree divided by the number of cores)
  or RAM (memory footprint divided by physical RAM). The needle is full at `gauge_max_percent` (50 by default); the small red tick is the threshold.
- **Red** above `threshold_percent` (20 by default): the card turns red, its **Stop** button turns red, and so does the menu bar icon.
- **Stop** = SIGTERM to the service's whole process tree, SIGKILL after 3 s for what is left. An optional `stop_command` runs first for a clean
  shutdown (40 s at most). With `ollama_unload`, loaded Ollama models are also dropped from memory (`keep_alive: 0`); Ollama itself is never
  killed because other things use it, but its resources are counted on that card (`measure_match`).
- A service started from the widget runs detached (its own session), so it keeps running if the widget quits. No service opens a browser tab on its own
  unless its entry says `open_after_start`. Status is detected from the port (or from `kill_match` for services without one), so a service started from a
  terminal is recognised too and can be stopped from here.
- The widget may start at login (a LaunchAgent, optional) but it **never starts a service by itself**.

## Icons

A colour pixel-art cat (`icon/source.webp`). `icon/make_icons.py` removes its white background and produces `cat.png`,
`menubar.png` (40 px = 20 pt @2x, with a thin light outline so it reads on a dark bar), `menubar-alarm.png`
(a red dot while a service is over the threshold, because colour icons cannot be tinted) and `AppIcon.icns` (the cat on a dark blue
square). To change the picture: replace `source.webp`, run `python3 icon/make_icons.py [preview.png]`, then `./build.sh`. Needs Pillow and numpy.

## Build and change

- Build: `bash widget/build.sh` (into `~/Applications`), or `bash widget/build.sh /some/dir` to build elsewhere. It needs the Xcode command line tools
  (`swiftc`); the app is ad-hoc signed.
- Config: `services.json` (name, command, ports, URLs, thresholds) is re-read every 2 seconds, no rebuild. `stop_command` is optional.
  `kill_match` and `measure_match` use `a&&b` patterns (all parts must occur in the command line; a part starting with `^` must match the start of it)
  so the wrong process is not killed. The path comes from `GORIMOUSE_CONFIG`, else `~/Library/Application Support/GoriMouse/services.json`.
- Swift code (`main.swift`, `Core.swift`, `Panel.swift`): run `./build.sh`, then reopen the app.
- Test without a window: `GoriMouse --selftest [start|stop <id>] [--render out.png]` prints the sampled state of every service
  (`--render` also draws the panel to a PNG). Plain `--selftest` only reads; `start` and `stop` really start and stop the service.
- Logs: `~/Library/Logs/GoriMouse/`. `widget.log` records when a service crosses the threshold and when one is started or stopped; each service has its own `<id>.log`.

## Identity

Bundle id `io.github.nathanwidjaja10.gorimouse`. The zoom level, the "always on top" choice and the window frame are stored in the app's preferences under that id.

## Turning off start at login

Move `~/Library/LaunchAgents/io.github.nathanwidjaja10.gorimouse.plist` somewhere else (or run `./uninstall.sh`). The menu bar button only exists
while the app is running (Spotlight: "GoriMouse").
