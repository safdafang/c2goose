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
POINTER_MODES = ("token", "bytes", "ref", "in", "out", "inout")
ARRAY_KINDS = (TK.CONSTANTARRAY, TK.INCOMPLETEARRAY, TK.VARIABLEARRAY, TK.DEPENDENTSIZEDARRAY)
FUNCTION_ATTRS = {
    "DLLIMPORT_ATTR", "VISIBILITY_ATTR", "UNEXPOSED_ATTR", "WARN_UNUSED_RESULT_ATTR",
    "PURE_ATTR", "CONST_ATTR", "ASM_LABEL_ATTR", "ANNOTATE_ATTR", "ALIGNED_ATTR",
}  # fmt: skip
# "struct (unnamed at /path/h.h:2:16)"
UNNAMED = re.compile(r"\((?:unnamed|anonymous)\b.*? at .*?:\d+:\d+\)")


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


def nameable(t):
    s = t.spelling
    return None if "(unnamed" in s or "(anonymous" in s else s


def unqualified(spelling):
    if spelling.startswith("const "):
        return spelling[6:]
    if spelling.endswith(" const"):
        return spelling[:-6]
    return spelling


def pointer(t):
    for _ in range(64):
        if t.kind == TK.POINTER:
            return t
        if t.kind == TK.ELABORATED:
            t = t.get_named_type()
        elif t.kind == TK.TYPEDEF:
            t = t.get_declaration().underlying_typedef_type
        else:
            break
    return t.get_canonical()


def is_va_list(t):
    s = t.spelling + " " + t.get_canonical().spelling
    return "va_list" in s or "__va_list_tag" in s


class CPath:
    def __init__(self, root, path=""):
        self.root = root
        self.path = path

    def member(self, name):
        return CPath(self.root, f"{self.path}.{name}" if self.path else name)

    def element(self):
        return CPath(self.root, self.path + "[0]")

    def sizeof(self):
        if not self.path:
            return f"sizeof({self.root})"
        return f"sizeof((({self.root} *)0)->{self.path})"

    def offsetof(self, name):
        # msvc offsetof isn't constant through a[i].m
        if not self.path:
            return f"offsetof({self.root}, {name})"
        if "[" in self.path:
            return None
        return f"(offsetof({self.root}, {self.path}.{name}) - offsetof({self.root}, {self.path}))"

    def member_size(self, name):
        return self.member(name).sizeof()


