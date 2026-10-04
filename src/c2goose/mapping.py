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


def nameable(t):
    s = t.spelling
    return None if "(unnamed" in s or "(anonymous" in s else s


def unqualified(spelling):
    if spelling.startswith("const "):
        return spelling[6:]
    if spelling.endswith(" const"):
        return spelling[:-6]
    return spelling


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

