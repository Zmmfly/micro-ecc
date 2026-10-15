#!/usr/bin/env python3
"""IC-01: fresh, direct guest-instruction-count comparison of two micro-ecc
revisions inside the QEMU benchmark firmware.

What this measures
------------------
For every timed benchmark call, the QEMU TCG plugin
``bench/qemu-instructions/plugin/insnwin.c`` counts how many guest instructions
execute between two marker instructions placed by the Thumb1-compatible thunk
``bench/qemu-instructions/fw/insnwin_thunk.S``.  The measured window is the full
dynamic call subtree of the benchmark operation: the bench op wrapper, the uECC
public API, and every callee it reaches (internal helpers, libgcc helpers, the
deterministic RNG callback).  It is a dynamic guest-instruction count recorded
by an emulator that is not cycle-accurate: it is NOT a real MCU cycle count and
it is NOT derived from SysTick ticks.

What this does NOT do
---------------------
It never re-uses a previously published table.  Every number comes from a fresh
``git show`` source export, a fresh cross-compile, and a fresh QEMU run in this
invocation.  The frozen benchmark firmware ``bench/qemu/`` and the frozen runner
``scripts/bench_qemu.py`` are used read-only; only a throw-away copy of the
firmware under ``build/`` is patched, at exactly one call site.

Reuse of the trusted runner
---------------------------
``scripts/bench_qemu.py`` is imported as a module and its revision export,
firmware discovery, build command construction and semihosting record parsing
are reused unchanged.  That keeps the fixture/correctness contract identical to
the frozen performance measurements without duplicating it here.

Comparison matrix
-----------------
``--revisions`` is a comma list: the first revision is the baseline and every
other one is compared against it.  ``compat`` = 4d2f412 and ``opt10`` = 93ff395
are pinned by name; ``worktree`` is the working tree, and any other revision the
frozen runner can resolve (e.g. a raw SHA) is accepted too.  A fixed commit is
the production baseline; a worktree export records its git HEAD and dirty source
list so the identity of the measured source is never guessed.

``--curve-config`` selects which curves are compiled into the library: ``all``
(the default, what every previously recorded cell used) leaves the library
default in place, while ``single`` turns the other four curves off for the cell
being measured.  The effective macros are captured from the compiler for every
cell and stored in ``results.json``; a cell whose real curve set contradicts its
recorded ``curve_config`` fails the run.  Instruction counts are dynamic guest
windows, not ticks and not cycles, and the ARMv7-M ``IT`` counting caveat of the
calibration section applies.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time as _time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

CC = "arm-none-eabi-gcc"
NM = "arm-none-eabi-nm"
OBJDUMP = "arm-none-eabi-objdump"
QEMU = "qemu-system-arm"

REVISIONS = {
    "original": "541b3a78026420a3e369c4c9281c396b5e531113",
    "opt03": "674b800a29cd58c8b12301276f716e50346fb9c1",
    # OPT11 comparison revisions, pinned to fixed commits.  "compat" is the
    # compatibility-fix baseline (the commit bench_qemu.py also exposes as its
    # "current" alias); "opt10" is 93ff395, the OPT10 revision.  "worktree"
    # reads the working tree and its export records the git HEAD plus the dirty
    # source list, so it is never mistaken for a pinned commit.  Any other
    # revision token is resolved by the frozen runner's own resolver (see
    # resolve_revision_tokens), so no second, drifting list is kept here.
    "compat": "4d2f412db6aecf1dd23adfa45458e5f0b4432a56",
    "opt10": "93ff39534fc5dcf994439ef160781d86cc142293",
    "worktree": "worktree",
}

#: Revision spellings kept exactly as published in the historical report, so
#: that --report-only still re-renders docs/instruction-comparison.md
#: byte-for-byte.  Every other revision is labelled by its own name.
REVISION_SHORT = {"opt03": "OPT03"}

#: The pair of the published historical report.  The generated report uses it
#: only where its wording is a qualitative statement about those two specific
#: revisions; every other sentence is derived from the current matrix.
LEGACY_PAIR = ("original", "opt03")

PROFILES = {
    # profile name -> (compiler -O flag, uECC_OPTIMIZATION_LEVEL)
    "O2-lib2": ("O2", 2),
    "O3-lib2": ("O3", 2),
    "O3-lib4": ("O3", 4),
    "Os-lib2": ("Os", 2),
}

#: Curve-compilation configurations, same semantics as scripts/bench_qemu.py:
#: "all" compiles every supported curve (the library default, and what every
#: previously recorded cell used); "single" compiles only the curve measured in
#: that cell.  The mode is part of the recorded configuration identity, so a
#: single-curve cell is never described as an all-curve build.
CURVE_CONFIGS = ("all", "single")

#: The frozen runner's full curve set, in its order (used for --curves all and
#: for the single-curve -DuECC_SUPPORTS_* overrides).
ALL_CURVES = ("secp160r1", "secp192r1", "secp224r1", "secp256r1", "secp256k1")

DEFAULT_BOARDS = ("microbit", "mps2-an386")

# Marker tag order is exactly bench_ops[] in bench/qemu/bench.c.  The script
# asserts the observed window sequence against this mapping.
OP_NAMES = [
    "compute_public",
    "shared_secret",
    "sign",
    "verify",
    "make_key",
    "compute_public_d1",
]
PERF_OPS = OP_NAMES[:5]
EDGE_OP = OP_NAMES[5]

DEFAULT_OUT = REPO_ROOT / "build" / "instruction-comparison"

PLUGIN_SRC = REPO_ROOT / "bench" / "qemu-instructions" / "plugin" / "insnwin.c"
THUNK_SRC = REPO_ROOT / "bench" / "qemu-instructions" / "fw" / "insnwin_thunk.S"
SELFTEST_SRC = REPO_ROOT / "bench" / "qemu-instructions" / "selftest" / "selftest.c"
SELFTEST_ASM = REPO_ROOT / "bench" / "qemu-instructions" / "selftest" / "selftest_targets.S"
SELFTEST_ASM_M4 = (REPO_ROOT / "bench" / "qemu-instructions" / "selftest"
                   / "selftest_targets_m4.S")

FW_SRC_DIR = REPO_ROOT / "bench" / "qemu"

PATCH_NEEDLE = "        ret = op->fn();"
PATCH_REPLACEMENT = "        ret = bench_iccall(op->fn, (int)(op - bench_ops));"
PATCH_DECL = "extern int bench_iccall(int (*fn)(void), int tag);"

QEMU_PLUGIN_HEADER_URL = (
    "https://gitlab.com/qemu-project/qemu/-/raw/v10.2.1/include/qemu/qemu-plugin.h"
)

# Calibration selftest: tag -> function whose dynamic instruction count is
# derived from objdump and must be reproduced exactly.
SELFTEST_TAGS_BASE = ["cal_empty", "cal_nops", "cal_loop", "cal_nested",
                     "cal_branch"]
SELFTEST_TAGS_M4 = SELFTEST_TAGS_BASE + ["cal_cond"]


def selftest_tags(board):
    return list(SELFTEST_TAGS_M4 if board == "mps2-an386" else SELFTEST_TAGS_BASE)


def expand_curves(text):
    """Curve list of a ``--curves`` value: ``all`` or a comma list.

    ``all`` expands to the frozen runner's set and order, so both tools always
    measure the same curves under the same name.
    """
    curves = [c.strip() for c in text.split(",") if c.strip()]
    if curves == ["all"]:
        return list(ALL_CURVES)
    for c in curves:
        if c not in ALL_CURVES:
            raise SystemExit("unknown curve %r" % c)
    return curves


def curve_config_defines(curve_config, curve):
    """Runner-owned -D flags for one cell's curve-compilation mode.

    ``all`` adds nothing, so the library keeps its own default (every supported
    curve compiled in) exactly as before this option existed.  ``single`` turns
    every other curve off, matching ``scripts/bench_qemu.py --curve-config
    single``; the effective result is verified from the compiler itself and is
    recorded per cell, not inferred from the command line.
    """
    if curve_config == "all":
        return []
    return ["-DuECC_SUPPORTS_%s=%d" % (name, 1 if name == curve else 0)
            for name in ALL_CURVES]


def resolve_revision_tokens(revisions, bench_qemu):
    """Map every requested revision name to the token the runner exports.

    Pinned names come from REVISIONS.  Anything else is resolved through the
    frozen runner's own resolver, which knows its aliases (including
    "worktree") and verifies raw SHAs and refnames with git before anything is
    built.
    """
    tokens = {}
    for name in revisions:
        if name in REVISIONS:
            tokens[name] = REVISIONS[name]
            continue
        kind, rev = bench_qemu.resolve_revision(name)
        tokens[name] = "worktree" if kind == "worktree" else rev
    return tokens


def revision_short(name):
    """Short inline label of a revision (published spellings preserved)."""
    return REVISION_SHORT.get(name, name)


def revision_label(name, token):
    """Label of a revision together with the commit it was exported from."""
    short = revision_short(name)
    if token == "worktree":
        return short if short == "worktree" else "%s worktree" % short
    pin = token[:7]
    if short == pin or (token.startswith(name) and len(name) >= 7):
        return short
    return "%s %s" % (short, pin)


def log(msg):
    print(msg, flush=True)


def run(argv, *, cwd=REPO_ROOT, timeout=600, check=True, binary=False):
    proc = subprocess.run(argv, cwd=str(cwd), capture_output=True, timeout=timeout)
    out = proc.stdout if binary else proc.stdout.decode("utf-8", "replace")
    err = proc.stderr if binary else proc.stderr.decode("utf-8", "replace")
    if check and proc.returncode != 0:
        raise RuntimeError("command failed (%d): %s\n%s" % (proc.returncode, argv, err[-2000:]))
    return proc.returncode, out, err


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def tool_version(argv):
    try:
        _, out, err = run(argv, check=False)
        line = (out or err).strip().splitlines()
        return line[0].strip() if line else "(no output)"
    except (OSError, subprocess.SubprocessError) as exc:
        return "unavailable: %s" % exc


def load_bench_qemu():
    path = REPO_ROOT / "scripts" / "bench_qemu.py"
    spec = importlib.util.spec_from_file_location("bench_qemu_frozen", path)
    module = importlib.util.module_from_spec(spec)
    # Register before execution: dataclasses (used by the frozen runner) resolves
    # the defining module through sys.modules on Python 3.14+.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- #
# Plugin build
# --------------------------------------------------------------------------- #

def resolve_header_dir(explicit, allow_default=True):
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("QEMU_PLUGIN_HEADER_DIR")
    if env:
        candidates.append(Path(env))
    if allow_default:
        candidates.append(REPO_ROOT / "build" / "qemu-methodology")
    for cand in candidates:
        if (cand / "src" / "qemu-plugin.h").is_file() and (cand / "compat" / "glib.h").is_file():
            return cand
    raise SystemExit(
        "setup error: no matching QEMU plugin header directory found.\n"
        "  Looked for <dir>/src/qemu-plugin.h and <dir>/compat/glib.h in:\n"
        + "".join("    %s\n" % c for c in candidates)
        + "  The plugin is built against QEMU's public plugin ABI header and does\n"
          "  not vendor it.  Fetch the header for the QEMU release in use, e.g.\n"
          "    curl -fL -o <dir>/src/qemu-plugin.h %s\n"
          "  (license: GPL-2.0-or-later, QEMU project) and provide a minimal\n"
          "  <dir>/compat/glib.h stub, or pass --qemu-header-dir <dir>.\n"
          "  Official header:\n    %s" % (QEMU_PLUGIN_HEADER_URL, QEMU_PLUGIN_HEADER_URL)
    )


def build_plugin(out_dir, header_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    so = out_dir / "insnwin.so"
    argv = [
        "gcc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra",
        "-I", str(header_dir / "src"),
        "-I", str(header_dir / "compat"),
        "-o", str(so),
        str(PLUGIN_SRC),
    ]
    run(argv)
    return so, argv


# --------------------------------------------------------------------------- #
# Firmware copy + single-site patch
# --------------------------------------------------------------------------- #

def prepare_firmware(out_dir):
    """Copy the frozen firmware into build/ and patch exactly one call site."""
    fw_dir = out_dir / "fw"
    if fw_dir.exists():
        shutil.rmtree(fw_dir)
    (fw_dir / "vectors").mkdir(parents=True)

    originals = {}
    copies = {}
    names = ["bench.c", "startup.c", "stack_probe.S", "build.json",
             "microbit.ld", "mps2-an386.ld", "vectors/bench_vectors.h",
             "vectors/PROVENANCE.md"]
    for name in names:
        src = FW_SRC_DIR / name
        if not src.is_file():
            raise SystemExit("setup error: missing firmware input %s" % src)
        originals[name] = {"sha256": sha256_file(src), "bytes": src.stat().st_size}
        shutil.copy2(src, fw_dir / name)

    bench_c = fw_dir / "bench.c"
    text = bench_c.read_text()
    occurrences = text.count(PATCH_NEEDLE)
    if occurrences != 1:
        raise SystemExit(
            "setup error: expected exactly one %r in bench.c, found %d"
            % (PATCH_NEEDLE.strip(), occurrences))
    if PATCH_DECL in text:
        raise SystemExit("setup error: bench.c already declares bench_iccall")
    # Add the prototype right after the fixture include, then swap the call.
    include_line = '#include "vectors/bench_vectors.h"\n'
    if include_line not in text:
        raise SystemExit("setup error: fixture include line not found in bench.c")
    text = text.replace(include_line, include_line + "\n" + PATCH_DECL + "\n", 1)
    text = text.replace(PATCH_NEEDLE, PATCH_REPLACEMENT, 1)
    bench_c.write_text(text)

    shutil.copy2(THUNK_SRC, fw_dir / "insnwin_thunk.S")

    descriptor = json.loads((fw_dir / "build.json").read_text())
    if "insnwin_thunk.S" not in descriptor["sources"]:
        descriptor["sources"] = list(descriptor["sources"]) + ["insnwin_thunk.S"]
    (fw_dir / "build.json").write_text(json.dumps(descriptor, indent=2) + "\n")

    for name in names + ["insnwin_thunk.S"]:
        copies[name] = {"sha256": sha256_file(fw_dir / name),
                        "bytes": (fw_dir / name).stat().st_size}

    patched = bench_c.read_text()
    return {
        "dir": str(fw_dir),
        "original": originals,
        "copy": copies,
        "patch": {
            "needle": PATCH_NEEDLE,
            "replacement": PATCH_REPLACEMENT,
            "declaration": PATCH_DECL,
            "occurrences_replaced": occurrences,
        },
        "patch_verified_in_copy": (PATCH_REPLACEMENT in patched
                                   and PATCH_NEEDLE not in patched),
    }


# --------------------------------------------------------------------------- #
# Selftest firmware + objdump-derived expectations
# --------------------------------------------------------------------------- #

def build_selftest(out_dir, board, *, nest=False):
    spec = {"microbit": ("cortex-m0", "microbit.ld"),
            "mps2-an386": ("cortex-m4", "mps2-an386.ld")}[board]
    cpu, ld = spec
    name = "selftest-nest-%s.elf" % board if nest else "selftest-%s.elf" % board
    elf = out_dir / "selftest" / name
    elf.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        CC, "-mcpu=%s" % cpu, "-mthumb", "-O2", "-std=c99", "-ffreestanding",
        "-fno-builtin", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-ffunction-sections", "-fdata-sections", "-Wall", "-Wextra",
        "-nostdlib", "-nostartfiles", "-T", str(FW_SRC_DIR / ld),
        "-Wl,--gc-sections", "-Wl,-Map=%s" % (elf.with_suffix(".map")),
        str(SELFTEST_SRC), str(SELFTEST_ASM),
    ]
    extra_asm = []
    if nest:
        argv.append("-DINS_SELFTEST_NEST=1")
    elif board == "mps2-an386":
        # IT blocks are Thumb-2 only, so the conditional-execution target is
        # compiled into the Cortex-M4 calibration firmware alone.
        extra_asm = [str(SELFTEST_ASM_M4)]
        argv.append("-DINS_SELFTEST_COND=1")
    argv += extra_asm + [str(THUNK_SRC), str(FW_SRC_DIR / "startup.c"),
                         "-lgcc", "-o", str(elf)]
    run(argv)
    return elf, argv


def read_symbols(elf):
    _, out, _ = run([NM, str(elf)])
    syms = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms[parts[2]] = int(parts[0], 16)
    return syms


def read_disasm_blocks(elf):
    """Return (blocks, all_addrs) parsed from objdump -d.

    ``blocks`` maps each printed symbol header to its instruction addresses (a
    block ends at the next printed label); ``all_addrs`` is the sorted list of
    every instruction address, which is what segment counting uses together with
    explicit symbol boundaries.
    """
    _, out, _ = run([OBJDUMP, "-d", str(elf)])
    blocks = {}
    all_addrs = set()
    current = None
    header = re.compile(r"^([0-9a-f]+) <([^>]+)>:$")
    insn = re.compile(r"^\s*([0-9a-f]+):\t")
    for line in out.splitlines():
        m = header.match(line)
        if m:
            current = m.group(2)
            blocks[current] = []
            all_addrs.add(int(m.group(1), 16))
            continue
        if current is None:
            continue
        m = insn.match(line)
        if m:
            addr = int(m.group(1), 16)
            blocks[current].append((addr, line.strip()))
            all_addrs.add(addr)
    return blocks, sorted(all_addrs)


def selftest_expected(elf):
    """Exact expected dynamic instruction counts derived from disassembly.

    The window contains the callee's own instructions including its return (the
    "- 1" boundary rule removes only the end marker), so for a straight-line leaf
    the expectation is its full instruction count. Nothing about returns is
    assumed to be free.
    """
    syms = read_symbols(elf)
    blocks, all_addrs = read_disasm_blocks(elf)

    def need(name):
        if name not in syms:
            raise SystemExit("setup error: symbol %r not found" % name)
        return syms[name]

    def seg(lo_name, hi_name):
        """Number of instructions in [sym[lo_name], sym[hi_name])."""
        lo, hi = need(lo_name), need(hi_name)
        return sum(1 for a in all_addrs if lo <= a < hi)

    empty = seg("cal_empty", "cal_nops")
    nops = seg("cal_nops", "cal_loop")

    loop_setup = seg("cal_loop", "cal_loop_body")
    loop_body = seg("cal_loop_body", "cal_loop_tail")
    loop_tail = seg("cal_loop_tail", "cal_loop_limit")
    loop = loop_setup + 5 * loop_body + loop_tail

    nested_own = seg("cal_nested", "cal_nested_limit")
    nested = nested_own + nops

    # A taken conditional branch leaves the skipped instruction in a translation
    # block that is never entered, so it is not counted: executed = static minus
    # the skipped middle instruction.
    branch_pre = seg("cal_branch", "cal_branch_skipmid")
    branch_skipped = seg("cal_branch_skipmid", "cal_branch_join")
    branch_post = seg("cal_branch_join", "cal_branch_limit")
    branch_static = branch_pre + branch_skipped + branch_post
    branch = branch_pre + branch_post

    out = {
        "cal_empty": empty,
        "cal_nops": nops,
        "cal_loop": loop,
        "cal_nested": nested,
        "cal_branch": branch,
        "segments": {"cal_loop": [loop_setup, loop_body, loop_tail],
                     "cal_nested_own": nested_own,
                     "cal_branch": [branch_pre, branch_skipped, branch_post]},
        "cal_branch_static": branch_static,
        "source": ("objdump -d instruction addresses + nm symbol boundaries; "
                   "window = callee's own instructions including its return; "
                   "loop = setup + 5*body + tail; branch = static minus the "
                   "branch-skipped instruction"),
    }

    if "cal_cond" in syms:
        cond_setup = seg("cal_cond", "cal_cond_join")
        cond_join = seg("cal_cond_join", "cal_cond_limit")
        cond_static = cond_setup + cond_join
        if cond_setup != 5 or cond_join != 2:
            raise SystemExit(
                "setup error: cal_cond shape changed (pre-join=%d join=%d)"
                % (cond_setup, cond_join))
        # Measured TCG semantics: inside one translation block QEMU emits the
        # per-instruction instrumentation before the IT "skip unless" branch, so
        # an instruction that the IT condition does NOT execute is still counted.
        # The expected value is therefore the full static count (see the
        # calibration section of docs/instruction-comparison.md).
        out["cal_cond"] = cond_static
        out["cal_cond_static"] = cond_static
        out["cal_cond_note"] = ("static 7; measured semantics: the IT-skipped "
                                "instruction is still counted because it is in "
                                "the same translation block and its "
                                "instrumentation precedes the skip branch")
    return out


def normalise_addr(addr):
    """Thumb code address as the guest PC QEMU reports it (bit 0 cleared)."""
    return addr & ~1


def wrapper_instructions(elf):
    """Instruction count of each bench op wrapper symbol, from objdump.

    The measured window starts at the call instruction, so it includes the whole
    wrapper body (prologue, the uECC call, epilogue). This is the part of the
    window that is NOT the uECC API itself, and it is reported so the wrapper
    share of a window is explicit rather than implied.

    objdump prints literal-pool entries (``.word``) inside a symbol's block as if
    they were instructions; those are data, not executed instructions, so they are
    excluded. Returns ``{op: (instructions, pool_words_excluded)}``.
    """
    blocks, _ = read_disasm_blocks(elf)
    out = {}
    for name in OP_NAMES:
        fn = "op_" + name
        if fn not in blocks:
            continue
        real = [text for _addr, text in blocks[fn] if not re.search(r"\.word\b", text)]
        pool = len(blocks[fn]) - len(real)
        out[name] = (len(real), pool)
    return out


def cell_wrapper_metadata(cell):
    """Corrected wrapper counts for one cell, re-derived when necessary.

    A results file written by an older version of this tool stored a bare
    integer that also counted literal-pool ``.word`` entries. Reporting that
    integer with an invented pool count of 0 would claim exactly the executed
    instruction count it does not know, so instead the counts are re-derived by
    re-running ``objdump`` on the cell's recorded ELF - but only when that ELF is
    still present and its hash matches the hash recorded when it was measured.

    Returns ``(metadata, provenance)`` where ``metadata`` maps op ->
    ``(instructions, pool_excluded)`` and ``provenance`` is one of:
      "recorded"  - the results file already stored the corrected two-value form
      "recounted" - legacy integer re-derived from the recorded, hash-matched ELF
      "unknown"   - legacy integer whose ELF is gone or no longer matches
    ``None`` is used for a per-op value in the ``unknown`` case; it is rendered as
    an explicit unknown, never as 0.
    """
    raw = cell.get("wrapper_instructions") or {}
    if raw and all(not isinstance(v, int) for v in raw.values()):
        return {name: tuple(pair) for name, pair in raw.items()}, "recorded"

    elf = cell.get("elf")
    recorded_sha = cell.get("elf_sha256")
    if elf and Path(elf).is_file() and recorded_sha \
            and sha256_file(elf) == recorded_sha:
        return wrapper_instructions(Path(elf)), "recounted"
    return {name: None for name in raw}, "unknown"


def plugin_spec(so, markers, out_jsonl):
    args = ["file=%s" % so, "cnt=%d" % len(markers)]
    for i, (b, e) in enumerate(markers):
        args.append("b%d=0x%x" % (i, normalise_addr(b)))
        args.append("e%d=0x%x" % (i, normalise_addr(e)))
    args.append("out=%s" % out_jsonl)
    return ",".join(args)


def qemu_argv(board, elf, plugin, icount=False):
    machine, cpu = {"microbit": ("microbit", "cortex-m0"),
                    "mps2-an386": ("mps2-an386", "cortex-m4")}[board]
    argv = [QEMU, "-M", machine, "-cpu", cpu, "-nographic", "-monitor", "none",
            "-no-reboot", "-semihosting-config", "enable=on,target=native",
            "-kernel", str(elf)]
    if icount:
        argv += ["-icount", "shift=0,align=off,sleep=off"]
    argv += ["-plugin", plugin]
    return argv


def run_qemu(board, elf, plugin, timeout):
    argv = qemu_argv(board, elf, plugin)
    proc = subprocess.run(argv, cwd=str(REPO_ROOT), capture_output=True, timeout=timeout)
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), \
        proc.stderr.decode("utf-8", "replace"), argv


def _plugin_int(obj, key):
    """Integer field of a plugin record, or None.

    ``bool`` is an ``int`` subclass in Python but is never a valid counter
    value here, so it is rejected explicitly rather than accepted as 0/1.
    """
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def parse_plugin_jsonl(path, nops=None):
    """Strict parse of the plugin's JSONL output.

    Every structural expectation is enforced and reported as an error instead of
    being silently accepted: exactly one meta record, integer (non-bool) counter
    fields, monotone ``seq``, vCPU 0, ``op`` in range, the ``delta ==
    end - begin`` and ``window == delta - 1`` identities, and a positive window.
    Returns ``(meta, windows, errors)``.
    """
    meta = None
    metas = 0
    windows = []
    errors = []
    if not Path(path).is_file():
        return None, [], ["plugin output file is missing: %s" % path]
    for lineno, line in enumerate(Path(path).read_text().splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            errors.append("unparsable plugin line %d: %r" % (lineno, line[:120]))
            continue
        if not isinstance(obj, dict):
            errors.append("plugin line %d is not a JSON object" % lineno)
            continue
        kind = obj.get("kind")
        if kind == "window":
            fields = {key: _plugin_int(obj, key)
                      for key in ("seq", "vcpu", "op", "begin_total",
                                  "end_total", "delta", "window")}
            missing = [key for key, value in fields.items() if value is None]
            if missing:
                errors.append("window line %d: missing/non-integer (or bool) %s"
                              % (lineno, ", ".join(missing)))
                continue
            if fields["seq"] != len(windows):
                errors.append("window line %d: seq=%d out of order (expected %d)"
                              % (lineno, fields["seq"], len(windows)))
            if fields["vcpu"] != 0:
                errors.append("window line %d: vcpu=%d, expected 0"
                              % (lineno, fields["vcpu"]))
            if nops is not None and not (0 <= fields["op"] < nops):
                errors.append("window line %d: op=%d out of range 0..%d"
                              % (lineno, fields["op"], nops - 1))
                continue
            if fields["delta"] != fields["end_total"] - fields["begin_total"]:
                errors.append("window line %d: delta=%d != end-begin=%d"
                              % (lineno, fields["delta"],
                                 fields["end_total"] - fields["begin_total"]))
            if fields["window"] != fields["delta"] - 1:
                errors.append("window line %d: window=%d != delta-1=%d"
                              % (lineno, fields["window"], fields["delta"] - 1))
            if fields["window"] <= 0:
                errors.append("window line %d: non-positive window %d"
                              % (lineno, fields["window"]))
            windows.append(obj)
        elif kind == "plugin_meta":
            metas += 1
            meta = obj
        elif kind == "plugin_error":
            errors.append(str(obj.get("error", "unknown plugin error")))
        else:
            errors.append("plugin line %d: unknown kind %r" % (lineno, kind))
    if metas != 1:
        errors.append("expected exactly one plugin_meta record, found %d" % metas)
    return meta, windows, errors


# --------------------------------------------------------------------------- #
# Main flow
# --------------------------------------------------------------------------- #

def cell_key(board, curve, profile, revision):
    return "%s|%s|%s|%s" % (board, curve, profile, revision)


def filter_contract_problems(problems, edge_op=EDGE_OP):
    """Split frozen-contract problems into real failures and edge-only ones.

    The frozen firmware defines `compute_public_d1` as a correctness-only edge
    case: older revisions are expected to fail its fixture check while every
    measured operation still succeeds and the process still exits 0. Its
    problems are kept as an explicit observation, never as a measurement, and
    never allowed to hide or to fake a comparison. Everything else - including
    run-level problems with an empty operation name and the `verify_negative`
    tamper guard - is a real failure.
    """
    kept, edge = [], []
    for op_name, reason in problems:
        (edge if op_name == edge_op else kept).append((op_name, reason))
    return kept, edge


def run_cell(args, bench_qemu, fw_spec, so, src_root, out_root, board, curve,
             profile, revision, rev_tokens, results):
    opt, lib = PROFILES[profile]
    token = rev_tokens[revision]
    out_dir = out_root / "cells" / board / curve / profile / revision
    out_dir.mkdir(parents=True, exist_ok=True)
    variant = "%s-lib%d-%s" % (opt, lib, args.curve_config)
    variant_defines = ["-DuECC_OPTIMIZATION_LEVEL=%d" % lib]
    variant_defines += curve_config_defines(args.curve_config, curve)
    artifact = bench_qemu.build_one(
        revision=revision, board=board, curve=curve, opt=opt,
        src_dir=src_root / token, out_dir=out_dir, firmware=fw_spec,
        iterations=args.iterations, extra_cflags=[], extra_ldflags=[],
        timeout=args.timeout, variant_defines=variant_defines,
    )
    syms = read_symbols(artifact.elf)
    markers = [(syms["bench_icwin_begin_%d" % i], syms["bench_icwin_end_%d" % i])
               for i in range(len(OP_NAMES))]

    # The effective macros come from the compiler preprocessor run by the
    # frozen runner (`-dM -E` on uECC.c), never from the command line, so the
    # recorded configuration identity is what was actually compiled.
    cell_config = dict(artifact.sizes.get("config") or {})

    cell = {
        "board": board, "curve": curve, "profile": profile, "revision": revision,
        "commit": token, "opt": opt, "library_opt": lib,
        "curve_config": args.curve_config, "variant": variant,
        "config": cell_config,
        "elf": str(artifact.elf), "elf_sha256": sha256_file(artifact.elf),
        "wrapper_instructions": wrapper_instructions(artifact.elf),
        "markers": [{"op": OP_NAMES[i],
                     "begin_raw": markers[i][0], "end_raw": markers[i][1],
                     "begin_norm": normalise_addr(markers[i][0]),
                     "end_norm": normalise_addr(markers[i][1])}
                    for i in range(len(markers))],
        "runs": [],
    }

    expected_seq = [i for i in range(len(OP_NAMES)) for _ in range(args.iterations)]

    for rep in range(args.repeat):
        run_dir = out_dir / ("run%d" % (rep + 1))
        run_dir.mkdir(parents=True, exist_ok=True)
        jsonl = run_dir / "windows.jsonl"
        if jsonl.exists():
            jsonl.unlink()
        spec = plugin_spec(so, markers, jsonl)

        # Reuse the frozen runner's execution + contract checking instead of a
        # second, weaker implementation: execute_run captures both streams, and
        # run_problems enforces the whole frozen firmware contract (fixture,
        # DONE verdict, samples_usable, stack attestation, ABI, board/curve/
        # iteration identity, exit-status consistency, ...).
        run_artifact = bench_qemu.BuildArtifact(
            revision=revision, board=board, curve=curve, opt=opt,
            elf=artifact.elf, map_file=artifact.map_file,
            stdio_log=run_dir / "qemu.stdout", uecc_obj=artifact.uecc_obj,
            uecc_su=artifact.uecc_su, argv=artifact.argv, sizes=artifact.sizes,
        )
        record = bench_qemu.execute_run(
            run_artifact, icount=True, semihost=True, timeout=args.timeout,
            keep_stdout=True, plugin=spec,
        )
        problems = []
        raw_problems = bench_qemu.run_problems(
            record, board, requested=args.iterations, curve=curve)
        kept, edge_problems = filter_contract_problems(raw_problems)
        for op_name, reason in kept:
            problems.append("%s: %s" % (op_name, reason) if op_name else reason)
        # A normal measurement must finish with status 0. The known d1 edge case
        # is correctness-only in the frozen firmware and does not set the status,
        # so a non-zero status always means a real failure here.
        if record["exit_code"] != 0:
            problems.append("qemu exit %s (a valid measurement requires 0)"
                            % record["exit_code"])

        meta, windows, perrors = parse_plugin_jsonl(jsonl, nops=len(OP_NAMES))
        problems.extend(perrors)
        if meta is None:
            problems.append("plugin produced no meta record")
        else:
            meta_windows = meta.get("windows")
            if meta_windows != len(windows):
                problems.append("plugin meta windows=%r != %d parsed records"
                                % (meta_windows, len(windows)))
        seq = [w.get("op") for w in windows]
        if seq != expected_seq:
            problems.append("window sequence %r != expected %r" % (seq, expected_seq))
        by_op = {name: [] for name in OP_NAMES}
        for w in windows:
            op_idx = w.get("op")
            if isinstance(op_idx, int) and not isinstance(op_idx, bool) \
                    and 0 <= op_idx < len(OP_NAMES):
                by_op[OP_NAMES[op_idx]].append(w["window"])

        ops = {op["op"]: {"ok": op.get("ok"), "samples": len(op.get("samples", [])),
                          "edge": op.get("edge"),
                          "perf_eligible": op.get("perf_eligible")}
               for op in record.get("ops", [])}
        run_rec = {
            "repeat": rep + 1, "exit_code": record["exit_code"],
            "argv": record["argv"], "plugin_jsonl": str(jsonl),
            "stdio_log": record["stdout_path"], "stderr_log": record["stderr_path"],
            "plugin_meta": meta, "plugin_errors": perrors,
            "firmware": {"fixture_ok": record.get("fixture_ok"),
                         "done": record.get("done"),
                         "done_status": record.get("done_status"),
                         "done_samples_usable": record.get("done_samples_usable"),
                         "reported_exit_status": record.get("reported_exit_status")},
            "ops": ops, "problems": problems, "edge_problems": [
                "%s: %s" % (op_name, reason) if op_name else reason
                for op_name, reason in edge_problems],
            "valid": not problems,
            "windows": by_op,
        }
        cell["runs"].append(run_rec)
        status = "ok" if run_rec["valid"] else "FAIL"
        log("  run %-11s %-9s %-7s %-7s rep%d/%d -> %s  %s"
            % (board, curve, profile, revision, rep + 1, args.repeat, status,
               "" if not problems else "; ".join(problems[:3])))
    results["cells"].append(cell)
    return cell


def aggregate(results):
    """Pair the baseline revision against every other revision, gated on data.

    The baseline is the first revision of the matrix and every remaining
    revision is compared against it, so a matrix with more than two revisions
    produces one row set per candidate.  The historical row field names
    (``original_*``/``opt03_*``) are kept as the base/candidate slots for
    consumers that already read them, and every row additionally carries
    ``base_revision``/``candidate_revision`` so the pairing is never ambiguous.

    A row yields a median and a ratio only when *both* cells are complete and
    every one of their repeats is valid and self-consistent. A cell with an
    invalid or missing repeat, an inconsistent sample set or a wrong sample count
    produces no ratio (the row still exists, with ``gate_reasons`` explaining
    why), so a failed run can never be reported as a valid comparison.
    """
    m = results["matrix"]
    expected_per_op = int(m["repeat"]) * int(m["iterations"])
    revisions = list(m["revisions"])
    base_rev = revisions[0]
    candidate_revs = revisions[1:]

    for cell in results["cells"]:
        # Validity is derived from the recorded problems themselves, never from a
        # stored convenience flag, so a results file whose run carries problems
        # cannot be aggregated into a ratio even if it was produced elsewhere.
        cell["valid"] = (len(cell["runs"]) == int(m["repeat"])
                         and all(not r.get("problems") for r in cell["runs"]))
        per_op = {name: [] for name in OP_NAMES}
        for run in cell["runs"]:
            if run.get("problems"):
                continue
            for name in OP_NAMES:
                per_op[name].extend(run["windows"].get(name, []))
        cell["per_op_samples"] = per_op

    index = {}
    for cell in results["cells"]:
        index[(cell["board"], cell["curve"], cell["profile"], cell["revision"])] = cell

    rows = []
    config_reasons = {}
    for key, reason in config_cell_problems(results):
        config_reasons.setdefault(key, []).append(reason)
    comparisons = [(cell, rev, index.get((cell["board"], cell["curve"],
                                          cell["profile"], rev)))
                   for cell in results["cells"] if cell["revision"] == base_rev
                   for rev in candidate_revs]
    for orig, cand_rev, opt in comparisons:
        if opt is None:
            continue
        board, curve, profile = orig["board"], orig["curve"], orig["profile"]
        for name in OP_NAMES:
            correctness_only = name not in PERF_OPS
            gate = []
            if correctness_only:
                # A correctness-only edge operation is never a performance
                # measurement, whatever its own verdict: it must never acquire a
                # ratio. Its raw windows/return/correctness observation is still
                # kept and reported as a diagnostic.
                gate.append("correctness-only operation: no performance ratio")
            if not orig["valid"]:
                gate.append("%s cell has a missing/invalid repeat" % base_rev)
            if not opt["valid"]:
                gate.append("%s cell has a missing/invalid repeat" % cand_rev)
            o = orig["per_op_samples"][name]
            n = opt["per_op_samples"][name]
            if len(o) != expected_per_op:
                gate.append("%s has %d samples, expected %d"
                            % (base_rev, len(o), expected_per_op))
            if len(n) != expected_per_op:
                gate.append("%s has %d samples, expected %d"
                            % (cand_rev, len(n), expected_per_op))
            if o and len(set(o)) > 1:
                gate.append("%s samples are not consistent across repeats" % base_rev)
            if n and len(set(n)) > 1:
                gate.append("%s samples are not consistent across repeats" % cand_rev)
            # A cell whose configuration cannot be verified must not publish a
            # ratio, whichever side of the comparison it is on.
            for rev_name, side in ((base_rev, orig), (cand_rev, opt)):
                for reason in config_reasons.get(
                        cell_key(side["board"], side["curve"], side["profile"],
                                 side["revision"]), []):
                    gate.append("%s: configuration error: %s" % (rev_name, reason))
            row = {
                "board": board, "curve": curve, "profile": profile, "op": name,
                "base_revision": base_rev, "candidate_revision": cand_rev,
                "original_samples": o, "opt03_samples": n,
                "original_median": statistics.median(o) if o else None,
                "opt03_median": statistics.median(n) if n else None,
                "original_consistent": (len(set(o)) <= 1) if o else None,
                "opt03_consistent": (len(set(n)) <= 1) if n else None,
                "correctness_only": correctness_only,
                "gate_reasons": gate,
                "ratio": None,
                "delta_pct": None,
            }
            # A ratio is produced only for a performance operation whose gate is
            # empty; a correctness-only row stays ratio-free by construction.
            if not gate and not correctness_only:
                row["ratio"] = row["opt03_median"] / row["original_median"]
                row["delta_pct"] = (row["ratio"] - 1.0) * 100.0
            rows.append(row)
    return rows


def config_identity(cell):
    """Recorded effective configuration of one cell, or None without a capture.

    The values come from the compiler preprocessor run by the frozen runner on
    the cell's own ``uECC.c`` compile line, so they describe what was compiled
    rather than what the command line intended.  ``None`` means no capture is
    recorded at all (an old results file, or a failed one); it is never guessed.
    """
    cfg = cell.get("config")
    if not cfg:
        return None
    macros = cfg.get("macros") or {}
    return {
        "curve_config": cell.get("curve_config") or "all",
        "curves": list(cfg.get("curves_compiled_in") or []),
        "error": cfg.get("error"),
        "lockstep": tuple((name, macros.get(name)) for name in (
            "uECC_OPTIMIZATION_LEVEL", "uECC_WORD_SIZE", "uECC_MAX_WORDS",
            "uECC_MAX_WORDS_IN_CURVE", "uECC_SQUARE_FUNC", "uECC_ENABLE_VLI_API",
            "uECC_VLI_NATIVE_LITTLE_ENDIAN")),
    }


def config_cell_problems(results):
    """[(cell key, reason), ...] for every cell whose configuration is broken.

    A cell that declares its configuration - a ``curve_config`` in the matrix, or
    a ``curve_config``/``variant`` on the cell - must also carry the effective
    macro capture that proves it.  A missing, failed or contradicting capture is
    a configuration error, so the cell cannot be published.  Only a results file
    written before the option existed (no such marker anywhere) may report its
    cells as unknown; those are never retro-actively called wrong.
    """
    declared = results["matrix"].get("curve_config") is not None
    problems = []
    for cell in results["cells"]:
        key = cell_key(cell["board"], cell["curve"], cell["profile"],
                       cell["revision"])
        identity = config_identity(cell)
        if identity is None:
            if declared or cell.get("curve_config") is not None \
                    or cell.get("variant") is not None:
                problems.append((key, "declares a curve configuration but has "
                                      "no recorded macro capture"))
            continue
        if identity["error"]:
            problems.append((key, "effective macro capture failed: %s"
                             % identity["error"]))
            continue
        if identity["curve_config"] == "single":
            if identity["curves"] != [cell["curve"]]:
                problems.append((key, "curve_config=single but curves compiled "
                                      "in = %r (expected [%r]; a single-curve "
                                      "cell must never be an all-curve build)"
                                 % (identity["curves"], [cell["curve"]])))
        elif identity["curves"] != sorted(ALL_CURVES):
            problems.append((key, "curve_config=all but curves compiled in = %r "
                                  "(expected the frozen five-curve set)"
                             % (identity["curves"],)))
    return problems


def config_identity_problems(results):
    """The same problems as display strings, for the report and the gates."""
    return ["%s: %s" % (key, reason)
            for key, reason in config_cell_problems(results)]


def cell_set_problems(results):
    """Missing, duplicated and unexpected cells against the matrix product.

    The gates only see the cells that are present, and ``aggregate`` skips a
    comparison whose candidate cell is absent, so a whole cell removed from the
    results file would otherwise look like a comparison that was never
    requested.  The expected set is the full cartesian product of
    boards x curves x profiles x revisions, so a shortcut comparison that
    silently lost a cell can never pass.
    """
    m = results["matrix"]
    expected = [(board, curve, profile, revision)
                for board in m["boards"] for curve in m["curves"]
                for profile in m["profiles"] for revision in m["revisions"]]
    seen = {}
    for cell in results["cells"]:
        key = (cell["board"], cell["curve"], cell["profile"], cell["revision"])
        seen[key] = seen.get(key, 0) + 1
    problems = []
    for key in sorted(seen):
        if seen[key] > 1:
            problems.append("%s: duplicated cell (%d entries)"
                            % (cell_key(*key), seen[key]))
    for key in expected:
        if key not in seen:
            problems.append("%s: cell is missing from a matrix that requests it"
                            % cell_key(*key))
    known = set(expected)
    for key in sorted(seen):
        if key not in known:
            problems.append("%s: cell is not part of the recorded matrix"
                            % cell_key(*key))
    return problems


def validate_axis(name, items):
    """Reject an empty or duplicated matrix axis before anything is built.

    An empty list would build no cells at all, and a repeated entry would build
    the same cell twice; either way a matrix-shaped run could "succeed" while
    covering less than it claims.
    """
    if not items:
        raise SystemExit("setup error: --%s must name at least one entry" % name)
    repeated = sorted({item for item in items if items.count(item) > 1})
    if repeated:
        raise SystemExit("setup error: --%s repeats %s; each entry must be "
                         "unique" % (name, ", ".join(repeated)))
    return items


def rel(path):
    """Display a path relative to the repository root when it is inside it."""
    p = Path(str(path))
    try:
        return str(p.relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


def write_report(path, results, summary, argv):
    """Write the markdown report for this matrix.

    Accepts results.json produced by any version of this tool: fields that only
    exist in newer files (per-run ``problems``, the two-element
    ``wrapper_instructions`` values, gating self-checks, the recorded compile
    configuration) or only in older ones are handled explicitly so the offline
    regeneration path keeps working.  The published historical document is still
    reproduced byte-for-byte from its recorded results file: every sentence that
    only makes sense for one specific revision pair, for an all-curve matrix or
    for two revisions and two boards is emitted only when the recorded matrix
    still is that case.
    """
    m = results["matrix"]
    tokens = results.get("revisions") or {}
    revisions = list(m["revisions"])
    base_rev = revisions[0]
    candidate_revs = revisions[1:]
    cand_rev = candidate_revs[0] if candidate_revs else None
    base_label = revision_label(base_rev, tokens.get(base_rev, ""))
    cand_label = (revision_label(cand_rev, tokens.get(cand_rev, ""))
                  if cand_rev else "(no candidate revision)")
    base_short = revision_short(base_rev)
    cand_short = revision_short(cand_rev) if cand_rev else "candidate"
    curve_config = m.get("curve_config") or "all"
    lines = []
    add = lines.append

    add("# Guest-instruction comparison: %s vs %s" % (base_label, cand_label))
    add("")
    add("Status: measurement report produced by "
        "`scripts/bench_qemu_instructions.py`; every number below was built and "
        "run fresh in the generating invocation. No previously published table "
        "was reused as data.")
    add("")
    # The written command is derived from the recorded matrix, so a single-curve
    # run can never advertise itself with an all-curve command line.
    rep_flags = []
    if list(m["boards"]) != list(DEFAULT_BOARDS):
        rep_flags.append("--boards %s" % ",".join(m["boards"]))
    rep_flags.append("--curves %s" % ("all" if list(m["curves"]) == list(ALL_CURVES)
                                      else ",".join(m["curves"])))
    if curve_config != "all":
        rep_flags.append("--curve-config %s" % curve_config)
    rep_flags.append("--profiles %s" % ",".join(m["profiles"]))
    rep_flags.append("--revisions %s" % ",".join(revisions))
    if int(m["iterations"]) != 3:
        rep_flags.append("--iterations %s" % m["iterations"])
    if int(m["repeat"]) != 3:
        rep_flags.append("--repeat %s" % m["repeat"])
    if results.get("out_root"):
        rep_flags.append("--out %s" % rel(results["out_root"]))
    doc_path = results.get("report_doc") or "docs/instruction-comparison.md"
    add("Reproduce: `python3 scripts/bench_qemu_instructions.py %s "
        "--write-doc %s`" % (" ".join(rep_flags), doc_path))
    add("")

    add("## 1. What the number is")
    add("")
    add("For each benchmarked call, the QEMU TCG plugin `insnwin` counts the "
        "guest instructions attributed between two marker instructions that "
        "bracket the call. The measured window is:")
    add("")
    add("> the benchmark op wrapper (its prologue, its call, its epilogue), the "
        "uECC public API, and every dynamically executed callee - internal "
        "helpers, libgcc helpers and the deterministic RNG callback.")
    add("")
    add("So the window is the **complete op wrapper + API + callees dynamic "
        "instruction window**. It is not a \"pure API\" number: the wrapper's own "
        "instructions are inside it (section 6 quantifies them).")
    add("")
    add("It is **not**:")
    add("")
    add("- a real MCU cycle count - QEMU 10.2.1 TCG is not cycle-accurate;")
    add("- a SysTick reading - no tick-based number is used anywhere in this report;")
    add("- host time - `SYS_ELAPSED` is never used as a metric;")
    add("- a pipeline \"retired\" count - see the ARMv7-M IT caveat in section 3.")
    add("")

    add("## 2. Method")
    add("")
    add("1. `scripts/bench_qemu.py` (frozen, unmodified) exports the whitelisted "
        "library sources of each revision with `git show` into an isolated build "
        "directory; the worktree is never switched. Reused as an imported module "
        "for export, firmware discovery, compile command construction and "
        "semihosting record parsing.")
    add("2. The frozen firmware `bench/qemu/` is copied under `build/` (never "
        "edited in place) and patched at **exactly one call site**:\n"
        "   `ret = op->fn();` becomes "
        "`ret = bench_iccall(op->fn, (int)(op - bench_ops));`. The needle is "
        "required to occur exactly once; original and copy hashes are recorded.")
    add("3. `bench/qemu-instructions/fw/insnwin_thunk.S` is added to the copy's "
        "source list and calls the operation through a thunk that assembles for "
        "both ARMv6-M and ARMv7-M. The call is written as `mov lr, <tagged "
        "return>; bx fn` rather than `blx fn`: the window must begin at a "
        "dedicated instruction carrying a global, nm-resolvable label and end "
        "at a known branch reached only by that return, which makes both "
        "boundaries explicit and independent of assembler/linker Thumb-bit "
        "handling. Each call site has two global marker labels: "
        "`bench_icwin_begin_<tag>` is the indirect call instruction itself and "
        "`bench_icwin_end_<tag>` is the branch reached when the callee returns. "
        "The prologue and epilogue of the thunk sit outside the window.")
    add("4. `bench/qemu-instructions/plugin/insnwin.c` gives every guest "
        "instruction its own per-vCPU inline `ADD_U64` counter op (an inline op, "
        "not a C callback) and installs a snapshot callback on the marker "
        "instructions. Marker matching normalises the low address bit, because a "
        "Thumb pointer is odd while the guest PC QEMU reports is even. Markers "
        "are located by their unique `nm` symbol per operation, not by call "
        "order, and the observed window sequence is additionally asserted "
        "against the deterministic (op x iteration) schedule.")
    pair_scope = ("both revisions and both boards"
                  if len(revisions) == 2 and len(m["boards"]) == 2
                  else "every revision and every board in this matrix")
    add("5. Window rule, identical for %s:" % pair_scope)
    add("")
    add("   ```")
    add("   window = T(end_<tag>) - T(begin_<tag>) - 1")
    add("   ```")
    add("")
    add("   `T()` is the counter snapshot at the marker, so `T(begin)` includes "
        "the call instruction and `T(end)` includes the end marker. Subtracting "
        "the end marker leaves exactly the callee subtree - including the "
        "callee's own return instruction. The begin marker is excluded by taking "
        "the difference, not by subtracting an extra constant.")
    add("6. The frozen runner's own contract checker "
        "(`bench_qemu.run_problems`) is applied to every run, so a run only counts "
        "when the fixture self-check, the DONE verdict, `samples_usable`, the "
        "stack attestation fields, the ABI identity and the board/curve/iteration "
        "metadata all pass and the exit status is 0; the plugin's records must be "
        "strictly well-formed too (exactly one meta record, integer non-bool "
        "counters, monotone `seq`, vCPU 0, `op` in range, `delta == end - begin`, "
        "`window == delta - 1`, positive window) and the observed window sequence "
        "must equal the deterministic (op x iteration) schedule. A missing or "
        "invalid repeat, an inconsistent sample set, an incomplete cell or an "
        "undetected control fails the run and suppresses the affected ratios "
        "instead of producing a report that claims everything was verified.")
    add("7. `--report-only` re-renders this document from a saved "
        "`results.json` without running QEMU, so the published text is exactly "
        "what the current template produces for the recorded data. It accepts "
        "results files from any version of this tool. A results file from before "
        "literal-pool exclusion stored a wrapper count that also included "
        "`.word` data; that count is not silently reused. Instead the corrected "
        "count is re-derived by re-running `objdump` on the cell's recorded ELF, "
        "and only when that ELF is still present and its SHA-256 still matches "
        "the hash recorded when it was measured; otherwise the wrapper count is "
        "reported as `unknown` rather than guessed.")
    add("8. Each run's raw semihosting stdout and stderr are written next to its "
        "`windows.jsonl` in the run directory and the per-run argv is recorded, "
        "so the contract checks can be re-run from the saved artifacts later; "
        "no metadata is re-synthesised from command-line arguments.")
    add("")

    add("## 3. Calibration")
    add("")
    add("`bench/qemu-instructions/selftest/` builds a small firmware whose "
        "targets have known bodies and calls them through the same thunk. The "
        "expected count is derived from `objdump -d` instruction addresses with "
        "`nm` symbol boundaries - never from ticks or from an assumption that a "
        "return is free.")
    add("")
    add("| board | target | expected | measured |")
    add("|---|---|---:|---:|")
    for board, rec in sorted(results.get("selftest", {}).items()):
        exp = rec.get("expected", {})
        meas = rec.get("measured", {})
        for i, tag in enumerate(rec.get("tags", [])):
            add("| %s | `%s` | %s | %s |" % (board, tag, exp.get(tag), meas.get(tag)))
    add("")
    add("Targets and what they pin down:")
    add("")
    add("- `cal_empty` (`movs` + `bx lr`): 2 - the callee's return is inside the "
        "window, so a straight-line leaf is not 0.")
    add("- `cal_nops`: 9 (7 nops + `movs` + `bx lr`).")
    add("- `cal_loop`: 23 = setup(2) + 5 x body(4) + tail(1) - a fixed-trip loop "
        "with a taken back-branch; iterations are counted per execution.")
    add("- `cal_nested`: 12 = 3 own instructions + the whole `cal_nops` subtree - "
        "proves a callee reached through a real nested call is included.")
    add("- `cal_branch` (M0 and M4): 4 of 5 static instructions. A taken "
        "conditional branch leaves the skipped instruction in a translation "
        "block that is never entered, so it is not counted.")
    add("- `cal_cond` (M4 only): 7 of 7 static instructions. **Measured TCG "
        "semantics:** when an ARMv7-M `IT` condition is false, QEMU 10.2.1 "
        "generates a skip branch *inside* the same translation block and emits "
        "the per-instruction instrumentation before that branch, so the "
        "IT-skipped instruction is still counted. QEMU source evidence: "
        "`arm_skip_unless()` -> `arm_gen_condlabel()` (\"Generate a label used "
        "for skipping this instruction\") is emitted before the instruction body "
        "and `arm_post_translate_insn()` releases the label after it, while a "
        "regular conditional branch exits the block and is reached as a separate "
        "block. This is why `cal_branch` excludes its skipped instruction and "
        "`cal_cond` does not.")
    add("")
    add("Consequence for the numbers in section 7: the metric is \"guest "
        "instruction slots whose counter ran along the executed translation-block "
        "path\". For branch-based control flow this equals the executed path; for "
        "ARMv7-M code it can additionally include instructions inside an `IT` "
        "region whose condition was false. %s counted under the "
        "identical rule, so the comparison stays like-for-like, but the absolute "
        "values must not be read as executed-instruction counts or as cycles."
        % ("Both revisions are" if len(revisions) == 2
           else "Every revision in this matrix is"))
    add("")
    add("Cortex-M0 is Thumb-1, which has no `IT` instruction at all, so no "
        "Cortex-M0 window can contain an IT-skipped slot and its counts are exact "
        "executed-path counts. Cortex-M4 is Thumb-2 and its ELFs do contain `IT` "
        "blocks, so its windows may include such slots. The **dynamic** size of "
        "that effect is not quantified here: a static `IT` count cannot bound it "
        "(a loop body repeats), and the Cortex-M0 and Cortex-M4 builds differ in "
        "instruction set, register allocation and code layout, so a difference "
        "between the two boards' ratios cannot be attributed to the `IT` "
        "semantics. What is established is only the event rule measured in "
        "`cal_cond` (7 of 7 static) and the caveat itself.")
    add("")

    ctrl = results.get("controls", {})
    if ctrl:
        add("## 4. Controls")
        add("")
        add("| control | expected | outcome |")
        add("|---|---|---|")
        for name, rec in sorted(ctrl.items()):
            add("| `%s` | %s | %s |" % (name, rec.get("expected"),
                                        "detected" if rec.get("detected") else "NOT DETECTED"))
        add("")
        add("The positive control requires that an unmodified calibration cell is "
            "accepted. The negative controls require that shifted markers, "
            "colliding/shared marker addresses, an out-of-range plugin argument, "
            "a sample count that disagrees with the requested iterations, a "
            "cross-operation nested begin marker, and a missing plugin header are "
            "all rejected rather than silently producing a number. "
            "`plugin_perturbation_check` requires that the firmware reports the "
            "same results with and without the plugin.")
        add("")

    selfchecks = results.get("selfchecks", {})
    if selfchecks:
        add("### Gating self-checks (offline falsification)")
        add("")
        add("The gating logic is itself tested: each case below mutates the "
            "collected results (or feeds deliberately malformed plugin JSONL) and "
            "the tool must refuse to publish the affected ratio and must fail the "
            "run.")
        add("")
        add("| self-check | expected | outcome |")
        add("|---|---|---|")
        for name, rec in sorted(selfchecks.items()):
            add("| `%s` | rejected / reported | %s |"
                % (name, "detected" if rec.get("detected") else "NOT DETECTED"))
        add("")

    add("## 5. Reproducibility and consistency")
    add("")
    curve_config = m.get("curve_config") or "all"
    curve_note = ", curve_config=%s" % curve_config if curve_config != "all" else ""
    add("- matrix: boards=%s curves=%s%s profiles=%s revisions=%s, "
        "iterations=%s, independent repeats per cell=%s"
        % (",".join(m["boards"]), ",".join(m["curves"]), curve_note,
           ",".join(m["profiles"]), ",".join(m["revisions"]),
           m["iterations"], m["repeat"]))
    n_cells = len(results["cells"])
    n_runs = sum(len(c["runs"]) for c in results["cells"])
    add("- cells: %d, QEMU processes: %d" % (n_cells, n_runs))
    cell_problems = cell_set_problems(results)
    if cell_problems:
        add("- cell-set problems: %d (the matrix product expects %d cells)"
            % (len(cell_problems), len(m["boards"]) * len(m["curves"])
               * len(m["profiles"]) * len(m["revisions"])))
        for problem in cell_problems:
            add("  - %s" % problem)
    invalid = [r for c in results["cells"] for r in c["runs"] if r["problems"]]
    add("- runs rejected by the frozen firmware contract check: %d" % len(invalid))
    for c in results["cells"]:
        for r in c["runs"]:
            if r["problems"]:
                add("  - %s repeat %s: %s"
                    % (cell_key(c["board"], c["curve"], c["profile"], c["revision"]),
                       r["repeat"], "; ".join(r["problems"][:4])))
    gated = [r for r in summary if r["op"] in PERF_OPS and r["ratio"] is None]
    add("- non-reportable comparison rows (validity gate): %d" % len(gated))
    for row in gated:
        add("  - %s/%s/%s/%s: %s"
            % (row["board"], row["curve"], row["profile"], row["op"],
               "; ".join(row["gate_reasons"]) or "no data"))
    inconsistent = [r for r in summary
                    if r["op"] in PERF_OPS and r["ratio"] is not None
                    and (r["original_consistent"] is False
                         or r["opt03_consistent"] is False)]
    add("- reported rows with non-constant repeats: %d (each reported row pools "
        "%s repeats x %s iterations samples)"
        % (len(inconsistent), m["repeat"], m["iterations"]))
    add("- window records per run: %d (6 operations x %d iterations)"
        % (len(OP_NAMES) * m["iterations"], m["iterations"]))
    if curve_config != "all":
        add("- curve configuration: `%s` - each cell compiles only the curve it "
            "measures; the other four curves are disabled with "
            "`-DuECC_SUPPORTS_*=0`, so no cell of this report is an all-curve "
            "build and none is reported as one." % curve_config)
    identity_problems = config_identity_problems(results)
    has_capture = any(cell.get("config") for cell in results["cells"])
    fail_reasons = []
    if has_capture or identity_problems:
        fail_reasons.append("any cell's configuration is missing or contradicts "
                            "its curve_config")
    if cell_problems:
        fail_reasons.append("any matrix cell is missing, duplicated or unexpected")
    add("")
    add("The run fails (non-zero exit) if any repeat violates the frozen "
        "contract, any cell is incomplete, any comparison row is gated, or any "
        "control is not detected%s."
        % ("" if not fail_reasons else ", or " + ", or ".join(fail_reasons)))
    add("")

    if has_capture or identity_problems:
        if has_capture:
            add("### Effective compile configuration (recorded macros)")
            add("")
            add("Each cell's `uECC.c` compile line is preprocessed by the frozen "
                "runner with `-dM -E`, so the values below are the macros the "
                "compiler actually saw, not a restatement of the command line. "
                "`curves compiled in` is the set of `uECC_SUPPORTS_*` macros that "
                "ended up non-zero.")
            add("")
            add("| curve_config | curves compiled in | uECC_OPTIMIZATION_LEVEL | "
                "uECC_WORD_SIZE | uECC_MAX_WORDS | uECC_SQUARE_FUNC | "
                "uECC_ENABLE_VLI_API | uECC_VLI_NATIVE_LITTLE_ENDIAN | cells |")
            add("|---|---|---:|---:|---:|---:|---:|---:|---|")
            grouped = {}
            for cell in results["cells"]:
                identity = config_identity(cell)
                if identity is None:
                    continue
                key = (identity["curve_config"], tuple(identity["curves"]),
                       identity["lockstep"], identity["error"])
                grouped.setdefault(key, []).append(cell)
            macro_keys = ["uECC_OPTIMIZATION_LEVEL", "uECC_WORD_SIZE",
                          "uECC_MAX_WORDS", "uECC_SQUARE_FUNC",
                          "uECC_ENABLE_VLI_API", "uECC_VLI_NATIVE_LITTLE_ENDIAN"]
            for key in sorted(grouped, key=str):
                group_config, curves, lockstep, error = key
                cells_txt = str(len(grouped[key]))
                if error:
                    add("| %s | error | unknown | unknown | unknown | unknown | "
                        "unknown | unknown | %s |" % (group_config, cells_txt))
                    continue
                macros = dict(lockstep)
                add("| %s | %s | %s | %s | %s | %s | %s | %s | %s |"
                    % (group_config, ", ".join(curves) or "-",
                       *[macros.get(name) for name in macro_keys], cells_txt))
        else:
            add("### Configuration identity")
            add("")
            add("The matrix declares a curve configuration, but no cell carries "
                "a recorded macro capture, so no effective configuration can "
                "be shown.")
        add("")
        if identity_problems:
            add("**Configuration identity problems (this run fails):**")
            add("")
            for problem in identity_problems:
                add("- %s" % problem)
        else:
            add("Every recorded cell matches its `curve_config`: a `single` cell "
                "compiles exactly the curve it measures, and an `all` cell "
                "compiles the frozen five-curve set. A results file from before "
                "the capture existed is reported as unknown, never relabelled.")
        add("")

    add("### Environment and hashes")
    add("")
    for k, v in sorted(results["toolchain"].items()):
        add("- %s: %s" % (k, v))
    add("- plugin: `%s` sha256 `%s`" % (rel(results["plugin"]["path"]),
                                        results["plugin"]["sha256"]))
    add("- plugin source sha256: `%s`" % results["plugin"]["source_sha256"])
    add("- QEMU plugin header: %s sha256 `%s` (external, GPL-2.0-or-later, "
        "not vendored into the repository)"
        % (rel(results["plugin"]["header_dir"]), results["plugin"]["header_sha256"]))
    add("- plugin build argv: `%s`"
        % " ".join(rel(a) for a in results["plugin"]["build_argv"]))
    add("")
    add("### Firmware copy and patch")
    add("")
    fw = results["firmware"]
    add("- patch needle: `%s` -> `%s` (replaced %d occurrence)"
        % (fw["patch"]["needle"], fw["patch"]["replacement"],
           fw["patch"]["occurrences_replaced"]))
    add("- declaration added: `%s`" % fw["patch"]["declaration"])
    add("")
    add("| file | original sha256 | copy sha256 |")
    add("|---|---|---|")
    for name in sorted(fw["original"]):
        add("| %s | `%s` | `%s` |" % (name, fw["original"][name]["sha256"],
                                       fw["copy"].get(name, {}).get("sha256", "-")))
    add("")
    add("### Exported revision sources")
    add("")
    for rev, rec in sorted(results.get("sources", {}).items()):
        add("- %s = `%s`" % (rev, rec["commit"]))
        if rec.get("kind") == "worktree" or rec.get("dirty") is not None:
            add("  - origin: %s; git HEAD %s; dirty=%s"
                % (rec.get("kind") or "unknown", rec.get("git_head") or "unknown",
                   rec.get("dirty")))
            for line in rec.get("dirty_sources") or []:
                add("    - %s" % line)
        for name in sorted(rec["files"]):
            add("  - %s: `%s`" % (name, rec["files"][name]))
    add("")

    add("## 6. Wrapper share of each window")
    add("")
    add("The window starts at the call instruction, so the op wrapper's own code is "
        "included. The figures are **instruction counts of the wrapper symbol from "
        "`objdump -d`, excluding literal-pool `.word` data entries** (objdump prints "
        "those inside the symbol block but they are data, not executed "
        "instructions). They are the same for %s in every measured cell:"
        % ("both revisions" if len(revisions) == 2
           else "every revision of this matrix"))
    add("")
    add("| board | op | wrapper instructions | pool `.word` excluded |")
    add("|---|---|---:|---:|")
    wrapper_seen = {}
    provenance_seen = {}
    for cell in results["cells"]:
        meta, provenance = cell_wrapper_metadata(cell)
        for name, pair in meta.items():
            wrapper_seen.setdefault((cell["board"], name), set()).add(pair)
            provenance_seen.setdefault((cell["board"], name), set()).add(provenance)
    unknown_wrapper = False
    for (board, name) in sorted(wrapper_seen):
        if name not in PERF_OPS:
            continue
        vals = sorted(wrapper_seen[(board, name)],
                      key=lambda v: (-1 if v is None else v[0]))
        insns = {None if v is None else v[0] for v in vals}
        pools = {None if v is None else v[1] for v in vals}
        if None in insns or None in pools:
            unknown_wrapper = True
            insns_txt, pool_txt = "unknown", "unknown"
        else:
            i_sorted = sorted(insns)
            p_sorted = sorted(pools)
            insns_txt = (str(i_sorted[0]) if len(i_sorted) == 1
                         else "%d-%d" % (i_sorted[0], i_sorted[-1]))
            pool_txt = (str(p_sorted[0]) if len(p_sorted) == 1
                        else "%d-%d" % (p_sorted[0], p_sorted[-1]))
        add("| %s | %s | %s | %s |" % (board, name, insns_txt, pool_txt))
    add("")
    all_prov = set().union(*provenance_seen.values()) if provenance_seen else set()
    if "recorded" in all_prov:
        add("Provenance: these counts were recorded by the measurement run itself.")
    if "recounted" in all_prov:
        add("Provenance: the source results file predates literal-pool exclusion, so "
            "these counts were re-derived by re-running `objdump` on each cell's "
            "recorded ELF, and only where that ELF is still present and its "
            "SHA-256 still matches the hash recorded when it was measured.")
    if "unknown" in all_prov or unknown_wrapper:
        add("Some or all cells report `unknown`: their source results file stored a "
            "pool-inclusive count and the recorded ELF is no longer available (or "
            "no longer hash-matches), so the executed wrapper instruction count "
            "cannot be honestly reconstructed and is not guessed.")
    add("")
    add("Each window contains exactly one wrapper call per iteration, so the "
        "wrapper accounts for at most (count x %s) of the window's attributed "
        "instructions - a few tens out of millions. The wrapper is included, not "
        "subtracted." % m["iterations"])
    add("")
    pert = results.get("controls", {}).get("plugin_perturbation_check")
    if pert:
        wo = pert.get("without_plugin", {})
        wi = pert.get("with_plugin", {})
        add("The plugin's own perturbation of the measured program is controlled "
            "separately: the same ELF was run once without the plugin and once "
            "with it, under the same QEMU options, and the firmware's own "
            "reported results (fixture verdict, per-operation `ok` and sample "
            "counts, DONE status) were compared. Result: %s. Wall time on this "
            "host was %ss without and %ss with the plugin; that single "
            "observation shows the cost is within the run budget but does not "
            "by itself establish a precise overhead percentage, because no "
            "host-load or repeated-timing control was run."
            % ("identical" if pert.get("detected")
               else "DIFFERENT - see controls",
               wo.get("wall_seconds"), wi.get("wall_seconds")))
        add("")

    inconsistent_rows = [r for r in summary
                         if r["op"] in PERF_OPS and r["ratio"] is not None
                         and (r["original_consistent"] is False
                              or r["opt03_consistent"] is False)]
    add("## 7. Results")
    add("")
    add("Median is over all samples of the cell (valid repeats x iterations). "
        + ("All valid repeats were identical, so the median equals the single "
           "observed value. " if not inconsistent_rows else
           "Repeats that did not agree are marked inconsistent in the "
           "`consistent` column, and the median pools every recorded sample. ")
        + ("`ratio = <candidate> / %s` for the candidate named in each "
           "sub-table. " % base_short if len(candidate_revs) > 1
           else "`ratio = %s / %s`. " % (cand_short, base_short))
        + "A row whose data did not pass the validity gate shows `not "
          "reported` with its reason instead of a ratio.")
    add("")
    candidates = candidate_revs or [None]
    for profile in m["profiles"]:
        add("### %s" % profile)
        add("")
        for cand in candidates:
            label = revision_short(cand) if cand else cand_short
            if len(candidates) > 1:
                # More than one candidate: every sub-table names its own
                # candidate, so no candidate's numbers can be read as another's.
                add("#### candidate %s" % revision_label(cand, tokens.get(cand, "")))
                add("")
            add("| board | curve | op | %s | %s | ratio | delta | consistent |"
                % (base_short, label))
            add("|---|---|---|---:|---:|---:|---:|---|")
            for row in summary:
                if row["profile"] != profile or row["op"] not in PERF_OPS:
                    continue
                if row["candidate_revision"] != cand:
                    continue
                if row["ratio"] is None:
                    add("| %s | %s | %s | %s | %s | not reported | - | %s |"
                        % (row["board"], row["curve"], row["op"],
                           row["original_median"], row["opt03_median"],
                           "; ".join(row["gate_reasons"]) or "no data"))
                    continue
                add("| %s | %s | %s | %d | %d | %.3f | %+.1f%% | %s |"
                    % (row["board"], row["curve"], row["op"], row["original_median"],
                       row["opt03_median"], row["ratio"], row["delta_pct"],
                       "yes" if (row["original_consistent"] and row["opt03_consistent"])
                       else "NO"))
            add("")
    for cand in candidates:
        if len(candidates) > 1:
            add("### Ratio range per board (candidate %s)"
                % revision_label(cand, tokens.get(cand, "")))
        else:
            add("### Ratio range per board")
        add("")
        add("| profile | op | M0 ratio range | M4 ratio range |")
        add("|---|---|---|---|")
        for profile in m["profiles"]:
            for op in PERF_OPS:
                rows = [r for r in summary
                        if r["profile"] == profile and r["op"] == op
                        and r["candidate_revision"] == cand
                        and r["ratio"] is not None]
                r0 = [r["ratio"] for r in rows if r["board"] == "microbit"]
                r4 = [r["ratio"] for r in rows if r["board"] == "mps2-an386"]
                if not r0 or not r4:
                    continue
                add("| %s | %s | %.3f-%.3f | %.3f-%.3f |"
                    % (profile, op, min(r0), max(r0), min(r4), max(r4)))
        add("")
    add("Cortex-M0 and Cortex-M4 ratios are shown side by side as measured; the "
        "difference between them is **not** attributed to the `IT` counting caveat "
        "(section 3), because the two builds also differ in instruction set, "
        "register allocation and code layout.")
    add("")

    add("### Edge operation (excluded from the comparison)")
    add("")
    edge_rows = {}
    edge_problems = {}
    for cell in results["cells"]:
        for run in cell["runs"]:
            rec = run["ops"].get(EDGE_OP)
            if rec is not None:
                edge_rows.setdefault(cell["revision"], set()).add(
                    (rec.get("ok"), rec.get("samples"), run["firmware"].get("done_status")))
            for problem in run.get("edge_problems", []):
                edge_problems.setdefault(cell["revision"], set()).add(problem)
    for revision in sorted(edge_rows):
        add("- %s `%s`: observed (ok, samples, firmware status) = %s"
            % (revision, EDGE_OP, sorted(edge_rows[revision], key=str)))
        for problem in sorted(edge_problems.get(revision, [])):
            add("  - %s" % problem)
    add("")
    add("`%s` is a correctness-only edge case. On the original revision its "
        "fixture check fails; it is therefore listed here and never used as a "
        "performance result. The five measured operations are fixture-verified "
        "in every run of every cell." % EDGE_OP)
    add("")
    n_perf = sum(1 for r in summary if r["op"] in PERF_OPS and r["ratio"] is not None)
    n_diag = sum(1 for r in summary if r["op"] not in PERF_OPS)
    add("The comparison table therefore has **%d performance ratios** (5 operations "
        "x boards x curves x profiles) and **%d correctness-only diagnostic rows** "
        "(`%s`), which carry their raw windows, medians and verdicts but are "
        "structurally incapable of a ratio: the summary row is marked "
        "`correctness_only` and its `ratio`/`delta_pct` are `None`."
        % (n_perf, n_diag, EDGE_OP))
    add("")

    add("## 8. Relation to the earlier SysTick tick measurements")
    add("")
    add("The performance report in `docs/qemu-performance.md` reports QEMU "
        "*SysTick virtual-time ticks* (wrap-guarded, with the timer's read "
        "overhead stated) measured by the **un-instrumented** benchmark firmware. "
        "That rig's timed region was exactly the `op->fn()` call, so its ticks "
        "excluded the thunk and the markers because the thunk did not exist and "
        "the timer read the call directly. In the instrumented copy used here the "
        "timed region is `bench_iccall(...)`, so `timer_begin`/`timer_end` bracket "
        "the thunk prologue/epilogue and both marker instructions as well: tick "
        "values from an instrumented run are therefore not the same quantity as "
        "the historical un-instrumented ticks, and this document does not compare "
        "or convert them.")
    add("")
    add("The guest-instruction counts here come only from the TCG plugin, never "
        "from ticks, and the two units are not interchangeable:")
    add("")
    add("- the tick number is a virtual-time interval derived from QEMU's icount "
        "clock; the instruction count is what the TCG plugin attributes between "
        "the two markers.")
    add("- the instruction window excludes the thunk prologue/epilogue and the two "
        "markers by the `- 1` rule and includes the wrapper; the historical ticks "
        "excluded the newly added thunk and the markers, because the call was "
        "direct and those instructions did not exist in that rig.")
    add("- neither number is a real MCU cycle count, and the ratio of the two "
        "must not be read as an IPC or a clock-frequency estimate.")
    add("")
    if (base_rev, cand_rev) == LEGACY_PAIR:
        add("What the two agree on qualitatively is the direction: the OPT03 revision "
            "executes more instructions and more virtual ticks for the same "
            "operations, because the completeness fixes add work to the common path "
            "(see `docs/performance-optimization.md`).")
    else:
        add("The qualitative direction stated in the historical report above "
            "belongs to the `original` vs `opt03` pair; for this matrix no such "
            "sentence is derived here - read the ratios in section 7 instead. "
            "The two units are not converted or compared anywhere in this "
            "document.")
    add("")

    add("## 9. Limitations")
    add("")
    add("- QEMU 10.2.1 TCG is not cycle-accurate. Real MCU cycles require real "
        "hardware on a bench with a cycle counter; this environment does not "
        "have one, so no cycle claim is made here.")
    add("- The counter counts attributed instruction slots (section 3); on ARMv7-M "
        "an instruction skipped by a false `IT` condition inside the executed "
        "block is still counted, and the dynamic size of that effect is not "
        "quantified here. It is not a pipeline retired count.")
    add("- One fixture input set per curve is used (fixed dense vectors, "
        "including the deterministic RNG replay). Counts are exact for those "
        "inputs, not an average over all inputs, and not a worst case.")
    add("- The plugin's wall-time cost was observed once with and once without the "
        "plugin (section 6); that bounds the run budget but is not a precise "
        "overhead measurement.")
    add("- The edge operation `compute_public_d1` is measured too, but it is "
        "correctness-only and is excluded from the performance comparison; on the "
        "original revision it is a known fixture failure and is reported "
        "separately rather than as a fast result.")
    add("- The window includes the deterministic RNG callback and libgcc helpers "
        "when they execute, so it is not a pure API arithmetic cost.")
    add("")

    Path(path).write_text("\n".join(lines).rstrip("\n") + "\n")
    return lines


def run_controls(args, results, out_root, so, bench_qemu, fw_info):
    """Negative/positive controls proving the checks actually reject bad input.

    Each control is expected to be *detected*. A control that silently passes
    (i.e. the harness fails to notice a broken setup) is reported as a failure.
    """
    controls = {}

    # --- positive control: an unmodified selftest cell is accepted ------- #
    board = results["matrix"]["boards"][0]
    elf = out_root / "selftest" / ("selftest-%s.elf" % board)
    if elf.is_file():
        syms = read_symbols(elf)
        tags = selftest_tags(board)
        markers = [(syms["bench_icwin_begin_%d" % i], syms["bench_icwin_end_%d" % i])
                   for i in range(len(tags))]
        jsonl = out_root / "controls" / "positive.jsonl"
        jsonl.parent.mkdir(parents=True, exist_ok=True)
        if jsonl.exists():
            jsonl.unlink()
        rc, _o, _e, _a = run_qemu(board, elf, plugin_spec(so, markers, jsonl), args.timeout)
        meta, windows, perrors = parse_plugin_jsonl(jsonl)
        expected = selftest_expected(elf)
        ok = (rc == 0 and not perrors and len(windows) == len(tags)
              and all(windows[i]["window"] == expected[name]
                      for i, name in enumerate(tags)))
        controls["positive_selftest_accepted"] = {
            "expected": "accepted", "detected": bool(ok),
            "measured": {tags[i]: windows[i]["window"] for i in range(len(windows))}
            if len(windows) == len(tags) else None,
            "expectations": {k: v for k, v in expected.items() if k.startswith("cal_")},
        }

        # --- negative control: markers shifted off the real boundaries ---- #
        bad = [(b + 2, e + 2) for b, e in markers]
        jsonl = out_root / "controls" / "marker_shift.jsonl"
        if jsonl.exists():
            jsonl.unlink()
        rc, _o, _e, _a = run_qemu(board, elf, plugin_spec(so, bad, jsonl), args.timeout)
        meta, windows, perrors = parse_plugin_jsonl(jsonl)
        mismatch = (len(windows) != len(tags) or bool(perrors)
                    or any(windows[i]["window"] != expected[name]
                           for i, name in enumerate(tags) if i < len(windows)))
        controls["negative_shifted_markers_rejected"] = {
            "expected": "mismatch detected", "detected": bool(mismatch),
            "measured": [w["window"] for w in windows], "plugin_errors": perrors,
        }

        # --- negative control: plugin argument out of range ---------------- #
        jsonl = out_root / "controls" / "badarg.jsonl"
        if jsonl.exists():
            jsonl.unlink()
        spec = "file=%s,cnt=99,out=%s" % (so, jsonl)
        rc, _o, err, _a = run_qemu(board, elf, spec, args.timeout)
        detected = rc != 0 and "INSNWIN fatal" in (err or "")
        controls["negative_bad_plugin_arg_rejected"] = {
            "expected": "plugin refuses to install", "detected": bool(detected),
            "qemu_exit": rc, "stderr_head": (err or "")[:200],
        }

        # --- negative control: begin marker collision ---------------------- #
        bad_dup = list(markers)
        bad_dup[1] = (markers[1][0], markers[0][1])  # end_1 == end_0
        jsonl = out_root / "controls" / "collision.jsonl"
        if jsonl.exists():
            jsonl.unlink()
        rc, _o, err, _a = run_qemu(board, elf, plugin_spec(so, bad_dup, jsonl),
                                   args.timeout)
        detected = rc != 0 and "collision" in (err or "")
        controls["negative_marker_collision_rejected"] = {
            "expected": "plugin refuses colliding marker addresses",
            "detected": bool(detected), "qemu_exit": rc,
            "stderr_head": (err or "")[:200],
        }

        # --- negative control: nested begin marker (cross-op) -------------- #
        nest_elf, _argv = build_selftest(out_root, board, nest=True)
        nsyms = read_symbols(nest_elf)
        nmarkers = [(nsyms["bench_icwin_begin_0"], nsyms["bench_icwin_end_0"]),
                    (nsyms["bench_icwin_begin_1"], nsyms["bench_icwin_end_1"])]
        jsonl = out_root / "controls" / "nested.jsonl"
        if jsonl.exists():
            jsonl.unlink()
        rc, _o, err, _a = run_qemu(board, nest_elf,
                                   plugin_spec(so, nmarkers, jsonl), args.timeout)
        nmeta, nwindows, nperrors = parse_plugin_jsonl(jsonl)
        nested_reported = any("nested begin" in e for e in nperrors)
        # The nested control must be caught as an error (the plugin flags the
        # nesting and refuses to treat the inner pair as a clean window); the
        # outer window may still close, so the check is on the error, not on an
        # empty window list.
        controls["negative_nested_begin_rejected"] = {
            "expected": "cross-op nested begin reported",
            "detected": bool(nested_reported),
            "plugin_errors": nperrors,
            "windows_recorded": len(nwindows),
            "stderr_flags": [line for line in (err or "").splitlines()
                             if line.startswith("INSNWIN")][:3],
        }
    else:
        controls["positive_selftest_accepted"] = {
            "expected": "accepted", "detected": False,
            "error": "selftest ELF missing (was --skip-selftest used?)"}

    # --- negative control: samples vs requested iterations ------------- #
    if results["cells"]:
        cell = results["cells"][0]
        elf = Path(cell["elf"])
        syms = read_symbols(elf)
        markers = [(syms["bench_icwin_begin_%d" % i], syms["bench_icwin_end_%d" % i])
                   for i in range(len(OP_NAMES))]
        ctrl_dir = out_root / "controls" / "iteration_mismatch"
        ctrl_dir.mkdir(parents=True, exist_ok=True)
        jsonl = ctrl_dir / "windows.jsonl"
        if jsonl.exists():
            jsonl.unlink()
        artifact = bench_qemu.BuildArtifact(
            revision=cell["revision"], board=cell["board"], curve=cell["curve"],
            opt=cell["opt"], elf=elf, map_file=elf.with_suffix(".map"),
            stdio_log=ctrl_dir / "qemu.stdout", uecc_obj=None, uecc_su=None,
            argv=[], sizes={})
        rec = bench_qemu.execute_run(
            artifact, icount=True, semihost=True, timeout=args.timeout,
            plugin=plugin_spec(so, markers, jsonl))
        # Ask the frozen contract checker for one more iteration than the
        # firmware produced: it must report the mismatch instead of accepting it.
        problems = ["%s: %s" % (op, reason) if op else reason
                    for op, reason in filter_contract_problems(
                        bench_qemu.run_problems(
                            rec, cell["board"], requested=args.iterations + 1,
                            curve=cell["curve"]))[0]]
        controls["negative_sample_count_mismatch_rejected"] = {
            "expected": "sample-count mismatch reported", "detected": bool(problems),
            "problems": problems[:4], "cell": cell_key(cell["board"], cell["curve"],
                                                        cell["profile"], cell["revision"]),
        }

        # --- plugin perturbation control --------------------------------- #
        # The same ELF is run once with and once without the plugin; the plugin
        # must not change the firmware's own reported results. Wall time is
        # recorded as a bounded cost observation, not as a claim of zero
        # overhead, and no external load control is applied.
        pert_dir = out_root / "controls" / "perturbation"
        pert_dir.mkdir(parents=True, exist_ok=True)
        results_by_mode = {}
        for mode, plugin in (("without_plugin", None),
                             ("with_plugin", plugin_spec(so, markers,
                                                         pert_dir / "windows.jsonl"))):
            art = bench_qemu.BuildArtifact(
                revision=cell["revision"], board=cell["board"], curve=cell["curve"],
                opt=cell["opt"], elf=elf, map_file=elf.with_suffix(".map"),
                stdio_log=pert_dir / ("%s.stdout" % mode), uecc_obj=None,
                uecc_su=None, argv=[], sizes={})
            start = _time.monotonic()
            rec = bench_qemu.execute_run(art, icount=True, semihost=True,
                                         timeout=args.timeout, plugin=plugin)
            wall = _time.monotonic() - start
            probs = ["%s: %s" % (op, reason) if op else reason
                     for op, reason in filter_contract_problems(
                         bench_qemu.run_problems(
                             rec, cell["board"], requested=args.iterations,
                             curve=cell["curve"]))[0]]
            results_by_mode[mode] = {
                "exit_code": rec["exit_code"], "wall_seconds": round(wall, 3),
                "fixture_ok": rec.get("fixture_ok"),
                "done_status": rec.get("done_status"),
                "contract_problems": probs,
                "op_results": {op["op"]: [op.get("ok"), len(op.get("samples", []))]
                               for op in rec.get("ops", [])},
            }
        same = (results_by_mode["without_plugin"]["op_results"]
                == results_by_mode["with_plugin"]["op_results"]
                and results_by_mode["without_plugin"]["fixture_ok"]
                == results_by_mode["with_plugin"]["fixture_ok"]
                and results_by_mode["without_plugin"]["done_status"]
                == results_by_mode["with_plugin"]["done_status"])
        controls["plugin_perturbation_check"] = {
            "expected": "firmware's own results identical with and without the plugin",
            "detected": bool(same and not results_by_mode["with_plugin"]["contract_problems"]),
            "without_plugin": results_by_mode["without_plugin"],
            "with_plugin": results_by_mode["with_plugin"],
        }

    # --- negative control: missing QEMU plugin header ------------------- #
    try:
        resolve_header_dir(str(out_root / "definitely-not-a-header-dir"),
                           allow_default=False)
        detected = False
        note = "resolve_header_dir unexpectedly succeeded"
    except SystemExit as exc:
        detected = "qemu-plugin.h" in str(exc)
        note = str(exc)[:200]
    controls["negative_missing_header_reported"] = {
        "expected": "explicit error naming the header", "detected": bool(detected),
        "message": note,
    }

    results["controls"] = controls
    return controls


def evaluate_gates(results, summary):
    """Everything that must fail a run, as a dict of concrete reason lists.

    Shared by the exit-status decision and by the offline self-checks so that a
    "fail-hard" claim is itself tested rather than asserted.
    """
    invalid_runs = [(cell_key(c["board"], c["curve"], c["profile"], c["revision"]),
                     r["repeat"], r["problems"])
                    for c in results["cells"] for r in c["runs"] if r["problems"]]
    short_cells = [cell_key(c["board"], c["curve"], c["profile"], c["revision"])
                   for c in results["cells"] if not c.get("valid")]
    gated_rows = [(row["board"], row["curve"], row["profile"], row["op"],
                   row["gate_reasons"])
                  for row in summary
                  if row["op"] in PERF_OPS and row["ratio"] is None]
    undetected = [name for name, rec in results.get("controls", {}).items()
                  if not rec.get("detected")]
    bad_selftest = [board for board, rec in results.get("selftest", {}).items()
                    if not rec.get("ok")]
    # A recorded cell whose real compiled curve set contradicts its stated
    # curve_config is a mislabelled configuration (e.g. a single-curve cell that
    # actually built all five curves) and fails the run instead of being
    # published under the wrong identity.
    return {"invalid_runs": invalid_runs, "short_cells": short_cells,
            "gated_rows": gated_rows, "undetected_controls": undetected,
            "bad_selftest": bad_selftest,
            "config_identity": config_identity_problems(results),
            "cell_set": cell_set_problems(results)}


def gates_failed(gates):
    return bool(any(gates.values()))


def run_offline_selfchecks(results, out_root):
    """Falsification tests of the gating logic, on a mutated copy in memory.

    Each case mutates the *already collected* results and then asks whether the
    tool would still publish a ratio / still exit 0. A case that is not caught is
    reported as a failure of the tool itself.
    """
    import copy
    checks = {}
    baseline_rev = results["matrix"]["revisions"][0]
    base = copy.deepcopy(results)
    for cell in base["cells"]:
        cell["runs"] = [dict(r) for r in cell["runs"]]

    def first_cell(pred=lambda c: True):
        for c in base["cells"]:
            if pred(c):
                return c
        return None

    def recheck():
        summary = aggregate(base)
        return summary, evaluate_gates(base, summary)

    # 1: a run with recorded problems must not feed a ratio.
    cell = first_cell(lambda c: c["revision"] == baseline_rev)
    if cell is not None:
        cell["runs"][0]["problems"] = ["injected: synthetic failure"]
        summary, gates = recheck()
        rows = [r for r in summary if r["board"] == cell["board"]
                and r["curve"] == cell["curve"] and r["profile"] == cell["profile"]
                and r["op"] in PERF_OPS]
        detected = (all(r["ratio"] is None for r in rows)
                    and gates_failed(gates) and len(gates["invalid_runs"]) >= 1)
        checks["inject_run_problem_withholds_ratio_and_fails"] = {
            "detected": bool(detected),
            "ratios": [r["ratio"] for r in rows],
            "gate_reasons": [r["gate_reasons"] for r in rows][:1],
        }

    # 2: a dropped repeat makes the cell invalid.
    base = copy.deepcopy(results)
    for c in base["cells"]:
        c["runs"] = [dict(r) for r in c["runs"]]
    cell = first_cell(lambda c: c["revision"] == baseline_rev)
    if cell is not None:
        cell["runs"] = cell["runs"][:-1]
        summary, gates = recheck()
        rows = [r for r in summary if r["board"] == cell["board"]
                and r["curve"] == cell["curve"] and r["profile"] == cell["profile"]
                and r["op"] in PERF_OPS]
        detected = (all(r["ratio"] is None for r in rows) and gates_failed(gates)
                    and any(cell_key(cell["board"], cell["curve"], cell["profile"],
                                     cell["revision"]) == k for k in gates["short_cells"]))
        checks["missing_repeat_invalidates_cell"] = {
            "detected": bool(detected), "ratios": [r["ratio"] for r in rows],
        }

    # 3: a single perturbed window value must be caught as inconsistency.
    #    Needs at least two samples in one cell (repeat x iterations >= 2); with
    #    a single sample there is nothing to be inconsistent with, so the check
    #    is skipped instead of false-alarming.
    base = copy.deepcopy(results)
    for c in base["cells"]:
        c["runs"] = [dict(r) for r in c["runs"]]
    m = base["matrix"]
    enough_samples = int(m["repeat"]) * int(m["iterations"]) >= 2
    cell = first_cell(lambda c: c["revision"] == baseline_rev)
    if not enough_samples:
        checks["inconsistent_window_withholds_ratio_and_fails"] = {
            "detected": True, "skipped": "repeat x iterations < 2, nothing to compare",
        }
    elif cell is not None and cell["runs"][0]["windows"].get("compute_public"):
        vals = list(cell["runs"][0]["windows"]["compute_public"])
        vals[0] = vals[0] + 1
        cell["runs"][0]["windows"]["compute_public"] = vals
        summary, gates = recheck()
        row = [r for r in summary if r["board"] == cell["board"]
               and r["curve"] == cell["curve"] and r["profile"] == cell["profile"]
               and r["op"] == "compute_public"]
        detected = (bool(row) and row[0]["ratio"] is None
                    and row[0]["original_consistent"] is False
                    and gates_failed(gates))
        checks["inconsistent_window_withholds_ratio_and_fails"] = {
            "detected": bool(detected),
            "ratio": row[0]["ratio"] if row else None,
            "consistent": row[0]["original_consistent"] if row else None,
            "gate_reasons": row[0]["gate_reasons"] if row else None,
        }

    # 4: an undetected control must fail the run.
    base = copy.deepcopy(results)
    for c in base["cells"]:
        c["runs"] = [dict(r) for r in c["runs"]]
    if base.get("controls"):
        name = sorted(base["controls"])[0]
        base["controls"][name] = dict(base["controls"][name])
        base["controls"][name]["detected"] = False
        summary, gates = recheck()
        detected = (gates_failed(gates)
                    and name in gates["undetected_controls"])
        checks["undetected_control_fails_run"] = {
            "detected": bool(detected), "control": name,
            "undetected": gates["undetected_controls"],
        }

    # 5: bad plugin JSONL must be rejected by the strict parser.
    bad_dir = Path(out_root) / "selfcheck"
    bad_dir.mkdir(parents=True, exist_ok=True)
    cases = {
        "bool_counter": ('{"kind":"window","seq":0,"vcpu":0,"op":0,'
                         '"begin_total":true,"end_total":3,"delta":2,"window":1}',
                         True),
        "bad_delta": ('{"kind":"window","seq":0,"vcpu":0,"op":0,'
                      '"begin_total":1,"end_total":5,"delta":3,"window":2}',
                      True),
        "op_out_of_range": ('{"kind":"window","seq":0,"vcpu":0,"op":99,'
                            '"begin_total":1,"end_total":5,"delta":4,"window":3}',
                            True),
        "zero_window": ('{"kind":"window","seq":0,"vcpu":0,"op":0,'
                        '"begin_total":1,"end_total":2,"delta":1,"window":0}',
                        True),
        "two_metas": ('{"kind":"plugin_meta","windows":1}\n'
                      '{"kind":"plugin_meta","windows":1}', True),
        "good": ('{"kind":"plugin_meta","windows":1}\n'
                 '{"kind":"window","seq":0,"vcpu":0,"op":0,'
                 '"begin_total":1,"end_total":5,"delta":4,"window":3}', False),
    }
    parser_results = {}
    for name, (text, expect_error) in cases.items():
        path = bad_dir / ("%s.jsonl" % name)
        path.write_text(text + "\n")
        meta, windows, errors = parse_plugin_jsonl(path, nops=len(OP_NAMES))
        ok = bool(errors) if expect_error else not errors
        parser_results[name] = {"expect_error": expect_error,
                                "errors": errors[:2], "detected": bool(ok)}
    checks["strict_plugin_parser"] = {
        "detected": all(v["detected"] for v in parser_results.values()),
        "cases": parser_results,
    }

    # 6: a correctness-only operation must never acquire a performance ratio, on
    #    the real collected data. This is a positive control on the actual
    #    baseline-revision `compute_public_d1` edge case, which is expected to
    #    fail its fixture check while every measured operation succeeds: the
    #    failing edge row must still be present with its raw observation, and it
    #    must have no ratio at all.
    base = copy.deepcopy(results)
    for c in base["cells"]:
        c["runs"] = [dict(r) for r in c["runs"]]
    summary = aggregate(base)
    edge_rows = [r for r in summary if r["op"] not in PERF_OPS]
    perf_rows = [r for r in summary if r["op"] in PERF_OPS]
    edge_with_ratio = [r for r in edge_rows if r["ratio"] is not None
                       or r["delta_pct"] is not None]
    perf_without_ratio = [r for r in perf_rows if r["ratio"] is None]
    real_edge_failure = any(
        rec.get("op") == EDGE_OP and rec.get("ok") is False
        for c in results["cells"] if c["revision"] == baseline_rev
        for run in c["runs"] for rec in [run["ops"].get(EDGE_OP)] if rec)
    observed = [r for r in edge_rows if r["original_samples"] or r["opt03_samples"]]
    checks["correctness_only_op_never_gets_ratio"] = {
        "detected": bool(edge_rows and not edge_with_ratio and not perf_without_ratio
                         and len(observed) == len(edge_rows)),
        "edge_rows": len(edge_rows), "edge_rows_with_ratio": len(edge_with_ratio),
        "perf_rows": len(perf_rows), "perf_rows_without_ratio": len(perf_without_ratio),
        "original_edge_fixture_failure_observed": bool(real_edge_failure),
        "correctness_only_flags": sorted({r["correctness_only"] for r in edge_rows}),
    }
    return checks


def build_parser():
    """Command line of the tool (kept separate so it can be tested offline)."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--boards", default=",".join(DEFAULT_BOARDS))
    parser.add_argument("--curves", default="secp256r1",
                        help="'all' or a comma list from %s" % ",".join(ALL_CURVES))
    parser.add_argument("--curve-config", default="all", choices=list(CURVE_CONFIGS),
                        help="'all' compiles every supported curve (the library "
                             "default, as in every previously recorded cell); "
                             "'single' compiles only the curve each cell measures, "
                             "and the recorded cell identity says so")
    parser.add_argument("--profiles", default="O2-lib2,O3-lib4",
                        help="comma list from %s" % ",".join(PROFILES))
    parser.add_argument("--revisions", default="original,opt03",
                        help="comma list of revisions; pinned names: %s, plus any "
                             "revision the frozen runner can resolve (a raw commit, "
                             "or 'worktree' for the working tree)"
                             % ",".join(sorted(REVISIONS)))
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--qemu-header-dir", default=None)
    parser.add_argument("--skip-selftest", action="store_true")
    parser.add_argument("--skip-controls", action="store_true")
    parser.add_argument("--skip-selfchecks", action="store_true")
    parser.add_argument("--skip-build", action="store_true",
                        help="reuse already-built ELFs (still re-verifies hashes)")
    parser.add_argument("--write-doc", default=None,
                        help="write the generated markdown report to this path")
    parser.add_argument("--report-only", default=None, metavar="RESULTS_JSON",
                        help="regenerate the markdown report from an existing "
                             "results.json without running QEMU again")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.report_only:
        if not args.write_doc:
            raise SystemExit("--report-only requires --write-doc")
        data = json.loads(Path(args.report_only).read_text())
        # Re-aggregate from the recorded per-run data instead of trusting the
        # file's stored summary, so a summary written by an older version (or a
        # hand-edited one) cannot be published: correctness-only rows lose any
        # stale ratio here. The gates and the offline self-checks are re-run on
        # the same data, and the process exits non-zero if anything fails.
        summary = aggregate(data)
        data["summary"] = summary
        selfchecks = data.get("selfchecks")
        if not args.skip_selfchecks:
            selfchecks = run_offline_selfchecks(data, Path(args.out))
            data["selfchecks"] = selfchecks
        gates = evaluate_gates(data, summary)
        bad_selfchecks = [name for name, rec in (selfchecks or {}).items()
                          if not rec.get("detected")]
        log("failures   : %d invalid run(s); %d incomplete cell(s); %d non-reportable "
            "row(s)" % (len(gates["invalid_runs"]), len(gates["short_cells"]),
                        len(gates["gated_rows"])))
        if gates["cell_set"]:
            log("             cell set: %d problem(s)" % len(gates["cell_set"]))
        if gates["config_identity"]:
            log("             configuration identity: %d mislabelled cell(s)"
                % len(gates["config_identity"]))
        if bad_selfchecks:
            log("             gating self-checks not detected: %s"
                % ", ".join(bad_selfchecks))
        write_report(args.write_doc, data, summary, sys.argv)
        log("report     : %s (from %s, no QEMU run)" % (args.write_doc, args.report_only))
        return 2 if gates_failed(gates) or bad_selfchecks else 0

    boards = validate_axis("boards", [b.strip() for b in args.boards.split(",") if b.strip()])
    curves = validate_axis("curves", expand_curves(args.curves))
    profiles = validate_axis("profiles",
                             [p.strip() for p in args.profiles.split(",") if p.strip()])
    revisions = validate_axis("revisions",
                              [r.strip() for r in args.revisions.split(",") if r.strip()])
    for p in profiles:
        if p not in PROFILES:
            raise SystemExit("unknown profile %r" % p)
    if len(revisions) < 2:
        # The tool compares one baseline against candidates; a single revision
        # would produce a table whose every row has no counterpart.
        raise SystemExit("setup error: at least two revisions are required "
                         "(baseline,candidate[,...])")

    out_root = Path(args.out)
    if not out_root.is_absolute():
        out_root = (REPO_ROOT / out_root).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    bench_qemu = load_bench_qemu()

    for b in boards:
        if b not in bench_qemu.BOARDS:
            raise SystemExit("unknown board %r" % b)
    # Revision tokens come from the pinned table or the frozen runner's own
    # resolver; an unknown token fails before anything is exported or built.
    rev_tokens = resolve_revision_tokens(revisions, bench_qemu)

    results = {
        "generated_by": "scripts/bench_qemu_instructions.py",
        "revisions": {r: rev_tokens[r] for r in revisions},
        "out_root": str(out_root),
        "report_doc": args.write_doc,
        "toolchain": {
            "cc": tool_version([CC, "--version"]),
            "nm": tool_version([NM, "--version"]),
            "objdump": tool_version([OBJDUMP, "--version"]),
            "qemu": tool_version([QEMU, "--version"]),
            "host_gcc": tool_version(["gcc", "--version"]),
        },
        "matrix": {"boards": boards, "curves": curves, "profiles": profiles,
                   "revisions": revisions, "iterations": args.iterations,
                   "repeat": args.repeat,
                   "curve_config": args.curve_config},
        "cells": [],
        "selftest": {},
        "controls": {},
    }

    header_dir = resolve_header_dir(args.qemu_header_dir)
    so, plugin_argv = build_plugin(out_root, header_dir)
    results["plugin"] = {"source": str(PLUGIN_SRC), "source_sha256": sha256_file(PLUGIN_SRC),
                         "path": str(so), "sha256": sha256_file(so),
                         "build_argv": plugin_argv, "header_dir": str(header_dir),
                         "header_sha256": sha256_file(header_dir / "src" / "qemu-plugin.h")}
    log("plugin     : %s (api version from header)" % so)

    # ---- calibration selftest ------------------------------------------- #
    if not args.skip_selftest:
        for board in boards:
            elf, selftest_argv = build_selftest(out_root, board)
            expected = selftest_expected(elf)
            syms = read_symbols(elf)
            tags = selftest_tags(board)
            n = len(tags)
            markers = [(syms["bench_icwin_begin_%d" % i], syms["bench_icwin_end_%d" % i])
                       for i in range(n)]
            jsonl = out_root / "selftest" / ("win-%s.jsonl" % board)
            if jsonl.exists():
                jsonl.unlink()
            rc, stdout, stderr, qargv = run_qemu(board, elf, plugin_spec(so, markers, jsonl),
                                                 args.timeout)
            meta, windows, perrors = parse_plugin_jsonl(jsonl)
            measured = {}
            problems = list(perrors)
            if len(windows) != n:
                problems.append("selftest windows=%d expected %d" % (len(windows), n))
            else:
                for i, name in enumerate(tags):
                    measured[name] = windows[i]["window"]
                    if windows[i]["op"] != i:
                        problems.append("selftest marker order %r" % [w["op"] for w in windows])
                    if windows[i]["window"] != expected[name]:
                        problems.append("selftest %s measured %d expected %d"
                                        % (name, windows[i]["window"], expected[name]))
            if rc != 0:
                problems.append("selftest qemu exit %d" % rc)
            results["selftest"][board] = {
                "elf": str(elf), "elf_sha256": sha256_file(elf),
                "build_argv": selftest_argv, "qemu_argv": qargv,
                "tags": tags, "expected": expected, "measured": measured,
                "markers": [{"op": tags[i],
                             "begin_raw": markers[i][0],
                             "end_raw": markers[i][1],
                             "begin_norm": normalise_addr(markers[i][0]),
                             "end_norm": normalise_addr(markers[i][1])}
                            for i in range(n)],
                "plugin_meta": meta, "problems": problems, "ok": not problems,
            }
            log("selftest   : %-11s expected=%s measured=%s -> %s"
                % (board, expected, measured, "ok" if not problems else "FAIL"))
            if problems:
                log("           : " + "; ".join(problems))
        if any(not v["ok"] for v in results["selftest"].values()):
            log("SELFTEST FAILED: aborting before the matrix")
            (out_root / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True))
            return 2

    # ---- export revisions ------------------------------------------------ #
    src_root = out_root / "src"
    exports = {}
    for rev in revisions:
        token = rev_tokens[rev]
        meta = bench_qemu.export_revision(token, src_root / token)
        exports[rev] = meta
        entry = {
            "commit": token,
            "files": {k: v.get("sha256") for k, v in meta.get("files", {}).items()},
        }
        # A worktree export is not a pinned commit: record what it really was
        # (git HEAD plus the dirty library sources) so the identity of the
        # measured source can never be mistaken for a fixed revision.
        for key in ("kind", "git_head", "dirty", "dirty_sources"):
            if meta.get(key) is not None:
                entry[key] = meta[key]
        results["sources"] = results.get("sources", {})
        results["sources"][rev] = entry
        log("export     : %-9s -> %s%s"
            % (rev, token[:12] if token != "worktree" else "worktree",
               " (dirty: %s)" % ", ".join(meta.get("dirty_sources") or [])
               if meta.get("dirty_sources") else ""))

    # ---- firmware copy --------------------------------------------------- #
    fw_info = prepare_firmware(out_root)
    results["firmware"] = fw_info
    log("firmware   : copied to %s (patch verified=%s)"
        % (fw_info["dir"], fw_info["patch_verified_in_copy"]))
    if not fw_info["patch_verified_in_copy"]:
        raise SystemExit("setup error: firmware patch not present in the copy")

    fw_spec = bench_qemu.load_firmware(Path(fw_info["dir"]), boards[0])
    results["firmware"]["spec"] = {
        "sources": [str(p) for p in fw_spec.sources],
        "ldflags": list(fw_spec.ldflags),
        "linker_scripts": dict(fw_spec.linker_scripts),
    }

    # ---- matrix ---------------------------------------------------------- #
    for board in boards:
        spec = fw_spec if board == boards[0] else bench_qemu.load_firmware(
            Path(fw_info["dir"]), board)
        for curve in curves:
            for profile in profiles:
                for rev in revisions:
                    run_cell(args, bench_qemu, spec, so, src_root, out_root,
                             board, curve, profile, rev, rev_tokens, results)

    summary = aggregate(results)
    results["summary"] = summary

    # ---- controls ------------------------------------------------------- #
    if not args.skip_controls:
        controls = run_controls(args, results, out_root, so, bench_qemu, fw_info)
        for name, rec in sorted(controls.items()):
            log("control    : %-45s -> %s"
                % (name, "detected" if rec.get("detected") else "NOT DETECTED"))

    # ---- offline gating self-checks ------------------------------------- #
    if not args.skip_selfchecks:
        selfchecks = run_offline_selfchecks(results, out_root)
        results["selfchecks"] = selfchecks
        for name, rec in sorted(selfchecks.items()):
            log("selfcheck  : %-48s -> %s"
                % (name, "detected" if rec.get("detected") else "NOT DETECTED"))

    (out_root / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True))

    # ---- report ---------------------------------------------------------- #
    for row in summary:
        if row["op"] not in PERF_OPS:
            continue
        if row["ratio"] is None:
            log("result     : %-11s %-10s %-7s %-14s NOT REPORTED (%s)"
                % (row["board"], row["curve"], row["profile"], row["op"],
                   "; ".join(row["gate_reasons"]) or "no data"))
            continue
        log("result     : %-11s %-10s %-7s %-14s %s=%-12s %s=%-12s ratio=%.3f (%+.1f%%)"
            % (row["board"], row["curve"], row["profile"], row["op"],
               revision_short(row["base_revision"]), row["original_median"],
               revision_short(row["candidate_revision"]), row["opt03_median"],
               row["ratio"], row["delta_pct"]))

    # ---- exit-status gating --------------------------------------------- #
    # A missing/invalid repeat, a gated (non-reportable) comparison, a control
    # or gating self-check that was not detected, a selftest that did not
    # reproduce its expected counts, or an incomplete matrix all fail the run
    # instead of producing a report that claims everything was verified.
    gates = evaluate_gates(results, summary)
    log("failures   : %d invalid run(s); %d incomplete cell(s); %d non-reportable "
        "row(s)" % (len(gates["invalid_runs"]), len(gates["short_cells"]),
                    len(gates["gated_rows"])))
    if gates["cell_set"]:
        log("             cell set: %d problem(s)" % len(gates["cell_set"]))
        for problem in gates["cell_set"][:3]:
            log("             - %s" % problem)
    if gates["config_identity"]:
        log("             configuration identity: %d mislabelled cell(s)"
            % len(gates["config_identity"]))
        for problem in gates["config_identity"][:3]:
            log("             - %s" % problem)
    if gates["undetected_controls"]:
        log("             controls not detected: %s"
            % ", ".join(gates["undetected_controls"]))
    if gates["bad_selftest"]:
        log("             selftest not reproduced: %s" % ", ".join(gates["bad_selftest"]))
    bad_selfchecks = [name for name, rec in results.get("selfchecks", {}).items()
                      if not rec.get("detected")]
    if bad_selfchecks:
        log("             gating self-checks not detected: %s" % ", ".join(bad_selfchecks))

    if args.write_doc:
        write_report(args.write_doc, results, summary, sys.argv)
        log("report     : %s" % args.write_doc)

    failed = gates_failed(gates) or bool(bad_selfchecks)
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
