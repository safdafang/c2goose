"""Map Clang's canonical types to explicit Goose declarations and a native ABI."""

import re
from pathlib import Path

from clang.cindex import CursorKind as CK
from clang.cindex import TypeKind as TK

from .clangx import is_anonymous_record


class Unsupported(ValueError):
    pass


RESERVED = {
    "namespace", "import", "from", "as", "fn", "extern", "export", "type",
    "struct", "enum", "pad", "const", "let", "var", "return", "if", "else",
    "for", "in", "while", "break", "continue", "match", "case", "default",
    "true", "false", "bool", "void", "i8", "i16", "i32", "i64", "u8", "u16",
    "u32", "u64", "f32", "f64", "varint", "static", "simd", "recursive",
    "reusable", "loop", "block", "guard", "defer", "null", "self", "outlive",
    "thread_fn", "new", "and", "or", "is",
}  # fmt: skip

FUNCTION_KINDS = (TK.FUNCTIONPROTO, TK.FUNCTIONNOPROTO)
BYTE_KINDS = (TK.CHAR_S, TK.CHAR_U, TK.UCHAR, TK.SCHAR)
def ident(s):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", s):
        raise Unsupported(f"no portable identifier for {s!r}")
    return s + "_c" if s in RESERVED else s


def scalar(t):
    t = t.get_canonical()
    k = t.kind
    if k == TK.ENUM:
        return scalar(t.get_declaration().enum_type)
    if k == TK.BOOL:
        return "bool"
    if k in (TK.FLOAT, TK.DOUBLE):
        return f"f{8 * t.get_size()}"
    signed = {TK.CHAR_S, TK.SCHAR, TK.SHORT, TK.INT, TK.LONG, TK.LONGLONG}
    unsigned = {TK.CHAR_U, TK.UCHAR, TK.USHORT, TK.UINT, TK.ULONG, TK.ULONGLONG}
    if k in signed | unsigned and t.get_size() in (1, 2, 4, 8):
        return ("i" if k in signed else "u") + str(8 * t.get_size())
    raise Unsupported(f"unsupported scalar {t.spelling}")


def ctype(g):
    if g in ("bool", "f32", "f64"):
        return {"bool": "uint8_t", "f32": "float", "f64": "double"}[g]
    return ("u" if g.startswith("u") else "") + "int" + g[1:] + "_t"


