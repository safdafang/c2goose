<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img alt="c2goose" src="docs/assets/banner-light.svg" width="720">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/safdafang/c2goose/actions/workflows/ci.yml"><img alt="ci" src="https://github.com/safdafang/c2goose/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/aardappel/goose/releases/tag/v2026.4"><img alt="goose v2026.4" src="https://img.shields.io/badge/goose-v2026.4-F28C28"></a>
  <img alt="python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-3776AB">
  <a href="LICENSE"><img alt="license" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
</p>

c2goose reads C headers and writes a [Goose](https://github.com/aardappel/goose) package for them:
`extern fn` declarations, records with explicit `pad`, constants, and C adapters for whatever Goose can't
call directly. The output is plain, formatted Goose and C that you commit. The package doesn't need c2goose,
Python or libclang afterwards.

Layouts come from Clang for your target, not from c2goose. Every generated record is then checked with
`_Static_assert`s against the C that Goose itself emits. If a record can't be proven, it goes to the report
instead of the package.

<p align="center">
  <img alt="quick start" src="docs/assets/quickstart.gif" width="800">
</p>

## Features

- Binds whole real-world headers with no allowlist: `sqlite3.h`, `zlib.h`, `raylib.h`, `raymath.h`,
  `time.h` and all of libclang's C API, tested on Linux, macOS and Windows.
- Structs, nested and unnamed records, C11 anonymous members, and unions and bit-fields (through generated
  accessors).
- `#define` constants are folded by the compiler: integers, floats, strings, pointers and compound literals.
- Typed C adapters for by-value records, `static inline` functions, asm labels, and functions shadowed by
  macros.
- Pointer parameter modes (`token`, `bytes`, `in`, `out`, `inout`, `ref`) and C callbacks passed by address.
- A source-located `report.json` lists every declaration, including the ones it couldn't bind and why.
- Output is reproducible byte for byte, and the build re-checks the target ABI.

## Install

You need Python 3.10+ and [Goose v2026.4](https://github.com/aardappel/goose/releases/tag/v2026.4) on `PATH`.

```sh
python -m pip install git+https://github.com/safdafang/c2goose
```

The `libclang` wheel comes with its own parser, so you don't need to install LLVM. You still need the
toolchain Goose builds with:

- **Windows:** an x64 Visual Studio Developer Command Prompt.
- **Linux/macOS:** a `clang` on `PATH` for builtin headers like `stddef.h`. c2goose prefers `clang-18`, the
  version of its parser. To use another Clang's headers, pass `--resource-dir`.

## Quick start

```c
// mathbox.h
typedef struct Pair { char tag; int value; } Pair;
static inline Pair twice(Pair p) { p.value *= 2; return p; }
#define LIMIT (1 << 10)
```

```sh
c2goose mathbox.h --name mathbox -o mathbox --verify
```

```goose
import mathbox from "./mathbox";

fn main() {
    let p = mathbox::Pair { tag: 1, value: 21 };
    var q = mathbox::Pair { .. };
    mathbox::twice(p, q);
    assert(q.value == 42 && mathbox::LIMIT == 1024);
}
```

```sh
goose run main.goose
```

The generated directory:

| File | Contents |
|---|---|
| `mathbox.goose` | the declarations, run through `goose format` |
| `mathbox.build` | sidecar: `c_headers`, `c_sources`, include paths, defines, libraries |
| `adapter.h`, `adapter.c` | one C adapter per function, member accessors, and ABI guards that run on every build |
| `layout_check.c` | record size and offset assertions |
| `report.json` | every declaration with its status, reason and source location |

The header comment records the c2goose and Goose versions, the target and the SHA-256 of each input header.

### Real headers

SQLite, unmodified:

```c
typedef void (*sqlite3_destructor_type)(void*);
#define SQLITE_TRANSIENT ((sqlite3_destructor_type)-1)
#define SQLITE_IOERR_READ (SQLITE_IOERR | (1<<8))
SQLITE_API int sqlite3_bind_text(sqlite3_stmt*, int, const char*, int, void(*)(void*));
```

```goose
let SQLITE_TRANSIENT: u64 = 18446744073709551615;
let SQLITE_IOERR_READ: i32 = 266;
extern fn sqlite3_bind_text(arg0: u64, arg1: i32, arg2: const u8&, arg3: i32, arg4: u64) -> i32 = "c2g_sql_sqlite3_bind_text_g3";
```

[examples/](examples) has configs and programs for zlib, SQLite, raylib, `time.h` and libclang. The libclang
one parses C from Goose: of the 1,434 declarations in `clang-c/*.h`, all but three version-string macros map.

## Report

Nothing is dropped silently. Anything c2goose can't bind ends up in `report.json` with its line number and
a reason that says what to do instead.

<p align="center">
  <img alt="report" src="docs/assets/report.gif" width="800">
</p>

| Status | Meaning |
|---|---|
| `mapped` | declared in Goose: type, record or constant |
| `shimmed` | bound through a C adapter: functions, accessors, addresses |
| `skipped` | not bound; the reason says why |
| `filtered` | excluded by `allow` / `block` |
| `ignored` | empty `#define`: include guard, feature switch, attribute macro |
| `duplicate`, `forward` | repeated declaration, or forward declaration whose definition was used |

## Usage

```
c2goose HEADER... --name NAME -o DIR [-I DIR] [-D NAME[=VALUE]] [--target TRIPLE]
        [--clang-arg ARG] [--resource-dir DIR] [--config FILE] [--verify] [--cc COMPILER]
        [--goose PATH]
```

- Every declaration in the headers you name is bound. Headers they include only supply types.
- Pass the same `-I` and `-D` as your real build. Use `--target` and `--clang-arg=--sysroot=...` to cross-generate.
- `--clang-arg` only reaches the parser, so it can't be `-D`, `-U` or `-I`. Flags the package build needs go
  in the config under `build.c_flags_cc` / `build.c_flags_msvc`.
- `adapter.h` includes headers by their path relative to the package, so keep the package where it can see them.
- `--verify` also compiles the layout check with `--cc` (default `cl` on Windows, `$CC` or `cc` elsewhere).
  Commands like `ccache gcc` or `zig cc` work. A cross-target gcc must already build for the triple.
- An existing `DIR` is replaced only after the new package passes all checks, and only if c2goose generated
  it. The lock file `.DIR.c2goose-lock` can go in `.gitignore`.

## Configuration

`--config bindings.json`. All keys are optional. c2goose validates them before parsing anything, and warns
about `rename`, `opaque` and `params` entries that match nothing.

```json
{
  "allow": ["sqlite3_.*", "SQLITE_.*"],
  "block": ["sqlite3_win32_.*", "sqlite3_unlock_notify"],
  "rename": {"sqlite3_open": "open_db"},
  "opaque": ["sqlite3"],
  "params": {
    "sqlite3_open": {"ppDb": "out"},
    "strftime": {"arg3": "in"}
  },
  "wrappers": [
    {"signature": "char *quote_text(const char *text)", "body": "return sqlite3_mprintf(\"%Q\", text);"}
  ],
  "addresses": ["copy_first"],
  "build": {"c_sources": ["../vendor/sqlite3.c"], "c_libs_linux": ["dl", "m", "pthread"]}
}
```

| Key | Meaning |
|---|---|
| `allow`, `block` | full-match regexes over C names |
| `rename` | C name to Goose name |
| `opaque` | records exposed only as `u64` handles |
| `params` | pointer parameter modes, by name or position (`arg0`, `arg1`, ...) |
| `wrappers` | C functions with a fixed signature, compiled into the adapter and bound like header functions. Use them for function-like macros, variadics and callbacks |
| `addresses` | functions exposed as `NAME_address() -> u64`, for callback parameters |
| `build` | extra sidecar lists: `c_sources`, `c_libs`, `c_flags_cc`, `c_flags_msvc`, `dylibs`, each optionally suffixed `_windows` / `_linux` / `_macos` |

### Pointer parameters

| Mode | Goose type | Adapter |
|---|---|---|
| `token` | `u64` | passes the address as is. Default for most pointers |
| `bytes` | `u8&` / `const u8&` | passes the first byte of a buffer. Default for `char *`, also allowed for `void *` |
| `in`, `out`, `inout` | `T&` / `const T&` | copies one value through an aligned C temporary |
| `ref` | `T&` / `const T&` | passes Goose storage directly, for libraries that keep the pointer (zlib's `z_stream`) |

Goose storage is packed, so `ref` can hand C a misaligned pointer. That's fine on x86-64 and arm64 up to
8-byte alignment. For over-aligned types the adapter checks the address on each call and aborts with a
message.

Callback parameters are always `token`. Goose can't make a C function pointer itself, so callbacks are
written in C through `wrappers` and passed with `NAME_address()`. See [examples/sql.json](examples/sql.json).

## Mapping

| C | Goose |
|---|---|
| integers, enums, `float`, `double`, `_Bool`, typedef chains | scalars of the target's width; `_Bool` is one byte |
| `struct`, nested struct, fixed array | fields at Clang's offsets with explicit `pad` |
| `typedef struct { ... } Name` | `struct Name` |
| unnamed record in a field | `struct Parent_field` |
| C11 anonymous member | fields lifted into the parent |
| `union`, bit-fields | `u8[N]` blob plus `get_` / `set_` accessors |
| flexible array member | omitted and reported |
| record by value | `const Rec&` argument, or a trailing `result_out: Rec&` |
| pointers, function pointers, opaque records | `u64`, or the mode from `params` |
| array parameter (`int fd[2]`) | pointer to the element |
| `#define` constant expression | `let` with the value and type Clang folds it to |
| `#define` compound literal | record constant: `let RED = Color { r: 230, g: 41, b: 55, a: 255 };` |
| `#define` using `__FILE__`, `__LINE__`, `__DATE__`, ... | reported |
| `static inline`, `dllimport`, asm labels | called through the adapter |
| function-like macro, variadic, `va_list` | reported; bind through `wrappers` |
| global variable | reported; access it through a wrapper |
| `long double`, `__int128` | reported, along with functions that use them |

## Platforms

A package describes one target. `long` is `i32` on Windows and `i64` elsewhere, and Goose has no
declaration-level target conditionals. Generate one package per target, either natively or with `--target`.
The adapter checks type sizes, `char` signedness, the architecture, the OS, byte order and every bound
integer constant on each build. A package built for the wrong target fails to compile.

On Windows c2goose binds against `_WIN32_WINNT=0x0A00` and writes that into the sidecar. To support older
versions, pass a lower `-D_WIN32_WINNT` (Goose needs at least `0x0600`).

The native part links an adapter for every bound function, so block functions your build doesn't provide.
Otherwise `goose build` fails to link. [examples/sql.json](examples/sql.json) shows this for SQLite.

## Limitations

- Callbacks are written in C. See [docs/goose-notes.md](docs/goose-notes.md) about re-entering Goose from C.
- c2goose makes a raw layer only. Slices, string conversions, prefix stripping and error handling belong in a
  hand-written module on top.
- It doesn't infer ownership, nullability or buffer lengths. You state them with `params` and `wrappers`.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). Design decisions are in [docs/design.md](docs/design.md).

```sh
python -m unittest discover -s tests
python tests/e2e.py --cache .cache/c2goose
```

## License

[Apache-2.0](LICENSE)
