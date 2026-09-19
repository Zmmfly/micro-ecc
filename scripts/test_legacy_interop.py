#!/usr/bin/env python3
"""Persistent cross-version interoperability regression for micro-ecc.

Compares the current working tree against the pinned original revision
541b3a78026420a3e369c4c9281c396b5e531113 (docs/legacy-interoperability.md).  Each
implementation is compiled from its own sources, its own headers, identical flags
and the thin forwarding bridge scripts/legacy_interop_bridge.c into its own shared
object; the two libraries exchange only canonical big-endian public byte buffers
through ctypes/RTLD_LOCAL while every uECC_* symbol stays hidden inside its module.

Default:  python3 scripts/test_legacy_interop.py             # 6 objects, 9 workers
Quick:    python3 scripts/test_legacy_interop.py --quick      # word4 legacy -> word4 current
Offline:  python3 scripts/test_legacy_interop.py --legacy-dir /old/checkout

A worker counts as passed only when its process exits 0, it produced result JSON,
that JSON reports status "pass" for the launched spec id and object hashes, it
covered every expected curve/case cell with positive check counts and zero failures,
and it confirmed exactly the documented limitations.  The parent re-validates all of
that itself, rather than accepting a stale or incomplete report on exit code alone. The two
documented limitations of the original revision must reproduce.  Deterministic
signatures must repeat per implementation and verify mutually; byte identity between
the revisions is NOT required, so randomized and deterministic byte comparisons are
reported separately from the pass/fail gates.

Scope: canonical big-endian buffers on a POSIX host with GCC/Clang.  This is not
complete unconditional compatibility, and host word-size runs are not physical
MCU/AVR/MSVC validation.  The test RNG is reproducible scaffolding, not a production
RNG: it lives in Python (hashlib counter / native-word fixed-7) and is installed
through lbridge_set_rng -> uECC_set_rng, so the C bridge stays a pure forwarder.
"""

import argparse, collections, concurrent.futures, ctypes, datetime, hashlib
import importlib.util, json, math, os, platform, re, shutil, signal, subprocess, sys, time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LEGACY_COMMIT = "541b3a78026420a3e369c4c9281c396b5e531113"
LEGACY_COMMIT_SHORT = LEGACY_COMMIT[:7]
MANIFEST_PATH = REPO_ROOT / "test" / "fixtures" / "legacy_interop" / "original.sha256"
ORACLE_PATH = REPO_ROOT / "bench" / "qemu" / "gen_vectors.py"
BRIDGE_PATH = REPO_ROOT / "scripts" / "legacy_interop_bridge.c"
DOC_PATH = "docs/legacy-interoperability.md"
CURVE_NAMES = {1: "secp160r1", 2: "secp192r1", 3: "secp224r1", 4: "secp256r1", 5: "secp256k1"}
CASE_IDS = ("sha256", "zero32", "n_representative")
HASH_SIZE, DEFAULT_TIMEOUT_S, DEFAULT_JOBS = 32, 300.0, 4
DEFAULT_WORD_SIZES = (1, 4, 8)

#: Same whitelist as scripts/bench_qemu.py: root-level sources needed to build uECC.c.
SOURCE_WHITELIST = ("uECC.c", "uECC.h", "uECC_vli.h", "types.h", "curve-specific.inc",
                    "platform-specific.inc", "asm_arm.inc", "asm_arm_mult_square.inc",
                    "asm_arm_mult_square_umaal.inc", "asm_avr.inc", "asm_avr_mult_square.inc")
REQUIRED_SOURCES = SOURCE_WHITELIST[:6]

#: Identical on both sides: portable C, packed big-endian public API, no VLI API.
COMMON_FLAGS = ("-std=c99", "-O2", "-fPIC", "-shared", "-fvisibility=hidden",
                "-DuECC_PLATFORM=0", "-DuECC_ENABLE_VLI_API=0",
                "-DuECC_VLI_NATIVE_LITTLE_ENDIAN=0")
#: Only these tokens may differ between the two implementations.
ROLE_FLAGS = ("-DuECC_WORD_SIZE=", "-DLBRIDGE_IMPL_TAG=")

#: Documented limitations of the pinned original revision; each must reproduce.
EXPECTED_LIMITATION_NAMES = frozenset(
    ["legacy_d1/legacy_not_generator/%s" % n for n in CURVE_NAMES.values()] +
    ["legacy_p256_k7/legacy_verify_rejects"])
#: A worker reporting fewer checks than this is treated as a broken harness.
MIN_CHECKS_PER_WORKER = 100

COMPATIBILITY_LIMITATIONS = (
    "Canonical uECC_VLI_NATIVE_LITTLE_ENDIAN=0 big-endian public buffers only.",
    "No claim about native little-endian buffers, padded/unaligned buffers, or RFC 6979 byte "
    "identity between revisions.",
    "Deterministic signature bytes may differ between the revisions; only mutual verification and "
    "per-implementation repeatability are required.",
    "POSIX host with GCC/Clang, uECC_PLATFORM=0 portable C, uECC_ENABLE_VLI_API=0.",
    "No physical MCU/AVR/MSVC evidence: host word-size builds are not hardware validation.",
    "The test RNG is reproducible scaffolding, not a production RNG.",
)
NEGATIVE_CONTROL_NOTE = (
    "r=0/s=0 are checked on every curve.  Where a component can encode the order, "
    "r=n and s=n are added.  secp160r1 encodes 20-byte components for a 161-bit order, so "
    "no 20-byte value can reach n; instead r=2^160-1 is used, which is >= p and is therefore "
    "unconditionally invalid for a candidate r (x < p <= r < n).  A same-sized s is not "
    "intrinsically invalid and is deliberately not used as a control.  Every non-zero "
    "component control is additionally proven invalid by the independent oracle.")
TAG_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_OUT_DIR = [None]

U8P = ctypes.POINTER(ctypes.c_uint8)
RNG_FUNC = ctypes.CFUNCTYPE(ctypes.c_int, U8P, ctypes.c_uint)
HASH_INIT_FUNC = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
HASH_UPDATE_FUNC = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
HASH_FINISH_FUNC = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
U, I, V = ctypes.c_uint, ctypes.c_int, ctypes.c_void_p
#: name -> (restype, argtypes) for every bridge entry point.
SIGNATURES = {
    "lbridge_impl_tag": (ctypes.c_char_p, ()), "lbridge_bridge_abi": (U, ()),
    "lbridge_word_size": (U, ()), "lbridge_native_little_endian": (U, ()),
    "lbridge_platform": (U, ()), "lbridge_vli_api": (U, ()),
    "lbridge_support_compressed": (U, ()), "lbridge_curve_count": (U, ()),
    "lbridge_hashcontext_sizeof": (U, ()), "lbridge_hashcontext_offsetof": (U, (U,)),
    "lbridge_set_rng": (I, (RNG_FUNC,)), "lbridge_get_rng": (V, ()),
    "lbridge_public_key_size": (I, (I,)), "lbridge_private_key_size": (I, (I,)),
    "lbridge_curve_bytes": (I, (I,)), "lbridge_compute_public": (I, (I, U8P, U8P)),
    "lbridge_make_key": (I, (I, U8P, U8P)), "lbridge_shared_secret": (I, (I, U8P, U8P, U8P)),
    "lbridge_valid_public_key": (I, (I, U8P)), "lbridge_sign": (I, (I, U8P, U8P, U, U8P)),
    "lbridge_sign_deterministic": (I, (I, U8P, U8P, U, V, U8P)),
    "lbridge_verify": (I, (I, U8P, U8P, U, U8P)), "lbridge_compress": (None, (I, U8P, U8P)),
    "lbridge_decompress": (None, (I, U8P, U8P)),
}


class InfraError(Exception):
    """Setup or environment problem: never reported as a library result."""

def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()

def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()

def run_bytes(args, cwd=None, timeout=120):
    """Bound setup commands too; terminate a stalled compiler's process group."""
    with subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, start_new_session=True) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise InfraError("setup command timed out after %ss: %r" % (timeout, args))
        return proc.returncode, out, err

def run(args, cwd=None):
    code, out, err = run_bytes(args, cwd=cwd)
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

def git_bytes(args):
    try:
        code, out, err = run_bytes(["git"] + args, cwd=REPO_ROOT, timeout=30)
    except OSError as exc:
        raise InfraError("git is not available (%s); the pinned original must be supplied with "
                         "--legacy-dir when git cannot be used" % exc)
    if code != 0:
        raise InfraError("git %s failed: %s" % (" ".join(args),
                                                err.decode("utf-8", "replace").strip()))
    return out

def derive_seed(label):
    digest = hashlib.sha256(label.encode("utf-8")).digest()
    return int.from_bytes(digest[0:4], "big"), int.from_bytes(digest[4:8], "big")

