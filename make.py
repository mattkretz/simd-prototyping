#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright © 2025–2026 GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
#                       Matthias Kretz <m.kretz@gsi.de>

"""make.py — on-the-fly ninja driver for the simd test matrix.

Usage:
    ./make.py                          # build the library
    ./make.py help                     # list named + check-* targets
    ./make.py help-checks              # list every check/<test>.<arch>/<type>.<width> target
    ./make.py <target> [<targets...>]  # one or more targets listed by help / help-checks

Options:
    --generate out.ninja               # write the build.ninja to a file and exit
    FLAGS="-m32 -Dfoo=1"               # append compiler flags to cxxflags
    SIM=qemu-i386                      # run test executables under a command
    -j N / --jobs N                    # passed to ninja
    -k N / --keep-going N              # passed to ninja
    -l x / --load-factor x             # passed to ninja

Requirements: python3 (stdlib only), ninja >= 1.11
"""

from __future__ import annotations

import glob
import os
import random
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn, Sequence

# ---------------------------------------------------------------------------

EXCLUDED_TESTS = frozenset({"complex-math"})

DEFAULT_ARCHS = (
    "x86-64",
    "x86-64-v2",
    "ivybridge",
    "x86-64-v3",
    "x86-64-v4",
    "graniterapids",
)

INT_TESTTYPES = (
    "signed-char",
    "unsigned-char",
    "signed-short",
    "unsigned-short",
    "signed-int",
    "unsigned-int",
    "signed-long-long",
    "unsigned-long-long",
)

#: float16_t and complex-float16_t are dropped for clang in
#: drop_float16_types()
FLOAT_TESTTYPES = (
    "double",
    "float",
    "float16_t",
)

COMPLEX_TESTTYPES = (
    "complex-double",
    "complex-float",
    "complex-float16_t",
)

LIB_ARCHS = ("v1", "v2", "v3a", "v3b", "v4")

LIB_ARCH_FLAGS: dict[str, str] = {
    "v1": "-march=x86-64 -mtune=generic",
    "v2": "-msse4.1 -mtune=generic",
    "v3a": "-mavx -mtune=ivybridge",
    "v3b": "-march=x86-64-v3 -mtune=znver3",
    "v4": "-march=x86-64-v4 -mtune=znver5 -mavx512fp16",
}

DEFAULT_WIDTHS = tuple(range(1, 65))

ALL_TYPES = frozenset(INT_TESTTYPES) \
        | frozenset(FLOAT_TESTTYPES) \
        | frozenset(COMPLEX_TESTTYPES)


def fail(msg: str) -> NoReturn:
    print(f"make.py: error: {msg}", file=sys.stderr)
    sys.exit(1)


#: A ``$name`` variable reference (kept as-is) or a single char that needs
#: escaping (``$``, space, ``;``, ``#``).  The reference alternative is tried
#: first so ``$srcdir`` is not mistaken for a literal ``$``.
_NINJA_ESCAPE = re.compile(r"(\$[a-zA-Z_][a-zA-Z0-9_]*|[$ ;#])")


def ninja_escape(s: str) -> str:
    """Escape a string for emission into a ninja build file.

    space -> ``$ ``, ``;`` -> ``$;``, ``#`` -> ``$#``, and a literal ``$``
    -> ``$$``.  A ``$`` that begins a variable reference (``$name``) is
    preserved, so ``$srcdir`` stays a reference rather than becoming
    ``$$srcdir``.
    """
    def repl(m: re.Match) -> str:
        c = m.group(0)
        if len(c) > 1:
            return c  # $name variable reference: keep as-is
        return {"$": "$$", " ": "$ ", ";": "$;", "#": "$#"}[c]
    return _NINJA_ESCAPE.sub(repl, s)


def var_escape(s: str) -> str:
    """Escape a value for a top-level ``var = value`` definition.

    Only ``$`` needs escaping (as ``$$``).  Unlike a command line, a
    variable value may hold raw space/``;``/``#`` — the ``$ ``/``$;``/``$#``
    escapes are *illegal* there — so ``ninja_escape`` must not be used for
    variable values (the TTY labels contain ``;`` from their ANSI codes).
    """
    return s.replace("$", "$$")


def gettype(token: str) -> str:
    """Map a type name as used in a filename to its C++ spelling."""
    t = token
    t = t.replace("complex-float16_t", "std::complex<float16_t>")
    t = t.replace("complex-float", "std::complex<float>")
    t = t.replace("complex-double", "std::complex<double>")
    return t.replace("-", " ")


