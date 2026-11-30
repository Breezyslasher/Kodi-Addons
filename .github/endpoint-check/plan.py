#!/usr/bin/env python3
"""Which add-ons' checks a run needs, as a JSON matrix for endpoint-checks.yml.

The add-ons, their checks and the folders each one covers are in
addons.json. A daily or hand-started run checks them all. A push checks
only the add-ons whose folders it changed, and all of them when it changed
the shared checking code (.github/endpoint-check/, the two workflows).
An add-on whose check needs repository secrets names them in addons.json
("secrets"); only its own job is given them.
Usage: plan.py <event name> <before sha> <after sha>; prints the matrix.
"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = ('.github/endpoint-check/', '.github/workflows/endpoint-check.yml', '.github/workflows/endpoint-checks.yml')


def changed_files(before, after):
    """The files a push changed, or None if that cannot be told (a new
    branch, a force push): then everything is checked."""
    if not before or set(before) == {'0'}:
        try:  # a new branch: what it changes against main
            subprocess.run(['git', 'fetch', '--quiet', 'origin', 'main'], check=True)
            before = subprocess.run(['git', 'merge-base', 'FETCH_HEAD', after], check=True,
                                    capture_output=True, text=True).stdout.strip()
        except subprocess.CalledProcessError:
            return None
    result = subprocess.run(['git', 'diff', '--name-only', before, after], capture_output=True, text=True)
    return result.stdout.split() if result.returncode == 0 else None


def main():
    event, before, after = (sys.argv[1:] + ['', '', ''])[:3]
    with open(os.path.join(HERE, 'addons.json'), encoding='utf-8') as handle:
        addons = json.load(handle)
    files = changed_files(before, after) if event == 'push' else None
    if files is not None and not any(f.startswith(SHARED) for f in files):
        addons = [a for a in addons if any(f.startswith(tuple(a['paths'])) for f in files)]
        print('changed: %s' % (', '.join(files) or 'nothing'), file=sys.stderr)
    print('checks: %s' % (', '.join(a['name'] for a in addons) or 'none'), file=sys.stderr)
    print(json.dumps([entry(a) for a in addons]))


def entry(addon):
    """A matrix row. An add-on's repository secrets (up to two) go by name;
    the workflow hands their values to that add-on's job only."""
    row = {k: addon[k] for k in ('name', 'spec', 'script', 'issue_label')}
    names = addon.get('secrets') or []
    if len(names) > 2:
        raise SystemExit('%s: at most two secrets' % addon['name'])
    for i in (1, 2):
        row['secret_%d' % i] = names[i - 1] if len(names) >= i else ''
    return row


if __name__ == '__main__':
    main()
