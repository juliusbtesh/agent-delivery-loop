"""Descriptor-relative bounded host file reads, never following a path link.

Single trusted coordinator and handoff ownership remain required. This is not
a cross-file atomic snapshot or defense against arbitrary same-user races.
"""
from contextlib import contextmanager
from pathlib import Path
import os
import stat

HANDOFF_CAP = 65_536
PRODUCT_CAP = 1_000_000
SKILL_LINKS = {'.agents/skills/project-delivery', '.claude/skills/project-delivery'}
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class UnsafeRead(ValueError):
    """Refuse linked, nonordinary, unbounded or changed input without contents."""


def scoped_path(path, root):
    path, root = Path(path), Path(root)
    if (not path.is_absolute() or not root.is_absolute() or '..' in path.parts
            or '..' in root.parts or not path.is_relative_to(root)):
        raise UnsafeRead('Input is outside its canonical root')
    return path


@contextmanager
def directory(path):
    path = scoped_path(path, '/')
    fd = os.open('/', DIR_FLAGS)
    try:
        for name in path.parts[1:]:
            next_fd = os.open(name, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_mode, info.st_nlink)


def read_regular(path, *, root, cap, previous=None, executable=False):
    """Return (bytes or None if unchanged, fingerprint, explicit Git mode).
    A missing file raises FileNotFoundError; unsafe input never returns bytes.
    """
    path = scoped_path(path, root)
    with directory(path.parent) as parent:
        fd = os.open(path.name, FILE_FLAGS, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                    or before.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX)
                    or before.st_size > cap or before.st_size < 0
                    or (not executable and before.st_mode & 0o111)):
                raise UnsafeRead('Expected bounded, ordinary single-link file and regular mode')
            mode = '100755' if before.st_mode & stat.S_IXUSR else '100644'
            if before.st_mode & 0o111 and mode != '100755':
                raise UnsafeRead('Noncanonical executable mode')
            identity = fingerprint(before)
            if previous == identity:
                return None, identity, mode
            data = bytearray()
            while len(data) <= cap:
                block = os.read(fd, min(65536, cap + 1 - len(data)))
                if not block:
                    break
                data.extend(block)
            if (len(data) > cap or len(data) != before.st_size
                    or fingerprint(os.fstat(fd)) != identity):
                raise UnsafeRead('Input changed during bounded read')
            return bytes(data), identity, mode
        finally:
            os.close(fd)


def product_value(tree, name):
    """Read ordinary product data, or expected skill link metadata only.
    Missing tracked files retain existing deletion semantics.
    """
    tree = Path(tree)
    relative = Path(name)
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise UnsafeRead('Invalid product path')
    path = scoped_path(tree / relative, tree)
    try:
        with directory(path.parent) as parent:
            info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                if name not in SKILL_LINKS or info.st_nlink != 1:
                    raise UnsafeRead('Unexpected product symlink')
                target = os.readlink(path.name, dir_fd=parent)
                if (target not in ('../../skills/project-delivery', str(tree / 'skills/project-delivery'))
                        or fingerprint(os.stat(path.name, dir_fd=parent, follow_symlinks=False)) != fingerprint(info)):
                    raise UnsafeRead('Unexpected or changed skill link metadata')
                # Preserve existing identity comparison, without reading the target.
                return b'link\0' + os.fsencode(target)
            if not stat.S_ISREG(info.st_mode):
                raise UnsafeRead('Expected regular product file')
        data, _, mode = read_regular(path, root=tree, cap=PRODUCT_CAP, executable=True)
        return (b'executable\0' if mode == '100755' else b'file\0') + data
    except FileNotFoundError:
        return None


def walk_markdown(base, *, root):
    """List only real directories without following a linked parent or leaf."""
    base = scoped_path(base, root)
    def visit(fd, path):
        with os.scandir(fd) as items:
            entries = sorted((item.name, item.is_dir(follow_symlinks=False)) for item in items)
        for name, is_directory in entries:
            child = path / name
            try:
                if is_directory:
                    child_fd = os.open(name, DIR_FLAGS, dir_fd=fd)
                    try:
                        yield from visit(child_fd, child)
                    finally:
                        os.close(child_fd)
                elif name.endswith('.md'):
                    # Linked markdown is yielded so its refused read is recorded;
                    # no linked directory is traversed.
                    yield child
            except FileNotFoundError:
                continue
    try:
        with directory(base) as fd:
            yield from visit(fd, base)
    except FileNotFoundError:
        return


def write_snapshot(path, data, *, root):
    """Create one bounded content-addressed snapshot without following links."""
    path = scoped_path(path, root)
    if len(data) > HANDOFF_CAP:
        raise UnsafeRead('Snapshot is too large')
    with directory(path.parent.parent) as parent:
        try:
            os.mkdir(path.parent.name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        child = os.open(path.parent.name, DIR_FLAGS, dir_fd=parent)
        try:
            try:
                fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=child)
            except FileExistsError:
                old, _, _ = read_regular(path, root=root, cap=HANDOFF_CAP)
                if old != data:
                    raise UnsafeRead('Existing snapshot differs')
                return
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
        finally:
            os.close(child)
