micro-ecc
==========

A small and fast ECDH and ECDSA implementation for 8-bit, 32-bit, and 64-bit processors.

The static version of micro-ecc (ie, where the curve was selected at compile-time) can be found in the "static" branch.

Features
--------

 * Side-channel mitigations in the primary ladder (see compatibility fallback notes below).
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

C++ tests share the GoogleTest entry point in `test/main.hpp`. Only the Crypto++
interoperability target links Crypto++ and fmt; only the OpenSSL interoperability
target links OpenSSL 3 and fmt. The original C tests require none of these packages.

The suites cover key generation, public-key edge cases (`d=1,n-1,n-2`), ECDH,
bidirectional signature interoperability, an RFC 6979 verification vector and
5,000 rounds of signing/verification stress tests. The Crypto++ external-signature
suite skips secp160r1 because of its signature component width; the OpenSSL suite
covers secp192r1, secp224r1, secp256r1 and secp256k1.

### Compatibility Fallback Notes ###

The compatibility implementation includes scalar storage for the explicit high
bit used by the fallback, and Jacobian double-and-add for exceptional co-Z ladder
cases. The ECDH fallback
also restores the original peer point after the ladder overwrites its output;
a regression test compares edge-case secrets against Crypto++ on all five curves.

The double-and-add fallback is **not constant-time**: it branches on
scalar bits and does not preserve the primary ladder's randomized initial-Z
protection. Passing interoperability tests is not a side-channel security audit.
This fallback is not suitable for deployments requiring resistance to timing or
power-analysis side channels. In particular, leaking a signing nonce can compromise
the long-term private key; use a reviewed constant-time implementation in such
security-sensitive deployments.

### Compilation Notes ###

 * Should compile with any C/C++ compiler that supports stdint.h (this includes Visual Studio 2013).
 * If you want to change the defaults for any of the uECC compile-time options (such as `uECC_OPTIMIZATION_LEVEL`), you must change them in your Makefile or similar so that uECC.c is compiled with the desired values (ie, compile uECC.c with `-DuECC_OPTIMIZATION_LEVEL=3` or whatever).
 * When compiling for a Thumb-1 platform, you must use the `-fomit-frame-pointer` GCC option (this is enabled by default when compiling with `-O1` or higher).
 * When compiling for an ARM/Thumb-2 platform with `uECC_OPTIMIZATION_LEVEL` >= 3, you must use the `-fomit-frame-pointer` GCC option (this is enabled by default when compiling with `-O1` or higher).
 * When compiling for AVR, you must have optimizations enabled (compile with `-O1` or higher).
 * When building for Windows, you will need to link in the `advapi32.lib` system library.
