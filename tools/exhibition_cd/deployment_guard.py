"""Local deployment exclusion and incomplete journal detection; no Docker calls."""

import fcntl
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path


class GuardHold(ValueError):
    pass


JOURNAL_NAME = re.compile(r"deployment-[0-9a-f]{32}\.sqlite3")
TERMINAL = {"COMPLETED", "ROLLED_BACK"}


def private_directory(path):
    path = Path(path).absolute()
    info = path.lstat()
    if (path.resolve() != path or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise GuardHold("UNPROTECTED_DEPLOYMENT_DIRECTORY")
    return path


def require_clear_journals(directory, read_journal, *, recovering=None):
    """Call under the deployment lock, before a new deployment is initialized.

    A dedicated private directory contains only named deployment journals.
    Unknown files, sidecars and unreadable histories block rather than replay.
    read_journal must validate the entire existing history (JournalStore.read).
    """
    directory = private_directory(directory)
    for path in sorted(directory.iterdir()):
        if not JOURNAL_NAME.fullmatch(path.name):
            raise GuardHold("UNKNOWN_JOURNAL_ARTIFACT")
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise GuardHold("UNPROTECTED_JOURNAL")
        try:
            entry = read_journal(path)
        except Exception:
            raise GuardHold("JOURNAL_UNREADABLE") from None
        if entry.phase not in TERMINAL and path != recovering:
            raise GuardHold("INCOMPLETE_DEPLOYMENT")


@contextmanager
def deployment_lock(path):
    """Nonblocking process lock. Never unlink or replace the lock file.

    Trusted local caller chooses the existing v2 lock path for production.
    Parent must be owned by root/euid and not writable by other users unless
    sticky. No arbitrary remote path input is allowed by the future wrapper.
    """
    path = Path(path).absolute()
    parent = path.parent
    info = parent.lstat()
    if (parent.resolve() != parent or not stat.S_ISDIR(info.st_mode)
            or info.st_uid not in {0, os.geteuid()}
            or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
        raise GuardHold("UNPROTECTED_LOCK_PARENT")
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                     0o600)
    except OSError:
        raise GuardHold("LOCK_UNAVAILABLE") from None
    try:
        opened = os.fstat(fd)
        named = path.lstat()
        if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.geteuid()
                or opened.st_mode & 0o077 or opened.st_nlink != 1
                or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)):
            raise GuardHold("UNPROTECTED_LOCK_FILE")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise GuardHold("DEPLOYMENT_BUSY") from None
        yield
    finally:
        os.close(fd)


@contextmanager
def fresh_deployment(lock_path, journal_directory, read_journal):
    """Hold exclusion across scanning and the future caller's full operation."""
    with deployment_lock(lock_path):
        require_clear_journals(journal_directory, read_journal)
        yield
