"""Mapping regression tests. Run with: python -m unittest discover -s tests -v"""

import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from clang.cindex import Index

from c2goose import cli, frontend
from c2goose.frontend import PRELUDE, parse, sdk_args, system_args
from c2goose.install import output_lock
from c2goose.macros import goose_float, goose_string
from c2goose.mapping import scalar

HEADER = r"""
#ifndef FIXTURE_API_H
#define FIXTURE_API_H
#include <stdint.h>
#include <stddef.h>
#include <stdarg.h>
#define COUNT 17UL
#define BASE 10
#define SHIFTED (BASE | (1 << 8))
#define NEGATIVE (-5)
#define RATIO 1.25f
#define PRODUCT (RATIO * 2)
#define HALF .5f
#define WHOLE 2.
#define LABEL "sample"
#define ESCAPED "tab\there"
#define BRACED "{x}"
#define TIMES2(x) ((x)*2)
#define REMOVED 42
#undef REMOVED
#define STORAGE extern
#define OPEN_STRUCT struct {
#define AFTER_STRUCT 8
#define TERNARY 1 ?
#define AFTER_TERNARY 10
#define HALF_OPEN (1
#define CLOSED HALF_OPEN)
#define CROSSED 1) + (2
#define WHITE_ARGS 255, 255, 128
#define COMMA_EXPR (1, 2)
#define NESTED_LIST WHITE_ARGS
#define STRING_LIST "a", "b"
#define ORIGINS ((Pair){ 'o', -1, 'k' }, (Pair){ 'p', 0, 'q' })
#define UNEVALUATED sizeof((1, 2))
#ifndef TUNABLE
#define TUNABLE 3
#endif
typedef uint16_t Word;
typedef Word Word2;
typedef struct Handle Handle;
typedef struct Pair { char first; int32_t next; char tail; } Pair;
typedef struct Nested { Pair p; Word slots[4]; } Nested;
#define ORIGIN ((Pair){ 'o', -1, 'k' })
typedef void (*Notify)(int);
#define TRANSIENT ((Notify)-1)
typedef struct Stored { Notify cb; const void *address; } Stored;
typedef struct { int a; float b; } Anon;
typedef union Either { float x; int y; } Either;
struct Bits { unsigned flag:2; unsigned :0; unsigned wide:7; int after; };
struct Flex { int n; char bytes[]; };
struct WithAnon {
    struct { int value; } named;
    struct { int x; };
    union { float f; int i; };
};
struct Counter { int n; };
struct Deep {
    int id;
    struct { unsigned lo:4, hi:4; union { float f; int i; } u; } inner;
    struct { short a; unsigned flag:1; } cells[2];
};
static inline int deep_sum(const struct Deep *d) {
    return d->id + d->inner.lo + d->inner.hi + d->inner.u.i + d->cells[1].flag + d->cells[1].a;
}
struct Token {
    enum { TOK_INT = 1, TOK_STR = 2 } type;
    enum TokFlags { TF_NONE = 0, TF_HEX = 16 } flags;
    struct Span { int start, len; } *span;
    struct { enum { TOK_DEEP = 3 } d; } inner;
    struct Later *later;
};
static inline int span_len(struct Span *s) { return s->len; }
typedef va_list my_va_list;
typedef my_va_list my_va_list2;
struct HoldsVa { int n; va_list ap; };
static inline int after_va(int x) { return x; }
#include <float.h>
#define BIGGEST_F FLT_MAX
#define LOWEST_F (-FLT_MAX)
/* A member named like a macro, as glibc's struct sigaction and sa_handler. */
struct Sig { union { void (*handler)(int); int flags; } impl; };
#define handler impl.handler
static inline int sig_set(const struct Sig *s) { return s->handler != 0; }
static inline int twin(int x) { return x + 1; }
static inline int twin_inline(int x) { return x + 2; }
typedef void *(*my_malloc_func)(size_t size);
static inline void get_memory_functions(my_malloc_func *malloc_func) { *malloc_func = 0; }
struct CB { const unsigned flag : 1; unsigned other : 3; int n; };
union CU { const int ro; float f; };
#define a0 4
#define a1 5
#define v0 6
#if defined(__clang__)
int gone(int x) __attribute__((unavailable("removed")));
#endif
typedef struct Vec4 { _Alignas(16) float v[4]; } Vec4;
static inline float vec_first(const Vec4 *p) { return p->v[0]; }
enum Values { NEG = -9, POS = 24 };
enum Huge { BIG = 0xffffffffU };
static inline Pair bump(Pair p) { p.next++; return p; }
static inline _Bool yes(_Bool value) { return value; }
static inline size_t length(const char *p) { return p[0] != 0; }
static inline void count_up(struct Counter *c) { c->n += 1; }
static inline int same(const struct Counter *a, const struct Counter *b) { return a == b; }
extern void opaque_call(Handle *h, void **result);
extern void callback_call(Notify value);
static inline int invoke(int (*cb)(int, void *), void *ctx) { return cb(4, ctx); }
extern int many(int n, ...);
static int missing(void);
extern int ignored;
#define NOT_CONST (ignored + 1)
#ifdef _WIN32
__declspec(dllimport) int __stdcall foreign(int value);
#else
__attribute__((visibility("default"))) int foreign(int value);
#endif
/* Values of the probe, not of the header. */
#define HERE __FILE__
#define LINE_NO __LINE__
#define BUILT __DATE__
#define UNIQUE __COUNTER__
#define BUILT_LATER BUILT
#define STR_(x) #x
#define STR(x) STR_(x)
#define LINE_TEXT STR(__LINE__)
/* Array parameters are pointers to their element. */
static inline int make_pipe(int fd[2]) { fd[0] = 3; fd[1] = 4; return 0; }
static inline int count_args(int argc, char *argv[]) { (void)argv; return argc; }
static inline int first_char(const char *names[]) { return names[0][0]; }
static inline int fill(char buf[8]) { buf[0] = 'h'; buf[1] = 'i'; return 2; }
static inline int copy_pair(int pair[2]) { return pair[0]; }
typedef float vec4f[4];
static inline float vec4f_first(const vec4f v) { return v[0]; }
/* An asm label renames the symbol a call reaches, as macOS __DARWIN_ALIAS does. */
#ifdef _MSC_VER
static inline int a_asm(int x) { return 7 * x; }
#define C2G_ATTR(x)
#else
int a_asm(int x) __asm__(STR(__USER_LABEL_PREFIX__) "c2g_test_a_asm_real");
int c2g_test_a_asm_real(int x) { return 7 * x; }
#define C2G_ATTR(x) __attribute__(x)
#endif
C2G_ATTR((annotate("api"))) static inline int annotated(int x) { return x; }
C2G_ATTR((aligned(16))) static inline int aligned_fn(int x) { return x; }
/* Members named like the blobs c2goose generates, after them. */
struct Flags { unsigned a:1, b:1; unsigned bits; };
struct Flags2 { union { int i; float f; }; int anon; };
static inline unsigned flags_bits(const struct Flags *f) { return f->bits; }
#define PAIR_DESIGNATED ((Pair){ .first = 'r', .next = 1, .tail = 'd' })
#endif
"""


