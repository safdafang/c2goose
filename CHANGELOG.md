# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/).

## Unreleased

## 0.1.0

First release.

- Generates a Goose package from C headers: declarations, sidecar, C adapters, layout checks and a
  source-located report of every declaration.
- Record layouts come from Clang for the chosen target and are verified against the C that Goose emits,
  optionally with the real C compiler (`--verify`).
- Records: explicit padding, nested and unnamed records (including array elements), C11 anonymous members,
  and unions and bit-fields as storage blobs with generated accessors, also inside unnamed nested records.
  Flexible array members are omitted and reported.
- Constants: enums, and object-like macros of any integer, float, string or pointer constant expression,
  folded by the compiler. Compound-literal macros become record constants. A malformed macro is isolated
  without taking the macros around it down.
- Functions: one typed adapter per function. By-value records are copied through aligned locals. Pointer
  modes are `token`, `bytes`, `in`, `out`, `inout` and `ref`. Callback parameters are address tokens, and
  `addresses` exposes C callbacks to pass to them.
- Configuration: allow and block lists, renames, opaque records, parameter modes by name or position,
  fixed-signature C wrappers, and sidecar build lists.
- End-to-end tests bind the whole of zlib, SQLite, raylib, raymath, the platform's `time.h` and libclang's
  C API, and run programs against them on Linux, macOS and Windows. The libclang program parses C from Goose.
