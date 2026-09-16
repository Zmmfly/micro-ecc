micro-ecc
==========

[English](README.md) | [简体中文](README.zh_CN.md)

A small and fast ECDH and ECDSA implementation for 8-bit, 32-bit, and 64-bit processors.

The static version of micro-ecc (ie, where the curve was selected at compile-time) can be found in the "static" branch.

Features
--------

 * Fixed point-operation scheduling with optional randomization (see security notes below).
 * Written in C, with optional GCC inline assembly for AVR, ARM and Thumb platforms.
 * Supports 8, 32, and 64-bit architectures.
 * Small code size.
 * No dynamic memory allocation.
 * Support for 5 standard curves: secp160r1, secp192r1, secp224r1, secp256r1, and secp256k1.
 * BSD 2-clause license.

Usage Notes
-----------
### Point Representation ###
Compressed points are represented in the standard format as defined in http://www.secg.org/sec1-v2.pdf; uncompressed points are represented in standard format, but without the `0x04` prefix. All functions except `uECC_decompress()` only accept uncompressed points; use `uECC_compress()` and `uECC_decompress()` to convert between compressed and uncompressed point representations.

Private keys are represented in the standard format.

### Using the Code ###

I recommend just copying (or symlink) the uECC files into your project. Then just `#include "uECC.h"` to use the micro-ecc functions.

For use with Arduino, you can use the Library Manager to download micro-ecc (**Sketch**=>**Include Library**=>**Manage Libraries**). You can then use uECC just like any other Arduino library (uECC should show up in the **Sketch**=>**Import Library** submenu).

See uECC.h for documentation for each function.

### Building and Testing with Xmake ###

Build the `microecc` static library:

```sh
xmake f -m release -y
xmake
```

Build and run the C tests and C++ compatibility tests:

```sh
xmake build -a
xmake test
```

Xmake recursively discovers `.c` and `.cc` test files under `test/`, including
subdirectory names in their target names. Tests are always available but excluded
from the default build. Their dependencies are declared directly and resolved at
configuration time; the `microecc` library itself has no third-party dependencies.

C++ tests share the GoogleTest entry point in `test/main.hpp`. The Crypto++
interoperability target links Crypto++ and fmt; the edge-regression target links
Crypto++ and uses a separate library build with the optional VLI API enabled.
The OpenSSL interoperability target links OpenSSL 3 and fmt. The original C tests
require none of these packages.

The suites cover key generation, public-key edge cases (`d=1,n-1,n-2`), ECDH,
bidirectional signature interoperability, RFC 6979 signing vectors and
5,000 rounds of signing/verification stress tests. The Crypto++ external-signature
suite skips secp160r1 because of its signature component width; the OpenSSL suite
covers secp192r1, secp224r1, secp256r1 and secp256k1.

Run the edge regressions across 1-, 4- and 8-byte words and both API byte orders:

```sh
python3 scripts/test_matrix.py
# GCC/Clang: add memory/undefined-behavior checks and single-curve builds
python3 scripts/test_matrix.py --sanitize --single-curves
```

Matrix variants use isolated configuration directories and logs under
`build/matrix/`, without changing the normal Xmake configuration. Word-size
variants run on the host; they do not validate ARM/AVR assembly on real hardware.
The older interoperability suites assume all curves and the default big-endian
API; use the edge-regression target for customized curve/byte-order builds.

Run the bare-metal cross-compiled benchmarks under QEMU:

```sh
# default: secp256r1 x both boards x baseline/mid/current, -O2, 3 repeats
python3 scripts/bench_qemu.py
# full matrix, -Os size comparison
python3 scripts/bench_qemu.py --curves all --opt O2
python3 scripts/bench_qemu.py --curves secp256r1 --opt Os
# aggressive optimization: -O3, and -O3 with uECC_OPTIMIZATION_LEVEL=4
python3 scripts/bench_qemu.py --curves all --opt O3
python3 scripts/bench_qemu.py --curves all --opt O3 --uecc-opt 4
python3 scripts/test_bench_qemu.py   # protocol/aggregation regression tests
```

