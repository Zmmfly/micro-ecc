# micro-ecc

[English](README.md) | [简体中文](README.zh_CN.md)

A small C implementation of ECDH and ECDSA for 8-, 32- and 64-bit processors.
Start with the porting guide, then check interoperability and total resource costs.
Repository tests, security notes and historical measurements follow.

## Use micro-ecc in your project

Start with **P-256 (`secp256r1`, also called `prime256v1`) + SHA-256 + the default
big-endian API**, then trim curves or tune your build. The 32/64-byte sizes below
apply only to P-256.

### 1. Copy the files and add the source

Keep these files together, add their directory to the include path, and **compile
only `uECC.c` as a C source file**:

```text
uECC.c  uECC.h  uECC_vli.h  types.h
curve-specific.inc  platform-specific.inc
asm*.inc   (keep all assembly include files from the repository root)
```

The library includes `.inc` files itself; do not compile them separately. Retain
`LICENSE.txt`. Application code only needs `#include "uECC.h"`, but keep `uECC_vli.h` even without the low-level
VLI API. The library needs no heap or OpenSSL/Crypto++ dependency; do not copy the
test suite onto the device. Use a C99 toolchain with `stdint.h`; see Compilation
Notes below for ARM/AVR flags.

### 2. Choose the configuration

Set macros in the project build options for **both `uECC.c` and its callers**;
defining them only in `main.c` does not configure the library.

| Configuration | Default | Porting guidance |
|---|---|---|
| `uECC_SUPPORTS_<curve>` | All five enabled | For P-256 only, keep `uECC_SUPPORTS_secp256r1=1` and set the secp160r1/secp192r1/secp224r1/secp256k1 macros to 0 |
| `uECC_OPTIMIZATION_LEVEL` | `2` | Start here; measure speed, code and stack before changing it |
| `uECC_VLI_NATIVE_LITTLE_ENDIAN` | `0` | Keep this for interoperability; a little-endian CPU does not require setting it to 1 |
| `uECC_PLATFORM` / `uECC_WORD_SIZE` | Auto-detected | Normally leave these alone; if the toolchain cannot use the assembly, try portable C with `uECC_PLATFORM=0` and revalidate |
| `uECC_SUPPORT_COMPRESSED_POINT` | `1` | Set to 0 if public-key compression/decompression is not needed |

Ordinary signing/verification needs no `uECC_ENABLE_VLI_API`; leave dedicated
squaring (`uECC_SQUARE_FUNC`) at its default 0 initially. All options are in
`uECC.h` / `uECC_vli.h`.

### 3. Supply randomness, hashing and keys

- **Randomness:** before key generation or `uECC_sign()`, initialize a platform
  TRNG or reliable CSPRNG, then call `ecc_init()` below. `app_random_bytes` must
  fill every requested byte and return 1, or return 0 on failure. Do not use
  `rand()`, clock ticks or fixed test RNGs. Verification alone needs no RNG or private key.
- **Hashing:** micro-ecc does not hash the message for you. Implement
  `app_sha256` using your SDK, hardware or hash library to produce a 32-byte digest.
  Both parties must hash exactly the same serialized message bytes.
- **Keys:** after configuring the RNG, provision a key pair with
  `uECC_make_key(pub, priv, uECC_secp256r1())`, check for return 1 and store it
  securely; do not generate a new key for each message. Use `uECC_compute_public_key()`
  to derive a public key from an existing private key. Never send the private key;
  verification needs a preinstalled or authenticated public key, not one blindly trusted
  because it arrived with the message.

For P-256, the private key is **32 B**, the public key is **64 B `X || Y` without
`0x04`**, and the signature is **64 B `r || s`, not DER**. Check received lengths
and encodings before calling the API. A valid curve point is not proof of its
owner's identity. Query the size APIs when changing curves rather than reusing these lengths.

### 4. Sign and verify a message

The two `app_*` functions below are **adapters you implement, not library APIs**.
Map your SDK's result to 1 for success or 0 for failure. The example shows the call flow:

```c
#include <stddef.h>
#include "uECC.h"

/* Application adapters, NOT micro-ecc functions: 1 = success, 0 = failure. */
extern int app_random_bytes(uint8_t *dest, unsigned size);
extern int app_sha256(const uint8_t *message, size_t length, uint8_t digest[32]);

void ecc_init(void) { /* Call once, after the platform RNG is ready. */
    uECC_set_rng(app_random_bytes);
}

/* P-256, default big-endian API; caller supplies correctly sized buffers. */
int sign_message(const uint8_t private_key[32], const uint8_t *message,
                 size_t length, uint8_t signature[64]) {
    uint8_t digest[32];
    if (app_sha256(message, length, digest) != 1) {
        return 0;
    }
    return uECC_sign(private_key, digest, sizeof(digest), signature, uECC_secp256r1());
}

int verify_message(const uint8_t trusted_public_key[64], const uint8_t *message,
                   size_t length, const uint8_t signature[64]) {
    uint8_t digest[32];
    if (app_sha256(message, length, digest) != 1) {
        return 0;
    }
    return uECC_verify(trusted_public_key, digest, sizeof(digest), signature,
                       uECC_secp256r1());
}
```