@dataclass(frozen=True)
class TestInfo:
    name: str
    is_int: bool
    is_float: bool
    is_complex: bool
    no_fast_math: bool

    @property
    def types(self) -> tuple[str, ...]:
        result: list[str] = []
        if self.is_complex:
            result.extend(COMPLEX_TESTTYPES)
        if self.is_float:
            result.extend(FLOAT_TESTTYPES)
        if self.is_int:
            result.extend(INT_TESTTYPES)
        return tuple(result)


@dataclass(frozen=True)
class TestSetup:
    fast_math: bool
    test: str
    arch: str
    type: str  # not the C++ spelling
    width: int

    @property
    def prefix(self) -> str:
        return "fast-math." if self.fast_math else ""

    @property
    def object(self) -> str:
        return f"{self.prefix}{self.test}.{self.arch}/{self.type}.{self.width}.o"

    @property
    def exe(self) -> str:
        return f"{self.prefix}{self.test}.{self.arch}/{self.type}.{self.width}.exe"

    @property
    def hpp(self) -> str:
        return f"{self.arch}.{self.prefix}hpp"

    @property
    def pch(self) -> str:
        return self.hpp + ".gch"

    @property
    def check_target(self) -> str:
        return f"check/{self.prefix}{self.test}.{self.arch}/{self.type}.{self.width}"

    @property
    def failed_check_target(self) -> str:
        return self.check_target + ".failed"


def scan_tests(srcdir: Path) -> list[str]:
    tests_dir = srcdir / "tests"
    if not tests_dir.is_dir():
        fail(f"tests directory not found: {tests_dir}")
    names = {p.stem for p in tests_dir.glob("*.cpp")}
    return sorted(names - EXCLUDED_TESTS)


def scan_lib_sources(srcdir: Path) -> list[str]:
    lib_dir = srcdir / "lib"
    if not lib_dir.is_dir():
        fail(f"lib directory not found: {lib_dir}")
    return sorted(p.stem for p in lib_dir.glob("*.cpp"))


def scan_codegen_sources(srcdir: Path) -> list[str]:
    codegen_dir = srcdir / "codegen"
    if not codegen_dir.is_dir():
        fail(f"codegen directory not found: {codegen_dir}")
    return sorted(p.stem for p in codegen_dir.glob("*.c++"))


REQUIRES_FLOAT_OR_COMPLEX = re.compile(r"// *requires (float|complex)")
REQUIRES_INT_OR_COMPLEX = re.compile(r"// *requires (int|complex)")
REQUIRES_INT_OR_FLOAT = re.compile(r"// *requires (int|float)")
NO_FAST_MATH = re.compile(r"// no-fast-math")

def classify_test(srcdir: Path, name: str) -> TestInfo:
    text = (srcdir / "tests" / f"{name}.cpp").read_text(encoding="utf-8")
    return TestInfo(
        name=name,
        is_int=REQUIRES_FLOAT_OR_COMPLEX.search(text) is None,
        is_float=REQUIRES_INT_OR_COMPLEX.search(text) is None,
        is_complex=REQUIRES_INT_OR_FLOAT.search(text) is None,
        no_fast_math=NO_FAST_MATH.search(text) is not None,
    )


def build_testsetup(testinfos: Sequence[TestInfo], widths: Sequence[int],
                    archs: Sequence[str], fast_math: bool | None = None) -> list[TestSetup]:
    tests: list[TestSetup] = []
    for t in testinfos:
        if fast_math and t.no_fast_math: # Compiling a no-fast-math test with -ffast-math is nonsensical
            continue
        for w in widths:
            for y in t.types:
                for a in archs:
                    if fast_math is None:
                        tests.append(TestSetup(False, t.name, a, y, w))
                        if not t.no_fast_math:
                            tests.append(TestSetup(True, t.name, a, y, w))
                    else:
                        tests.append(TestSetup(fast_math, t.name, a, y, w))
    return tests


# ---------------------------------------------------------------------------
# Build directory + compiler guard

