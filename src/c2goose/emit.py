"""Render a Goose package, native adapters and compile-time assertions."""

import json
import os
import re
from pathlib import Path

from .frontend import ADAPTER_SUPPORT, INPUT_NAME, PRELUDE, STANDARD_INCLUDES


def relative(path, output):
    try:
        return Path(os.path.relpath(Path(path).resolve(), output)).as_posix()
    except ValueError:  # another drive on Windows
        return Path(path).resolve().as_posix()


def assemble(chunks):
    text, owners, line = [], {}, 1
    for owner, part in chunks:
        if not part:
            continue
        part += "\n"
        lines = part.count("\n")
        if owner is not None:
            owners.update((line + k, owner) for k in range(lines))
        line += lines
        text.append(part)
    return "".join(text), owners


def write_package(pkg, output, files, include_dirs, flags, build, banner, helper, b):
    name = b.ns

    def write(path, data):
        (pkg / path).write_bytes(data.encode("utf-8"))

    write(
        name + ".goose",
        banner + f"namespace {name};\n\n" + "\n".join(b.goose) + "\n",
    )
    macro = "C2G_NATIVE_" + name.upper()
    forward_tags = "\n".join(f"struct {name}_{r}_g{len(name)};" for r in b.records.values())
    includes = "\n".join('#include "' + relative(p, output) + '"' for p in files)
    header, header_owners = assemble(
        [
            (
                None,
                banner + f"#ifdef {macro}\n" + b.guard + "\n" + STANDARD_INCLUDES + includes,
            ),
            *b.native_checks,
            (None, forward_tags),
            (None, helper),
            *b.native,
            (None, "#endif"),
        ]
    )
    write("adapter.h", header)
    source, source_owners = assemble(
        [
            (
                None,
                banner + PRELUDE + f'#define {macro} 1\n#include "adapter.h"\n' + ADAPTER_SUPPORT,
            ),
            *b.forward,
        ]
    )
    write("adapter.c", source)
    write(
        "layout_check.c",
        banner
        + "/* Include after Goose emits the imported record declarations. */\n#include <stddef.h>\n"
        + includes
        + "\n"
        + "\n".join(b.checks)
        + "\n",
    )
    side = {
        "c_flags_msvc": ["/std:c11"],
        "c_headers": ["adapter.h"],
        "c_sources": ["adapter.c"],
        "c_include": [relative(p, output) for p in include_dirs],
        "c_defines": flags.defines.copy(),
    }
    for k, v in build.items():
        side.setdefault(k, []).extend(v)

    def sidecar(s):
        return "".join(f"{k} = {json.dumps(v)};\n" for k, v in sorted(s.items()) if v)

    write(name + ".build", banner + sidecar(side))
    adapter_lines = (pkg / "adapter.h").read_text(encoding="utf-8").splitlines()
    for row in b.report:
        if row["file"] == INPUT_NAME and row["kind"] == "FUNCTION_DECL":
            match = next(
                (
                    (i, line)
                    for i, line in enumerate(adapter_lines, 1)
                    if line.startswith("static inline ")
                    and re.search(r"\b" + re.escape(row["name"]) + r"\s*\(", line)
                ),
                None,
            )
            if match:
                row.update(
                    file="adapter.h",
                    line=match[0],
                    column=match[1].index(row["name"]) + 1,
                )
    write("report.json", json.dumps(b.report, indent=2, ensure_ascii=False) + "\n")
    return {"adapter.h": header_owners, "adapter.c": source_owners}
