"""Preprocess the translation unit and collect source-located declarations."""

import os
import re
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path

from clang.cindex import CursorKind as CK
from clang.cindex import TranslationUnit
from clang.cindex import TypeKind as TK

from .clangx import libclang_major
from .macros import evaluate_macros, shape
from .mapping import FUNCTION_KINDS, Unsupported, is_va_list, nameable, scalar

INPUT_NAME = "c2goose_input.c"

# must match the prelude goose puts in front of its generated C
GOOSE_PRELUDE = (
    "#ifdef _WIN32\n"
    "#ifndef _WIN32_WINNT\n"
    "#define _WIN32_WINNT 0x0600\n"
    "#elif _WIN32_WINNT < 0x0600\n"
    '#error "Goose requires Windows Vista or later (_WIN32_WINNT >= 0x0600)"\n'
    "#endif\n"
    "#endif\n",
    "#ifndef _CRT_SECURE_NO_WARNINGS\n#define _CRT_SECURE_NO_WARNINGS 1\n#endif\n",
    "#if !defined(_WIN32) && !defined(_DEFAULT_SOURCE)\n#define _DEFAULT_SOURCE 1\n#endif\n",
)
PRELUDE = "".join(GOOSE_PRELUDE)

WINDOWS_TARGET = "_WIN32_WINNT=0x0A00"


def is_windows(index, args):
    tu = index.parse(
        INPUT_NAME,
        args=args,
        unsaved_files=[(INPUT_NAME, "#ifdef _WIN32\nint c2goose_windows;\n#endif\n")],
    )
    return any(c.spelling == "c2goose_windows" for c in tu.cursor.get_children())


STANDARD_INCLUDES = "#include <stddef.h>\n#include <stdint.h>\n#include <string.h>\n"

LATE_INCLUDES = "#include <stdio.h>\n#include <stdlib.h>\n"
ADAPTER_SUPPORT = LATE_INCLUDES + (
    "static inline void c2g_check_aligned(const void *p, size_t align, const char *fn,\n"
    "                                     const char *param) {\n"
    "    if ((uintptr_t)p % align == 0) return;\n"
    '    fprintf(stderr, "%s: %s at %p is not aligned to %u bytes, as C requires for its "\n'
    '            "type. Goose storage is packed and does not guarantee that. Unless the "\n'
    '            "library keeps the address, pass it with an in, out or inout mode, which "\n'
    '            "copies it.\\n", fn, param, p, (unsigned)align);\n'
    "    abort();\n"
    "}\n"
)
ABI_SIZES = ["long", "void *", "wchar_t", "size_t"]
ABI_SIGNEDNESS = ["char", "wchar_t"]
PLATFORM = {
    "x86_64": "defined(__x86_64__) || defined(_M_X64)",
    "aarch64": "defined(__aarch64__) || defined(_M_ARM64)",
    "i386": "defined(__i386__) || defined(_M_IX86)",
    "arm": "defined(__arm__) || defined(_M_ARM)",
    "riscv": "defined(__riscv)",
    "powerpc64": "defined(__powerpc64__)",
    "big_endian": "defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_BIG_ENDIAN__",
    "windows": "defined(_WIN32)",
    "apple": "defined(__APPLE__)",
    "linux": "defined(__linux__)",
}
ABI_PROBE = (
    "#include <stddef.h>\n"
    + "".join(f"typedef {t} c2goose_abi_{i};\n" for i, t in enumerate(ABI_SIZES))
    + "".join(
        f"typedef char c2goose_sign_{i}[(({t})-1 < 0) ? 1 : 2];\n"
        for i, t in enumerate(ABI_SIGNEDNESS)
    )
    + "".join(f"#if {test}\ntypedef int c2goose_def_{k};\n#endif\n" for k, test in PLATFORM.items())
)


def c_integer(value):
    return f"{value}ULL" if value >= 0 else f"({value + 1}LL - 1)"


def constant_check(name, value):
    return f'_Static_assert(({name}) == {c_integer(value)}, "constant {name} changed");'


def abi_checks(nodes):
    checks, facts = [], set()
    for n in nodes:
        kind, _, key = n.spelling.partition("_")[2].partition("_")
        if n.kind != CK.TYPEDEF_DECL or not n.spelling.startswith("c2goose_"):
            continue
        if kind == "abi":
            t = ABI_SIZES[int(key)]
            checks.append(
                f'_Static_assert(sizeof({t}) == {n.type.get_size()}, "target ABI changed: {t}");'
            )
        elif kind == "sign":
            t = ABI_SIGNEDNESS[int(key)]
            signed = int(n.type.get_size() == 1)
            checks.append(
                f'_Static_assert((({t})-1 < 0) == {signed}, "target ABI changed: {t} signedness");'
            )
        elif kind == "def":
            facts.add(key)
    wrong = " \\\n    || ".join(
        ("!" if k in facts else "") + f"({test})" for k, test in PLATFORM.items()
    )
    described = " ".join(k for k in PLATFORM if k in facts) or "an unrecognized platform"
    guard = f'#if {wrong}\n#error "target ABI changed: package generated for {described}"\n#endif'
    return checks, guard


