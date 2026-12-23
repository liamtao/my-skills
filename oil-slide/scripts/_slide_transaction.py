"""Crash recovery for physical slide order changes. No dependencies outside the stdlib."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sys
from uuid import uuid4

_STAGE = re.compile(r"\.order-[0-9a-f]{32}")
_OWNER = ".oil-slide-transaction"
_TARGET = re.compile(
    r"web/(?:index\.html|theme\.json|slides/[^/]+\.(?:html?|json))|notes/speaker-notes\.md|"
    r"assets/reference/(?:(?:_archive/[0-9a-f]{32}/)?s\d+|deck-\d+[x×]\d+)\.png", re.I)
_ARCHIVE = re.compile(r"assets/reference/_archive(?:/[0-9a-f]{32})?")


def safe(root, rel):
    path = root
    if Path(rel).is_absolute() or ".." in Path(rel).parts or "\\" in str(rel):
        raise ValueError(f"Unsafe transaction path: {rel}")
    for part in Path(rel).parts:
        path /= part
        if path.is_symlink():
            raise ValueError(f"Refusing symlink: {path}")
    return path


@contextmanager
def _lock(root):
    # Never create lock files in a deck, even for a rejected scope.
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = wintypes.HANDLE
        name = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()
        handle = wintypes.HANDLE(kernel.CreateMutexW(None, False, "Local\\oil-slide-" + name))
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if kernel.WaitForSingleObject(handle, -1) not in (0, 0x80):
                raise OSError("Unable to acquire deck lock")
            try:
                yield
            finally:
                kernel.ReleaseMutex(handle)
        finally:
            kernel.CloseHandle(handle)
    else:
        import fcntl
        fd = os.open(root, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def _digest(file):
    if file is None or not file.exists():
        return None
    h = hashlib.sha256()
    with file.open("rb") as stream:
        for chunk in iter(lambda: stream.read(262144), b""):
            h.update(chunk)
    return h.hexdigest()


def _rollback(stage):
    journal = safe(stage, "journal.json")
    if not journal.exists():
        return  # Preparing candidates or already committed.
    root = stage.parent
    entries = json.loads(journal.read_text(encoding="utf-8"))
    restores = []
    for i, (name, before, after) in enumerate(entries["files"]):
        if not _TARGET.fullmatch(name):
            raise ValueError("Unexpected transaction target")
        target = safe(root, name)
        current = _digest(target)
        if current == before:
            continue
        backup = safe(stage, f"backup-{i}") if before is not None else None
        if current != after or _digest(backup) != before:
            raise ValueError(f"Cannot safely recover changed file: {name}")
        restores.append((target, backup))
    for target, backup in restores:
        if backup is None:
            target.unlink(missing_ok=True)
        else:
            # Never consume the only backup. A second interruption during replay
            # must be recoverable from this same journal.
            temp = stage / uuid4().hex
            shutil.copy2(backup, temp)
            os.replace(temp, target)
    for name in entries["directories"]:
        if not _ARCHIVE.fullmatch(name):
            raise ValueError("Unexpected transaction directory")
        folder = safe(root, name)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    journal.unlink()


def _stages(root):
    return [p for p in root.iterdir() if _STAGE.fullmatch(p.name) and not p.is_symlink() and p.is_dir()]


@contextmanager
def locked(root):
    with _lock(root):
        for stage in _stages(root):
            # Workspace scans can encounter unrelated directories with the same naming pattern.
            if not safe(stage, _OWNER).is_file() and not safe(stage, "journal.json").is_file():
                continue
            _rollback(stage)
            shutil.rmtree(stage)
        yield


def recover(root):
    root = Path(root).resolve()
    if root.is_dir() and _stages(root):
        with locked(root):
            pass


def recover_web(path):
    path = Path(path).resolve()
    if path.parent.name == "web" and path.name in ("index.html", "slides"):
        recover(path.parent.parent)


@contextmanager
def candidate(root):
    stage = root / (".order-" + uuid4().hex)
    stage.mkdir(mode=0o700)
    try:
        (stage / _OWNER).touch(exist_ok=False)
        yield stage
    finally:
        # If restoration itself fails, preserve the journal for the next reader.
        _rollback(stage)
        shutil.rmtree(stage)


def publish(stage, changes):
    """The journal is durable before replacement one. Its removal is the commit point."""
    root = stage.parent
    files, directories = [], set()
    for i, (dst, src) in enumerate(changes.items()):
        name = dst.relative_to(root).as_posix()
        if not _TARGET.fullmatch(name) or safe(root, name) != dst:
            raise ValueError(f"Unexpected publication path: {dst}")
        if dst.exists():
            shutil.copy2(dst, stage / f"backup-{i}")
        for parent in dst.parents:
            if parent.exists():
                break
            folder = parent.relative_to(root).as_posix()
            if not _ARCHIVE.fullmatch(folder):
                raise ValueError(f"Unexpected publication directory: {folder}")
            directories.add(folder)
        files.append((name, _digest(dst), _digest(src)))
    journal = stage / "journal.json"
    pending = stage / "journal.tmp"
    with pending.open("x", encoding="utf-8") as stream:
        json.dump({"files": files, "directories": sorted(directories, reverse=True)}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, journal)
    for dst, src in changes.items():
        if src is None:
            dst.unlink()
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.replace(dst)
    journal.unlink()


@contextmanager
def interruptible():
    """Convert termination into normal unwinding. Hard kills are handled on next access."""
    def cancel(signum, frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        raise InterruptedError("Slide management cancelled")

    previous = {sig: signal.signal(sig, cancel) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    recover(sys.argv[1])
    print(json.dumps({"ok": True}))
