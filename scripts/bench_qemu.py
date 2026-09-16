#!/usr/bin/env python3
"""Cross-compile several micro-ecc revisions and benchmark them under QEMU.

The script is deliberately self-contained (Python 3 standard library only) and
drives three stages:

1. export   -- extract the micro-ecc sources of each requested revision from git
               (or from the working tree) into an isolated directory below
               ``build/qemu-bench/src/<revision>/`` using a path-safe whitelist.
2. build    -- cross-compile the bare-metal benchmark firmware from
               ``bench/qemu/`` together with the exported revision sources using
               ``arm-none-eabi-gcc``; identical flags for every revision.
3. run      -- execute the resulting ELF under ``qemu-system-arm`` several times
               as independent processes, parse the firmware's stdout contract,
               and aggregate timings/ratios.

All build products, logs and reports stay below ``build/qemu-bench/`` and are
never committed.

Terminology: the numbers produced here are *QEMU simulated* tick counts derived
from the firmware's timing interface.  They are not measurements on silicon and
must not be converted into "MCU cycles at N MHz" or real frequency claims.
QEMU is not cycle-accurate.

Exit codes:
  0  every requested combination produced a valid, correct result
  1  setup error (missing toolchain, missing firmware, bad arguments)
  2  at least one run failed or a combination reported ``ok=false``

See ``docs/qemu-performance.md`` for the methodology and the recorded results.
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

REPO_ROOT = Path(__file__).resolve().parents[1]

#: Root-level sources needed to compile ``uECC.c``.  Deliberately a whitelist:
#: nothing outside this tuple is ever exported from a revision.
SOURCE_WHITELIST = (
    "uECC.c",
    "uECC.h",
    "uECC_vli.h",
    "types.h",
    "curve-specific.inc",
    "platform-specific.inc",
    "asm_arm.inc",
    "asm_arm_mult_square.inc",
    "asm_arm_mult_square_umaal.inc",
    "asm_avr.inc",
    "asm_avr_mult_square.inc",
)

#: Files that must be present in every revision.
REQUIRED_SOURCES = ("uECC.c", "uECC.h", "uECC_vli.h", "types.h",
                    "curve-specific.inc", "platform-specific.inc")

CURVES = {
    "secp160r1": 1,
    "secp192r1": 2,
    "secp224r1": 3,
    "secp256r1": 4,
    "secp256k1": 5,
}
CURVE_BY_ID = {v: k for k, v in CURVES.items()}

REVISION_ALIASES = {
    "baseline": "541b3a78026420a3e369c4c9281c396b5e531113",
    "mid": "7429e16",
    "current": "4d2f412db6aecf1dd23adfa45458e5f0b4432a56",
    "worktree": "WORKTREE",
}

BOARDS = {
    "microbit": {
        "machine": "microbit",
        "cpu": "cortex-m0",
        "core": "M0",
        # Frozen firmware contract: the guest reads these from its linker script,
        # so the runner can independently check that the reported timer identity
        # belongs to the board actually being emulated.
        "board_string": "microbit",
        "timer_units": "ticks",
        "timer_hz": 16000000,
    },
    "mps2-an386": {
        "machine": "mps2-an386",
        "cpu": "cortex-m4",
        "core": "M4",
        "board_string": "mps2-an386",
        "timer_units": "ticks",
        "timer_hz": 25000000,
    },
}

#: Canonical benchmark operations that take part in performance ratios.
OPS = ("compute_public", "shared_secret", "sign", "verify", "make_key")

#: Operations the firmware also emits, which are correctness checks only and
#: must never appear in a performance table or ratio (frozen QB-02 contract).
NON_PERF_OPS = ("compute_public_d1", "verify_negative")

OP_ALIASES = {
    "compute_public": "compute_public",
    "compute_public_key": "compute_public",
    "public": "compute_public",
    "shared": "shared_secret",
    "shared_secret": "shared_secret",
    "ecdh": "shared_secret",
    "sign": "sign",
    "ecdsa_sign": "sign",
    "verify": "verify",
    "ecdsa_verify": "verify",
    "make_key": "make_key",
    "keygen": "make_key",
    "makekey": "make_key",
    "compute_public_d1": "compute_public_d1",
    "public_d1": "compute_public_d1",
    "verify_negative": "verify_negative",
    "verify_neg": "verify_negative",
}

#: QEMU process exit statuses the frozen firmware contract assigns a meaning to.
FIRMWARE_EXIT = {
    0: "all measured operations correct",
    2: "at least one operation correctness failure",
    3: "stack canary/paint overflow",
    4: "hard fault",
}

CC = "arm-none-eabi-gcc"
SIZE = "arm-none-eabi-size"
QEMU = "qemu-system-arm"

#: Flags applied identically to every revision.  ``-ffreestanding``/``-nostdlib``
#: are intentionally *not* forced here: freestanding/printing policy belongs to
#: the benchmark firmware, which may add them via its build descriptor.
BASE_CFLAGS = (
    "-std=c99",
    "-mthumb",
    "-fomit-frame-pointer",
    "-ffunction-sections",
    "-fdata-sections",
    "-fstack-usage",
    "-g3",
    "-Wall",
    "-Wextra",
)

DEFAULT_LDFLAGS = ("-nostartfiles", "-Wl,--gc-sections")

#: Toolchain runtime appended to every link line.  Cortex-M0 has no hardware
#: divide, so compiler-emitted helpers such as ``__aeabi_uidivmod`` live in
#: libgcc; bare-metal builds with ``-nostdlib`` must name it explicitly.
RUNTIME_LIBS = ("-lgcc",)

DEFAULT_OUT = REPO_ROOT / "build" / "qemu-bench"
DEFAULT_FIRMWARE = REPO_ROOT / "bench" / "qemu"


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def log(msg: str) -> None:
    print(msg, flush=True)


def run(argv, *, cwd=None, binary=False, check=True, timeout=None, env=None):
    """Run a command, returning (returncode, stdout, stderr)."""
    proc = subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        timeout=timeout,
        env=env,
    )
    out = proc.stdout if binary else proc.stdout.decode("utf-8", "replace")
    err = proc.stderr if binary else proc.stderr.decode("utf-8", "replace")
    if check and proc.returncode != 0:
        raise RuntimeError(
            "command failed (%d): %s\n%s" % (proc.returncode, " ".join(argv), err.strip())
        )
    return proc.returncode, out, err


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(value: str) -> str:
    """Reject anything that could escape the export directory."""
    if not value or value in (".", ".."):
        raise ValueError("unsafe path component: %r" % value)
    if os.path.isabs(value) or "/" in value or "\\" in value:
        raise ValueError("unsafe path component: %r" % value)
    if value not in SOURCE_WHITELIST:
        raise ValueError("path outside the export whitelist: %r" % value)
    return value


def safe_token(value: str) -> str:
    """Validate a revision token before it is used as a directory name.

    Tokens may be any git rev, so restrict them to characters that are safe both
    as a single path component and as a filename on every supported host.
    """
    if not value or len(value) > 128:
        raise SystemExit("setup error: unusable revision token %r" % value)
    if not re.fullmatch(r"[A-Za-z0-9._~^@-]+", value):
        raise SystemExit("setup error: revision token %r contains unsupported characters"
                         % value)
    if value in (".", "..") or ".." in value or os.path.isabs(value) \
            or value.startswith("-"):
        raise SystemExit("setup error: revision token %r must be a plain name" % value)
    return value


def tool_version(argv) -> str:
    try:
        _, out, err = run(argv, check=False)
        line = (out or err).strip().splitlines()
        return line[0].strip() if line else "(no output)"
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover
        return "unavailable: %s" % exc


def require_tools() -> dict:
    missing = [t for t in (CC, SIZE, QEMU) if shutil.which(t) is None]
    if missing:
        raise SystemExit("setup error: missing required tools on PATH: %s" % ", ".join(missing))
    return {
        "cc": {"path": shutil.which(CC), "version": tool_version([CC, "--version"])},
        "size": {"path": shutil.which(SIZE), "version": tool_version([SIZE, "--version"])},
        "qemu": {"path": shutil.which(QEMU), "version": tool_version([QEMU, "--version"])},
    }


# --------------------------------------------------------------------------- #
# Stage 1: revision export
# --------------------------------------------------------------------------- #

def git_show(rev: str, name: str):
    """Return the blob bytes of ``name`` at ``rev``, or None when absent."""
    safe_name(name)
    code, out, err = run(
        ["git", "show", "%s:%s" % (rev, name)], cwd=REPO_ROOT, binary=True, check=False
    )
    if code != 0:
        text = err.decode("utf-8", "replace")
        if "does not exist" in text or "exists on disk, but not in" in text or "invalid object name" in text:
            return None
        raise RuntimeError("git show %s:%s failed: %s" % (rev, name, text.strip()))
    return out


def resolve_revision(token: str):
    """Map a CLI token to ('commit'|'worktree', git-rev-or-None)."""
    token = safe_token(token)
    if token in REVISION_ALIASES:
        rev = REVISION_ALIASES[token]
        return ("worktree", None) if rev == "WORKTREE" else ("commit", rev)
    # Allow raw SHAs / refnames, but verify they resolve.
    code, out, err = run(["git", "rev-parse", "--verify", "%s^{commit}" % token],
                         cwd=REPO_ROOT, check=False)
    if code != 0:
        raise SystemExit("setup error: unknown revision %r (%s)" % (token, err.strip()))
    return ("commit", out.strip())


def _status_path(line: str) -> str:
    """Extract the path from one ``git status --porcelain`` line."""
    if len(line) < 4:
        return ""
    rest = line[3:]
    if " -> " in rest:  # rename entries are reported as 'old -> new'
        rest = rest.split(" -> ", 1)[1]
    return rest.strip().strip('"')


def export_revision(token: str, out_dir: Path) -> dict:
    """Materialise one revision's whitelisted sources into ``out_dir``.

    The directory is rebuilt from scratch so a source that existed for an earlier
    revision (or an earlier run of this script) can never linger and be compiled
    into a later revision.
    """
    token = safe_token(token)
    kind, rev = resolve_revision(token)
    out_dir.mkdir(parents=True, exist_ok=True)
    removed = []
    for existing in sorted(out_dir.iterdir()):
        if existing.is_file():
            removed.append(existing.name)
            existing.unlink()
        elif existing.is_dir():
            removed.append(existing.name + "/")
            shutil.rmtree(existing)
    meta = {"token": token, "kind": kind, "files": {}, "purged": removed}

    if kind == "worktree":
        head = run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT)[1].strip()
        porcelain = run(["git", "status", "--porcelain=v1", "--", *SOURCE_WHITELIST],
                        cwd=REPO_ROOT)[1]
        lines = [ln for ln in porcelain.splitlines() if ln.strip()]
        meta.update({
            "git_head": head,
            "dirty": bool(lines),
            "dirty_sources": lines,
            "head_matches_current_alias": head == REVISION_ALIASES["current"],
            "origin": "working tree",
        })
        for name in SOURCE_WHITELIST:
            safe_name(name)
            src = REPO_ROOT / name
            if not src.is_file():
                if name in REQUIRED_SOURCES:
                    raise SystemExit("setup error: %s missing from the working tree" % name)
                meta["files"][name] = {"present": False}
                continue
            data = src.read_bytes()
            (out_dir / name).write_bytes(data)
            meta["files"][name] = {
                "present": True,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            if any(_status_path(ln) == name for ln in lines):
                meta["files"][name]["modified"] = True
    else:
        head = run(["git", "rev-parse", "%s^{commit}" % rev], cwd=REPO_ROOT)[1].strip()
        meta.update({"git_head": head, "dirty": False, "origin": "git object"})
        for name in SOURCE_WHITELIST:
            data = git_show(rev, name)
            if data is None:
                if name in REQUIRED_SOURCES:
                    raise SystemExit("setup error: %s not present in %s" % (name, rev))
                meta["files"][name] = {"present": False}
                continue
            (out_dir / name).write_bytes(data)
            meta["files"][name] = {
                "present": True,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }

    meta["exported_to"] = str(out_dir)
    return meta


# --------------------------------------------------------------------------- #
# Stage 2: firmware discovery + cross-compilation
# --------------------------------------------------------------------------- #

#: Preprocessor definitions owned by the runner.  Any same-named entry in a
#: firmware manifest is ignored so one firmware build cannot pin a curve or
#: iteration count for the whole matrix.
RUNNER_OWNED_DEFINES = ("BENCH_CURVE_ID", "BENCH_ITERATIONS")

#: Compiler options owned by the runner for the same reason: an optimization
#: level, CPU or instruction-set override coming from a firmware manifest would
#: make revisions incomparable (and would not even be reported).
RUNNER_OWNED_CFLAGS = (
    (re.compile(r"^-O"), "-O*"),
    (re.compile(r"^-mcpu="), "-mcpu=*"),
    (re.compile(r"^-march="), "-march=*"),
    (re.compile(r"^-mtune="), "-mtune=*"),
    (re.compile(r"^-mthumb$"), "-mthumb"),
    (re.compile(r"^-marm$"), "-marm"),
    (re.compile(r"^-mfloat-abi="), "-mfloat-abi=*"),
    (re.compile(r"^-std="), "-std=*"),
)


def resolve_firmware_path(fw_dir: Path, value) -> Path:
    """Resolve a manifest-declared path.

    The frozen manifest declares ``sources`` and ``linker_scripts`` relative to the
    directory containing ``build.json``; a repository-root-relative spelling is
    still accepted when the first form does not exist, because that was the
    manifest's earlier shape.  The resolved absolute path is recorded in the
    report, so either spelling is auditable.
    """
    candidate = Path(str(value))
    if candidate.is_absolute():
        return candidate
    first = fw_dir / candidate
    if first.is_file():
        return first
    second = REPO_ROOT / candidate
    if second.is_file():
        return second
    return first


#: Preprocessor macros whose effective values define the measured configuration.
#: The curve-selection macros matter beyond the measured curve: enabling more
#: curves changes uECC_MAX_WORDS and therefore code size and stack use.
PROVENANCE_MACROS = (
    "uECC_OPTIMIZATION_LEVEL", "uECC_WORD_SIZE", "uECC_VLI_NATIVE_LITTLE_ENDIAN",
    "uECC_MAX_WORDS", "uECC_MAX_WORDS_IN_CURVE", "uECC_PLATFORM",
    "uECC_SUPPORTS_secp160r1",
    "uECC_SUPPORTS_secp192r1", "uECC_SUPPORTS_secp224r1",
    "uECC_SUPPORTS_secp256r1", "uECC_SUPPORTS_secp256k1",
    "uECC_SQUARE_FUNC", "uECC_ENABLE_VLI_API", "uECC_VERIFY_SIDE_CHANNEL",
    "__ARM_ARCH", "__thumb__",
)


@dataclass
class FirmwareSpec:
    dir: Path
    sources: list
    cflags: list = field(default_factory=list)
    ldflags: list = field(default_factory=list)
    linker_scripts: dict = field(default_factory=dict)
    defines: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def ld_for(self, board: str):
        if board not in self.linker_scripts:
            return None
        return resolve_firmware_path(self.dir, self.linker_scripts[board])


def load_firmware(fw_dir: Path, board: str, *, override_ld=None, override_sources=None) -> FirmwareSpec:
    """Discover the bare-metal firmware sources, linker script and extra flags.

    Preferred hand-off from the firmware owner is ``bench/qemu/build.json``::

        {"sources": ["startup.S", "bench.c"],
         "cflags": ["-ffreestanding", "-nostdlib"],
         "ldflags": ["-nostdlib", "-Wl,--gc-sections"],
         "linker_scripts": {"microbit": "microbit.ld", "mps2-an386": "mps2-an386.ld"},
         "defines": []}

    Without it, sources are globbed and a board-matching ``*.ld`` is chosen.
    """
    if not fw_dir.is_dir():
        raise SystemExit(
            "setup error: firmware directory %s does not exist (owned by the "
            "benchmark-firmware agent)" % fw_dir
        )

    spec = FirmwareSpec(dir=fw_dir, sources=[])
    descriptor = fw_dir / "build.json"
    if descriptor.is_file():
        data = json.loads(descriptor.read_text())
        spec.cflags = list(data.get("cflags", []))
        spec.ldflags = list(data.get("ldflags", []))
        spec.linker_scripts = dict(data.get("linker_scripts", {}))
        spec.defines = list(data.get("defines", []))
        spec.notes.append("build descriptor: %s" % descriptor.name)
        kept, dropped = [], []
        for define in spec.defines:
            text = str(define)
            name = text.lstrip("-")
            if name.startswith("D"):
                name = name[1:]
            name = name.split("=", 1)[0]
            if name in RUNNER_OWNED_DEFINES:
                dropped.append(text)
            else:
                # Manifests list bare names; the compiler needs -D so a define can
                # never be mistaken for an input file.
                kept.append(text if text.startswith("-") else "-D" + text)
        if dropped:
            spec.defines = kept
            spec.notes.append(
                "manifest defines ignored because the runner owns them: %s"
                % ", ".join(dropped))
        kept_cflags, dropped_cflags = [], []
        for flag in spec.cflags:
            owner = next((pattern for pattern, _ in RUNNER_OWNED_CFLAGS
                          if pattern.match(str(flag))), None)
            (dropped_cflags if owner else kept_cflags).append(str(flag))
        if dropped_cflags:
            spec.cflags = kept_cflags
            spec.notes.append(
                "manifest cflags ignored because the runner owns them: %s"
                % ", ".join(dropped_cflags))

    if override_sources:
        spec.sources = [fw_dir / s for s in override_sources]
    elif descriptor.is_file() and descriptor_read_sources(descriptor):
        spec.sources = [fw_dir / s for s in descriptor_read_sources(descriptor)]
    else:
        for pattern in ("*.c", "*.S", "*.s", "**/*.c", "**/*.S", "**/*.s"):
            for path in sorted(fw_dir.glob(pattern)):
                if path in spec.sources or not path.is_file():
                    continue
                name = path.name.lower()
                if "generator" in name or name.endswith(".py"):
                    continue
                spec.sources.append(path)
        spec.sources = sorted(set(spec.sources))
    if not spec.sources:
        raise SystemExit("setup error: no firmware C/assembly sources found in %s" % fw_dir)

    if override_ld:
        spec.linker_scripts[board] = override_ld
    if board not in spec.linker_scripts:
        candidates = sorted(fw_dir.glob("**/*.ld"))
        matches = [p for p in candidates if board in p.name or any(
            tok in p.name for tok in BOARDS[board]["core"].lower())]
        if matches:
            spec.linker_scripts[board] = str(matches[0].relative_to(fw_dir))
        elif len(candidates) == 1:
            spec.linker_scripts[board] = str(candidates[0].relative_to(fw_dir))

    if not spec.ldflags:
        spec.ldflags = list(DEFAULT_LDFLAGS)
    return spec


def descriptor_read_sources(descriptor: Path):
    try:
        data = json.loads(descriptor.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    srcs = data.get("sources")
    return list(srcs) if srcs else None


def firmware_fingerprint(spec: FirmwareSpec) -> dict:
    """Hash every firmware input so a report can name the exact firmware used."""
    files = {}
    resolved = {b: str(resolve_firmware_path(spec.dir, v))
                for b, v in spec.linker_scripts.items()}
    for path in sorted(set(list(spec.sources) + [spec.dir / "build.json"] +
                           [Path(p) for p in resolved.values()])):
        if not path.is_file():
            continue
        try:
            rel = str(path.relative_to(REPO_ROOT))
        except ValueError:
            rel = str(path)
        files[rel] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
    return {
        "dir": str(spec.dir),
        "sources": [str(p) for p in spec.sources],
        "linker_scripts": spec.linker_scripts,
        "linker_scripts_resolved": resolved,
        "cflags": spec.cflags,
        "ldflags": spec.ldflags,
        "defines": spec.defines,
        "files": files,
    }


def parse_size_a(text: str) -> dict:
    sections = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("."):
            try:
                sections[parts[0]] = int(parts[1], 0)
            except ValueError:
                continue
    return sections


def parse_berkeley_size(text: str) -> dict:
    """Parse ``size``/``size -A`` output; tolerate binutils column changes."""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].isdigit() and parts[1].isdigit() \
                and parts[2].isdigit():
            return {"text": int(parts[0]), "data": int(parts[1]), "bss": int(parts[2])}
    return {}


def parse_su(path: Path) -> dict:
    """Parse a GCC ``-fstack-usage`` file; per-function single-frame usage."""
    entries = []
    if not path.is_file():
        return {"entries": [], "max_frame": None, "has_dynamic": False}
    for line in path.read_text(errors="replace").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        loc = parts[0]
        try:
            frame = int(parts[1])
        except ValueError:
            continue
        qualifier = parts[2].strip() if len(parts) > 2 else "static"
        func = loc.rsplit(":", 3)[-1] if ":" in loc else loc
        entries.append({"function": func, "location": loc, "frame_bytes": frame,
                        "qualifier": qualifier})
    frames = [e["frame_bytes"] for e in entries]
    return {
        "entries": entries,
        "max_frame": max(frames) if frames else None,
        "max_frame_function": max(entries, key=lambda e: e["frame_bytes"])["function"] if entries else None,
        "has_dynamic": any(e["qualifier"] != "static" for e in entries),
    }


@dataclass
class BuildArtifact:
    revision: str
    board: str
    curve: str
    opt: str
    elf: Path
    map_file: Path
    stdio_log: Path
    uecc_obj: Path
    uecc_su: Path
    argv: list
    sizes: dict


def capture_effective_macros(*, compile_argv, src_dir, uecc_c, timeout) -> dict:
    """Record the effective preprocessor macros used to compile ``uECC.c``.

    ``BENCH_CURVE_ID`` only selects which fixture is measured; it does not change
    which curves the library is compiled for.  The effective ``uECC_SUPPORTS_*``
    and size macros are captured from the compiler itself so the report can state
    the real configuration instead of inferring it from the CLI.
    """
    preprocess = [compile_argv[0], "-dM", "-E", "-x", "c", "-I%s" % src_dir]
    seen = set()
    for token in compile_argv[1:]:
        if token == "-c" or token == "-o" or token in seen:
            break
        if token.startswith("-D") or token.startswith("-I") \
                or token.startswith("-mcpu=") or token.startswith("-march=") \
                or token.startswith("-mthumb") or token.startswith("-mfloat"):
            preprocess.append(token)
            seen.add(token)
    preprocess.append(str(uecc_c))
    code, out, err = run(preprocess, cwd=REPO_ROOT, check=False, timeout=timeout)
    macros, unexpected = {}, []
    if code != 0:
        return {"error": (err or "preprocess failed").strip()[:500]}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] == "#define" and parts[1] in PROVENANCE_MACROS:
            macros[parts[1]] = parts[2].strip() if len(parts) > 2 else "1"
    for name in PROVENANCE_MACROS:
        if name.startswith("uECC_") and name not in macros:
            unexpected.append(name)
    enabled = [m[len("uECC_SUPPORTS_"):] for m in macros
               if m.startswith("uECC_SUPPORTS_") and macros[m] not in ("0",)]
    return {
        "macros": macros,
        "undefined_macros": unexpected,
        "curves_compiled_in": sorted(enabled),
        "curve_selection_mode": (
            "all_supported_curves_compiled" if len(enabled) == 5
            else "only_selected_curves_compiled"),
        "report": ("Only the curve selected by BENCH_CURVE_ID is measured; other "
                   "enabled curves still contribute code size and word-width limits."),
    }


def build_commands(*, board, curve, opt, src_dir, out_dir, firmware: FirmwareSpec,
                   iterations, extra_cflags, extra_ldflags, variant_defines=()):
    """Construct the exact compile/link command lines without executing them.

    ``variant_defines`` carries the runner-owned configuration for this cell
    (library optimization level, curve selection).  They are placed after the
    manifest flags so a manifest cannot change the measured configuration, and
    before any user ``--extra-cflag`` so an operator can still override.
    """
    cpu = BOARDS[board]["cpu"]
    opt_flag = "-" + opt
    curve_id = CURVES[curve]

    common = [CC, "-mcpu=%s" % cpu, opt_flag, *BASE_CFLAGS,
              "-DBENCH_CURVE_ID=%d" % curve_id,
              "-DBENCH_ITERATIONS=%d" % iterations,
              "-I%s" % src_dir, "-I%s" % firmware.dir,
              *firmware.defines, *firmware.cflags,
              *variant_defines, *extra_cflags]

    ld_script = firmware.ld_for(board)
    elf = out_dir / "bench.elf"
    map_file = out_dir / "bench.map"
    link = ["-Wl,-Map=%s" % map_file]
    if ld_script is not None:
        link.insert(0, "-Wl,-T,%s" % ld_script)
    link += list(firmware.ldflags) + list(extra_ldflags)

    argv = common + [str(p) for p in firmware.sources] + [str(src_dir / "uECC.c")] + link + \
        list(RUNTIME_LIBS) + ["-o", str(elf)]

    uecc_obj = out_dir / "uECC.o"
    uecc_su = out_dir / "uECC.su"
    obj_argv = [CC, "-mcpu=%s" % cpu, opt_flag, *BASE_CFLAGS,
                "-DBENCH_CURVE_ID=%d" % curve_id,
                "-DBENCH_ITERATIONS=%d" % iterations,
                "-I%s" % src_dir, *firmware.defines, *firmware.cflags,
                *variant_defines, *extra_cflags,
                "-c", str(src_dir / "uECC.c"), "-o", str(uecc_obj)]
    return argv, obj_argv, elf, map_file, uecc_obj, uecc_su, ld_script


def build_one(*, revision, board, curve, opt, src_dir, out_dir, firmware: FirmwareSpec,
              iterations, extra_cflags, extra_ldflags, timeout,
              variant_defines=()) -> BuildArtifact:
    out_dir.mkdir(parents=True, exist_ok=True)
    argv, obj_argv, elf, map_file, uecc_obj, uecc_su, ld_script = build_commands(
        board=board, curve=curve, opt=opt, src_dir=src_dir, out_dir=out_dir,
        firmware=firmware, iterations=iterations, extra_cflags=extra_cflags,
        extra_ldflags=extra_ldflags, variant_defines=variant_defines)

    run(argv, cwd=REPO_ROOT, timeout=timeout)
    run(obj_argv, cwd=REPO_ROOT, timeout=timeout)

    _, size_out, _ = run([SIZE, str(elf)], cwd=REPO_ROOT)
    _, size_a_out, _ = run([SIZE, "-A", str(elf)], cwd=REPO_ROOT)
    _, obj_size_out, _ = run([SIZE, str(uecc_obj)], cwd=REPO_ROOT)
    provenance = capture_effective_macros(compile_argv=obj_argv, src_dir=src_dir,
                                          uecc_c=src_dir / "uECC.c", timeout=timeout)

    elf_berkeley = parse_berkeley_size(size_out)
    sizes = {
        "elf": elf_berkeley,
        "elf_flash_bytes": (elf_berkeley.get("text", 0) + elf_berkeley.get("data", 0))
        if elf_berkeley else None,
        "elf_ram_bytes": (elf_berkeley.get("data", 0) + elf_berkeley.get("bss", 0))
        if elf_berkeley else None,
        "elf_sections": parse_size_a(size_a_out),
        "uecc_o": parse_berkeley_size(obj_size_out),
        "uecc_su": parse_su(uecc_su),
        "uecc_obj_argv": obj_argv,
        "config": provenance,
        "linker_script": str(ld_script) if ld_script else None,
    }

    return BuildArtifact(
        revision=revision, board=board, curve=curve, opt=opt, elf=elf, map_file=map_file,
        stdio_log=out_dir / "qemu.stdout", uecc_obj=uecc_obj, uecc_su=uecc_su,
        argv=argv, sizes=sizes,
    )


# --------------------------------------------------------------------------- #
# Stage 3: QEMU execution + stdout contract parsing
# --------------------------------------------------------------------------- #

def qemu_argv(artifact: BuildArtifact, *, icount=True, semihost=True, plugin=None,
              extra_args=()) -> list:
    board = artifact.board
    argv = [QEMU, "-M", BOARDS[board]["machine"], "-cpu", BOARDS[board]["cpu"],
            "-kernel", str(artifact.elf), "-nographic", "-monitor", "none", "-no-reboot"]
    if semihost:
        argv += ["-semihosting-config", "enable=on,target=native"]
    if icount:
        argv += ["-icount", "shift=0,align=off,sleep=off"]
    if plugin:
        argv += ["-plugin", plugin]
    argv += list(extra_args)
    return argv


def _from_json(line: str):
    if not line.startswith("{"):
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


_KV_RE = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s]+)")


def _kv_pairs(line: str):
    """Extract ``KEY=VALUE`` pairs from one record line.

    Preferred form is whitespace-separated pairs, so that a value may itself be a
    comma-separated list (``op=sign ok=1 samples=7,8``).  A line that uses commas
    instead of spaces as the pair separator (``op=sign,ok=1,samples=7,8``) is also
    accepted: a segment without ``=`` extends the previous value, which keeps
    trailing list elements attached to their key.
    """
    stripped = line.strip()
    if not re.search(r"\s", stripped) and re.search(r",[A-Za-z_][A-Za-z0-9_]*\s*=", stripped):
        pairs = []
        for segment in stripped.split(","):
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*=", segment):
                key, _, value = segment.partition("=")
                pairs.append((key.strip(), value.strip()))
            elif pairs:
                key, prev = pairs[-1]
                pairs[-1] = (key, prev + "," + segment.strip())
        return pairs
    return _KV_RE.findall(line)


def _from_keyvals(line: str):
    tokens = _kv_pairs(line)
    if not tokens:
        return None
    out = {}
    for key, val in tokens:
        key = key.lower()
        if val[:1] in ("'", '"') and val[-1:] == val[:1]:
            out[key] = val[1:-1]
            continue
        low = val.lower()
        if low in ("true", "false"):
            out[key] = low == "true"
            continue
        try:
            out[key] = int(val, 0)
            continue
        except ValueError:
            pass
        try:
            out[key] = float(val)
            continue
        except ValueError:
            pass
        if "," in val or ";" in val or "|" in val:
            parts = re.split(r"[,;|]", val)
            out[key] = [_coerce(p) for p in parts if p != ""]
        else:
            out[key] = val
    return out


def _coerce(text: str):
    low = text.lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(text, 0)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def parse_records(stdout: str):
    """Tolerant parser for the firmware contract: JSONL or KEY=VALUE lines.

    A bare ``BENCH_DONE`` line (frozen QB-02 termination marker) is recognised as
    the end-of-run marker.
    """
    records = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "BENCH_DONE":
            records.append({"kind": "done", "marker": "BENCH_DONE"})
            continue
        obj = _from_json(line) or _from_keyvals(line)
        if obj:
            records.append(obj)
    return records


def _first(obj, names, default=None):
    for name in names:
        if name in obj and obj[name] not in (None, ""):
            return obj[name]
    return default


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "ok", "pass", "passed"):
            return True
        if low in ("0", "false", "no", "fail", "failed"):
            return False
    return None


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [_coerce(str(v)) for v in value]
    if isinstance(value, str):
        return [_coerce(p) for p in re.split(r"[,;|\s]+", value.strip()) if p]
    return [value]


def _infer_kind(obj) -> str:
    """Infer the record kind when the record omits an explicit kind field."""
    keys = set(obj)
    if keys & {"fixture_ok", "vectors_ok", "selftest", "vector_check"}:
        return "fixture"
    if "done" in keys or "end" in keys:
        return "done"
    if keys & {"op", "operation"}:
        return "op"
    if keys & {"unit", "board", "curve_id", "curve", "machine"}:
        return "meta"
    return ""


def _valid_sample(value) -> bool:
    """A tick sample must be a positive, finite, integral number.

    Rejecting ``True``/``None``/NaN/inf/0/negatives and non-integral floats matters
    because a tick counter is an integer domain: a fractional sample means the
    record was not produced by a monotonic counter read, and any such value must
    never turn into a plausible-looking ratio.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if not math.isfinite(value) or value <= 0:
        return False
    return float(value).is_integer()


