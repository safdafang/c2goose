"""libclang entry points that the Python bindings do not wrap."""

import ctypes
import re
from functools import cache

from clang.cindex import Cursor, CursorKind, _CXString, conf

EVAL_INT = 1
EVAL_FLOAT = 2
EVAL_STRING = 4


@cache
def _lib():
    lib = conf.lib
    spec = {
        "clang_Cursor_Evaluate": ([Cursor], ctypes.c_void_p),
        "clang_EvalResult_getKind": ([ctypes.c_void_p], ctypes.c_int),
        "clang_EvalResult_isUnsignedInt": ([ctypes.c_void_p], ctypes.c_uint),
        "clang_EvalResult_getAsUnsigned": ([ctypes.c_void_p], ctypes.c_ulonglong),
        "clang_EvalResult_getAsLongLong": ([ctypes.c_void_p], ctypes.c_longlong),
        "clang_EvalResult_getAsDouble": ([ctypes.c_void_p], ctypes.c_double),
        "clang_EvalResult_getAsStr": ([ctypes.c_void_p], ctypes.c_char_p),
        "clang_EvalResult_dispose": ([ctypes.c_void_p], None),
        "clang_Cursor_isAnonymousRecordDecl": ([Cursor], ctypes.c_uint),
        "clang_getCursorBinaryOperatorKind": ([Cursor], ctypes.c_int),
    }
    for name, (args, result) in spec.items():
        fn = getattr(lib, name)
        fn.argtypes = args
        fn.restype = result
    return lib


@cache
def libclang_major():
    fn = conf.lib.clang_getClangVersion
    fn.argtypes = []
    fn.restype = _CXString
    text = _CXString.from_result(fn())
    m = re.search(r"version (\d+)", text)
    return int(m[1]) if m else None


def evaluate(cursor):
    """(kind, value) or None."""
    lib = _lib()
    result = lib.clang_Cursor_Evaluate(cursor)
    if not result:
        return None
    try:
        kind = lib.clang_EvalResult_getKind(result)
        if kind == EVAL_INT:
            if lib.clang_EvalResult_isUnsignedInt(result):
                return kind, lib.clang_EvalResult_getAsUnsigned(result)
            return kind, lib.clang_EvalResult_getAsLongLong(result)
        if kind == EVAL_FLOAT:
            return kind, lib.clang_EvalResult_getAsDouble(result)
        if kind == EVAL_STRING:
            return kind, lib.clang_EvalResult_getAsStr(result)
        return None
    finally:
        lib.clang_EvalResult_dispose(result)


def is_anonymous_record(cursor):
    return bool(_lib().clang_Cursor_isAnonymousRecordDecl(cursor))


BINARY_COMMA = 33  # CXBinaryOperator_Comma


def has_comma_operator(cursor):
    if cursor.kind == CursorKind.CXX_UNARY_EXPR:  # sizeof and _Alignof do not evaluate
        return False
    if (
        cursor.kind == CursorKind.BINARY_OPERATOR
        and _lib().clang_getCursorBinaryOperatorKind(cursor) == BINARY_COMMA
    ):
        return True
    return any(has_comma_operator(c) for c in cursor.get_children())
