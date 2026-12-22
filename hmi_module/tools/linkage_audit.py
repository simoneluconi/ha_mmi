#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Linkage audit and J9 bytecode check of a patch jar against stock classes.

    python3 -I linkage_audit.py PATCH.jar STOCK.jar [REF.jar ...] [options]

PATCH.jar  the jar to install (its classes are looked up first, as on the unit, where a
           jar in /mnt/app/eso/hmi/lsd/jars/ comes before /ifs/lsd.jxe).
STOCK.jar  the unit's own classes: a jxe2jar conversion of that firmware's lsd.jxe
           (it holds the java.* classes the HMI uses, too).
REF.jar    optional extra class libraries, searched last and reported separately
           (for example a complete jclFoundation11 jar as a reference for java.*
           classes that the stock lsd.jxe happens not to contain).

Options:
  --j9                   also check that every patch class can run on the unit's J9
                         (Foundation 1.1, about J2SE 1.4): class version, no StackMapTable,
                         no invokedynamic / method handles, no StringBuilder, no boxing
                         valueOf, no class literals, no generics/annotation/enum metadata
  --versions 46,48       class versions accepted by --j9 (default 46,47,48)
  --no-stock-callers     skip the scan of stock classes that call a replaced class
  --report FILE          write the full report (every link, every java.* member) to FILE
  --ref-label NAME       label for REF jars in the report (default "reference library")

