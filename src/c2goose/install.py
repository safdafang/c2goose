"""Install a fully validated package. A sibling backup makes interrupted swaps recoverable."""

import errno
import os
from contextlib import contextmanager

MANIFEST = ".c2goose-manifest"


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
