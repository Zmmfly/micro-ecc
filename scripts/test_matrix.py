#!/usr/bin/env python3
"""Run edge regressions across word sizes and API byte orders with Xmake.

Each variant has its own build and XMAKE_CONFIGDIR under build/matrix/;
the normal project configuration is not changed. --sanitize requires GCC/Clang.
"""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import time


CURVES = ("secp160r1", "secp192r1", "secp224r1", "secp256r1", "secp256k1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sanitize", action="store_true", help="enable ASan and UBSan (GCC/Clang)")
    parser.add_argument("--single-curves", action="store_true", help="also test each curve compiled alone")
    parser.add_argument("--word-sizes", nargs="+", type=int, choices=(1, 4, 8), default=(1, 4, 8))
    parser.add_argument("--byte-orders", nargs="+", type=int, choices=(0, 1), default=(0, 1),
                        help="uECC_VLI_NATIVE_LITTLE_ENDIAN values")
    args = parser.parse_args()
    xmake = shutil.which("xmake")
    if not xmake:
        parser.error("xmake was not found on PATH")
    root = Path(__file__).resolve().parent.parent
    groups = ("all",) + (CURVES if args.single_curves else ())
    passed = 0
    for group in groups:
        for word_size in args.word_sizes:
            for byte_order in args.byte_orders:
                name = f"{group}-word{word_size}-native{byte_order}"
                if args.sanitize:
                    name += "-sanitize"
                directory = root / "build" / "matrix" / name
                directory.mkdir(parents=True, exist_ok=True)
                flags = [f"-DuECC_WORD_SIZE={word_size}",
                         f"-DuECC_VLI_NATIVE_LITTLE_ENDIAN={byte_order}"]
                if group != "all":
                    flags += [f"-DuECC_SUPPORTS_{curve}={int(curve == group)}" for curve in CURVES]
                ldflags = []
                if args.sanitize:
                    flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                              "-fno-omit-frame-pointer"]
                    ldflags += ["-fsanitize=address,undefined"]
                env = os.environ.copy()
                env["XMAKE_CONFIGDIR"] = str(directory / "config")
                env["XMAKE_COLORTERM"] = "nocolor"
                configure = [xmake, "f", "-c", "-m", "release", "-y", "-o", str(directory),
                             "--cxflags=" + " ".join(flags)]
                if ldflags:
                    configure.append("--ldflags=" + " ".join(ldflags))
                commands = (configure, [xmake, "build", "uecc_test_edge_cases"],
                            [xmake, "run", "uecc_test_edge_cases"])
                log_path = directory / "run.log"
                start = time.monotonic()
                print(f"Testing {name} ...", flush=True)
                try:
                    with log_path.open("w", encoding="utf-8") as log:
                        for command in commands:
                            log.write("$ " + " ".join(command) + "\n")
                            log.flush()
                            subprocess.run(command, cwd=root, env=env, stdout=log,
                                           stderr=subprocess.STDOUT, check=True, timeout=300)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                    print(f"FAILED: {name}: {error}\nLog: {log_path}")
                    print(log_path.read_text(encoding="utf-8", errors="replace")[-12000:])
                    return 1
                passed += 1
                print(f"PASS ({time.monotonic() - start:.1f}s)", flush=True)
    print(f"All {passed} configurations passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
