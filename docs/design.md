# Design

c2goose turns a real C translation unit into a raw, target-specific Goose package. This file records the
decisions and the reasons for them; the README describes the result.

## Parsing: libclang, from Python

The layout of a record is a property of the compiler and the target, not of the header text. Clang reports
canonical types, bit offsets, enum values and the folded value of any constant expression for the exact
target, preprocessor state and SDK the real build uses. Tree-sitter and pycparser would need a second ABI
oracle. `clang -ast-dump=json` and `-fdump-record-layouts` would tie the tool to two unstable text formats and
to an installed clang binary.

Python runs libclang through its maintained bindings, and the `libclang` wheel bundles the library on all
three platforms, so installing the tool is one `pip install`. A few entry points the bindings do not wrap
(`clang_Cursor_Evaluate`, `clang_Cursor_isAnonymousRecordDecl`) are called through ctypes in `clangx.py`.

Writing the tool in Goose would be good dogfooding, but Goose cannot do it yet:

- Its standard library has no subprocesses. c2goose runs `goose format`, `goose check` and the C compiler.
- A C function may not call back into Goose during a call, and libclang walks the AST through callbacks.

The first step is done. c2goose binds all of libclang's C API, and `examples/libclang.goose` parses C from
Goose through a small C visitor (an e2e case on every platform). A Goose frontend can follow once Goose has
subprocesses. The generated packages do not depend on Python.

## One package per target

Goose records need concrete offsets, and Goose has no declaration-level target conditional. Sidecar keys can
vary by platform, but declarations cannot. A package therefore describes one target and SDK. The adapter
re-asserts the sizes of `long`, `void *`, `wchar_t` and `size_t`, so a package built for the wrong target stops
at compile time instead of corrupting memory. Sizes alone agree across LP64 targets, so it also pins the
architecture, OS family and byte order (before any include, so the error is the first one), the signedness of
`char` and `wchar_t`, and the value of every bound integer macro and enum constant. The last also catches a
build whose defines differ from the ones the package was generated with.

## Same preprocessor state everywhere

Generation, the layout probe and the package build must see the same declarations. Goose's generated C
defines `_DEFAULT_SOURCE` on non-Windows targets before any include. Without it, glibc renames members such as
`struct tm`'s `tm_gmtoff`. On Windows it defines `_WIN32_WINNT` as `0x0600` (Vista) unless it is already set,
and `_CRT_SECURE_NO_WARNINGS`. c2goose therefore parses with the same prelude and writes it at the top of
`adapter.c`, and every generation checks that Goose still emits exactly these blocks. For a Windows target
c2goose also defines `_WIN32_WINNT=0x0A00`, the SDK's own default, in the parse arguments and `c_defines`,
unless `-D` already sets it. Without that, generation and the adapter would see the default SDK while the
layout probe, which starts with Goose's prelude, saw the Vista one, and records such as
`CREATEFILE2_EXTENDED_PARAMETERS` would exist in one and not the other. The collecting translation unit includes `<stddef.h>`, `<stdint.h>` and `<string.h>` before the
vendor headers, exactly as `adapter.h` does, so configured wrappers compile identically in both places.

The same goes for which files are read. `adapter.h` and `layout_check.c` include each named header by its
path relative to the package. A quoted include is looked up from the including file first, so this cannot pick
up another file with the same name. The package is staged beside the output directory, at the same depth, so
these paths hold before and after it is installed. A header's directory is searched only when the header
includes a sibling with `<>`: Goose passes `c_include` as `-I`, ahead of the system directories, and a
`stddef.h` or `signal.h` beside a header would replace the standard one. After generation, `adapter.c` is
parsed the way Goose builds it, and generation stops if it includes any file other than those that were bound.

## Adapters for every function

Every function is called through a C adapter with fixed-width parameters, even ones Goose could bind
directly. That one rule covers several cases:

- `long` and enums get their target width.
- `_Bool` crosses as a byte.
- A by-value record crosses as a reference to packed bytes and is `memcpy`'d into an aligned C local.
- `static inline` functions get a linkable symbol for the JIT's symbol table.
- A function that a same-named function-like macro shadows is still reachable, as `(name)(...)`.

The adapter header is guarded so that the vendor headers and SDK reach only the native translation unit,
never TinyCC.

Adapter code shares the vendor's preprocessor, so nothing in it may be a name a header could define. The
parameters and locals are `c2g_a0`, `c2g_v0` and `c2g_r`, and each adapter's static inline helper is
`c2gi_{ns}_{g}_g{len(ns)}`, a name no Goose declaration can produce. The exported adapter is
`c2g_{ns}_{g}_g{len(ns)}`: like Goose's own mangling, the namespace length keeps package `a_b`'s `c` apart
from package `a`'s `b_c` in one program. A member whose name is also a macro, as with
glibc's `#define sa_handler __sigaction_handler.sa_handler`, is used between `#pragma push_macro`, `#undef` and
`#pragma pop_macro`, which clang, gcc, MSVC and TinyCC all accept. A const member gets a getter and no setter.