NOT_DECLARATIONS = {CK.MACRO_INSTANTIATION, CK.INCLUSION_DIRECTIVE}
RECORD_KINDS = (CK.STRUCT_DECL, CK.UNION_DECL)
TAG_KINDS = (CK.STRUCT_DECL, CK.UNION_DECL, CK.ENUM_DECL)


def nested_tags(rec):
    # C gives tags declared inside a struct file scope
    for c in rec.get_children():
        if c.kind == CK.ENUM_DECL:
            yield c
        elif c.kind in RECORD_KINDS:
            yield from nested_tags(c)
            if nameable(c.type) is not None:
                yield c


def file_scope(n):
    if n.kind not in RECORD_KINDS or nameable(n.type) is not None:
        yield n
    if n.kind in TAG_KINDS:
        for c in n.get_children():
            if c.kind in TAG_KINDS or c.kind == CK.ENUM_CONSTANT_DECL:
                yield from file_scope(c)


def parse_errors(index, path, args, source=None, detailed=False):
    tu = index.parse(
        str(path),
        args=args,
        unsaved_files=[(str(path), source)] if source is not None else [],
        options=TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD if detailed else 0,
    )
    return tu, [d for d in tu.diagnostics if d.severity >= d.Error]


def parse(index, path, args, source=None, detailed=False):
    tu, errors = parse_errors(index, path, args, source, detailed)
    if errors:
        raise ValueError("\n".join(str(d) for d in errors[:12]))
    return tu


@cache
def _host_clang():
    # the libclang wheel has no builtin headers (stddef.h etc), borrow them
    major = libclang_major()
    for exe in ([f"clang-{major}"] if major else []) + ["clang"]:
        path = shutil.which(exe)
        if not path:
            continue
        version = subprocess.run([path, "--version"], capture_output=True, text=True).stdout
        resource = subprocess.check_output([path, "-print-resource-dir"], text=True).strip()
        m = re.search(r"(Apple )?clang version (\d+)", version)
        # apple clang has its own version numbers
        if m and not m[1] and major and int(m[2]) != major:
            return resource, (
                f"builtin headers come from {path} (clang {m[2]}) but the parser is "
                f"libclang {major}; install clang-{major} or pass --resource-dir"
            )
        return resource, None
    return None, (
        "no clang on PATH, so builtin headers such as stddef.h are missing; "
        f"install clang-{major or ''} or pass --resource-dir"
    )


def sdk_args(target=None, clang_args=()):
    if sys.platform != "darwin":
        return []
    if target and not re.search(r"-apple-(darwin|macos)", target):
        return []
    if any(a.startswith(("-isysroot", "--sysroot")) for a in clang_args):
        return []
    sdk = (
        os.environ.get("SDKROOT")
        or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
    )
    return ["-isysroot", sdk]


def system_args(target=None, resource_dir=None, clang_args=()):
    args = sdk_args(target, clang_args)
    if resource_dir is None and os.name != "nt":
        resource_dir = _host_clang()[0]
    if resource_dir:
        args.extend(["-isystem", str(Path(resource_dir) / "include")])
    return args


def toolchain_warning(resource_dir=None):
    if resource_dir is not None or os.name == "nt":
        return None
    return _host_clang()[1]


def headers_source(files):
    return (
        PRELUDE
        + STANDARD_INCLUDES
        + "\n".join('#include "' + p.as_posix() + '"' for p in files)
        + "\n"
    )


def included(tu):
    return {os.path.realpath(i.include.name) for i in tu.get_includes()}


