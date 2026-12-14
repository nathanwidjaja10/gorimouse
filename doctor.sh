#!/usr/bin/env bash
# GoriMouse health check. Prints PASS / WARN / FAIL per item and exits 1 if anything failed. Read-only.
set -uo pipefail

GM_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="${GORIMOUSE_CONFIG:-$HOME/Library/Application Support/GoriMouse/services.json}"
APPS_DIR="${GORIMOUSE_APPS_DIR:-$HOME/Applications}"
ENVF="$HOME/.claude/claude-office-config.env"
FAILS=0

pass() { printf '  \033[32mPASS\033[0m  %s\n' "$*"; }
warn() { printf '  \033[33mWARN\033[0m  %s\n' "$*"; }
fail() { printf '  \033[31mFAIL\033[0m  %s\n' "$*"; FAILS=$((FAILS + 1)); }

echo "Toolchain"
[ "$(uname -s)" = Darwin ] && pass "macOS" || fail "not macOS"
command -v swiftc >/dev/null && pass "swiftc" || fail "swiftc missing (xcode-select --install)"
command -v python3 >/dev/null && pass "python3 $(python3 -V 2>&1 | cut -d' ' -f2)" || fail "python3 missing"
command -v ffmpeg >/dev/null && pass "ffmpeg (Meeting Assistant)" || warn "ffmpeg missing (only needed by Meeting Assistant)"

echo "Widget"
[ -d "$APPS_DIR/GoriMouse.app" ] && pass "GoriMouse.app in $APPS_DIR" || fail "GoriMouse.app not found in $APPS_DIR (run ./install.sh)"
if [ -f "$CONFIG" ]; then
  if python3 -c "import json,sys; c=json.load(open(sys.argv[1])); assert isinstance(c['services'], list)" "$CONFIG" 2>/dev/null; then
    pass "services.json is valid ($(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))['services']))" "$CONFIG") services)"
  else
    fail "services.json is not valid JSON or has no services list: $CONFIG"
  fi
  grep -q '__GORIMOUSE_HOME__' "$CONFIG" && fail "services.json still contains the __GORIMOUSE_HOME__ placeholder; re-run ./install.sh after deleting it"
else
  fail "no services.json at $CONFIG (run ./install.sh)"
fi
pgrep -fq "GoriMouse.app/Contents/MacOS/GoriMouse" && pass "widget is running" || warn "widget is not running (open -a GoriMouse)"

echo "Claude Code hooks"
if [ -x "$HOME/.local/bin/claude-office-hook" ]; then
  pass "claude-office-hook installed in ~/.local/bin"
  case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) warn "~/.local/bin is not on PATH, so Claude Code may not find claude-office-hook" ;; esac
else
  warn "claude-office-hook not installed (./install.sh --with-hooks)"
fi
if [ -f "$HOME/.claude/settings.json" ] && grep -q 'claude-office-hook' "$HOME/.claude/settings.json"; then
  pass "hooks present in ~/.claude/settings.json"
else
  warn "no claude-office-hook entries in ~/.claude/settings.json (the board stays empty)"
fi
if [ -f "$ENVF" ]; then
  grep -q '^CLAUDE_OFFICE_API_URL=http://localhost:8060/' "$ENVF" && pass "hooks point at the Office Board (:8060)" \
    || warn "CLAUDE_OFFICE_API_URL in $ENVF does not point at http://localhost:8060/api/v1/events"
  grep -q '^CLAUDE_OFFICE_API_KEY=' "$ENVF" && pass "hook API key set (value not shown)" || warn "no CLAUDE_OFFICE_API_KEY in $ENVF"
else
  warn "no $ENVF"
fi

echo "Services"
if command -v curl >/dev/null; then
  code="$(curl -s -o /dev/null -m 3 -w '%{http_code}' http://127.0.0.1:8060/ || true)"
  [ "$code" = 200 ] && pass "Office Board answers on :8060" || warn "Office Board not running on :8060 (start it from the widget panel)"
fi
MA="$GM_HOME/services/meeting-assistant"
[ -x "$MA/processor/.venv/bin/uvicorn" ] && pass "Meeting Assistant virtualenv" || warn "Meeting Assistant virtualenv missing (./install.sh)"
if [ -f "$MA/.env" ]; then
  pass "Meeting Assistant .env exists (values not shown)"
  grep -Eq '^GEMINI_API_KEY=.+' "$MA/.env" || warn "GEMINI_API_KEY is empty: transcription needs a free key (or DRY_RUN=1 for a demo)"
else
  warn "Meeting Assistant .env missing"
fi

echo
if [ "$FAILS" -gt 0 ]; then echo "$FAILS check(s) failed."; exit 1; fi
echo "No failures."