def normalize_records(records):
    """Reduce raw firmware records to (meta, ops, fixture, done, errors)."""
    meta, ops, errors = {}, [], []
    fixture_ok, done, done_status, exit_status = None, False, None, None
    done_timer_wrap_ok, done_samples_usable = None, None
    done_tick_zero_seen, done_reload_default = None, None
    duplicates = []
    for obj in records:
        kind = str(_first(obj, ("kind", "record", "type", "event"), "")).lower()
        if not kind:
            kind = _infer_kind(obj)
        op_raw = _first(obj, ("op", "operation", "name"))
        if op_raw is not None and str(op_raw).lower() in OP_ALIASES:
            op = OP_ALIASES[str(op_raw).lower()]
        else:
            op = None

        if kind in ("meta", "info", "config", "header"):
            for key, val in obj.items():
                meta.setdefault(key, val)
            continue
        if kind in ("done", "end", "finish", "finished"):
            done = True
            status = _first(obj, ("status", "result"))
            if status is not None:
                done_status = str(status)
            code = _first(obj, ("exit_status", "exit_code"))
            if isinstance(code, int):
                exit_status = code
            # The bare BENCH_DONE marker repeats the kind without the verdict
            # fields; it must not erase a verdict already read from the done
            # record that precedes it.
            wrap_ok = _as_bool(_first(obj, ("timer_wrap_ok",)))
            if wrap_ok is not None:
                done_timer_wrap_ok = wrap_ok
            usable = _as_bool(_first(obj, ("samples_usable",)))
            if usable is not None:
                done_samples_usable = usable
            zero_seen = _as_bool(_first(obj, ("tick_zero_seen",)))
            if zero_seen is not None:
                done_tick_zero_seen = zero_seen
            reload_default = _as_bool(_first(obj, ("timer_reload_is_default",)))
            if reload_default is not None:
                done_reload_default = reload_default
            continue
        if kind in ("fixture", "vectors", "vector_check", "selftest"):
            val = _as_bool(_first(obj, ("ok", "fixture_ok", "vectors_ok", "match", "passed",
                                        "selftest", "vector_check")))
            if val is not None:
                fixture_ok = val if fixture_ok in (None, True) else False
            continue
        if kind in ("error", "fatal"):
            errors.append(obj)
            continue

        if op is None:
            continue
        if op in {existing["op"] for existing in ops}:
            # Two records for one operation would double-count its samples into
            # the median; a real firmware never emits this.
            duplicates.append(op)

        samples_key_present = any(k in obj for k in
                                  ("samples", "ticks", "tick_deltas", "deltas", "times"))
        raw_samples = _as_list(_first(obj, ("samples", "ticks", "tick_deltas", "deltas", "times")))
        samples, bad_samples = [], []
        for value in raw_samples:
            if _valid_sample(value):
                samples.append(value)
            else:
                bad_samples.append(value)
        ok = _as_bool(_first(obj, ("ok", "valid", "correct", "match", "passed", "success")))
        stack_peak = _first(obj, ("stack_peak", "stack_highwater", "stack"))
        paint_exhausted = _as_bool(_first(obj, ("stack_paint_exhausted", "paint_exhausted")))
        canary_ok = _as_bool(_first(obj, ("stack_canary_ok", "canary_ok")))
        tick_zero = _as_bool(_first(obj, ("tick_delta_zero", "zero_delta")))
        # Frozen fw_ver 1 wrap reporting: a per-iteration array plus its OR.
        timer_wrapped = [_as_bool(v) for v in _as_list(_first(obj, ("timer_wrapped",)))]
        tick_wrap_detected = _as_bool(_first(obj, ("tick_wrap_detected",)))
        wrap_array_any = any(v is True for v in timer_wrapped) if timer_wrapped else None
        # The array is per iteration and the boolean is its OR; a record where they
        # disagree cannot be trusted to describe the timed windows at all.
        wrap_report_inconsistent = (wrap_array_any is not None
                                    and tick_wrap_detected is not None
                                    and wrap_array_any != tick_wrap_detected)
        if tick_wrap_detected is None and wrap_array_any is not None:
            tick_wrap_detected = wrap_array_any
        timer_wrap_ok = _as_bool(_first(obj, ("timer_wrap_ok",)))
        if timer_wrap_ok is None and tick_wrap_detected is not None:
            timer_wrap_ok = not tick_wrap_detected
        perf_eligible = _as_bool(_first(obj, ("perf_eligible", "perf")))
        if perf_eligible is None:
            perf_eligible = op not in NON_PERF_OPS
        edge = _as_bool(_first(obj, ("edge", "is_edge")))
        # Firmware-declared validity of its own stack measurement (frozen QB-02
        # contract).  A rejected measurement must never be reported as a peak.
        stack_peak_valid = _as_bool(_first(obj, ("stack_peak_valid",)))
        stack_paint_verified = _as_bool(_first(obj, ("stack_paint_verified",)))
        stack_range_ok = _as_bool(_first(obj, ("stack_range_ok",)))
        stack_guard_ok = _as_bool(_first(obj, ("stack_guard_ok",)))
        stack_align_ok = _as_bool(_first(obj, ("stack_align_ok",)))
        tick_implausible = _as_bool(_first(obj, ("tick_implausible",)))
        baseline_ret = _as_bool(_first(obj, ("baseline_ret",)))
        tampered_ret = _as_bool(_first(obj, ("tampered_ret",)))
        tamper_changed = _first(obj, ("tamper_changed_bytes",))        # Untimed correctness-only records carry stack_peak=-1 and may omit the
        # certification fields entirely; that means "no stack measurement was
        # attempted", which is not a failure and must not be published as a peak.
        stack_measured = bool(perf_eligible) or op in OPS or bool(samples)
        if not stack_measured:
            stack_peak = None
        errors_raw = _first(obj, ("errors", "error", "detail"))
        if isinstance(errors_raw, str):
            op_errors = [p for p in re.split(r"\s*;\s*", errors_raw) if p] if errors_raw else []
        elif isinstance(errors_raw, list):
            op_errors = [str(p) for p in errors_raw]
        else:
            op_errors = []

        # A failing op is never eligible for a ratio, even if the firmware left
        # its own flag set.
        if ok is not True or paint_exhausted or canary_ok is False or tick_implausible \
                or tick_wrap_detected is True or timer_wrap_ok is False \
                or wrap_report_inconsistent \
                or stack_paint_verified is False or stack_range_ok is False \
                or stack_guard_ok is False or stack_align_ok is False:
            perf_eligible = False
        if bad_samples:
            perf_eligible = False

        declared = _first(obj, ("iterations", "iters", "n"))
        if not isinstance(declared, int) or isinstance(declared, bool):
            declared = None

        entries = []
        for i, sample in enumerate(samples):
            entries.append({
                "iteration": i,
                "ticks": sample,
                "ok": ok,
                "stack_peak": stack_peak,
            })
        if not entries and not samples_key_present:
            # Records that omit a samples field entirely (untimed correctness-only
            # checks) must not fabricate a timing entry.
            single = _first(obj, ("ticks", "tick_delta", "elapsed", "time"))
            if _valid_sample(single):
                entries.append({
                    "iteration": 0,
                    "ticks": single,
                    "ok": ok,
                    "stack_peak": stack_peak,
                })
        ops.append({
            "op": op,
            "ok": ok,
            "iterations": declared,
            "ret": _first(obj, ("ret", "rets", "return_codes")),
            "samples": samples,
            "rejected_samples": bad_samples,
            "samples_key_present": samples_key_present,
            "checks": _as_list(_first(obj, ("checks", "checks_ok"))),
            "stack_peak": stack_peak,
            "stack_measured": stack_measured,
            "stack_peak_units": _first(obj, ("stack_peak_units",)),
            "stack_peak_valid": stack_peak_valid,
            "stack_paint_verified": stack_paint_verified,
            "stack_range_ok": stack_range_ok,
            "stack_guard_ok": stack_guard_ok,
            "tick_implausible": tick_implausible,
            "timer_wrapped": timer_wrapped,
            "wrap_report_inconsistent": wrap_report_inconsistent,
            "tick_wrap_detected": tick_wrap_detected,
            "timer_wrap_ok": timer_wrap_ok,
            "stack_align_ok": stack_align_ok,
            "baseline_ret": baseline_ret,
            "tampered_ret": tampered_ret,
            "tamper_changed_bytes": tamper_changed,
            "stack_peak_by_iter": _first(obj, ("stack_peak_by_iter",)),
            "stack_paint_exhausted": paint_exhausted,
            "stack_canary_ok": canary_ok,
            "tick_delta_zero": tick_zero,
            "perf_eligible": perf_eligible,
            "edge": edge,
            "errors": op_errors,
            "entries": entries,
            "raw": obj,
        })
    return {"meta": meta, "ops": ops, "fixture_ok": fixture_ok, "done": done,
            "done_status": done_status, "reported_exit_status": exit_status,
            "done_timer_wrap_ok": done_timer_wrap_ok,
            "done_samples_usable": done_samples_usable,
            "done_tick_zero_seen": done_tick_zero_seen,
            "done_reload_is_default": done_reload_default,
            "errors": errors, "duplicate_ops": duplicates}


