#!/usr/bin/env bash
# GoriMouse installer (macOS). Safe to re-run.
#
#   ./install.sh                  build the widget, create the config, set up Meeting Assistant, open the app
#   ./install.sh --with-hooks     also install the Claude Code hooks (edits ~/.claude/settings.json; see below)
#   ./install.sh --help
#
# Nothing here touches ~/.claude unless you pass --with-hooks, and the hooks step makes a timestamped
# backup of ~/.claude/settings.json first. Everything honours $HOME, so you can try it in a scratch HOME.
set -euo pipefail

GM_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUPPORT_DIR="$HOME/Library/Application Support/GoriMouse"
CONFIG="$SUPPORT_DIR/services.json"
APPS_DIR="${GORIMOUSE_APPS_DIR:-$HOME/Applications}"
VENDOR_DIR="$HOME/.local/share/gorimouse/vendor"
# The Claude Code hook client comes from the MIT-licensed project below. It is cloned at install time (not copied
# into this repo) and pinned to the commit whose hooks package is version 0.25.1.
UPSTREAM_URL="https://github.com/paulrobello/claude-office"
UPSTREAM_SHA="6981c080bd80ae1bd8da502205b10380997caaca"
OFFICE_API_URL="http://localhost:8060/api/v1/events"

WITH_HOOKS=0; WITH_MEETING=1; WITH_SCREENSHOT=1; LOGIN_ITEM=0; OPEN_APP=1; BUILD_WIDGET=1

usage() { sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; cat <<'EOF'

Options:
  --with-hooks       install the Claude Code hooks (needs git and uv; edits ~/.claude/settings.json)
  --no-meeting       skip the Meeting Assistant virtualenv and .env
  --no-screenshot   skip AutoScreenshot (nothing is built now anyway; it builds on first start)
  --login-item       start GoriMouse at login (a LaunchAgent; services are still never started automatically)
  --no-open          do not open the app at the end
  --no-build         do not build the widget (for testing the other steps)
EOF
}

for arg in "$@"; do
  case "$arg" in
    --with-hooks) WITH_HOOKS=1 ;;
    --no-meeting) WITH_MEETING=0 ;;
    --no-screenshot) WITH_SCREENSHOT=0 ;;
    --login-item) LOGIN_ITEM=1 ;;
    --no-open) OPEN_APP=0 ;;
    --no-build) BUILD_WIDGET=0 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

# 1. Prerequisites ---------------------------------------------------------------------------------------------
say "Checking prerequisites"
[ "$(uname -s)" = "Darwin" ] || die "GoriMouse is a macOS menu bar app; this is $(uname -s)."
command -v swiftc >/dev/null || die "swiftc not found. Run: xcode-select --install"
command -v python3 >/dev/null || die "python3 not found. Run: brew install python"
python3 - <<'PY' || die "python3 3.9 or newer is required."
import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)
PY
if [ "$WITH_HOOKS" = 1 ]; then
  command -v git >/dev/null || die "git not found (needed to fetch the hook client)."
  command -v uv >/dev/null || die "uv not found (needed to install the hook client). Run: brew install uv"
fi
if [ "$WITH_MEETING" = 1 ] && ! command -v ffmpeg >/dev/null; then
  warn "ffmpeg not found; Meeting Assistant needs it (brew install ffmpeg)."
fi

# 2. Widget ----------------------------------------------------------------------------------------------------
if [ "$BUILD_WIDGET" = 1 ]; then
  say "Building GoriMouse.app into $APPS_DIR"
  mkdir -p "$APPS_DIR"
  bash "$GM_HOME/widget/build.sh" "$APPS_DIR"
fi

# 3. Config ----------------------------------------------------------------------------------------------------
say "Creating the services config"
mkdir -p "$SUPPORT_DIR"
if [ -f "$CONFIG" ]; then
  echo "Keeping your existing $CONFIG"
else
  python3 - "$GM_HOME/widget/services.default.json" "$CONFIG" "$GM_HOME" "$WITH_MEETING" "$WITH_SCREENSHOT" <<'PY'
import json, sys
src, dst, home, meeting, shot = sys.argv[1:6]
text = open(src).read().replace('__GORIMOUSE_HOME__', home)
cfg = json.loads(text)
drop = set()
if meeting != '1': drop.add('meeting')
if shot != '1': drop.add('screenshot')
cfg['services'] = [s for s in cfg['services'] if s['id'] not in drop]
json.dump(cfg, open(dst, 'w'), indent=2)
open(dst, 'a').write('\n')
PY
  echo "Wrote $CONFIG"
fi

# 4. Meeting Assistant -----------------------------------------------------------------------------------------
if [ "$WITH_MEETING" = 1 ]; then
  say "Setting up Meeting Assistant"
  python3 - <<'PY' || die "Meeting Assistant needs Python 3.12 or newer (brew install python), or re-run with --no-meeting."
