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