_PLUGIN_RE = re.compile(r"\bPLUGIN\b(.*)$")
_PLUGIN_KV_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=([^\s]+)")


def _recognised_op_count(records) -> int:
    count = 0
    for obj in records:
        name = str(_first(obj, ("op", "operation", "name"), "")).lower()
        if name in OP_ALIASES:
            count += 1
    return count


def parse_plugin_lines(text: str) -> dict:
    """Extract the optional TCG-plugin summary (e.g. an instruction count).

    A plugin such as an instruction counter prints one ``PLUGIN k=v ...`` line on
    QEMU's stderr.  These are exact retired-instruction counts; they are reported
    next to the firmware's virtual tick counts, never mixed into them.
    """
    metrics = {}
    for raw in text.splitlines():
        match = _PLUGIN_RE.search(raw.strip())
        if not match:
            continue
        for key, value in _PLUGIN_KV_RE.findall(match.group(1)):
            metrics[key] = _coerce(value)
    return metrics


def execute_run(artifact: BuildArtifact, *, icount, semihost, timeout, keep_stdout=True,
                plugin=None, extra_args=()):
    argv = qemu_argv(artifact, icount=icount, semihost=semihost, plugin=plugin,
                     extra_args=extra_args)
    started = _dt.datetime.now(_dt.timezone.utc)
    try:
        proc = subprocess.run(argv, cwd=str(REPO_ROOT), capture_output=True, timeout=timeout)
        rc, out, err = proc.returncode, proc.stdout.decode("utf-8", "replace"), \
            proc.stderr.decode("utf-8", "replace")
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        rc = None
        out = (exc.stdout or b"").decode("utf-8", "replace")
        err = (exc.stderr or b"").decode("utf-8", "replace")
        timed_out = True
    finished = _dt.datetime.now(_dt.timezone.utc)

    # QEMU routes native semihosting console output to stderr, while a firmware
    # using the UART route would emit on stdout.  Both streams are parsed and the
    # more complete one is used; a disagreement is recorded rather than silently
    # preferring whichever stream happened to contain more records.
    stdout_records = parse_records(out)
    stderr_records = parse_records(err)
    stdout_ops = _recognised_op_count(stdout_records)
    stderr_ops = _recognised_op_count(stderr_records)
    if (stderr_ops, len(stderr_records)) > (stdout_ops, len(stdout_records)):
        records, stream = stderr_records, "stderr"
    else:
        records, stream = stdout_records, "stdout"
    stream_disagreement = None
    if stdout_records and stderr_records and stdout_records != stderr_records:
        stream_disagreement = {
            "stdout_records": len(stdout_records),
            "stderr_records": len(stderr_records),
            "stdout_ops": stdout_ops,
            "stderr_ops": stderr_ops,
            "chosen": stream,
        }

    if keep_stdout:
        artifact.stdio_log.write_text(out)
        artifact.stdio_log.with_suffix(".stderr").write_text(err)

    parsed = normalize_records(records)
    plugin_metrics = parse_plugin_lines(err) or parse_plugin_lines(out)
    record = {
        "revision": artifact.revision,
        "board": artifact.board,
        "curve": artifact.curve,
        "opt": artifact.opt,
        "argv": argv,
        "exit_code": rc,
        "exit_code_meaning": FIRMWARE_EXIT.get(rc, "unknown to the runner"),
        "plugin": plugin_metrics or None,
        "stream_disagreement": stream_disagreement,
        "timed_out": timed_out,
        "started_utc": started.isoformat(),
        "finished_utc": finished.isoformat(),
        "stdout_path": str(artifact.stdio_log),
        "stderr_path": str(artifact.stdio_log.with_suffix(".stderr")),
        "record_stream": stream,
        "stderr_tail": err[-4000:] if stream != "stderr" else "",
        "raw_record_count": len(records),
        **parsed,
    }
    return record


