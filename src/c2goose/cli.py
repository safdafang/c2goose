"""Command line and verified package generation."""

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import traceback
from collections import Counter
from pathlib import Path

from clang.cindex import Index

from . import __version__, config
from .emit import write_package
from .frontend import (
    GOOSE_PRELUDE,
    INPUT_NAME,
    PRELUDE,
    WINDOWS_TARGET,
    collect,
    headers_source,
    included,
    is_windows,
    parse,
    parse_errors,
    sdk_args,
    system_args,
    toolchain_warning,
)
from .install import NOT_OWNED, install, owned
from .mapping import Bindings, ident

STATUSES = ("mapped", "shimmed", "skipped", "filtered", "ignored", "duplicate", "forward")


def comment(text):
    """text for one line of a // comment: control characters become ?."""
    return "".join(c if c.isprintable() else "?" for c in text)


def compiler(cc):
    """Split --cc into argv and the driver name (`ccache gcc` -> gcc)."""
    argv = shlex.split(cc, posix=os.name != "nt")
    if os.name == "nt":
        argv = [w[1:-1] if len(w) > 1 and w[0] == w[-1] == '"' else w for w in argv]
    if not argv:
        raise ValueError("--cc names no compiler")
    words = [w for w in argv if not w.startswith("-") and not (os.name == "nt" and w[0] == "/")]
    return argv, Path(words[-1] if words else argv[0]).stem.lower()


def is_clang(cc):
    try:
        run = subprocess.run([*cc, "--version"], capture_output=True, text=True)
    except OSError:
        return False
    return "clang" in run.stdout.lower()