The runner exports each revision's sources from git into `build/qemu-bench/`,
compiles `bench/qemu/` with the same flags for every revision, runs each
combination as several independent QEMU processes, and writes JSON/CSV/Markdown
results there. `--uecc-opt N` sets the library's `uECC_OPTIMIZATION_LEVEL` and
`--curve-config single` restricts the build to the measured curve; the compiler
optimization, library optimization and curve configuration are recorded in
every build path and report row. The numbers are QEMU-simulated and are not
silicon measurements; see `docs/qemu-performance.md` for the methodology,
limitations and results.

### Performance impact ###

The table below quantifies the simulated-tick overhead of the current revision
(`worktree`, HEAD `4d2f412db6ae`) relative to the historical upstream
`baseline` (`541b3a7`). `r` is the `worktree` tick count divided by the
`baseline` tick count for the same board, curve, compiler optimization, library
optimization, curve configuration and operation, and the extra overhead is
`(r - 1) * 100%`, so `+100%` means the tick count doubled.

| operation | `-O2` / lib2 / all | `-O3` / lib2 / all | `-O3` / lib4 / all |
| --- | --- | --- | --- |
| `compute_public` | 1.810–2.004× (+81.0%–+100.4%) | 1.811–2.015× (+81.1%–+101.5%) | 1.811–2.114× (+81.1%–+111.4%) |
| `shared_secret` | 1.811–2.007× (+81.1%–+100.7%) | 1.812–2.016× (+81.2%–+101.6%) | 1.812–2.115× (+81.2%–+111.5%) |
| `sign` | 1.751–1.922× (+75.1%–+92.2%) | 1.745–1.925× (+74.5%–+92.5%) | 1.711–1.925× (+71.1%–+92.5%) |
| `verify` | 1.644–1.707× (+64.4%–+70.7%) | 1.646–1.707× (+64.6%–+70.7%) | 1.649–1.716× (+64.9%–+71.6%) |
| `make_key` | 1.809–2.003× (+80.9%–+100.3%) | 1.811–2.014× (+81.1%–+101.4%) | 1.811–2.114× (+81.1%–+111.4%) |

The three columns are the three complete five-curve configurations (compiler
`-O2` with `uECC_OPTIMIZATION_LEVEL=2`; compiler `-O3` with the library's default
level; compiler `-O3` with `uECC_OPTIMIZATION_LEVEL=4`). Each cell is the
observed range over the **10** pairings of that operation in that configuration
(2 boards × 5 curves), not a single curve and not a hand-picked extreme. Each
column uses that column's own `baseline` as the denominator, so the ratios must
not be compared across columns to judge the absolute speed of the optimization
settings: a higher optimization level can make **both** revisions faster while
the `worktree`/`baseline` ratio still rises. For absolute tick counts and the
speed trade-off, see `docs/qemu-performance.md`.

The values are QEMU-simulated SysTick ticks under a fixed
`-icount shift=0,align=off,sleep=off`, **not** real-silicon cycles, **not**
latency or throughput, and a `+X%` figure is **not** a throughput regression
percentage. Each cell covers the fixed dense vectors of that configuration
(3 independent QEMU processes × 3 iterations per process); it is an observation
range, not an average over all inputs and not a worst-case bound. Only ordinary
operations that both revisions validate successfully are compared; the known
`baseline` `d=1` failure (`compute_public_d1`) is excluded from every ratio. All
five curves are compiled in, which is what makes the Cortex-M4
`uECC_OPTIMIZATION_LEVEL=4` path effective; on the Cortex-M0 that level has no
additional effect. Ratios are rounded to three decimals and percentages to one
decimal. Full per-cell data, code size, stack figures and the secp256r1 `-Os`
results are in [`docs/qemu-performance.md`](docs/qemu-performance.md).

