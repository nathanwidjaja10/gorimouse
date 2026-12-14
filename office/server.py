#!/usr/bin/env python3
"""Office Board: a pixel-art status board for Claude Code chats, and the receiver of their hook events.

It only listens on 127.0.0.1 and never talks to the network. It re-implements the small /api/v1/events
receiver contract of claude-office (https://github.com/paulrobello/claude-office, MIT), so the same hooks work:
  1. The Claude Code hooks (claude-office-hook) POST events to /api/v1/events; they are stored in a local
     SQLite file (OFFICE_DB, default ~/.local/share/gorimouse/office.db) and purged after KEEP_DAYS days.
  2. The Claude desktop app's files are only read, to learn which preset a chat was started from, the chat
     title and which chats are pinned. Nothing there is ever written.
  3. `--demo` (or OFFICE_BOARD_DEMO=1) serves made-up chats instead: no database, no desktop files, so a
     screenshot of the board contains no real data.
Stdlib only: no install step, no node_modules.
"""

import glob
import hmac
import json
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
DB_PATH = os.environ.get('OFFICE_DB') or str(HOME / '.local/share/gorimouse/office.db')
APP_SUPPORT = HOME / 'Library/Application Support/Claude'
PORT = int(os.environ.get('OFFICE_BOARD_PORT', '8060'))
# The hooks' shared secret lives next to their config; OFFICE_BOARD_HOOK_ENV points elsewhere (used by tests).
HOOK_ENV = Path(os.environ.get('OFFICE_BOARD_HOOK_ENV') or HOME / '.claude/claude-office-config.env')
DEMO = '--demo' in sys.argv[1:] or os.environ.get('OFFICE_BOARD_DEMO', '').lower() in ('1', 'true', 'yes')

# Events older than this are purged, so the file stays small. Longer than the 6 h stale window on purpose.
KEEP_DAYS = 2
MAX_BODY = 1_000_000
ALLOWED_HOSTS = {'127.0.0.1:%d' % PORT, 'localhost:%d' % PORT}
SCHEMA = '''
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, project_name TEXT, project_root TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, timestamp TEXT NOT NULL,
  event_type TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_session ON events(session_id, id);
CREATE INDEX IF NOT EXISTS events_time ON events(timestamp);
'''

_wlock = threading.Lock()
_wcon = None


def writer():
    """The single write connection (created on first use, WAL so the board can read while hooks write)."""
    global _wcon
    if _wcon is None:
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=5)
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('PRAGMA synchronous=NORMAL')
        con.executescript(SCHEMA)
        _wcon = con
    return _wcon


def norm_ts(raw):
    """Normalise a hook timestamp (ISO, with 'T' and an offset) to naive UTC 'YYYY-MM-DD HH:MM:SS.ffffff'."""
    try:
        dt = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        if dt.tzinfo:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime('%Y-%m-%d %H:%M:%S.%f')
    except ValueError:
        return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')


def ingest(payload):
    """Validate and store one hook event. Returns True when stored."""
    if not isinstance(payload, dict):
        return False
    etype, sid, data = payload.get('event_type'), payload.get('session_id'), payload.get('data')
    if not (isinstance(etype, str) and re.fullmatch(r'[a-z_]{1,64}', etype)):
        return False
    if not (isinstance(sid, str) and 0 < len(sid) <= 128 and isinstance(data, dict)):
        return False
    ts = norm_ts(payload.get('timestamp'))
    with _wlock:
        con = writer()
        con.execute('INSERT INTO events(session_id, timestamp, event_type, data) VALUES (?,?,?,?)',
                    (sid, ts, etype, json.dumps(data)))
        con.execute('INSERT INTO sessions(id, project_name, project_root, updated_at) VALUES (?,?,?,?) '
                    'ON CONFLICT(id) DO UPDATE SET project_name=COALESCE(excluded.project_name, project_name), '
                    'project_root=COALESCE(excluded.project_root, project_root), updated_at=excluded.updated_at',
                    (sid, str(data.get('project_name') or '')[:200] or None,
                     str(data.get('project_dir') or '')[:400] or None, ts))
        con.commit()
    return True