What is checked (the idea of LuKa's JavaStockLinkageAudit, mib2q-carplay-rgi, GPL-3.0;
this is an independent implementation in plain Python, no ASM needed):
  1. every class, field and method the patch references exists, resolved the way the JVM
     resolves it (JVMS 5.4.3: superclasses, superinterfaces), with the same static/instance
     kind as the instruction, the right class/interface kind for invokevirtual /
     invokeinterface, accessible from the calling class (public / protected / package /
     private), <init> declared in the named class, no "new" of an abstract class or
     interface, no write to another class's final field, no invokespecial of an abstract
     method;
  2. each patch class's superclass and interfaces exist, are accessible and are of the right
     kind; every method meant to override does override (not final, not static, access not
     weaker, not hidden by a package-private method of another package); a concrete patch
     class leaves no abstract method unimplemented;
  3. a patch class that replaces a stock class keeps every non-private member of the stock
     one (same descriptor, same static kind, access not weaker), and every stock class that
     refers to it still finds what it refers to;
  4. every java.* / javax.* class and member the patch uses is listed with where it was found
     (STOCK jar = the unit's firmware, or a REF jar), so the API check is explicit.
A class missing from every jar is an error: the host JDK's library is never consulted.

Exit code: 0 = no errors, 1 = errors, 2 = usage.
"""
import struct
import sys
import zipfile

ACC_PUBLIC, ACC_PRIVATE, ACC_PROTECTED, ACC_STATIC = 0x0001, 0x0002, 0x0004, 0x0008
ACC_FINAL, ACC_SYNCHRONIZED, ACC_BRIDGE, ACC_VARARGS = 0x0010, 0x0020, 0x0040, 0x0080
ACC_INTERFACE, ACC_ABSTRACT, ACC_SYNTHETIC, ACC_ANNOTATION, ACC_ENUM = 0x0200, 0x0400, 0x1000, 0x2000, 0x4000

GETSTATIC, PUTSTATIC, GETFIELD, PUTFIELD = 0xB2, 0xB3, 0xB4, 0xB5
INVOKEVIRTUAL, INVOKESPECIAL, INVOKESTATIC, INVOKEINTERFACE, INVOKEDYNAMIC = 0xB6, 0xB7, 0xB8, 0xB9, 0xBA
NEW, ANEWARRAY, CHECKCAST, INSTANCEOF, MULTIANEWARRAY = 0xBB, 0xBD, 0xC0, 0xC1, 0xC5
LDC, LDC_W, LDC2_W = 0x12, 0x13, 0x14
OPNAMES = {GETSTATIC: "getstatic", PUTSTATIC: "putstatic", GETFIELD: "getfield", PUTFIELD: "putfield",
           INVOKEVIRTUAL: "invokevirtual", INVOKESPECIAL: "invokespecial", INVOKESTATIC: "invokestatic",
           INVOKEINTERFACE: "invokeinterface", INVOKEDYNAMIC: "invokedynamic", NEW: "new",
           ANEWARRAY: "anewarray", CHECKCAST: "checkcast", INSTANCEOF: "instanceof",
           MULTIANEWARRAY: "multianewarray", LDC: "ldc", LDC_W: "ldc_w", LDC2_W: "ldc2_w"}
BOXES = ("java/lang/Integer", "java/lang/Long", "java/lang/Short", "java/lang/Byte",
         "java/lang/Character", "java/lang/Boolean", "java/lang/Float", "java/lang/Double")


def _oplen(code, pc):
    """Length of the instruction at pc (standard JVM opcodes only)."""
    op = code[pc]
    if op in (0xAA, 0xAB):                           # tableswitch / lookupswitch
        p = pc + 1 + ((4 - (pc + 1) % 4) % 4)
        if op == 0xAA:
            lo, hi = struct.unpack_from(">ii", code, p + 4)
            return p + 12 + 4 * (hi - lo + 1) - pc
        n = struct.unpack_from(">i", code, p + 4)[0]
        return p + 8 + 8 * n - pc
    if op == 0xC4:                                   # wide
        return 6 if code[pc + 1] == 0x84 else 4
    if op in (0x10, 0x12, 0xA9, 0xBC) or 0x15 <= op <= 0x19 or 0x36 <= op <= 0x3A:
        return 2
    if op in (0x11, 0x13, 0x14, 0x84) or 0x99 <= op <= 0xA8 or 0xB2 <= op <= 0xB8 \
            or op in (0xBB, 0xBD, 0xC0, 0xC1, 0xC6, 0xC7):
        return 3
    if op == 0xC5:
        return 4
    if op in (0xB9, 0xBA, 0xC8, 0xC9):
        return 5
    return 1


class Member(object):
    __slots__ = ("name", "desc", "access", "attrs", "code")

    def __init__(self, name, desc, access, attrs, code):
        self.name, self.desc, self.access, self.attrs, self.code = name, desc, access, attrs, code


class ClassFile(object):
    """A parsed .class: constant pool, flags, super, interfaces, fields, methods, code."""

    def __init__(self, data):
        if data[:4] != b"\xca\xfe\xba\xbe":
            raise ValueError("not a class file")
        self.minor, self.major = struct.unpack_from(">HH", data, 4)
        n = struct.unpack_from(">H", data, 8)[0]
        self.cp = [None] * n
        self.tags = [0] * n
        p, i = 10, 1
        while i < n:
            tag = data[p]
            self.tags[i] = tag
            if tag == 1:
                ln = struct.unpack_from(">H", data, p + 1)[0]
                self.cp[i] = data[p + 3:p + 3 + ln].decode("utf-8", "replace")
                p += 3 + ln
            elif tag in (3, 4):
                self.cp[i] = data[p + 1:p + 5]
                p += 5
            elif tag in (5, 6):
                self.cp[i] = data[p + 1:p + 9]
                p += 9
                i += 1
            elif tag in (7, 8, 16, 19, 20):
                self.cp[i] = struct.unpack_from(">H", data, p + 1)[0]
                p += 3
            elif tag in (9, 10, 11, 12, 17, 18):
                self.cp[i] = struct.unpack_from(">HH", data, p + 1)
                p += 5
            elif tag == 15:
                self.cp[i] = (data[p + 1], struct.unpack_from(">H", data, p + 2)[0])
                p += 4
            else:
                raise ValueError("bad constant pool tag %d" % tag)
            i += 1
        self.access, this, sup, ni = struct.unpack_from(">HHHH", data, p)
        p += 8
        self.name = self.class_name(this)
        self.super = self.class_name(sup) if sup else None
        self.interfaces = [self.class_name(struct.unpack_from(">H", data, p + 2 * k)[0]) for k in range(ni)]
        p += 2 * ni
        self.fields, p = self._members(data, p, False)
        self.methods, p = self._members(data, p, True)
        self.attrs, p = self._attrs(data, p)

    def utf(self, i):
        return self.cp[i]

    def class_name(self, i):
        return self.cp[self.cp[i]]

    def ref(self, i):
        """(owner, name, desc) of a Fieldref / Methodref / InterfaceMethodref."""
        ci, nti = self.cp[i]
        ni, di = self.cp[nti]
        return self.class_name(ci), self.cp[ni], self.cp[di]

    def _attrs(self, data, p):
        n = struct.unpack_from(">H", data, p)[0]
        p += 2
        out = []
        for _ in range(n):
            ni, ln = struct.unpack_from(">HI", data, p)
            out.append((self.cp[ni], data[p + 6:p + 6 + ln]))
            p += 6 + ln
        return out, p

    def _members(self, data, p, methods):
        n = struct.unpack_from(">H", data, p)[0]
        p += 2
        out = []
        for _ in range(n):
            acc, ni, di = struct.unpack_from(">HHH", data, p)
            attrs, p = self._attrs(data, p + 6)
            code = None
            for an, ab in attrs:
                if an == "Code":
                    ln = struct.unpack_from(">I", ab, 4)[0]
                    code = ab[8:8 + ln]
                    exc = struct.unpack_from(">H", ab, 8 + ln)[0]
                    code_attrs = []
                    q = 10 + ln + 8 * exc
                    for _k in range(struct.unpack_from(">H", ab, q)[0]):
                        cni, cln = struct.unpack_from(">HI", ab, q + 2)
                        code_attrs.append(self.cp[cni])
                        q += 6 + cln
                    attrs = attrs + [("Code/" + a, b"") for a in code_attrs]
            out.append(Member(self.cp[ni], self.cp[di], acc, attrs, code))
        return out, p

    def instructions(self, m):
        """(pc, opcode, constant pool index or None) for every instruction of method m."""
        code = m.code
        pc = 0
        while code is not None and pc < len(code):
            op = code[pc]
            idx = None
            if op in (GETSTATIC, PUTSTATIC, GETFIELD, PUTFIELD, INVOKEVIRTUAL, INVOKESPECIAL,
                      INVOKESTATIC, INVOKEINTERFACE, INVOKEDYNAMIC, NEW, ANEWARRAY, CHECKCAST,
                      INSTANCEOF, MULTIANEWARRAY, LDC_W, LDC2_W):
                idx = struct.unpack_from(">H", code, pc + 1)[0]
            elif op == LDC:
                idx = code[pc + 1]
            yield pc, op, idx
            pc += _oplen(code, pc)


def pkg(name):
    return name[:name.rfind("/") + 1]


def desc_classes(desc):
    """Class names named by a field or method descriptor."""
    out, i = [], 0
    while i < len(desc):
        if desc[i] == "L":
            j = desc.index(";", i)
            out.append(desc[i + 1:j])
            i = j + 1
        else:
            i += 1
    return out


def elem_class(name):
    """For an array class name "[[Lx/Y;" the element class x/Y, or None for primitives."""
    if not name.startswith("["):
        return name
    s = name.lstrip("[")
    return s[1:-1] if s.startswith("L") else None


def access_word(acc):
    w = []
    for bit, word in ((ACC_PUBLIC, "public"), (ACC_PROTECTED, "protected"), (ACC_PRIVATE, "private"),
                      (ACC_STATIC, "static"), (ACC_FINAL, "final"), (ACC_SYNCHRONIZED, "synchronized"),
                      (ACC_ABSTRACT, "abstract")):
        if acc & bit:
            w.append(word)
    return " ".join(w) or "package"


def class_word(acc):
    w = [word for bit, word in ((ACC_PUBLIC, "public"), (ACC_FINAL, "final"), (ACC_INTERFACE, "interface"),
                                (ACC_ABSTRACT, "abstract")) if acc & bit]
    return " ".join(w) or "package"


def rank(acc):
    if acc & ACC_PUBLIC:
        return 3
    if acc & ACC_PROTECTED:
        return 2
    if acc & ACC_PRIVATE:
        return 0
    return 1


class Library(object):
    """Classes from ordered jars; first hit wins. Each jar has a label for the report."""

    def __init__(self, jars):
        self.jars = []                               # (label, ZipFile, set of class names)
        for label, path in jars:
            z = zipfile.ZipFile(path)
            names = set(n[:-6] for n in z.namelist() if n.endswith(".class"))
            self.jars.append((label, z, names))
        self.cache = {}

    def get(self, name):
        """(ClassFile, label) or (None, None)."""
        if name in self.cache:
            return self.cache[name]
        hit = (None, None)
        for label, z, names in self.jars:
            if name in names:
                hit = (ClassFile(z.read(name + ".class")), label)
                break
        self.cache[name] = hit
        return hit

    def cls(self, name):
        return self.get(name)[0]

    def where(self, name):
        return self.get(name)[1]

    def has_in(self, label, name):
        for lb, _z, names in self.jars:
            if lb == label and name in names:
                return True
        return False


class Audit(object):
    def __init__(self, lib, patch_names):
        self.lib = lib
        self.patch = patch_names
        self.errors, self.warnings, self.report = [], [], []
        self.api = {}                                # java.* class or member -> where found
        self.links = 0

    # ------------------------------------------------------------- hierarchy helpers
    def err(self, s):
        if s not in self.errors:
            self.errors.append(s)

    def warn(self, s):
        if s not in self.warnings:
            self.warnings.append(s)

    def supers(self, name):
        """All superclasses of name (nearest first), stopping at a missing one."""
        out = []
        c = self.lib.cls(name)
        while c is not None and c.super:
            out.append(c.super)
            c = self.lib.cls(c.super)
        return out

    def all_interfaces(self, name, seen=None):
        seen = set() if seen is None else seen
        c = self.lib.cls(name)
        if c is None:
            return []
        out = []
        for i in c.interfaces + ([c.super] if c.super else []):
            if i in seen:
                continue
            seen.add(i)
            ic = self.lib.cls(i)
            if ic is not None and ic.access & ACC_INTERFACE:
                out.append(i)
            out.extend(self.all_interfaces(i, seen))
        return out

    def missing_in_hierarchy(self, name):
        miss, todo, seen = [], [name], set()
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            seen.add(n)
            c = self.lib.cls(n)
            if c is None:
                miss.append(n)
                continue
            todo.extend(([c.super] if c.super else []) + c.interfaces)
        return miss

    def is_subclass(self, sub, sup):
        return sub == sup or sup in self.supers(sub)

    @staticmethod
    def declared(c, name, desc, method):
        for m in (c.methods if method else c.fields):
            if m.name == name and m.desc == desc:
                return m
        return None

    def resolve_field(self, owner, name, desc, seen=None):
        seen = set() if seen is None else seen
        if owner in seen:
            return None, None
        seen.add(owner)
        c = self.lib.cls(owner)
        if c is None:
            return None, None
        m = self.declared(c, name, desc, False)
        if m is not None:
            return owner, m
        for i in c.interfaces:
            d, m = self.resolve_field(i, name, desc, seen)
            if m is not None:
                return d, m
        if c.super:
            return self.resolve_field(c.super, name, desc, seen)
        return None, None

    def resolve_method(self, owner, name, desc, interface):
        c = self.lib.cls(owner)
        if c is None:
            return None, None
        if not interface:
            n = owner
            while n:
                cc = self.lib.cls(n)
                if cc is None:
                    break
                m = self.declared(cc, name, desc, True)
                if m is not None:
                    return n, m
                n = cc.super
            if name == "<init>":
                return None, None
        else:
            m = self.declared(c, name, desc, True)
            if m is not None:
                return owner, m
        for i in self.all_interfaces(owner):
            m = self.declared(self.lib.cls(i), name, desc, True)
            if m is not None:
                return i, m
        if interface:
            m = self.declared(self.lib.cls("java/lang/Object") or c, name, desc, True)
            if m is not None and m.access & ACC_PUBLIC:
                return "java/lang/Object", m
        return None, None

    def class_accessible(self, caller, target):
        c = self.lib.cls(target)
        return c is not None and (c.access & ACC_PUBLIC or pkg(caller) == pkg(target))

    def member_accessible(self, caller, decl, acc):
        if acc & ACC_PUBLIC or caller == decl:
            return True
        if acc & ACC_PRIVATE:
            return False
        if pkg(caller) == pkg(decl):
            return True
        if acc & ACC_PROTECTED:
            return self.is_subclass(caller, decl)
        return False

    def note_api(self, name, what):
        root = elem_class(name)
        if root and (root.startswith("java/") or root.startswith("javax/")):
            self.api[what] = self.lib.where(root) or "MISSING"

    # ------------------------------------------------------------- checks
    def check_class_ref(self, caller, name, where):
        root = elem_class(name)
        if root is None:
            return
        self.note_api(root, root)
        if self.lib.cls(root) is None:
            self.err("MISSING class %s (%s in %s)" % (root, where, caller))
        elif not self.class_accessible(caller, root):
            self.err("ACCESS class %s is not public (%s in %s)" % (root, where, caller))

    def check_ref(self, c, m, op, owner, name, desc, stock_caller=False):
        self.links += 1
        link = "%s.%s%s --%s--> %s.%s%s" % (c.name, m.name, m.desc, OPNAMES.get(op, op), owner, name, desc)
        if not stock_caller:
            self.report.append("LINK " + link)
        root = elem_class(owner)
        if owner.startswith("["):
            if name == "clone" or root is None:
                return
            owner = "java/lang/Object"
        oc = self.lib.cls(owner)
        if oc is None:
            self.err("MISSING class %s (%s)" % (owner, link))
            return
        for d in desc_classes(desc):
            self.check_class_ref(c.name, d, "descriptor of " + name)
        method = op not in (GETSTATIC, PUTSTATIC, GETFIELD, PUTFIELD)
        if method:
            if op == INVOKEINTERFACE and not oc.access & ACC_INTERFACE:
                self.err("KIND %s is a class, called with invokeinterface (%s)" % (owner, link))
            if op in (INVOKEVIRTUAL, INVOKESPECIAL, INVOKESTATIC) and oc.access & ACC_INTERFACE:
                self.err("KIND %s is an interface, called with %s (%s)" % (owner, OPNAMES[op], link))
            decl, mm = self.resolve_method(owner, name, desc, op == INVOKEINTERFACE)
        else:
            decl, mm = self.resolve_field(owner, name, desc)
        if mm is None:
            miss = self.missing_in_hierarchy(owner)
            extra = (" (hierarchy incomplete: %s)" % ", ".join(miss)) if miss else ""
            self.err("MISSING %s%s" % (link, extra))
            return
        self.note_api(decl, "%s.%s%s  [%s]" % (decl, name, desc, access_word(mm.access)))
        static_use = op in (GETSTATIC, PUTSTATIC, INVOKESTATIC)
        if static_use != bool(mm.access & ACC_STATIC):
            self.err("STATIC %s: target is %s (%s)" % (OPNAMES[op], access_word(mm.access), link))
        if not self.member_accessible(c.name, decl, mm.access):
            self.err("ACCESS %s.%s%s is %s (%s)" % (decl, name, desc, access_word(mm.access), link))
        if op in (PUTFIELD, PUTSTATIC) and mm.access & ACC_FINAL and decl != c.name:
            self.err("FINAL write to %s.%s (%s)" % (decl, name, link))
        if op == INVOKESPECIAL and name != "<init>" and mm.access & ACC_ABSTRACT:
            self.err("ABSTRACT invokespecial of %s.%s%s (%s)" % (decl, name, desc, link))
        if name == "<init>" and decl != owner:
            self.err("MISSING constructor %s.<init>%s (%s)" % (owner, desc, link))

    def check_code(self, c, stock_caller=False, only_owners=None):
        for m in c.methods:
            for pc, op, idx in c.instructions(m):
                if idx is None:
                    continue
                tag = c.tags[idx]
                if op in (GETSTATIC, PUTSTATIC, GETFIELD, PUTFIELD, INVOKEVIRTUAL, INVOKESPECIAL,
                          INVOKESTATIC, INVOKEINTERFACE):
                    owner, name, desc = c.ref(idx)
                    if only_owners is not None and owner not in only_owners:
                        continue
                    self.check_ref(c, m, op, owner, name, desc, stock_caller)
                elif stock_caller:
                    continue
                elif op in (NEW, ANEWARRAY, CHECKCAST, INSTANCEOF, MULTIANEWARRAY) or tag == 7:
                    if tag != 7:
                        continue
                    target = c.class_name(idx)
                    self.check_class_ref(c.name, target, "%s.%s %s" % (c.name, m.name, OPNAMES.get(op, op)))
                    if op == NEW:
                        tc = self.lib.cls(target)
                        if tc is not None and tc.access & (ACC_ABSTRACT | ACC_INTERFACE):
                            self.err("NEW of abstract class or interface %s in %s.%s" % (target, c.name, m.name))

    def check_hierarchy(self, c):
        if c.super:
            self.check_class_ref(c.name, c.super, "superclass")
            sc = self.lib.cls(c.super)
            if sc is not None:
                if sc.access & ACC_INTERFACE:
                    self.err("KIND superclass %s of %s is an interface" % (c.super, c.name))
                if sc.access & ACC_FINAL:
                    self.err("FINAL superclass %s of %s" % (c.super, c.name))
        for i in c.interfaces:
            self.check_class_ref(c.name, i, "interface")
            ic = self.lib.cls(i)
            if ic is not None and not ic.access & ACC_INTERFACE:
                self.err("KIND %s implements %s, which is a class" % (c.name, i))
        for f in c.fields:
            for d in desc_classes(f.desc):
                self.check_class_ref(c.name, d, "field " + f.name)
        for m in c.methods:
            for d in desc_classes(m.desc):
                self.check_class_ref(c.name, d, "method " + m.name)
        miss = self.missing_in_hierarchy(c.name)
        if miss:
            self.err("MISSING supertypes of %s: %s" % (c.name, ", ".join(miss)))
            return
        # overrides
        supers = self.supers(c.name)
        ifaces = self.all_interfaces(c.name)
        for m in c.methods:
            if m.name in ("<init>", "<clinit>") or m.access & (ACC_STATIC | ACC_PRIVATE):
                continue
            what = "%s.%s%s" % (c.name, m.name, m.desc)
            found = False
            for s in supers:
                sm = self.declared(self.lib.cls(s), m.name, m.desc, True)
                if sm is None or sm.access & ACC_PRIVATE:
                    continue
                if not sm.access & (ACC_PUBLIC | ACC_PROTECTED) and pkg(s) != pkg(c.name):
                    self.err("OVERRIDE %s does not override %s's package-private method" % (what, s))
                    found = True
                    break
                if sm.access & ACC_FINAL:
                    self.err("OVERRIDE %s overrides a final method of %s" % (what, s))
                if sm.access & ACC_STATIC:
                    self.err("OVERRIDE %s overrides a static method of %s" % (what, s))
                if rank(m.access) < rank(sm.access):
                    self.err("OVERRIDE %s is %s, weaker than %s in %s" % (what, access_word(m.access),
                                                                            access_word(sm.access), s))
                self.report.append("OVERRIDE %s -> %s (%s)" % (what, s, access_word(sm.access)))
                found = True
                break
            if not found:
                for i in ifaces:
                    if self.declared(self.lib.cls(i), m.name, m.desc, True) is not None:
                        if not m.access & ACC_PUBLIC:
                            self.err("OVERRIDE %s implements %s but is not public" % (what, i))
                        self.report.append("IMPLEMENTS %s -> %s" % (what, i))
                        found = True
                        break
            if not found and not m.access & ACC_SYNTHETIC:
                self.warn("NEW method %s overrides nothing (check the name and descriptor if it was meant to)"
                          % what)
        # abstract methods left unimplemented
        if c.access & (ACC_ABSTRACT | ACC_INTERFACE):
            return
        chain = [c.name] + supers
        abstract = []
        for n in chain + ifaces:
            for m in self.lib.cls(n).methods:
                if m.access & ACC_ABSTRACT:
                    abstract.append((n, m))
        for n, am in abstract:
            impl = None
            for k in chain:
                mm = self.declared(self.lib.cls(k), am.name, am.desc, True)
                if mm is not None and not mm.access & ACC_ABSTRACT:
                    impl = k
                    break
                if mm is not None:
                    break
            if impl is None:
                self.err("ABSTRACT %s.%s%s is not implemented in %s" % (n, am.name, am.desc, c.name))

    def check_replaced(self, ours, stock):
        """ours replaces stock (same name): keep every non-private member."""
        for kind, sm_list, om_list in (("field", stock.fields, ours.fields), ("method", stock.methods, ours.methods)):
            for sm in sm_list:
                om = None
                for x in om_list:
                    if x.name == sm.name and x.desc == sm.desc:
                        om = x
                        break
                line = "%s %s %s %s" % (kind, access_word(sm.access), sm.name, sm.desc)
                if om is None:
                    if sm.access & ACC_PRIVATE:
                        self.warn("REPLACED %s: private %s dropped: %s" % (ours.name, kind, line))
                    else:
                        self.err("REPLACED %s lacks the stock %s" % (ours.name, line))
                    continue
                same = (om.access & 0x0FFF) == (sm.access & 0x0FFF)
                self.report.append("REPLACED %s keeps %s%s" % (
                    ours.name, line, "" if same else "  (ours: %s)" % access_word(om.access)))
                if bool(om.access & ACC_STATIC) != bool(sm.access & ACC_STATIC):
                    self.err("REPLACED %s %s: static kind differs" % (ours.name, line))
                if rank(om.access) < rank(sm.access):
                    self.err("REPLACED %s %s: ours is %s" % (ours.name, line, access_word(om.access)))
                elif not same:
                    self.warn("REPLACED %s %s: flags differ, ours %s" % (ours.name, line, access_word(om.access)))
            for om in om_list:
                if not any(x.name == om.name and x.desc == om.desc for x in sm_list):
                    if om.access & ACC_PRIVATE or om.access & ACC_SYNTHETIC:
                        self.report.append("REPLACED %s adds private %s %s%s" % (ours.name, kind, om.name, om.desc))
                    else:
                        self.warn("REPLACED %s adds non-private %s %s %s" % (
                            ours.name, kind, access_word(om.access), om.name + om.desc))
        if ours.super != stock.super:
            self.err("REPLACED %s: superclass %s, stock %s" % (ours.name, ours.super, stock.super))
        if sorted(ours.interfaces) != sorted(stock.interfaces):
            self.err("REPLACED %s: interfaces %s, stock %s" % (ours.name, ours.interfaces, stock.interfaces))
        if (ours.access & 0x0611) != (stock.access & 0x0611):
            self.err("REPLACED %s: class flags %s, stock %s" % (ours.name, class_word(ours.access),
                                                               class_word(stock.access)))

    def j9_scan(self, c, versions):
        where = c.name
        if c.major not in versions:
            self.err("J9 %s: class version %d.%d (accepted: %s)" % (where, c.major, c.minor,
                                                                    ",".join(str(v) for v in sorted(versions))))
        if c.access & (ACC_ENUM | ACC_ANNOTATION):
            self.err("J9 %s: enum or annotation class" % where)
        for an, _b in c.attrs:
            if an in ("Signature", "RuntimeVisibleAnnotations", "RuntimeInvisibleAnnotations",
                      "BootstrapMethods", "NestHost", "NestMembers", "Module", "Record",
                      "PermittedSubclasses"):
                self.err("J9 %s: class attribute %s" % (where, an))
        for f in c.fields:
            for an, _b in f.attrs:
                if an in ("Signature", "RuntimeVisibleAnnotations", "RuntimeInvisibleAnnotations"):
                    self.err("J9 %s.%s: field attribute %s" % (where, f.name, an))
        for i, tag in enumerate(c.tags):
            if tag in (15, 16, 17, 18, 19, 20):
                self.err("J9 %s: constant pool entry of tag %d (method handle / dynamic / module)" % (where, tag))
            if tag == 7 and elem_class(c.class_name(i)) == "java/lang/StringBuilder":
                self.err("J9 %s: uses java/lang/StringBuilder (string \"+\"?)" % where)
            if tag == 7 and elem_class(c.class_name(i)) in ("java/lang/Iterable", "java/lang/Enum",
                                                            "java/lang/invoke/LambdaMetafactory"):
                self.err("J9 %s: uses %s (Java 5+)" % (where, c.class_name(i)))
        for m in c.methods:
            what = "%s.%s%s" % (where, m.name, m.desc)
            if m.access & (ACC_BRIDGE | ACC_VARARGS):
                self.err("J9 %s: bridge or varargs method (Java 5+)" % what)
            if m.name == "class$" or (m.access & ACC_SYNTHETIC and m.name.startswith("class$")):
                self.err("J9 %s: synthetic class$ (a class literal)" % what)
            for an, _b in m.attrs:
                if an in ("Code/StackMapTable", "Code/StackMap"):
                    self.err("J9 %s: %s attribute" % (what, an[5:]))
                if an in ("Signature", "RuntimeVisibleAnnotations", "RuntimeInvisibleAnnotations",
                          "RuntimeVisibleParameterAnnotations", "AnnotationDefault", "MethodParameters",
                          "Code/LocalVariableTypeTable"):
                    self.err("J9 %s: attribute %s (Java 5+)" % (what, an))
            for pc, op, idx in c.instructions(m):
                if op == INVOKEDYNAMIC or op in (0xCA, 0xFE, 0xFF):
                    self.err("J9 %s: opcode 0x%02x at %d" % (what, op, pc))
                if op in (LDC, LDC_W) and c.tags[idx] in (7, 16, 15, 17):
                    self.err("J9 %s: ldc of a class / method type / handle at %d (class literal)" % (what, pc))
                if op == INVOKESTATIC:
                    owner, name, desc = c.ref(idx)
                    if owner in BOXES and name == "valueOf" and desc[1] in "IJSBCZFD" and desc[2] == ")":
                        self.err("J9 %s: boxing %s.valueOf%s at %d" % (what, owner, desc, pc))
                    if owner == "java/lang/Class" and name == "forName":
                        self.warn("J9 %s: Class.forName at %d (class literal of an old javac?)" % (what, pc))


def main(argv):
    args = list(argv[1:])
    opts = {"j9": False, "versions": "46,47,48", "callers": True, "report": None, "ref_label": "reference library"}
    jars = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--j9":
            opts["j9"] = True
        elif a == "--versions":
            i += 1
            opts["versions"] = args[i]
        elif a == "--no-stock-callers":
            opts["callers"] = False
        elif a == "--report":
            i += 1
            opts["report"] = args[i]
        elif a == "--ref-label":
            i += 1
            opts["ref_label"] = args[i]
        elif a.startswith("--"):
            print(__doc__)
            return 2
        else:
            jars.append(a)
        i += 1
    if len(jars) < 2:
        print(__doc__)
        return 2
    patch_path, stock_path, refs = jars[0], jars[1], jars[2:]
    lib = Library([("patch", patch_path), ("stock", stock_path)]
                  + [("%s %d" % (opts["ref_label"], k + 1) if len(refs) > 1 else opts["ref_label"], r)
                     for k, r in enumerate(refs)])
    patch_names = sorted(lib.jars[0][2])
    stock_names = lib.jars[1][2]
    a = Audit(lib, set(patch_names))
    versions = set(int(v) for v in opts["versions"].split(","))

    with zipfile.ZipFile(patch_path) as z:
        other = [n for n in z.namelist() if not n.endswith(".class") and not n.endswith("/")]
    for n in other:
        a.report.append("NON-CLASS entry %s" % n)

    for n in patch_names:
        c = lib.cls(n)
        a.report.append("CLASS %s version %d.%d %s extends %s%s" % (
            n, c.major, c.minor, class_word(c.access), c.super,
            (" implements " + ", ".join(c.interfaces)) if c.interfaces else ""))
        a.check_hierarchy(c)
        a.check_code(c)
        if opts["j9"]:
            a.j9_scan(c, versions)

    replaced = [n for n in patch_names if n in stock_names]
    stock_z = lib.jars[1][1]
    for n in replaced:
        a.check_replaced(lib.cls(n), ClassFile(stock_z.read(n + ".class")))
    callers = 0
    if opts["callers"] and replaced:
        needles = [n.encode("utf-8") for n in replaced]
        for entry in stock_z.namelist():
            if not entry.endswith(".class") or entry[:-6] in a.patch:
                continue
            data = stock_z.read(entry)
            if not any(x in data for x in needles):
                continue
            c = ClassFile(data)
            callers += 1
            a.report.append("STOCK CALLER %s" % c.name)
            if c.super in replaced:
                a.err("STOCK %s extends the replaced class %s: not audited" % (c.name, c.super))
            a.check_code(c, stock_caller=True, only_owners=set(replaced))

    out = []
    out.append("patch classes: %d (%s)" % (len(patch_names), ", ".join(patch_names)))
    out.append("replaced stock classes: %s" % (", ".join(replaced) or "none"))
    out.append("stock classes referring to them: %d" % callers)
    out.append("member links checked: %d" % a.links)
    api_lines = sorted(a.api.items())
    by_src = {}
    for _k, v in api_lines:
        by_src[v] = by_src.get(v, 0) + 1
    out.append("java.*/javax.* classes and members used: %d (%s)" % (
        len(api_lines), ", ".join("%s: %d" % (k, v) for k, v in sorted(by_src.items()))))
    for k, v in api_lines:
        if v != "stock":
            line = "JAVA API %s not in the stock jar, found in: %s" % (k, v)
            if v == "MISSING":
                a.err(line)
            else:
                a.warn(line)
    for w in a.warnings:
        out.append("WARNING " + w)
    for e in a.errors:
        out.append("ERROR " + e)
    out.append("linkage audit: %d errors, %d warnings%s" % (len(a.errors), len(a.warnings),
                                                            " (with J9 bytecode check)" if opts["j9"] else ""))
    print("\n".join(out))
    if opts["report"]:
        with open(opts["report"], "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(out) + "\n\n")
            fh.write("\n".join(a.report) + "\n\n")
            for k, v in api_lines:
                fh.write("JAVA %s  <- %s\n" % (k, v))
    return 1 if a.errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
