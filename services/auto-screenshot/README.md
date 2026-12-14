# Auto Screenshot for macOS

A small, fast, native macOS app that takes screenshots automatically at an interval you choose.

![App Icon](Resources/AppIcon.icns)

---

## Features

- **Flexible interval**:
  - Preset buttons: `10s`, `30s`, `1m (60s)`, `2m (120s)`, `5m (300s)`, `10m (600s)`.
  - Custom value: any number of seconds (5 to 7200) via the stepper or the input field.
- **Choose where screenshots go**:
  - **"Choose Folder..."** picks any folder on your Mac (default: `~/Pictures/Screenshots`).
  - **"Show in Finder"** opens the screenshot folder.
  - The folder and the interval are remembered (stored in `UserDefaults`).
- **Live countdown and stats**:
  - A live countdown to the next screenshot with a progress bar.
  - The number of screenshots taken in the current session.
- **Session history**:
  - The latest screenshots with time, file name and file size.
  - A magnifier button reveals the file in Finder.
- **Optional sound**:
  - A camera-sound toggle (off by default).
- **100% native and light**:
  - Plain Swift and SwiftUI: the app is under 1 MB and uses very little RAM.

The app starts in **Standby**: nothing is captured until you press **Start Auto Screenshot** in its window.

---

## Running it

### Option 1: from GoriMouse
Press **Start** on the AutoScreenshot card in the GoriMouse panel. The app is built on first start if it does not exist yet.

### Option 2: from Finder
1. Open this folder (`services/auto-screenshot`) in Finder.
2. Double-click **`AutoScreenshot.app`** (build it first, see below).
3. Optional: drag it into `/Applications` or the Dock.

### Option 3: from a terminal
```bash
open AutoScreenshot.app
```
(run from this folder)

---

## Building (needed once, and after changing the code)

```bash
./build.sh
```

This compiles `Sources/AutoScreenshotApp.swift` with `swiftc` and writes `AutoScreenshot.app` next to the script. It needs the Xcode command line tools (`xcode-select --install`). The `.app` is git-ignored.

---

## macOS permission

On the first capture macOS may ask for permission:
1. Open **System Settings** > **Privacy & Security** > **Screen & System Audio Recording**.
2. Turn the permission on for AutoScreenshot (quit and reopen the app afterwards).
