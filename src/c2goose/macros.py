"""Evaluate object-like macros with the target compiler's constant folder."""

import math
import struct
from pathlib import Path
from typing import NamedTuple

from clang.cindex import CursorKind as CK
from clang.cindex import TypeKind as TK

from .clangx import EVAL_FLOAT, EVAL_INT, EVAL_STRING, evaluate, has_comma_operator
from .mapping import Unsupported, ident, scalar

LIMITS = {
    "i8": (-(1 << 7), 1 << 7),
    "i16": (-(1 << 15), 1 << 15),
    "i32": (-(1 << 31), 1 << 31),
    "i64": (-(1 << 63), 1 << 63),
    "u8": (0, 1 << 8),
    "u16": (0, 1 << 16),
    "u32": (0, 1 << 32),
    "u64": (0, 1 << 64),
}
BYTE_KINDS = (TK.CHAR_S, TK.CHAR_U, TK.SCHAR, TK.UCHAR)
SITE_MACROS = {
    "__FILE__", "__LINE__", "__COUNTER__", "__BASE_FILE__", "__FILE_NAME__",
    "__INCLUDE_LEVEL__", "__DATE__", "__TIME__", "__TIMESTAMP__",
}  # fmt: skip


def site_dependent(names, definitions):
    memo = {}

    def reaches(name, stack):
        if name in SITE_MACROS:
            return True
        if name in memo:
            return memo[name]
        n = definitions.get(name)
        if n is None or name in stack:
            return False
        stack.add(name)
        body = list(n.get_tokens())[1:]
        found = any(reaches(t.spelling, stack) for t in body if t.kind.name == "IDENTIFIER")
        stack.discard(name)
        memo[name] = found
        return found

    return {name for name in names if reaches(name, set())}


OPENERS = {"(", "[", "{"}
CLOSERS = {")": "(", "]": "[", "}": "{"}


def misnested(n, definitions):
    stack, broken = [], False
    for t in list(n.get_tokens())[1:]:
        if t.kind.name == "IDENTIFIER" and t.spelling in definitions:
            return False
        if t.spelling in OPENERS:
            stack.append(t.spelling)
        elif t.spelling in CLOSERS and (not stack or stack.pop() != CLOSERS[t.spelling]):
            broken = True  # keep scanning: a macro name later still clears it
    return broken or bool(stack)


class Constant(NamedTuple):
    decl: str
    reason: str
    record: object = None
    integer: int | None = None


def shape(n):
    tokens = list(n.get_tokens())
    if (
        len(tokens) > 1
        and tokens[1].spelling == "("
        and tokens[0].extent.end.offset == tokens[1].extent.start.offset
    ):
        return "function-like macro; configure a typed wrapper"
    if len(tokens) < 2:
        return "empty definition"
    return None


def goose_string(data):
    out = []
    for byte in data:
        ch = chr(byte)
        if ch in '"\\':
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif 32 <= byte < 127:
            out.append(ch)
        else:
            out.append(f"\\x{byte:02x}")
    return '"' + "".join(out) + '"'


def goose_float(value, width):
    if not math.isfinite(value):
        raise Unsupported("infinite or NaN float constant")
    text = repr(value)
    if width == 32:
        # shortest decimal that round-trips through f32
        packed = struct.pack("<f", value)
        for digits in range(1, 18):
            candidate = f"{value:.{digits}g}"
            try:
                same = struct.pack("<f", float(candidate)) == packed
            except OverflowError:  # near FLT_MAX a short candidate rounds past it
                continue
            if same:
                text = candidate
                break
    mantissa, _, exponent = text.partition("e")
    if "." not in mantissa:
        mantissa += ".0"
    return mantissa + ("e" + exponent.lstrip("+") if exponent else "")


def record_fields(t):
    decl = t.get_declaration()
    if decl.kind != CK.STRUCT_DECL:
        return Unsupported("union constant")
    fields = list(t.get_fields())
    for f in fields:
        if not f.spelling or f.is_bitfield():
            return Unsupported("record constant with unnamed or bit-field members")
        try:
            scalar(f.type)
        except Unsupported:
            return Unsupported("record constant with non-scalar members")
    return fields


