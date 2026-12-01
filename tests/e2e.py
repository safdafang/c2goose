"""End-to-end: bind real headers and run programs against them.

usage: python tests/e2e.py --cache DIR [--dest DIR] [--goose PATH] [case ...]
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from clang.cindex import Index

from c2goose.frontend import system_args

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
URLS = {
    "zlib.tar.gz": (
        "https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz",
        "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23",
    ),
    "sqlite.zip": (
        "https://www.sqlite.org/2025/sqlite-amalgamation-3500400.zip",
        "1d3049dd0f830a025a53105fc79fd2ab9431aea99e137809d064d8ee8356b032",
    ),
    "raylib.h": (
        "https://raw.githubusercontent.com/raysan5/raylib/5.5/src/raylib.h",
        "afb287ecd313de61e0000921375190b7e1cc35cd381ad6caf914489473a3c871",
    ),
    "raymath.h": (
        "https://raw.githubusercontent.com/raysan5/raylib/5.5/src/raymath.h",
        "9fa884cf6b6a4701bc13a7000d6e303a9f2db3695d6b45d4b20ff6e18b971d31",
    ),
}
LLVM_TAG = "llvmorg-18.1.1"  # the version of the libclang wheel c2goose depends on
CLANG_C = {
    "BuildSystem.h": "86499535ba7be756f76a2afdbe9249aed6ee85229c76832fd5db17480d7f1bf2",
    "CXCompilationDatabase.h": "38207d300ba333f08ef0c4eb75d265e2a85b0dff2376d1687a73f81e6cab4b76",
    "CXDiagnostic.h": "38ebaab016fd4faf9df6d2fc0c7e8dfffd8ae1740ae9126c077063a453b90afe",
    "CXErrorCode.h": "fbcc4225b3dd36e6cb1a90d26472522ccd9fe3d78e65b99d820181c9a624539b",
    "CXFile.h": "5c23551b7a08863501c992bda30d4fcc1b928a6881eca693a82f17b11a739e3c",
    "CXSourceLocation.h": "e7933d26e763a579dddbd3bf20955433909ee24181206b2be0961d4179ac7eb9",
    "CXString.h": "f71944bf92e5dedc1541aa9bc741f32bfa2e4e9700c0fd283380f3eb1c1b7b66",
    "Documentation.h": "5f61b503f4956ca0e5b3ef36149e12ebc13a411fbb2e69ce3e05948fc6a4775c",
    "ExternC.h": "d64d9d58750dc7d240a8c35b3192d8801672200f3df3d6417695ae5e59c12cbc",
    "FatalErrorHandler.h": "f84ef434fbb6b57c65a56ae1de62cc606f39ea90ebf4482dbdca1d1d9c18a51f",
    "Index.h": "15bcd5f87222fcdedb9e29668597ddf427f7de447a255858a9c7be4ce2145186",
    "Platform.h": "db1d532d5337b1e9087dcfd8fcec2e37fa257c362a26174c57fda2ae4a5e58aa",
    "Rewrite.h": "3ce45b1fd6f750376e4d23d29455de087f69043e8c14db50ca80a9c68d7fb8c1",
}
for _name, _digest in CLANG_C.items():
    URLS["clang-c/" + _name] = (
        f"https://raw.githubusercontent.com/llvm/llvm-project/{LLVM_TAG}/clang/include/clang-c/{_name}",
        _digest,
    )
ZLIB_SOURCES = [
    "adler32", "compress", "crc32", "deflate", "gzclose", "gzlib", "gzread",
    "gzwrite", "infback", "inffast", "inflate", "inftrees", "trees", "uncompr", "zutil",
]  # fmt: skip
CASES = {
    "z": (["zlib.tar.gz"], True),
    "sql": (["sqlite.zip"], True),
    "ray": (["raymath.h"], True),
    "rayapi": (["raylib.h"], False),
    "calendar": ([], True),
    "libclang": (["clang-c/" + n for n in CLANG_C], True),
}


def fetch(names, cache, vendor):
    vendor.mkdir(exist_ok=True)
    for name in names:
        url, expected = URLS[name]
        path = cache / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            for attempt in range(3):
                try:
                    with urlopen(url, timeout=90) as src:
                        data = src.read()
                except OSError:
                    data = b""
                if hashlib.sha256(data).hexdigest() == expected:
                    path.write_bytes(data)
                    break
                time.sleep(5 * (attempt + 1))
            else:
                raise ValueError(f"could not download {url} with the expected digest")
        if name.endswith(".gz"):
            with tarfile.open(path) as archive:
                for f in archive.getmembers():
                    p = Path(f.name)
                    if len(p.parts) == 2 and f.isfile() and p.suffix in {".c", ".h"}:
                        (vendor / p.name).write_bytes(archive.extractfile(f).read())
        elif name.endswith(".zip"):
            with ZipFile(path) as archive:
                for f in ("sqlite3.c", "sqlite3.h"):
                    (vendor / f).write_bytes(archive.read("sqlite-amalgamation-3500400/" + f))
        else:
            (vendor / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, vendor / name)


def host_time_h():
    unit = Index.create().parse(
        "clock_probe.c", args=system_args(), unsaved_files=[("clock_probe.c", "#include <time.h>")]
    )
    found = [
        next(i.include.name for i in unit.get_includes() if Path(i.include.name).name == "time.h")
    ]
    # newer macOS SDKs declare these in _time.h
    for c in unit.cursor.get_children():
        if c.kind.name == "FUNCTION_DECL" and c.spelling in ("time", "strftime"):
            found.append(c.location.file.name)
    return [Path(p) for p in dict.fromkeys(os.path.realpath(p) for p in found)]


def run(*args, env=None, cwd=None):
    subprocess.run(list(map(str, args)), check=True, env=env, cwd=cwd)


def libclang_env(root):
    import clang

    native = Path(clang.__file__).parent / "native"
    env = dict(os.environ)

    def prepend(key, value):
        env[key] = str(value) + os.pathsep + env[key] if env.get(key) else str(value)

    if os.name == "nt":
        # wheel ships only the dll, make an import lib
        dll = native / "libclang.dll"
        dump = subprocess.run(
            ["dumpbin", "/nologo", "/exports", str(dll)], check=True, capture_output=True, text=True
        ).stdout
        exports = [
            line.split()[-1]
            for line in dump.splitlines()
            if len(line.split()) == 4 and line.split()[0].isdigit()
        ]
        definition = root / "libclang.def"
        definition.write_text("LIBRARY libclang\nEXPORTS\n" + "\n".join(exports) + "\n")
        run("lib", "/nologo", "/machine:x64", f"/def:{definition}", f"/out:{root / 'libclang.lib'}")
        prepend("LIB", root)
        prepend("PATH", native)
    elif sys.platform == "darwin":
        prepend("LIBRARY_PATH", native)
        prepend("DYLD_LIBRARY_PATH", native)
    else:
        # wheel file name doesn't match its SONAME
        libdir = root / "lib"
        libdir.mkdir(exist_ok=True)
        dynamic = subprocess.run(
            ["readelf", "-d", str(native / "libclang.so")],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        names = {"libclang.so"} | set(re.findall(r"Library soname: \[([^\]]+)\]", dynamic))
        for name in names:
            link = libdir / name
            if not link.exists():
                link.symlink_to(native / "libclang.so")
        prepend("LIBRARY_PATH", libdir)
        prepend("LD_LIBRARY_PATH", libdir)
    return env


def run_case(case, cache, root, goose):
    fixtures, runnable = CASES[case]
    root.mkdir(parents=True, exist_ok=True)
    vendor = root / "vendor"
    fetch(fixtures, cache, vendor)
    cfg = json.loads((EXAMPLES / (case + ".json")).read_text())
    build = cfg.setdefault("build", {})
    extra = []
    if case == "z":
        headers = [vendor / "zlib.h", vendor / "zconf.h"]
        build["c_sources"] = ["../vendor/" + n + ".c" for n in ZLIB_SOURCES]
        if os.name != "nt":
            extra = ["-DZ_HAVE_UNISTD_H"]
    elif case == "sql":
        headers = [vendor / "sqlite3.h"]
        build["c_sources"] = ["../vendor/sqlite3.c"]
        build["c_libs_linux"] = ["dl", "m", "pthread"]
    elif case == "ray":
        headers = [vendor / "raymath.h"]
        extra = ["-DRAYMATH_STATIC_INLINE"]
        build["c_libs_linux"] = ["m"]
    elif case == "rayapi":
        headers = [vendor / "raylib.h"]
    elif case == "libclang":
        # not exported by libclang.dll
        skip = ("ExternC.h", "Platform.h", "FatalErrorHandler.h")
        headers = [vendor / "clang-c" / n for n in CLANG_C if n not in skip]
        extra = ["-I", vendor]
        shutil.copyfile(EXAMPLES / "libclang_input.h", root / "libclang_input.h")
    else:
        headers = host_time_h()
        if os.name != "nt":
            extra = ["-D_POSIX_C_SOURCE=200809L", "-D_DARWIN_C_SOURCE"]
    config = root / "config.json"
    config.write_text(json.dumps(cfg))

    package = root / case
    run(sys.executable, "-m", "c2goose", *headers, "--config", config, "--name", case,
        "-o", package, "--verify", "--goose", goose, *extra)  # fmt: skip
    report = json.loads((package / "report.json").read_text(encoding="utf-8"))
    kinds = {r["kind"] for r in report}
    if kinds & {"MACRO_INSTANTIATION", "INCLUSION_DIRECTIVE"}:
        raise AssertionError("report lists preprocessing records")

    app = root / "main.goose"
    shutil.copyfile(EXAMPLES / (case + ".goose"), app)
    env = libclang_env(root) if case == "libclang" else None
    run(goose, "check", app)
    if runnable:
        run(goose, "run", app, env=env, cwd=root)
        binary = root / ("demo.exe" if os.name == "nt" else "demo")
        run(goose, "build", app, "-o", binary, env=env, cwd=root)
        run(binary, env=env, cwd=root)
    print(f"{case} passed", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--dest", type=Path)
    ap.add_argument("--goose", default="goose")
    ap.add_argument("cases", nargs="*", choices=[[], *CASES], default=[])
    a = ap.parse_args()
    a.cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = (a.dest or Path(tmp)).resolve()
        for case in a.cases or CASES:
            run_case(case, a.cache, root / case, a.goose)


if __name__ == "__main__":
    main()