def generate(header, name, dest, cfg, verify=False):
    dest.parent.mkdir(parents=True, exist_ok=True)
    config = dest.parent / (name + ".json")
    config.write_text(json.dumps(cfg))
    cmd = [sys.executable, "-m", "c2goose", str(header), "--name", name]
    cmd += ["-o", str(dest), "--config", str(config)] + (["--verify"] if verify else [])
    subprocess.run(cmd, check=True)
    return cmd


def goose(*args):
    subprocess.run(["goose", *map(str, args)], check=True)


class MappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.header = cls.root / "fixture.h"
        cls.header.write_text(HEADER)
        cls.pkg = cls.root / "bind"
        cls.cfg = {
            "rename": {"length": "byte_length"},
            "params": {
                "opaque_call": {"result": "out"},
                "count_up": {"c": "ref"},
                "same": {"a": "ref", "b": "ref"},
                "deep_sum": {"d": "ref"},
                "get_memory_functions": {"malloc_func": "out"},
                "sig_set": {"s": "ref"},
                "vec_first": {"p": "ref"},
                "make_pipe": {"fd": "ref"},
                "copy_pair": {"pair": "out"},
            },
            "wrappers": [
                {"signature": "int twice(int v)", "body": "return TIMES2(v);"},
                {"signature": "int triple(int v, void *ctx)", "body": "(void)ctx; return 3 * v;"},
            ],
            "addresses": ["triple"],
        }
        cls.cmd = generate(cls.header, "bind", cls.pkg, cls.cfg, verify=True)
        cls.code = re.sub(r"\s+", "", (cls.pkg / "bind.goose").read_text())
        cls.report = json.loads((cls.pkg / "report.json").read_text())

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def status(self, name):
        return [r for r in self.report if r["name"] == name]

    def test_records_and_scalars(self):
        for expected in [
            "typeWord2=u16;",
            "typeHandle=u64;",
            "pad3,next:i32",
            "tail:i8,pad3",
            "slots:u16[4]",
            "cb:u64",
            "structAnon{a:i32,b:f32,}",
            "letNEG:i32=-9;",
            "fnbyte_length(p:constu8&)",
            "fnyes(value:bool)->bool",
            "fnopaque_call(h:u64,result:u64&)",
            "fnbump(p:constPair&,result_out:Pair&)",
            "fntwice(",
            "fnforeign(",
        ]:
            with self.subTest(expected=expected):
                self.assertIn(expected, self.code)
        self.assertRegex(self.code, r"letBIG:(?:u32=4294967295|i32=-1);")

    def test_macro_constants(self):
        self.assertRegex(self.code, r"letCOUNT:u(32|64)=17;")
        for expected in [
            "letSHIFTED:i32=266;",
            "letNEGATIVE:i32=-5;",
            "letRATIO:f32=1.25;",
            "letPRODUCT:f32=2.5;",
            "letHALF:f32=0.5;",
            "letWHOLE:f64=2.0;",
            'letLABEL="sample";',
            'letESCAPED="tab\\there";',
            "letTRANSIENT:u64=18446744073709551615;",
            'letBRACED="{x}";',
            "letORIGIN=Pair{first:111,next:-1,tail:107",
        ]:
            with self.subTest(expected=expected):
                self.assertIn(expected, self.code)
        self.assertEqual(self.status("FIXTURE_API_H")[0]["status"], "ignored")
        self.assertIn("not a constant", self.status("NOT_CONST")[0]["reason"])
        self.assertIn("expression", self.status("STORAGE")[0]["reason"])

    def test_comma_macros_are_not_constants(self):
        # Parenthesized, `255, 255, 128` would fold to 128.
        for name in ["WHITE_ARGS", "COMMA_EXPR", "NESTED_LIST", "STRING_LIST", "ORIGINS"]:
            with self.subTest(name=name):
                row = self.status(name)[0]
                self.assertEqual(row["status"], "skipped")
                self.assertIn("comma", row["reason"])
        self.assertRegex(self.code, r"letUNEVALUATED:u(32|64)=4;")

    def test_output_does_not_depend_on_location(self):
        header = (
            "typedef struct { int a; } Anon;\n"
            "struct Outer { struct { int x; } in; union { int i; float f; } u; };\n"
            "enum { K1 = 1 };\n"
            "struct Arr { struct { int a; } cells[2]; };\n"
            "static inline int unnamed_arg(struct { int a; } *p) { return 0; }\n"
        )
        snapshots = []
        for sub in ["one", "two (longer)/dir"]:
            where = self.root / "where" / sub
            where.mkdir(parents=True)
            (where / "d.h").write_text(header)
            cmd = [sys.executable, "-m", "c2goose", str(where / "d.h"), "--name", "det"]
            subprocess.run(cmd + ["-o", str(where / "pkg")], check=True)
            snapshots.append({p.name: p.read_bytes() for p in (where / "pkg").iterdir()})
        self.assertEqual(snapshots[0], snapshots[1])
        report = json.loads(snapshots[0]["report.json"])
        self.assertTrue(any(r.get("anonymous") and r["name"] == "" for r in report))
        self.assertNotIn(str(self.root.name), snapshots[0]["report.json"].decode())

    def test_broken_macro_does_not_take_neighbours_down(self):
        for name in ["OPEN_STRUCT", "TERNARY"]:
            self.assertEqual(self.status(name)[0]["status"], "skipped")
        self.assertIn("letAFTER_STRUCT:i32=8;", self.code)
        self.assertIn("letAFTER_TERNARY:i32=10;", self.code)

    def test_misnested_macros_skip_the_probe(self):
        for name in ["OPEN_STRUCT", "HALF_OPEN", "CROSSED"]:
            with self.subTest(name=name):
                row = self.status(name)[0]
                self.assertEqual(row["status"], "skipped")
                self.assertIn("brackets do not nest", row["reason"])
        self.assertIn("letCLOSED:i32=1;", self.code)

    def test_unions_bitfields_and_anonymous_members(self):
        for expected in [
            "structEither{bytes:u8[4],}",
            "fnEither_get_x(rec:constEither&)->f32",
            "fnEither_set_y(rec:Either&,value:i32)",
            "structBits{bits:u8[",
            "fnBits_get_wide(rec:constBits&)->u32",
            "structFlex{n:i32,}",
            "structWithAnon_named{value:i32,}",
            "named:WithAnon_named",
            "x:i32",
            "anon:u8[4]",
            "fnWithAnon_get_f(rec:constWithAnon&)->f32",
            "fnDeep_inner_get_hi(rec:constDeep_inner&)->u32",
            "fnDeep_inner_u_set_i(rec:Deep_inner_u&,value:i32)",
            "fnDeep_cells_get_flag(rec:constDeep_cells&)->u32",
        ]:
            with self.subTest(expected=expected):
                self.assertIn(expected, self.code)
        self.assertIn("flexible member bytes omitted", self.status("Flex")[0]["reason"])

    def test_member_names_win_over_blob_names(self):
        self.assertIn("structFlags{bits_:u8[1],pad3,bits:u32,}", self.code)
        self.assertIn("anon_:u8[4],anon:i32", self.code)
        self.assertIn("fnflags_bits(f:u64)->u32", self.code)

    def test_designated_record_constant_has_an_honest_reason(self):
        (row,) = self.status("PAIR_DESIGNATED")
        self.assertEqual(row["status"], "skipped")
        self.assertIn("designated initializers are not supported", row["reason"])

    def test_tags_nested_in_records(self):
        # enums are unsigned on sysv, int on msvc
        for expected in [
            r"letTOK_STR:[iu]32=2;",
            r"letTF_HEX:[iu]32=16;",
            r"letTOK_DEEP:[iu]32=3;",
            r"typeTokFlags=[iu]32;",
            r"structSpan\{start:i32,len:i32,\}",
            r"fnspan_len\(s:u64\)",
        ]:
            with self.subTest(expected=expected):
                self.assertRegex(self.code, expected)
        for name in ["TokFlags", "Span", "TOK_INT", "TF_NONE", "TOK_DEEP"]:
            with self.subTest(name=name):
                self.assertEqual(self.status(name)[0]["status"], "mapped")

    def test_va_list_is_reported(self):
        for name in ["my_va_list", "my_va_list2", "HoldsVa"]:
            with self.subTest(name=name):
                row = self.status(name)[0]
                self.assertEqual(row["status"], "skipped")
                self.assertIn("va_list", row["reason"])
        self.assertIn("fnafter_va(x:i32)->i32", self.code)

    @unittest.skipUnless(os.name == "nt", "Windows SDK")
    def test_windows_sdk_level_matches_everywhere(self):
        where = self.root / "winnt"
        where.mkdir()
        (where / "win8.h").write_text(
            "#include <windows.h>\n"
            "#include <fileapi.h>\n"
            "#if _WIN32_WINNT >= 0x0602\n"
            "typedef struct Win8Only { CREATEFILE2_EXTENDED_PARAMETERS p; int n; } Win8Only;\n"
            "#endif\n"
        )
        cmd = [sys.executable, "-m", "c2goose", str(where / "win8.h"), "--name", "win8"]
        subprocess.run(cmd + ["-o", str(where / "pkg")], check=True)
        self.assertIn(
            "structWin8Only{", re.sub(r"\s+", "", (where / "pkg" / "win8.goose").read_text())
        )
        self.assertIn("_WIN32_WINNT=0x0A00", (where / "pkg" / "win8.build").read_text())

    def test_float_limits(self):
        self.assertIn("letBIGGEST_F:f32=3.4028235e38;", self.code)
        self.assertIn("letLOWEST_F:f32=-3.4028235e38;", self.code)

    def test_adapter_c_compiles_whatever_the_header_names(self):
        for expected in [
            "fnSig_impl_get_handler(rec:constSig_impl&)->u64",
            "fnsig_set(s:constSig&)->i32",
            "fntwin(x:i32)->i32",
            "fntwin_inline(x:i32)->i32",
            "fnget_memory_functions(malloc_func:u64&)",
            "fnCB_get_flag(rec:constCB&)->u32",
            "fnCB_set_other(",
            "fnCU_set_f(",
            "fnbump(p:constPair&,result_out:Pair&)",
        ]:
            with self.subTest(expected=expected):
                self.assertIn(expected, self.code)
        self.assertNotIn("CB_set_flag", self.code)
        self.assertNotIn("CU_set_ro", self.code)
        self.assertIn("read-only flag", self.status("CB")[0]["reason"])

    def test_adapter_error_drops_one_declaration(self):
        row = self.status("gone")[0]
        self.assertEqual(row["status"], "skipped")
        self.assertIn("adapter does not compile", row["reason"])
        self.assertIn("unavailable", row["reason"])
        self.assertNotIn("fngone(", self.code)

    def test_ref_alignment_is_checked(self):
        self.assertIn("warning: p needs 16-byte alignment", self.status("vec_first")[0]["reason"])
        adapter = (self.pkg / "adapter.c").read_text()
        self.assertIn('c2g_check_aligned(c2g_a0, 16, "vec_first", "p");', adapter)
        self.assertNotIn('"count_up"', adapter)

    def test_misaligned_ref_stops_with_a_message(self):
        pkg = self.root / "aligned" / "bind"
        cfg = dict(self.cfg, block=["opaque_call", "callback_call", "foreign"])
        generate(self.header, "bind", pkg, cfg)
        app = pkg.parent / "app.goose"
        app.write_text(
            'import bind from "./bind";\n'
            "struct Holder { tag: u8, v: bind::Vec4 }\n"
            "fn main() { var h = Holder { tag: 1, v: bind::Vec4 { .. } }; bind::vec_first(h.v); }\n"
        )
        run = subprocess.run(["goose", "run", str(app)], capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("vec_first: p at", run.stderr)
        self.assertIn("is not aligned to 16 bytes", run.stderr)

    def test_every_declaration_visited(self):
        self.assertFalse([r for r in self.report if r["reason"].startswith("internal:")])

    def test_callbacks_are_address_tokens(self):
        self.assertIn("fncallback_call(value:u64)", self.code)
        self.assertIn("fninvoke(cb:u64,ctx:u64)->i32", self.code)
        self.assertIn("fntriple_address()->u64", self.code)

    def test_diagnostics(self):
        for name in ["many", "missing", "ignored", "TIMES2", "REMOVED", "NOT_CONST"]:
            with self.subTest(name=name):
                self.assertTrue(
                    any(
                        r["status"] == "skipped"
                        and r["reason"]
                        and r["line"] > 0
                        and r["file"] == "fixture.h"
                        for r in self.status(name)
                    )
                )

    def test_report_has_only_declarations(self):
        kinds = {r["kind"] for r in self.report}
        self.assertFalse(kinds & {"MACRO_INSTANTIATION", "INCLUSION_DIRECTIVE"})

    def test_reproducible(self):
        def snapshot():
            return {p.name: p.read_bytes() for p in self.pkg.iterdir() if p.is_file()}

        expected = snapshot()
        subprocess.run(self.cmd, check=True)
        self.assertEqual(expected, snapshot())

    def test_layout_oracle_detects_corruption(self):
        probe = self.root / "layout.goose"
        probe.write_text(
            'import bind from "./bind";\n'
            "extern fn probe(p: bind::Nested&, s: bind::Stored&);\n"
            "export fn anchor() {}\n"
            "fn main() {}\n"
        )
        header = self.root / "layout.h"
        goose("-o", self.root / "layout.c", "--header", header, probe)
        text = header.read_text(encoding="utf-8")
        old = "int32_t next_g;"
        self.assertIn(old, text)
        header.write_text(text.replace(old, "int64_t next_g;", 1), encoding="utf-8")
        source = PRELUDE + '#include "layout.h"\n#include "layout_check.c"\n'
        with self.assertRaisesRegex(ValueError, "Pair layout"):
            parse(
                Index.create(),
                self.root / "layout_tu.c",
                ["-I" + str(self.pkg), *system_args()],
                source,
            )

    def test_site_dependent_macros_are_skipped(self):
        for name in ["HERE", "LINE_NO", "BUILT", "UNIQUE", "BUILT_LATER", "LINE_TEXT"]:
            with self.subTest(name=name):
                row = self.status(name)[0]
                self.assertEqual(row["status"], "skipped")
                self.assertIn("where or when it expands", row["reason"])

    def test_site_fallbacks(self):
        base = self.root / "site"
        base.mkdir()
        header = base / "site.h"
        header.write_text(
            "#define BUILT __DATE__\n#define STAMP __TIME__\n#define HERE __FILE__\n#define OK 1\n"
        )
        args = [str(header), "--name", "site", "-o", str(base / "pkg")]
        with mock.patch("c2goose.macros.site_dependent", return_value=set()):
            self.assertEqual(cli.main(args), 0)
        report = json.loads((base / "pkg" / "report.json").read_text())
        rows = {r["name"]: r for r in report}
        for name in ["BUILT", "STAMP", "HERE"]:
            with self.subTest(name=name):
                self.assertEqual(rows[name]["status"], "skipped")
        self.assertIn("probe file", rows["HERE"]["reason"])
        self.assertEqual(rows["OK"]["status"], "mapped")

    def test_array_parameters(self):
        for expected in [
            "fnmake_pipe(fd:i32&)->i32",
            "fncount_args(argc:i32,argv:u64)->i32",
            "fnfirst_char(names:u64)->i32",
            "fnfill(buf:u8&)->i32",
            "fnvec4f_first(v:u64)->f32",
        ]:
            with self.subTest(expected=expected):
                self.assertIn(expected, self.code)
        row = self.status("copy_pair")[0]
        self.assertEqual(row["status"], "skipped")
        self.assertIn("array parameter takes token, bytes or ref", row["reason"])

    def test_harmless_function_attributes(self):
        for name in ["a_asm", "annotated", "aligned_fn"]:
            with self.subTest(name=name):
                self.assertEqual(self.status(name)[0]["status"], "shimmed")

    def test_layout_probe_keeps_goose_includes_out(self):
        base = self.root / "libm"
        base.mkdir()
        (base / "ms.h").write_text(
            "struct P { int a; double b; };\n"
            "static inline int fdim(int a, int b) { return a - b; }\n"
            "static inline int p_a(struct P p) { return p.a; }\n"
        )
        cmd = [sys.executable, "-m", "c2goose", str(base / "ms.h"), "--name", "ms"]
        subprocess.run(cmd + ["-o", str(base / "ms"), "--verify"], check=True)
        app = base / "app.goose"
        app.write_text(
            'import ms from "./ms";\n'
            "fn main() {\n"
            "    var p = ms::P { 5, 0.5 };\n"
            "    assert(ms::fdim(7, 3) == 4 && ms::p_a(p) == 5);\n"
            "}\n"
        )
        goose("run", app)

    def test_adapter_rejects_another_target(self):
        def errors(*extra):
            args = ["-I" + str(self.root), *system_args(), *extra]
            try:
                parse(Index.create(), self.pkg / "adapter.c", args)
            except ValueError as e:
                return str(e)
            return ""

        self.assertEqual(errors(), "")
        flipped = [errors("-fsigned-char"), errors("-funsigned-char")]
        self.assertEqual(sum("char signedness" in e for e in flipped), 1, flipped)
        self.assertIn("constant TUNABLE changed", errors("-DTUNABLE=4"))
        self.assertIn('constant NEG changed"', (self.pkg / "adapter.h").read_text())
        x86 = platform.machine().lower() in ("x86_64", "amd64")
        other = "aarch64-linux-gnu" if x86 else "x86_64-linux-gnu"
        self.assertIn("package generated for", errors("--target=" + other))

    def test_headers_are_included_by_path(self):
        base = self.root / "shadow"
        files = {
            "a/x.h": "static inline long long scale(long long v) { return v; }\n",
            "b/x.h": "static inline int scale(int v) { return v; }\n",
            "b/y.h": "static inline int other(int v) { return v; }\n",
            "b/stddef.h": "#error not the standard stddef.h\n",
            "b/signal.h": "#include <signal.h>\n",
            "c/lib.h": "#include <libconf.h>\nstatic inline int conf(void) { return LIBCONF; }\n",
            "c/libconf.h": "#define LIBCONF 7\n",
        }
        for path, text in files.items():
            (base / path).parent.mkdir(parents=True, exist_ok=True)
            (base / path).write_text(text)
        headers = [base / "b" / "y.h", base / "a" / "x.h", base / "c" / "lib.h"]
        cmd = [sys.executable, "-m", "c2goose", *map(str, headers), "--name", "sh"]
        subprocess.run(cmd + ["-o", str(base / "sh")], check=True)
        code = re.sub(r"\s+", "", (base / "sh" / "sh.goose").read_text())
        self.assertIn("fnscale(v:i64)->i64", code)
        self.assertIn('"../c"', (base / "sh" / "sh.build").read_text())
        self.assertNotIn('"../b"', (base / "sh" / "sh.build").read_text())
        app = base / "app.goose"
        app.write_text(
            'import sh from "./sh";\n'
            "fn main() { assert(sh::scale(5000000000) == 5000000000 && sh::conf() == 7); }\n"
        )
        goose("run", app)

    def test_runs_under_goose(self):
        cfg = dict(self.cfg, block=["opaque_call", "callback_call", "foreign"])
        generate(self.header, "bind", self.root / "run" / "bind", cfg)
        app = self.root / "run" / "run.goose"
        app.write_text(
            """import bind from "./bind";
struct Fds { a: i32, b: i32 }
fn main() {
    var p = bind::Pair { 2, 3, 4 };
    var q = p;
    bind::bump(p, q);
    assert(q.next == 4 && q.first == 2 && q.tail == 4);
    assert(bind::twice(9) == 18);
    assert(bind::invoke(bind::triple_address(), 0) == 12);

    var e = bind::Either { .. };
    bind::Either_set_x(e, 1.5);
    assert(bind::Either_get_x(e) == 1.5);
    assert(bind::Either_get_y(e) == 1069547520);

    var b = bind::Bits { .. };
    bind::Bits_set_flag(b, 3);
    bind::Bits_set_wide(b, 100);
    b.after = -7;
    assert(bind::Bits_get_flag(b) == 3 && bind::Bits_get_wide(b) == 100 && b.after == -7);

    var w = bind::WithAnon { .. };
    w.named.value = 5;
    w.x = 6;
    bind::WithAnon_set_i(w, 7);
    assert(w.named.value == 5 && w.x == 6 && bind::WithAnon_get_i(w) == 7);

    var c = bind::Counter { 41 };
    bind::count_up(c);
    assert(c.n == 42);
    assert(bind::same(c, c) == 1);

    // Members of unnamed nested records, written from Goose and read back by C.
    var d = bind::Deep { .. };
    d.id = 9;
    bind::Deep_inner_set_lo(d.inner, 3);
    bind::Deep_inner_set_hi(d.inner, 5);
    bind::Deep_inner_u_set_i(d.inner.u, 77);
    bind::Deep_cells_set_flag(d.cells[1], 1);
    d.cells[1].a = -2;
    assert(bind::Deep_inner_get_hi(d.inner) == 5 && bind::Deep_inner_get_lo(d.inner) == 3);
    assert(bind::Deep_inner_u_get_i(d.inner.u) == 77);
    assert(bind::Deep_cells_get_flag(d.cells[1]) == 1);
    assert(bind::Deep_cells_get_flag(d.cells[0]) == 0);
    assert(bind::deep_sum(d) == 93);

    // Adapters around a member named like a macro, a foo/foo_inline pair, a
    // typedef'd out local and const members.
    var s = bind::Sig { .. };
    bind::Sig_impl_set_handler(s.impl, 0);
    assert(bind::sig_set(s) == 0 && bind::Sig_impl_get_handler(s.impl) == 0);
    assert(bind::twin(1) == 2 && bind::twin_inline(1) == 3);
    var f = 7 as u64;
    bind::get_memory_functions(f);
    assert(f == 0);
    var cb = bind::CB { .. };
    bind::CB_set_other(cb, 5);
    assert(bind::CB_get_other(cb) == 5 && bind::CB_get_flag(cb) == 0);

    // An array parameter in ref mode writes past its first element, and a call to
    // an asm-labelled function reaches the symbol the label names.
    var fds = Fds { 0, 0 };
    assert(bind::make_pipe(fds.a) == 0 && fds.a == 3 && fds.b == 4);
    assert(bind::a_asm(6) == 42);
}
"""
        )
        goose("check", app)
        goose("run", app)

    def test_export_trampoline_native_build(self):
        # re-entry works on v2026.4, master makes it a runtime error
        pkg = self.root / "events"
        generate(
            self.header,
            "events",
            pkg,
            {
                "allow": ["invoke_goose"],
                "wrappers": [
                    {
                        "signature": "int bridge_cb(int value, void *user)",
                        "body": "extern int32_t goose_callback(int32_t, uint64_t);"
                        " return goose_callback(value, (uint64_t)(uintptr_t)user);",
                    },
                    {
                        "signature": "int invoke_goose(int cookie)",
                        "body": "return invoke(bridge_cb, (void *)(uintptr_t)cookie);",
                    },
                ],
            },
        )
        app = self.root / "events_main.goose"
        app.write_text(
            'import events from "./events";\n'
            'export "goose_callback" fn callback(value: i32, cookie: u64) -> i32 {\n'
            "    value + (cookie as i32)\n"
            "}\n"
            "fn main() { assert(events::invoke_goose(6) == 10); }\n"
        )
        exe = self.root / ("callback.exe" if os.name == "nt" else "callback")
        goose("build", app, "-o", exe)
        subprocess.run([str(exe)], check=True)

    def test_opaque_and_filters(self):
        pkg = self.root / "handles"
        generate(
            self.header,
            "handles",
            pkg,
            {"allow": ["Pair", "Word.*", "bump"], "block": ["Word2"], "opaque": ["Pair"]},
        )
        report = json.loads((pkg / "report.json").read_text())
        self.assertTrue(any(r["name"] == "Word2" and r["status"] == "filtered" for r in report))
        self.assertTrue(any(r["name"] == "bump" and r["status"] == "skipped" for r in report))
        self.assertIn("type Pair", (pkg / "handles.goose").read_text())

    def test_adapter_symbols_do_not_collide(self):
        base = self.root / "collide"
        base.mkdir()
        (base / "one.h").write_text("static inline int c(void) { return 1; }\n")
        (base / "two.h").write_text("static inline int b_c(void) { return 2; }\n")
        for header, name in [("one.h", "a_b"), ("two.h", "a")]:
            cmd = [sys.executable, "-m", "c2goose", str(base / header), "--name", name]
            subprocess.run(cmd + ["-o", str(base / name)], check=True)
        self.assertIn('"c2g_a_b_c_g3"', (base / "a_b" / "a_b.goose").read_text())
        app = base / "app.goose"
        app.write_text(
            'import a_b from "./a_b";\nimport a from "./a";\n'
            "fn main() { assert(a_b::c() == 1 && a::b_c() == 2); }\n"
        )
        goose("run", app)
        exe = base / ("app.exe" if os.name == "nt" else "app")
        goose("build", app, "-o", exe)
        subprocess.run([str(exe)], check=True)

    def test_clang_args_stay_out_of_the_build(self):
        base = self.root / "flags"
        base.mkdir()
        header = base / "f.h"
        header.write_text("static inline int f(void) { return 1; }\n")
        cmd = [sys.executable, "-m", "c2goose", str(header), "--name", "cf"]
        cmd += ["-o", str(base / "cf")]
        cfg = base / "cf.json"
        cfg.write_text(json.dumps({"build": {"c_flags_cc": ["-O1"], "c_flags_msvc": ["/O1"]}}))
        extra = ["--clang-arg=-ferror-limit=100", "--config", str(cfg), "--verify"]
        subprocess.run(cmd + extra, check=True)
        side = (base / "cf" / "cf.build").read_text()
        self.assertNotIn("ferror-limit", side)
        self.assertIn('c_flags_cc = ["-O1"];', side)
        app = base / "app.goose"
        app.write_text('import cf from "./cf";\nfn main() { assert(cf::f() == 1); }\n')
        goose("run", app)
        bad = subprocess.run(cmd + ["--clang-arg=-DX=1"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("pass it as -D", bad.stderr)

    def test_config_is_validated(self):
        base = self.root / "config"
        base.mkdir()
        header = base / "v.h"
        header.write_text("typedef struct Pair { int x; } Pair;\nint pair_a(Pair *p);\n")
        cfg = base / "v.json"
        cmd = [sys.executable, "-m", "c2goose", str(header), "--name", "v"]
        cmd += ["-o", str(base / "v"), "--config", str(cfg)]

        def run(value):
            cfg.write_text(json.dumps(value))
            return subprocess.run(cmd, capture_output=True, text=True)

        for value, message in [
            ({"allow": "pair_a"}, "config allow: expected a list of strings"),
            ({"opaque": "Pair"}, "config opaque: expected a list of strings"),
            ({"allow": ["(unclosed"]}, "config allow[0]: invalid regex"),
            ({"rename": ["x"]}, "config rename: expected an object"),
            ({"wrappers": [{"signature": "int f(void)"}]}, "config wrappers[0]"),
            ({"params": {"pair_a": "ref"}}, "config params.pair_a: expected an object"),
            ({"params": {"pair_a": {"p": "reff"}}}, "config params.pair_a.p: unknown mode"),
            ({"build": {"c_flags": ["-O1"]}}, "config build.c_flags"),
        ]:
            with self.subTest(value=value):
                done = run(value)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn(message, done.stderr)
        done = run({"rename": {"nothere": "x"}, "params": {"pair_aa": {"p": "ref"}}})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("config rename names nothing in the headers: nothere", done.stderr)
        self.assertIn("config params names nothing in the headers: pair_aa", done.stderr)

    def test_banner_is_one_comment_line_each(self):
        self.assertEqual(cli.comment("v1\nx\x00y "), "v1?x?y?")
        first = (self.pkg / "bind.goose").read_text().splitlines()[0]
        self.assertRegex(first, r"^// c2goose \S+ \(.+\)$")

    def test_compiler_command_with_arguments(self):
        self.assertEqual(cli.compiler("ccache gcc -O1"), (["ccache", "gcc", "-O1"], "gcc"))
        base = self.root / "cc"
        base.mkdir()
        header = base / "c.h"
        header.write_text("static inline int c(void) { return 1; }\n")
        cmd = [sys.executable, "-m", "c2goose", str(header), "--name", "c", "--verify"]
        cc = "cl /nologo" if os.name == "nt" else "cc -std=c11"
        env = {**os.environ, "CC": cc}
        subprocess.run(cmd + ["-o", str(base / "c")], check=True, env=env)
        gcc = shutil.which("gcc")
        if not gcc or sys.platform != "linux":
            return
        machine = subprocess.check_output([gcc, "-dumpmachine"], text=True).strip()
        same = cmd + ["-o", str(base / "same"), "--cc", "gcc", "--target", machine]
        subprocess.run(same, check=True)
        other = machine.replace("-linux", "-pc-linux", 1)
        wrong = cmd + ["-o", str(base / "wrong"), "--cc", "gcc", "--target", other]
        done = subprocess.run(wrong, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn(f"builds for {machine}, not {other}", done.stderr)

    def test_output_can_change_package(self):
        base = self.root / "swap"
        base.mkdir()
        header = base / "s.h"
        header.write_text("static inline int s(void) { return 1; }\n")
        out = base / "out"
        for name in ["one", "two"]:
            cmd = [sys.executable, "-m", "c2goose", str(header), "--name", name, "-o", str(out)]
            subprocess.run(cmd, check=True)
        self.assertTrue((out / "two.goose").is_file())
        self.assertFalse((out / "one.goose").exists())
        (out / "notes.txt").write_text("mine")
        refused = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("c2goose did not generate", refused.stderr)
        self.assertEqual((out / "notes.txt").read_text(), "mine")

    def test_lock_beside_output(self):
        base = self.root / "lock"
        base.mkdir()
        with output_lock(base / "pkg"):
            self.assertTrue((base / ".pkg.c2goose-lock").is_file())
        if os.name != "nt":
            (base / ".evil.c2goose-lock").symlink_to(base / "target")
            with self.assertRaisesRegex(ValueError, "symbolic link"), output_lock(base / "evil"):
                pass
            self.assertFalse((base / "target").exists())

    def test_target_widths(self):
        for triple, width in [
            ("x86_64-pc-windows-msvc", "i32"),
            ("x86_64-unknown-linux-gnu", "i64"),
            ("arm64-apple-darwin", "i64"),
        ]:
            tu = Index.create().parse(
                "input.c", args=["--target=" + triple], unsaved_files=[("input.c", "long x;")]
            )
            self.assertEqual(scalar(next(tu.cursor.get_children()).type), width)

    def test_literal_formatting(self):
        self.assertEqual(goose_float(1.100000023841858, 32), "1.1")
        self.assertEqual(goose_float(1e-5, 64), "1.0e-05")
        self.assertEqual(goose_float(3.0, 64), "3.0")
        for value in [3.4028234663852886e38, -3.4028234663852886e38, 1.1754943508222875e-38]:
            with self.subTest(value=value):
                text = goose_float(value, 32)
                self.assertEqual(struct.pack("<f", float(text)), struct.pack("<f", value))
        self.assertEqual(goose_float(1.401298464324817e-45, 32), "1.0e-45")
        self.assertEqual(goose_string(b'a"b\\c\n\x01'), '"a\\"b\\\\c\\n\\x01"')

    def test_sdk_only_for_macos_targets(self):
        with (
            mock.patch.object(frontend.sys, "platform", "darwin"),
            mock.patch.dict(os.environ, {"SDKROOT": "/sdk"}),
        ):
            self.assertEqual(sdk_args(), ["-isysroot", "/sdk"])
            self.assertEqual(sdk_args("arm64-apple-macos14"), ["-isysroot", "/sdk"])
            self.assertEqual(sdk_args("x86_64-apple-darwin"), ["-isysroot", "/sdk"])
            self.assertEqual(sdk_args("x86_64-unknown-linux-gnu"), [])
            self.assertEqual(sdk_args("arm64-apple-ios17"), [])
            self.assertEqual(sdk_args(None, ["--sysroot=/other"]), [])
            self.assertEqual(sdk_args(None, ["-isysroot", "/other"]), [])
        with mock.patch.object(frontend.sys, "platform", "linux"):
            self.assertEqual(sdk_args(), [])

    def test_builtin_headers_come_from_a_matching_clang(self):
        found = {}

        def run(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 0, stdout=found[cmd[0]])

        def check(name, version, warned):
            found.clear()
            found["/bin/" + name] = version
            frontend._host_clang.cache_clear()
            with (
                mock.patch.object(frontend, "libclang_major", lambda: 18),
                mock.patch.object(
                    frontend.shutil,
                    "which",
                    lambda e: "/bin/" + e if "/bin/" + e in found else None,
                ),
                mock.patch.object(frontend.subprocess, "run", run),
                mock.patch.object(frontend.subprocess, "check_output", lambda *a, **k: "/res\n"),
            ):
                resource, warning = frontend._host_clang()
            with self.subTest(name=name, version=version):
                self.assertEqual(resource, "/res" if name else None)
                self.assertEqual(bool(warning), warned, warning)

        self.assertEqual(system_args(resource_dir="/mine")[-1], str(Path("/mine/include")))
        self.assertIsNone(frontend.toolchain_warning("/mine"))

        try:
            check("clang-18", "Ubuntu clang version 18.1.3", False)
            check("clang", "clang version 18.1.8", False)
            check("clang", "clang version 20.1.0", True)
            check("clang", "Apple clang version 16.0.0 (clang-1600.0.26.6)", False)
            check("", "", True)  # no clang at all
        finally:
            frontend._host_clang.cache_clear()


if __name__ == "__main__":
    unittest.main()