# --------------------------------------------------------------------------- #
# Aggregation
# --------------------------------------------------------------------------- #

def signature(record) -> str:
    """Structural identity of a run, used to check repeat consistency."""
    parts = []
    for op in sorted(record["ops"], key=lambda o: o["op"]):
        parts.append("%s:ok=%s:n=%d:iters=%s:stack=%s:canary=%s" % (
            op["op"], op["ok"], len(op["entries"]), op["iterations"],
            op["stack_peak"], op["stack_canary_ok"]))
    parts.append("fixture=%s" % record["fixture_ok"])
    parts.append("status=%s" % record.get("done_status"))
    return "|".join(parts) if parts else "<empty>"


def op_samples(record, op_name):
    for op in record["ops"]:
        if op["op"] == op_name:
            return list(op["samples"]), op
    return [], None


def run_usable(run) -> bool:
    """True when a QEMU process finished normally and emitted benchmark records.

    Exit status 2 means "some operation failed its correctness check"; the
    remaining operations in that run are still valid measurements, so it stays
    usable.  Status 3 (stack overflow), a hard fault, and timeouts are not usable.
    """
    if run["timed_out"] or not run["ops"]:
        return False
    return run["exit_code"] in (0, 2)


def expected_sample_count(oprec, requested):
    """Sample count the measurement must have.

    ``requested`` is the ``--iterations`` value the runner passed on the command
    line; it is authoritative because a firmware record cannot be trusted to
    declare how many samples the harness asked for.
    """
    if isinstance(requested, int) and not isinstance(requested, bool) and requested > 0:
        return requested
    declared = oprec.get("iterations")
    if isinstance(declared, int) and not isinstance(declared, bool) and declared > 0:
        return declared
    return None


def op_measurement_ok(oprec) -> bool:
    """Correctness/timer flags of one op record, independent of sample counting."""
    return (oprec["ok"] is True and oprec["perf_eligible"] is True
            and not oprec["stack_paint_exhausted"]
            and oprec["stack_canary_ok"] is not False
            and oprec["tick_delta_zero"] is not True
            and oprec["tick_implausible"] is not True)


def op_stack_peak(oprec):
    """The op's dynamic stack high-water, or None when it is not certifiable.

    A number is published only when the firmware explicitly certifies the paint
    self-check.  Without that flag the reading may be a silently discarded paint
    (on mps2-an386 an out-of-RAM store reads back 0 and the program completes
    normally), which would report a plausible but wrong high-water.
    """
    peak = oprec.get("stack_peak")
    if not isinstance(peak, (int, float)) or isinstance(peak, bool) or peak < 0:
        return None
    if oprec.get("stack_peak_valid") is not True:
        return None
    if oprec.get("stack_paint_verified") is not True:
        return None
    if oprec.get("stack_paint_exhausted"):
        return None
    return peak


def op_stack_attestation_problems(oprec):
    """Missing/negative stack-certification evidence for a *measured* operation.

    The firmware certifies its own paint/scan measurement; a measured operation is
    only eligible when every certification field is explicitly true.  Treating a
    deleted field as "not false" would silently default to safe: on mps2-an386 an
    out-of-RAM paint is discarded without error, so an uncertified reading can look
    plausible and be wrong.  Correctness-only operations (which carry no stack
    measurement) are excluded here; their own guards are checked separately.
    """
    if oprec["op"] not in OPS:
        return []
    reasons = []
    for field, label in (("stack_peak_valid", "stack_peak_valid"),
                         ("stack_paint_verified", "stack_paint_verified"),
                         ("stack_range_ok", "stack_range_ok"),
                         ("stack_guard_ok", "stack_guard_ok")):
        if oprec.get(field) is not True:
            reasons.append("the stack measurement is not certified: %s is not true"
                           % label)
    if not oprec.get("stack_peak_units"):
        reasons.append("a stack high-water was reported without stating its unit")
    return reasons


def op_sample_problems(oprec, requested=None, period=None):
    """Reasons the tick samples of one op record cannot be used as a measurement."""
    reasons = []
    if oprec["rejected_samples"]:
        reasons.append("rejected non-positive/non-finite/non-integral tick samples: %s"
                       % ", ".join(repr(v) for v in oprec["rejected_samples"][:4]))
    if oprec["perf_eligible"] is True or oprec["op"] in OPS:
        expected = expected_sample_count(oprec, requested)
        if not oprec["samples"]:
            reasons.append("no usable tick samples")
        elif expected is not None and len(oprec["samples"]) != expected:
            reasons.append("expected %d samples, got %d"
                           % (expected, len(oprec["samples"])))
        if isinstance(period, (int, float)) and not isinstance(period, bool) and period > 0:
            wrapped = [v for v in oprec["samples"] if v >= period]
            if wrapped:
                # A delta of one full counter period or more cannot be resolved
                # from a single start/end pair, so the counter wrapped inside the
                # timed region and the delta is meaningless.
                reasons.append("tick sample reached the counter period (%s >= %s): the "
                               "timer wrapped inside the timed region"
                               % (wrapped[:3], period))
    checks = oprec.get("checks") or []
    false_checks = [i for i, value in enumerate(checks) if value is False]
    if false_checks and oprec["ok"] is True:
        reasons.append("op claims ok=true but its own checks failed at index %s"
                       % false_checks[:4])
    reasons.extend(op_stack_attestation_problems(oprec))
    return reasons


def op_perf_eligible(oprec, requested=None, period=None) -> bool:
    """A measurement only counts when the op succeeded with usable tick samples.

    Eligibility requires positive evidence: explicit certification of the stack
    measurement and explicit timer-wrap validity.  A field that is merely absent
    is never treated as satisfied.
    """
    if oprec is None or not op_measurement_ok(oprec):
        return False
    return not op_sample_problems(oprec, requested, period)


