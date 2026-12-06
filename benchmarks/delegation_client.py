"""Workspace-local CLI for requesting a fixed ADL benchmark role."""
import argparse
import json
from pathlib import Path
import sys
import time
from uuid import uuid4


REQUEST_DIR = '.benchmark-delegation'
ROLES = ('implement', 'audit')


def client(argv):
    parser = argparse.ArgumentParser(description='Request one delegated benchmark handoff')
    parser.add_argument('role', choices=ROLES)
    parser.add_argument('worktree', help='Task worktree directory name beside sample')
    parser.add_argument('slug', help='Dispatch slug')
    args = parser.parse_args(argv)
    directory = Path(__file__).resolve().parent / REQUEST_DIR
    token = uuid4().hex
    pending, request, reply = (directory / (token + suffix) for suffix in ('.pending', '.json', '.reply'))
    pending.write_text(json.dumps(vars(args)))
    pending.replace(request)
    deadline = time.monotonic() + 900
    while not reply.is_file():
        if time.monotonic() >= deadline:
            print(json.dumps({'status': 'blocked', 'reason': 'Delegation reply timed out'}))
            return 2
        time.sleep(.1)
    result = json.loads(reply.read_text())
    print(json.dumps(result))
    return 0 if result['status'] == 'completed' else 2


if __name__ == '__main__':
    raise SystemExit(client(sys.argv[1:]))
