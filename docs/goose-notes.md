# Notes on Goose's C interop

These are rough edges found while building and testing c2goose, kept so that they can be raised upstream.
They were checked against the Goose v2026.4 release (runtime dce889723a23) and the docs on Goose master at
f31704f. Nothing has been filed upstream.

## Background

- [Issue 223](https://github.com/aardappel/goose/issues/223), [PR 224](https://github.com/aardappel/goose/pull/224)
  and [PR 235](https://github.com/aardappel/goose/pull/235) explain why header parsing stays outside the
  compiler. The maintainer agreed that a separate tool could be useful. c2goose needs no language change, and
  its CLI could become a `goose c-import` verb.
- [Issue 4](https://github.com/aardappel/goose/issues/4) explains when Goose emits C declarations for its
  types. The layout probe names every record in an extern signature, so that even unused types are emitted.

## Observations

- **Feature macros differ between Goose's C and a plain parse.** Goose's emitted C defines `_DEFAULT_SOURCE`
  on non-Windows targets before its includes. Under glibc, that renames `struct tm`'s `__tm_gmtoff` and
  `__tm_zone` to `tm_gmtoff` and `tm_zone`. Any tool that reads headers for Goose must parse with the same
  prelude. Documenting the prelude would help binding authors.
- **Re-entrant callbacks.** Goose v2026.4 lets C call a Goose `export fn` while C code that Goose called is
  still running. c2goose's trampoline test relies on this. The reference on master now calls that re-entry a
  run-time error, which leaves callbacks written in C as the only supported option for callback-driven
  libraries. A supported way to pass a Goose function as a C callback would remove most hand-written adapters.
- **The JIT loads all of a package's native part.** `goose run` builds the package into a shared library and
  loads it eagerly. One adapter that references a symbol absent from the linked sources makes the whole package
  fail to load, even if the program never calls it. SQLite's optional APIs trigger this. Binding authors have
  to block such declarations.
- **`c_headers` order.** The header is inserted after Goose's type declarations, and package include paths and
  defines apply only to native sources. The adapter header is guarded, so the vendor SDK never reaches TinyCC.
- **Packed records.** A record with `pad` crosses only by reference, and Goose storage has no alignment
  guarantee. Adapters copy records through aligned C locals unless `ref` is requested. Goose bool is
  `uint8_t`, so `_Bool` crosses as a byte.
- **Enum types vary by ABI.** An enum with no negative values has an unsigned underlying type under the SysV
  ABI and `int` under MSVC. Clang gives an enum containing `0xffffffffU` a signed type and the value -1 under
  MSVC. c2goose types constants by their enum, so they match enum-typed parameters on each target. A flag
  constant passed to an `unsigned` parameter (libclang's `CXTranslationUnit_None`) is `u32` on Linux and
  macOS but `i32` on Windows. Goose has no implicit conversion between the two, so portable code converts
  explicitly.
- **MSVC's `offsetof` through an array subscript** (`offsetof(T, a[0].m)`) is not a constant expression
  (C2057), although Clang and GCC accept it. Generated checks avoid it.
- **MSVC needs `/std:c11`** for `_Static_assert`. Parsing the assertions with libclang alone would miss the
  default MSVC C dialect. The sidecar sets `c_flags_msvc = ["/std:c11"]`.
- **Integer and string constants.** Goose has no raw byte-string literal for arbitrary bytes, but `\xNN`
  covers every byte, so every C string constant without an embedded NUL maps.

## Comparison with hand-written bindings

Four declarations regenerated from [gfx_api.h](https://github.com/aardappel/goose_gfx/blob/8ee6375b65d6c76e162c5d24ba915d3ecb759cf3/src/gfx/gfx_api.h)
match [gfx.goose](https://github.com/aardappel/goose_gfx/blob/8ee6375b65d6c76e162c5d24ba915d3ecb759cf3/gfx.goose)
after renaming. `native_window`, `native_display` and `native_kind` have the same types. The raw return of
`open_headless` is `u8` where the hand-written binding says `bool`. The C declaration does not carry that
information, which is the line between the raw layer and a hand-written idiomatic one. The
[Box3D binding](https://github.com/aardappel/goose_physics/blob/805ad8698593e2f7fb05d7b3f62d8cf75b6e435f/physics.goose)
similarly gives handles domain-specific types.