#### Where the overhead comes from ####

This is a source-level explanation of the recorded ratios, not a per-instruction
profile. The `baseline` multiplies with a co-Z Montgomery ladder whose per-bit body is
`XYcZ_addC()` plus `XYcZ_add()`; the current revision instead uses complete Jacobian
point operations with per-bit mask selection and adds explicit input validation. The
timed region is the library call itself (`op->fn()` in `bench/qemu/bench.c`), so the new
in-library validation is counted, while the harness's output checks and reporting are not.

| entry | source-level source of the extra work |
| --- | --- |
| `compute_public`, `shared_secret`, `make_key`, `sign` | Per scalar bit, an outer `jacobian_double()` plus a `jacobian_add_mixed()` that unconditionally computes its own `jacobian_double()` candidate and then evaluates the generic addition together with the P+P, P+(-P), O+Q and P+O cases, selecting with masks — not simply "one double plus one add" per bit. |
| `verify` | Shamir's trick (precomputed `G+Q`, at most one selected table addition per bit, loop length following the scalars) is replaced by a fixed full-width joint loop that may add `G` and `Q` separately, so up to two mixed additions per bit, each with a doubling candidate; `Q=±G` and intermediate infinity are handled explicitly. |
| `shared_secret`, `verify` | `shared_secret` adds the private-key range check and a `uECC_valid_point()` check on the peer point; `verify` adds the `uECC_valid_point()` check on the public key. |
| `sign` | New private-key range check, plus `r mod n` reduction with a non-zero check on the reduced value, and a new zero-`s` rejection; the nonce range check and the zero-`X` check already existed in `baseline`. |

The `baseline` ladder body is 5 `modSquare_fast` and 9 `modMult_fast` calls per bit
(`XYcZ_addC()` is 5M+3S and `XYcZ_add()` is 4M+2S), whereas the current
`jacobian_add_mixed()` alone already contains 3 `modSquare_fast` and 8
`modMult_fast` calls plus a doubling, before the outer doubling and the mask selections.
Those extra field operations and the complete exception handling are the structurally
confirmable part of the increment.

Counting those high-level field multiply/square entries per main-loop bit, the ladder's
14 (9M+5S) becomes 16M+11S = 27 for the a=-3 curves (two `jacobian_double()` of 4M+4S each
plus the generic `jacobian_add_mixed()` of 8M+3S) and 14M+11S = 25 for secp256k1
(`double_jacobian_secp256k1` is 3M+4S); because `uECC_SQUARE_FUNC=0` turns each squaring
into a `uECC_vli_modMult_fast` call, S counts as one M. That 14 -> 27 (14 -> 25 on
secp256k1) per-bit count shows the main-loop field work nearly doubling, but a call-count
ratio must not be converted into a timing ratio or a contribution share, and it counts
main-loop source calls only: initialization, `jacobian_from_affine()`, `jacobian_to_affine()` and
the modular inversion are excluded, modular add/sub and the mask selects are not counted,
and it is neither a hardware cycle count nor a measured share of the times in the table
above.

- The extra validation is real in-library work inside the timed region, but no ablation
  separated its share from the point-operation rewrite, so no percentage and no single
  dominant cause is claimed. In particular, `verify` has the smallest ratio of the five
  (1.64–1.72×), so the whole 1.6–2.x range must not be attributed to input validation.
- More `JacobianPoint` locals, scratch arrays, mask selects and copies raise stack use and
  data movement; the recorded `O2`/`lib2` builds also show a larger `uECC` code size and a
  larger largest single frame than `baseline` (see
  [`docs/qemu-performance.md`](docs/qemu-performance.md)). Register pressure/spilling and
  memory traffic are *possible* contributors and were **not** profiled separately, so they
  are not a measured attribution.
