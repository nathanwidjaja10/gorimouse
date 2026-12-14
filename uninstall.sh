#!/usr/bin/env bash
# Removes what install.sh created. Asks for nothing and deletes nothing you did not opt into:
#
#   ./uninstall.sh             remove the app, the login item and the services config
#   ./uninstall.sh --hooks     also remove the Claude Code hooks (backs up ~/.claude/settings.json first)
#   ./uninstall.sh --purge     also delete Meeting Assistant data and .env, the Office Board database and the cloned hook client
set -euo pipefail

SUPPORT_DIR="$HOME/Library/Application Support/GoriMouse"
APPS_DIR="${GORIMOUSE_APPS_DIR:-$HOME/Applications}"
VENDOR_DIR="$HOME/.local/share/gorimouse/vendor"
GM_HOME="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOKS=0; PURGE=0
for arg in "$@"; do
  case "$arg" in
    --hooks) HOOKS=1 ;;
    --purge) PURGE=1 ;;
    -h|--help) sed -n '2,7p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

echo "Stopping the widget"
pkill -f "GoriMouse.app/Contents/MacOS/GoriMouse" 2>/dev/null || true

PLIST="$HOME/Library/LaunchAgents/io.github.nathanwidjaja10.gorimouse.plist"
[ -f "$PLIST" ] && { launchctl unload "$PLIST" 2>/dev/null || true; rm -f "$PLIST"; echo "Removed login item"; }

rm -rf "$APPS_DIR/GoriMouse.app" && echo "Removed GoriMouse.app"
rm -rf "$SUPPORT_DIR" && echo "Removed $SUPPORT_DIR"

if [ "$HOOKS" = 1 ]; then
  if [ -f "$VENDOR_DIR/claude-office/hooks/uninstall.sh" ]; then
    [ -f "$HOME/.claude/settings.json" ] && cp "$HOME/.claude/settings.json" "$HOME/.claude/settings.json.gorimouse-bak-$(date +%Y%m%d-%H%M%S)"
    bash "$VENDOR_DIR/claude-office/hooks/uninstall.sh"
  else
    echo "Hook client not found in $VENDOR_DIR; remove the claude-office-hook entries from ~/.claude/settings.json by hand."
  fi
fi

if [ "$PURGE" = 1 ]; then
  rm -rf "$HOME/.local/share/gorimouse" && echo "Removed the Office Board database and the cloned hook client"
  rm -rf "$HOME/Library/Logs/GoriMouse"
  rm -rf "$GM_HOME/services/meeting-assistant/processor/data" "$GM_HOME/services/meeting-assistant/processor/.venv"
  rm -f "$GM_HOME/services/meeting-assistant/.env"
  echo "Removed Meeting Assistant data, virtualenv and .env"
fi
echo "Done. This repository folder itself was left alone; delete it when you no longer need it."
