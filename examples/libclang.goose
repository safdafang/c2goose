import libclang from "./libclang";
import ffi;

// A C parser in Goose: libclang through generated bindings. The visitor is a C
// callback from the config, handed to clang_visitChildren by address.
fn text(s: libclang::CXString&) -> u8[>..] {
    let t = ffi::cstr(libclang::clang_getCString(s));
    libclang::clang_disposeString(s);
    return t;
}

fn main() {
    let index = libclang::clang_createIndex(0, 0);
    let path = "libclang_input.h\0";
    // options is `unsigned`; CXTranslationUnit_None is u32 under the SysV ABI but i32
    // under MSVC, so the portable spelling of "no options" is a literal.
    let tu = libclang::clang_parseTranslationUnit(index, path[0], 0, 0, 0, 0, 0);
    assert(tu != 0);

    var root = libclang::CXCursor { .. };
    libclang::clang_getTranslationUnitCursor(tu, root);
    libclang::reset_children();
    libclang::clang_visitChildren(root, libclang::collect_child_address(), 0);
    assert(libclang::child_count() == 3);

    var cursor = libclang::CXCursor { .. };
    var s = libclang::CXString { .. };
    libclang::child_at(0, cursor);
    assert(libclang::clang_getCursorKind(cursor) == libclang::CXCursor_StructDecl);
    libclang::clang_getCursorSpelling(cursor, s);
    assert(text(s) == "Point");
    libclang::child_at(2, cursor);
    assert(libclang::clang_getCursorKind(cursor) == libclang::CXCursor_FunctionDecl);
    libclang::clang_getCursorSpelling(cursor, s);
    assert(text(s) == "area");

    for i in 0..libclang::child_count() {
        libclang::child_at(i, cursor);
        libclang::clang_getCursorKindSpelling(libclang::clang_getCursorKind(cursor), s);
        let kind = text(s);
        libclang::clang_getCursorSpelling(cursor, s);
        print(kind, " ", text(s));
    }
    libclang::clang_disposeTranslationUnit(tu);
    libclang::clang_disposeIndex(index);
}
