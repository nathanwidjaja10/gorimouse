#!/bin/bash
# Office Board: status board and receiver of the Claude Code hook events, http://127.0.0.1:8060/
# Keep it running: the hooks (claude-office-hook) POST to it. Change the port with OFFICE_BOARD_PORT.
# Add --demo to serve made-up chats instead of real ones (handy for screenshots).
PY="$(command -v python3)" || { echo "python3 not found" >&2; exit 1; }
exec "$PY" "$(cd "$(dirname "$0")" && pwd)/server.py" "$@"