def record_constant(t, cursor):
    def init_list(c):
        if c.kind == CK.INIT_LIST_EXPR:
            return c
        for child in c.get_children():
            found = init_list(child)
            if found:
                return found
        return None

    fields = record_fields(t)
    found = init_list(cursor) if cursor else None
    values = list(found.get_children()) if found else []
    if any(c.kind == CK.MEMBER_REF for v in values for c in v.get_children()):
        return Unsupported("designated initializers are not supported; list every member in order")
    if len(values) != len(fields):
        return Unsupported("record constant needs one positional value per member")
    parts = []
    for f, v in zip(fields, values, strict=True):
        folded = evaluate(v)
        g = scalar(f.type)
        if folded is None:
            return Unsupported("record member is not a constant expression")
        kind, value = folded
        if g in ("f32", "f64"):
            literal = goose_float(float(value), int(g[1:]))
        elif g == "bool":
            literal = "true" if value else "false"
        elif kind == EVAL_INT and LIMITS[g][0] <= value < LIMITS[g][1]:
            literal = str(value)
        else:
            return Unsupported(f"record member {f.spelling} does not fit {g}")
        parts.append(f"{ident(f.spelling)}: {literal}")
    return Constant(
        "let {g} = {rec} {{ " + ", ".join(parts) + " }};",
        "record constant",
        t.get_declaration(),
    )


def _probe(index, parse_errors, unit, args, prefix, lines, suffix):
    """Returns ([(tu, names)], kept, rejected). Bisects when errors can't be attributed."""
    prefix_errors = parse_errors(index, unit, args, prefix)[1]
    if prefix_errors:
        raise ValueError("\n".join(str(d) for d in prefix_errors[:12]))
    strict = args + ["-Werror=date-time"]
    if parse_errors(index, unit, strict, prefix)[1]:
        strict = args

    def attempt(subset):
        source = prefix
        owner = {}
        for name in subset:
            first = source.count("\n") + 1
            for k in range(3):
                owner[first + k] = name
            source += f"#ifdef {name}\n{lines[name][1]}\n#endif\n"
        tu, errors = parse_errors(index, unit, strict + ["-ferror-limit=0"], source)
        if not errors:
            return tu, set(), False
        bad, unattributed = set(), False
        for d in errors:
            loc = d.location
            if loc.file and loc.file.name == str(unit) and loc.line in owner:
                bad.add(owner[loc.line])
            else:
                unattributed = True
        # swallowed by a broken neighbour, no error of its own
        top = {c.spelling for c in tu.cursor.get_children()}
        bad.update(n for n in subset if lines[n][0] + suffix not in top)
        return tu, bad, unattributed

    groups, kept, rejected = [], [], []
    work = [list(lines)]
    while work:
        subset = work.pop()
        suspects = []
        while subset:
            tu, bad, unattributed = attempt(subset)
            if not bad and not unattributed:
                groups.append((tu, subset))
                kept.extend(subset)
                break
            if len(subset) == 1:
                rejected.extend(subset)
                break
            if bad and len(bad) < len(subset):
                suspects.extend(n for n in subset if n in bad)
                subset = [n for n in subset if n not in bad]
                continue
            half = len(subset) // 2
            work += [subset[half:], subset[:half]]
            break
        if suspects:
            work.append(suspects)
    return groups, kept, rejected