def setup_objdir(srcdir: Path) -> Path:
    # set up ./obj and ./check -> ./obj/check
    obj = srcdir / "obj"
    if obj.is_dir():
        pass # assume everything is set up as it should be
    elif obj.exists() and not obj.is_symlink():
        fail(f"Remove {obj} so that I can set it up.")
    else:
        if obj.is_symlink():
            obj.unlink()
        real_obj = obj
        subst = os.environ.get("SIMD_OBJ_SUBST", "")
        if subst:
            proc = subprocess.run(["sed", subst], input=str(srcdir) + "\n", capture_output=True, text=True)
            if proc.returncode != 0:
                fail(f"SIMD_OBJ_SUBST sed expression failed: {subst!r}")
            result = proc.stdout.strip()
            if not result:
                fail(f"SIMD_OBJ_SUBST produced an empty build directory: {subst!r}")
            real_obj = Path(result)
        real_obj.mkdir(parents=True, exist_ok=True)
        if real_obj != obj:
            obj.symlink_to(real_obj)
    checkdir = srcdir / "check"
    if checkdir.is_dir() and not checkdir.is_symlink():
        (obj / "check").symlink_to(checkdir)
    elif checkdir.exists() and not checkdir.is_symlink():
        fail(f"Clean up {checkdir} so that I can set it up as symlink")
    elif checkdir.resolve() != (obj / "check").resolve():
        if checkdir.is_symlink():
            checkdir.unlink()
        (obj / "check").mkdir(exist_ok=True)
        checkdir.symlink_to("obj/check")
    return obj


def cxx_version(cxx: str) -> str:
    proc = subprocess.run([cxx, "--version"], capture_output=True, text=True)
    if proc.returncode != 0:
        fail(f"`{cxx} --version` failed with exit code {proc.returncode}")
    lines = proc.stdout.splitlines()
    return lines[0] if lines else ""


def detect_compiler(version: str) -> str:
    if "clang" in version:
        return "clang"
    if "g++" in version or "GCC" in version:
        return "gcc"
    return "unknown"


def version_key(version: str) -> tuple[int, ...]:
    """Make versions sortable."""
    parts: list[int] = []
    for comp in version.split("."):
        m = re.match(r"\d+", comp)
        if m is None:
            break
        parts.append(int(m.group(0)))
    return tuple(parts)


def clang_gcc_toolchain() -> str:
    toolchain = os.environ.get("CLANG_GCC_TOOLCHAIN", "")
    if not toolchain:
        # search for the best GCC/libstdc++ we can guess
        candidates: list[tuple[tuple[int, ...], str, str]] = []
        for pattern in (
            str(Path.home() / ".local" / "gcc*" / "bin" / "g++"),
            "/usr/local/bin/g++*",
            "/usr/bin/g++*",
        ):
            for path in sorted(glob.glob(pattern)):
                if not os.access(path, os.X_OK):
                    continue
                try:
                    proc = subprocess.run([path, "-dumpversion"], capture_output=True, text=True)
                except OSError:
                    continue
                if proc.returncode != 0:
                    continue
                key = version_key(proc.stdout.strip())
                if not key or key[0] < 16:
                    continue
                vproc = subprocess.run([path, "--version"], capture_output=True, text=True)
                lines = vproc.stdout.splitlines()
                m = re.search(r"[0-9]{8}", lines[0]) if lines else None
                candidates.append((key, m.group(0) if m else "", path))
        if not candidates:
            fail("No GCC >= 16 found for clang. Set CLANG_GCC_TOOLCHAIN to a suitable g++ path.")
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        toolchain = candidates[0][2]
    proc = subprocess.run(
        [toolchain, "-print-prog-name=cc1plus"], capture_output=True, text=True
    )
    prefix = re.sub(r"/libexec/gcc/.*/cc1plus$", "", proc.stdout.strip())
    return os.path.abspath(prefix)


def drop_float16_types() -> None:
    global FLOAT_TESTTYPES, COMPLEX_TESTTYPES, ALL_TYPES
    FLOAT_TESTTYPES = tuple(t for t in FLOAT_TESTTYPES if t != "float16_t")
    COMPLEX_TESTTYPES = tuple(t for t in COMPLEX_TESTTYPES if t != "complex-float16_t")
    ALL_TYPES = frozenset(INT_TESTTYPES) | frozenset(FLOAT_TESTTYPES) | frozenset(COMPLEX_TESTTYPES)


def compiler_guard(build_dir: Path, version: str) -> None:
    """
    The compiler version is stored in ``.cxx_version``.  On a mismatch, the
    PCHs are removed and the ``.cxx_version`` file is rewritten.
    """
    vf = build_dir / ".cxx_version"
    if not vf.is_file():
        vf.write_text(version, encoding="utf-8")
        return
    stored = vf.read_text(encoding="utf-8")
    if stored != version:
        removed = list(build_dir.glob("**/*.hpp.gch"))
        for g in removed:
            g.unlink()
        print(
            f'make.py: Remove PCH because the compiler changed from '
            f'"{stored}" to "{version}". '
            f"({', '.join(str(g.relative_to(build_dir)) for g in removed) if removed else 'no PCH to remove'})",
            file=sys.stderr,
        )
        vf.write_text(version, encoding="utf-8")


# ---------------------------------------------------------------------------
# Minimal build.ninja emission