Pointer parameters default to address tokens, except byte pointers, which default to a borrowed byte
reference. `params` selects a copying mode (`in`/`out`/`inout`, through an aligned temporary) or `ref`. `ref`
passes Goose's own storage, as Goose's documentation does for `T&`. It is the right mode when the library keeps
the address or compares it, as zlib does with `z_stream`. c2goose does not guess ownership, nullability or
lengths from C.

Goose storage has no alignment: structs are packed, and in practice a variable is 4-byte aligned. A `ref`
pointer is therefore formally misaligned for most C types. Checking every one would make `ref` unusable for
any record holding a pointer, `z_stream` included. So the adapter checks only types aligned to more than 8
bytes, where compilers emit aligned SIMD moves that fault on x86-64 and arm64. There it aborts with a message
that names the function and parameter, and the report warns at generation time. Copying instead is not an
option, because `ref` is chosen for the address itself.

## Records

Clang's field offsets place every member, and gaps become `pad n`. Members that Goose cannot name are given
storage plus accessors:

- A union becomes a `u8[N]` blob.
- An anonymous union member becomes a blob at its offset.
- A run of bit-fields becomes a blob covering its storage bytes.
- C11 anonymous struct members are lifted into the parent, as C itself does.

A blob is named `bits`, `anon` or `bytes`, with `_` appended until it differs from every member name in the
record, so a member of that name keeps it wherever it sits.

The accessors copy the record into a real C object and use the member by name, so the compiler applies its own
bit-field and union rules. Unnamed records in named fields become `Parent_field` records. Their checks are
written relative to the named root with `offsetof(root, path.member)`, and their accessors copy the bytes into
a root object at `offsetof(root, path)`. MSVC's `offsetof` is not a constant expression through an array
subscript, so a member of an unnamed array element is checked against Clang's offset, with `sizeof` still
checked by the C compiler. Flexible array members are omitted and reported.

## Verification

The probe imports the package and names each record in an extern signature, so Goose defines every type in its
C. Goose's `--header` carries those definitions over `<stdint.h>` alone. That header, after the shared prelude, is compiled
with the original headers and `layout_check.c`, which asserts the size of each record and the offset and size
of each field against the C declaration. The program's C is not part of it: its `<stdio.h>`, `<stdlib.h>` and
`<math.h>` never meet the vendor headers in a real build, and a header with its own `static` `fdim` would
otherwise fail there. A record that fails is rejected with a diagnostic,
generation reruns without it, and declarations that depend on it are reported. `adapter.c` is then compiled
the way Goose builds it. Every line of `adapter.h` and `adapter.c` belongs to one declaration's adapter,
checks or constant, so an error there drops that declaration alone: it is reported as `skipped` with the
compiler's message, and generation reruns without it. A function the headers mark `unavailable` is one such
case. Any other compiler error stops generation before the output directory is touched. `--verify` repeats the check with the real C compiler,
which catches dialect issues that libclang alone would miss, such as MSVC's default C mode.

## Macros

Object-like macros are evaluated by the compiler, not pattern-matched. For each candidate, c2goose declares
`__typeof__((M))` in a probe translation unit. Then:

- an integer, float, pointer or string macro gets a static initialized from `(M)`;
- a record macro gets a static initialized from the compound literal.

`clang_Cursor_Evaluate` folds each one. A broken macro such as `#define X struct {` can derail the parser into the
following probes, so an error only makes a probe a suspect. Suspects are probed again on their own, a probe
missing from the top level counts as a suspect, and errors that cannot be attributed are isolated by
bisection. Only subsets that parse cleanly are trusted, so one broken macro never takes its neighbours down.
Bisection costs a parse per split, so a body whose brackets do not nest (`struct {`, `1) + (2`) is rejected
before probing, unless it names another macro whose expansion could balance it. Function-like macros, macros that are not expressions and non-constant expressions are reported.
So is a macro whose tokens reach `__FILE__`, `__LINE__`, `__COUNTER__`, `__DATE__`, `__TIME__` or a similar
builtin, through any macro the unit defines: in a probe it would fold to the probe's path and line or the day
of generation. As a fallback, probes fail on date and time macros (`-Werror=date-time`), and a string that
names the probe file is refused.
Empty definitions are reported as `ignored`.

## Callbacks and variadics

Goose cannot produce a C function pointer, and on Goose master a C function may no longer call back into
Goose during the call. So a callback parameter is an address token, and callbacks are written in C:

- `wrappers` define them;
- `addresses` exposes `NAME_address()` to pass them;
- a Goose buffer or record can travel as the callback's user data.

Variadic functions and `va_list` parameters get fixed-signature wrappers.

## Scope

c2goose produces the raw layer. An idiomatic layer, with slices, `ffi::cstr`, namespacing by prefix and error
conversion, depends on each library's conventions. It is better written by hand on top of a reviewed raw
package.