def purge():
    """Delete events older than KEEP_DAYS and sessions left without events."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime('%Y-%m-%d %H:%M:%S')
    with _wlock:
        con = writer()
        con.execute('DELETE FROM events WHERE timestamp < ?', (cutoff,))
        con.execute('DELETE FROM sessions WHERE id NOT IN (SELECT DISTINCT session_id FROM events)')
        con.commit()


def purge_loop():
    while True:
        try:
            purge()
        except sqlite3.Error as exc:
            print('[office-board] purge failed: %s' % exc, flush=True)
        time.sleep(3600)


_key = {'mtime': None, 'value': ''}


def hook_api_key():
    """The key the hooks send in X-API-Key (from the hooks' claude-office-config.env); empty means open."""
    try:
        mtime = HOOK_ENV.stat().st_mtime
        if _key['mtime'] != mtime:
            value = ''
            for line in HOOK_ENV.read_text().splitlines():
                if line.startswith('CLAUDE_OFFICE_API_KEY='):
                    value = line.split('=', 1)[1].strip().strip('"\'')
            _key.update(mtime=mtime, value=value)
    except OSError:
        _key.update(mtime=None, value='')
    return _key['value']

WORKING_TYPES = {'pre_tool_use', 'post_tool_use', 'subagent_start', 'subagent_info', 'subagent_stop',
                 'context_compaction', 'background_task_notification'}

# Tools that stop and wait for you to pick an answer or approve a plan.
QUESTION_TOOLS = {'AskUserQuestion', 'ExitPlanMode'}

# A subagent that never reports a stop is dropped from the board after this long.
SUBAGENT_MAX_SEC = 60 * 60


def load_roles():
    """Re-read roles.json on every request so edits apply without a restart."""
    try:
        return json.loads((HERE / 'roles.json').read_text())
    except (OSError, ValueError):
        return {'default': 'programmer', 'presets': {}}


_desktop = {'at': 0.0, 'files': {}, 'by_cli': {}, 'by_local': {}, 'presets': {}}
_desktop_lock = threading.Lock()


def desktop_sessions():
    """Return (by_cli, presets, by_local).

    by_cli maps cliSessionId -> {env, title, local_id}; by_local maps the app's own session id
    ('local_...', what claude://code/continue?session= wants) -> {cli, title, last, archived}.
    Re-scans at most every 10 s and re-parses only changed files.
    """
    with _desktop_lock:
        now = time.time()
        if now - _desktop['at'] < 10:
            return _desktop['by_cli'], _desktop['presets'], _desktop['by_local']
        _desktop['at'] = now
        try:
            data = json.loads((APP_SUPPORT / 'ccd-session-presets.json').read_text())
            _desktop['presets'] = {p['id']: p['name'] for acc in data.get('byAccount', {}).values()
                                   for p in acc.get('presets', [])}
        except (OSError, ValueError, KeyError):
            pass  # keep the previous mapping: the app may be rewriting the file right now
        pattern = str(APP_SUPPORT / 'claude-code-sessions/*/*/local_*.json')
        for path in glob.glob(pattern):
            try:
                mtime = os.path.getmtime(path)
                if _desktop['files'].get(path, (0, None))[0] == mtime:
                    continue
                d = json.loads(Path(path).read_text())
                _desktop['files'][path] = (mtime, d.get('cliSessionId'))
                local_id = d.get('sessionId') or ''
                if d.get('cliSessionId'):
                    _desktop['by_cli'][d['cliSessionId']] = {
                        'env': d.get('startedFromEnvironmentId'),
                        'title': d.get('title') or '',
                        'local_id': local_id,
                    }
                if local_id:
                    _desktop['by_local'][local_id] = {
                        'cli': d.get('cliSessionId') or '',
                        'title': d.get('title') or '',
                        'last': (d.get('lastActivityAt') or 0) / 1000.0,
                        'archived': bool(d.get('isArchived')),
                    }
            except (OSError, ValueError):
                continue  # a half-written or deleted file: skipped until the next scan
        return _desktop['by_cli'], _desktop['presets'], _desktop['by_local']


def pinned_ids():
    """Ids of the chats pinned in the desktop app's sidebar, in sidebar order.

    The app keeps them in claude_desktop_config.json under preferences.epitaxyPrefs
    ('starred-local-code-sessions'); the key name is the app's, not ours, so a missing or renamed
    key simply means "nothing pinned".
    """
    try:
        data = json.loads((APP_SUPPORT / 'claude_desktop_config.json').read_text())
        ids = data['preferences']['epitaxyPrefs']['starred-local-code-sessions']
        return [i for i in ids if isinstance(i, str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def parse_ts(s):
    """Hook timestamps are naive UTC ('2026-11-23 11:41:47.780893')."""
    s = s.replace('T', ' ').rstrip('Z')
    try:
        return datetime.strptime(s[:26], '%Y-%m-%d %H:%M:%S.%f').replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        try:
            return datetime.strptime(s[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            return 0.0


def derive_state(rows, now, cfg, ask_pending=False):
    """rows: newest-first (event_type, timestamp, data_json).

    Returns (state, tool, since, reason). reason is only set for 'waiting': 'permission' (a tool needs
    approval) or 'question' (Claude is asking you to choose). ask_pending means the turn's last
    wrap_up card carried a question, so a finished turn still needs an answer.
    """
    if not rows:
        return 'idle', None, 0, None
    etype, ts, raw = rows[0]
    t = parse_ts(ts)
    age = now - t
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    tool = data.get('tool_name')

    def finished():
        # A turn that ended on a question stays "waiting" until the next prompt (or the 6 h stale cut-off).
        if ask_pending:
            return 'waiting', None, t, 'question'
        return ('done' if age < cfg.get('done_minutes', 10) * 60 else 'idle'), None, t, None

    if etype == 'session_end':
        return 'gone', None, t, None
    if etype == 'permission_request':
        # Claude Code raises a permission request for AskUserQuestion/ExitPlanMode too: that is a question.
        return 'waiting', tool, t, ('question' if tool in QUESTION_TOOLS else 'permission')
    if etype == 'pre_tool_use' and tool in QUESTION_TOOLS:
        # These tools block on you with no post_tool_use until you answer, so no 5 min "interrupted" cap.
        return 'waiting', tool, t, 'question'
    if etype == 'notification':
        # Claude Code also sends a notification when a chat has merely sat idle ("waiting for your input").
        # Only a permission/approval notification means "needs you now"; the idle one behaves like stop.
        raw_msg = str(data.get('message') or '')
        msg = raw_msg.lower()
        if 'permission' in msg or 'approv' in msg:
            # "Claude needs your permission to use AskUserQuestion" names the tool, which marks a question.
            asking = any(name in raw_msg for name in QUESTION_TOOLS)
            return 'waiting', None, t, ('question' if asking else 'permission')
        return finished()
    if etype == 'stop':
        return finished()
    if etype == 'user_prompt_submit' or etype in WORKING_TYPES:
        if age > 5 * 60:
            return 'idle', None, t, None  # a working state with no event for 5 min: the chat was interrupted
        if etype == 'pre_tool_use':
            return 'working', tool, t, None
        return 'thinking', None, t, None
    return 'idle', None, t, None


_titles = {}
PROJECTS_DIR = (HOME / '.claude/projects').resolve()


def transcript_title(path):
    """Latest `custom-title` of a chat, read from the end of its transcript (cached for 30 s).

    Used when the desktop app has no session file for the chat (CLI or headless runs). Only files under
    ~/.claude/projects are read, because the path comes from a hook payload.
    """
    if not path:
        return ''
    now = time.time()
    hit = _titles.get(path)
    if hit and now - hit[0] < 30:
        return hit[1]
    title = ''
    try:
        p = Path(path).resolve()
        if p.suffix == '.jsonl' and PROJECTS_DIR in p.parents:
            size = p.stat().st_size
            with open(p, 'rb') as f:
                f.seek(max(0, size - 262144))
                tail = f.read().decode('utf-8', 'ignore')
            for line in reversed(tail.splitlines()):
                if '"custom-title"' in line:
                    try:
                        title = str(json.loads(line).get('customTitle') or '')
                    except ValueError:
                        continue  # the first line of the tail may be cut in half
                    if title:
                        break
    except OSError:
        pass  # transcript moved or unreadable: fall back to the project name
    _titles[path] = (now, title)
    return title


def wrap_up_asks(con, sid):
    """True when the newest tool call since the last prompt is a wrap_up card that carries a question."""
    row = con.execute(
        "SELECT json_extract(data, '$.tool_name'), json_extract(data, '$.tool_input.ask') FROM events "
        "WHERE session_id=? AND event_type='pre_tool_use' AND id > COALESCE((SELECT MAX(id) FROM events "
        "WHERE session_id=? AND event_type='user_prompt_submit'), 0) ORDER BY id DESC LIMIT 1",
        (sid, sid)).fetchone()
    return bool(row and str(row[0] or '').endswith('wrap_up') and str(row[1] or '').strip())


def running_subagents(con, sid, now):
    """Subagents of a chat that started but have not stopped, newest last (at most SUBAGENT_MAX_SEC old).

    The hooks are uneven: subagent_start carries the tool_use_id plus name/type, the stop only carries
    the agent's own id, and the subagent_info that follows each start is the only link between the two.
    A foreground Agent call has no start event, so a pre_tool_use of Agent without its post_tool_use
    counts as running too. Anything that never reports a stop ages out instead of lingering forever.
    """
    cutoff = datetime.fromtimestamp(now - SUBAGENT_MAX_SEC, timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    rows = con.execute(
        "SELECT event_type, timestamp, data FROM events WHERE session_id=? AND timestamp > ? AND "
        "(event_type IN ('subagent_start','subagent_info','subagent_stop') OR (event_type IN "
        "('pre_tool_use','post_tool_use') AND json_extract(data,'$.tool_name') IN ('Agent','Task'))) "
        'ORDER BY id', (sid, cutoff)).fetchall()
    running, unlinked, native = {}, [], {}
    for etype, ts, raw in rows:
        try:
            d = json.loads(raw) if raw else {}
        except ValueError:
            continue
        tuid = d.get('tool_use_id')
        if etype == 'subagent_start':
            key = tuid or d.get('agent_id') or ts
            running[key] = {'kind': d.get('agent_type') or 'agent', 'label': d.get('agent_name') or '', 'since': parse_ts(ts), 'bg': True}
            unlinked.append(key)
        elif etype == 'subagent_info':
            if unlinked and d.get('native_agent_id'):
                native[d['native_agent_id']] = unlinked.pop(0)
        elif etype == 'subagent_stop':
            running.pop(native.get(d.get('native_agent_id')), None)
        elif etype == 'pre_tool_use':
            inp = d.get('tool_input') or {}
            if tuid and tuid not in running:
                running[tuid] = {'kind': inp.get('subagent_type') or 'agent', 'label': inp.get('description') or '', 'since': parse_ts(ts), 'bg': False}
        elif etype == 'post_tool_use':
            if tuid in running and not running[tuid]['bg']:
                del running[tuid]  # a foreground call returned; background ones live until their stop
    return sorted(running.values(), key=lambda r: r['since'])


def prompts_for(cfg, title, local_id):
    """Quick prompts for a chat: a chat_prompts entry whose `match` hits the title or local id wins, else the defaults."""
    low = (title or '').lower()
    for entry in cfg.get('chat_prompts', []):
        for m in entry.get('match', []):
            m = str(m)
            if m.startswith('local_'):
                if local_id.startswith(m):
                    return entry.get('prompts', [])
            elif m.lower() in low:
                return entry.get('prompts', [])
    return cfg.get('quick_prompts', [])


def demo_state():
    """Made-up board for screenshots and trying the UI: same shape as build_state(), no database, no desktop files.

    Times are relative to the request, so "done 3 min" and "idle 25 min" stay true while the page is open.
    """
    cfg = load_roles()
    now = time.time()
    # (title, project, role, state, reason, tool, seconds since the state began, seconds since the last event,
    #  style, subagents). style pins a character kind like roles.json project_styles; None leaves it to the hash.
    chats = [
        ('Refactor billing module', 'billing-api', 'programmer', 'working', None, 'Edit', 40, 4, 'robot',
         [('Explore', 'Find invoice call sites', 95, False), ('general-purpose', 'Update unit tests', 210, True)]),
        ('Fix login redirect', 'web-app', 'programmer', 'thinking', None, None, 12, 3, 'cat', []),
        ('Write release notes', 'docs-site', 'programmer', 'waiting', 'permission', 'Bash', 130, 130, 'bunny', []),
        ('Plan the onboarding flow', 'web-app', 'programmer', 'waiting', 'question', 'AskUserQuestion', 75, 75, 'cat', []),
        ('Add CSV export', 'billing-api', 'programmer', 'done', None, None, 190, 190, 'robot', []),
        ('Upgrade dependencies', 'mobile-app', 'programmer', 'idle', None, None, 1500, 1500, 'bear', []),
        ('Inbox and calendar helper', 'assistant', 'pa', 'done', None, None, 420, 420, None, []),
    ]
    sessions = []
    for i, (title, project, role, state, reason, tool, since, last, style, subs) in enumerate(chats):
        sid = '00000000-demo-4000-8000-%012d' % (i + 1)
        local_id = 'local_demo%04d' % (i + 1)
        sessions.append({
            'id': sid, 'short': sid[:8], 'title': title, 'project': project, 'preset': 'Assistant' if role == 'pa' else None,
            'role': role, 'state': state, 'reason': reason, 'tool': tool, 'since': now - since, 'last': now - last,
            'style': style, 'subagents': len(subs),
            'subagent_list': [{'kind': k, 'label': lab, 'since': now - sec, 'bg': bg} for k, lab, sec, bg in subs],
            'local_id': local_id, 'prompts': prompts_for(cfg, title, local_id),
        })
    sessions.sort(key=lambda x: (x['role'] != 'pa', x['project'], x['short']))
    by_title = {s['title']: s for s in sessions}
    pinned = []
    for title, last in (('Fix login redirect', None), ('Weekly planning', 2 * 3600)):
        live = by_title.get(title)
        local_id = live['local_id'] if live else 'local_demo_pinned'
        pinned.append({
            'local_id': local_id, 'title': title, 'last': live['last'] if live else now - last,
            'state': live['state'] if live else None, 'reason': live['reason'] if live else None,
            'subagents': live['subagents'] if live else 0, 'prompts': prompts_for(cfg, title, local_id),
        })
    return {'now': now, 'sessions': sessions, 'pinned': pinned,
            'you': {'typing': False, 'lastPromptAgo': 45.0}, 'source': 'ok'}


def build_state():
    if DEMO:
        return demo_state()
    cfg = load_roles()
    now = time.time()
    by_cli, presets, by_local = desktop_sessions()
    stale = cfg.get('stale_minutes', 120) * 60
    stale_waiting = cfg.get('stale_waiting_minutes', 360) * 60
    uri = 'file:%s?mode=ro' % DB_PATH
    out = {'now': now, 'sessions': [], 'pinned': [], 'you': {'typing': False}, 'source': 'ok'}
    try:
        con = sqlite3.connect(uri, uri=True, timeout=2)
    except sqlite3.Error:
        out['source'] = 'db-unavailable'
        return out
    try:
        con.row_factory = sqlite3.Row
        sessions = con.execute('SELECT id, project_name, project_root FROM sessions').fetchall()
        latest_prompt = 0.0
        for s in sessions:
            rows = con.execute('SELECT event_type, timestamp, data FROM events WHERE session_id=? '
                               'ORDER BY id DESC LIMIT 1', (s['id'],)).fetchall()
            if not rows:
                continue
            last_ts = parse_ts(rows[0][1])
            if now - last_ts > max(stale, stale_waiting):
                continue
            ask_pending = False
            if rows[0][0] in ('stop', 'notification'):
                ask_pending = wrap_up_asks(con, s['id'])
            state, tool, since, reason = derive_state(rows, now, cfg, ask_pending)
            # A chat that still needs an answer outlives the normal cut-off so the question is not lost.
            if now - last_ts > (stale_waiting if state == 'waiting' else stale):
                continue
            if state == 'gone' and now - last_ts > 5 * 60:
                continue
            p = con.execute("SELECT timestamp FROM events WHERE session_id=? AND event_type='user_prompt_submit' "
                            'ORDER BY id DESC LIMIT 1', (s['id'],)).fetchone()
            if p:
                latest_prompt = max(latest_prompt, parse_ts(p[0]))
            # Background (fork) subagents keep running after the parent's turn ends, so every state counts.
            agents = running_subagents(con, s['id'], now)
            d = by_cli.get(s['id'], {})
            preset = presets.get(d.get('env'))
            project = s['project_name'] or ''
            sid = s['id']
            role = (cfg.get('overrides', {}).get(sid) or cfg.get('overrides', {}).get(sid[:8])
                    or cfg.get('projects', {}).get(project) or cfg.get('presets', {}).get(preset)
                    or cfg.get('default', 'programmer'))
            try:
                tpath = (json.loads(rows[0][2] or '{}') or {}).get('transcript_path')
            except ValueError:
                tpath = None
            title = d.get('title') or transcript_title(tpath) or project
            if len(project) > 40 and project.startswith('-'):
                project = '(headless)'
            out['sessions'].append({
                'id': sid, 'short': sid[:8], 'title': title, 'project': project, 'preset': preset,
                'role': role, 'state': state, 'reason': reason, 'tool': tool, 'since': since, 'last': last_ts,
                'style': cfg.get('project_styles', {}).get(s['project_name'] or ''),
                'subagents': len(agents), 'subagent_list': agents[:6],
                'local_id': d.get('local_id') or '', 'prompts': prompts_for(cfg, title, d.get('local_id') or ''),
            })
        out['you']['typing'] = now - latest_prompt < 8
        out['you']['lastPromptAgo'] = now - latest_prompt if latest_prompt else None
        # Pinned chats stay listed even when they are quiet and hidden from the board.
        on_board = {s['local_id']: s for s in out['sessions'] if s['local_id']}
        for lid in pinned_ids():
            info = by_local.get(lid)
            if not info or info['archived']:
                continue
            live = on_board.get(lid)
            out['pinned'].append({
                'local_id': lid, 'title': info['title'] or lid, 'last': info['last'],
                'state': live['state'] if live else None, 'reason': live['reason'] if live else None,
                'subagents': live['subagents'] if live else 0,
                'prompts': prompts_for(cfg, info['title'], lid),
            })
    except sqlite3.Error as exc:
        out['source'] = 'db-error'
        print('[office-board] db error: %s' % exc, flush=True)
    finally:
        con.close()
    out['sessions'].sort(key=lambda x: (x['role'] != 'pa', x['project'], x['short']))
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet: the board polls every 2 s

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self):
        # Rejects DNS-rebinding style requests: only the loopback names of this server are accepted.
        return (self.headers.get('Host') or '') in ALLOWED_HOSTS

    def do_POST(self):
        if self.path.split('?')[0] != '/api/v1/events':
            self._send(404, b'not found', 'text/plain')
            return
        if DEMO:
            # Demo mode stores nothing and reads no key file; real hooks pointed here are simply ignored.
            self._send(200, b'{"ok": true, "demo": true}', 'application/json')
            return
        key = hook_api_key()
        # A browser cannot add X-API-Key to a cross-origin request without a preflight we never answer,
        # so a web page cannot inject fake events; the hooks do send it.
        if not self._host_ok() or (key and not hmac.compare_digest(self.headers.get('X-API-Key') or '', key)):
            self._send(403, b'forbidden', 'text/plain')
            return
        try:
            size = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            size = -1
        if size <= 0 or size > MAX_BODY:
            self._send(400, b'bad length', 'text/plain')
            return
        try:
            ok = ingest(json.loads(self.rfile.read(size)))
        except (ValueError, sqlite3.Error) as exc:
            print('[office-board] bad event: %s' % exc, flush=True)
            ok = False
        self._send(200 if ok else 400, b'{"ok": true}' if ok else b'{"ok": false}', 'application/json')

    def do_GET(self):
        if not self._host_ok():
            self._send(403, b'forbidden', 'text/plain')
            return
        path = self.path.split('?')[0]
        if path == '/api/state':
            self._send(200, json.dumps(build_state()).encode(), 'application/json')
        elif path in ('/', '/index.html'):
            self._send(200, (HERE / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        else:
            self._send(404, b'not found', 'text/plain')


if __name__ == '__main__':
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    if DEMO:
        print('[office-board] http://127.0.0.1:%d/  (demo mode: made-up chats, no database, no desktop files)' % PORT, flush=True)
    else:
        writer()
        threading.Thread(target=purge_loop, daemon=True).start()
        print('[office-board] http://127.0.0.1:%d/  (events -> %s, kept %d days)' % (PORT, DB_PATH, KEEP_DAYS), flush=True)
    srv.serve_forever()