**Signer:** load the stored private key → hash the message → sign → send the message
and signature only after return 1. **Verifier:** select the trusted public key and
check lengths → hash the received message again → verify → accept only on return 1.
Do not consume outputs after return 0. A verification-only build needs just
`verify_message()` and the SHA-256 adapter; omit the example's `ecc_init()`,
`sign_message()` and RNG adapter.

For repeatable signatures, use `uECC_sign_deterministic()` with a supplied
`uECC_HashContext`; a secure RNG is still recommended for blinding. See `uECC.h`
for that interface. Signatures do not encrypt messages or prevent replay by themselves;
include and check a sequence number/version in the signed data when replay protection is needed.

## Compatibility with the original version

**Conclusion:** normal-case bidirectional interoperability was
verified for the default compact big-endian API
(`uECC_VLI_NATIVE_LITTLE_ENDIAN=0`), not unconditional backward compatibility for
all inputs. No claim is made for the original native-little-endian padding/layout,
low-level VLI interoperability or real MCU/AVR execution from these host tests.

**Recorded result: OPT07 `de74866` versus original `541b3a7`.** On Linux with
GCC 15.2.0 and Clang 21.1.8, the original was built without patches and OPT07
from its own working-tree snapshot. The matrix covers all five curves, all nine old/new
1-, 4- and 8-byte word-size pairs, and three message cases per curve:
**18/18 workers accepted, 270 normal cases, 8,892 checks passed, zero unexpected
failures**.

- Public-key bytes agree with an independent reference; keys generated by either
  version can be recomputed by the other. Cross-version ECDH secrets agree.
- Randomized and deterministic signatures verify in both directions, including
  self-verification and independent-reference checks. Compressed public keys
  round-trip through the other implementation.
- In this corpus, all **270 deterministic signature byte comparisons differed**,
  but each implementation repeated its own signature consistently and both
  versions verified the other's signatures. Different deterministic bytes are
  therefore **not** a wire-format incompatibility; byte-for-byte signature
  expectations from the old RFC-6979-like implementation must not be assumed.

**Known original-version limitations remain:**

1. For `d=1` on all five curves, the original rejects public-key generation;
   the current version correctly produces G.
2. For secp256r1 with `Q=G`, message representative `e=1` and nonce `k=7`, the
   current verifier accepts the independently valid signature, while the original
   verifier incorrectly rejects it.

The run separately confirmed **108 expected legacy-limit observations** (six
curve-specific checks repeated across 18 workers). These confirm old failures;
**they are not counted as successful interoperability**.

## OpenSSL and Crypto++ interoperability

**Conclusion:** the repaired implementation has
passed key/public-key consistency, ECDH and bidirectional ECDSA signature tests
within the suites' documented curve coverage. The OpenSSL suite covers
secp192r1, secp224r1, secp256r1 and secp256k1. Use the same curve and message
hash, and convert representations correctly: the default micro-ecc API takes
raw private scalars, public keys as `X || Y`, and signatures as `r || s`.
PEM/DER key containers and DER-encoded signatures must be parsed/converted first;
they cannot be passed directly as these raw buffers.

This does **not** mean the original version is generally incompatible with
OpenSSL or Crypto++. Normal inputs can interoperate, but its known boundary bugs
can reject a valid signature or fail public-key generation (see the original-version
results above). These are implementation defects, not a different ECDSA protocol.
Nor does this claim that the original was run through the full current
OpenSSL/Crypto++ suites: the pinned-original regression is a separate test.

In particular, secp160r1 has a 161-bit order while micro-ecc retains **20 bytes
per signature component**. An external component must fit that width; never
silently truncate a larger value. The dedicated Crypto++ external-signature suite
skips this curve and the OpenSSL suite excludes it, so their passing results must
not be extended to unconditional secp160r1 signature compatibility. Byte-for-byte
equality of deterministic signatures is separate from successful verification.

## Performance and resources versus the original

**Conclusion:** most private-operation configurations are near the original's
speed or slightly faster, and verification has a clear net gain. Code and stack
remain larger: this is not an across-the-board faster-and-smaller replacement.
The following is a **direct OPT07 `de74866` versus original `541b3a7` measurement**.
Ticks are QEMU virtual SysTick values, not physical MCU cycles. Stack numbers
are observed written high-water marks, not worst-case bounds.

### Speed

Negative tick changes mean fewer ticks; positive changes mean more.

| Operation | Tick change range | Median paired change | Faster / slower pairs |
|---|---:|---:|---:|
| compute_public | −10.58%…+1.63% | −1.19% | 47 / 7 |
| shared_secret | −10.77%…+1.65% | −1.11% | 47 / 7 |
| sign | −9.17%…+1.17% | −1.14% | 47 / 7 |
| verify | −15.71%…−6.65% | −12.94% | 54 / 0 |
| make_key | −10.44%…+1.68% | −1.20% | 47 / 7 |

**242 pairs are faster and 28 are slower.** The four private operations have
median tick reductions of about **1.1%–1.2%**; verification improves by
**6.65%–15.71%**. Medians are across measured configuration pairs, not all inputs.
`sign` measures randomized signing, not RFC 6979 deterministic signing.

### Resources

| Resource | Absolute increase over original | Relative increase |
|---|---:|---:|
| Written-stack high-water | +16…+344 B | +1.778%…+40.625% |
| Library object text | +1,446…+11,056 B | +9.230%…+37.621% |
| Benchmark ELF ROM | +1,532…+11,412 B | +9.149%…+30.092% |
| Static RAM | 0 B | 0% |