def collect(index, files, args, helper, b):
    cfg = b.cfg
    source = headers_source(files)
    unit = Path(INPUT_NAME).resolve()
    tu = parse(index, unit, args, source + helper + "\n" + ABI_PROBE + LATE_INCLUDES, True)
    file_set = set(files) | {unit}

    def located(n):
        return n.location.file and Path(n.location.file.name).resolve() in file_set

    nodes = [
        top for top in tu.cursor.get_children() if top.kind not in NOT_DECLARATIONS and located(top)
    ]
    checks, b.guard = abi_checks(n for n in nodes if Path(n.location.file.name) == unit)
    b.native_checks.extend((None, c) for c in checks)
    definitions = {c.spelling: c for c in tu.cursor.get_children() if c.kind == CK.MACRO_DEFINITION}
    b.macros = set(definitions)
    tops = [n for n in nodes if Path(n.location.file.name) != unit or n.kind == CK.FUNCTION_DECL]
    nodes = []
    for top in tops:
        if top.kind in RECORD_KINDS and top.is_definition():
            nodes.extend(nested_tags(top))
        nodes.append(top)

    allow = [re.compile(p) for p in cfg.get("allow", [".*"])]
    block = [re.compile(p) for p in cfg.get("block", [])]

    def selected(name):
        return any(r.fullmatch(name) for r in allow) and not any(r.fullmatch(name) for r in block)

    macros = {}
    for n in nodes:
        if n.kind == CK.MACRO_DEFINITION:
            macros[n.spelling] = n
    candidates = {name: n for name, n in macros.items() if selected(name) and shape(n) is None}
    values = evaluate_macros(index, parse_errors, unit, args, source, candidates, definitions)

    wanted = set(cfg.get("addresses", []))
    for n in nodes:
        if n.kind == CK.FUNCTION_DECL and n.spelling in wanted and n.spelling not in b.addressed:
            try:
                b.address(n)
            except Unsupported as e:
                b.note(n, "skipped", str(e))
    missing = wanted - b.addressed
    if missing:
        raise ValueError("addresses name unknown functions: " + ", ".join(sorted(missing)))

    seen = set()

    def visit(n):
        if n.kind == CK.MACRO_DEFINITION:
            if macros[n.spelling] is not n:
                b.note(n, "duplicate", "redefined later; the final definition is used")
                return
            problem = shape(n)
            if problem == "empty definition":
                b.note(n, "ignored", "empty definition: include guard, feature switch or attribute")
                return
            if problem:
                raise Unsupported(problem)
            result = values[n.spelling]
            if isinstance(result, Unsupported):
                raise result
            g = b.name(n.spelling)
            rec = b.record(result.record) if result.record else ""
            b.claim(g, n.spelling)
            b.goose.append(result.decl.format(g=g, rec=rec))
            if result.integer is not None:
                b.native_checks.append((g, constant_check(n.spelling, result.integer)))
            b.note(n, "mapped", result.reason)
            return
        key = (n.kind, n.get_usr() or n.spelling)
        if key in seen:
            b.note(n, "duplicate", "previous declaration or definition covers this name")
            return
        if (
            n.kind in (CK.STRUCT_DECL, CK.UNION_DECL)
            and not n.is_definition()
            and n.get_definition()
        ):
            b.note(n, "forward", "definition available")
            return
        seen.add(key)
        if n.kind == CK.ENUM_DECL and n.is_anonymous():
            b.note(n, "mapped", "anonymous enum; constants reported individually")
            return
        if n.kind == CK.FUNCTION_DECL:
            b.function(n)
            return
        if n.kind == CK.VAR_DECL:
            raise Unsupported("global variable; read or write it through a wrapper")
        if n.kind in (CK.STRUCT_DECL, CK.UNION_DECL):
            if n.is_definition() and n.spelling not in cfg.get("opaque", []):
                b.record(n)
                return
            g = b.name(n.spelling)
            out = f"type {g} = u64;"
            reason = "opaque address token"
        elif n.kind == CK.TYPEDEF_DECL:
            g = b.name(n.spelling)
            if is_va_list(n.underlying_typedef_type):
                raise Unsupported("va_list type; configure a fixed wrapper")
            t = n.underlying_typedef_type.get_canonical()
            decl = t.get_declaration()
            if t.kind == TK.RECORD and (
                not decl.get_definition() or decl.spelling in cfg.get("opaque", [])
            ):
                val = "u64"
            elif t.kind == TK.RECORD and decl.spelling in ("", n.spelling):
                # typedef struct { ... } Name;
                b.record(decl)
                b.note(n, "mapped", "names the record")
                return
            elif t.kind in FUNCTION_KINDS:
                raise Unsupported("function type; pointers to it are address tokens")
            else:
                val = b.field_type(t)
            if g == val or (
                g in b.claims and t.kind in (TK.RECORD, TK.ENUM) and decl.spelling == n.spelling
            ):
                b.note(n, "mapped", "same name as record")
                return
            out = f"type {g} = {val};"
            reason = "canonical ABI type" if t.kind != TK.POINTER else "pointer as address bits"
        elif n.kind == CK.ENUM_DECL:
            g = b.name(n.spelling)
            out = f"type {g} = {scalar(n.enum_type)};"
            reason = "enum underlying type"
        elif n.kind == CK.ENUM_CONSTANT_DECL:
            g = b.name(n.spelling)
            out = f"let {g}: {scalar(n.semantic_parent.enum_type)} = {n.enum_value};"
            reason = "compiler-evaluated enum value"
        else:
            raise Unsupported("unsupported C declaration: " + n.kind.name)
        b.claim(g, n.get_usr() or n.spelling)
        b.goose.append(out)
        if n.kind == CK.ENUM_CONSTANT_DECL and n.spelling not in b.macros:
            b.native_checks.append((g, constant_check(n.spelling, n.enum_value)))
        b.note(n, "mapped", reason)

    for top in nodes:
        group = [top]
        if top.kind == CK.ENUM_DECL:
            group.extend(top.get_children())
        for n in group:
            if (
                n.kind == CK.FUNCTION_DECL
                and n.spelling in b.addressed
                and not selected(n.spelling)
            ):
                continue
            if not selected(n.spelling):
                b.note(n, "filtered", "allow/block configuration")
                continue
            try:
                visit(n)
            except Unsupported as e:
                b.note(n, "skipped", str(e))

    for top in tops:
        if top.kind == CK.MACRO_DEFINITION:
            continue
        for n in file_scope(top):
            if n.get_usr() and n.get_usr() not in b.noted:
                b.note(n, "skipped", "internal: declaration not visited; please report")
    return included(tu)