def op_failure_reasons(oprec, requested=None, period=None):
    reasons = []
    if oprec["ok"] is not True:
        reasons.append("op ok=%s" % oprec["ok"])
    if oprec["tick_delta_zero"]:
        reasons.append("a tick sample was 0 (below the timer's resolution)")
    if oprec["tick_wrap_detected"] is True or oprec["timer_wrap_ok"] is False:
        reasons.append("the timer wrapped inside a timed region, so the sample is only "
                       "a masked residue of the real interval")
    if oprec["wrap_report_inconsistent"]:
        reasons.append("timer_wrapped disagrees with tick_wrap_detected")
    if oprec["tick_implausible"]:
        reasons.append("firmware rejected a tick sample as implausible")
    if oprec["op"] == "verify_negative":
        # The tamper guard must prove both directions: the fixture signature is
        # accepted untampered, and rejected once a byte is changed.
        if oprec["baseline_ret"] is not True:
            reasons.append("the untampered fixture signature was not accepted, so the "
                           "negative check proves nothing")
        if oprec["tampered_ret"] is not False:
            reasons.append("the tampered signature was not rejected")
        changed = oprec["tamper_changed_bytes"]
        if isinstance(changed, bool):
            if not changed:
                reasons.append("the tamper check changed no bytes, so it proves nothing")
        elif isinstance(changed, (int, float)) and changed <= 0:
            reasons.append("the tamper check changed no bytes, so it proves nothing")
    if oprec["stack_measured"]:
        if oprec["stack_paint_exhausted"]:
            reasons.append("stack paint exhausted (reached the linker stack floor)")
        if oprec["stack_canary_ok"] is False:
            reasons.append("stack canary clobbered")
        if oprec["stack_peak_valid"] is False:
            reasons.append("firmware refused to certify the stack measurement")
        if oprec["stack_paint_verified"] is False:
            reasons.append("stack paint self-check failed (sentinel not readable)")
        if oprec["stack_range_ok"] is False:
            reasons.append("stack paint range assertion failed")
        if oprec["stack_guard_ok"] is False:
            reasons.append("stack guard word was clobbered")
        if oprec["stack_align_ok"] is False:
            reasons.append("the stack paint range was not word-aligned")
    reasons.extend(op_sample_problems(oprec, requested, period))
    if oprec["errors"]:
        reasons.append("firmware errors: %s" % "; ".join(oprec["errors"]))
    return reasons


REQUIRED_OPS = OPS + NON_PERF_OPS


def run_problems(run, board, requested=None, curve=None):
    """Contract violations of one QEMU run, as ``(op, reason)`` pairs.

    Nothing that affects a measurement is silently dropped: a missing operation
    record, a mismatched timer identity, a stream disagreement or an exit status
    that contradicts the reported operations all become failures.
    """
    problems = []
    seen = {op["op"] for op in run["ops"]}
    usable = run_usable(run)
    # Defaults must exist for the trailing per-op loop even when the run is not
    # usable (exit 3/4, timeout, no records): otherwise the runner crashes while
    # trying to report exactly the failure it exists to catch.
    meta = run.get("meta") or {}
    period = meta.get("timer_period_ticks")
    if not isinstance(period, (int, float)) or isinstance(period, bool):
        period = None

    if run["timed_out"]:
        problems.append(("", "timeout: QEMU process did not finish"))
    elif run["exit_code"] not in (0, 2):
        problems.append(("", "exit status %s (%s)" % (
            run["exit_code"], run.get("exit_code_meaning"))))
    if not run["done"]:
        problems.append(("", "run did not emit the end marker"))
    if run["fixture_ok"] is not True:
        problems.append(("", "fixture self-check did not report ok=true (got %s)"
                         % run["fixture_ok"]))
    if run.get("stream_disagreement"):
        problems.append(("", "stdout and stderr carried different record sets: %s"
                         % run["stream_disagreement"]))
    # A run whose own verdict says its samples are unusable must never contribute
    # measurements, regardless of what the individual op records claim.
    if run.get("done_samples_usable") is False:
        problems.append(("", "the run reports samples_usable=false"))
    if run.get("done_timer_wrap_ok") is False:
        problems.append(("", "the run reports timer_wrap_ok=false"))
    if run.get("done_tick_zero_seen") is True:
        problems.append(("", "the run reports tick_zero_seen=true"))
    if run.get("done_reload_is_default") is False:
        problems.append(("", "the run reports a non-default timer reload, i.e. a "
                               "test-only timer override"))
    if run.get("done_status") is not None and run["done_status"] != "PASS":
        problems.append(("", "the run reports status=%s" % run["done_status"]))

    if usable:
        for name in REQUIRED_OPS:
            if name not in seen:
                problems.append((name, "no record for this operation in the run"))
        expected = BOARDS[board]
        for name in sorted(set(run.get("duplicate_ops") or [])):
            problems.append((name, "more than one record for this operation in one run"))
        if meta.get("fixture_abi_ok") is False:
            problems.append(("", "firmware reports a fixture ABI mismatch"))
        reported_units = meta.get("timer_units")
        if reported_units is None:
            problems.append(("", "firmware did not declare the timer unit"))
        elif reported_units != expected["timer_units"]:
            problems.append(("", "timer unit %r does not match %s (%r)"
                             % (reported_units, board, expected["timer_units"])))
        reported_hz = meta.get("timer_hz")
        if reported_hz is None:
            problems.append(("", "firmware did not declare the timer frequency"))
        elif meta.get("timer_hz_known") is not False \
                and isinstance(reported_hz, (int, float)) \
                and reported_hz != expected["timer_hz"]:
            problems.append(("", "timer frequency %s does not match %s (%s)"
                             % (reported_hz, board, expected["timer_hz"])))
        reported_board = meta.get("board")
        if reported_board and reported_board != expected["board_string"]:
            problems.append(("", "firmware reports board %r while emulating %s"
                             % (reported_board, expected["board_string"])))
        # The reported curve identity must match the curve that was requested and
        # compiled, otherwise the label on a measurement is meaningless.
        if curve is not None:
            reported_curve = meta.get("curve")
            if reported_curve is not None and reported_curve != curve:
                problems.append(("", "firmware reports curve %r but %s was requested"
                                 % (reported_curve, curve)))
            reported_id = meta.get("curve_id")
            if isinstance(reported_id, (int, float)) and not isinstance(reported_id, bool) \
                    and reported_id != CURVES.get(curve):
                problems.append(("", "firmware reports curve_id %s but %s is id %s"
                                 % (reported_id, curve, CURVES.get(curve))))
        if isinstance(requested, int) and not isinstance(requested, bool):
            reported_iters = meta.get("iterations")
            if isinstance(reported_iters, (int, float)) \
                    and not isinstance(reported_iters, bool) \
                    and reported_iters != requested:
                problems.append(("", "firmware reports iterations=%s but %d were requested"
                                 % (reported_iters, requested)))

        # Exit status 0 claims every measured operation was correct; a contradiction
        # in either direction means the exit status cannot be trusted as evidence.
        correctness = [op["ok"] for op in run["ops"]
                       if op["op"] in OPERATIONS_GATING_EXIT_ZERO]
        if run["exit_code"] == 0 and any(value is not True for value in correctness):
            problems.append(("", "exit status 0 but a measured operation reported ok != true"))
        if run["exit_code"] == 2 and correctness and all(value is True for value in correctness):
            problems.append(("", "exit status 2 but every measured operation reported ok=true"))

    for op in run["ops"]:
        for reason in op_failure_reasons(op, requested, period):
            problems.append((op["op"], reason))
    return problems


#: Operations whose ``ok`` must agree with a zero exit status.  ``compute_public_d1``
#: is deliberately excluded: the frozen contract defines exit status 0 as "all five
#: measured operations correct", and older revisions are expected to fail the d=1
#: edge check while every measured operation still succeeds.
OPERATIONS_GATING_EXIT_ZERO = tuple(OPS) + ("verify_negative",)


def aggregate(runs, revisions, boards, curves, opts, ops, repeat=None, iterations=None,
              variant=None):
    """Aggregate runs into summary/extras/consistency/failures.

    ``variant`` names the build configuration of these runs (compiler
    optimization, library optimization, curve selection).  It is copied into every
    row so results from different configurations can never be silently mixed or
    overwritten.
    """
    variant = variant or {}
    def vfield(row):
        row.update({k: variant.get(k) for k in
                    ("compiler_opt", "library_opt", "curve_config", "variant")})
        return row

    summary = []
    extras = []
    consistency = []
    failures = []

    grouped = {}
    for run in runs:
        key = (run["board"], run["curve"], run["opt"], run["revision"])
        grouped.setdefault(key, []).append(run)

    expected_runs = int(repeat) if isinstance(repeat, int) and repeat > 0 else None

    def period_for(run):
        period = (run.get("meta") or {}).get("timer_period_ticks")
        if isinstance(period, (int, float)) and not isinstance(period, bool) and period > 0:
            return period
        return None

    def runs_complete(row) -> bool:
        """Every requested independent process must have contributed a measurement."""
        if expected_runs is None:
            return row["runs_usable"] == row["runs"]
        return row["runs"] == expected_runs and row["runs_usable"] == expected_runs \
            and row["runs_eligible"] == expected_runs

    for board in boards:
        for curve in curves:
            for opt in opts:
                # ---- performance table: canonical ops only ------------------- #
                rows = {}
                for op in ops:
                    for rev in revisions:
                        rs = grouped.get((board, curve, opt, rev), [])
                        usable = [r for r in rs if run_usable(r)]
                        samples, stack_peaks = [], []
                        observed = eligible_count = 0
                        stack_units = None
                        for r in usable:
                            s, oprec = op_samples(r, op)
                            if oprec is None:
                                continue
                            observed += 1
                            if op_perf_eligible(oprec, iterations, period_for(r)):
                                eligible_count += 1
                                samples.extend(s)
                                peak = op_stack_peak(oprec)
                                if peak is not None:
                                    stack_peaks.append(peak)
                                stack_units = oprec.get("stack_peak_units") or stack_units
                        row = {
                            "board": board,
                            "curve": curve,
                            "opt": opt,
                            "op": op,
                            "revision": rev,
                            "runs": len(rs),
                            "runs_usable": len(usable),
                            "runs_observed": observed,
                            "runs_eligible": eligible_count,
                            # ok means: every requested process reported this op AND
                            # every one of those reports was a usable measurement.
                            "ok": bool(usable) and observed == len(usable)
                            and eligible_count == len(usable),
                            "n_samples": len(samples),
                            "ticks_min": min(samples) if samples else None,
                            "ticks_median": statistics.median(samples) if samples else None,
                            "ticks_max": max(samples) if samples else None,
                            "stack_peak_max": max(stack_peaks) if stack_peaks else None,
                            "stack_peak_units": stack_units,
                            "ratio_vs_baseline": None,
                        }
                        vfield(row)
                        rows[(op, rev)] = row
                        summary.append(row)
                for op in ops:
                    base = rows.get((op, "baseline"))
                    for rev in revisions:
                        row = rows.get((op, rev))
                        if row is None:
                            continue
                        base_ready = base is not None and base["ok"] and runs_complete(base)
                        if rev == "baseline":
                            row["ratio_vs_baseline"] = 1.0 if row["ok"] and base_ready \
                                else None
                        elif row["ok"] and runs_complete(row) and base_ready \
                                and base["ticks_median"] and row["ticks_median"]:
                            row["ratio_vs_baseline"] = row["ticks_median"] / base["ticks_median"]

                # ---- correctness-only extras (never in a ratio) ------------- #
                for op in NON_PERF_OPS:
                    for rev in revisions:
                        rs = grouped.get((board, curve, opt, rev), [])
                        recs = [op_samples(r, op)[1] for r in rs if run_usable(r)]
                        recs = [rec for rec in recs if rec is not None]
                        if not recs:
                            continue
                        extras.append({
                            "board": board, "curve": curve, "opt": opt, "op": op,
                            "revision": rev, "runs": len(rs), "observed_runs": len(recs),
                            "ok": all(rec["ok"] is True for rec in recs),
                            "ret": recs[-1]["ret"],
                            "samples": recs[-1]["samples"],
                            "perf_eligible": False,
                            "errors": [e for rec in recs for e in rec["errors"]],
                        })

    for key, rs in sorted(grouped.items()):
        sigs = {signature(r) for r in rs}
        ordered = sorted(rs, key=lambda r: r.get("repeat", 0))
        per_op = {}
        for op_name in list(OPS) + list(NON_PERF_OPS):
            sequences = []
            for run in ordered:
                samples, _ = op_samples(run, op_name)
                if samples:
                    sequences.append(list(samples))
            if len(sequences) >= 2:
                per_op[op_name] = {
                    "runs_with_samples": len(sequences),
                    "exact_match": all(seq == sequences[0] for seq in sequences),
                    "max_deviation": max(
                        abs(a - b) for seq in sequences for a, b in zip(seq, sequences[0]))
                    if all(len(seq) == len(sequences[0]) for seq in sequences) else None,
                }
        consistency.append({
            "board": key[0], "curve": key[1], "opt": key[2], "revision": key[3],
            "runs": len(rs),
            "signatures": sorted(sigs),
            "consistent": len(sigs) == 1 and len(rs) > 0,
            "per_op_numeric": per_op,
        })

    # Determinism is part of the contract, not a nice-to-have: with `-icount`
    # fixed, independent processes of the same ELF must reproduce identical
    # virtual tick samples.  A mismatch invalidates the median, so it is a
    # failure rather than a note.
    for key, rs in sorted(grouped.items()):
        for op_name in list(OPS) + list(NON_PERF_OPS):
            sequences = []
            for run in sorted(rs, key=lambda r: r.get("repeat", 0)):
                if not run_usable(run):
                    continue
                samples, oprec = op_samples(run, op_name)
                if oprec is None or not op_perf_eligible(oprec, iterations,
                                                        period_for(run)):
                    continue
                sequences.append(list(samples))
            if len(sequences) >= 2 and not all(seq == sequences[0] for seq in sequences):
                failures.append({
                    "board": key[0], "curve": key[1], "opt": key[2],
                    "revision": key[3], "op": op_name,
                    "reason": ("independent processes disagree on tick samples: %s"
                               % sequences),
                })

    for run in runs:
        base = {"board": run["board"], "curve": run["curve"], "opt": run["opt"],
                "revision": run["revision"], "op": ""}
        for op_name, reason in run_problems(run, run["board"], iterations, run["curve"]):
            if op_name in NON_PERF_OPS:
                # Correctness-only checks are reported, but they are never
                # performance evidence, so they are labelled as such.
                reason = "correctness-only check: %s" % reason
            failures.append({**base, "op": op_name, "reason": reason})

    # Rows are included even when a combination produced no usable run at all, so
    # the report can never claim success by omission.
    for board in boards:
        for curve in curves:
            for opt in opts:
                for rev in revisions:
                    if grouped.get((board, curve, opt, rev)):
                        continue
                    failures.append({
                        "board": board, "curve": curve, "opt": opt, "revision": rev,
                        "op": "", "reason": "no run was executed for this combination",
                    })
    return summary, extras, consistency, failures


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #

def write_csv(path: Path, rows, columns):
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c) for c in columns})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Cross-compile micro-ecc revisions and benchmark them under QEMU.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--curves", default="secp256r1",
                        help="comma list of curves, or 'all'")
    parser.add_argument("--boards", default="all", help="comma list of boards, or 'all'")
    parser.add_argument("--revisions", default="baseline,mid,worktree",
                        help="comma list: baseline,mid,current,worktree, or any git rev. "
                             "'current' pins commit 4d2f412; 'worktree' uses the working "
                             "tree and records HEAD plus dirty hashes")
    parser.add_argument("--iterations", type=int, default=3,
                        help="iterations per operation inside one firmware run")
    parser.add_argument("--repeat", type=int, default=3,
                        help="independent QEMU processes per combination (>=3)")
    parser.add_argument("--allow-low-repeat", action="store_true",
                        help="permit --repeat below 3 (smoke testing only)")
    parser.add_argument("--opt", default="O2", choices=["O2", "O3", "Os"],
                        help="compiler optimization level. -O3 is included to check "
                             "that aggressive optimization does not break the library; "
                             "-Ofast is deliberately not offered because it relaxes "
                             "language semantics.")
    parser.add_argument("--uecc-opt", type=int, default=None, metavar="N",
                        help="library uECC_OPTIMIZATION_LEVEL (0..4); omitted leaves "
                             "the library default. Level 4 only has an effect on ARM "
                             "when more than one curve is enabled.")
    parser.add_argument("--curve-config", default="all", choices=["all", "single"],
                        help="'all' compiles every supported curve (upstream default); "
                             "'single' compiles only the measured curve")
    parser.add_argument("--timeout", type=float, default=180.0,
                        help="per-process timeout in seconds (build and run)")
    parser.add_argument("--firmware-dir", default=str(DEFAULT_FIRMWARE))
    parser.add_argument("--ld-script", default=None, help="override linker script for all boards")
    parser.add_argument("--firmware-source", action="append", default=None,
                        help="explicit firmware source (repeatable); skips discovery")
    parser.add_argument("--extra-cflag", action="append", default=[],
                        help="additional compiler flag (repeatable)")
    parser.add_argument("--extra-ldflag", action="append", default=[],
                        help="additional linker flag (repeatable)")
    parser.add_argument("--no-icount", action="store_true",
                        help="run QEMU without -icount (non-deterministic; diagnostics only)")
    parser.add_argument("--no-semihosting", action="store_true")
    parser.add_argument("--plugin", default=None,
                        help="QEMU TCG plugin spec passed to -plugin (e.g. an "
                             "instruction-count plugin); the plugin's own output is "
                             "captured in each run's stderr log")
    parser.add_argument("--qemu-arg", action="append", default=[],
                        help="extra argument passed verbatim to qemu-system-arm (repeatable)")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--emit-md", default=None,
                        help="also render a Markdown results fragment from the "
                             "JSON/CSV results (for docs/qemu-performance.md)")
    parser.add_argument("--export-only", action="store_true")
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--keep-going", action="store_true",
                        help="do not stop the matrix after an individual build/run failure")
    args = parser.parse_args(argv)

    if args.repeat < 3 and not args.allow_low_repeat:
        raise SystemExit("setup error: --repeat must be >= 3 (use --allow-low-repeat to override)")

    curves = list(CURVES) if args.curves == "all" else [c.strip() for c in args.curves.split(",")]
    for curve in curves:
        if curve not in CURVES:
            raise SystemExit("setup error: unknown curve %r" % curve)
    boards = list(BOARDS) if args.boards == "all" else [b.strip() for b in args.boards.split(",")]
    for board in boards:
        if board not in BOARDS:
            raise SystemExit("setup error: unknown board %r" % board)
    revisions = [r.strip() for r in args.revisions.split(",") if r.strip()]

    if args.uecc_opt is not None and not 0 <= args.uecc_opt <= 4:
        raise SystemExit("setup error: --uecc-opt must be 0..4")

    # The measured configuration is part of every output key so results from
    # different compiler/library optimization levels can never overwrite each
    # other or be compared by accident.
    library_opt = "default" if args.uecc_opt is None else str(args.uecc_opt)
    variant = {
        "compiler_opt": args.opt,
        "library_opt": library_opt,
        "curve_config": args.curve_config,
        "variant": "%s-lib%s-%s" % (args.opt, library_opt, args.curve_config),
    }

    def variant_defines(curve):
        """Runner-owned -D flags for the requested library configuration."""
        defines = []
        if args.uecc_opt is not None:
            defines.append("-DuECC_OPTIMIZATION_LEVEL=%d" % args.uecc_opt)
        if args.curve_config == "single":
            for name in CURVES:
                defines.append("-DuECC_SUPPORTS_%s=%d" % (name, 1 if name == curve else 0))
        return defines

    out_root = Path(args.out)
    if not out_root.is_absolute():
        out_root = (REPO_ROOT / out_root).resolve()
    src_root = out_root / "src"
    build_root = out_root / "build"
    results_root = out_root / "results"
    if not args.dry_run:
        results_root.mkdir(parents=True, exist_ok=True)

    log("== micro-ecc QEMU benchmark ==")
    log("repository : %s" % REPO_ROOT)
    log("out root   : %s" % out_root)
    log("curves     : %s" % ", ".join(curves))
    log("boards     : %s" % ", ".join(boards))
    log("revisions  : %s" % ", ".join(revisions))
    log("opt        : %s   iterations: %d   repeat: %d" % (args.opt, args.iterations, args.repeat))

    # ---- Stage 1: export -------------------------------------------------- #
    # ``--dry-run`` must not touch the filesystem at all: it only prints the
    # commands that a real run would execute.
    exports = {}
    if args.dry_run:
        for token in revisions:
            safe_token(token)
            kind, rev = resolve_revision(token)
            head = run(["git", "rev-parse", "%s^{commit}" % rev], cwd=REPO_ROOT)[1].strip() \
                if kind == "commit" else run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT)[1].strip()
            exports[token] = {"token": token, "kind": kind, "git_head": head,
                              "dirty": None, "origin": kind}
            log("export     : %-10s -> %s  (dry-run: nothing written)"
                % (token, head[:12]))
    else:
        for token in revisions:
            meta = export_revision(token, src_root / safe_token(token))
            exports[token] = meta
            head = meta.get("git_head", "?")
            log("export     : %-10s -> %s  (%s, dirty=%s)"
                % (token, head[:12], meta["origin"], meta["dirty"]))
        (results_root / "sources.json").write_text(json.dumps(exports, indent=2, sort_keys=True))

    if args.export_only:
        return 0

    # ---- Stage 2+3: build and run the matrix ------------------------------ #
    tools = require_tools()
    firmware = load_firmware(Path(args.firmware_dir).resolve(), boards[0],
                             override_ld=args.ld_script,
                             override_sources=args.firmware_source)
    commands_log = []
    runs = []
    sizes_rows = []
    build_configs = {}
    hard_error = False
    firmware_meta = {}

    for board in boards:
        spec = firmware if board == boards[0] else load_firmware(
            Path(args.firmware_dir).resolve(), board, override_ld=args.ld_script,
            override_sources=args.firmware_source)
        firmware_meta[board] = firmware_fingerprint(spec)
        for curve in curves:
            for token in revisions:
                out_dir = build_root / board / curve / token / variant["variant"]
                if args.dry_run:
                    argv, obj_argv, _, _, _, _, ld_script = build_commands(
                        board=board, curve=curve, opt=args.opt, src_dir=src_root / token,
                        out_dir=out_dir, firmware=spec, iterations=args.iterations,
                        extra_cflags=args.extra_cflag, extra_ldflags=args.extra_ldflag,
                        variant_defines=variant_defines(curve))
                    log("dry-run    : %s/%s/%s (ld=%s)" % (board, curve, token, ld_script))
                    for line in (argv, obj_argv):
                        commands_log.append(" ".join(line))
                        log("             " + " ".join(line))
                    commands_log.append(" ".join(qemu_argv(
                        BuildArtifact(revision=token, board=board, curve=curve, opt=args.opt,
                                      elf=out_dir / "bench.elf", map_file=out_dir / "bench.map",
                                      stdio_log=out_dir / "qemu.stdout", uecc_obj=out_dir / "uECC.o",
                                      uecc_su=out_dir / "uECC.su", argv=[], sizes={}),
                        icount=not args.no_icount, semihost=not args.no_semihosting,
                        plugin=args.plugin, extra_args=args.qemu_arg)))
                    continue
                try:
                    artifact = build_one(
                        revision=token, board=board, curve=curve, opt=args.opt,
                        src_dir=src_root / token, out_dir=out_dir, firmware=spec,
                        iterations=args.iterations, extra_cflags=args.extra_cflag,
                        extra_ldflags=args.extra_ldflag, timeout=args.timeout,
                        variant_defines=variant_defines(curve),
                    )
                except (RuntimeError, subprocess.TimeoutExpired) as exc:
                    hard_error = True
                    log("BUILD FAIL : %s/%s/%s: %s" % (board, curve, token, exc))
                    (results_root / "build-failures.log").open("a").write(
                        "%s/%s/%s: %s\n" % (board, curve, token, exc))
                    if not args.keep_going:
                        _write_reports(results_root, exports, tools, [], [], [], [],
                                       sizes_rows, args, curves, boards, revisions,
                                       firmware_meta)
                        return 2
                    continue

                commands_log.append(" ".join(artifact.argv))
                sizes_rows.append({
                    "revision": token, "board": board, "curve": curve, "opt": args.opt,
                    "compiler_opt": args.opt, "library_opt": library_opt,
                    "curve_config": args.curve_config, "variant": variant["variant"],
                    "elf_code_bytes": artifact.sizes["elf_flash_bytes"],
                    "elf_static_ram_bytes": artifact.sizes["elf_ram_bytes"],
                    "uecc_text": artifact.sizes["uecc_o"].get("text"),
                    "uecc_data": artifact.sizes["uecc_o"].get("data"),
                    "uecc_bss": artifact.sizes["uecc_o"].get("bss"),
                    "uecc_max_frame": artifact.sizes["uecc_su"]["max_frame"],
                    "uecc_max_frame_function": artifact.sizes["uecc_su"]["max_frame_function"],
                    "uecc_frame_has_dynamic": artifact.sizes["uecc_su"]["has_dynamic"],
                    "word_size": artifact.sizes["config"].get("macros", {})
                    .get("uECC_WORD_SIZE"),
                    "optimization_level": artifact.sizes["config"].get("macros", {})
                    .get("uECC_OPTIMIZATION_LEVEL"),
                    "native_little_endian": artifact.sizes["config"].get("macros", {})
                    .get("uECC_VLI_NATIVE_LITTLE_ENDIAN"),
                    "curves_compiled_in": ",".join(
                        artifact.sizes["config"].get("curves_compiled_in", [])),
                })
                build_configs.setdefault((token, board, curve), artifact.sizes["config"])
                log("build      : %-10s %-11s %-9s code=%s ram=%s uecc(text/data/bss)=%s/%s/%s"
                    % (board, curve, token,
                       artifact.sizes["elf_flash_bytes"], artifact.sizes["elf_ram_bytes"],
                       artifact.sizes["uecc_o"].get("text"), artifact.sizes["uecc_o"].get("data"),
                       artifact.sizes["uecc_o"].get("bss")))

                if args.build_only:
                    continue

                for rep in range(args.repeat):
                    run_dir = out_dir / ("run%d" % (rep + 1))
                    run_dir.mkdir(parents=True, exist_ok=True)
                    artifact_run = BuildArtifact(
                        revision=token, board=board, curve=curve, opt=args.opt,
                        elf=artifact.elf, map_file=artifact.map_file,
                        stdio_log=run_dir / "qemu.stdout", uecc_obj=artifact.uecc_obj,
                        uecc_su=artifact.uecc_su, argv=artifact.argv, sizes=artifact.sizes,
                    )
                    record = execute_run(
                        artifact_run, icount=not args.no_icount,
                        semihost=not args.no_semihosting, timeout=args.timeout,
                        plugin=args.plugin, extra_args=args.qemu_arg,
                    )
                    record["repeat"] = rep + 1
                    runs.append(record)
                    commands_log.append(" ".join(record["argv"]))
                    status = "ok" if (record["exit_code"] == 0 and not record["timed_out"]) else "FAIL"
                    log("run        : %-11s %-9s %-10s repeat %d/%d -> %s (ops=%d)"
                        % (board, curve, token, rep + 1, args.repeat, status, len(record["ops"])))
                    (run_dir / "record.json").write_text(json.dumps(record, indent=2, sort_keys=True))

    if args.dry_run:
        log("dry-run complete: %d command lines printed; nothing was written"
            % len(commands_log))
        return 0

    summary, extras, consistency, failures = aggregate(
        runs, revisions, boards, curves, [args.opt], list(OPS), repeat=args.repeat,
        iterations=args.iterations, variant=variant)
    _write_reports(results_root, exports, tools, runs, summary, consistency, sizes_rows,
                   failures, args, curves, boards, revisions, firmware_meta, extras,
                   build_configs)
    (results_root / "commands.txt").write_text("\n".join(commands_log) + "\n")
    if args.emit_md:
        dest = Path(args.emit_md)
        if not dest.is_absolute():
            dest = (REPO_ROOT / dest).resolve()
        emit_markdown(results_root, dest)
        log("markdown   : %s" % dest)

    if failures:
        log("WARNING: %d failed run-level or op-level checks; see failures.csv" % len(failures))
        return 2
    if hard_error:
        return 1 if not runs else 2
    log("done: %d runs, all combinations correct" % len(runs))
    return 0