class Bindings:
    def __init__(self, name, config):
        self.ns = name
        self.cfg = config
        self.goose = []
        # (owner, text)
        self.native = []
        self.forward = []
        self.checks = []
        self.native_checks = []
        self.macros = set()  # every macro name in the unit, to keep out of member names
        self.guard = ""
        self.records = {}
        self.rejected = {}
        self.claims = {}
        self.report = []
        self.noted = set()
        self.addressed = set()

    def name(self, s):
        return ident(self.cfg.get("rename", {}).get(s, s))

    def mangled(self, g):
        return f"struct {self.ns}_{g}_g{len(self.ns)}"

    def note(self, n, status, reason):
        if n.get_usr():
            self.noted.add(n.get_usr())
        loc = n.location
        anonymous = not n.spelling or UNNAMED.search(n.spelling) is not None
        row = {
            "name": "" if anonymous else n.spelling,
            "kind": n.kind.name,
            "status": status,
            "reason": UNNAMED.sub("(unnamed)", reason),
            "file": Path(loc.file.name).name if loc.file else "",
            "line": loc.line,
            "column": loc.column,
        }
        if anonymous:
            row["anonymous"] = True
        self.report.append(row)

    def claim(self, g, key):
        if g in self.rejected:
            raise Unsupported(self.rejected[g])
        if g in self.claims and self.claims[g] != key:
            raise Unsupported(f"Goose name {g} already declared")
        self.claims[g] = key

    def protect(self, code, members):
        # e.g. glibc: #define sa_handler __sigaction_handler.sa_handler
        hit = sorted(set(members) & self.macros)
        if not hit:
            return code
        before = "".join(f'#pragma push_macro("{m}")\n#undef {m}\n' for m in hit)
        after = "".join(f'\n#pragma pop_macro("{m}")' for m in reversed(hit))
        return before + code + after

    def shim(self, g, key, ret, params, body, members=(), entry=()):
        """ret: (goose type, c type); params: [(goose name, goose type, c type)]"""
        gret, cret = ret
        self.claim(g, key)
        # same scheme as goose: a_b::c vs a::b_c
        base = f"c2g_{self.ns}_{g}_g{len(self.ns)}"
        inline = f"c2gi_{self.ns}_{g}_g{len(self.ns)}"
        cparams = ", ".join(f"{c} c2g_a{i}" for i, (_, _, c) in enumerate(params)) or "void"
        native = f"static inline {cret} {inline}({cparams}) {{\n    " + "\n    ".join(body) + "\n}"
        self.native.append((g, self.protect(native, members)))
        argv = ", ".join(f"c2g_a{i}" for i in range(len(params)))
        self.forward.append(
            (
                g,
                f"{cret} {base}({cparams}) {{ "
                + "".join(s + " " for s in entry)
                + ("return " if cret != "void" else "")
                + f"{inline}({argv}); }}",
            )
        )
        gparams = ", ".join(f"{n}: {t}" for n, t, _ in params)
        self.goose.append(f'extern fn {g}({gparams}){" -> " + gret if gret else ""} = "{base}";')

    def field_type(self, t, where=None, gname=None):
        if is_va_list(t):
            raise Unsupported("va_list type; configure a fixed wrapper")
        t = t.get_canonical()
        if t.kind == TK.RECORD:
            return self.record(t.get_declaration(), where, gname)
        if t.kind == TK.CONSTANTARRAY:
            inner = self.field_type(t.element_type, where.element() if where else None, gname)
            return f"{inner}[{t.element_count}]"
        if t.kind == TK.POINTER:
            if t.get_size() not in (4, 8):
                raise Unsupported("unsupported pointer width")
            return f"u{8 * t.get_size()}"
        return scalar(t)

    def record(self, n, where=None, gname=None):
        n = n.get_definition() or n
        if n.kind not in (CK.STRUCT_DECL, CK.UNION_DECL):
            raise Unsupported("not a record")
        if not n.location.file:
            raise Unsupported("compiler builtin record")
        if n.get_usr() in self.records:
            return self.records[n.get_usr()]
        cname = nameable(n.type)
        if gname is None:
            if cname is None:
                raise Unsupported("unnamed record outside a named member")
            gname = self.name(n.spelling)
        g = gname
        if where is None:
            if cname is None:
                raise Unsupported("unnamed record outside a named member")
            where = CPath(cname)
        if any(re.fullmatch(p, n.spelling) for p in self.cfg.get("block", [])):
            raise Unsupported("record blocked by configuration")
        if g in self.rejected:
            raise Unsupported(self.rejected[g])
        if n.spelling in self.cfg.get("opaque", []) or not n.is_definition():
            raise Unsupported("opaque record; only its address is available")
        size = n.type.get_size()
        if size <= 0:
            raise Unsupported("unknown record extent")

        mangled = self.mangled(g)
        used = set(re.findall(r"[A-Za-z_]\w*", where.path))  # C members the checks name
        slots = []  # (offset, size, Goose field, C member or None)
        accessors = []  # (C member, type)
        notes = []
        names = set()

        def check(a, b):
            return f'_Static_assert({a} == {b}, "{g} layout");'

        def leaves(rec):
            for f in rec.type.get_fields():
                decl = f.type.get_canonical().get_declaration()
                if decl.kind in (CK.STRUCT_DECL, CK.UNION_DECL) and is_anonymous_record(decl):
                    yield from leaves(decl)
                elif f.spelling:
                    yield f

        taken = {ident(f.spelling) for f in leaves(n)}

        def fresh(base):
            name = base
            while name in names or name in taken:
                name += "_"
            names.add(name)
            return name

        def walk(rec, base):
            fields = list(rec.type.get_fields())
            i = 0
            while i < len(fields):
                f = fields[i]
                if f.is_bitfield():
                    group = []
                    while i < len(fields) and fields[i].is_bitfield():
                        group.append(fields[i])
                        i += 1
                    first = (base + group[0].get_field_offsetof()) // 8
                    last = max(
                        -(-(base + b.get_field_offsetof() + b.get_bitfield_width()) // 8)
                        for b in group
                    )
                    if last > first:
                        slots.append(
                            (first, last - first, f"{fresh('bits')}: u8[{last - first}]", None)
                        )
                    accessors.extend((b.spelling, b.type) for b in group if b.spelling)
                    continue
                i += 1
                if is_va_list(f.type):  # the canonical type no longer says so on Windows
                    raise Unsupported(f"va_list member {f.spelling}")
                bits = base + f.get_field_offsetof()
                t = f.type.get_canonical()
                decl = t.get_declaration()
                if bits < 0 or bits % 8:
                    raise Unsupported(f"unproven offset at {f.spelling}")
                if t.kind == TK.INCOMPLETEARRAY:
                    notes.append(f"flexible member {f.spelling} omitted")
                    continue
                if t.kind == TK.RECORD and is_anonymous_record(decl):
                    if decl.kind == CK.STRUCT_DECL:
                        walk(decl, bits)
                        continue
                    width = t.get_size()
                    members = list(leaves(decl))
                    slots.append((bits // 8, width, f"{fresh('anon')}: u8[{width}]", None))
                    accessors.extend((m.spelling, m.type) for m in members)
                    continue
                if not f.spelling:
                    raise Unsupported("unnamed member")
                used.add(f.spelling)
                width = f.type.get_size()
                if width <= 0:
                    raise Unsupported(f"incomplete member {f.spelling}")
                field = ident(f.spelling)
                if field in names:
                    raise Unsupported("field name collision")
                names.add(field)
                sub = where.member(f.spelling)
                inner = None
                if t.kind in (TK.RECORD, TK.CONSTANTARRAY) and nameable(t) is None:
                    inner = f"{g}_{f.spelling}"
                gtype = self.field_type(t, sub, inner)
                slots.append((bits // 8, width, f"{field}: {gtype}", (f.spelling, field)))

        if n.kind == CK.UNION_DECL:
            slots.append((0, size, f"{fresh('bytes')}: u8[{size}]", None))
            accessors.extend((m.spelling, m.type) for m in leaves(n))
        else:
            walk(n, 0)

        fields, checks = [], [check(f"sizeof({mangled})", where.sizeof())]
        native_checks = [check(where.sizeof(), size)]
        pos = 0
        for offset, width, text, member in sorted(slots, key=lambda s: s[0]):
            if offset < pos:
                raise Unsupported("overlapping members")
            if offset > pos:
                fields.append(f"pad {offset - pos}")
            fields.append(text)
            gfield = text.split(":")[0]
            if member:
                cm, _ = member
                coffset = where.offsetof(cm)
                checks.append(check(f"offsetof({mangled}, {gfield}_g)", coffset or offset))
                checks.append(check(f"sizeof((({mangled} *)0)->{gfield}_g)", where.member_size(cm)))
                if coffset:
                    native_checks.append(check(coffset, offset))
                native_checks.append(check(where.member_size(cm), width))
            else:
                checks.append(check(f"offsetof({mangled}, {gfield}_g)", offset))
            pos = offset + width
        if not fields or size < pos:
            raise Unsupported("unknown record extent")
        if size > pos:
            fields.append(f"pad {size - pos}")
        self.claim(g, n.get_usr())
        self.records[n.get_usr()] = g
        self.goose.append(f"struct {g} {{\n    " + ",\n    ".join(fields) + "\n}")
        self.checks.append(self.protect("\n".join(checks), used))
        self.native_checks.append((g, self.protect("\n".join(native_checks), used)))

        made, missed, readonly = 0, [], []
        for member, t in accessors:
            try:
                if self.accessor(g, where, member, t, n.get_usr()):
                    readonly.append(member)
                made += 1
            except Unsupported:
                missed.append(member)
        if made:
            notes.append(f"{made} member accessors")
        if readonly:
            notes.append("read-only " + ", ".join(readonly))
        if missed:
            notes.append("no accessor for " + ", ".join(missed))
        if any(f.type.get_canonical().kind == TK.POINTER for f in n.type.get_fields()):
            notes.append("pointer fields are raw address bits")
        self.note(n, "mapped", "; ".join(["target layout"] + notes))
        return g

    def accessor(self, g, where, member, t, key):
        readonly = t.is_const_qualified() or t.get_canonical().is_const_qualified()
        t = t.get_canonical()
        mangled = self.mangled(g)
        members = [*re.findall(r"[A-Za-z_]\w*", where.path), member]
        if where.path:
            part = f"c2g_v.{where.path}"
            at = f"(char *)&c2g_v + offsetof({where.root}, {where.path})"
            path = f"{part}.{member}"
        else:
            part, at, path = "c2g_v", "&c2g_v", f"c2g_v.{member}"
        load = [f"{where.root} c2g_v;", f"memcpy({at}, c2g_a0, sizeof({part}));"]
        store = f"memcpy(c2g_a0, {at}, sizeof({part}));"
        getter, setter = ident(f"{g}_get_{member}"), ident(f"{g}_set_{member}")
        if t.kind == TK.RECORD:
            rec = self.record(t.get_declaration())
            rm = self.mangled(rec)
            self.shim(
                getter,
                (key, member, "get"),
                ("", "void"),
                [("rec", f"const {g}&", f"const {mangled} *"), ("value", f"{rec}&", f"{rm} *")],
                load + [f"memcpy(c2g_a1, &{path}, sizeof({path}));"],
                members,
            )
            if not readonly:
                self.shim(
                    setter,
                    (key, member, "set"),
                    ("", "void"),
                    [("rec", f"{g}&", f"{mangled} *"), ("value", f"const {rec}&", f"const {rm} *")],
                    load + [f"memcpy(&{path}, c2g_a1, sizeof({path}));", store],
                    members,
                )
            return readonly
        if t.kind == TK.POINTER:
            gt = "u64"
            cast = "(void *)"
            if t.get_pointee().get_canonical().kind in FUNCTION_KINDS:
                if nameable(t) is None:
                    raise Unsupported("unnamed function pointer type")
                cast = f"({t.spelling})"
            read, write = f"(uintptr_t){path}", f"{cast}(uintptr_t)c2g_a1"
        else:
            gt = scalar(t)
            read, write = path, "c2g_a1"
        ct = ctype(gt)
        self.shim(
            getter,
            (key, member, "get"),
            (gt, ct),
            [("rec", f"const {g}&", f"const {mangled} *")],
            load + [f"return ({ct}){read};"],
            members,
        )
        if not readonly:
            self.shim(
                setter,
                (key, member, "set"),
                ("", "void"),
                [("rec", f"{g}&", f"{mangled} *"), ("value", gt, ct)],
                load + [f"{path} = {write};", store],
                members,
            )
        return readonly

    def address(self, n):
        g = self.name(n.spelling + "_address")
        self.shim(
            g,
            ("address", n.get_usr()),
            ("u64", "uint64_t"),
            [],
            [f"return (uint64_t)(uintptr_t)&{n.spelling};"],
        )
        self.addressed.add(n.spelling)
        self.note(n, "shimmed", "address of a C function, for callback parameters")

    def function(self, n):
        if n.type.kind != TK.FUNCTIONPROTO or n.type.is_function_variadic():
            raise Unsupported("unspecified or variadic parameters; configure a fixed wrapper")
        if n.storage_class.name == "STATIC" and not n.is_definition():
            raise Unsupported("static declaration has no definition")
        for child in n.get_children():
            if child.kind.is_attribute() and child.kind.name not in FUNCTION_ATTRS:
                raise Unsupported("function attribute " + child.kind.name)
        g = self.name(n.spelling)
        params = list(n.get_arguments())
        modes = self.cfg.get("params", {}).get(n.spelling, {})
        known = {p.spelling for p in params} | {f"arg{i}" for i in range(len(params))}
        if set(modes) - known:
            raise Unsupported("override names unknown parameter")
        if set(modes.values()) - set(POINTER_MODES):
            raise Unsupported("unknown parameter mode")

        used = {"result_out"}
        shim_params, args, before, after, details, entry = [], [], [], [], [], []
        for i, p in enumerate(params):
            pname = ident(p.spelling) if p.spelling else f"arg{i}"
            while pname in used:
                pname += "_"
            used.add(pname)
            a = f"c2g_a{i}"
            t = p.type.get_canonical()
            mode = modes.get(f"arg{i}") or modes.get(p.spelling)
            if is_va_list(p.type):
                raise Unsupported("va_list parameter; configure a fixed wrapper")
            # int fd[2] decays to int *
            array = t.kind in ARRAY_KINDS
            if mode and t.kind != TK.POINTER and not array:
                raise Unsupported("parameter override requires a pointer")
            if array and mode in ("in", "out", "inout"):
                raise Unsupported(
                    f"{mode} copies a single element; an array parameter takes token, bytes or ref"
                )

            def add(gt, ct, pname=pname):
                shim_params.append((pname, gt, ct))

            if t.kind == TK.RECORD:
                cname = nameable(t)
                if cname is None:
                    raise Unsupported("by-value record without a C name")
                rec = self.record(t.get_declaration())
                add(f"const {rec}&", f"const {self.mangled(rec)} *")
                before += [f"{cname} c2g_v{i};", f"memcpy(&c2g_v{i}, {a}, sizeof(c2g_v{i}));"]
                args.append(f"c2g_v{i}")
                continue
            if t.kind != TK.POINTER and not array:
                gt = scalar(t)
                add(gt, ctype(gt))
                args.append(a)
                continue

            pt = (t.element_type if array else t.get_pointee()).get_canonical()
            readonly_elements = pt.is_const_qualified() or (array and t.is_const_qualified())
            const = "const " if readonly_elements else ""
            if pt.kind in FUNCTION_KINDS:
                if mode not in (None, "token"):
                    raise Unsupported("a callback parameter is an address token")
                spelling = nameable(t) or nameable(p.type)
                if spelling is None:
                    raise Unsupported("unnamed callback type")
                add("u64", "uint64_t")
                args.append(f"({spelling})(uintptr_t){a}")
                details.append(f"callback {pname} as address token")
                continue
            if mode is None:
                mode = "bytes" if pt.kind in BYTE_KINDS else "token"
            elif mode != "token":
                details.append(f"{pname} as {mode}")
            if mode == "bytes":
                if pt.kind != TK.VOID and pt.get_size() != 1:
                    raise Unsupported("bytes mode requires byte or void elements")
                add(const + "u8&", const + "uint8_t *")
                args.append(f"({const}void *){a}")
            elif mode == "token":
                add("u64", "uint64_t")
                args.append(f"({const}void *)(uintptr_t){a}")
            else:
                if const and mode not in ("in", "ref"):
                    raise Unsupported(f"{mode} parameter points to const storage")
                readonly = mode == "in" or (mode == "ref" and bool(const))
                q = "const " if readonly else ""
                if pt.kind == TK.RECORD:
                    rec = self.record(pt.get_declaration())
                    add(f"{q}{rec}&", f"{q}{self.mangled(rec)} *")
                elif pt.kind == TK.POINTER:
                    if pt.get_size() != 8:
                        raise Unsupported("pointer slots require a 64-bit target")
                    add(f"{q}u64&", f"{q}uint64_t *")
                else:
                    gt = scalar(pt)
                    add(f"{q}{gt}&", f"{q}{ctype(gt)} *")
                if mode == "ref":
                    # goose storage is packed; >8 aligned types may hit aligned SIMD moves
                    align = pt.get_align()
                    if align > 8:
                        entry.append(
                            f'c2g_check_aligned(c2g_a{i}, {align}, "{n.spelling}", "{pname}");'
                        )
                        details.append(
                            f"warning: {pname} needs {align}-byte alignment, which Goose "
                            "storage does not guarantee; checked on each call"
                        )
                    args.append(f"({const}void *){a}")
                    continue
                local = unqualified(pointer(p.type).get_pointee().spelling)
                if nameable(pt) is None or "(" in local or "[" in local:
                    raise Unsupported("copied parameter without a C type name")
                v = f"c2g_v{i}"
                before.append(f"{local} {v};")
                if mode == "out":
                    before.append(f"memset(&{v}, 0, sizeof({v}));")
                else:
                    before.append(f"memcpy(&{v}, {a}, sizeof({v}));")
                args.append(f"(void *)&{v}")
                if mode != "in":
                    after.append(f"memcpy({a}, &{v}, sizeof({v}));")

        ret = n.result_type.get_canonical()
        # (name)(...) skips function-like macros
        call = f"({n.spelling})({', '.join(args)})"
        cret, gret = "void", ""
        if ret.kind == TK.RECORD:
            cname = nameable(ret)
            if cname is None:
                raise Unsupported("by-value record result without a C name")
            rec = self.record(ret.get_declaration())
            shim_params.append(("result_out", f"{rec}&", f"{self.mangled(rec)} *"))
            out = f"c2g_a{len(shim_params) - 1}"
            before += [f"{cname} c2g_r = {call};", f"memcpy({out}, &c2g_r, sizeof(c2g_r));"]
        elif ret.kind == TK.VOID:
            before.append(call + ";")
        else:
            address = ret.kind == TK.POINTER
            gret = "u64" if address else scalar(ret)
            cret = ctype(gret)
            before.append(f"{cret} c2g_r = {'(uintptr_t)' if address else ''}{call};")
            after.append("return c2g_r;")
            if address:
                details.append("returns an address token")
        if ret.kind == TK.RECORD or any(p.type.get_canonical().kind == TK.RECORD for p in params):
            details.append("by-value record copied through a reference")
        self.shim(g, n.get_usr(), (gret, cret), shim_params, before + after, entry=entry)
        self.note(n, "shimmed", "; ".join(["typed native call"] + details))