def counter_stream(lo, hi, size):
    """Independent re-derivation of the test RNG's SHA-256 counter stream."""
    return b"".join(hashlib.sha256(hi.to_bytes(4, "big") + lo.to_bytes(4, "big") +
                                   i.to_bytes(8, "big")).digest()
                    for i in range((size + 31) // 32))[:size]


def native_scalar_bytes(num_bits, word):
    """Bytes an implementation must request for a nonce below a num_bits order.

    uECC rounds the bit count up to whole native words (BITS_TO_WORDS), so this is
    derived from the module's own word size rather than from 32-bit words.
    """
    return ((num_bits + 8 * word - 1) // (8 * word)) * word
# --------------------------------------------------------------------------- #
# Independent reference oracle (pure-Python affine arithmetic, unmodified)
# --------------------------------------------------------------------------- #

class Oracle:
    REQUIRED = ("CURVES", "padd", "pmul", "pinv", "msg_repr", "ecdsa_verify_independent",
                "point_be", "x_be", "is_on_curve")

    def __init__(self, path):
        path = Path(path)
        if not path.is_file():
            raise InfraError("reference oracle %s is missing" % path)
        spec = importlib.util.spec_from_file_location("legacy_interop_gen_vectors", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        missing = [name for name in self.REQUIRED if not hasattr(module, name)]
        if missing:
            raise InfraError("reference oracle %s lacks %s" % (path, ", ".join(missing)))
        self.mod = module
        self.curves = {curve.id: curve for curve in module.CURVES}
        if sorted(self.curves) != sorted(CURVE_NAMES):
            raise InfraError("reference oracle curve ids are not 1..5")
        for cid, name in CURVE_NAMES.items():
            if self.curves[cid].name != name:
                raise InfraError("reference oracle curve %d is %s, expected %s"
                                 % (cid, self.curves[cid].name, name))

    def curve(self, cid):
        return self.curves[cid]

    def point(self, scalar, cid):
        return self.mod.pmul(scalar, self.curve(cid).g, self.curve(cid))

    def point_bytes(self, scalar, cid):
        return self.mod.point_be(self.point(scalar, cid), self.curve(cid))

    def x_bytes(self, scalar, cid):
        return self.mod.x_be(self.point(scalar, cid), self.curve(cid))

    def private_key(self, cid, label):
        """Dense SHA-256-derived scalar in [2, n-1]; never filtered or retried."""
        curve = self.curve(cid)
        key = 2 + int.from_bytes(hashlib.sha256(label.encode("utf-8")).digest(), "big") \
            % (curve.n - 2)
        if not 1 < key < curve.n:
            raise InfraError("derived private key out of range for curve %d" % cid)
        return key

    def encode_private(self, scalar, cid):
        return scalar.to_bytes(self.curve(cid).num_n_bytes, "big")

    def case_hash(self, cid, case_id):
        curve = self.curve(cid)
        if case_id == "sha256":
            return hashlib.sha256(("legacy-interop/hash/%d" % cid).encode("ascii")).digest()
        if case_id == "zero32":
            return bytes(32)
        if case_id == "n_representative":
            return (curve.n << (256 - curve.num_n_bits)).to_bytes(32, "big")
        raise InfraError("unknown case id %r" % case_id)

    def verify_independent(self, message_hash, r, s, point, cid):
        curve = self.curve(cid)
        return self.mod.ecdsa_verify_independent(self.mod.msg_repr(message_hash, curve),
                                                 r, s, point, curve)
Cell = collections.namedtuple("Cell", "cid name curve key point private case_id hash")


def cells(oracle, spec):
    """Every (curve, case) byte-level cell exercised in the normal suite."""
    for cid in sorted(CURVE_NAMES):
        for case_id in spec["case_ids"]:
            key = oracle.private_key(cid, "key/%s/%s" % (CURVE_NAMES[cid], case_id))
            yield Cell(cid, CURVE_NAMES[cid], oracle.curve(cid), key, oracle.point(key, cid),
                       oracle.encode_private(key, cid), case_id, oracle.case_hash(cid, case_id))

def expected_cells(case_ids):
    return sorted("%s/%s" % (name, case_id) for name in CURVE_NAMES.values()
                  for case_id in case_ids)
# --------------------------------------------------------------------------- #
# Red-zoned buffers
# --------------------------------------------------------------------------- #

class Zone:
    """Payload with 32-byte canary zones on both sides.
    Output buffers detect writes outside the advertised length; input buffers also
    detect any modification of the payload itself.
    """
    LEAD = TRAIL = 32

    def __init__(self, size, initial=None):
        if initial is not None and len(initial) != size:
            raise InfraError("initial payload has the wrong length")
        self.size = size
        self._buffer = (ctypes.c_uint8 * (self.LEAD + size + self.TRAIL))()
        ctypes.memset(self._buffer, 0xA5, self.LEAD)
        ctypes.memset(ctypes.byref(self._buffer, self.LEAD), 0x00, size)
        ctypes.memset(ctypes.byref(self._buffer, self.LEAD + size), 0x5A, self.TRAIL)
        self._initial = bytes(initial) if initial is not None else None
        if self._initial is not None:
            ctypes.memmove(ctypes.byref(self._buffer, self.LEAD), self._initial, size)
    @property

    def ptr(self):
        return ctypes.cast(ctypes.byref(self._buffer, self.LEAD), U8P)

    def bytes(self):
        return ctypes.string_at(ctypes.byref(self._buffer, self.LEAD), self.size)

    def problem(self):
        lead = ctypes.string_at(self._buffer, self.LEAD)
        trail = ctypes.string_at(ctypes.byref(self._buffer, self.LEAD + self.size), self.TRAIL)
        if lead != b"\xa5" * self.LEAD:
            return "leading red zone overwritten (%s)" % lead.hex()
        if trail != b"\x5a" * self.TRAIL:
            return "trailing red zone overwritten (%s)" % trail.hex()
        if self._initial is not None and self.bytes() != self._initial:
            return "input buffer modified by the library"
        return None
# --------------------------------------------------------------------------- #
# Test-only reproducible RNG (Python callback, one instance per implementation)
# --------------------------------------------------------------------------- #

class TestRng:
    """Reproducible RNG installed into one module through uECC_set_rng.
    NOT a production RNG: "stream" is SHA-256(seed || block counter) from hashlib and
    "fixed7" emits 7 in the FIRST native word and zero elsewhere (a nonce of exactly 7
    in the native-word representation the API consumes, independent of host byte
    order).  Exceptions inside the callback are captured, never swallowed by ctypes.
    """

    def __init__(self, label, word):
        self.label, self.word = label, word
        self.mode, self.seed = "off", (0, 0)
        self.calls, self.sizes, self.errors = 0, [], []
        self._index, self._block, self._pos = 0, b"", 0
        self._callback = RNG_FUNC(self._invoke)
    @property

    def callback(self):
        return self._callback
    @property

    def pointer(self):
        return ctypes.cast(self._callback, ctypes.c_void_p).value

    def configure(self, mode, lo=0, hi=0):
        """Select a mode and reset every per-call counter (repeatability relies on it)."""
        if mode not in ("off", "stream", "fixed7"):
            raise InfraError("unknown RNG mode %r" % mode)
        self.mode, self.seed = mode, (lo, hi)
        self.calls, self.sizes, self.errors = 0, [], []
        self._index, self._block, self._pos = 0, b"", 0

    def stream_bytes(self, size):
        out = bytearray()
        while len(out) < size:
            if self._pos >= len(self._block):
                lo, hi = self.seed
                self._block = hashlib.sha256(hi.to_bytes(4, "big") + lo.to_bytes(4, "big") +
                                             self._index.to_bytes(8, "big")).digest()
                self._index += 1
                self._pos = 0
            take = min(size - len(out), 32 - self._pos)
            out += self._block[self._pos:self._pos + take]
            self._pos += take
        return bytes(out)

    def fixed7_bytes(self, size):
        if size < self.word:
            return bytes(size)  # cannot place a whole native word
        return (7).to_bytes(self.word, sys.byteorder) + bytes(size - self.word)

    def _invoke(self, dest, size):
        try:
            self.calls += 1
            self.sizes.append(int(size))
            if self.mode == "stream":
                data = self.stream_bytes(int(size))
            elif self.mode == "fixed7":
                data = self.fixed7_bytes(int(size))
            else:
                return 0
            ctypes.memmove(dest, data, int(size))
            return 1
        except Exception as exc:  # captured, never silently ignored
            self.errors.append("%s: %s" % (type(exc).__name__, exc))
            return 0
# --------------------------------------------------------------------------- #
# Python SHA-256 hash context for uECC_sign_deterministic
# --------------------------------------------------------------------------- #

class HashContextStruct(ctypes.Structure):
    _fields_ = [("init_hash", V), ("update_hash", V), ("finish_hash", V),
                ("block_size", U), ("result_size", U), ("tmp", V)]

class Sha256HashContext:
    """SHA-256 callbacks (block 64, result 32, tmp 128) for one signing call."""
    BLOCK, RESULT = 64, 32

    def __init__(self):
        self.states, self.errors = {}, []
        self.calls, self.pointers = collections.Counter(), set()
        self._tmp = (ctypes.c_uint8 * (2 * self.RESULT + self.BLOCK))()
        self._init_cb = HASH_INIT_FUNC(self._init)
        self._update_cb = HASH_UPDATE_FUNC(self._update)
        self._finish_cb = HASH_FINISH_FUNC(self._finish)
        self.struct = HashContextStruct(ctypes.cast(self._init_cb, V).value,
                                        ctypes.cast(self._update_cb, V).value,
                                        ctypes.cast(self._finish_cb, V).value,
                                        self.BLOCK, self.RESULT, ctypes.cast(self._tmp, V).value)
        self.address = ctypes.cast(ctypes.byref(self.struct), V).value
    @property

    def ptr(self):
        return ctypes.cast(ctypes.byref(self.struct), V)

    def _guard(self, name, context, body):
        try:
            self.calls[name] += 1
            self.pointers.add(int(context))
            body()
        except Exception as exc:  # captured, never silently ignored
            self.errors.append("%s: %s" % (type(exc).__name__, exc))

    def _init(self, context):
        self._guard("init", context,
                    lambda: self.states.__setitem__(int(context), hashlib.sha256()))

    def _update(self, context, message, size):
        self._guard("update", context,
                    lambda: self.states[int(context)].update(ctypes.string_at(message, size)))

    def _finish(self, context, result):
        self._guard("finish", context,
                    lambda: ctypes.memmove(result, self.states[int(context)].digest(),
                                           self.RESULT))

    def problem(self):
        """None when the library used this context correctly, else a message."""
        if self.errors:
            return "python callback exception(s): %s" % "; ".join(self.errors)
        if self.pointers != {self.address}:
            return "library did not use the supplied hash context pointer"
        if not all(self.calls[name] for name in ("init", "update", "finish")):
            return "hash callbacks not fully exercised: %s" % dict(self.calls)
        return None
# --------------------------------------------------------------------------- #
# One compiled implementation and the check recorder
# --------------------------------------------------------------------------- #

class Impl:
    """One revision's shared object, loaded with RTLD_LOCAL."""

    def __init__(self, path, label, word):
        self.path, self.label, self.word = os.path.realpath(path), label, word
        self.lib = ctypes.CDLL(self.path, mode=ctypes.RTLD_LOCAL)
        self.rng = TestRng(label, word)
        for name, (restype, argtypes) in SIGNATURES.items():
            function = getattr(self.lib, name)
            function.restype, function.argtypes = restype, argtypes
            setattr(self, name, function)
        self.tag = self.lbridge_impl_tag().decode("ascii")

    def use_rng(self, mode, lo=0, hi=0):
        """Install this module's own callback (NULL when off); returns the callback."""
        self.rng.configure(mode, lo, hi)
        if mode == "off":
            self.lbridge_set_rng(RNG_FUNC())  # empty CFUNCTYPE instance == NULL
            return None
        if not self.lbridge_set_rng(self.rng.callback):
            raise InfraError("%s rejected its RNG callback" % self.label)
        return self.rng

    def hashcontext_layout(self):
        return (self.lbridge_hashcontext_sizeof(),
                [self.lbridge_hashcontext_offsetof(field) for field in range(6)])

class Recorder:
    """Collects checks; an unexpected failure always fails the surrounding unit."""

    def __init__(self, spec):
        self.spec = spec
        self.failures, self.limitations, self.byte_comparisons = [], [], []
        self.cells, self.counts = set(), collections.Counter()

    def check(self, name, condition, detail=None):
        if condition:
            self.counts[name + "/pass"] += 1
            return True
        self.failures.append({"check": name,
                              "detail": detail if isinstance(detail, str) else repr(detail)})
        self.counts[name + "/fail"] += 1
        return False

    def check_zones(self, name, *zones):
        problems = [problem for problem in (zone.problem() for zone in zones) if problem]
        return self.check(name, not problems, "; ".join(problems))

    def expect_limitation(self, name, confirmed, detail):
        if name not in EXPECTED_LIMITATION_NAMES:
            return self.check(name, False, ("unexpected limitation name", name))
        if not confirmed:
            return self.check(name, False, ("documented legacy limitation did not reproduce",
                                            detail))
        self.limitations.append({"name": name,
                                 "detail": detail if isinstance(detail, str) else repr(detail)})
        self.counts["expected_legacy_limitation/confirmed"] += 1
        return True

    def compare_bytes(self, kind, name, same):
        """Informational byte comparison, never a pass/fail gate."""
        self.byte_comparisons.append({"kind": kind, "name": name, "same": bool(same)})
# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

def check_identity(rec, legacy, current, spec, oracle):
    """Provenance, flags, ctypes/ABI agreement, sizes and oracle soundness."""
    rec.check("module/abi_version",
              legacy.lbridge_bridge_abi() == 1 and current.lbridge_bridge_abi() == 1,
              "bridge ABI mismatch")
    rec.check("module/distinct_modules",
              legacy.tag != current.tag and legacy.path != current.path,
              ("tag", legacy.tag, current.tag, "path", legacy.path, current.path))
    rec.check("module/tag_matches_source",
              legacy.tag == spec["legacy_tag"] and current.tag == spec["current_tag"],
              ("tag", legacy.tag, current.tag))
    for label, impl, word in (("legacy", legacy, spec["legacy_word"]),
                              ("current", current, spec["current_word"])):
        rec.check("module/%s/flags" % label,
                  impl.lbridge_word_size() == word and impl.lbridge_native_little_endian() == 0 and
                  impl.lbridge_vli_api() == 0 and impl.lbridge_platform() == 0 and
                  impl.lbridge_support_compressed() == 1 and impl.lbridge_curve_count() == 5,
                  ("word", impl.lbridge_word_size(), word, "platform", impl.lbridge_platform(),
                   "vli_api", impl.lbridge_vli_api(), "native_le",
                   impl.lbridge_native_little_endian(), "compressed",
                   impl.lbridge_support_compressed(), "curves", impl.lbridge_curve_count()))
    expected_layout = (ctypes.sizeof(HashContextStruct),
                       [getattr(HashContextStruct, name).offset
                        for name, _ in HashContextStruct._fields_])
    for label, impl in (("legacy", legacy), ("current", current)):
        rec.check("abi/%s/hashcontext_layout" % label,
                  impl.hashcontext_layout() == expected_layout,
                  (impl.hashcontext_layout(), expected_layout))
    for cid in sorted(CURVE_NAMES):
        curve = oracle.curve(cid)
        rec.check("sizes/%s" % CURVE_NAMES[cid],
                  legacy.lbridge_public_key_size(cid) == current.lbridge_public_key_size(cid) ==
                  2 * curve.num_bytes and
                  legacy.lbridge_private_key_size(cid) ==
                  current.lbridge_private_key_size(cid) == curve.num_n_bytes and
                  legacy.lbridge_curve_bytes(cid) == current.lbridge_curve_bytes(cid) ==
                  curve.num_bytes,
                  ("public", legacy.lbridge_public_key_size(cid),
                   current.lbridge_public_key_size(cid), "private",
                   legacy.lbridge_private_key_size(cid), current.lbridge_private_key_size(cid),
                   "curve bytes", legacy.lbridge_curve_bytes(cid),
                   current.lbridge_curve_bytes(cid), "expected", 2 * curve.num_bytes,
                   curve.num_n_bytes, curve.num_bytes))
    for cid in sorted(CURVE_NAMES):
        name, curve = CURVE_NAMES[cid], oracle.curve(cid)
        rec.check("oracle/%s/generator_on_curve" % name,
                  oracle.mod.is_on_curve(curve.g, curve), "generator not on curve")
        rec.check("oracle/%s/order_times_generator_is_infinity" % name,
                  oracle.point(curve.n, cid) is None, "n*G is not the point at infinity")
        key = oracle.private_key(cid, "oracle/%s" % name)
        nonce = oracle.private_key(cid, "oracle-nonce/%s" % name)
        message_hash = oracle.case_hash(cid, "sha256")
        e = oracle.mod.msg_repr(message_hash, curve)
        r = oracle.point(nonce, cid)[0] % curve.n
        s = (e + r * key) * pow(nonce, -1, curve.n) % curve.n
        rec.check("oracle/%s/ecdsa_roundtrip" % name,
                  r != 0 and s != 0 and
                  oracle.verify_independent(message_hash, r, s, oracle.point(key, cid), cid),
                  "oracle ecdsa roundtrip failed")
        rec.check("oracle/%s/hash_representative_below_order" % name, e < curve.n,
                  ("representative", e))

def check_rng(rec, legacy, current, spec):
    """Reproducible stream, native-word fixed7 semantics, per-module isolation."""
    lo, hi = spec["seed"]
    for impl in (legacy, current):
        impl.rng.configure("stream", lo, hi)
    rec.check("rng/stream_matches_hashlib",
              legacy.rng.stream_bytes(129) == counter_stream(lo, hi, 129) and
              current.rng.stream_bytes(129) == counter_stream(lo, hi, 129),
              "internal counter stream does not match a fresh hashlib derivation")
    for label, impl, word in (("legacy", legacy, legacy.word), ("current", current, current.word)):
        rec.check("rng/%s/fixed7_native_first_word" % label,
                  impl.rng.fixed7_bytes(40) == (7).to_bytes(word, sys.byteorder) + bytes(40 - word),
                  ("word", word, impl.rng.fixed7_bytes(40).hex()))
    for impl in (legacy, current):
        impl.use_rng("off")
    rec.check("rng/off_is_null",
              legacy.lbridge_get_rng() is None and current.lbridge_get_rng() is None,
              "uECC_get_rng is still non-NULL after disabling both modules")
    legacy.use_rng("stream", lo, hi)
    rec.check("rng/installed_pointer_matches_legacy",
              legacy.lbridge_get_rng() == legacy.rng.pointer, "legacy get_rng pointer mismatch")
    rec.check("rng/state_isolated_legacy", current.lbridge_get_rng() is None,
              "installing the RNG in the legacy module changed the current module")
    current.use_rng("stream", lo, hi)
    rec.check("rng/installed_pointer_matches_current",
              current.lbridge_get_rng() == current.rng.pointer,
              "current get_rng pointer mismatch")
    rec.check("rng/per_impl_counters",
              legacy.rng.calls == 0 and current.rng.calls == 0,
              ("call counters after reset", legacy.rng.calls, current.rng.calls))

def check_keys(rec, legacy, current, oracle, spec):
    """compute_public agreement vs the reference, invalid keys, make_key round trip."""
    for cell in cells(oracle, spec):
        rec.cells.add("%s/%s" % (cell.name, cell.case_id))
        reference = oracle.point_bytes(cell.key, cell.cid)
        private = Zone(len(cell.private), cell.private)
        public_legacy, public_current = Zone(2 * cell.curve.num_bytes), \
            Zone(2 * cell.curve.num_bytes)
        ret_legacy = legacy.lbridge_compute_public(cell.cid, private.ptr, public_legacy.ptr)
        ret_current = current.lbridge_compute_public(cell.cid, private.ptr, public_current.ptr)
        rec.check("compute_public/agreement/%s/%s" % (cell.name, cell.case_id),
                  ret_legacy == 1 and ret_current == 1 and
                  public_legacy.bytes() == public_current.bytes() == reference,
                  (ret_legacy, ret_current, public_legacy.bytes() == public_current.bytes(),
                   public_legacy.bytes() == reference))
        rec.check("compute_public/valid_public_key/%s/%s" % (cell.name, cell.case_id),
                  legacy.lbridge_valid_public_key(cell.cid, public_current.ptr) == 1 and
                  current.lbridge_valid_public_key(cell.cid, public_legacy.ptr) == 1,
                  "cross valid_public_key rejected a reference public key")
        rec.check_zones("compute_public/zones/%s/%s" % (cell.name, cell.case_id),
                        private, public_legacy, public_current)
    for cid in sorted(CURVE_NAMES):
        name, curve = CURVE_NAMES[cid], oracle.curve(cid)
        for label, scalar in (("zero", 0), ("order", curve.n)):
            zone = Zone(curve.num_n_bytes, oracle.encode_private(scalar, cid))
            out_legacy, out_current = Zone(2 * curve.num_bytes), Zone(2 * curve.num_bytes)
            ret_legacy = legacy.lbridge_compute_public(cid, zone.ptr, out_legacy.ptr)
            ret_current = current.lbridge_compute_public(cid, zone.ptr, out_current.ptr)
            rec.check("compute_public/reject_%s/%s" % (label, name),
                      ret_legacy == 0 and ret_current == 0, (ret_legacy, ret_current))
            rec.check_zones("compute_public/reject_%s_zones/%s" % (label, name), zone)
        for label, impl, peer in (("legacy", legacy, current), ("current", current, legacy)):
            lo, hi = derive_seed("make-key/%s/%s" % (name, label))
            impl.use_rng("stream", lo, hi)
            public, private = Zone(2 * curve.num_bytes), Zone(curve.num_n_bytes)
            ret = impl.lbridge_make_key(cid, public.ptr, private.ptr)
            key = int.from_bytes(private.bytes(), "big")
            peer_public, peer_input = Zone(2 * curve.num_bytes), \
                Zone(curve.num_n_bytes, private.bytes())
            peer_ret = peer.lbridge_compute_public(cid, peer_input.ptr, peer_public.ptr)
            reference = oracle.point_bytes(key, cid) if ret == 1 else b""
            rec.check("make_key/%s/%s" % (name, label),
                      ret == 1 and 0 < key < curve.n and peer_ret == 1 and impl.rng.calls > 0 and
                      peer_public.bytes() == public.bytes() == reference,
                      (ret, 0 < key < curve.n, peer_ret, peer_public.bytes() == public.bytes(),
                       public.bytes() == reference, impl.rng.calls))
            rec.check_zones("make_key/zones/%s/%s" % (name, label),
                            public, private, peer_input, peer_public)

def check_ecdh(rec, legacy, current, oracle):
    """old(private A, new public B) == new(private B, old public A) == reference."""
    for cid in sorted(CURVE_NAMES):
        name, curve = CURVE_NAMES[cid], oracle.curve(cid)
        key_a = oracle.private_key(cid, "ecdh/a/%s" % name)
        key_b = oracle.private_key(cid, "ecdh/b/%s" % name)
        reference = oracle.x_bytes((key_a * key_b) % curve.n, cid)
        public_a, public_b = Zone(2 * curve.num_bytes), Zone(2 * curve.num_bytes)
        private_a = Zone(curve.num_n_bytes, oracle.encode_private(key_a, cid))
        private_b = Zone(curve.num_n_bytes, oracle.encode_private(key_b, cid))
        ret_a = legacy.lbridge_compute_public(cid, private_a.ptr, public_a.ptr)
        ret_b = current.lbridge_compute_public(cid, private_b.ptr, public_b.ptr)
        rec.check("ecdh/peer_public_derived/%s" % name,
                  ret_a == 1 and ret_b == 1 and
                  public_a.bytes() == oracle.point_bytes(key_a, cid) and
                  public_b.bytes() == oracle.point_bytes(key_b, cid), (ret_a, ret_b))
        secret_legacy, secret_current = Zone(curve.num_bytes), Zone(curve.num_bytes)
        ret_legacy = legacy.lbridge_shared_secret(cid, public_b.ptr, private_a.ptr,
                                                  secret_legacy.ptr)
        ret_current = current.lbridge_shared_secret(cid, public_a.ptr, private_b.ptr,
                                                    secret_current.ptr)
        rec.check("ecdh/cross_agreement/%s" % name,
                  ret_legacy == 1 and ret_current == 1 and
                  secret_legacy.bytes() == secret_current.bytes() == reference,
                  (ret_legacy, ret_current, secret_legacy.bytes() == secret_current.bytes(),
                   secret_legacy.bytes() == reference))
        rec.check_zones("ecdh/zones/%s" % name, public_a, public_b, private_a, private_b,
                        secret_legacy, secret_current)

def check_sign(rec, legacy, current, oracle, spec, deterministic):
    """Sign in each module, verified by both, repeated per module.
    deterministic == False uses the reproducible test RNG; deterministic == True uses
    Python SHA-256 callbacks with the RNG disabled.  Both record the legacy/current
    byte comparison informationally instead of gating on it.
    """
    kind = "deterministic" if deterministic else "randomized"
    tag = "det" if deterministic else "random"
    for cell in cells(oracle, spec):
        rec.cells.add("%s/%s" % (cell.name, cell.case_id))
        private = Zone(len(cell.private), cell.private)
        message = Zone(HASH_SIZE, cell.hash)
        signatures = {}
        for signer, verifier in ((legacy, current), (current, legacy)):
            signature, repeat = Zone(2 * cell.curve.num_bytes), Zone(2 * cell.curve.num_bytes)
            if deterministic:
                signer.use_rng("off")  # RFC-6979-style derivation needs no RNG
                first, second = Sha256HashContext(), Sha256HashContext()
                ret = signer.lbridge_sign_deterministic(cell.cid, private.ptr, message.ptr,
                                                        HASH_SIZE, first.ptr, signature.ptr)
                ret_repeat = signer.lbridge_sign_deterministic(
                    cell.cid, private.ptr, message.ptr, HASH_SIZE, second.ptr, repeat.ptr)
                rec.check("sign_%s/callbacks/%s/%s/%s" % (tag, cell.name, cell.case_id,
                                                          signer.label),
                          first.problem() is None and second.problem() is None,
                          (first.problem(), second.problem()))
            else:
                lo, hi = derive_seed("sign-random/%s/%s/%s"
                                     % (cell.name, cell.case_id, signer.label))
                signer.use_rng("stream", lo, hi)
                ret = signer.lbridge_sign(cell.cid, private.ptr, message.ptr, HASH_SIZE,
                                          signature.ptr)
                calls = signer.rng.calls
                signer.use_rng("stream", lo, hi)  # reset: the repeat must be reproducible
                ret_repeat = signer.lbridge_sign(cell.cid, private.ptr, message.ptr, HASH_SIZE,
                                                 repeat.ptr)
                rec.check("sign_%s/rng_used/%s/%s/%s" % (tag, cell.name, cell.case_id,
                                                         signer.label),
                          calls > 0, ("rng calls", calls))
            signatures[signer.label] = signature.bytes()
            public = Zone(2 * cell.curve.num_bytes)
            peer_ret = verifier.lbridge_compute_public(cell.cid, private.ptr, public.ptr)
            self_verify = signer.lbridge_verify(cell.cid, public.ptr, message.ptr, HASH_SIZE,
                                                signature.ptr)
            peer_verify = verifier.lbridge_verify(cell.cid, public.ptr, message.ptr, HASH_SIZE,
                                                  signature.ptr)
            r = int.from_bytes(signature.bytes()[:cell.curve.num_bytes], "big")
            s = int.from_bytes(signature.bytes()[cell.curve.num_bytes:], "big")
            rec.check("sign_%s/cross_verify/%s/%s/%s" % (tag, cell.name, cell.case_id,
                                                         signer.label),
                      ret == 1 and peer_ret == 1 and self_verify == 1 and peer_verify == 1 and
                      oracle.verify_independent(cell.hash, r, s, cell.point, cell.cid) and
                      0 < r < cell.curve.n and 0 < s < cell.curve.n,
                      (ret, peer_ret, self_verify, peer_verify, 0 < r < cell.curve.n,
                       0 < s < cell.curve.n))
            rec.check("sign_%s/reproducible/%s/%s/%s" % (tag, cell.name, cell.case_id,
                                                         signer.label),
                      ret_repeat == 1 and repeat.bytes() == signature.bytes(),
                      ("repeat", ret_repeat, repeat.bytes() == signature.bytes()))
            rec.check_zones("sign_%s/zones/%s/%s/%s" % (tag, cell.name, cell.case_id,
                                                        signer.label),
                            private, message, signature, repeat, public)
        rec.compare_bytes(kind, "%s/%s" % (cell.name, cell.case_id),
                          signatures["legacy"] == signatures["current"])

def check_compressed(rec, legacy, current, oracle):
    for cid in sorted(CURVE_NAMES):
        name, curve = CURVE_NAMES[cid], oracle.curve(cid)
        public = oracle.point_bytes(oracle.private_key(cid, "compress/%s" % name), cid)
        public_zone = Zone(2 * curve.num_bytes, public)
        compressed_legacy, compressed_current = Zone(curve.num_bytes + 1), Zone(curve.num_bytes + 1)
        legacy.lbridge_compress(cid, public_zone.ptr, compressed_legacy.ptr)
        current.lbridge_compress(cid, public_zone.ptr, compressed_current.ptr)
        # Canonical big-endian: the parity flag is the low bit of the LAST y byte.
        expected = bytes([2 + (public[2 * curve.num_bytes - 1] & 1)]) + public[:curve.num_bytes]
        rec.check("compress/agreement/%s" % name,
                  compressed_legacy.bytes() == compressed_current.bytes() == expected,
                  (compressed_legacy.bytes().hex(), expected.hex()))
        back_legacy, back_current = Zone(2 * curve.num_bytes), Zone(2 * curve.num_bytes)
        legacy.lbridge_decompress(cid, compressed_current.ptr, back_legacy.ptr)
        current.lbridge_decompress(cid, compressed_legacy.ptr, back_current.ptr)
        rec.check("decompress/cross/%s" % name,
                  back_legacy.bytes() == back_current.bytes() == public,
                  (back_legacy.bytes().hex(), public.hex()))
        rec.check_zones("compress/zones/%s" % name, public_zone, compressed_legacy,
                        compressed_current, back_legacy, back_current)

def check_negative_verify(rec, legacy, current, oracle):
    """r = 0 / s = 0, plus a component control, must be rejected by both."""
    for cid in sorted(CURVE_NAMES):
        name, curve = CURVE_NAMES[cid], oracle.curve(cid)
        key = oracle.private_key(cid, "negative/%s" % name)
        private = Zone(curve.num_n_bytes, oracle.encode_private(key, cid))
        message_hash = oracle.case_hash(cid, "sha256")
        message, public = Zone(HASH_SIZE, message_hash), Zone(2 * curve.num_bytes)
        ret = current.lbridge_compute_public(cid, private.ptr, public.ptr)
        lo, hi = derive_seed("negative/%s" % name)
        current.use_rng("stream", lo, hi)
        signature = Zone(2 * curve.num_bytes)
        sign_ret = current.lbridge_sign(cid, private.ptr, message.ptr, HASH_SIZE, signature.ptr)
        r = int.from_bytes(signature.bytes()[:curve.num_bytes], "big")
        s = int.from_bytes(signature.bytes()[curve.num_bytes:], "big")
        rec.check("negative/baseline/%s" % name,
                  ret == 1 and sign_ret == 1 and
                  oracle.verify_independent(message_hash, r, s, oracle.point(key, cid), cid),
                  (ret, sign_ret))
        # Extra component control.  secp160r1 encodes 20-byte components for a 161-bit
        # order, so no 20-byte value can reach n.  r = 2^160 - 1 >= p is nevertheless
        # unconditionally invalid (a candidate r must satisfy r = x < p), while an s of
        # that size is not intrinsically invalid, so no s control is added there.
        controls = [("r_zero", 0, s), ("s_zero", r, 0), ("r_and_s_zero", 0, 0)]
        if curve.n >> (8 * curve.num_bytes):
            controls.append(("r_max_encodable_ge_p", (1 << (8 * curve.num_bytes)) - 1, s))
        else:
            controls += [("r_equals_order", curve.n, s), ("s_equals_order", r, curve.n)]
        for control, r_value, s_value in controls:
            candidate = (r_value.to_bytes(curve.num_bytes, "big") +
                         s_value.to_bytes(curve.num_bytes, "big"))
            zone = Zone(2 * curve.num_bytes, candidate)
            # Independent proof that the candidate cannot be a valid signature; the
            # zero controls are rejected by the oracle's range check.
            rec.check("negative/%s/independently_invalid/%s" % (control, name),
                      not oracle.verify_independent(message_hash, r_value, s_value,
                                                    oracle.point(key, cid), cid),
                      ("independent oracle accepted", r_value, s_value))
            verify_legacy = legacy.lbridge_verify(cid, public.ptr, message.ptr, HASH_SIZE,
                                                  zone.ptr)
            verify_current = current.lbridge_verify(cid, public.ptr, message.ptr, HASH_SIZE,
                                                    zone.ptr)
            rec.check("negative/%s/%s" % (control, name),
                      verify_legacy == 0 and verify_current == 0,
                      (verify_legacy, verify_current))
            rec.check_zones("negative/%s_zones/%s" % (control, name), zone)

def check_legacy_limitations(rec, legacy, current, oracle):
    """The two documented limitations of the pinned original revision."""
    outcomes = {}
    for cid in sorted(CURVE_NAMES):
        name, curve = CURVE_NAMES[cid], oracle.curve(cid)
        generator = oracle.point_bytes(1, cid)
        for label, impl in (("legacy", legacy), ("current", current)):
            private = Zone(curve.num_n_bytes, oracle.encode_private(1, cid))
            public = Zone(2 * curve.num_bytes)
            ret = impl.lbridge_compute_public(cid, private.ptr, public.ptr)
            outcomes[label, cid] = (ret, public.bytes())
            rec.check_zones("legacy_d1/zones/%s/%s" % (name, label), private, public)
        ret_legacy, bytes_legacy = outcomes["legacy", cid]
        rec.expect_limitation("legacy_d1/legacy_not_generator/%s" % name,
                              not (ret_legacy == 1 and bytes_legacy == generator),
                              ("legacy compute_public(d=1)", ret_legacy,
                               bytes_legacy == generator))
        ret_current, bytes_current = outcomes["current", cid]
        rec.check("legacy_d1/current_matches_generator/%s" % name,
                  ret_current == 1 and bytes_current == generator,
                  (ret_current, bytes_current == generator))
    rec.check("module/d1_distinction_guard",
              all(outcomes["legacy", cid] != outcomes["current", cid]
                  for cid in sorted(CURVE_NAMES)),
              "legacy/current d=1 outcomes identical: not two distinct builds")
    cid, curve = 4, oracle.curve(4)
    generator = oracle.point_bytes(1, cid)
    message_hash = (1).to_bytes(HASH_SIZE, "big")
    r_expected = oracle.point(7, cid)[0] % curve.n
    s_expected = (1 + r_expected) * pow(7, -1, curve.n) % curve.n
    expected = (r_expected.to_bytes(curve.num_bytes, "big") +
                s_expected.to_bytes(curve.num_bytes, "big"))
    rec.check("legacy_p256_k7/reference_signature_is_valid",
              oracle.verify_independent(message_hash, r_expected, s_expected,
                                        oracle.point(1, cid), cid),
              "reference k=7 signature does not verify independently")
    private = Zone(curve.num_n_bytes, oracle.encode_private(1, cid))
    message, public = Zone(HASH_SIZE, message_hash), Zone(2 * curve.num_bytes, generator)
    results = {}
    for label, impl in (("legacy", legacy), ("current", current)):
        impl.use_rng("fixed7")
        signature = Zone(2 * curve.num_bytes)
        ret = impl.lbridge_sign(cid, private.ptr, message.ptr, HASH_SIZE, signature.ptr)
        first_size = impl.rng.sizes[0] if impl.rng.sizes else None
        rec.check("legacy_p256_k7/native_k_request_size/%s" % label,
                  first_size == native_scalar_bytes(curve.num_n_bits, impl.word) and
                  impl.rng.calls > 0,
                  ("first RNG request", first_size,
                   native_scalar_bytes(curve.num_n_bits, impl.word), "word", impl.word))
        self_verify = impl.lbridge_verify(cid, public.ptr, message.ptr, HASH_SIZE, signature.ptr)
        verify_expected = impl.lbridge_verify(cid, public.ptr, message.ptr, HASH_SIZE,
                                              Zone(2 * curve.num_bytes, expected).ptr)
        results[label] = (ret, signature.bytes(), self_verify, verify_expected)
        rec.check_zones("legacy_p256_k7/zones/%s" % label, private, message, signature)
    ret_current, signature, _, verify_current = results["current"]
    rec.check("legacy_p256_k7/current_signs_expected",
              ret_current == 1 and signature == expected and verify_current == 1,
              (ret_current, signature == expected, verify_current))
    ret_legacy, _, _, verify_legacy = results["legacy"]
    rec.expect_limitation("legacy_p256_k7/legacy_verify_rejects", verify_legacy == 0,
                          ("legacy verify", verify_legacy, "legacy sign", ret_legacy))

def run_checks(rec, legacy, current, oracle, spec):
    check_identity(rec, legacy, current, spec, oracle)
    check_rng(rec, legacy, current, spec)
    check_keys(rec, legacy, current, oracle, spec)
    check_ecdh(rec, legacy, current, oracle)
    check_sign(rec, legacy, current, oracle, spec, deterministic=False)
    check_sign(rec, legacy, current, oracle, spec, deterministic=True)
    check_compressed(rec, legacy, current, oracle)
    check_negative_verify(rec, legacy, current, oracle)
    check_legacy_limitations(rec, legacy, current, oracle)
# --------------------------------------------------------------------------- #
# Worker
# --------------------------------------------------------------------------- #

def build_spec(raw):
    spec = dict(raw)
    spec["coverage"] = {"word_pair": [spec["legacy_word"], spec["current_word"]],
                        "curves": list(CURVE_NAMES.values()), "cases": list(spec["case_ids"]),
                        "hash_size": HASH_SIZE,
                        "expected_cells": expected_cells(spec["case_ids"])}
    return spec

def worker_identity(spec):
    return {"legacy_lib": spec["legacy_lib"], "current_lib": spec["current_lib"],
            "legacy_lib_sha256": sha256_file(spec["legacy_lib"]),
            "current_lib_sha256": sha256_file(spec["current_lib"]),
            "legacy_tag": spec["legacy_tag"], "current_tag": spec["current_tag"]}

def execute_worker(spec):
    rec = Recorder(spec)
    outcome = {"spec_id": spec["spec_id"], "status": "error", "exit_code": 2, "infra_error": None,
               "counts": {}, "unexpected_failures": [], "expected_legacy_limitations": [],
               "byte_comparisons": [], "coverage": spec["coverage"], "cells": [],
               "checks_passed": 0, "checks_failed": 0, "identity": worker_identity(spec)}
    started = time.monotonic()
    try:
        oracle = Oracle(spec["oracle_path"])
        legacy = Impl(spec["legacy_lib"], "legacy", spec["legacy_word"])
        current = Impl(spec["current_lib"], "current", spec["current_word"])
        outcome["identity"]["loaded_tags"] = [legacy.tag, current.tag]
        run_checks(rec, legacy, current, oracle, spec)
        for impl in (legacy, current):
            if impl.rng.errors:
                rec.check("rng/%s/callback_exception" % impl.label, False,
                          "; ".join(impl.rng.errors))
    except InfraError as exc:
        outcome["infra_error"] = str(exc)
    except Exception as exc:
        outcome["infra_error"] = "%s: %s" % (type(exc).__name__, exc)
    outcome["duration_s"] = round(time.monotonic() - started, 3)
    outcome["counts"] = dict(sorted(rec.counts.items()))
    outcome["unexpected_failures"] = rec.failures
    outcome["expected_legacy_limitations"] = rec.limitations
    outcome["byte_comparisons"] = rec.byte_comparisons
    outcome["cells"] = sorted(rec.cells)
    outcome["checks_passed"] = sum(v for k, v in rec.counts.items() if k.endswith("/pass"))
    outcome["checks_failed"] = sum(v for k, v in rec.counts.items() if k.endswith("/fail"))
    outcome["status"] = "error" if outcome["infra_error"] else ("fail" if rec.failures else "pass")
    outcome["exit_code"] = 2 if outcome["infra_error"] else (1 if rec.failures else 0)
    return outcome

def worker_main(args):
    spec = build_spec(json.loads(Path(args.worker_spec).read_text(encoding="utf-8")))
    outcome = execute_worker(spec)
    Path(args.result_out).write_text(json.dumps(outcome, indent=2) + "\n", encoding="utf-8")
    print("worker %s: %s (%d checks passed, %d failed, %d limitations, %d byte comparisons)"
          % (spec["spec_id"], outcome["status"], outcome["checks_passed"],
             outcome["checks_failed"], len(outcome["expected_legacy_limitations"]),
             len(outcome["byte_comparisons"])))
    for failure in outcome["unexpected_failures"][:20]:
        print("  UNEXPECTED FAILURE %s: %s" % (failure["check"], failure["detail"]))
    if outcome["infra_error"]:
        print("  INFRA ERROR: %s" % outcome["infra_error"])
    return outcome["exit_code"]
# --------------------------------------------------------------------------- #
# Source provenance and compilation
# --------------------------------------------------------------------------- #

def load_manifest(path):
    entries = {}
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            raise InfraError("%s:%d: expected '<sha256>  <path>'" % (path, number))
        entries[parts[1]] = parts[0]
    if set(entries) != set(SOURCE_WHITELIST):
        raise InfraError("%s must cover exactly the source whitelist" % path)
    return entries

def export_legacy_sources(out_dir, manifest, legacy_dir):
    """Materialise the pinned original sources and verify every digest."""
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    if legacy_dir is not None:
        source_dir = Path(legacy_dir)
        if not source_dir.is_dir():
            raise InfraError("--legacy-dir %s is not a directory" % legacy_dir)
        origin = {"kind": "offline-directory", "path": str(source_dir.resolve()), "commit": None}
        for name in SOURCE_WHITELIST:
            source = source_dir / name
            if not source.is_file():
                raise InfraError("--legacy-dir is missing %s (never skipped, never fetched)" % name)
            data = source.read_bytes()
            if sha256_bytes(data) != manifest[name]:
                raise InfraError("--legacy-dir %s digest for %s does not match %s"
                                 % (source_dir, name, MANIFEST_PATH))
            (out_dir / name).write_bytes(data)
            files[name] = {"sha256": manifest[name], "bytes": len(data)}
        return origin, files
    origin = {"kind": "git-object", "commit": LEGACY_COMMIT, "path": None}
    for name in SOURCE_WHITELIST:
        data = git_bytes(["show", "%s:%s" % (LEGACY_COMMIT, name)])
        if sha256_bytes(data) != manifest[name]:
            raise InfraError("git object %s:%s digest differs from %s"
                             % (LEGACY_COMMIT_SHORT, name, MANIFEST_PATH))
        (out_dir / name).write_bytes(data)
        files[name] = {"sha256": manifest[name], "bytes": len(data)}
    return origin, files

def verify_exported_hashes(out_dir, files):
    for name, entry in files.items():
        if sha256_bytes((out_dir / name).read_bytes()) != entry["sha256"]:
            raise InfraError("exported %s no longer matches the pinned manifest" % name)

def snapshot_current_sources(out_dir):
    """Copy the working-tree whitelist sources; git metadata is best effort.

    The authoritative identities are the file hashes.  When git is unavailable (or
    the checkout has no usable repository state) HEAD/dirty metadata degrades to
    "unknown" instead of failing, so offline --legacy-dir runs need no git at all.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"git_head": None, "git_available": True, "git_error": None, "dirty_sources": []}
    try:
        meta["git_head"] = git_bytes(["rev-parse", "HEAD"]).decode().strip()
        meta["dirty_sources"] = [
            line for line in git_bytes(["status", "--porcelain=v1", "--", *SOURCE_WHITELIST])
            .decode().splitlines() if line.strip()]
    except (InfraError, OSError) as exc:
        meta.update({"git_available": False, "git_error": str(exc)})
    files = {}
    for name in SOURCE_WHITELIST:
        source = REPO_ROOT / name
        if not source.is_file():
            if name in REQUIRED_SOURCES:
                raise InfraError("current working tree is missing %s" % name)
            files[name] = {"present": False}
            continue
        data = source.read_bytes()
        (out_dir / name).write_bytes(data)
        entry = {"present": True, "sha256": sha256_bytes(data), "bytes": len(data)}
        if any(line[3:].strip() == name for line in meta["dirty_sources"]):
            entry["modified"] = True
        files[name] = entry
    meta["files"] = files
    return meta

def find_compilers(requested):
    if requested:
        for token in requested:
            if not shutil.which(token):
                raise InfraError("compiler %r was not found on PATH" % token)
        return list(requested)
    for token in ("cc", "gcc", "clang"):
        if shutil.which(token):
            return [token]
    raise InfraError("no C compiler found on PATH (tried cc, gcc, clang)")

def compile_object(compiler, source_dir, word, tag, output):
    if not TAG_RE.fullmatch(tag):
        raise InfraError("unsafe implementation tag %r" % tag)
    # -I <own snapshot> only: the bridge includes <uECC.h> and must always see its
    # own revision's headers, never a stray uECC.h from the repository or scripts/.
    command = [compiler] + list(COMMON_FLAGS) + [
        "-DuECC_WORD_SIZE=%d" % word, '-DLBRIDGE_IMPL_TAG="%s"' % tag,
        "-I", str(source_dir), "-o", str(output),
        str(source_dir / "uECC.c"), str(BRIDGE_PATH)]
    code, out, err = run(command, cwd=REPO_ROOT)
    if code != 0:
        raise InfraError("compilation failed (%s word %d):\n%s%s" % (compiler, word, out, err))
    return command

def split_flags(command):
    """Split a compile command into (common flags, role-specific tokens).
    Only the explicitly role-specific pieces may differ: word size, provenance tag,
    include/output path and the two source operands.  Everything else is a common
    option and is compared per word instead of being assumed identical.
    """
    common, role, tokens, index = [], [], command[1:], 0
    while index < len(tokens):
        token = tokens[index]
        if token in ("-I", "-o"):
            role.append("%s <path>" % token)
            index += 2
            continue
        if any(token.startswith(prefix) for prefix in ROLE_FLAGS):
            role.append(token.split("=", 1)[0] + "=<role>")
        elif token.endswith(("uECC.c", "legacy_interop_bridge.c")):
            role.append("<source>")
        else:
            common.append(token)
        index += 1
    return sorted(common), sorted(role)

def flags_report(objects, word_sizes, compilers):
    by_key = {(entry["compiler"], entry["impl"], entry["word"]): entry for entry in objects}
    report = {}
    for compiler in compilers:
        for word in word_sizes:
            legacy, current = by_key[(compiler, "legacy", word)], \
                by_key[(compiler, "current", word)]
            report["%s/word%d" % (compiler, word)] = {
                "common_flags": {"legacy": legacy["common_flags"],
                                 "current": current["common_flags"],
                                 "identical": legacy["common_flags"] == current["common_flags"]},
                "role_flags": {"legacy": legacy["role_flags"], "current": current["role_flags"],
                               "difference_limited_to_role":
                                   set(legacy["role_flags"]) == set(current["role_flags"])}}
    return report

def check_flags(objects, word_sizes, compilers, rec):
    """Compute (not assume) that both implementations were built with equal options."""
    by_key = {(entry["compiler"], entry["impl"], entry["word"]): entry for entry in objects}
    for compiler in compilers:
        reference = None
        for word in word_sizes:
            legacy, current = by_key[(compiler, "legacy", word)], \
                by_key[(compiler, "current", word)]
            rec.check("build/common_flags_word%d" % word,
                      legacy["common_flags"] == current["common_flags"],
                      (legacy["common_flags"], current["common_flags"]))
            rec.check("build/role_flags_identical_shape_word%d" % word,
                      set(legacy["role_flags"]) == set(current["role_flags"]),
                      (legacy["role_flags"], current["role_flags"]))
            rec.check("build/word_size_flag_word%d" % word,
                      "-DuECC_WORD_SIZE=%d" % word in legacy["command"] and
                      "-DuECC_WORD_SIZE=%d" % word in current["command"],
                      (legacy["role_flags"], current["role_flags"]))
            rec.check("build/provenance_tag_word%d" % word,
                      '-DLBRIDGE_IMPL_TAG="%s"' % legacy["tag"] in legacy["command"] and
                      '-DLBRIDGE_IMPL_TAG="%s"' % current["tag"] in current["command"],
                      (legacy["tag"], current["tag"]))
            rec.check("build/own_snapshot_include_word%d" % word,
                      all(entry["source_dir"] in entry["command"] and
                          entry["bridge"] in entry["command"] and
                          str(Path(entry["source_dir"]) / "uECC.c") in entry["command"] and
                          entry["source_dir"] != str(BRIDGE_PATH.parent)
                          for entry in (legacy, current)),
                      (legacy["command"], current["command"]))
            if reference is None:
                reference = legacy["common_flags"]
            else:
                rec.check("build/common_flags_stable_across_words_%d" % word,
                          legacy["common_flags"] == reference,
                          (legacy["common_flags"], reference))

def exported_symbols(path):
    """Names defined in the dynamic symbol table (nm posix puts the name first)."""
    if shutil.which("nm"):
        code, out, _err = run(["nm", "-D", "--defined-only", "--format=posix", str(path)])
        if code == 0:
            return sorted({line.split()[0].split("@")[0] for line in out.splitlines()
                           if line.split()})
    if shutil.which("readelf"):
        code, out, _err = run(["readelf", "--dyn-syms", "-W", str(path)])
        if code == 0:
            return sorted({line.split()[-1].split("@")[0] for line in out.splitlines()
                           if " UND " not in line and ("FUNC" in line or "OBJECT" in line)
                           and line.split()})
    raise InfraError("neither nm nor readelf can inspect %s; cannot verify symbol hiding" % path)

def build_objects(compilers, word_sizes, legacy_src, current_src, current_head, object_dir, log):
    objects, index = [], {}
    for compiler in compilers:
        token = compiler.replace("/", "_")
        for impl, source_dir in (("legacy", legacy_src), ("current", current_src)):
            revision = LEGACY_COMMIT_SHORT if impl == "legacy" else \
                (current_head[:7] if current_head else "worktree")
            for word in word_sizes:
                tag = "%s-%s-%s-word%d" % (impl, revision, token, word)
                output = object_dir / ("lib%s-%s-word%d.so" % (impl, token, word))
                command = compile_object(compiler, source_dir, word, tag, output)
                symbols = exported_symbols(output)
                unexpected = [name for name in symbols if not name.startswith("lbridge_")]
                if unexpected:
                    raise InfraError("module %s exports non-bridge symbols: %s"
                                     % (output, ", ".join(unexpected)))
                common, role = split_flags(command)
                entry = {"impl": impl, "word": word, "compiler": compiler, "tag": tag,
                         "path": str(output), "sha256": sha256_file(output),
                         "bytes": output.stat().st_size, "command": command,
                         "source_dir": str(source_dir), "bridge": str(BRIDGE_PATH),
                         "common_flags": common, "role_flags": role,
                         "exported_symbols": symbols, "uECC_symbols_exported": unexpected}
                objects.append(entry)
                index[(compiler, impl, word)] = entry
                log("[build] %s word %d -> %s (%d bytes, %d exported lbridge_* symbols)"
                    % (impl, word, output.name, entry["bytes"], len(symbols)))
    return objects, index
# --------------------------------------------------------------------------- #
# Parent driver
# --------------------------------------------------------------------------- #

def coverage_gate(records, compilers, pairs, case_ids, object_index):
    """Validate worker identity and coverage independently of the worker's own status.
    A worker is accepted only when the parent observed exit 0 / status "pass", its
    result JSON reports the launched spec id, object paths and object hashes, it
    exercised every expected curve/case cell with a non-empty check count, recorded
    zero failures, and confirmed exactly the documented limitations.
    """
    failures = []
    expected_workers = {(compiler, pair) for compiler in compilers for pair in pairs}
    wanted_cells = expected_cells(case_ids)
    seen, total_cells, accepted = collections.Counter(), 0, []
    for record in records:
        spec, result = record["spec"], record["result"]
        key = (spec["compiler"], (spec["legacy_word"], spec["current_word"]))
        seen[key] += 1
        before = len(failures)
        if (record["status"] != "pass" or record["exit_code"] != 0 or
                record["timed_out"]):
            failures.append({"check": "gate/worker_status",
                             "detail": "%s: parent status %s, exit %s, timed_out %s"
                                       % (record["spec_id"], record["status"],
                                          record["exit_code"], record["timed_out"])})
        if result is None:
            failures.append({"check": "gate/worker_result",
                             "detail": "%s produced no result JSON (%s)"
                                       % (record["spec_id"], record["status"])})
            continue
        legacy_object = object_index.get((spec["compiler"], "legacy", spec["legacy_word"]))
        current_object = object_index.get((spec["compiler"], "current", spec["current_word"]))
        identity, cov = result.get("identity") or {}, result.get("coverage") or {}
        total_cells += len(cov.get("cases", [])) * len(cov.get("curves", []))
        for field, actual, wanted in (
                ("worker_result_status", result.get("status"), "pass"),
                ("spec_id", result.get("spec_id"), spec["spec_id"]),
                ("legacy_lib", identity.get("legacy_lib"), spec["legacy_lib"]),
                ("current_lib", identity.get("current_lib"), spec["current_lib"]),
                ("legacy_lib_sha256", identity.get("legacy_lib_sha256"),
                 legacy_object and legacy_object["sha256"]),
                ("current_lib_sha256", identity.get("current_lib_sha256"),
                 current_object and current_object["sha256"]),
                ("loaded_tags", identity.get("loaded_tags"),
                 [spec["legacy_tag"], spec["current_tag"]]),
                ("word_pair", cov.get("word_pair"), list(key[1])),
                ("curves", cov.get("curves"), list(CURVE_NAMES.values())),
                ("cases", cov.get("cases"), list(case_ids)),
                ("hash_size", cov.get("hash_size"), HASH_SIZE),
                ("cells", result.get("cells"), wanted_cells),
                ("checks_failed", result.get("checks_failed"), 0),
                ("unexpected_failures", result.get("unexpected_failures") or [], []),
                ("counts_present", bool(result.get("counts")), True),
                ("limitations", sorted(e["name"] for e in
                                       result.get("expected_legacy_limitations") or []),
                 sorted(EXPECTED_LIMITATION_NAMES))):
            if actual != wanted:
                failures.append({"check": "gate/%s" % field,
                                 "detail": "%s reports %s=%r, expected %r"
                                           % (spec["spec_id"], field, actual, wanted)})
        if (result.get("checks_passed") or 0) < MIN_CHECKS_PER_WORKER:
            failures.append({"check": "gate/checks_passed",
                             "detail": "%s reports %s passed checks (minimum %d)"
                                       % (spec["spec_id"], result.get("checks_passed"),
                                          MIN_CHECKS_PER_WORKER)})
        if len(failures) == before:
            accepted.append(spec["spec_id"])
    if set(seen) != expected_workers or any(count != 1 for count in seen.values()):
        failures.append({"check": "gate/matrix", "detail": "worker matrix %s, expected %s"
                         % (sorted((c, list(p)) for c, p in seen),
                            sorted((c, list(p)) for c, p in expected_workers))})
    expected_total = len(compilers) * len(pairs) * len(CURVE_NAMES) * len(case_ids)
    if total_cells != expected_total:
        failures.append({"check": "gate/normal_cells",
                         "detail": "normal cells %d, expected %d" % (total_cells, expected_total)})
    return failures, total_cells, accepted

def spawn_workers(specs, jobs, log_dir, timeout, log):
    """Run one bounded subprocess per word pair; capture stdout, timeout and result."""

    def execute(spec):
        spec_path = log_dir / ("%s.spec.json" % spec["spec_id"])
        result_path = log_dir / ("%s.result.json" % spec["spec_id"])
        log_path = log_dir / ("%s.log" % spec["spec_id"])
        spec_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        command = [sys.executable, str(Path(__file__).resolve()), "--worker-spec", str(spec_path),
                   "--result-out", str(result_path)]
        started, timed_out = time.monotonic(), False
        try:
            proc = subprocess.run(command, cwd=REPO_ROOT, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=timeout)
            exit_code, output = proc.returncode, proc.stdout.decode("utf-8", "replace")
        except subprocess.TimeoutExpired as exc:
            timed_out, exit_code = True, None
            output = (exc.stdout or b"").decode("utf-8", "replace")
        log_path.write_text(output, encoding="utf-8")
        result = None
        if result_path.is_file():
            try:
                candidate = json.loads(result_path.read_text(encoding="utf-8"))
                result = candidate if isinstance(candidate, dict) else None
            except (ValueError, OSError):
                result = None
        status = "timeout" if timed_out else (
            "pass" if exit_code == 0 and result and result.get("status") == "pass" else "fail")
        if result and result.get("status") == "error":
            status = "error"
        return {"spec_id": spec["spec_id"], "spec": spec, "status": status, "exit_code": exit_code,
                "duration_s": round(time.monotonic() - started, 3), "timed_out": timed_out,
                "result": result, "log": str(log_path)}
    records = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        for record in pool.map(execute, specs):
            records.append(record)
            result = record["result"] or {}
            log("[worker] %-24s %-8s exit=%s %.1fs (%s checks, %s limitations, %s byte "
                "comparisons)" % (record["spec_id"], record["status"], record["exit_code"],
                                  record["duration_s"], result.get("checks_passed", "-"),
                                  len(result.get("expected_legacy_limitations") or []),
                                  len(result.get("byte_comparisons") or [])))
            for failure in (result.get("unexpected_failures") or [])[:20]:
                log("    UNEXPECTED FAILURE %s: %s" % (failure["check"], failure["detail"]))
            if result.get("infra_error"):
                log("    INFRA ERROR: %s" % result["infra_error"])
    return records

def run_matrix(args, log):
    if os.name != "posix":
        log("SETUP ERROR: this regression requires a POSIX host (os.name=%r)" % os.name)
        return 2
    word_sizes = [4] if args.quick else sorted(set(args.word_sizes))
    pairs = [(word, word) for word in word_sizes] if args.quick \
        else [(old, new) for old in word_sizes for new in word_sizes]
    case_ids = list(CASE_IDS[:args.cases])
    compilers, manifest = find_compilers(args.cc), load_manifest(MANIFEST_PATH)
    jobs = max(1, min(int(args.jobs), len(pairs) * len(compilers)))
    out_dir = Path(args.out) if args.out else \
        REPO_ROOT / "build" / "legacy-interop" / (time.strftime("%Y%m%dT%H%M%S") + "-%d" % os.getpid())
    out_dir = out_dir.resolve() if out_dir.is_absolute() else (Path.cwd() / out_dir).resolve()
    if out_dir.exists():
        log("SETUP ERROR: output directory %s already exists; refusing to reuse it" % out_dir)
        return 2
    out_dir.mkdir(parents=True)
    _OUT_DIR[0] = out_dir
    log_dir = out_dir / "logs"
    log_dir.mkdir()
    legacy_src, current_src = out_dir / "src" / "legacy", out_dir / "src" / "current"
    object_dir = out_dir / "objects"
    object_dir.mkdir(parents=True)
    log("== micro-ecc legacy/current interoperability regression ==")
    log("documentation: %s | run: %s" % (DOC_PATH, out_dir))
    log("legacy: %s (git object) | manifest %s" % (LEGACY_COMMIT, MANIFEST_PATH))
    log("compilers: %s | pairs: %d%s | cases: %s"
        % (", ".join(compilers), len(pairs), " (quick)" if args.quick else "", ", ".join(case_ids)))
    log("common flags: %s" % " ".join(COMMON_FLAGS))
    legacy_origin, legacy_files = export_legacy_sources(legacy_src, manifest, args.legacy_dir)
    verify_exported_hashes(legacy_src, legacy_files)
    log("[legacy] origin %s commit=%s path=%s"
        % (legacy_origin["kind"], legacy_origin["commit"], legacy_origin["path"]))
    current_meta = snapshot_current_sources(current_src)
    log("[current] HEAD %s%s" % (current_meta["git_head"] or "unknown (git unavailable)",
                                 "" if not current_meta["dirty_sources"] else
                                 " (dirty: %s)" % ", ".join(current_meta["dirty_sources"])))
    for name in SOURCE_WHITELIST:
        log("[source] %s  %s%s" % (legacy_files[name]["sha256"], name,
                                   "" if current_meta["files"][name].get("sha256") ==
                                   legacy_files[name]["sha256"] else "  (current differs)"))
    objects, index = build_objects(compilers, word_sizes, legacy_src, current_src,
                                   current_meta["git_head"], object_dir, log)
    flag_rec = Recorder({"spec_id": "parent/flags"})
    check_flags(objects, word_sizes, compilers, flag_rec)
    log("[flags] computed common-option comparison over %d word(s) x %d compiler(s): %d passed, "
        "%d mismatch(es)" % (len(word_sizes), len(compilers),
                             sum(v for k, v in flag_rec.counts.items() if k.endswith("/pass")),
                             len(flag_rec.failures)))
    for failure in flag_rec.failures:
        log("  FLAG MISMATCH %s: %s" % (failure["check"], failure["detail"]))
    versions = {}
    for compiler in compilers:
        code, out, err = run([compiler, "--version"])
        versions[compiler] = (out or err).splitlines()[0] if (out or err) else "unknown"
        log("[build] %s: %s" % (compiler, versions[compiler]))
    verify_exported_hashes(legacy_src, legacy_files)
    log("[legacy] manifest re-verified after compilation")
    specs = [{"spec_id": "%s-word%d-x-word%d" % (compiler.replace("/", "_"), old_word, new_word),
              "oracle_path": str(ORACLE_PATH), "compiler": compiler,
              "legacy_lib": index[(compiler, "legacy", old_word)]["path"],
              "current_lib": index[(compiler, "current", new_word)]["path"],
              "legacy_word": old_word, "current_word": new_word,
              "legacy_tag": index[(compiler, "legacy", old_word)]["tag"],
              "current_tag": index[(compiler, "current", new_word)]["tag"],
              "case_ids": case_ids, "hash_size": HASH_SIZE,
              "seed": list(derive_seed("legacy-interop/rng/seed")),
              "timeout_s": args.timeout, "documentation": DOC_PATH}
             for compiler in compilers for old_word, new_word in pairs]
    log("[workers] launching %d bounded worker(s), jobs=%d, timeout=%.1fs"
        % (len(specs), jobs, args.timeout))
    records = spawn_workers(specs, jobs, log_dir, args.timeout, log)
    failures, limitations, comparisons = flag_rec.failures[:], [], []
    checks_passed = checks_failed = 0
    for record in records:
        result = record["result"]
        if result:
            checks_passed += result.get("checks_passed", 0)
            checks_failed += result.get("checks_failed", 0)
            limitations.extend({"worker": record["spec_id"], **entry}
                               for entry in result.get("expected_legacy_limitations") or [])
            comparisons.extend({"worker": record["spec_id"], **entry}
                               for entry in result.get("byte_comparisons") or [])
    gate_failures, total_cells, accepted = coverage_gate(records, compilers, pairs, case_ids, index)
    for failure in gate_failures:
        log("COVERAGE GATE %s: %s" % (failure["check"], failure["detail"]))
    failures.extend(gate_failures)
    comparison_counts = collections.Counter("%s/%s" % (entry["kind"],
                                                       "same" if entry["same"] else "different")
                                             for entry in comparisons)
    passes = len(accepted)
    verdict = ("FAIL: normal-case bidirectional interoperability is NOT established (%d "
               "unexpected failure(s)); no complete-compatibility claim" % len(failures)) \
        if failures else \
        ("PASS: normal-case bidirectional interoperability confirmed for the canonical big-endian "
         "API on the word matrix with %d confirmed legacy limitation(s). This is NOT a claim of "
         "complete unconditional compatibility." % len(limitations))
    report = {
        "schema": "micro-ecc-legacy-interop/2",
        "result": "FAIL" if failures else "PASS", "verdict": verdict,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "documentation": DOC_PATH, "invocation": [sys.executable] + sys.argv, "run_directory": str(out_dir),
        "host": {"platform": platform.platform(), "python": sys.version.split()[0],
                 "byte_order": sys.byteorder},
        "matrix": {"word_sizes": word_sizes, "worker_pairs": [list(p) for p in pairs],
                   "workers": len(records), "quick": bool(args.quick),
                   "workers_expected": len(compilers) * len(pairs), "jobs": jobs,
                   "timeout_s": args.timeout, "compiler_versions": versions},
        "config": {"common_flags": list(COMMON_FLAGS), "hash_size": HASH_SIZE,
                   "case_ids": case_ids, "cases_per_curve": len(case_ids),
                   "normal_cases_executed": total_cells, "curves": list(CURVE_NAMES.values()),
                   "rng": {"stream": "test-only reproducible SHA-256(seed || block counter) "
                                    "Python callback",
                           "fixed7": "test-only nonce 7 in the FIRST native word, zero elsewhere",
                           "installed_through": "lbridge_set_rng -> uECC_set_rng",
                           "production_rng": False},
                   "negative_control_note": NEGATIVE_CONTROL_NOTE,
                   "flag_comparison": flags_report(objects, word_sizes, compilers),
                   "flag_comparison_note": "computed per compiler/word from the actual compile "
                                           "commands; only role-specific tokens (word size, "
                                           "provenance tag, include/output path, source operands) "
                                           "may differ between the implementations"},
        "legacy_source": {"commit": LEGACY_COMMIT, "origin": legacy_origin,
                          "manifest": str(MANIFEST_PATH), "files": legacy_files,
                          "manifest_verified_before_compile": True,
                          "manifest_verified_after_compile": True},
        "current_source": {"origin": "working tree", "git_head": current_meta["git_head"],
                           "git_available": current_meta["git_available"],
                           "git_error": current_meta["git_error"],
                           "file_hashes_authoritative": True,
                           "dirty_sources": current_meta["dirty_sources"],
                           "files": current_meta["files"]},
        "objects": objects,
        "workers": [{"spec_id": r["spec_id"], "accepted": r["spec_id"] in accepted,
                     "status": r["status"], "exit_code": r["exit_code"],
                     "duration_s": r["duration_s"], "timed_out": r["timed_out"], "log": r["log"],
                     "word_pair": [r["spec"]["legacy_word"], r["spec"]["current_word"]],
                     "legacy_lib": r["spec"]["legacy_lib"],
                     "current_lib": r["spec"]["current_lib"],
                     "checks_passed": (r["result"] or {}).get("checks_passed"),
                     "checks_failed": (r["result"] or {}).get("checks_failed")}
                    for r in records],
        "summary": {"workers_total": len(records), "workers_accepted": passes,
                    "workers_failed": len(records) - passes, "checks_passed": checks_passed,
                    "checks_failed": checks_failed, "unexpected_failures": failures,
                    "confirmed_legacy_limitations": limitations,
                    "byte_comparisons": {"counts": dict(sorted(comparison_counts.items())),
                                         "entries": comparisons,
                                         "note": "informational only; byte identity between "
                                                 "revisions is not required and is never a gate"},
                    "coverage_gates": {"expected_workers": len(compilers) * len(pairs),
                                       "accepted_workers": sorted(accepted),
                                       "normal_cells": total_cells,
                                       "min_checks_per_worker": MIN_CHECKS_PER_WORKER,
                                       "flag_comparison_checks": dict(sorted(flag_rec.counts.items())),
                                       "checked_limitation_names": sorted(EXPECTED_LIMITATION_NAMES)}},
        "compatibility_limitations": list(COMPATIBILITY_LIMITATIONS),
    }
    (out_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    log("== summary ==")
    log("workers: %d/%d accepted | normal cells %d | checks %d passed / %d failed"
        % (passes, len(records), total_cells, checks_passed, checks_failed))
    log("unexpected failures: %d | confirmed legacy limitations: %d (%d distinct)"
        % (len(failures), len(limitations), len({entry["name"] for entry in limitations})))
    log("byte comparisons (informational): %s"
        % (", ".join("%s=%d" % item for item in sorted(comparison_counts.items())) or "none"))
    for line in COMPATIBILITY_LIMITATIONS:
        log("  - %s" % line)
    log(verdict)
    log("report: %s" % (out_dir / "report.json"))
    return 0 if not failures else 1

def main():
    parser = argparse.ArgumentParser(
        description="Persistent legacy/current interoperability regression for micro-ecc.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("--cc", nargs="+", default=None,
                        help="compiler command(s) (default: cc, gcc, clang)")
    parser.add_argument("--word-sizes", nargs="+", type=int, choices=(1, 4, 8),
                        default=list(DEFAULT_WORD_SIZES), help="uECC_WORD_SIZE values (both sides)")
    parser.add_argument("--cases", type=int, default=3, choices=range(1, len(CASE_IDS) + 1),
                        help="message-representative cases per curve")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="per-worker seconds")
    parser.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help="simultaneous workers")
    parser.add_argument("--out", default=None, help="output directory (must not already exist)")
    parser.add_argument("--legacy-dir", default=None,
                        help="offline original checkout; every manifest digest must match")
    parser.add_argument("--quick", action="store_true", help="single word4 -> word4 worker")
    parser.add_argument("--worker-spec", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--result-out", default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a finite positive number")
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.worker_spec:
        if not args.result_out:
            parser.error("--worker-spec requires --result-out")
        return worker_main(args)
    log_lines = []

    def log(message=""):
        print(message, flush=True)
        log_lines.append(message)
    try:
        code = run_matrix(args, log)
    except InfraError as exc:
        log("SETUP ERROR: %s" % exc)
        code = 2
    except OSError as exc:
        log("SETUP ERROR: %s" % exc)
        code = 2
    except KeyboardInterrupt:
        log("interrupted")
        code = 130
    if _OUT_DIR[0] is not None:
        try:
            (_OUT_DIR[0] / "console.txt").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        except OSError:
            pass
    return code
if __name__ == "__main__":
    raise SystemExit(main())