def _write_reports(results_root, exports, tools, runs, summary, consistency, sizes_rows,
                   failures, args, curves, boards, revisions, firmware_meta=None, extras=None,
                   build_configs=None):
    results_root.mkdir(parents=True, exist_ok=True)
    (results_root / "toolchain.json").write_text(json.dumps(tools, indent=2, sort_keys=True))
    if firmware_meta is not None:
        (results_root / "firmware.json").write_text(
            json.dumps(firmware_meta, indent=2, sort_keys=True))
    (results_root / "runs.json").write_text(json.dumps(runs, indent=2, sort_keys=True))
    (results_root / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True))
    (results_root / "extras.json").write_text(json.dumps(extras or [], indent=2, sort_keys=True))
    (results_root / "consistency.json").write_text(
        json.dumps(consistency, indent=2, sort_keys=True))
    write_csv(results_root / "summary.csv", summary,
              ["board", "curve", "opt", "compiler_opt", "library_opt", "curve_config",
               "variant", "op", "revision", "runs", "runs_usable", "runs_observed",
               "runs_eligible", "ok", "n_samples", "ticks_min", "ticks_median",
               "ticks_max", "stack_peak_max", "stack_peak_units", "ratio_vs_baseline"])
    write_csv(results_root / "extras.csv", extras or [],
              ["board", "curve", "opt", "compiler_opt", "library_opt", "curve_config",
               "variant", "op", "revision", "runs", "observed_runs", "ok",
               "ret", "samples", "perf_eligible", "errors"])
    write_csv(results_root / "sizes.csv", sizes_rows,
              ["revision", "board", "curve", "opt", "compiler_opt", "library_opt",
               "curve_config", "variant", "elf_code_bytes", "elf_static_ram_bytes",
               "uecc_text", "uecc_data", "uecc_bss", "uecc_max_frame",
               "uecc_max_frame_function", "uecc_frame_has_dynamic", "word_size",
               "optimization_level", "native_little_endian", "curves_compiled_in"])
    (results_root / "configs.json").write_text(json.dumps(
        {"%s|%s|%s" % key: value for key, value in (build_configs or {}).items()},
        indent=2, sort_keys=True))
    write_csv(results_root / "failures.csv", failures,
              ["revision", "board", "curve", "opt", "op", "reason"])
    (results_root / "matrix.json").write_text(json.dumps({
        "curves": curves, "boards": boards, "revisions": revisions,
        "opt": args.opt, "iterations": args.iterations, "repeat": args.repeat,
        "compiler_opt": args.opt,
        "library_opt": "default" if args.uecc_opt is None else args.uecc_opt,
        "curve_config": args.curve_config,
        "variant": "%s-lib%s-%s" % (args.opt,
                                     "default" if args.uecc_opt is None else args.uecc_opt,
                                     args.curve_config),
        "timeout_s": args.timeout, "icount": not args.no_icount,
        "semihosting": not args.no_semihosting,
        "plugin": args.plugin, "qemu_args": args.qemu_arg,
        "extra_cflags": args.extra_cflag, "extra_ldflags": args.extra_ldflag,
        # Effective toolchain: the runner-owned flags plus each board's CPU, so a
        # later reader can tell exactly how the numbers were produced.
        "effective_cflags": list(BASE_CFLAGS),
        "runtime_libs": list(RUNTIME_LIBS),
        "firmware_cflags": {b: (firmware_meta or {}).get(b, {}).get("cflags")
                            for b in boards},
        "cpu_by_board": {b: BOARDS[b]["cpu"] for b in boards},
        "machine_by_board": {b: BOARDS[b]["machine"] for b in boards},
        "expected_timer": {b: {"units": BOARDS[b]["timer_units"],
                               "hz": BOARDS[b]["timer_hz"]} for b in boards},
    }, indent=2, sort_keys=True))


def _read_csv(path: Path):
    if not path.is_file():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt(value, digits=0):
    number = _num(value)
    if number is None:
        return "-"
    return ("%%.%df" % digits) % number