**The single-round +12.955% stack figure is OPT07 versus OPT06. It is not the
cumulative change from the original, and the per-round 15% budget is not a
cumulative 15% limit.** For a representative M4/P-256/O2/lib2/all build,
compute_public changes from 158921 to 156841 ticks (−1.31%), but stack rises from
836 to 1076 B (+28.71%); verify changes from 187692 to 170577 ticks (−9.12%),
with stack 876→916 B (+4.57%).

Only the five common operations that succeeded on both sides enter the speed
table. The original fails the separate `d=1` diagnostic in **54/54 configurations**;
OPT07 passes all 54, and no ratio is assigned to the original's failed path.

<details>
<summary>Measurement scope, resource examples and limitations</summary>

This is a separate measurement of **OPT07 `de74866` against the unmodified
original `541b3a7`**, not against OPT06 and not a multiplication of earlier
percentage ranges. The matched M0/M4 matrix uses the same firmware, toolchain
and build options: seven groups, **108 builds, 324 QEMU processes, 270 successful
common-operation pairs and 54 resource configurations**, with three processes
and three iterations per configuration/revision.

The five main groups cover all five curves: O2/lib2/all, O3/lib2/all,
O3/lib4/all, Os/lib2/all and O2/lib2/single. Two VLI-enabled P-256 groups add
O2/lib2/all and O3/lib4/all; these still time the named high-level APIs, not raw
VLI point multiplication. The tables report tick changes relative to the original.

All 270 operation pairs use more written stack, and all 54 resource configurations
have more code. The largest relative stack increase includes M0/secp192r1/Os/lib2/all
ECDH: **768→1080 B (+40.625%)**. Maximum byte and percentage increases need not
come from the same cell. The largest code-growth configuration is VLI=1,
M0/P-256/O3/lib4: object text **29388→40444 B**, benchmark ELF ROM **37924→49336 B**.
The ELF includes the benchmark firmware; its whole file size additionally includes
debug information and is not Flash usage.

The original fails the separate `d=1` diagnostic in **54/54 configurations**;
OPT07 passes all 54. No timing ratio is assigned to that failed original path.
The strict whole-run comparator rejects these original failure records, which
were retained; the five main operations were paired separately only after both
sides passed correctness, sample/repeat and timer/stack guards. None of their
270 pairs was discarded. This does not mean the original passed every test.

The original already had coordinate blinding; the differences
must not be attributed to an absence of blinding there. More complete point
handling, validation and encoding/RFC 6979 fixes are part of the current
implementation, but the measured cost is not proof that every equivalent repair
must cost this much or that optimization has reached a ceiling. These are QEMU
virtual ticks and observed written-stack peaks, not silicon cycles or worst-case
bounds. The direct-run evidence is retained locally under `build/opt07-vs-original/`.

</details>

For the OPT07-versus-OPT06 incremental results, proofs and resource trade-offs,
see the [OPT07 report](docs/performance-opt07.md). Earlier rounds are retained in
the historical appendix below; their range endpoints must not be combined.

## OPT11: P-256-focused resource refinement

OPT11 resumes from `93ff395` for the P-256-only footprint. With ARM GCC 14.2.1,
`-Os`, library level 2 and Word4, retained library ROM falls by **128 B / 146 B**
on M0/M4, and the complete benchmark image falls by **636 B / 196 B**. Signing
stack is unchanged; verification uses **32 B less**. Sign/verify virtual ticks
and direct guest instruction counts also decrease. These are not silicon cycles
or worst-case stack bounds. Flash is still above the compatibility-only
`4d2f412` baseline, and the wider matrix has small, explicitly recorded
regressions. See the [OPT11 report](docs/resource-opt11.md) for the exact source
identity, configurations, validation, trade-offs and reproducible commands.

## OPT10 pause decision (historical)

The following records the earlier pause decision, not the current branch status.

The resource rounds OPT08 (`3753768`), OPT09 (`8ad3953`) and OPT10 (`c7e9e83`)
on top of OPT07 are complete. As of OPT10, **further optimization in this
direction has hit diminishing returns and is paused**. The remaining candidate
pool was exhausted with prototype evidence: the stack frames of the windowed
multiplication are at their algorithmic floor (4 field arrays plus compiler
spill; two correct 3-array prototypes do not shrink the frame), dead-code
guards add nothing (GCC IPA constant propagation already reclaims them),
inline-strategy corrections were harvested in OPT09/OPT10, and every
"share a hot leaf to save size" variant measurably blows the performance gate.

Final OPT10 versus the original upstream `541b3a7` (QEMU virtual ticks,
text from `arm-none-eabi-size`, stack from the firmware high-water):

| Metric | Result |
|---|---|
| `uECC.o` text | M0-O2 14924 B (+11.8% vs upstream), M4-O2 14464 B (+13.3%), M0-O3 28892 B (+8.5%), **M4-O3 25380 B (−13.1%)**, M0-Os 10688 B (+15.8%), M4-Os 10404 B (+14.7%) |
| Ticks (candidate/upstream) | **verify 0.845…0.949 (5–16% faster)**; secp256k1 private ops ≈0.91; secp256r1 ≈0.99…1.00; secp160r1/192r1 private ops 0.99…1.02 (O2), up to 1.07 (O3) |
| Stack (O2, vs upstream) | verify +32…+64 B; private-key operations +208…+256 B (the radix-8 window table cost accepted in OPT07) |

