"""Cross-process single-writer lock for capture runs, scoped to one archive root.

Liveness is decided by an OS file lock on ``<root>/locks/capture.lock`` (fcntl.flock
on POSIX, msvcrt.locking on Windows), which the kernel releases when the holder
exits or crashes, so an active lock can never be mistaken for a stale one.
``capture.owner.json`` records who holds it (pid, host, start time, purpose; no
secrets). An owner file left by a holder whose OS lock is gone is a crash leftover:
it is moved to ``locks/stale/`` (never deleted) only when it is readable, from this
host, and its pid is no longer running. Anything else fails closed.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import uuid

from .store import atomic_write

ALREADY_RUNNING = "CAPTURE_ALREADY_RUNNING"
LOCK_AMBIGUOUS = "CAPTURE_LOCK_AMBIGUOUS"
OWNER_FIELDS = ("lock_id", "pid", "hostname", "started_at", "purpose")


class CaptureLockError(Exception):
    def __init__(self, reason, detail, holder=None):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail, self.holder = reason, detail, holder


def lock_dir(root):
    return Path(root) / "locks"


def hostname():
    try:
        return socket.gethostname()
    except OSError:
        return None


def pid_alive(pid):
    """True when the pid is (or may be) running; errs on the side of 'alive'."""
    if type(pid) is not int or pid <= 0:
        return True
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.GetLastError() == 5  # access denied: the process exists
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _os_lock(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _os_unlock(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _contended(error):
    import errno
    return isinstance(error, (BlockingIOError, PermissionError)) or getattr(error, "errno", None) in {
        errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK, errno.EDEADLK}


def read_owner(root):
    """(state, owner) where state is NONE, VALID or UNREADABLE."""
    path = lock_dir(root) / "capture.owner.json"
    if not path.exists():
        return "NONE", None
    try:
        owner = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return "UNREADABLE", None
    if not isinstance(owner, dict) or any(k not in owner for k in OWNER_FIELDS) or type(owner["pid"]) is not int:
        return "UNREADABLE", None
    return "VALID", owner


def owner_state(root):
    """Read-only description of the recorded holder, for status reporting."""
    state, owner = read_owner(root)
    if state == "NONE":
        return {"state": "FREE", "owner": None}
    if state == "UNREADABLE":
        return {"state": "AMBIGUOUS", "owner": None}
    if owner["hostname"] != hostname():
        return {"state": "AMBIGUOUS", "owner": owner}
    return {"state": "HELD" if pid_alive(owner["pid"]) else "STALE", "owner": owner}


@dataclass
class ArchiveLock:
    root: Path
    purpose: str
    clock: object = None

    def __post_init__(self):
        self.root = Path(self.root)
        self.handle = None
        self.owner = None
        self.recovered_stale = None

    @property
    def owner_path(self):
        return lock_dir(self.root) / "capture.owner.json"

    def acquire(self):
        directory = lock_dir(self.root)
        directory.mkdir(parents=True, exist_ok=True)
        handle = open(directory / "capture.lock", "a+b")
        try:
            _os_lock(handle)
        except OSError as error:
            handle.close()
            if _contended(error):
                raise CaptureLockError(ALREADY_RUNNING, "another capture holds the archive lock",
                                       read_owner(self.root)[1]) from None
            raise CaptureLockError(LOCK_AMBIGUOUS, "OS file locking unavailable for archive root") from None
        try:
            self._check_leftover_owner()
            now = (self.clock or (lambda: datetime.now(timezone.utc)))()
            self.owner = {"lock_id": uuid.uuid4().hex, "pid": os.getpid(), "hostname": hostname(),
                          "started_at": now.isoformat(), "purpose": self.purpose}
            atomic_write(self.owner_path, (json.dumps(self.owner, sort_keys=True) + "\n").encode("utf-8"))
        except BaseException:
            _os_unlock(handle)
            handle.close()
            raise
        self.handle = handle
        return self

    def _check_leftover_owner(self):
        state, owner = read_owner(self.root)
        if state == "NONE":
            return
        if state == "UNREADABLE":
            raise CaptureLockError(LOCK_AMBIGUOUS, "unreadable lock owner file; inspect locks/ manually")
        if owner["hostname"] != hostname():
            raise CaptureLockError(LOCK_AMBIGUOUS, "lock owner recorded on another host", owner)
        if owner["pid"] == os.getpid() or pid_alive(owner["pid"]):
            raise CaptureLockError(LOCK_AMBIGUOUS, "recorded lock owner process is still running", owner)
        stale = lock_dir(self.root) / "stale" / f"{owner['lock_id']}.json"
        stale.parent.mkdir(exist_ok=True)
        if stale.exists():
            raise CaptureLockError(LOCK_AMBIGUOUS, "stale lock record already preserved", owner)
        os.replace(self.owner_path, stale)
        self.recovered_stale = owner

    def release(self):
        if self.handle is None:
            return
        try:
            state, owner = read_owner(self.root)
            if state == "VALID" and owner["lock_id"] == self.owner["lock_id"]:
                self.owner_path.unlink()
        finally:
            _os_unlock(self.handle)
            self.handle.close()
            self.handle = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
        return False