def emit_markdown(results_root: Path, dest: Path) -> None:
    """Render a reviewable Markdown fragment straight from the JSON/CSV results.

    Generated numbers are never transcribed by hand; the fragment is meant to be
    embedded in ``docs/qemu-performance.md``.
    """
    matrix = json.loads((results_root / "matrix.json").read_text())
    summary = json.loads((results_root / "summary.json").read_text())
    consistency = json.loads((results_root / "consistency.json").read_text())
    sizes = _read_csv(results_root / "sizes.csv")
    failures = _read_csv(results_root / "failures.csv")
    extras = _read_csv(results_root / "extras.csv")
    sources = json.loads((results_root / "sources.json").read_text())
    runs = json.loads((results_root / "runs.json").read_text())
    configs_path = results_root / "configs.json"
    configs = json.loads(configs_path.read_text()) if configs_path.is_file() else {}

    revisions = matrix["revisions"]

    def config_macros(row):
        key = "%s|%s|%s" % (row.get("revision"), row.get("board"), row.get("curve"))
        return (configs.get(key) or {}).get("macros") or {}

    def opt_label(row):
        """Visible identity of the build configuration a row belongs to.

        Rows from different compiler/library/curve configurations must never look
        like the same configuration; the label is derived from the row plus the
        compiler-captured effective macros.
        """
        compiler = row.get("compiler_opt") or row.get("opt") or "?"
        lib = config_macros(row).get("uECC_OPTIMIZATION_LEVEL")
        if lib is None:
            lib = row.get("library_opt")
        curves = row.get("curve_config") or "all"
        label = str(compiler)
        if lib is not None:
            label += "-lib%s" % lib
        return "%s-%s" % (label, curves)

    # The firmware declares the timer semantics in its meta record; surface them
    # instead of inventing a unit, and fall back to a neutral description.
    timer_units, timer_hz, seen = None, None, []
    for run in runs:
        meta = run.get("meta") or {}
        units = meta.get("timer_units")
        if units and units not in seen:
            seen.append(units)
            timer_units = units if timer_units in (None, units) else timer_units + "/" + units
        if meta.get("timer_hz") and timer_hz is None:
            timer_hz = meta.get("timer_hz")
    unit_label = timer_units or "timer ticks (unit not declared by the firmware)"

    out = []
    out.append("<!-- generated by scripts/bench_qemu.py from build/qemu-bench/results -->")
    out.append("")
    out.append("### Revision identity")
    out.append("")
    out.append("| revision | source origin | git commit | dirty |")
    out.append("| --- | --- | --- | --- |")
    for token in revisions:
        meta = sources.get(token, {})
        out.append("| `%s` | %s | `%s` | %s |" % (
            token, meta.get("origin", "?"), (meta.get("git_head") or "?")[:12],
            "yes" if meta.get("dirty") else "no"))
    out.append("")

    out.append("### Library build configuration")
    out.append("")
    by_board = {}
    for key, cfg in (configs or {}).items():
        parts = key.split("|")
        if len(parts) == 3 and cfg.get("macros"):
            by_board.setdefault(parts[1], cfg)
    if by_board:
        boards_sorted = sorted(by_board)
        sample = by_board[boards_sorted[0]]
        curves = sample.get("curves_compiled_in", [])
        out.append("`BENCH_CURVE_ID` selects which curve is *measured*; it does not decide "
                   "which curves are *compiled*. In this matrix the library is built "
                   "with %d curve(s) enabled (%s), because the firmware enables the "
                   "upstream defaults and the runner does not override them. The "
                   "measured curve is compiled in either way, so its numbers are "
                   "valid, but code size and the word-width limit "
                   "(`%s`) include every enabled curve and must not be read as the "
                   "footprint of a single-curve build."
                   % (len(curves), ", ".join(curves) if curves else "none reported",
                      sample["macros"].get("uECC_MAX_WORDS", "?")))
        out.append("")
        # Values are captured per board, so anything that differs between the two
        # CPUs must be shown as differing rather than presented as one global value.
        out.append("| macro | " + " | ".join("`%s`" % b for b in boards_sorted) + " |")
        out.append("| --- | " + " | ".join("---" for _ in boards_sorted) + " |")
        for name in PROVENANCE_MACROS:
            values = [by_board[b]["macros"].get(name) for b in boards_sorted]
            if all(v is None for v in values):
                continue
            if len(set(values)) == 1:
                shown = "`%s`" % values[0] if values[0] is not None else "(undefined)"
                out.append("| `%s` | %s |" % (name, " | ".join([shown] * len(boards_sorted))))
            else:
                out.append("| `%s` (varies by board) | %s |" % (
                    name, " | ".join("`%s`" % (v if v is not None else "undefined")
                                    for v in values)))
        out.append("")
        out.append("These values were captured from the compiler itself "
                   "(`arm-none-eabi-gcc -dM -E` with the exact compile flags of the "
                   "`uECC.c` object) for each board, not inferred from the command "
                   "line. CPU-specific macros (such as `__ARM_ARCH`) are listed per "
                   "board; a single value would misrepresent the other target.")
    else:
        out.append("No compiler-captured macro configuration was recorded.")
    out.append("")

    out.append("### Simulated tick medians and ratios")
    out.append("")
    groups = []
    for row in summary:
        key = (row["board"], row["curve"], row["opt"])
        if key not in groups:
            groups.append(key)
    out.append("Timer unit reported by the firmware: `%s`%s. Every QEMU run uses a fixed "
               "`-icount shift=0,align=off,sleep=off`. The conversion from ticks to "
               "simulated time is `simulated_ns = ticks * 1e9 / f`, which follows from "
               "the timer's clock and does not depend on the icount shift. The extra "
               "statement that one tick corresponds to `1e9/f` *instructions* (62.5 at "
               "16 MHz, 40 at 25 MHz) holds only because this matrix uses `shift=0`, "
               "where one retired instruction is modelled as 1 virtual ns; it is not "
               "an instruction-accurate cost and does not hold at other shifts. "
               "Individual readings are quantised to one tick and carry a +/-1 tick "
               "read uncertainty. These are QEMU-simulated counts, not silicon "
               "measurements: they must not be converted into a real frequency, a "
               "per-second figure, or a claim about speed on real hardware." % (
                   unit_label, (" (nominal %s Hz in the machine model)" % timer_hz)
                   if timer_hz else ""))
    out.append("")
    out.append("Only operations that succeeded with `perf_eligible=true` contribute samples; "
               "a ratio is printed only when both the revision and the baseline succeeded.")
    out.append("")
    for board, curve, opt in groups:
        rows = [r for r in summary
                if (r["board"], r["curve"], r["opt"]) == (board, curve, opt)]
        ops = []
        for r in rows:
            if r["op"] not in ops:
                ops.append(r["op"])
        label = opt_label(rows[0]) if rows else opt
        out.append("`%s` / `%s` / `%s`  (compiler `-%s`, library "
                   "`uECC_OPTIMIZATION_LEVEL=%s`, curve configuration `%s`):"
                   % (board, curve, label, opt,
                      config_macros(rows[0]).get("uECC_OPTIMIZATION_LEVEL")
                      if rows else "?",
                      (rows[0].get("curve_config") if rows else None) or "all"))
        out.append("")
        header = ["operation"] + ["%s (ticks)" % r for r in revisions] + \
                 ["ratio %s" % r for r in revisions if r != revisions[0]] + ["usable runs"]
        out.append("| " + " | ".join(header) + " |")
        out.append("| " + " | ".join(["---"] * len(header)) + " |")
        for op in ops:
            cells = ["`%s`" % op]
            by_rev = {}
            for rev in revisions:
                match = next((r for r in rows if r["op"] == op and r["revision"] == rev), None)
                by_rev[rev] = match
                cells.append(_fmt(match["ticks_median"]) if match else "-")
            for rev in revisions[1:]:
                match = by_rev.get(rev)
                ok = match and str(match.get("ok")) == "True"
                base = by_rev.get(revisions[0])
                base_ok = base and str(base.get("ok")) == "True"
                ratio = match.get("ratio_vs_baseline") if match else None
                cells.append(_fmt(ratio, 3) if (ok and base_ok and ratio) else "n/a")
            total = [r for r in rows if r["op"] == op]
            cells.append("%s/%s" % (total[0]["runs_usable"] if total else 0,
                                    total[0]["runs"] if total else 0))
            out.append("| " + " | ".join(cells) + " |")
        out.append("")

    out.append("### Code and static RAM size")
    out.append("")
    out.append("`code` is the linked ELF's `text + data` (the bytes a loader must place at "
               "reset); `static RAM` is `data + bss`. Neither is a flash-technology "
               "footprint: on `mps2-an386` the image is loaded into on-chip SSRAM, and the "
               "micro:bit model's flash is an emulated array, so treat these as "
               "link-model figures. `text`/`data`/`bss` are `uECC.o` alone; `max single "
               "frame` is the largest frame reported by `-fstack-usage` for one function, "
               "which is **not** a call-chain peak and must not be read as the stack "
               "requirement.")
    out.append("")
    out.append("| revision | board | curve | opt | ELF code | ELF static RAM | uECC text | "
               "uECC data | uECC bss | max single frame | frame owner |")
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in sizes:
        out.append("| `%s` | %s | %s | %s | %s | %s | %s | %s | %s | %s | `%s` |" % (
            row["revision"], row["board"], row["curve"], opt_label(row),
            _fmt(row.get("elf_code_bytes")), _fmt(row.get("elf_static_ram_bytes")),
            _fmt(row["uecc_text"]), _fmt(row["uecc_data"]), _fmt(row["uecc_bss"]),
            _fmt(row["uecc_max_frame"]), row["uecc_max_frame_function"] or "-"))
    out.append("")

    measured_peak = [r for r in summary
                     if _num(r.get("stack_peak_max")) is not None
                     and _num(r.get("stack_peak_max")) >= 0
                     and r.get("ok") is True]
    if measured_peak:
        peak_units = sorted({r.get("stack_peak_units") for r in measured_peak
                             if r.get("stack_peak_units")})
        out.append("### Firmware-measured simulated stack high-water")
        out.append("")
        out.append("Paint/scan high-water measured by the firmware for the benchmarked call, "
                   "in the unit it reports (_%s_). Only measurements whose self-checks "
                   "passed are listed: the firmware paints a sentinel below the harness "
                   "baseline stack pointer, verifies the sentinel is readable at both "
                   "ends of the window before the call, and refuses to certify the "
                   "result otherwise. A harness/report path dipping below the baseline "
                   "gap would overstate the figure (fail-safe); a paint that silently "
                   "no-ops would understate it, which is why the self-check is "
                   "mandatory. This is a dynamic figure for the observed path, not a "
                   "static frame size and not an upper bound over every path. It is "
                   "not the same as the `-fstack-usage` value above."
                   % (" / ".join(peak_units) if peak_units
                      else "not declared by the firmware"))
        out.append("")
        out.append("| board | curve | opt | operation | revision | high-water |")
        out.append("| --- | --- | --- | --- | --- | --- |")
        for row in measured_peak:
            out.append("| %s | %s | %s | `%s` | `%s` | %s %s |" % (
                row["board"], row["curve"], opt_label(row), row["op"], row["revision"],
                _fmt(row["stack_peak_max"]), row.get("stack_peak_units") or ""))
        out.append("")

    out.append("### Correctness-only checks (excluded from every ratio)")
    out.append("")
    out.append("The firmware also emits `compute_public_d1` (private key `d=1` must yield the "
               "generator point) and `verify_negative` (a tampered signature must be "
               "rejected). Both are declared `perf_eligible=false`; their timings, where "
               "present at all, are not performance evidence.")
    out.append("")
    if extras:
        out.append("| board | curve | opt | check | revision | result | ret | observed runs |")
        out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for row in extras:
            result = "pass" if str(row.get("ok")) == "True" else "**fail**"
            out.append("| %s | %s | %s | `%s` | `%s` | %s | `%s` | %s |" % (
                row["board"], row["curve"], opt_label(row), row["op"], row["revision"],
                result, row.get("ret") or "-", row.get("observed_runs")))
    else:
        out.append("No correctness-only records were emitted by the firmware.")
    out.append("")

    plugin_rows = {}
    for run in runs:
        metrics = run.get("plugin") or {}
        if not metrics:
            continue
        key = (run["board"], run["curve"], run["opt"], run["revision"])
        plugin_rows.setdefault(key, []).append(metrics)
    if plugin_rows:
        out.append("### Auxiliary: whole-program retired instructions (optional plugin)")
        out.append("")
        out.append("Counted by an optional QEMU TCG plugin. This is a **whole-program** "
                   "diagnostic covering the entire firmware run, not a per-operation "
                   "instruction count, and it is not the headline metric -- the headline "
                   "metric is the SysTick tick count above. `region` counts from this "
                   "plugin are only meaningful for a leaf function with an exactly pinned "
                   "address range, so they are not reported per operation here.")
        out.append("")
        out.append("| board | curve | opt | revision | instruction median | runs |")
        out.append("| --- | --- | --- | --- | --- | --- |")
        for key in sorted(plugin_rows):
            totals = [m.get("total") for m in plugin_rows[key]
                      if isinstance(m.get("total"), (int, float))]
            out.append("| %s | %s | -%s | `%s` | %s | %d |" % (
                key[0], key[1], key[2], key[3],
                _fmt(statistics.median(totals)) if totals else "-", len(plugin_rows[key])))
        out.append("")

    out.append("### Repeat consistency")
    out.append("")
    inconsistent = [c for c in consistency if not c["consistent"]]
    if inconsistent:
        out.append("Independent QEMU processes produced structurally different output for:")
        out.append("")
        for item in inconsistent:
            out.append("- `%s` / `%s` / -%s / `%s`: %d distinct signatures across %d runs"
                       % (item["board"], item["curve"], item["opt"], item["revision"],
                          len(item["signatures"]), item["runs"]))
    else:
        out.append("All %d board/curve/opt/revision groups produced structurally identical "
                   "output across their independent QEMU processes." % len(consistency))
    out.append("")
    numeric = [(c, op_name, data) for c in consistency
               for op_name, data in (c.get("per_op_numeric") or {}).items()]
    if numeric:
        exact = all(data["exact_match"] for _, _, data in numeric)
        deviations = [data["max_deviation"] for _, _, data in numeric
                      if data["max_deviation"] is not None]
        if exact:
            out.append("All %d operation groups reproduced byte-identical tick samples across "
                       "their independent processes (same ELF, same fixture, deterministic "
                       "`-icount`)." % len(numeric))
        else:
            out.append("At least one operation group did **not** reproduce identical tick "
                       "samples across independent processes (largest deviation %s ticks). "
                       "Each such group is listed as a failure below; its median is not "
                       "used." % (max(deviations) if deviations else "n/a"))
        out.append("")

    out.append("### Cases that did not succeed")
    out.append("")
    # The claim below must hold for the summary table as well as for failures.csv:
    # a row without a usable measurement is itself a case that did not succeed.
    incomplete_rows = [r for r in summary
                       if str(r.get("ok")) != "True"
                       or _num(r.get("ticks_median")) is None]
    if failures:
        expected_edge = [f for f in failures
                         if f["op"] in NON_PERF_OPS
                         and "correctness-only check" in f["reason"]]
        material = [f for f in failures if f not in expected_edge]
        # Count logical failing cases (a case is one cell+operation, repeats
        # collapsed) separately from the number of reason rows, because one case
        # can carry several reasons, and report how many QEMU processes those
        # cases came from.
        edge_cases = {(f["board"], f["curve"], f["opt"], f["revision"], f["op"])
                      for f in expected_edge}
        material_cases = {(f["board"], f["curve"], f["opt"], f["revision"], f["op"])
                          for f in material}
        iterations = matrix.get("iterations")
        edge_run_count = material_run_count = 0
        for run in runs:
            problems = run_problems(run, run["board"], iterations, run["curve"])
            ops = {name for name, _ in problems}
            if not ops:
                continue
            if ops <= set(NON_PERF_OPS):
                edge_run_count += 1
            else:
                material_run_count += 1
        exit_counts = {}
        for run in runs:
            exit_counts[run.get("exit_code")] = exit_counts.get(run.get("exit_code"), 0) + 1
        out.append("These cases are reported as failures and are **excluded** from every ratio "
                   "above; a failing or unmeasured case is never treated as a fast result.")
        out.append("")
        out.append("Counting: %d failing case(s) and %d failing correctness-only check(s), "
                   "where a case is one board/curve/revision/operation with its repeats "
                   "collapsed; those came from %d and %d independent QEMU process(es). "
                   "`failures.csv` holds %d reason row(s) because one case can carry "
                   "several reasons."
                   % (len(material_cases), len(edge_cases), material_run_count,
                      edge_run_count, len(failures)))
        out.append("")
        out.append("QEMU process exit statuses in this matrix: %s. A non-zero script "
                   "exit status means the runner found at least one case that did not "
                   "succeed; it is not a QEMU process failure and it does not mean the "
                   "measured performance rows failed."
                   % ", ".join("%s x%d" % (code, count)
                              for code, count in sorted(exit_counts.items(),
                                                        key=lambda kv: (kv[0] is None,
                                                                        kv[0]))))
        out.append("")
        if material:
            out.append("Failures of the measured pipeline (%d):" % len(material))
            out.append("")
            out.append("| revision | board | curve | opt | operation | reason |")
            out.append("| --- | --- | --- | --- | --- | --- |")
            for row in material:
                out.append("| `%s` | %s | %s | -%s | `%s` | %s |" % (
                    row["revision"], row["board"], row["curve"], row["opt"],
                    row["op"] or "-", row["reason"]))
            out.append("")
        if expected_edge:
            out.append("Correctness-only checks that did not pass (%d). These are the "
                       "`compute_public_d1` / `verify_negative` guards; a failure here is "
                       "a correctness finding, not a performance result, and the "
                       "fixture never generates its expectations from uECC itself."
                       % len(expected_edge))
            out.append("")
            out.append("| revision | board | curve | opt | operation | reason |")
            out.append("| --- | --- | --- | --- | --- | --- |")
            for row in expected_edge:
                out.append("| `%s` | %s | %s | -%s | `%s` | %s |" % (
                    row["revision"], row["board"], row["curve"], row["opt"],
                    row["op"] or "-", row["reason"]))
            out.append("")
    if incomplete_rows:
        out.append("Operations without a usable measurement (no ratio is defined for them):")
        out.append("")
        out.append("| board | curve | opt | operation | revision | ok | runs usable/expected |")
        out.append("| --- | --- | --- | --- | --- | --- | --- |")
        for row in incomplete_rows:
            out.append("| %s | %s | -%s | `%s` | `%s` | %s | %s/%s |" % (
                row["board"], row["curve"], row["opt"], row["op"], row["revision"],
                row.get("ok"), row.get("runs_usable"), row.get("runs")))
        out.append("")
    if not failures and not incomplete_rows and summary:
        out.append("None: every requested operation in every requested combination produced a "
                   "usable measurement, all repeats agreed exactly, and every run exited with "
                   "a status consistent with its reported operations.")
    elif not summary:
        out.append("No results were produced at all; nothing in this report is evidence of "
                   "anything.")
    out.append("")

    dest.write_text("\n".join(out))


if __name__ == "__main__":
    sys.exit(main())