Round-by-round `uECC.o` text at M0-O2 (same toolchain): OPT07 16032 B →
OPT08 −224 B → OPT09 −1108 B → OPT10 −104 B, with OPT10's remaining five
directions (stack reclaim, verify path, mmod sharing, vli_set bypass/revert,
copy merge) all falsified by prototypes. See the [OPT08](docs/resource-opt08.md),
[OPT09](docs/resource-opt09.md) and [OPT10](docs/resource-opt10.md) reports for
the paired matrices and the falsified-direction archives. Any future work
should re-validate under a different toolchain (Clang/IAR/Keil) or on real
silicon rather than continue squeezing GCC/ARM code generation.

## Building this repository

The BSD 2-clause library supports secp160r1, secp192r1, secp224r1, secp256r1
and secp256k1, with optional GCC assembly for AVR/ARM/Thumb. API details are in `uECC.h`.

<details>
<summary>Other integration routes and point formats</summary>

The compile-time single-curve static version is in the `static` branch.
Arduino users can use Library Manager (**Sketch** → **Include Library** → **Manage Libraries**);
verify the installed revision before relying on this branch's fixes and measurements.
Compressed points follow [SEC1](http://www.secg.org/sec1-v2.pdf); uncompressed API
points are `X || Y` without `0x04`. Use `uECC_compress()` / `uECC_decompress()` to
convert; verification and ECDH take uncompressed points, and decompression is not validation.

</details>

### Build with Xmake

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

## Running and reproducing tests

### Word-size and byte-order regressions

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

### Original/current interoperability

Test the current working tree against the unmodified original `541b3a7`:

```sh
python3 scripts/test_legacy_interop.py          # five curves, nine old/new word-size pairs
python3 scripts/test_legacy_interop.py --quick  # word4 -> word4
python3 scripts/test_legacy_interop.py --cc cc clang  # both compilers
```

The standalone test requires the pinned Git object or a hash-verified
`--legacy-dir`; nothing is fetched automatically. See
[legacy interoperability](docs/legacy-interoperability.md) for prerequisites,
offline use, output and the precise compatibility limits.

### QEMU benchmarks

Run the bare-metal cross-compiled benchmarks under QEMU:

```sh
# default: secp256r1 x both boards x baseline/mid/worktree, -O2, 3 repeats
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

## Compatibility and Security Notes

**This is not an overall constant-time guarantee.** Field arithmetic, curve
reduction, doubling internals and modular inversion still have data-dependent
behavior, and compiler-generated code has not received a complete constant-time audit.
Key/nonce validation and signing retries also vary the total API work. With no
RNG, coordinate and inverse blinding are unavailable. Passing functional tests,
ASan or UBSan does not establish resistance to timing, cache, power or fault
attacks. Use an independently audited implementation when those properties are
required; leaking a signing nonce can compromise the long-term private key.

### Serialization and deterministic signing

Deterministic signing now uses RFC 6979 `int2octets`, `bits2octets` and big-endian
candidate decoding. **Its output changes from the former RFC-6979-like algorithm.**
The signing guards are unchanged by this optimization: the private-key range
check, the `r mod n` reduction with a non-zero check on the reduced value and the
zero-`s` rejection are still present (the nonce range check and the zero-`X` check
already existed in the historical upstream).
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

<details>
<summary>Private-window, verification and compiler-barrier mechanisms</summary>

Private scalar multiplication in `compute_public`, `shared_secret`, `sign` and
`make_key` uses a fixed signed radix-8 schedule, only after validating `0 < k < n`
and a nonzero order-n point on a supported cofactor-one curve with odd prime n>31.
An odd representative is selected with masks, then each fixed window executes
three doublings and one signed addition. The four Jacobian table entries
P, 3P, 5P and 7P retain initial-coordinate randomization with an RNG; selection
reads fixed addresses rather than indexing memory by a secret digit. Signs are
masked, not secret-dependent point-operation shortcuts. The last window always
computes an additional doubling candidate and selects it by a mask for the
possible equal-point cases. There is no exceptional-secret-scalar fallback.

The recoded scalar temporarily occupies an internal local output buffer only
after the input point has been copied; it is overwritten by the final point
before byte-API output is published. The full-storage VLI `uECC_point_mult` stays
on the original complete one-bit path, accepting arbitrary stored scalars,
infinity and its existing output aliases; it does not use the bounded-window proof.

Verification uses signed NAF digits of its two public scalars and batch-normalized
G+Q/G-Q. It selects among signed G, Q and those combinations using public data.
The mixed core handles equal, opposite and infinity cases completely, including
Q=G and Q=-G, and supports an in-place public accumulator. Storage reuse preserves
secp160r1 order padding and does not overwrite live scalars or point denominators.
The final comparison stays projective: it checks X against r*Z² and, where
r+n<p, (r+n)*Z², rejecting infinity, out-of-field representatives and addition
overflow without a final field inversion. Signing inverse blinding, input
validation, failure propagation and signature guards remain. See the
[OPT07 report](docs/performance-opt07.md) for domain proofs and trade-offs.

Shared selection uses a compiler value barrier, arithmetic equality flags and
XOR-based digit indexing to address the observed branch-based lowering of masks.
The GNU/Clang barrier uses empty inline assembly; other compilers use a volatile
fallback. Selected GCC/Clang ARM code and actual GCC benchmark ELFs were inspected,
not every possible build. A value barrier is not a CPU fence or a side-channel proof.

</details>

## Compilation Notes

These are build guidelines, not a claim that every platform was validated in this revision.

* Should compile with any C/C++ compiler that supports stdint.h (this includes Visual Studio 2013).
* If you want to change the defaults for any of the uECC compile-time options (such as `uECC_OPTIMIZATION_LEVEL`), you must change them in your Makefile or similar so that uECC.c is compiled with the desired values (ie, compile uECC.c with `-DuECC_OPTIMIZATION_LEVEL=3` or whatever).
* When compiling for a Thumb-1 platform, you must use the `-fomit-frame-pointer` GCC option (this is enabled by default when compiling with `-O1` or higher).
* When compiling for an ARM/Thumb-2 platform with `uECC_OPTIMIZATION_LEVEL` >= 3, you must use the `-fomit-frame-pointer` GCC option (this is enabled by default when compiling with `-O1` or higher).
* When compiling for AVR, you must have optimizations enabled (compile with `-O1` or higher).
* When building for Windows, you will need to link in the `advapi32.lib` system library.

## Historical optimization details

Current conclusions are above. The appendix preserves earlier baselines, tables
and instruction-count analysis for traceability; it is not a new OPT07 measurement.

<details>
<summary>Expand OPT07 incremental results and OPT03–OPT06 history</summary>

> **Latest optimization (OPT07, based on OPT06 `352981c`).** All 270 common-API
> pairings improve: the four private-scalar operations use **9.347%–15.691% fewer**
> QEMU virtual SysTick ticks, and verification **0.833%–3.619% fewer**. Maximum
> measured written-stack growth is **12.955%** (largest absolute increase: 128 B);
> verification changes by −16…+8 B, and static RAM is unchanged. Code grows in
> all 54 configurations: object text **+4.245%–20.132%**, complete ELF ROM
> **+2.481%–9.737%**. Shared mask-selection hardening costs raw VLI point
> multiplication **0.016%–1.934% more ticks**, with −8…+8 B stack changes.
> This is not an all-API speedup or a recovery of OPT06's older VLI slowdown.
> See [the OPT07 report](docs/performance-opt07.md) for the full paired matrix,
> compiler-codegen checks, rejected variants and limitations. These are emulator
> measurements, not silicon cycles or worst-case bounds.

The historical OPT03 comparisons in this appendix document its time and stack costs against
upstream `541b3a7` and the earlier feature-complete revision. OPT04 compares
against `05aaf97`; OPT06 compares directly against OPT04 `bb4b3d8`, not OPT05.
OPT07 compares against OPT06 `352981c`; it does not merge the OPT05 branch.
Do not conflate those baselines or combine aggregate range endpoints. Re-measure
time and stack on the actual MCU/toolchain before deployment.

> **Previous optimization (OPT06, based directly on OPT04).** Against `bb4b3d8`,
> the four common private-scalar operations use **11.999%–18.669% fewer** QEMU
> virtual SysTick ticks; verification uses **3.658%–15.378% fewer**. All 270
> common-API pairings improve, with measured written-stack growth at most
> **13.889%** and unchanged static RAM. Object text ranges from **−6.356% to
> +12.128%**; complete ELF ROM from **−1.129% to +11.210%**. This is not a
> universal size reduction: raw VLI `uECC_point_mult` also has a separately
> measured **0.40%–2.61% slowdown**. See [the OPT06 report](docs/performance-opt06.md)
> for full data, resource trade-offs and limits. These are fixed-vector emulator
> measurements, not silicon cycles or worst-case bounds. OPT05 is not included.

> **Earlier optimization (OPT04).** Relative to the feature-complete `05aaf97`
> baseline, 270 paired QEMU measurements reduce verification's virtual SysTick
> ticks by **13.296%–17.292%** and the other four measured operations' ticks by
> **0.916%–4.191%**. Written-stack high-water never increases (262 pairings
> decrease, eight are unchanged); static RAM is unchanged. Object text grows by
> at most **1.168%**, and complete ELF ROM by at most **1.237%**. These are fixed-vector
> emulator results, not physical MCU cycles or worst-case bounds. See the complete
> method, compatibility checks and resource trade-offs in
> [`docs/performance-opt04.md`](docs/performance-opt04.md). All tables below remain
> the separate historical OPT03 measurements.

The two comparisons below are the **historical OPT03 measurement**, both in
QEMU-simulated SysTick ticks under a fixed `-icount shift=0,align=off,sleep=off`.
They describe the OPT03 revision `674b800` and are not re-measured for later
changes. Both take the accepted OPT03 library
as the numerator, measured under the bench runner's `worktree` label with the frozen
`uECC.c` SHA-256
`bf78fed69aa9cc60c88a732912de687b7b9db8ad999181cff85260285d6c77b4`. **Table 1**
divides it by its pre-optimization baseline
`8a385c57ae594bf3ccc0b3a61f78bd1baa4d269b`, whose library sources are identical to
the historical `4d2f412db6ae`; **Table 2** divides it by the historical upstream
`541b3a78026420a3e369c4c9281c396b5e531113`. **The two tables use different
denominators** and are not one series: their aggregate range endpoints must not be
multiplied or divided to derive a further ratio, and a column-to-column ratio
difference must not be read as the absolute speed of a different optimization
setting. A third measurement, in a deliberately different unit (guest instruction
counts rather than ticks), is reported in *Direct instruction-count verification*
below.

#### Table 1: OPT03 relative to the pre-optimization baseline

`r` is the OPT03 tick count divided by the pre-optimization tick count for the same
board, curve, compiler optimization, library optimization, curve configuration and
operation; the tick reduction is `(1 - r) * 100%`, so `0.700×` means 30.0% fewer
ticks. The two figures of a cell are each printed in ascending order
**independently**: the ratio range runs from the smallest to the largest ratio, and
the reduction range runs from the smallest to the largest reduction (the figures in
a pair therefore belong to opposite ends of the observed range).

| operation        | `-O2` / lib2 / all               | `-O3` / lib2 / all               | `-O3` / lib4 / all               |
| ---------------- | -------------------------------- | -------------------------------- | -------------------------------- |
| `compute_public` | 0.691–0.715× (28.5%–30.9% fewer) | 0.690–0.716× (28.4%–31.0% fewer) | 0.677–0.716× (28.4%–32.3% fewer) |
| `shared_secret`  | 0.691–0.715× (28.5%–30.9% fewer) | 0.691–0.716× (28.4%–30.9% fewer) | 0.678–0.716× (28.4%–32.2% fewer) |
| `sign`           | 0.705–0.727× (27.3%–29.5% fewer) | 0.706–0.729× (27.1%–29.4% fewer) | 0.706–0.736× (26.4%–29.4% fewer) |
| `verify`         | 0.699–0.717× (28.3%–30.1% fewer) | 0.699–0.718× (28.2%–30.1% fewer) | 0.694–0.718× (28.2%–30.6% fewer) |
| `make_key`       | 0.691–0.715× (28.5%–30.9% fewer) | 0.690–0.716× (28.4%–31.0% fewer) | 0.677–0.716× (28.4%–32.3% fewer) |

#### Table 2: OPT03 relative to the historical upstream `541b3a7`

`r` is the OPT03 tick count divided by the `541b3a7` tick count for the
same board, curve, compiler optimization, library optimization, curve
configuration and operation, and the printed change is `(r - 1) * 100%` **with its
sign kept**: `+29.4%` means OPT03 needs 29.4% more ticks than the
historical upstream for that pairing. Nothing in this table is pre-assumed to
rise or fall.

| operation        | `-O2` / lib2 / all           | `-O3` / lib2 / all           | `-O3` / lib4 / all           |
| ---------------- | ---------------------------- | ---------------------------- | ---------------------------- |
| `compute_public` | 1.294–1.386× (+29.4%–+38.6%) | 1.297–1.392× (+29.7%–+39.2%) | 1.297–1.436× (+29.7%–+43.6%) |
| `shared_secret`  | 1.295–1.388× (+29.5%–+38.8%) | 1.298–1.394× (+29.8%–+39.4%) | 1.298–1.434× (+29.8%–+43.4%) |
| `sign`           | 1.273–1.355× (+27.3%–+35.5%) | 1.271–1.359× (+27.1%–+35.9%) | 1.260–1.359× (+26.0%–+35.9%) |
| `verify`         | 1.159–1.202× (+15.9%–+20.2%) | 1.160–1.203× (+16.0%–+20.3%) | 1.164–1.205× (+16.4%–+20.5%) |
| `make_key`       | 1.294–1.386× (+29.4%–+38.6%) | 1.297–1.392× (+29.7%–+39.2%) | 1.297–1.436× (+29.7%–+43.6%) |

#### Reading both tables

The three columns are the three complete five-curve configurations (compiler
`-O2` with `uECC_OPTIMIZATION_LEVEL=2`; compiler `-O3` with
`uECC_OPTIMIZATION_LEVEL=2`, the library's default level; compiler `-O3` with
`uECC_OPTIMIZATION_LEVEL=4`). Each cell is the observed range over the **10**
pairings of that operation in that configuration (2 boards × 5 curves), not a
single curve and not a hand-picked extreme. **Each table and each column uses its
own denominator**, so ratios must not be compared across columns or across tables
to judge absolute speed: a higher optimization level can make the compared
revisions faster while the ratio between them still changes.

The values are QEMU-simulated SysTick ticks under a fixed
`-icount shift=0,align=off,sleep=off`, **not** real-silicon cycles, **not**
latency or throughput, and a percentage figure is **not** a throughput change. Each
cell covers the fixed dense vectors of that configuration (3 independent QEMU
processes × 3 iterations per process); it is an observation range, not an average
over all inputs and not a worst-case bound. Only ordinary operations that both
compared revisions validate successfully are used; the known `541b3a7` `d=1`
failure (`compute_public_d1`) is excluded, and `compute_public_d1` /
`verify_negative` never enter a ratio. All five curves are compiled into every
build, which is what makes the Cortex-M4 `uECC_OPTIMIZATION_LEVEL=4` path
effective; on the Cortex-M0 that level has no additional effect. Ratios are rounded
to three decimals and percentages to one decimal.

The P-256 `-Os` measurement and the supplementary builds with
`uECC_ENABLE_VLI_API=1` are deliberately **not** part of either table, and the
VLI-enabled figures are never mixed into the default-matrix cells. Per-cell ticks,
stack, code size and per-configuration data for OPT03 are in
[`docs/performance-optimization.md`](docs/performance-optimization.md); the
historical record and methodology are in
[`docs/qemu-performance.md`](docs/qemu-performance.md).

#### Resources measured with table 1

Over the same 150 main-matrix operator pairings (2 boards × 5 curves × 3
configurations × 5 operations): virtual ticks fall in every pairing, by
**26.389%–32.292%**; the firmware-measured written-stack high-water falls by
**248–552 B** on those pairings (the P-256 `-Os` measurement falls by 184–384 B
against its own baseline); and static RAM is unchanged (`data`+`bss` identical
before and after in every recorded build).

Code size is not a uniform win, and the exceptions are stated rather than hidden.
The `-O2`, `-O3` and `-O3`/lib4 builds reduce both object `text` and complete-ELF
ROM load (`-O2`: -88 B on the Cortex-M0 and -36 B on the Cortex-M4; `-O3`:
-512 B / -384 B; `-O3`/lib4: -512 B / -448 B). In contrast, the P-256 `-Os`
measurement shows object `text` **+8 B** (Cortex-M0) and **+4 B** (Cortex-M4) with
a complete-ELF ROM load of **+8 B** / **+4 B**, and the supplementary
`uECC_ENABLE_VLI_API=1` Cortex-M4 `-O2` build shows object `text` **+4 B** while
its complete-ELF ROM load is unchanged (`22944` → `22944`). OPT03 is therefore
**not** a strict Pareto improvement across all configurations. The complete ELF
*file* size also contains debug and symbol data that is never loaded; it is not
loadable ROM or RAM and is not reported as such here.

#### Where the overhead comes from

This is a source-level explanation of the shape of both tables, not a
per-instruction profile. It describes the OPT03 revision `674b800`, so the
verification mechanism and the public-policy table below are retained here as the
historical explanation of those measurements; the current verification path is
described under *Compatibility and Security Notes*. The historical upstream
`541b3a7` multiplies with a co-Z
Montgomery ladder whose per-bit body is `XYcZ_addC()` plus `XYcZ_add()`; the fixed
revision lineage (`8a385c57` / `4d2f412` and OPT03) instead uses
complete Jacobian point operations with per-bit mask selection and adds explicit
input validation. The timed region is the library call itself (`op->fn()` in
`bench/qemu/bench.c`), so in-library validation and point work are counted while
the harness's output checks and reporting are not.

Three point-operation policies replace the previous single unconditional path. The
policy is fixed by the call site — **never** selected from secret scalar bits or
from the scalar's bit length:

| policy  | entry points                                                                                                                                                                                                    | per-bit work                                                                                                                                                                                                                                                                                         |
| ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| bounded | `compute_public`, `shared_secret`, `sign`, `make_key`; `0 < k < n` is validated and the point is a valid non-zero order-`n` point (`G`, or a validated public key) on a supported odd-order, cofactor-one curve | inside that proven call domain the running accumulator cannot equal the point being added, so the addition's doubling candidate is not computed; the outer accumulator doubling, the generic mixed addition, its opposite-point and infinity handling and the mask selection all still run every bit |
| full    | `uECC_point_mult`, i.e. the full-storage VLI API with arbitrary stored scalars                                                                                                                                  | unconditionally computes the generic addition *and* the doubling candidate, then selects with masks; the bounded argument does not apply (for example to `n+2`)                                                                                                                                      |
| public  | `verify` only                                                                                                                                                                                                   | Uses the public intermediate-coordinate test H=0 and R=0 to decide whether to compute the doubling candidate; for finite inputs this is the equal-point case, while subsequent infinity masks retain priority. This is not a special case restricted to public keys Q=±G.                            |

Counting high-level field multiply/square entries per main-loop bit: the
`jacobian_add_mixed()` generic path is 3 `modSquare_fast` and 8 `modMult_fast`
calls (11 with `uECC_SQUARE_FUNC=0`, which makes every squaring a
`uECC_vli_modMult_fast` call), and the curve doubling is 4M+4S = 8 for the a=-3
curves and 3M+4S = 7 for secp256k1:

| revision                                  | private-domain entry points, per bit                         |
| ----------------------------------------- | ------------------------------------------------------------ |
| pre-optimization (`8a385c57` / `4d2f412`) | 8 + 8 + 11 = **27** (a=-3) / 7 + 7 + 11 = **25** (secp256k1) |
| current (OPT03)                           | 8 + 11 = **19** (a=-3) / 7 + 11 = **18** (secp256k1)         |

The documented step is therefore that OPT03 **removes** one doubling candidate per
bit on the validated private paths (27 -> 19 for the a=-3 curves, 25 -> 18 for
secp256k1), leaving the remaining per-bit doubling, addition, infinity/opposite
handling and mask selection in place, and additionally makes accumulator doubling
in place: `jacobian_double(out, p)` now accepts `out == p`, so the
scalar-multiplication accumulator and `verify`'s accumulator no longer need a
separate `doubled` temporary or a post-doubling copy.
These counts are main-loop source call counts only: initialization,
`jacobian_from_affine()`, `jacobian_to_affine()` and the modular inversion are
excluded, modular add/sub and the mask selects are not counted, and a call-count
ratio must not be converted into a timing ratio, a contribution share or a
hardware cycle count.

- The validation work inside the timed region (`uECC_valid_point()` on the
  peer/public point, the private-key range check, the `r mod n` reduction with its
  non-zero check, the zero-`s` rejection) is real library cost, but no ablation
  separated its share from the point-operation work, so no percentage and no single
  dominant cause is claimed. The nonce range check and the zero-`X` check already
  existed in the historical upstream. `verify` still has the smallest ratio of the
  five operations in table 2, so its range must not be attributed to input
  validation.
- Complete point operations use more `JacobianPoint` locals, scratch arrays, mask
  selects and copies, while in-place doubling removes one temporary; the net effect
  is the measured stack *decrease* in table 1's measurement, not a predicted figure.
- Not covered by these tables: `uECC_sign_deterministic` (RFC 6979 HMAC/nonce
  canonicalization is not an explanation of the ordinary `sign` row), and the native
  little-endian packing fix, which cannot contribute here because the benchmark
  builds use the big-endian default (`uECC_VLI_NATIVE_LITTLE_ENDIAN=0`). Checks or
  output handling outside the timed region are harness cost, not library cost.
- Retained conclusion: a fixed point-operation schedule is not an overall
  constant-time guarantee, and speed must not be recovered by restoring incomplete
  point operations (the co-Z ladder's degenerate-point failures) or a
  variable-time secret-scalar fallback. Accurate shares would require finer
  profiling or ablation at equal correctness.

#### Earlier revision comparison

The previous version of this section compared the then-current `4d2f412db6ae`
against the historical `541b3a7`; that ratio ranged from 1.644× (`verify`, `-O2`) to
2.115× (`shared_secret`, `-O3`/lib4). Those numbers are unchanged and remain fully
recorded, including per-cell ticks, code size, stack figures, the `mid`
(`7429e1603d51`) column and the `-Os` trade-off, in
[`docs/qemu-performance.md`](docs/qemu-performance.md). Because `8a385c57` has the
same library sources as `4d2f412`, that report's `worktree` column is exactly the
pre-optimization baseline of table 1 above.

#### Direct instruction-count verification

A separate measurement counts guest instructions directly instead of simulated ticks
and is deliberately kept in its own unit. `scripts/bench_qemu_instructions.py` freshly
exports, cross-compiles and runs the historical upstream `541b3a7` and the OPT03
commit `674b800`; it is **not** a conversion of the tick tables above. It covers
2 boards × 5 curves × the three `all` profiles (`-O2`/lib2, `-O3`/lib2, `-O3`/lib4)
= 60 build cells and 180 independent QEMU processes with 3 iterations each. All five
ordinary operations passed their independent fixture checks in every run, and the
repeats of a cell agreed on the same ELF window. The 30 correctness-only `d=1`
diagnostic rows are excluded: the original revision fails that fixture there, and
those rows carry no ratio at all.

The number is a TCG instruction-start event / attributed instruction slot count
between two marker instructions. The window is the complete op wrapper + uECC public
API + every dynamically executed callee including the callee's own return; the newly
added thunk prologue/epilogue and the markers themselves are outside it. It is **not**
an MCU cycle count, **not** a pipeline-retired count, **not** host time, and it is
**not** derived from ticks. On ARMv7-M an instruction skipped by a false `IT`
condition inside an executed translation block is still counted (calibration
`cal_cond` measured 7 of 7 static instructions); Cortex-M0 has no `IT`. The dynamic
size of that effect is not quantified, so a difference between the two boards'
ratios must **not** be used to estimate an upper bound for it.

Each cell aggregates that operation's 30 pairings across the 3 profiles, the 2 boards and
the 5 curves, with the original and OPT03 measured under the same configuration within
each pairing; the ratio and its percentage belong to
the same pairing and are rounded to three decimals and one decimal respectively, with
the sign kept. The overall range over all 150 pairings is 1.159–1.436×. Range
endpoints must not be multiplied or divided to derive a further ratio or an aggregate
multiple.

| operation        | OPT03 / `541b3a7` instruction-count ratio, all 30 pairings |
| ---------------- | ---------------------------------------------------------- |
| `compute_public` | 1.294–1.436× (+29.4%–+43.6%)                               |
| `shared_secret`  | 1.295–1.434× (+29.5%–+43.4%)                               |
| `sign`           | 1.260–1.359× (+26.0%–+35.9%)                               |
| `verify`         | 1.159–1.205× (+15.9%–+20.5%)                               |
| `make_key`       | 1.294–1.436× (+29.4%–+43.6%)                               |

The direction agrees with the tick measurements: OPT03 is cheaper than the
pre-optimization `8a385c57` (table 1 above and
[`docs/performance-optimization.md`](docs/performance-optimization.md)), while against
the historical upstream `541b3a7` it still needs more instruction events on these
ordinary valid inputs in order to keep the completeness fixes and the current
implementation constraints. This run measured only `541b3a7` and OPT03, so the
reduction relative to `8a385c57` remains established by the tick measurements, not by
these counts. The extra work must not be attributed entirely to input validation. The
counts come from fixed dense vectors; they are not an average over all inputs, not a
worst case, and they support no real-silicon cycle claim.

Exact counts, the P-256 example, the calibration and the reproduction steps are in
[`docs/instruction-comparison.md`](docs/instruction-comparison.md); the long tables
are not duplicated here.

</details>