import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)
PY
  MA="$GM_HOME/services/meeting-assistant"
  if [ ! -x "$MA/processor/.venv/bin/uvicorn" ]; then
    python3 -m venv "$MA/processor/.venv"
    "$MA/processor/.venv/bin/pip" install --quiet --upgrade pip
    "$MA/processor/.venv/bin/pip" install --quiet -r "$MA/processor/requirements.txt"
  fi
  if [ ! -f "$MA/.env" ]; then
    python3 - "$MA/.env.example" "$MA/.env" <<'PY'
import re, secrets, sys
src, dst = sys.argv[1:3]
text = open(src).read()
def fill(key, value):
    global text
    text = re.sub(r'(?m)^%s=.*$' % key, '%s=%s' % (key, value), text, count=1)
fill('APP_PASSWORD', secrets.token_urlsafe(12))
fill('API_TOKEN', secrets.token_hex(24))
open(dst, 'w').write(text)
PY
    chmod 600 "$MA/.env"
    echo "Created $MA/.env with a random APP_PASSWORD and API_TOKEN. GEMINI_API_KEY is empty."
  else
    echo "Keeping your existing $MA/.env"
  fi
fi

# 5. Claude Code hooks (opt-in) --------------------------------------------------------------------------------
if [ "$WITH_HOOKS" = 1 ]; then
  say "Installing the Claude Code hooks (claude-office-hook by Paul Robello, MIT)"
  mkdir -p "$VENDOR_DIR"
  if [ ! -d "$VENDOR_DIR/claude-office/.git" ]; then
    git clone --quiet "$UPSTREAM_URL" "$VENDOR_DIR/claude-office"
  fi
  git -C "$VENDOR_DIR/claude-office" fetch --quiet origin "$UPSTREAM_SHA" 2>/dev/null || true
  git -C "$VENDOR_DIR/claude-office" checkout --quiet "$UPSTREAM_SHA"
  # Upstream pins .python-version to 3.13; with a pyenv shim for uv that makes `uv` fail ("version 3.13 is not
  # installed"). The hooks installer passes its own `-p` to uv, so the pin is not needed here.
  rm -f "$VENDOR_DIR/claude-office/.python-version" "$VENDOR_DIR/claude-office/hooks/.python-version"
  mkdir -p "$HOME/.claude"
  if [ -f "$HOME/.claude/settings.json" ]; then
    BAK="$HOME/.claude/settings.json.gorimouse-bak-$(date +%Y%m%d-%H%M%S)"
    cp "$HOME/.claude/settings.json" "$BAK"
    echo "Backed up settings.json to $BAK"
  fi
  bash "$VENDOR_DIR/claude-office/hooks/install.sh"
  # Point the hooks at the Office Board instead of the upstream backend (port 8000 is Meeting Assistant here).
  ENVF="$HOME/.claude/claude-office-config.env"
  python3 - "$ENVF" "$OFFICE_API_URL" <<'PY'
import re, sys
path, url = sys.argv[1:3]
text = open(path).read() if __import__('os').path.exists(path) else ''
line = 'CLAUDE_OFFICE_API_URL=%s' % url
if re.search(r'(?m)^CLAUDE_OFFICE_API_URL=', text):
    text = re.sub(r'(?m)^CLAUDE_OFFICE_API_URL=.*$', line, text)
else:
    text = text.rstrip('\n') + '\n# Events go to the GoriMouse Office Board.\n' + line + '\n'
open(path, 'w').write(text)
PY
  chmod 600 "$ENVF"
  echo "Hooks installed. Restart running Claude Code sessions so they pick them up."
else
  echo
  echo "Claude Code hooks were NOT installed (they edit ~/.claude/settings.json). The Office Board only shows"
  echo "chats once they are. To install them: ./install.sh --with-hooks"
fi

# 6. Login item (opt-in) ---------------------------------------------------------------------------------------
if [ "$LOGIN_ITEM" = 1 ]; then
  say "Adding a login item"
  PLIST="$HOME/Library/LaunchAgents/io.github.nathanwidjaja10.gorimouse.plist"
  mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>io.github.nathanwidjaja10.gorimouse</string>
  <key>ProgramArguments</key><array><string>/usr/bin/open</string><string>-a</string><string>$APPS_DIR/GoriMouse.app</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
PLISTEOF
  echo "Wrote $PLIST (remove it, or run ./uninstall.sh, to undo)."
fi

# 7. Done ------------------------------------------------------------------------------------------------------
if [ "$OPEN_APP" = 1 ] && [ "$BUILD_WIDGET" = 1 ]; then
  open "$APPS_DIR/GoriMouse.app" || warn "Could not open the app; open it from Spotlight (GoriMouse)."
fi

cat <<EOF

Done.
  App:      $APPS_DIR/GoriMouse.app  (menu bar icon: a gauge; click it for the control panel)
  Config:   $CONFIG  (re-read every 2 seconds, no restart needed)
  Next:     click the menu bar icon, press Start on "Office Board", then open http://127.0.0.1:8060/
            Add your own website: see docs/add-your-site.md
            Check everything:     ./doctor.sh
EOF
if [ "$WITH_MEETING" = 1 ]; then
  echo "  Meeting Assistant needs a free Gemini key: put it in $GM_HOME/services/meeting-assistant/.env (GEMINI_API_KEY)."
fi