- The boundary fix turned an exceptional-only fallback (the `mid` revision's
  `binary_double_and_add()` for problematic scalars) into one unified path, so ordinary
  valid inputs now also pay the full candidate cost; that is why ordinary-input benchmarks
  regress. Calling this the "main source" is a source-structure judgement, not a per-item
  hardware cycle profile.
- Not covered by this table: `uECC_sign_deterministic` (RFC 6979 HMAC/nonce
  canonicalization is not an explanation of the ordinary `sign` row). The native
  little-endian packing fix is not the source of these numbers either, because the
  benchmark builds use the big-endian default (`uECC_VLI_NATIVE_LITTLE_ENDIAN=0`). Checks
  or output handling outside the timed region are harness cost, not library cost.
- Retained conclusion: a fixed point-operation schedule is not an overall constant-time
  guarantee, and speed must not be recovered by restoring incomplete point operations
  (the co-Z ladder's degenerate-point failures) or a variable-time secret-scalar fallback.
  Accurate shares require finer profiling or ablation at equal correctness; this section
  asserts no absolute performance number beyond the measured table above.

### Compatibility and Security Notes ###

All scalar-multiplication entry points use the same fixed point-operation
schedule. Each bit computes both doubling and addition candidates and selects
with masks. Equal points, opposite points and infinity are handled explicitly;
there is no exceptional-secret-scalar fallback or scalar-indexed point table.
Random initial Jacobian coordinates are retained when an RNG is configured.
Verification handles `Q=G`, `Q=-G` and intermediate infinity without incomplete
co-Z precomputation. ECDH and verification reject invalid public points.

**This is not an overall constant-time guarantee.** Field arithmetic, curve
reduction, doubling internals and modular inversion still have data-dependent
behavior, and compiler-generated code has not been constant-time audited.
Key/nonce validation and signing retries also vary the total API work. With no
RNG, coordinate and inverse blinding are unavailable. Passing functional tests,
ASan or UBSan does not establish resistance to timing, cache, power or fault
attacks. Use an independently audited implementation when those properties are
required; leaking a signing nonce can compromise the long-term private key.
The more complete point operations also increase stack use and execution time;
measure both on the actual MCU/toolchain before deployment.

Deterministic signing now uses RFC 6979 `int2octets`, `bits2octets` and big-endian
candidate decoding. **Its output changes from the former RFC-6979-like algorithm.**
Native little-endian mode changes the public API byte order only; HMAC inputs
and hash-callback outputs use the canonical RFC/digest octet encoding. RNG
failures abort signing rather than silently selecting a different deterministic
nonce. The secp160r1 signature format remains two 20-byte components; candidates
whose `s` needs 21 bytes are retried, so this format cannot represent every
standard secp160r1 signature.

Byte API buffers remain tightly packed and need no word padding, including the
21-byte secp160r1 private key and 20-/28-byte coordinates. Decompression retains
its legacy void API: it is not validation. Call `uECC_valid_public_key()` before
using an untrusted decompressed point outside the validating ECDH/verify APIs.

### Compilation Notes ###

 * Should compile with any C/C++ compiler that supports stdint.h (this includes Visual Studio 2013).
 * If you want to change the defaults for any of the uECC compile-time options (such as `uECC_OPTIMIZATION_LEVEL`), you must change them in your Makefile or similar so that uECC.c is compiled with the desired values (ie, compile uECC.c with `-DuECC_OPTIMIZATION_LEVEL=3` or whatever).
 * When compiling for a Thumb-1 platform, you must use the `-fomit-frame-pointer` GCC option (this is enabled by default when compiling with `-O1` or higher).
 * When compiling for an ARM/Thumb-2 platform with `uECC_OPTIMIZATION_LEVEL` >= 3, you must use the `-fomit-frame-pointer` GCC option (this is enabled by default when compiling with `-O1` or higher).
 * When compiling for AVR, you must have optimizations enabled (compile with `-O1` or higher).
 * When building for Windows, you will need to link in the `advapi32.lib` system library.