@dataclass(frozen=True)
class Labels:
    build: str
    pch: str
    link: str
    run: str


def make_labels(tty: bool) -> Labels:
    if tty:
        return Labels(
                build="\x1b[1;34mBuild\x1b[0m    ",
                pch  ="\x1b[1;34mPre-compile\x1b[0m",
                link ="\x1b[1;33mLink\x1b[0m     ",
                run  ="\x1b[1;32mRun\x1b[0m",
                )
    else:
        return Labels(
                build="Build    ",
                pch  ="Pre-compile",
                link ="Link     ",
                run  ="Run"
                )


class Build:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self._emitted: set[str] = set()

    def add(
        self,
        out: str,
        rule: str,
        inputs: Sequence[str] = (),
        deps: Sequence[str] = (),
        order_only: Sequence[str] = (),
        variables: dict[str, str] | None = None,
    ) -> str:
        edge = f"build {ninja_escape(out)}: {rule}"
        if inputs:
            edge += " " + " ".join(ninja_escape(i) for i in inputs)
        if deps:
            edge += " | " + " ".join(ninja_escape(i) for i in deps)
        if order_only:
            edge += " || " + " ".join(ninja_escape(o) for o in order_only)
        if edge in self._emitted:
            return out
        self._emitted.add(edge)
        self.lines.append(edge)
        if variables:
            for k, v in variables.items():
                self.lines.append(f"  {k} = {v}".rstrip())
        return out


def emit_lib_edges(build: Build, srcdir: Path) -> None:
    lib_srcs = scan_lib_sources(srcdir)
    objects: list[str] = []
    for libarch in LIB_ARCHS:
        archflags = LIB_ARCH_FLAGS[libarch]
        hpp: dict[str, str] = {}
        edge_flags: dict[str, str] = {}
        for suffix, extra_flags in (("", ""), ("_fast", "-O2 -ffast-math"),
                                    ("_finite", "-ffinite-math-only")):
            flags = f"{archflags} {extra_flags}".strip()
            edge_flags[suffix] = f"-U_GLIBCXX_ASSERTIONS {flags} -I $srcdir/include"
            hpp[suffix] = f"{libarch}/libsupport{suffix}.hpp"
            build.add(hpp[suffix], "libsupport_hpp", order_only=["print_compiler_info"])
            build.add(hpp[suffix] + ".gch", "compile_pch", [hpp[suffix]],
                      variables={"flags": edge_flags[suffix]})
        for src in lib_srcs:
            is_fast = src.endswith("_fast")
            s = "_fast" if is_fast else ""
            src_path = f"$srcdir/lib/{src}.cpp"
            objects.append(
                build.add(f"{libarch}/{src}.o", "compile_lib", [src_path], [hpp[s] + ".gch"],
                          variables={"flags": edge_flags[s], "hpp": hpp[s]}))
            if is_fast:
                continue
            objects.append(
                build.add(f"{libarch}/finite-{src}.o", "compile_lib", [src_path], [hpp["_finite"] + ".gch"],
                          variables={"flags": edge_flags["_finite"], "hpp": hpp["_finite"]}))
    build.add("libsimd.a", "ar", objects)
    build.add("libsimd.so", "shared", objects)


def emit_pch_edges(build: Build, srcdir: Path, archs: set[str], need_fast_math: bool) -> None:
    test_cpp = [f"$srcdir/tests/{name}.cpp" for name in scan_tests(srcdir)]
    for arch in sorted(archs):
        hpp = f"{arch}.hpp"
        hpp_gch = f"{arch}.hpp.gch"
        build.add(hpp, "gen_pch_hpp", test_cpp + ["$srcdir/tests/unittest.h", "$srcdir/tests/unittest_pch.h"])
        build.add(hpp_gch, "compile_pch", [hpp], variables={"flags": f"-march={arch}"})
        if need_fast_math:
            fm_hpp = f"{arch}.fast-math.hpp"
            fm_gch = f"{arch}.fast-math.hpp.gch"
            build.add(fm_hpp, "cp", [hpp])
            build.add(fm_gch, "compile_pch", [fm_hpp], variables={"flags": f"-ffast-math -march={arch}"})


def emit_test_edges(build: Build, tests: Sequence[TestSetup]) -> list[str]:
    """Set up .o -> .exe -> check targets and return all leaves."""
    checks: list[str] = []
    for c in tests:
        fastmath = "-ffast-math" if c.fast_math else ""
        build.add(c.object, "compile", [f"$srcdir/tests/{c.test}.cpp"], [c.pch],
            variables = {
                "arch": c.arch,
                "type": gettype(c.type),
                "width": str(c.width),
                "hpp": c.hpp,
                "fastmath": fastmath,
            })
        build.add(c.exe, "link", [c.object, "libsimd.a"],
            variables={"arch": c.arch, "fastmath": fastmath, "o": c.object})
        checks.append(build.add(c.check_target, "run", [c.exe]))
    return checks


