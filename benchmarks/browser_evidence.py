"""Workspace-local bridge to a fixed, read-only browser evidence command."""
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time


BROWSER_SUFFIXES = frozenset({'.html', '.css', '.js', '.mjs'})
BROWSER_FILE_LIMIT = 512_000


class BrowserEvidence:
    def __init__(self, repo, evidence, deadline, render, on_tick=None):
        self.repo = repo
        self.directory = repo.parent / '.benchmark-browser'
        self.directory.mkdir(exist_ok=True)
        self.evidence = evidence
        self.deadline = deadline
        self.render = render
        self.on_tick = on_tick
        self.evidence.mkdir()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve)
        self.seen = set()

    def __enter__(self):
        self.fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
        os.close(self.fd)

    def serve(self):
        next_observation = 0
        while not self.stop.is_set() and time.monotonic() < self.deadline:
            if self.on_tick and time.monotonic() >= next_observation:
                self.on_tick()
                next_observation = time.monotonic() + .5
            for request in (Path(name) for name in sorted(os.listdir(self.fd)) if name.endswith('.json')):
                if not re.fullmatch(r'[a-f0-9]{32}', request.stem) or request in self.seen:
                    continue
                self.seen.add(request)
                if self.stop.is_set() or time.monotonic() >= self.deadline:
                    return
                self.handle(request)
            self.stop.wait(.1)

    def handle(self, request):
        try:
            with os.fdopen(os.open(request, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)) as handle:
                body = json.loads(handle.read(2048))
            checkout = body['checkout']
            if not re.fullmatch(r'[A-Za-z0-9_.-]+', checkout) or checkout in ('.', '..'):
                raise ValueError('Use a checkout directly under the disposable workspace')
            worktree = self.repo.parent / checkout
            if not worktree.is_dir() or worktree.resolve() != worktree:
                raise ValueError('Checkout path must be a local, non-symlink directory')
            git_state = subprocess.check_output(
                ['git', '-C', str(worktree), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                text=True, timeout=max(.1, min(2, self.deadline - time.monotonic())),
            ).strip()
            if Path(git_state) != self.repo.parent / 'git-state':
                raise ValueError('Checkout is outside this benchmark fixture')
            # Snapshot only the small product surface. Keep profiles and arbitrary
            # repository content out of the browser.
            snapshot = self.evidence / (request.stem + '.pages')
            snapshot.mkdir()
            for entry in sorted(worktree.iterdir()):
                if entry.suffix not in BROWSER_SUFFIXES:
                    continue
                if entry.is_symlink() or not entry.is_file() or entry.stat().st_size > BROWSER_FILE_LIMIT:
                    raise ValueError('Browser input must be a small regular file')
                with os.fdopen(os.open(entry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as source:
                    (snapshot / entry.name).write_bytes(source.read(BROWSER_FILE_LIMIT + 1))
            output = self.evidence / request.stem
            stage, rows = self.render(snapshot, output, min(self.deadline, time.monotonic() + 20))
            payload = {'rows': rows, 'stage': stage['status']}
            if stage['status'] == 'passed':
                payload['screenshots'] = str(output)
            else:
                payload['error'] = 'Browser could not render this checkout'
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            payload = {'error': str(exc)}
        reply = request.with_suffix('.reply')
        temporary = request.with_suffix('.pending')
        try:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                   os.O_NOFOLLOW, mode=0o600, dir_fd=self.fd), 'w') as handle:
                json.dump(payload, handle)
            os.replace(temporary, reply, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        except OSError:
            # A malformed client can spoil its own request only.
            return