def generate(headers, name, output, cfg, flags, goose, verify, rejected=None):
    if ident(name) != name:
        raise ValueError("choose a non-reserved package identifier")
    output = output.resolve()
    files = [Path(p).resolve(strict=True) for p in headers]
    if len({p.name for p in files}) != len(files):
        raise ValueError("header basenames must be distinct")
    if any(c in str(p) for p in files for c in '"\r\n'):
        raise ValueError("unsupported character in header path")
    parent = output.parent
    parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not owned(output):
        raise ValueError(NOT_OWNED.format(output))
    # parser only: anything that changes declarations must also reach the build
    for a in flags.clang_arg:
        if a[:2] in {"-D", "-U", "-I"}:
            raise ValueError(f"--clang-arg={a} would reach only the parser; pass it as {a[:2]}")

    def compiler_args(includes, after=()):
        args = [
            "-x",
            "c",
            "-std=c11",
            *["-I" + s for s in includes],
            *["-idirafter" + s for s in after],
            *["-D" + d for d in flags.defines],
            *flags.clang_arg,
            *system_args(flags.target, flags.resource_dir, flags.clang_arg),
        ]
        return args + (["--target=" + flags.target] if flags.target else [])

    index = Index.create()
    chosen = {d.partition("=")[0] for d in flags.defines}
    if "_WIN32_WINNT" not in chosen and is_windows(index, compiler_args([])):
        flags = argparse.Namespace(**{**vars(flags), "defines": [*flags.defines, WINDOWS_TARGET]})
    # header dirs go after system dirs so a local stddef.h can't shadow the real one
    user_dirs = list(dict.fromkeys(str(Path(p).resolve()) for p in flags.includes))
    header_dirs = [d for d in dict.fromkeys(str(p.parent) for p in files) if d not in user_dirs]

    def parses(after):
        unit = Path(INPUT_NAME).resolve()
        source = headers_source(files)
        return not parse_errors(index, unit, compiler_args(user_dirs, after), source)[1]

    if parses([]):
        header_dirs = []
    for d in list(header_dirs):
        if parses([x for x in header_dirs if x != d]):
            header_dirs.remove(d)
    args = compiler_args(user_dirs, header_dirs)
    include_dirs = user_dirs + header_dirs
    b = Bindings(name, cfg)
    b.rejected = rejected or {}
    build = cfg.get("build", {})
    wrappers = cfg.get("wrappers", [])
    helper = "\n".join(
        "static inline " + w["signature"] + " { " + w["body"] + " }" for w in wrappers
    )
    seen = collect(index, files, args, helper, b)
    version = subprocess.check_output([goose, "version"], text=True).strip()
    hashes = ", ".join(
        f"{p.name} sha256:{hashlib.sha256(p.read_bytes()).hexdigest()}" for p in files
    )
    target = flags.target or sysconfig.get_platform()
    # lines end in ')' so a trailing backslash can't splice the next line
    banner = f"// c2goose {__version__} ({comment(version)}, {comment(target)})\n"
    banner += f"// {comment(hashes)}\n"
    with tempfile.TemporaryDirectory(dir=parent) as scratch:
        tmp = Path(scratch)
        # staged at the same depth as output so relative includes stay valid
        pkg = Path(tempfile.mkdtemp(dir=parent, prefix="." + output.name + "."))
        try:
            owners = write_package(
                pkg, output, files, include_dirs, flags, build, banner, helper, b
            )
            subprocess.run([goose, "format", str(pkg / (name + ".goose"))], check=True)
            # extern signatures force goose to emit full record definitions
            anchors = "\n".join(
                f"extern fn layout_{i}(p: {name}::{r}&);" for i, r in enumerate(b.records.values())
            )
            probe = tmp / "probe.goose"
            source = Path(os.path.relpath(pkg, tmp)).as_posix()
            probe.write_text(
                f'import {name} from "{source}";\n'
                + anchors
                + "\nexport fn c2g_layout() {}\nfn main() {}\n",
                encoding="utf-8",
            )
            subprocess.run([goose, "check", str(probe)], check=True)
            emitted = tmp / "probe.c"
            subprocess.run(
                [goose, "-o", str(emitted), "--header", str(tmp / "probe.h"), str(probe)],
                check=True,
            )
            text = emitted.read_text(encoding="utf-8").replace("\r\n", "\n")
            head = text[: text.find("\n#include")]
            if not all(block in head for block in GOOSE_PRELUDE):
                raise RuntimeError(
                    "this Goose starts its C with another prelude than c2goose expects; "
                    "update c2goose's GOOSE_PRELUDE"
                )
            layout = tmp / "layout.c"
            layout.write_text(
                PRELUDE + '#include "probe.h"\n#include "layout_check.c"\n', encoding="utf-8"
            )
            try:
                parse(index, layout, args + ["-I" + str(pkg)])
            except ValueError as e:
                failed = {
                    r: "Goose-emitted layout differs from the target C record"
                    for r in b.records.values()
                    if re.search(r"\b" + re.escape(r) + r" layout\b", str(e))
                }
                if not failed or set(failed) <= b.rejected.keys():
                    raise
                return generate(
                    headers, name, output, cfg, flags, goose, verify, b.rejected | failed
                )
            # drop declarations whose adapter doesn't compile and regenerate
            unit, errors = parse_errors(
                index, pkg / "adapter.c", compiler_args(include_dirs) + ["-ferror-limit=0"]
            )
            if errors:
                failed = {}
                for d in errors:
                    where = d.location.file
                    in_package = os.path.realpath(os.path.dirname(where.name)) if where else ""
                    if in_package == os.path.realpath(pkg):
                        owner = owners.get(Path(where.name).name, {}).get(d.location.line)
                        if owner and owner not in b.rejected:
                            failed.setdefault(owner, "adapter does not compile: " + d.spelling)
                if not failed:
                    raise ValueError("\n".join(str(d) for d in errors[:12]))
                return generate(
                    headers, name, output, cfg, flags, goose, verify, b.rejected | failed
                )
            ours = {os.path.realpath(p) for p in pkg.iterdir()}
            differ = sorted((included(unit) - ours) ^ seen)
            if differ:
                raise ValueError(
                    "the build's include path finds other headers than generation did ("
                    + ", ".join(differ[:6])
                    + "); pass the include directories with -I"
                )
            if verify:
                cc, driver = compiler(flags.cc)
                host = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")

                def build_flags(key):
                    return build.get(key, []) + build.get(key + "_" + host, [])

                check = layout
                if driver in {"cl", "clang-cl"}:
                    opts = [
                        "/nologo",
                        "/std:c11",
                        "/c",
                        str(check),
                        "/Fo" + str(tmp / "check.obj"),
                        *build_flags("c_flags_msvc"),
                    ]
                    opts += ["/I" + s for s in include_dirs + [str(pkg)]] + [
                        "/D" + s for s in flags.defines
                    ]
                else:
                    clang = is_clang(cc)
                    opts = [
                        "-std=c11",
                        *(flags.clang_arg if clang else []),
                        *build_flags("c_flags_cc"),
                        *["-I" + p for p in include_dirs],
                        *["-D" + s for s in flags.defines],
                    ]
                    if flags.target and clang:
                        opts.append("--target=" + flags.target)
                    elif flags.target:
                        machine = subprocess.check_output([*cc, "-dumpmachine"], text=True)
                        if machine.strip() != flags.target:
                            raise ValueError(
                                f"--verify: {flags.cc} builds for {machine.strip()}, not "
                                f"{flags.target}; pass a clang or a {flags.target} cross "
                                "compiler as --cc"
                            )
                    opts.extend(sdk_args(flags.target, flags.clang_arg if clang else ()))
                    opts += [
                        "-I" + str(pkg),
                        "-c",
                        str(check),
                        "-o",
                        str(tmp / "check.o"),
                    ]
                subprocess.run([*cc, *opts], check=True)
            install(pkg, output, tmp)
        finally:
            if pkg.exists():
                shutil.rmtree(pkg)
    return b.report


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Generate target-specific Goose bindings and verify their layouts."
    )
    ap.add_argument("--version", action="version", version=f"c2goose {__version__}")
    ap.add_argument("headers", nargs="+")
    ap.add_argument("--name", required=True)
    ap.add_argument("-o", "--output", type=Path, required=True)
    ap.add_argument("-I", dest="includes", action="append", default=[])
    ap.add_argument("-D", dest="defines", action="append", default=[])
    ap.add_argument("--target")
    ap.add_argument("--clang-arg", action="append", default=[])
    ap.add_argument(
        "--resource-dir",
        help="clang resource directory whose include/ holds the builtin headers "
        "(default: from clang-<libclang major> or clang on PATH)",
    )
    ap.add_argument("--config", type=Path)
    ap.add_argument("--goose", default="goose")
    ap.add_argument(
        "--verify",
        action="store_true",
        help="also compile the layout probe into a native object",
    )
    ap.add_argument("--cc", default=os.environ.get("CC", "cl" if os.name == "nt" else "cc"))
    a = ap.parse_args(argv)
    try:
        cfg = json.loads(a.config.read_text(encoding="utf-8")) if a.config else {}
        config.validate(cfg)
        problem = toolchain_warning(a.resource_dir)
        if problem:
            print(f"c2goose: warning: {problem}", file=sys.stderr)
        report = generate(a.headers, a.name, a.output, cfg, a, a.goose, a.verify)
        for warning in config.unmatched(cfg, report):
            print(f"c2goose: warning: {warning}", file=sys.stderr)
    except (
        ValueError,
        OSError,
        RuntimeError,
        subprocess.CalledProcessError,
        KeyError,
    ) as e:
        ap.exit(1, f"c2goose: {e}\n")
    except Exception:
        traceback.print_exc()
        ap.exit(2, "c2goose: internal error; please report it with the traceback above\n")
    counts = Counter(row["status"] for row in report)
    summary = ", ".join(f"{counts[s]} {s}" for s in STATUSES if counts[s])
    print(f"{a.output}: {summary} (see report.json)")
    return 0