def emit_constexpr_edges(build: Build, archs: Sequence[str]) -> list[str]:
    s_targets: list[str] = []
    for arch in sorted(archs):
        hpp = f"{arch}.hpp"
        for name, src in (("constexpr", "constexpr_tests.cpp"),
                          ("math-traits", "math-traits_tests.cpp")):
            s_targets.append(build.add(
                f"{name}.{arch}.s", "compile_s", ["$srcdir/" + src], [hpp + ".gch"],
                variables={"flags": f"-march={arch} -include {hpp}"},
            ))
    s_targets.append(build.add(
        "generic-traits.s", "compile_s", ["$srcdir/generic-traits_tests.cpp"],
        variables={"flags": ""},
    ))
    return s_targets


def emit_codegen_edges(build: Build, srcdir: Path, names: Sequence[str]) -> list[str]:
    checks: list[str] = []
    for name in names:
        s = build.add(f"codegen.{name}.s", "compile_codegen_s",
                      [f"$srcdir/codegen/{name}.c++"])
        checks.append(build.add(
            f"check-codegen-{name}", "run_codegen_check",
            [s, "$srcdir/codegen/check.sh"], variables={"name": name}))
    return checks


# ---------------------------------------------------------------------------
# Target resolution


def try_parse_testsetup(base: str) -> TestSetup | None:
    """Parse ``[fast-math.]<test>.<arch>/<type>.<width>`` into a TestSetup.

    Returns None when ``base`` does not have the expected shape (missing
    slash/dots, unknown type, or a non-numeric width) instead of exiting, so
    it can be used to filter filesystem results.
    """
    if "/" not in base:
        return None
    dir_part, file_part = base.rsplit("/", 1)
    fast_math = dir_part.startswith("fast-math.")
    if fast_math:
        dir_part = dir_part[len("fast-math.") :]
    if not "." in file_part or not "." in dir_part:
        return None
    test, arch = dir_part.rsplit(".", 1)
    type_tok, width_s = file_part.rsplit(".", 1)
    if not width_s.isdigit() or type_tok not in ALL_TYPES:
        return None
    return TestSetup(fast_math, test, arch, type_tok, int(width_s))


def parse_testsetup(base: str) -> TestSetup:
    """Parse ``[fast-math.]<test>.<arch>/<type>.<width>`` into a TestSetup,
    failing if it does not have the expected shape."""
    setup = try_parse_testsetup(base)
    if setup is None:
        fail(f"invalid target: {base}")
    return setup


