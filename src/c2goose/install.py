"""Install a fully validated package. A sibling backup makes interrupted swaps recoverable."""

import errno
import os
from contextlib import contextmanager

MANIFEST = ".c2goose-manifest"


def lock_path(output):
    return output.with_name("." + output.name + ".c2goose-lock")


@contextmanager
def output_lock(output):
    # not in /tmp, other users could grab it
    lock = lock_path(output)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(lock, flags, 0o600)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise ValueError(f"{lock} is a symbolic link; remove it") from None
        raise
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            if os.fstat(fd).st_uid != os.getuid():
                raise ValueError(f"{lock} belongs to another user; remove it")
            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def owned(directory):
    """Empty, or contains exactly what its manifest lists."""
    contents = {p.name for p in directory.iterdir()}
    if not contents:
        return True
    marker = directory / MANIFEST
    return marker.is_file() and contents == set(marker.read_text().splitlines()) | {MANIFEST}


NOT_OWNED = "{} holds files c2goose did not generate; choose an empty directory"


def install(pkg, output, scratch):
    names = sorted(p.name for p in pkg.iterdir())
    (pkg / MANIFEST).write_bytes(("\n".join(names) + "\n").encode())
    previous = output.with_name("." + output.name + ".c2goose-previous")

    with output_lock(output):
        if previous.exists():
            if not owned(previous):
                raise ValueError(f"unrecognized backup at {previous}")
            if not output.exists():
                previous.rename(output)
            else:
                previous.rename(scratch / "recovered-backup")
        if output.exists():
            if not owned(output):
                raise ValueError(NOT_OWNED.format(output))
            output.rename(previous)
        try:
            pkg.rename(output)
        except OSError:
            if previous.exists():
                previous.rename(output)
            raise
        if previous.exists():
            previous.rename(scratch / "old-package")
