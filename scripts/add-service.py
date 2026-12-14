#!/usr/bin/env python3
"""Add (or update) a service card in the GoriMouse config.

Example:
  python3 scripts/add-service.py --id mysite --name "My site" \\
      --command 'cd ~/proj && exec npm run dev' --port 5173 --open-url http://localhost:5173

The config is ~/Library/Application Support/GoriMouse/services.json unless --config (or the
GORIMOUSE_CONFIG environment variable) says otherwise. The widget re-reads it every 2 seconds, so the new
card appears without a restart. An existing entry with the same --id is updated: only the options you pass
are changed, everything else in that entry is kept. The previous file is saved as services.json.bak.
See docs/add-your-site.md for what each field means.
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

DEFAULT_CONFIG = Path.home() / 'Library/Application Support/GoriMouse/services.json'
ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,39}$')


def fail(message):
    print('error: %s' % message, file=sys.stderr)
    sys.exit(2)


def parse_args(argv):
    p = argparse.ArgumentParser(description='Add or update a service card in the GoriMouse config.')
    p.add_argument('--id', required=True, help='short unique id: lowercase letters, digits, - and _ (e.g. mysite)')
    p.add_argument('--name', help='name shown on the card (default: the id; required for a new entry)')
    p.add_argument('--command', help='shell command that starts the service (run with zsh -lc); use exec for the last program')
    p.add_argument('--port', action='append', type=int, default=None, metavar='N',
                   help='TCP port the service listens on; repeat for several. Decides "running".')
    p.add_argument('--open-url', help='URL the card\'s Open button opens')
    p.add_argument('--open-after-start', action='store_true', help='open --open-url once the service is up')
    p.add_argument('--detail', help='one-line description shown under the name')
    p.add_argument('--stop-command', help='clean shutdown command run before the generic kill (e.g. docker compose down)')
    p.add_argument('--kill-match', action='append', default=None, metavar='PATTERN',
                   help='command-line pattern of the process(es) to stop; "a&&b" needs both, a "^" part must start the line')
    p.add_argument('--measure-match', action='append', default=None, metavar='PATTERN',
                   help='extra processes counted in the gauge (same pattern rules as --kill-match)')
    p.add_argument('--ollama-unload', action='store_true', help='also unload Ollama models from memory on Stop')
    p.add_argument('--config', default=os.environ.get('GORIMOUSE_CONFIG') or str(DEFAULT_CONFIG),
                   help='config file (default: %s)' % DEFAULT_CONFIG)
    p.add_argument('--dry-run', action='store_true', help='print the entry without writing the file')
    return p.parse_args(argv)


def load_config(path):
    """Read the config, or return a fresh one with the default thresholds when the file does not exist yet."""
    if not path.exists():
        return {'threshold_percent': 20, 'gauge_max_percent': 50, 'services': []}
    try:
        cfg = json.loads(path.read_text())
    except ValueError as exc:
        fail('%s is not valid JSON (%s); fix it first' % (path, exc))
    if not isinstance(cfg, dict) or not isinstance(cfg.get('services'), list):
        fail('%s has no "services" list' % path)
    return cfg


def build_entry(args, existing):
    """Merge the options given on the command line over the existing entry (or an empty one)."""
    entry = dict(existing or {})
    entry['id'] = args.id
    if args.name is not None:
        entry['name'] = args.name
    entry.setdefault('name', args.id)
    if args.detail is not None:
        entry['detail'] = args.detail
    if args.port is not None:
        for port in args.port:
            if not 1 <= port <= 65535:
                fail('port %d is outside 1-65535' % port)
        entry['ports'] = sorted(set(args.port))
    if args.command is not None:
        entry['command'] = args.command
    if args.open_url is not None:
        entry['open_url'] = args.open_url
    if args.open_after_start:
        entry['open_after_start'] = True
    if args.kill_match is not None:
        entry['kill_match'] = args.kill_match
    if args.measure_match is not None:
        entry['measure_match'] = args.measure_match
    if args.stop_command is not None:
        entry['stop_command'] = args.stop_command
    if args.ollama_unload:
        entry['ollama_unload'] = True
    if not entry.get('command'):
        fail('--command is required for a new service')
    if not entry.get('ports') and not entry.get('kill_match'):
        fail('give at least one --port, or a --kill-match for a service without a port; '
             'otherwise the card cannot tell whether it is running')
    if entry.get('open_after_start') and not entry.get('open_url'):
        fail('--open-after-start needs --open-url')
    return entry


def main(argv=None):
    args = parse_args(argv)
    if not ID_RE.match(args.id):
        fail('--id must match %s (lowercase letters, digits, - and _, at most 40 characters)' % ID_RE.pattern)
    path = Path(args.config).expanduser()
    cfg = load_config(path)
    services = cfg['services']
    index = next((i for i, s in enumerate(services) if isinstance(s, dict) and s.get('id') == args.id), None)
    entry = build_entry(args, services[index] if index is not None else None)
    for other in services:
        if isinstance(other, dict) and other.get('id') != args.id:
            clash = set(other.get('ports') or []) & set(entry.get('ports') or [])
            if clash:
                print('warning: port %s is also used by "%s"' % (', '.join(map(str, sorted(clash))), other.get('id')),
                      file=sys.stderr)
    if index is None:
        services.append(entry)
    else:
        services[index] = entry
    action = 'Added' if index is None else 'Updated'
    if args.dry_run:
        print('Dry run, nothing written. %s entry would be:' % action)
        print(json.dumps(entry, indent=2))
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, str(path) + '.bak')
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.services-', suffix='.tmp')
    with os.fdopen(fd, 'w') as f:
        json.dump(cfg, f, indent=2)
        f.write('\n')
    os.replace(tmp, path)
    print('%s "%s" in %s' % (action, args.id, path))
    print(json.dumps(entry, indent=2))
    if path.with_name(path.name + '.bak').exists():
        print('Previous version kept as %s.bak' % path)
    print('The widget picks the change up within 2 seconds.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