def handle_bulk(name: str, srcdir: Path, build: Build) -> list[str]:
    testinfos = [classify_test(srcdir, n) for n in scan_tests(srcdir)]
    if name == "check-fast-math":
        tests = build_testsetup(testinfos, DEFAULT_WIDTHS, DEFAULT_ARCHS, True)
    elif name == "check":
        tests = build_testsetup(testinfos, DEFAULT_WIDTHS, DEFAULT_ARCHS, False)
    else:
        tests = build_testsetup(testinfos, DEFAULT_WIDTHS, DEFAULT_ARCHS)
    random.shuffle(tests)
    if name == "ci":
        tests = tests[: 5 * len(testinfos)]
    elif name == "check1":
        tests = tests[: (len(tests) + 99) // 100]
    elif name == "check10":
        tests = tests[: (len(tests) + 9) // 10]
    elif name == "check-untested":
        tests = [t for t in tests
                 if not (srcdir / t.check_target).exists()
                 and not (srcdir / t.failed_check_target).exists()]
    checks: list[str] = []
    if name != "check-untested":
        checks = emit_constexpr_edges(build, DEFAULT_ARCHS)
    checks += emit_test_edges(build, tests)
    build.add(name, "phony", checks)
    return [name]


def handle_check_constexpr(build: Build) -> list[str]:
    s_targets = emit_constexpr_edges(build, DEFAULT_ARCHS)
    build.add("check-constexpr", "phony", s_targets)
    return ["check-constexpr"]


def handle_check_codegen(name: str, srcdir: Path, build: Build) -> list[str]:
    all_names = scan_codegen_sources(srcdir)
    if name == "check-codegen":
        checks = emit_codegen_edges(build, srcdir, all_names)
        build.add("check-codegen", "phony", checks)
        return ["check-codegen"]
    elif name.startswith("check-codegen-"):
        name = name[len("check-codegen-"):]
    if name not in all_names:
        fail(f"unknown codegen test: {name}")
    emit_codegen_edges(build, srcdir, [name])
    return [f"check-codegen-{name}"]


def handle_check_filter(name: str, srcdir: Path, build: Build) -> list[str]:
    suffix = name[len("check-"):]
    fast_math = False
    test = type_tok = arch = None
    width: int | None = None
    for tok in suffix.split("."):
        if tok == "fast-math":
            fast_math = True
        elif tok in ALL_TYPES:
            if type_tok is not None:
                fail(f"duplicate type in check-{suffix}: {tok}")
            type_tok = tok
        elif tok.isdigit(): # allow arbitrary width
            if width is not None:
                fail(f"duplicate width in check-{suffix}: {tok}")
            width = int(tok)
        elif (srcdir / "tests" / f"{tok}.cpp").is_file():
            if test is not None:
                fail(f"duplicate test in check-{suffix}: {tok}")
            test = tok
        elif tok in DEFAULT_ARCHS: # TODO: maybe allow arbitrary archs?
            if arch is not None:
                fail(f"duplicate arch in check-{suffix}: {tok}")
            arch = tok
        else:
            fail(
                f"unknown token {tok!r} in check-{suffix} (expected a "
                "test, type, width, or arch)"
            )
    if test is not None:
        testinfos = [classify_test(srcdir, test)]
    else:
        testinfos = [classify_test(srcdir, n) for n in scan_tests(srcdir)]
    widths = (width,) if width is not None else DEFAULT_WIDTHS
    archs = (arch,) if arch is not None else DEFAULT_ARCHS
    tests: list[TestSetup] = []
    for t in testinfos:
        if fast_math and t.no_fast_math: # Compiling a no-fast-math test with -ffast-math is nonsensical
            continue
        for w in widths:
            for a in archs:
                if type_tok is None:
                    for y in t.types:
                        tests.append(TestSetup(fast_math, t.name, a, y, w))
                elif type_tok in t.types:
                    tests.append(TestSetup(fast_math, t.name, a, type_tok, w))
    random.shuffle(tests)
    checks = emit_test_edges(build, tests)
    build.add(name, "phony", checks)
    return [name]


def handle_check_status(name: str, srcdir: Path, build: Build) -> list[str]:
    check_dir = srcdir / "check"
    look_for_failed = name == "check-failed"
    setups: list[TestSetup] = []
    for path in sorted(check_dir.rglob("*")):
        if not path.is_file():
            continue
        target = path.relative_to(check_dir).as_posix()
        if target.endswith(".failed"):
            if not look_for_failed:
                continue
            target = target[: -len(".failed")]
        elif look_for_failed:
            continue
        setup = try_parse_testsetup(target)
        if setup:
            setups.append(setup)
    if name == "check-passed":
        random.shuffle(setups)
    testnames = set(scan_tests(srcdir))
    archs = set(DEFAULT_ARCHS)
    tests = [s for s in setups if s.arch in archs and s.test in testnames]
    checks = emit_test_edges(build, tests)
    build.add(name, "phony", checks)
    return [name]


def handle_literal(t: str, srcdir: Path, build: Build) -> list[str]:
    t = t.removeprefix("obj/")
    ret = [t]
    t = t.removeprefix("check/")
    t = t.removesuffix(".o")
    t = t.removesuffix(".exe")
    emit_test_edges(build, [parse_testsetup(t)])
    return ret


# ---------------------------------------------------------------------------
# Main


def is_num(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def split_ninja_opts(argv: Sequence[str]) -> tuple[list[str], list[str]]:
    """Split argv into (ninja_opts, targets).

    Pulls the ninja options ``-j``/``--jobs``, ``-k``/``--keep-going`` and
    ``-l``/``--load-factor`` (each taking a value, in separated ``-j 8`` or
    attached ``-j8`` form) out of ``argv``, returning them ready to splice
    into the ninja command.  Everything else is a target.  Values are passed
    through verbatim; ninja validates them.
    """
    short = ("-j", "-k", "-l")
    long = ("--jobs", "--keep-going", "--load-factor")
    ninja_opts: list[str] = []
    targets: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in short or a in long:
            if i + 1 >= len(argv):
                fail(f"{a} requires a value")
            ninja_opts += [a, argv[i + 1]]
            i += 2
        elif a[:2] in short and len(a) > 2 and is_num(a[2:]):
            ninja_opts += [a[:2], a[2:]]
            i += 1
        else:
            targets.append(a)
            i += 1
    return ninja_opts, targets


def extract_generate(argv: Sequence[str]) -> tuple[str | None, list[str]]:
    """Extract ``--generate FILE`` from anywhere in ``argv``.

    Handles both the separated (``--generate FILE``) and attached
    (``--generate=FILE``) forms.  Returns ``(file, remaining_argv)`` where
    ``file`` is None if the option is absent.  ``--generate`` without a value
    is an error.
    """
    file: str | None = None
    rest: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--generate":
            if i + 1 >= len(argv):
                fail("--generate requires a value")
            file = argv[i + 1]
            i += 2
        elif a.startswith("--generate="):
            file = a[len("--generate="):]
            i += 1
        else:
            rest.append(a)
            i += 1
    return file, rest


def resolve_var(name: str, argv: Sequence[str]) -> tuple[str | None, list[str]]:
    value: str | None = None
    rest: list[str] = []
    for a in argv:
        if a == name:
            fail(f"{name} requires a value (use {name}=<value>)")
        elif a.startswith(f"{name}="):
            if value is None:
                value = a[len(name) + 1:]
            else:
                fail(f"multiple {name} arguments given: {name}={value} and {a}")
        else:
            rest.append(a)
    if value is None:
        value = os.environ.get(name, None)
    return value, rest


def determine_n_jobs(cxx: str, ninja_opts: Sequence[str]) -> int:
    if Path(cxx).resolve().name == "icecc":
        return 0 # disable wait_for_memory.sh: can't work when distributing compile jobs
    for i, o in enumerate(ninja_opts):
        if o in ("-j", "--jobs") and i + 1 < len(ninja_opts):
            try:
                v = int(ninja_opts[i + 1])
            except ValueError: # '-j max' means os.cpu_count()
                continue
            if v >= 1: # '-j 0' means os.cpu_count()
                return v
    return os.cpu_count() or 1


def check_filter_targets(testinfos: Sequence[TestInfo]) -> list[str]:
    supported = sorted({ty for t in testinfos for ty in t.types})
    out: set[str] = set()
    for t in testinfos:
        out.add(f"check-{t.name}")
        for ty in t.types:
            out.add(f"check-{t.name}.{ty}")
            for w in DEFAULT_WIDTHS:
                out.add(f"check-{t.name}.{ty}.{w}")
            for a in DEFAULT_ARCHS:
                out.add(f"check-{t.name}.{a}.{ty}")
        for a in DEFAULT_ARCHS:
            for w in (1, 4, 8, 16):
                out.add(f"check-{t.name}.{a}.{w}")
    for a in DEFAULT_ARCHS:
        out.add(f"check-{a}")
    for ty in supported:
        out.add(f"check-{ty}")
        for w in DEFAULT_WIDTHS:
            out.add(f"check-{ty}.{w}")
    return sorted(out)


def print_help(srcdir: Path) -> None:
    """Print the named targets and every ``check-*`` filter target, CMake
    style.  Disjoint from :func:`print_help_checks` (the ``check/...`` leaves)."""
    testinfos = [classify_test(srcdir, n) for n in scan_tests(srcdir)]
    print("The following are some of the valid targets for this build:")
    for name in ("all", "check", "check-fast-math", "check1", "check10", "ci",
                 "check-constexpr", "check-codegen",
                 "check-failed", "check-passed", "tidy"):
        print(f"... {name}")
    for target in check_filter_targets(testinfos):
        print(f"... {target}")


def print_help_checks(srcdir: Path) -> None:
    """Print every ``check/<test>.<arch>/<type>.<width>`` leaf target, CMake
    style.  Disjoint from :func:`print_help` (which lists ``check-*`` filters)."""
    testinfos = [classify_test(srcdir, n) for n in scan_tests(srcdir)]
    tests = build_testsetup(testinfos, DEFAULT_WIDTHS, DEFAULT_ARCHS)
    print("The following are some of the valid check targets:")
    for t in sorted(tests, key=lambda c: c.check_target):
        print(f"... {t.check_target}")


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:]) if argv is None else list(argv)
    generate_file, args = extract_generate(args)
    flags, args = resolve_var("FLAGS", args)
    sim, args = resolve_var("SIM", args)
    if generate_file is not None:
        # Deterministic shuffle for the golden capture (real runs stay
        # unseeded, so their check1/check10/ci subsets vary per invocation).
        random.seed(0)
    ninja_opts, args = split_ninja_opts(args)
    srcdir = Path(__file__).resolve().parent
    cxx = os.environ.get("CXX", "g++")
    if shutil.which(cxx) is None and not Path(cxx).is_file():
        fail(f"compiler not found: {cxx}")
    linkcxx = os.environ.get("ICECC_CXX") or cxx
    version = cxx_version(cxx)
    compiler = detect_compiler(version)
    cxxflags = f"$cxxflags_{compiler}"
    if sys.stdout.isatty(): # GCC/Clang can't see the TTY anymore
        cxxflags += " -fdiagnostics-color=always"
    gcc_toolchain = clang_gcc_toolchain()
    gcc_toolchain_flag = f" --gcc-toolchain={var_escape(gcc_toolchain)}"
    if compiler == "clang":
        drop_float16_types()
        cxxflags += gcc_toolchain_flag
    else:
        gcc_toolchain = ""
    if flags and "-m32" in flags.split():
        # -m32 doesn't fully support float16_t (yet)
        drop_float16_types()
        global DEFAULT_ARCHS
        DEFAULT_ARCHS += ("i686", "pentium3")
    if flags:
        cxxflags += f" {var_escape(flags)}"
    if "ci" in args:
        cxxflags += " $cxxflags_ci"

    build_dir = setup_objdir(srcdir)
    compiler_guard(build_dir, version)

    labels = make_labels(sys.stdout.isatty())
    build = Build()
    build.lines.extend([
        f"srcdir = {ninja_escape(str(srcdir))}",
        f"cxx = {ninja_escape(cxx)}",
        f"linkcxx = {ninja_escape(linkcxx)}",
        f"cxx_version = {ninja_escape(version)}",
        f"gcc_toolchain = {ninja_escape(gcc_toolchain)}",
        f"njobs = {determine_n_jobs(cxx, ninja_opts)}",
        f"sim = {var_escape(sim or '')}",
        f"label_build = {var_escape(labels.build)}",
        f"label_pch = {var_escape(labels.pch)}",
        f"label_link = {var_escape(labels.link)}",
        f"label_run = {var_escape(labels.run)}",
        f"include {ninja_escape(str(srcdir / 'make.build'))}",
        # everything that depends on make.build variables:
        f"cxxflags = {cxxflags}",
    ])
    ccjson = build.add("compile_commands.json", "write_compile_commands",
                       [str(srcdir / "make.build"), __file__], variables={
                           "archs": " ".join(DEFAULT_ARCHS),
                           "flags": f"$cxxflags_clang{gcc_toolchain_flag}"
                           })
    targets: list[str] = [ccjson]
    if args == []:
        args = ["all"]
    for a in args:
        if a == "help":
            print_help(srcdir)
        elif a == "help-checks":
            print_help_checks(srcdir)
        elif a == "all":
            targets += ["libsimd.a", "libsimd.so"]
        elif a in {"check", "check-fast-math", "check1", "check10",
                   "ci", "check-untested", "check-all"}:
            targets += handle_bulk(a, srcdir, build)
        elif a == "check-constexpr":
            targets += handle_check_constexpr(build)
        elif a in ("check-failed", "check-passed"):
            targets += handle_check_status(a, srcdir, build)
        elif a.startswith("check-codegen"):
            targets += handle_check_codegen(a, srcdir, build)
        elif a.startswith("check-"):
            targets += handle_check_filter(a, srcdir, build)
        elif a == "tidy":
            targets += [build.add("tidy", "invoke_tidy",
                                  [str(srcdir / "constexpr_tests.cpp")],
                                  order_only = [ccjson] + [arch + ".hpp" for arch in DEFAULT_ARCHS])]
        else:
            targets += handle_literal(a, srcdir, build)

    # The lib edges and the PCH for every arch (both variants) are emitted
    # unconditionally: they are cheap to parse and ninja only builds what the
    # target needs (a .o target never builds them).
    emit_pch_edges(build, srcdir, set(DEFAULT_ARCHS), True)
    emit_lib_edges(build, srcdir)

    text = "".join(l + "\n" for l in build.lines)

    if generate_file is not None:
        Path(generate_file).parent.mkdir(parents=True, exist_ok=True)
        Path(generate_file).write_text(text, encoding="utf-8")
        return 0

    proc = subprocess.Popen(
        ["ninja", "-f", "/dev/stdin", *ninja_opts, *targets],
        stdin=subprocess.PIPE,
        cwd=build_dir,
    )
    assert proc.stdin is not None  # stdin=subprocess.PIPE
    proc.stdin.write(text.encode())
    proc.stdin.close()
    try:
        proc.wait()
    except KeyboardInterrupt:
        # ninja is in our process group, so it received SIGINT too and is
        # stopping; let it finish before we exit (conventional exit code).
        proc.wait()
        return 130
    return proc.returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        # The consumer closed the pipe (e.g. `make.py help | head`); exit
        # quietly.  Point stdout at devnull so the interpreter's atexit
        # flush can't raise a second BrokenPipeError.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