def evaluate_macros(index, parse_errors, unit, args, prefix, candidates, definitions):
    results = {}
    for name in site_dependent(candidates, definitions):
        results[name] = Unsupported(
            "depends on where or when it expands (__FILE__, __LINE__, __DATE__ and the like)"
        )
    for name, n in candidates.items():
        if name not in results and misnested(n, definitions):
            results[name] = Unsupported("brackets do not nest; not an expression")
    candidates = [name for name in candidates if name not in results]
    keys = {name: f"c2goose_m{i}" for i, name in enumerate(candidates)}
    type_lines = {
        name: (keys[name], f"static __typeof__(({name})) *{keys[name]}_t;") for name in candidates
    }
    groups, kept, rejected = _probe(index, parse_errors, unit, args, prefix, type_lines, "_t")
    for name in rejected:
        results[name] = Unsupported("does not expand to an expression")
    types = {}
    for tu, names in groups:
        wanted = {keys[n] + "_t": n for n in names}
        for c in tu.cursor.get_children():
            if c.spelling in wanted:
                types[wanted[c.spelling]] = c.type.get_pointee().get_canonical()

    value_lines = {}
    for name in kept:
        t = types.get(name)
        if t is None:
            results[name] = Unsupported("undefined by the end of the translation unit")
            continue
        key = keys[name] + "_v"
        k = keys[name]
        if t.kind == TK.POINTER:
            value_lines[name] = (
                k,
                f"static const unsigned long long {key} = "
                f"(unsigned long long)(__UINTPTR_TYPE__)({name});",
            )
        elif t.kind == TK.CONSTANTARRAY and t.element_type.get_canonical().kind in BYTE_KINDS:
            value_lines[name] = (k, f"static const char {key}[] = {name};")
        elif t.kind in (TK.FUNCTIONPROTO, TK.FUNCTIONNOPROTO):
            results[name] = Unsupported("names a function; bind the function instead")
        elif t.kind == TK.RECORD:
            problem = record_fields(t)
            if isinstance(problem, Unsupported):
                results[name] = problem
                continue
            value_lines[name] = (k, f"static const __typeof__(({name})) {key} = {name};")
        else:
            try:
                scalar(t)
            except Unsupported as e:
                results[name] = Unsupported(f"constant of {e}")
                continue
            value_lines[name] = (k, f"static const __typeof__(({name})) {key} = ({name});")
    # keep groups alive, cursors point into them
    groups, kept, rejected = _probe(index, parse_errors, unit, args, prefix, value_lines, "_v")
    for name in rejected:
        results[name] = Unsupported("not a constant expression")
    cursors = {}
    for tu, names in groups:
        wanted = {keys[n] + "_v": n for n in names}
        for c in tu.cursor.get_children():
            if c.spelling in wanted:
                cursors[wanted[c.spelling]] = c

    def constant(name):
        t = types[name]
        if name in cursors and has_comma_operator(cursors[name]):
            raise Unsupported("comma operator or list; not a single constant")
        if t.kind == TK.RECORD:
            result = record_constant(t, cursors.get(name))
            if isinstance(result, Unsupported):
                raise result
            return result
        folded = evaluate(cursors[name]) if name in cursors else None
        if folded is None:
            raise Unsupported("not a constant expression")
        kind, value = folded
        if t.kind == TK.POINTER:
            return Constant(f"let {{g}}: u64 = {value};", "pointer constant as an address token")
        if kind == EVAL_STRING:
            if Path(unit).name.encode() in value:
                raise Unsupported("depends on where it expands; names the probe file")
            if len(value) != t.element_count - 1:
                raise Unsupported("string contains a NUL byte")
            text = goose_string(value).replace("{", "{{").replace("}", "}}")
            return Constant(f"let {{g}} = {text};", "string constant")
        if kind == EVAL_FLOAT:
            g = scalar(t)
            return Constant(
                f"let {{g}}: {g} = {goose_float(value, int(g[1:]))};",
                "compiler-evaluated constant",
            )
        if kind == EVAL_INT:
            g = scalar(t)
            if g == "bool":
                literal = "true" if value else "false"
            else:
                lo, hi = LIMITS[g]
                if not lo <= value < hi:
                    raise Unsupported(f"value {value} does not fit {g}")
                literal = str(value)
            return Constant(
                f"let {{g}}: {g} = {literal};", "compiler-evaluated constant", integer=value
            )
        raise Unsupported("not a constant expression")

    for name in kept:
        try:
            results[name] = constant(name)
        except Unsupported as e:
            results[name] = e
        except Exception as e:  # one odd macro must not take the package down
            results[name] = Unsupported(
                f"internal error ({type(e).__name__}: {e}); please report it"
            )
    return results
