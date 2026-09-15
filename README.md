micro-ecc
==========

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
