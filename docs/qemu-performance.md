# micro-ecc on Cortex-M0/M4 under QEMU: cross-version performance

This document records a reproducible, cross-version comparison of the micro-ecc
library on two emulated Cortex-M targets. It covers the method, the exact
commands, the measured results, and the limitations of those results.

**These are QEMU-simulated measurements, not silicon measurements.** See
[Limitations](#limitations) before quoting any number.

## What is compared

Three source revisions of the library are built with *identical* toolchain,
compiler flags, firmware, linker scripts and fixtures; only the directory that
provides `uECC.c` and the root headers differs. The firmware itself is not part
of the comparison and never changes.

| token | source | commit |
| --- | --- | --- |
| `baseline` | historical upstream baseline | `541b3a78026420a3e369c4c9281c396b5e531113` |
| `mid` | intermediate compatibility port | `7429e1603d51` |
| `worktree` | current working tree (HEAD `4d2f412db6ae`, clean) | `4d2f412db6ae` |

Each revision is materialised from git with `git show` (the working tree is read
directly), restricted to a whitelist of the root-level sources that `uECC.c`
needs: `uECC.c`, `uECC.h`, `uECC_vli.h`, `types.h`, `curve-specific.inc`,
`platform-specific.inc`, `asm_arm.inc`, `asm_arm_mult_square.inc`,
`asm_arm_mult_square_umaal.inc`, `asm_avr.inc`, `asm_avr_mult_square.inc`.
Every exported file is hashed (`sources.json`), and the working-tree export also
records the git HEAD and whether the whitelisted sources were dirty.

Five operations are measured: `compute_public`, `shared_secret`, `sign`,
`verify`, `make_key`. Two further operations are emitted but are **never** part
of a performance table or ratio: `compute_public_d1` (the `d=1` edge case) and
`verify_negative` (a tampered signature must be rejected). They are correctness
guards, and their results are reported separately.

## Targets and toolchain

| board | QEMU machine | CPU | QEMU nominal cpuclk |
| --- | --- | --- | --- |
| micro:bit | `-M microbit` | Cortex-M0 | 16 MHz |
| MPS2 AN386 | `-M mps2-an386` | Cortex-M4 | 25 MHz |

Toolchain used for the recorded run (from `toolchain.json`):

* `arm-none-eabi-gcc` 14.2.1 (rel1)
* `arm-none-eabi-size` 2.45.50
* `qemu-system-arm` 10.2.1

Compilation for every revision and every cell used the same flags:

```
arm-none-eabi-gcc -mcpu=cortex-m0|cortex-m4 -O2|-O3|-Os \
  -std=c99 -mthumb -fomit-frame-pointer -ffunction-sections -fdata-sections \
  -fstack-usage -g3 -Wall -Wextra \
  -DBENCH_CURVE_ID=<1..5> -DBENCH_ITERATIONS=3 \
  [-DuECC_OPTIMIZATION_LEVEL=<0..4>] [-DuECC_SUPPORTS_<curve>=0|1] \
  -I<exported revision directory> -Ibench/qemu \
  <firmware sources> <exported>/uECC.c \
  -Wl,-T,bench/qemu/<board>.ld -nostdlib -nostartfiles -Wl,--gc-sections -lgcc \
  -o bench.elf
```

The library optimization level is only passed when `--uecc-opt` is used; by
default the library's own setting applies. `--curve-config single` adds one
`-DuECC_SUPPORTS_<curve>` per curve to build a single-curve library; the
recorded matrices use the default (all five curves compiled in).

GCC is used rather than Clang deliberately: the older Cortex-M0 inline-assembly
paths in the historical baseline are not tolerated by every Clang version.

## Library build configuration

`BENCH_CURVE_ID` selects which curve is *measured*; it does not decide which
curves are *compiled*. In this matrix the library is built with all five curves
enabled, because the firmware enables the upstream defaults and the runner does
not override them. The measured curve is compiled in either way, so its timings
are valid, but **code size and the word-width limit include every enabled
curve** and must not be read as the footprint of a single-curve build.

The effective macros below were captured from the compiler itself
(`arm-none-eabi-gcc -dM -E` with the exact flags of the `uECC.c` object), not
inferred from the command line:

| macro | effective value |
| --- | --- |
| `uECC_OPTIMIZATION_LEVEL` | `2` |
| `uECC_WORD_SIZE` | `4` |
| `uECC_MAX_WORDS` | `8` |
| `uECC_SUPPORTS_secp160r1` | `1` |
| `uECC_SUPPORTS_secp192r1` | `1` |
| `uECC_SUPPORTS_secp224r1` | `1` |
| `uECC_SUPPORTS_secp256r1` | `1` |
| `uECC_SUPPORTS_secp256k1` | `1` |
| `uECC_ENABLE_VLI_API` | `0` |
| `uECC_VLI_NATIVE_LITTLE_ENDIAN` | `0` (big-endian API) |
| `uECC_PLATFORM` | `uECC_arm_thumb` on Cortex-M0, `uECC_arm_thumb2` on Cortex-M4 |
| `__ARM_ARCH` | `6` on Cortex-M0, `7` on Cortex-M4 |

## How to reproduce

The whole matrix is produced by one script; it needs only Python 3 (standard
library), the ARM GCC toolchain and QEMU on `PATH`.

```sh
# default: secp256r1 x both boards x baseline/mid/worktree, -O2, 3 repeats
python3 scripts/bench_qemu.py

# the full matrix recorded below (2 boards x 5 curves x 3 revisions, -O2)
python3 scripts/bench_qemu.py --curves all --boards all \
  --revisions baseline,mid,worktree --opt O2 --iterations 3 --repeat 3 \
  --out build/qemu-bench --emit-md build/qemu-bench/results/generated.md

# the -Os size/timing trade-off for secp256r1
python3 scripts/bench_qemu.py --curves secp256r1 --boards all \
  --revisions baseline,mid,worktree --opt Os --iterations 3 --repeat 3 \
  --out build/qemu-bench-os --emit-md build/qemu-bench-os/results/generated.md

# compiler -O3, library at its default optimization level
python3 scripts/bench_qemu.py --curves all --boards all \
  --revisions baseline,mid,worktree --opt O3 --iterations 3 --repeat 3 \
  --out build/qemu-bench-o3 --emit-md build/qemu-bench-o3/results/generated.md

# compiler -O3 with uECC_OPTIMIZATION_LEVEL=4 (all five curves compiled in)
python3 scripts/bench_qemu.py --curves all --boards all \
  --revisions baseline,mid,worktree --opt O3 --uecc-opt 4 --iterations 3 \
  --repeat 3 --out build/qemu-bench-o3-lib4 \
  --emit-md build/qemu-bench-o3-lib4/results/generated.md
```

The runner writes, under the chosen `--out` directory:

| file | content |
| --- | --- |
| `results/sources.json` | per-file SHA-256, git HEAD and dirty state of every exported revision |
| `results/configs.json` | compiler-captured effective macros per revision/board/curve |
| `results/toolchain.json` | compiler, size and QEMU versions |
| `results/firmware.json` | firmware sources, flags, linker scripts and their SHA-256 |
| `results/runs.json` | every QEMU invocation: argv, exit status, parsed records, stream chosen |
| `results/summary.json` / `.csv` | per board/curve/opt/op/revision medians, ratios, run counts |
| `results/extras.json` / `.csv` | the correctness-only checks |
| `results/consistency.json` | repeat-consistency evidence per group |
| `results/failures.csv` | every case that did not succeed, with a reason |
| `results/sizes.csv` | ELF code/static-RAM, `uECC.o` sections, `-fstack-usage` single frames |
| `results/commands.txt` | verbatim compiler and QEMU command lines |
| `results/generated.md` | the Markdown result tables embedded below |

The reproduction commands below isolate each configuration in its own `--out`
directory, and every build path, summary row and size row also carries the
compiler optimization level, the library optimization level and the curve
configuration, so rows produced by these commands are distinguishable and are
not merged into one table.

`--dry-run` prints the exact command lines and writes nothing. The script exits
`0` only when every requested combination produced a usable, correct
measurement, `1` on setup/build failure, and `2` when any run- or op-level check
failed. A failing case is always listed; it never becomes a ratio.

The protocol and aggregation rules have their own regression suite, which needs
no QEMU or compiler. It first proves that a captured, complete firmware log is
accepted, then mutates one field at a time and requires each mutation to be
rejected (missing operation, missing/short/non-finite samples, conflicting
metadata, a deleted stack certification field, disagreeing repeats):

```sh
python3 scripts/test_bench_qemu.py
```

The captured log used as the positive control is
`scripts/data/firmware_p256_microbit_O2.log`, a real micro:bit / secp256r1 /
`-O2` run of the benchmark firmware kept in the repository so the check does not
depend on a temporary build directory.

## Timer, and what the numbers mean

The firmware times each operation with the SysTick free-running counter
(`SYST_CVR`/`SYST_CSR`, reload `0xFFFFFF`, processor clock, no interrupt), read
before and after the timed call. QEMU drives that counter from its virtual
clock, so under the fixed `-icount shift=0,align=off,sleep=off` used for every
run the tick counts are deterministic.

Every cell is executed as several **independent QEMU processes**. For the same
revision and board, those processes reproduce the tick samples exactly; that
reproducibility is checked and a mismatch is a failure, not a note. The
following properties are *not* claimed:

* Ticks are **not** silicon cycles. QEMU 10.2.1 is not cycle-accurate and models
  no caches, no flash wait states, no bus latency and no pipeline. The
  micro:bit model's SysTick is a QEMU artifact: the modelled nRF51 part has no
  SysTick at this address.
* ARM semihosting `SYS_ELAPSED`/`SYS_TICKFREQ` were verified to report **host**
  time in this QEMU version. They are not used for anything here.
* A tick corresponds to `1e9 / f` virtual nanoseconds (62.5 ns at 16 MHz, 40 ns
  at 25 MHz). That conversion follows from the timer's clock and holds
  independently of the `-icount` shift. Only the additional statement that one
  tick equals `1e9 / f` *instructions* is shift-specific: it holds because this
  matrix fixes `shift=0`, where one retired instruction is modelled as 1 virtual
  ns. It is not an instruction-accurate cost and does not hold at other shifts.
* A single tick reading is quantised to one tick and carries a ±1 tick read
  uncertainty. Ratios between revisions on the same machine with the same flags
  are meaningful; absolute values are not hardware predictions.

## Results

The tables below are generated directly from the JSON/CSV results by
`scripts/bench_qemu.py --emit-md`; no number is transcribed by hand.

Ratios are only defined when the operation succeeded in *both* the revision and
the baseline, and when every requested repeat contributed a usable measurement.
The `usable runs` column shows that count as `used/requested`.

Summary across the full `-O2` matrix:

* 30 cells (2 boards × 5 curves × 3 revisions), 150 operation rows, all
  `ok = true` in the sense that every row carries three iterations across 3/3
  usable runs. This is *not* a zero process exit status: see the note on exit
  status below.
* All 30 groups were consistent across independent processes, and every
  operation group reproduced byte-identical tick samples across those
  processes.
* `mid` stays within **0.025 %** of `baseline` (measured maximum 0.0249 %, on
  `mps2-an386`/`secp160r1`).
* `worktree` is slower than `baseline` over the full set of curves and both
  boards — every row, not a sample: `compute_public` **1.81×–2.00×**,
  `shared_secret` **1.81×–2.01×**, `make_key` **1.81×–2.00×**, `sign`
  **1.75×–1.92×**, `verify` **1.64×–1.71×** (overall 1.64×–2.01×). The lowest
  ratios are on `secp256k1` (and `sign` on `mps2-an386`/`secp256k1`); the
  highest are on `mps2-an386`/`secp192r1`.
* These figures cover all three revisions and both boards: `mid` is compared to
  `baseline`, and `worktree` to `baseline`, with `mid` essentially at parity.
* Note on exit status: the runner's own exit status is `2` here because it
  reports the `baseline` `d=1` edge cases as failures. That is not a process
  failure: of the recorded QEMU processes — 90 in each full matrix and 18 in
  the `-Os` secp256r1 matrix — every one exited `0`. The correctness failures
  come from the firmware's own records, not from a crashed or non-zero run.
* The only non-successful cases in the whole matrix are the `d=1` edge check
  (`compute_public_d1`) on the `baseline` revision — the known historical
  defect that `mid` and `worktree` fix. They are listed separately and are
  excluded from every ratio.

Compiler `-O3`, with the library still at its default optimization level,
reproduces the same correctness result — all 30 cells (both boards, all five
curves and all three revisions) and 150 operation rows are `ok = true` with 3/3
usable runs, and again the only failure is the known `d=1` edge check on
`baseline`. Comparing every `-O3` row with the matching `-O2` row of the same
board, curve, operation and revision, `-O3` needs 0.872×–0.991× of the `-O2`
ticks (up to ~13 % fewer simulated ticks). No miscompilation appeared: the
fixture checks, the `d=1` edge check and the tamper check behave exactly as
under `-O2`.

Adding the library's highest setting, `uECC_OPTIMIZATION_LEVEL=4`, on top of
`-O3` is the configuration the library documents as requiring **more than one
curve enabled on ARM**, which is why this matrix compiles all five curves. Its
effect is board-dependent and large:

* On the Cortex-M4 (`mps2-an386`) every measured operation becomes
  **1.57×–2.33× faster** than the matching cell of the same `-O3` build at the
  default level (0.430×–0.636× of those ticks), across all 75 rows of that
  board — every curve, every operation and every revision, not a sample.
* On the Cortex-M0 (`microbit`) the setting is a **no-op**: the ticks are
  identical to the `-O3`, default-level build in all **75** rows of that board
  (the 150-row figure is the two-board total). This matches the source: the
  library selects its `uECC_arm_thumb` path for the Cortex-M0 and its wider
  `uECC_arm_thumb2` path — the one that level 4 exercises — for the Cortex-M4.
* Correctness and stack certification are unchanged: all 30 cells pass, 30/30
  groups are reproducible across independent processes, and the only failure is
  still the `baseline` `d=1` edge check.

`-Ofast` is deliberately not offered: it relaxes language semantics, so it is
not "just a higher optimization level".

<!-- GENERATED -O2 MATRIX START -->

<!-- generated by scripts/bench_qemu.py from build/qemu-bench/results -->

### Revision identity

| revision | source origin | git commit | dirty |
| --- | --- | --- | --- |
| `baseline` | git object | `541b3a780264` | no |
| `mid` | git object | `7429e1603d51` | no |
| `worktree` | working tree | `4d2f412db6ae` | no |

### Library build configuration

`BENCH_CURVE_ID` selects which curve is *measured*; it does not decide which curves are *compiled*. In this matrix the library is built with 5 curve(s) enabled (secp160r1, secp192r1, secp224r1, secp256k1, secp256r1), because the firmware enables the upstream defaults and the runner does not override them. The measured curve is compiled in either way, so its numbers are valid, but code size and the word-width limit (`8`) include every enabled curve and must not be read as the footprint of a single-curve build.

| macro | `microbit` | `mps2-an386` |
| --- | --- | --- |
| `uECC_OPTIMIZATION_LEVEL` | `2` | `2` |
| `uECC_WORD_SIZE` | `4` | `4` |
| `uECC_VLI_NATIVE_LITTLE_ENDIAN` | `0` | `0` |
| `uECC_MAX_WORDS` | `8` | `8` |
| `uECC_PLATFORM` (varies by board) | `uECC_arm_thumb` | `uECC_arm_thumb2` |
| `uECC_SUPPORTS_secp160r1` | `1` | `1` |
| `uECC_SUPPORTS_secp192r1` | `1` | `1` |
| `uECC_SUPPORTS_secp224r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256k1` | `1` | `1` |
| `uECC_SQUARE_FUNC` | `0` | `0` |
| `uECC_ENABLE_VLI_API` | `0` | `0` |
| `__ARM_ARCH` (varies by board) | `6` | `7` |
| `__thumb__` | `1` | `1` |

These values were captured from the compiler itself (`arm-none-eabi-gcc -dM -E` with the exact compile flags of the `uECC.c` object) for each board, not inferred from the command line. CPU-specific macros (such as `__ARM_ARCH`) are listed per board; a single value would misrepresent the other target.

### Simulated tick medians and ratios

Timer unit reported by the firmware: `ticks` (nominal 16000000 Hz in the machine model). Every QEMU run uses a fixed `-icount shift=0,align=off,sleep=off`. The conversion from ticks to simulated time is `simulated_ns = ticks * 1e9 / f`, which follows from the timer's clock and does not depend on the icount shift. The extra statement that one tick corresponds to `1e9/f` *instructions* (62.5 at 16 MHz, 40 at 25 MHz) holds only because this matrix uses `shift=0`, where one retired instruction is modelled as 1 virtual ns; it is not an instruction-accurate cost and does not hold at other shifts. Individual readings are quantised to one tick and carry a +/-1 tick read uncertainty. These are QEMU-simulated counts, not silicon measurements: they must not be converted into a real frequency, a per-second figure, or a claim about speed on real hardware.

Only operations that succeeded with `perf_eligible=true` contribute samples; a ratio is printed only when both the revision and the baseline succeeded.

`microbit` / `secp160r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 58076 | 58086 | 115236 | 1.000 | 1.984 | 3/3 |
| `shared_secret` | 58088 | 58091 | 115276 | 1.000 | 1.985 | 3/3 |
| `sign` | 64504 | 64505 | 121633 | 1.000 | 1.886 | 3/3 |
| `verify` | 71362 | 71363 | 118642 | 1.000 | 1.663 | 3/3 |
| `make_key` | 58077 | 58087 | 115192 | 1.000 | 1.983 | 3/3 |

`microbit` / `secp192r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 81146 | 81154 | 161090 | 1.000 | 1.985 | 3/3 |
| `shared_secret` | 81123 | 81125 | 161262 | 1.000 | 1.988 | 3/3 |
| `sign` | 87056 | 87056 | 167030 | 1.000 | 1.919 | 3/3 |
| `verify` | 97622 | 97622 | 160937 | 1.000 | 1.649 | 3/3 |
| `make_key` | 81178 | 81187 | 161138 | 1.000 | 1.985 | 3/3 |

`microbit` / `secp224r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 123095 | 123104 | 243690 | 1.000 | 1.980 | 3/3 |
| `shared_secret` | 123182 | 123184 | 243894 | 1.000 | 1.980 | 3/3 |
| `sign` | 130870 | 130871 | 251504 | 1.000 | 1.922 | 3/3 |
| `verify` | 150798 | 150798 | 254923 | 1.000 | 1.690 | 3/3 |
| `make_key` | 123126 | 123135 | 243742 | 1.000 | 1.980 | 3/3 |

`microbit` / `secp256k1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 223612 | 223622 | 404688 | 1.000 | 1.810 | 3/3 |
| `shared_secret` | 223598 | 223600 | 404831 | 1.000 | 1.811 | 3/3 |
| `sign` | 233468 | 233469 | 414466 | 1.000 | 1.775 | 3/3 |
| `verify` | 251571 | 251571 | 420131 | 1.000 | 1.670 | 3/3 |
| `make_key` | 223596 | 223606 | 404574 | 1.000 | 1.809 | 3/3 |

`microbit` / `secp256r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 198503 | 198513 | 390587 | 1.000 | 1.968 | 3/3 |
| `shared_secret` | 198405 | 198408 | 390679 | 1.000 | 1.969 | 3/3 |
| `sign` | 208417 | 208418 | 400470 | 1.000 | 1.921 | 3/3 |
| `verify` | 230152 | 230151 | 392892 | 1.000 | 1.707 | 3/3 |
| `make_key` | 198584 | 198595 | 390618 | 1.000 | 1.967 | 3/3 |

`mps2-an386` / `secp160r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 48234 | 48246 | 96104 | 1.000 | 1.992 | 3/3 |
| `shared_secret` | 48242 | 48245 | 96113 | 1.000 | 1.992 | 3/3 |
| `sign` | 56925 | 56928 | 104764 | 1.000 | 1.840 | 3/3 |
| `verify` | 61119 | 61119 | 100763 | 1.000 | 1.649 | 3/3 |
| `make_key` | 48227 | 48239 | 96048 | 1.000 | 1.992 | 3/3 |

`mps2-an386` / `secp192r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 60990 | 61000 | 122199 | 1.000 | 2.004 | 3/3 |
| `shared_secret` | 60971 | 60973 | 122370 | 1.000 | 2.007 | 3/3 |
| `sign` | 68924 | 68924 | 130163 | 1.000 | 1.889 | 3/3 |
| `verify` | 75497 | 75497 | 124120 | 1.000 | 1.644 | 3/3 |
| `make_key` | 61045 | 61055 | 122266 | 1.000 | 2.003 | 3/3 |

`mps2-an386` / `secp224r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 89693 | 89705 | 179448 | 1.000 | 2.001 | 3/3 |
| `shared_secret` | 89815 | 89818 | 179671 | 1.000 | 2.000 | 3/3 |
| `sign` | 100205 | 100205 | 190029 | 1.000 | 1.896 | 3/3 |
| `verify` | 112841 | 112840 | 190534 | 1.000 | 1.689 | 3/3 |
| `make_key` | 89732 | 89743 | 179536 | 1.000 | 2.001 | 3/3 |

`mps2-an386` / `secp256k1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 135151 | 135164 | 246927 | 1.000 | 1.827 | 3/3 |
| `shared_secret` | 135126 | 135128 | 247000 | 1.000 | 1.828 | 3/3 |
| `sign` | 148576 | 148576 | 260213 | 1.000 | 1.751 | 3/3 |
| `verify` | 156066 | 156066 | 260571 | 1.000 | 1.670 | 3/3 |
| `make_key` | 135139 | 135152 | 246754 | 1.000 | 1.826 | 3/3 |

`mps2-an386` / `secp256r1` / `O2-lib2-all`  (compiler `-O2`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 158921 | 158934 | 314525 | 1.000 | 1.979 | 3/3 |
| `shared_secret` | 158776 | 158778 | 314500 | 1.000 | 1.981 | 3/3 |
| `sign` | 172427 | 172428 | 327994 | 1.000 | 1.902 | 3/3 |
| `verify` | 187692 | 187692 | 319567 | 1.000 | 1.703 | 3/3 |
| `make_key` | 159014 | 159027 | 314559 | 1.000 | 1.978 | 3/3 |

### Code and static RAM size

`code` is the linked ELF's `text + data` (the bytes a loader must place at reset); `static RAM` is `data + bss`. Neither is a flash-technology footprint: on `mps2-an386` the image is loaded into on-chip SSRAM, and the micro:bit model's flash is an emulated array, so treat these as link-model figures. `text`/`data`/`bss` are `uECC.o` alone; `max single frame` is the largest frame reported by `-fstack-usage` for one function, which is **not** a call-chain peak and must not be read as the stack requirement.

| revision | board | curve | opt | ELF code | ELF static RAM | uECC text | uECC data | uECC bss | max single frame | frame owner |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp160r1 | O2-lib2-all | 23596 | 3576 | 13344 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | microbit | secp160r1 | O2-lib2-all | 25760 | 3576 | 15508 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | microbit | secp160r1 | O2-lib2-all | 23880 | 3576 | 13604 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | microbit | secp192r1 | O2-lib2-all | 23512 | 3576 | 13344 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | microbit | secp192r1 | O2-lib2-all | 25676 | 3576 | 15508 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | microbit | secp192r1 | O2-lib2-all | 23796 | 3576 | 13604 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | microbit | secp224r1 | O2-lib2-all | 24228 | 3576 | 13344 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | microbit | secp224r1 | O2-lib2-all | 26392 | 3576 | 15508 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | microbit | secp224r1 | O2-lib2-all | 24512 | 3576 | 13604 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | microbit | secp256r1 | O2-lib2-all | 23792 | 3576 | 13344 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | microbit | secp256r1 | O2-lib2-all | 25956 | 3576 | 15508 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | microbit | secp256r1 | O2-lib2-all | 24076 | 3576 | 13604 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | microbit | secp256k1 | O2-lib2-all | 23508 | 3576 | 13344 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | microbit | secp256k1 | O2-lib2-all | 25672 | 3576 | 15508 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | microbit | secp256k1 | O2-lib2-all | 23792 | 3576 | 13604 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | mps2-an386 | secp160r1 | O2-lib2-all | 22372 | 3576 | 12764 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | mps2-an386 | secp160r1 | O2-lib2-all | 24444 | 3576 | 14836 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | mps2-an386 | secp160r1 | O2-lib2-all | 22752 | 3576 | 13048 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | mps2-an386 | secp192r1 | O2-lib2-all | 22308 | 3576 | 12764 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | mps2-an386 | secp192r1 | O2-lib2-all | 24380 | 3576 | 14836 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | mps2-an386 | secp192r1 | O2-lib2-all | 22688 | 3576 | 13048 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | mps2-an386 | secp224r1 | O2-lib2-all | 23052 | 3576 | 12764 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | mps2-an386 | secp224r1 | O2-lib2-all | 25124 | 3576 | 14836 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | mps2-an386 | secp224r1 | O2-lib2-all | 23432 | 3576 | 13048 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | mps2-an386 | secp256r1 | O2-lib2-all | 22572 | 3576 | 12764 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | mps2-an386 | secp256r1 | O2-lib2-all | 24644 | 3576 | 14836 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | mps2-an386 | secp256r1 | O2-lib2-all | 22952 | 3576 | 13048 | 0 | 4 | 840 | `uECC_verify` |
| `baseline` | mps2-an386 | secp256k1 | O2-lib2-all | 22172 | 3576 | 12764 | 0 | 4 | 600 | `uECC_verify` |
| `mid` | mps2-an386 | secp256k1 | O2-lib2-all | 24244 | 3576 | 14836 | 0 | 4 | 600 | `uECC_verify` |
| `worktree` | mps2-an386 | secp256k1 | O2-lib2-all | 22552 | 3576 | 13048 | 0 | 4 | 840 | `uECC_verify` |

### Firmware-measured simulated stack high-water

Paint/scan high-water measured by the firmware for the benchmarked call, in the unit it reports (_bytes_below_baseline_sp_). Only measurements whose self-checks passed are listed: the firmware paints a sentinel below the harness baseline stack pointer, verifies the sentinel is readable at both ends of the window before the call, and refuses to certify the result otherwise. A harness/report path dipping below the baseline gap would overstate the figure (fail-safe); a paint that silently no-ops would understate it, which is why the self-check is mandatory. This is a dynamic figure for the observed path, not a static frame size and not an upper bound over every path. It is not the same as the `-fstack-usage` value above.

| board | curve | opt | operation | revision | high-water |
| --- | --- | --- | --- | --- | --- |
| microbit | secp160r1 | O2-lib2-all | `compute_public` | `baseline` | 888 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `compute_public` | `mid` | 1000 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `compute_public` | `worktree` | 1496 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `shared_secret` | `baseline` | 864 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `shared_secret` | `mid` | 920 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `shared_secret` | `worktree` | 1488 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `sign` | `baseline` | 1032 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `sign` | `mid` | 1056 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `sign` | `worktree` | 1664 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `verify` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `verify` | `mid` | 920 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `verify` | `worktree` | 1728 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `make_key` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `make_key` | `mid` | 1024 bytes_below_baseline_sp |
| microbit | secp160r1 | O2-lib2-all | `make_key` | `worktree` | 1520 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `compute_public` | `baseline` | 840 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `compute_public` | `mid` | 952 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `compute_public` | `worktree` | 1448 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `shared_secret` | `baseline` | 816 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `shared_secret` | `mid` | 872 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `shared_secret` | `worktree` | 1440 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `sign` | `baseline` | 984 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `sign` | `mid` | 1008 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `sign` | `worktree` | 1616 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `verify` | `baseline` | 888 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `verify` | `mid` | 888 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `verify` | `worktree` | 1680 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `make_key` | `baseline` | 864 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `make_key` | `mid` | 976 bytes_below_baseline_sp |
| microbit | secp192r1 | O2-lib2-all | `make_key` | `worktree` | 1472 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `compute_public` | `baseline` | 856 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `compute_public` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `compute_public` | `worktree` | 1464 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `shared_secret` | `baseline` | 832 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `shared_secret` | `mid` | 888 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `shared_secret` | `worktree` | 1456 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `sign` | `baseline` | 1000 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `sign` | `mid` | 1024 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `sign` | `worktree` | 1632 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `verify` | `baseline` | 888 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `verify` | `mid` | 888 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `verify` | `worktree` | 1696 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `make_key` | `baseline` | 880 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `make_key` | `mid` | 992 bytes_below_baseline_sp |
| microbit | secp224r1 | O2-lib2-all | `make_key` | `worktree` | 1488 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `compute_public` | `baseline` | 984 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `compute_public` | `mid` | 1096 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `compute_public` | `worktree` | 1576 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `shared_secret` | `baseline` | 960 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `shared_secret` | `mid` | 1016 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `shared_secret` | `worktree` | 1568 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `sign` | `baseline` | 1128 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `sign` | `mid` | 1152 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `sign` | `worktree` | 1744 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `verify` | `baseline` | 1000 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `verify` | `mid` | 1000 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `verify` | `worktree` | 1808 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `make_key` | `baseline` | 1008 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `make_key` | `mid` | 1120 bytes_below_baseline_sp |
| microbit | secp256k1 | O2-lib2-all | `make_key` | `worktree` | 1600 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `compute_public` | `baseline` | 848 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `compute_public` | `mid` | 960 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `compute_public` | `worktree` | 1456 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `shared_secret` | `baseline` | 824 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `shared_secret` | `mid` | 880 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `shared_secret` | `worktree` | 1448 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `sign` | `baseline` | 992 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `sign` | `mid` | 1016 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `sign` | `worktree` | 1624 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `verify` | `baseline` | 888 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `verify` | `mid` | 888 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `verify` | `worktree` | 1688 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `make_key` | `baseline` | 872 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `make_key` | `mid` | 984 bytes_below_baseline_sp |
| microbit | secp256r1 | O2-lib2-all | `make_key` | `worktree` | 1480 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `compute_public` | `baseline` | 860 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `compute_public` | `mid` | 972 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `compute_public` | `worktree` | 1444 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `shared_secret` | `baseline` | 820 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `shared_secret` | `mid` | 884 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `shared_secret` | `worktree` | 1436 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `sign` | `baseline` | 1004 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `sign` | `mid` | 1036 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `sign` | `worktree` | 1620 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `verify` | `baseline` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `verify` | `mid` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `verify` | `worktree` | 1692 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `make_key` | `baseline` | 868 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `make_key` | `mid` | 980 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O2-lib2-all | `make_key` | `worktree` | 1460 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `compute_public` | `baseline` | 828 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `compute_public` | `mid` | 940 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `compute_public` | `worktree` | 1412 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `shared_secret` | `baseline` | 788 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `shared_secret` | `mid` | 852 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `shared_secret` | `worktree` | 1404 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `sign` | `baseline` | 972 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `sign` | `mid` | 1004 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `sign` | `worktree` | 1588 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `verify` | `baseline` | 868 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `verify` | `mid` | 868 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `verify` | `worktree` | 1660 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `make_key` | `baseline` | 836 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `make_key` | `mid` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O2-lib2-all | `make_key` | `worktree` | 1428 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `compute_public` | `baseline` | 836 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `compute_public` | `mid` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `compute_public` | `worktree` | 1420 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `shared_secret` | `baseline` | 796 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `shared_secret` | `mid` | 860 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `shared_secret` | `worktree` | 1412 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `sign` | `baseline` | 980 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `sign` | `mid` | 1012 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `sign` | `worktree` | 1596 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `verify` | `baseline` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `verify` | `mid` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `verify` | `worktree` | 1668 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `make_key` | `baseline` | 844 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `make_key` | `mid` | 956 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O2-lib2-all | `make_key` | `worktree` | 1436 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `compute_public` | `baseline` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `compute_public` | `mid` | 988 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `compute_public` | `worktree` | 1444 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `shared_secret` | `baseline` | 836 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `shared_secret` | `mid` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `shared_secret` | `worktree` | 1436 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `sign` | `baseline` | 1020 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `sign` | `mid` | 1052 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `sign` | `worktree` | 1620 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `verify` | `baseline` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `verify` | `mid` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `verify` | `worktree` | 1692 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `make_key` | `baseline` | 884 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `make_key` | `mid` | 996 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O2-lib2-all | `make_key` | `worktree` | 1460 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `compute_public` | `baseline` | 836 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `compute_public` | `mid` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `compute_public` | `worktree` | 1420 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `shared_secret` | `baseline` | 796 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `shared_secret` | `mid` | 860 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `shared_secret` | `worktree` | 1412 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `sign` | `baseline` | 980 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `sign` | `mid` | 1012 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `sign` | `worktree` | 1596 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `verify` | `baseline` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `verify` | `mid` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `verify` | `worktree` | 1668 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `make_key` | `baseline` | 844 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `make_key` | `mid` | 956 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O2-lib2-all | `make_key` | `worktree` | 1436 bytes_below_baseline_sp |

### Correctness-only checks (excluded from every ratio)

The firmware also emits `compute_public_d1` (private key `d=1` must yield the generator point) and `verify_negative` (a tampered signature must be rejected). Both are declared `perf_eligible=false`; their timings, where present at all, are not performance evidence.

| board | curve | opt | check | revision | result | ret | observed runs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| microbit | secp160r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp160r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp160r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp160r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp160r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp160r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp192r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp192r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp192r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp192r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp192r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp192r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp224r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp224r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp224r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp224r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp224r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp224r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp256k1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp256k1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256k1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256k1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp256k1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp256k1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp256r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp256r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp256r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp256r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp160r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp160r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp160r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp192r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp192r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp192r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp224r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp224r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp224r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp256k1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256k1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256k1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O2-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp256r1 | O2-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | O2-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | O2-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O2-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O2-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |

### Repeat consistency

All 30 board/curve/opt/revision groups produced structurally identical output across their independent QEMU processes.

All 180 operation groups reproduced byte-identical tick samples across their independent processes (same ELF, same fixture, deterministic `-icount`).

### Cases that did not succeed

These cases are reported as failures and are **excluded** from every ratio above; a failing or unmeasured case is never treated as a fast result.

Counting: 0 failing case(s) and 10 failing correctness-only check(s), where a case is one board/curve/revision/operation with its repeats collapsed; those came from 0 and 30 independent QEMU process(es). `failures.csv` holds 60 reason row(s) because one case can carry several reasons.

QEMU process exit statuses in this matrix: 0 x90. A non-zero script exit status means the runner found at least one case that did not succeed; it is not a QEMU process failure and it does not mean the measured performance rows failed.

Correctness-only checks that did not pass (60). These are the `compute_public_d1` / `verify_negative` guards; a failure here is a correctness finding, not a performance result, and the fixture never generates its expectations from uECC itself.

| revision | board | curve | opt | operation | reason |
| --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O2 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |

<!-- GENERATED -O2 MATRIX END -->

## Compiler `-O3`

<!-- GENERATED O3 START -->

<!-- generated by scripts/bench_qemu.py from build/qemu-bench/results -->

### Revision identity

| revision | source origin | git commit | dirty |
| --- | --- | --- | --- |
| `baseline` | git object | `541b3a780264` | no |
| `mid` | git object | `7429e1603d51` | no |
| `worktree` | working tree | `4d2f412db6ae` | no |

### Library build configuration

`BENCH_CURVE_ID` selects which curve is *measured*; it does not decide which curves are *compiled*. In this matrix the library is built with 5 curve(s) enabled (secp160r1, secp192r1, secp224r1, secp256k1, secp256r1), because the firmware enables the upstream defaults and the runner does not override them. The measured curve is compiled in either way, so its numbers are valid, but code size and the word-width limit (`8`) include every enabled curve and must not be read as the footprint of a single-curve build.

| macro | `microbit` | `mps2-an386` |
| --- | --- | --- |
| `uECC_OPTIMIZATION_LEVEL` | `2` | `2` |
| `uECC_WORD_SIZE` | `4` | `4` |
| `uECC_VLI_NATIVE_LITTLE_ENDIAN` | `0` | `0` |
| `uECC_MAX_WORDS` | `8` | `8` |
| `uECC_PLATFORM` (varies by board) | `uECC_arm_thumb` | `uECC_arm_thumb2` |
| `uECC_SUPPORTS_secp160r1` | `1` | `1` |
| `uECC_SUPPORTS_secp192r1` | `1` | `1` |
| `uECC_SUPPORTS_secp224r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256k1` | `1` | `1` |
| `uECC_SQUARE_FUNC` | `0` | `0` |
| `uECC_ENABLE_VLI_API` | `0` | `0` |
| `__ARM_ARCH` (varies by board) | `6` | `7` |
| `__thumb__` | `1` | `1` |

These values were captured from the compiler itself (`arm-none-eabi-gcc -dM -E` with the exact compile flags of the `uECC.c` object) for each board, not inferred from the command line. CPU-specific macros (such as `__ARM_ARCH`) are listed per board; a single value would misrepresent the other target.

### Simulated tick medians and ratios

Timer unit reported by the firmware: `ticks` (nominal 16000000 Hz in the machine model). Every QEMU run uses a fixed `-icount shift=0,align=off,sleep=off`. The conversion from ticks to simulated time is `simulated_ns = ticks * 1e9 / f`, which follows from the timer's clock and does not depend on the icount shift. The extra statement that one tick corresponds to `1e9/f` *instructions* (62.5 at 16 MHz, 40 at 25 MHz) holds only because this matrix uses `shift=0`, where one retired instruction is modelled as 1 virtual ns; it is not an instruction-accurate cost and does not hold at other shifts. Individual readings are quantised to one tick and carry a +/-1 tick read uncertainty. These are QEMU-simulated counts, not silicon measurements: they must not be converted into a real frequency, a per-second figure, or a claim about speed on real hardware.

Only operations that succeeded with `perf_eligible=true` contribute samples; a ratio is printed only when both the revision and the baseline succeeded.

`microbit` / `secp160r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 55201 | 55212 | 110119 | 1.000 | 1.995 | 3/3 |
| `shared_secret` | 55211 | 55214 | 110148 | 1.000 | 1.995 | 3/3 |
| `sign` | 61561 | 61563 | 116442 | 1.000 | 1.891 | 3/3 |
| `verify` | 68081 | 68182 | 113597 | 1.001 | 1.669 | 3/3 |
| `make_key` | 55202 | 55213 | 110070 | 1.000 | 1.994 | 3/3 |

`microbit` / `secp192r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 79444 | 79453 | 158101 | 1.000 | 1.990 | 3/3 |
| `shared_secret` | 79423 | 79424 | 158259 | 1.000 | 1.993 | 3/3 |
| `sign` | 85284 | 85285 | 163968 | 1.000 | 1.923 | 3/3 |
| `verify` | 95721 | 95845 | 157858 | 1.001 | 1.649 | 3/3 |
| `make_key` | 79473 | 79483 | 158144 | 1.000 | 1.990 | 3/3 |

`microbit` / `secp224r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 121333 | 121343 | 240647 | 1.000 | 1.983 | 3/3 |
| `shared_secret` | 121419 | 121420 | 240845 | 1.000 | 1.984 | 3/3 |
| `sign` | 129026 | 129027 | 248371 | 1.000 | 1.925 | 3/3 |
| `verify` | 148781 | 148925 | 251796 | 1.001 | 1.692 | 3/3 |
| `make_key` | 121358 | 121368 | 240687 | 1.000 | 1.983 | 3/3 |

`microbit` / `secp256r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 196487 | 196500 | 386951 | 1.000 | 1.969 | 3/3 |
| `shared_secret` | 196390 | 196392 | 387013 | 1.000 | 1.971 | 3/3 |
| `sign` | 206313 | 206317 | 396731 | 1.000 | 1.923 | 3/3 |
| `verify` | 227913 | 228118 | 388963 | 1.001 | 1.707 | 3/3 |
| `make_key` | 196569 | 196581 | 386970 | 1.000 | 1.969 | 3/3 |

`microbit` / `secp256k1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 195057 | 195067 | 353295 | 1.000 | 1.811 | 3/3 |
| `shared_secret` | 195045 | 195046 | 353406 | 1.000 | 1.812 | 3/3 |
| `sign` | 204823 | 204823 | 362983 | 1.000 | 1.772 | 3/3 |
| `verify` | 219809 | 219810 | 367227 | 1.000 | 1.671 | 3/3 |
| `make_key` | 195040 | 195050 | 353183 | 1.000 | 1.811 | 3/3 |

`mps2-an386` / `secp160r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 42751 | 42763 | 86146 | 1.000 | 2.015 | 3/3 |
| `shared_secret` | 42755 | 42758 | 86139 | 1.000 | 2.015 | 3/3 |
| `sign` | 51323 | 51325 | 94676 | 1.000 | 1.845 | 3/3 |
| `verify` | 54739 | 54753 | 90592 | 1.000 | 1.655 | 3/3 |
| `make_key` | 42746 | 42758 | 86082 | 1.000 | 2.014 | 3/3 |

`mps2-an386` / `secp192r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 58452 | 58462 | 117635 | 1.000 | 2.013 | 3/3 |
| `shared_secret` | 58436 | 58438 | 117793 | 1.000 | 2.016 | 3/3 |
| `sign` | 66252 | 66252 | 125462 | 1.000 | 1.894 | 3/3 |
| `verify` | 72499 | 72518 | 119298 | 1.000 | 1.646 | 3/3 |
| `make_key` | 58502 | 58513 | 117695 | 1.000 | 2.012 | 3/3 |

`mps2-an386` / `secp224r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 87194 | 87206 | 175244 | 1.000 | 2.010 | 3/3 |
| `shared_secret` | 87313 | 87314 | 175461 | 1.000 | 2.010 | 3/3 |
| `sign` | 97535 | 97535 | 185649 | 1.000 | 1.903 | 3/3 |
| `verify` | 109797 | 109819 | 185747 | 1.000 | 1.692 | 3/3 |
| `make_key` | 87228 | 87241 | 175322 | 1.000 | 2.010 | 3/3 |

`mps2-an386` / `secp256r1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 154749 | 154762 | 306640 | 1.000 | 1.982 | 3/3 |
| `shared_secret` | 154607 | 154609 | 306596 | 1.000 | 1.983 | 3/3 |
| `sign` | 168002 | 168002 | 319846 | 1.000 | 1.904 | 3/3 |
| `verify` | 182776 | 182795 | 311069 | 1.000 | 1.702 | 3/3 |
| `make_key` | 154840 | 154853 | 306663 | 1.000 | 1.981 | 3/3 |

`mps2-an386` / `secp256k1` / `O3-lib2-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 121949 | 121962 | 222755 | 1.000 | 1.827 | 3/3 |
| `shared_secret` | 121925 | 121927 | 222814 | 1.000 | 1.827 | 3/3 |
| `sign` | 135166 | 135166 | 235834 | 1.000 | 1.745 | 3/3 |
| `verify` | 140956 | 140956 | 235180 | 1.000 | 1.668 | 3/3 |
| `make_key` | 121940 | 121952 | 222587 | 1.000 | 1.825 | 3/3 |

### Code and static RAM size

`code` is the linked ELF's `text + data` (the bytes a loader must place at reset); `static RAM` is `data + bss`. Neither is a flash-technology footprint: on `mps2-an386` the image is loaded into on-chip SSRAM, and the micro:bit model's flash is an emulated array, so treat these as link-model figures. `text`/`data`/`bss` are `uECC.o` alone; `max single frame` is the largest frame reported by `-fstack-usage` for one function, which is **not** a call-chain peak and must not be read as the stack requirement.

| revision | board | curve | opt | ELF code | ELF static RAM | uECC text | uECC data | uECC bss | max single frame | frame owner |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp160r1 | O3-lib2-all | 37668 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp160r1 | O3-lib2-all | 41944 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp160r1 | O3-lib2-all | 41420 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp192r1 | O3-lib2-all | 37540 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp192r1 | O3-lib2-all | 41816 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp192r1 | O3-lib2-all | 41272 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp224r1 | O3-lib2-all | 39956 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp224r1 | O3-lib2-all | 44208 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp224r1 | O3-lib2-all | 43688 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp256r1 | O3-lib2-all | 37924 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp256r1 | O3-lib2-all | 42200 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp256r1 | O3-lib2-all | 41664 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp256k1 | O3-lib2-all | 37748 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp256k1 | O3-lib2-all | 42124 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp256k1 | O3-lib2-all | 41488 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | mps2-an386 | secp160r1 | O3-lib2-all | 38088 | 3580 | 29208 | 0 | 4 | 640 | `uECC_verify` |
| `mid` | mps2-an386 | secp160r1 | O3-lib2-all | 43572 | 3580 | 34668 | 0 | 4 | 640 | `uECC_verify` |
| `worktree` | mps2-an386 | secp160r1 | O3-lib2-all | 39644 | 3580 | 31484 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp192r1 | O3-lib2-all | 37960 | 3580 | 29208 | 0 | 4 | 640 | `uECC_verify` |
| `mid` | mps2-an386 | secp192r1 | O3-lib2-all | 43444 | 3580 | 34668 | 0 | 4 | 640 | `uECC_verify` |
| `worktree` | mps2-an386 | secp192r1 | O3-lib2-all | 39548 | 3580 | 31484 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp224r1 | O3-lib2-all | 41096 | 3580 | 29208 | 0 | 4 | 640 | `uECC_verify` |
| `mid` | mps2-an386 | secp224r1 | O3-lib2-all | 46560 | 3580 | 34668 | 0 | 4 | 640 | `uECC_verify` |
| `worktree` | mps2-an386 | secp224r1 | O3-lib2-all | 42672 | 3580 | 31484 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp256r1 | O3-lib2-all | 38312 | 3580 | 29208 | 0 | 4 | 640 | `uECC_verify` |
| `mid` | mps2-an386 | secp256r1 | O3-lib2-all | 43796 | 3580 | 34668 | 0 | 4 | 640 | `uECC_verify` |
| `worktree` | mps2-an386 | secp256r1 | O3-lib2-all | 39876 | 3580 | 31484 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp256k1 | O3-lib2-all | 37612 | 3580 | 29208 | 0 | 4 | 640 | `uECC_verify` |
| `mid` | mps2-an386 | secp256k1 | O3-lib2-all | 43204 | 3580 | 34668 | 0 | 4 | 640 | `uECC_verify` |
| `worktree` | mps2-an386 | secp256k1 | O3-lib2-all | 39172 | 3580 | 31484 | 0 | 4 | 848 | `uECC_verify` |

### Firmware-measured simulated stack high-water

Paint/scan high-water measured by the firmware for the benchmarked call, in the unit it reports (_bytes_below_baseline_sp_). Only measurements whose self-checks passed are listed: the firmware paints a sentinel below the harness baseline stack pointer, verifies the sentinel is readable at both ends of the window before the call, and refuses to certify the result otherwise. A harness/report path dipping below the baseline gap would overstate the figure (fail-safe); a paint that silently no-ops would understate it, which is why the self-check is mandatory. This is a dynamic figure for the observed path, not a static frame size and not an upper bound over every path. It is not the same as the `-fstack-usage` value above.

| board | curve | opt | operation | revision | high-water |
| --- | --- | --- | --- | --- | --- |
| microbit | secp160r1 | O3-lib2-all | `compute_public` | `baseline` | 976 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `compute_public` | `mid` | 1032 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `compute_public` | `worktree` | 1592 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `shared_secret` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `shared_secret` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `shared_secret` | `worktree` | 1600 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `sign` | `baseline` | 1096 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `sign` | `mid` | 1104 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `sign` | `worktree` | 1800 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `verify` | `baseline` | 984 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `verify` | `mid` | 992 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `verify` | `worktree` | 1808 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `make_key` | `baseline` | 976 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `make_key` | `mid` | 1032 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib2-all | `make_key` | `worktree` | 1592 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `compute_public` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `compute_public` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `compute_public` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `shared_secret` | `baseline` | 848 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `shared_secret` | `mid` | 904 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `shared_secret` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `sign` | `baseline` | 1032 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `sign` | `mid` | 1040 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `sign` | `worktree` | 1736 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `verify` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `verify` | `mid` | 928 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `verify` | `worktree` | 1744 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `make_key` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `make_key` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib2-all | `make_key` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `compute_public` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `compute_public` | `mid` | 976 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `compute_public` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `shared_secret` | `baseline` | 856 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `shared_secret` | `mid` | 912 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `shared_secret` | `worktree` | 1544 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `sign` | `baseline` | 1040 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `sign` | `mid` | 1048 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `sign` | `worktree` | 1744 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `verify` | `baseline` | 928 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `verify` | `mid` | 936 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `verify` | `worktree` | 1752 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `make_key` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `make_key` | `mid` | 976 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib2-all | `make_key` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `compute_public` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `compute_public` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `compute_public` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `shared_secret` | `baseline` | 848 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `shared_secret` | `mid` | 904 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `shared_secret` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `sign` | `baseline` | 1032 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `sign` | `mid` | 1040 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `sign` | `worktree` | 1736 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `verify` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `verify` | `mid` | 928 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `verify` | `worktree` | 1744 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `make_key` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `make_key` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib2-all | `make_key` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `compute_public` | `baseline` | 968 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `compute_public` | `mid` | 1024 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `compute_public` | `worktree` | 1560 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `shared_secret` | `baseline` | 904 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `shared_secret` | `mid` | 960 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `shared_secret` | `worktree` | 1568 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `sign` | `baseline` | 1088 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `sign` | `mid` | 1096 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `sign` | `worktree` | 1768 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `verify` | `baseline` | 952 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `verify` | `mid` | 952 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `verify` | `worktree` | 1776 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `make_key` | `baseline` | 968 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `make_key` | `mid` | 1024 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib2-all | `make_key` | `worktree` | 1560 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `compute_public` | `baseline` | 940 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `compute_public` | `mid` | 996 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `compute_public` | `worktree` | 1508 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `shared_secret` | `baseline` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `shared_secret` | `mid` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `shared_secret` | `worktree` | 1516 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `sign` | `baseline` | 1052 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `sign` | `mid` | 1076 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `sign` | `worktree` | 1692 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `verify` | `baseline` | 956 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `verify` | `mid` | 964 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `verify` | `worktree` | 1740 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `make_key` | `baseline` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `make_key` | `mid` | 980 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib2-all | `make_key` | `worktree` | 1492 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `compute_public` | `baseline` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `compute_public` | `mid` | 956 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `compute_public` | `worktree` | 1468 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `shared_secret` | `baseline` | 836 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `shared_secret` | `mid` | 884 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `shared_secret` | `worktree` | 1476 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `sign` | `baseline` | 1012 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `sign` | `mid` | 1036 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `sign` | `worktree` | 1652 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `verify` | `baseline` | 916 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `verify` | `mid` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `verify` | `worktree` | 1700 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `make_key` | `baseline` | 884 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `make_key` | `mid` | 940 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib2-all | `make_key` | `worktree` | 1452 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `compute_public` | `baseline` | 908 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `compute_public` | `mid` | 964 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `compute_public` | `worktree` | 1476 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `shared_secret` | `baseline` | 844 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `shared_secret` | `mid` | 892 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `shared_secret` | `worktree` | 1484 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `sign` | `baseline` | 1020 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `sign` | `mid` | 1044 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `sign` | `worktree` | 1660 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `verify` | `baseline` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `verify` | `mid` | 932 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `verify` | `worktree` | 1708 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `make_key` | `baseline` | 892 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `make_key` | `mid` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib2-all | `make_key` | `worktree` | 1460 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `compute_public` | `baseline` | 908 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `compute_public` | `mid` | 964 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `compute_public` | `worktree` | 1476 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `shared_secret` | `baseline` | 844 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `shared_secret` | `mid` | 892 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `shared_secret` | `worktree` | 1484 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `sign` | `baseline` | 1020 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `sign` | `mid` | 1044 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `sign` | `worktree` | 1660 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `verify` | `baseline` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `verify` | `mid` | 932 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `verify` | `worktree` | 1708 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `make_key` | `baseline` | 892 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `make_key` | `mid` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib2-all | `make_key` | `worktree` | 1460 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `compute_public` | `baseline` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `compute_public` | `mid` | 1004 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `compute_public` | `worktree` | 1500 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `shared_secret` | `baseline` | 884 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `shared_secret` | `mid` | 932 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `shared_secret` | `worktree` | 1508 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `sign` | `baseline` | 1060 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `sign` | `mid` | 1084 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `sign` | `worktree` | 1684 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `verify` | `baseline` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `verify` | `mid` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `verify` | `worktree` | 1732 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `make_key` | `baseline` | 932 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `make_key` | `mid` | 988 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib2-all | `make_key` | `worktree` | 1484 bytes_below_baseline_sp |

### Correctness-only checks (excluded from every ratio)

The firmware also emits `compute_public_d1` (private key `d=1` must yield the generator point) and `verify_negative` (a tampered signature must be rejected). Both are declared `perf_eligible=false`; their timings, where present at all, are not performance evidence.

| board | curve | opt | check | revision | result | ret | observed runs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| microbit | secp160r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp160r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp160r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp160r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp160r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp160r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp192r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp192r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp192r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp192r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp192r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp192r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp224r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp224r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp224r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp224r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp224r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp224r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp256r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp256r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp256r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp256r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp256k1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp256k1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256k1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256k1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp256k1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp256k1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp160r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp160r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp160r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp192r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp192r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp192r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp224r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp224r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp224r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp256r1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O3-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp256k1 | O3-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256k1 | O3-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256k1 | O3-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O3-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O3-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |

### Repeat consistency

All 30 board/curve/opt/revision groups produced structurally identical output across their independent QEMU processes.

All 180 operation groups reproduced byte-identical tick samples across their independent processes (same ELF, same fixture, deterministic `-icount`).

### Cases that did not succeed

These cases are reported as failures and are **excluded** from every ratio above; a failing or unmeasured case is never treated as a fast result.

Counting: 0 failing case(s) and 10 failing correctness-only check(s), where a case is one board/curve/revision/operation with its repeats collapsed; those came from 0 and 30 independent QEMU process(es). `failures.csv` holds 60 reason row(s) because one case can carry several reasons.

QEMU process exit statuses in this matrix: 0 x90. A non-zero script exit status means the runner found at least one case that did not succeed; it is not a QEMU process failure and it does not mean the measured performance rows failed.

Correctness-only checks that did not pass (60). These are the `compute_public_d1` / `verify_negative` guards; a failure here is a correctness finding, not a performance result, and the fixture never generates its expectations from uECC itself.

| revision | board | curve | opt | operation | reason |
| --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |

<!-- GENERATED O3 END -->

## `-O3` with library optimization level 4

<!-- GENERATED O3LIB4 START -->

<!-- generated by scripts/bench_qemu.py from build/qemu-bench/results -->

### Revision identity

| revision | source origin | git commit | dirty |
| --- | --- | --- | --- |
| `baseline` | git object | `541b3a780264` | no |
| `mid` | git object | `7429e1603d51` | no |
| `worktree` | working tree | `4d2f412db6ae` | no |

### Library build configuration

`BENCH_CURVE_ID` selects which curve is *measured*; it does not decide which curves are *compiled*. In this matrix the library is built with 5 curve(s) enabled (secp160r1, secp192r1, secp224r1, secp256k1, secp256r1), because the firmware enables the upstream defaults and the runner does not override them. The measured curve is compiled in either way, so its numbers are valid, but code size and the word-width limit (`8`) include every enabled curve and must not be read as the footprint of a single-curve build.

| macro | `microbit` | `mps2-an386` |
| --- | --- | --- |
| `uECC_OPTIMIZATION_LEVEL` | `4` | `4` |
| `uECC_WORD_SIZE` | `4` | `4` |
| `uECC_VLI_NATIVE_LITTLE_ENDIAN` | `0` | `0` |
| `uECC_MAX_WORDS` | `8` | `8` |
| `uECC_PLATFORM` (varies by board) | `uECC_arm_thumb` | `uECC_arm_thumb2` |
| `uECC_SUPPORTS_secp160r1` | `1` | `1` |
| `uECC_SUPPORTS_secp192r1` | `1` | `1` |
| `uECC_SUPPORTS_secp224r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256k1` | `1` | `1` |
| `uECC_SQUARE_FUNC` | `0` | `0` |
| `uECC_ENABLE_VLI_API` | `0` | `0` |
| `__ARM_ARCH` (varies by board) | `6` | `7` |
| `__thumb__` | `1` | `1` |

These values were captured from the compiler itself (`arm-none-eabi-gcc -dM -E` with the exact compile flags of the `uECC.c` object) for each board, not inferred from the command line. CPU-specific macros (such as `__ARM_ARCH`) are listed per board; a single value would misrepresent the other target.

### Simulated tick medians and ratios

Timer unit reported by the firmware: `ticks` (nominal 16000000 Hz in the machine model). Every QEMU run uses a fixed `-icount shift=0,align=off,sleep=off`. The conversion from ticks to simulated time is `simulated_ns = ticks * 1e9 / f`, which follows from the timer's clock and does not depend on the icount shift. The extra statement that one tick corresponds to `1e9/f` *instructions* (62.5 at 16 MHz, 40 at 25 MHz) holds only because this matrix uses `shift=0`, where one retired instruction is modelled as 1 virtual ns; it is not an instruction-accurate cost and does not hold at other shifts. Individual readings are quantised to one tick and carry a +/-1 tick read uncertainty. These are QEMU-simulated counts, not silicon measurements: they must not be converted into a real frequency, a per-second figure, or a claim about speed on real hardware.

Only operations that succeeded with `perf_eligible=true` contribute samples; a ratio is printed only when both the revision and the baseline succeeded.

`microbit` / `secp160r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 55201 | 55212 | 110119 | 1.000 | 1.995 | 3/3 |
| `shared_secret` | 55211 | 55214 | 110148 | 1.000 | 1.995 | 3/3 |
| `sign` | 61561 | 61563 | 116442 | 1.000 | 1.891 | 3/3 |
| `verify` | 68081 | 68182 | 113597 | 1.001 | 1.669 | 3/3 |
| `make_key` | 55202 | 55213 | 110070 | 1.000 | 1.994 | 3/3 |

`microbit` / `secp192r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 79444 | 79453 | 158101 | 1.000 | 1.990 | 3/3 |
| `shared_secret` | 79423 | 79424 | 158259 | 1.000 | 1.993 | 3/3 |
| `sign` | 85284 | 85285 | 163968 | 1.000 | 1.923 | 3/3 |
| `verify` | 95721 | 95845 | 157858 | 1.001 | 1.649 | 3/3 |
| `make_key` | 79473 | 79483 | 158144 | 1.000 | 1.990 | 3/3 |

`microbit` / `secp224r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 121333 | 121343 | 240647 | 1.000 | 1.983 | 3/3 |
| `shared_secret` | 121419 | 121420 | 240845 | 1.000 | 1.984 | 3/3 |
| `sign` | 129026 | 129027 | 248371 | 1.000 | 1.925 | 3/3 |
| `verify` | 148781 | 148925 | 251796 | 1.001 | 1.692 | 3/3 |
| `make_key` | 121358 | 121368 | 240687 | 1.000 | 1.983 | 3/3 |

`microbit` / `secp256r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 196487 | 196500 | 386951 | 1.000 | 1.969 | 3/3 |
| `shared_secret` | 196390 | 196392 | 387013 | 1.000 | 1.971 | 3/3 |
| `sign` | 206313 | 206317 | 396731 | 1.000 | 1.923 | 3/3 |
| `verify` | 227913 | 228118 | 388963 | 1.001 | 1.707 | 3/3 |
| `make_key` | 196569 | 196581 | 386970 | 1.000 | 1.969 | 3/3 |

`microbit` / `secp256k1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 195057 | 195067 | 353295 | 1.000 | 1.811 | 3/3 |
| `shared_secret` | 195045 | 195046 | 353406 | 1.000 | 1.812 | 3/3 |
| `sign` | 204823 | 204823 | 362983 | 1.000 | 1.772 | 3/3 |
| `verify` | 219809 | 219810 | 367227 | 1.000 | 1.671 | 3/3 |
| `make_key` | 195040 | 195050 | 353183 | 1.000 | 1.811 | 3/3 |

`mps2-an386` / `secp160r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 24115 | 24127 | 50377 | 1.000 | 2.089 | 3/3 |
| `shared_secret` | 24120 | 24123 | 50345 | 1.000 | 2.087 | 3/3 |
| `sign` | 32641 | 32643 | 58857 | 1.000 | 1.803 | 3/3 |
| `verify` | 33074 | 33098 | 54899 | 1.001 | 1.660 | 3/3 |
| `make_key` | 24109 | 24120 | 50307 | 1.000 | 2.087 | 3/3 |

`mps2-an386` / `secp192r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 28415 | 28425 | 59946 | 1.000 | 2.110 | 3/3 |
| `shared_secret` | 28399 | 28401 | 60071 | 1.000 | 2.115 | 3/3 |
| `sign` | 36172 | 36172 | 67727 | 1.000 | 1.872 | 3/3 |
| `verify` | 37839 | 37870 | 62990 | 1.001 | 1.665 | 3/3 |
| `make_key` | 28466 | 28477 | 60004 | 1.000 | 2.108 | 3/3 |

`mps2-an386` / `secp224r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 40103 | 40116 | 84769 | 1.000 | 2.114 | 3/3 |
| `shared_secret` | 40222 | 40224 | 84943 | 1.000 | 2.112 | 3/3 |
| `sign` | 50384 | 50384 | 95119 | 1.000 | 1.888 | 3/3 |
| `verify` | 54115 | 54150 | 92876 | 1.001 | 1.716 | 3/3 |
| `make_key` | 40137 | 40149 | 84852 | 1.000 | 2.114 | 3/3 |

`mps2-an386` / `secp256r1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 85218 | 85231 | 172997 | 1.000 | 2.030 | 3/3 |
| `shared_secret` | 85075 | 85077 | 172896 | 1.000 | 2.032 | 3/3 |
| `sign` | 98392 | 98393 | 186120 | 1.000 | 1.892 | 3/3 |
| `verify` | 104592 | 104633 | 178721 | 1.000 | 1.709 | 3/3 |
| `make_key` | 85308 | 85321 | 173014 | 1.000 | 2.028 | 3/3 |

`mps2-an386` / `secp256k1` / `O3-lib4-all`  (compiler `-O3`, library `uECC_OPTIMIZATION_LEVEL=4`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 52437 | 52450 | 99222 | 1.000 | 1.892 | 3/3 |
| `shared_secret` | 52411 | 52413 | 99223 | 1.000 | 1.893 | 3/3 |
| `sign` | 65574 | 65574 | 112224 | 1.000 | 1.711 | 3/3 |
| `verify` | 64548 | 64548 | 108700 | 1.000 | 1.684 | 3/3 |
| `make_key` | 52425 | 52437 | 99053 | 1.000 | 1.889 | 3/3 |

### Code and static RAM size

`code` is the linked ELF's `text + data` (the bytes a loader must place at reset); `static RAM` is `data + bss`. Neither is a flash-technology footprint: on `mps2-an386` the image is loaded into on-chip SSRAM, and the micro:bit model's flash is an emulated array, so treat these as link-model figures. `text`/`data`/`bss` are `uECC.o` alone; `max single frame` is the largest frame reported by `-fstack-usage` for one function, which is **not** a call-chain peak and must not be read as the stack requirement.

| revision | board | curve | opt | ELF code | ELF static RAM | uECC text | uECC data | uECC bss | max single frame | frame owner |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp160r1 | O3-lib4-all | 37668 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp160r1 | O3-lib4-all | 41944 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp160r1 | O3-lib4-all | 41420 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp192r1 | O3-lib4-all | 37540 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp192r1 | O3-lib4-all | 41816 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp192r1 | O3-lib4-all | 41272 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp224r1 | O3-lib4-all | 39956 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp224r1 | O3-lib4-all | 44208 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp224r1 | O3-lib4-all | 43688 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp256r1 | O3-lib4-all | 37924 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp256r1 | O3-lib4-all | 42200 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp256r1 | O3-lib4-all | 41664 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | microbit | secp256k1 | O3-lib4-all | 37748 | 3576 | 26568 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | microbit | secp256k1 | O3-lib4-all | 42124 | 3576 | 30816 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | microbit | secp256k1 | O3-lib4-all | 41488 | 3576 | 31340 | 0 | 4 | 856 | `uECC_verify` |
| `baseline` | mps2-an386 | secp160r1 | O3-lib4-all | 35720 | 3580 | 25096 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | mps2-an386 | secp160r1 | O3-lib4-all | 39716 | 3580 | 29028 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | mps2-an386 | secp160r1 | O3-lib4-all | 38148 | 3580 | 28304 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp192r1 | O3-lib4-all | 35624 | 3580 | 25096 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | mps2-an386 | secp192r1 | O3-lib4-all | 39620 | 3580 | 29028 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | mps2-an386 | secp192r1 | O3-lib4-all | 38052 | 3580 | 28304 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp224r1 | O3-lib4-all | 38088 | 3580 | 25096 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | mps2-an386 | secp224r1 | O3-lib4-all | 42016 | 3580 | 29028 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | mps2-an386 | secp224r1 | O3-lib4-all | 40504 | 3580 | 28304 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp256r1 | O3-lib4-all | 35960 | 3580 | 25096 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | mps2-an386 | secp256r1 | O3-lib4-all | 39956 | 3580 | 29028 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | mps2-an386 | secp256r1 | O3-lib4-all | 38380 | 3580 | 28304 | 0 | 4 | 848 | `uECC_verify` |
| `baseline` | mps2-an386 | secp256k1 | O3-lib4-all | 35468 | 3580 | 25096 | 0 | 4 | 632 | `uECC_verify` |
| `mid` | mps2-an386 | secp256k1 | O3-lib4-all | 39556 | 3580 | 29028 | 0 | 4 | 632 | `uECC_verify` |
| `worktree` | mps2-an386 | secp256k1 | O3-lib4-all | 37876 | 3580 | 28304 | 0 | 4 | 848 | `uECC_verify` |

### Firmware-measured simulated stack high-water

Paint/scan high-water measured by the firmware for the benchmarked call, in the unit it reports (_bytes_below_baseline_sp_). Only measurements whose self-checks passed are listed: the firmware paints a sentinel below the harness baseline stack pointer, verifies the sentinel is readable at both ends of the window before the call, and refuses to certify the result otherwise. A harness/report path dipping below the baseline gap would overstate the figure (fail-safe); a paint that silently no-ops would understate it, which is why the self-check is mandatory. This is a dynamic figure for the observed path, not a static frame size and not an upper bound over every path. It is not the same as the `-fstack-usage` value above.

| board | curve | opt | operation | revision | high-water |
| --- | --- | --- | --- | --- | --- |
| microbit | secp160r1 | O3-lib4-all | `compute_public` | `baseline` | 976 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `compute_public` | `mid` | 1032 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `compute_public` | `worktree` | 1592 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `shared_secret` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `shared_secret` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `shared_secret` | `worktree` | 1600 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `sign` | `baseline` | 1096 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `sign` | `mid` | 1104 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `sign` | `worktree` | 1800 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `verify` | `baseline` | 984 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `verify` | `mid` | 992 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `verify` | `worktree` | 1808 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `make_key` | `baseline` | 976 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `make_key` | `mid` | 1032 bytes_below_baseline_sp |
| microbit | secp160r1 | O3-lib4-all | `make_key` | `worktree` | 1592 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `compute_public` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `compute_public` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `compute_public` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `shared_secret` | `baseline` | 848 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `shared_secret` | `mid` | 904 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `shared_secret` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `sign` | `baseline` | 1032 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `sign` | `mid` | 1040 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `sign` | `worktree` | 1736 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `verify` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `verify` | `mid` | 928 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `verify` | `worktree` | 1744 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `make_key` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `make_key` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp192r1 | O3-lib4-all | `make_key` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `compute_public` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `compute_public` | `mid` | 976 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `compute_public` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `shared_secret` | `baseline` | 856 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `shared_secret` | `mid` | 912 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `shared_secret` | `worktree` | 1544 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `sign` | `baseline` | 1040 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `sign` | `mid` | 1048 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `sign` | `worktree` | 1744 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `verify` | `baseline` | 928 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `verify` | `mid` | 936 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `verify` | `worktree` | 1752 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `make_key` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `make_key` | `mid` | 976 bytes_below_baseline_sp |
| microbit | secp224r1 | O3-lib4-all | `make_key` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `compute_public` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `compute_public` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `compute_public` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `shared_secret` | `baseline` | 848 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `shared_secret` | `mid` | 904 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `shared_secret` | `worktree` | 1536 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `sign` | `baseline` | 1032 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `sign` | `mid` | 1040 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `sign` | `worktree` | 1736 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `verify` | `baseline` | 920 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `verify` | `mid` | 928 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `verify` | `worktree` | 1744 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `make_key` | `baseline` | 912 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `make_key` | `mid` | 968 bytes_below_baseline_sp |
| microbit | secp256r1 | O3-lib4-all | `make_key` | `worktree` | 1528 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `compute_public` | `baseline` | 968 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `compute_public` | `mid` | 1024 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `compute_public` | `worktree` | 1560 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `shared_secret` | `baseline` | 904 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `shared_secret` | `mid` | 960 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `shared_secret` | `worktree` | 1568 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `sign` | `baseline` | 1088 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `sign` | `mid` | 1096 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `sign` | `worktree` | 1768 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `verify` | `baseline` | 952 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `verify` | `mid` | 952 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `verify` | `worktree` | 1776 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `make_key` | `baseline` | 968 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `make_key` | `mid` | 1024 bytes_below_baseline_sp |
| microbit | secp256k1 | O3-lib4-all | `make_key` | `worktree` | 1560 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `compute_public` | `baseline` | 908 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `compute_public` | `mid` | 964 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `compute_public` | `worktree` | 1476 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `shared_secret` | `baseline` | 844 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `shared_secret` | `mid` | 892 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `shared_secret` | `worktree` | 1484 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `sign` | `baseline` | 1028 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `sign` | `mid` | 1036 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `sign` | `worktree` | 1660 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `verify` | `baseline` | 932 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `verify` | `mid` | 940 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `verify` | `worktree` | 1708 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `make_key` | `baseline` | 892 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `make_key` | `mid` | 948 bytes_below_baseline_sp |
| mps2-an386 | secp160r1 | O3-lib4-all | `make_key` | `worktree` | 1460 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `compute_public` | `baseline` | 868 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `compute_public` | `mid` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `compute_public` | `worktree` | 1436 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `shared_secret` | `baseline` | 804 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `shared_secret` | `mid` | 852 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `shared_secret` | `worktree` | 1444 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `sign` | `baseline` | 988 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `sign` | `mid` | 996 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `sign` | `worktree` | 1620 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `verify` | `baseline` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `verify` | `mid` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `verify` | `worktree` | 1668 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `make_key` | `baseline` | 852 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `make_key` | `mid` | 908 bytes_below_baseline_sp |
| mps2-an386 | secp192r1 | O3-lib4-all | `make_key` | `worktree` | 1420 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `compute_public` | `baseline` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `compute_public` | `mid` | 932 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `compute_public` | `worktree` | 1444 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `shared_secret` | `baseline` | 812 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `shared_secret` | `mid` | 860 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `shared_secret` | `worktree` | 1452 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `sign` | `baseline` | 996 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `sign` | `mid` | 1004 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `sign` | `worktree` | 1628 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `verify` | `baseline` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `verify` | `mid` | 908 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `verify` | `worktree` | 1676 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `make_key` | `baseline` | 860 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `make_key` | `mid` | 916 bytes_below_baseline_sp |
| mps2-an386 | secp224r1 | O3-lib4-all | `make_key` | `worktree` | 1428 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `compute_public` | `baseline` | 876 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `compute_public` | `mid` | 932 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `compute_public` | `worktree` | 1444 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `shared_secret` | `baseline` | 812 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `shared_secret` | `mid` | 860 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `shared_secret` | `worktree` | 1452 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `sign` | `baseline` | 996 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `sign` | `mid` | 1004 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `sign` | `worktree` | 1628 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `verify` | `baseline` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `verify` | `mid` | 908 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `verify` | `worktree` | 1676 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `make_key` | `baseline` | 860 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `make_key` | `mid` | 916 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | O3-lib4-all | `make_key` | `worktree` | 1428 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `compute_public` | `baseline` | 916 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `compute_public` | `mid` | 972 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `compute_public` | `worktree` | 1468 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `shared_secret` | `baseline` | 852 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `shared_secret` | `mid` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `shared_secret` | `worktree` | 1476 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `sign` | `baseline` | 1036 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `sign` | `mid` | 1044 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `sign` | `worktree` | 1652 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `verify` | `baseline` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `verify` | `mid` | 924 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `verify` | `worktree` | 1700 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `make_key` | `baseline` | 900 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `make_key` | `mid` | 956 bytes_below_baseline_sp |
| mps2-an386 | secp256k1 | O3-lib4-all | `make_key` | `worktree` | 1452 bytes_below_baseline_sp |

### Correctness-only checks (excluded from every ratio)

The firmware also emits `compute_public_d1` (private key `d=1` must yield the generator point) and `verify_negative` (a tampered signature must be rejected). Both are declared `perf_eligible=false`; their timings, where present at all, are not performance evidence.

| board | curve | opt | check | revision | result | ret | observed runs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| microbit | secp160r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp160r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp160r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp160r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp160r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp160r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp192r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp192r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp192r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp192r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp192r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp192r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp224r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp224r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp224r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp224r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp224r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp224r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp256r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp256r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp256r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp256r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| microbit | secp256k1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp256k1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256k1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256k1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp256k1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp256k1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp160r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp160r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp160r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp160r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp192r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp192r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp192r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp192r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp224r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp224r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp224r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp224r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp256r1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O3-lib4-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp256k1 | O3-lib4-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256k1 | O3-lib4-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256k1 | O3-lib4-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O3-lib4-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp256k1 | O3-lib4-all | `verify_negative` | `worktree` | pass | `-` | 3 |

### Repeat consistency

All 30 board/curve/opt/revision groups produced structurally identical output across their independent QEMU processes.

All 180 operation groups reproduced byte-identical tick samples across their independent processes (same ELF, same fixture, deterministic `-icount`).

### Cases that did not succeed

These cases are reported as failures and are **excluded** from every ratio above; a failing or unmeasured case is never treated as a fast result.

Counting: 0 failing case(s) and 10 failing correctness-only check(s), where a case is one board/curve/revision/operation with its repeats collapsed; those came from 0 and 30 independent QEMU process(es). `failures.csv` holds 60 reason row(s) because one case can carry several reasons.

QEMU process exit statuses in this matrix: 0 x90. A non-zero script exit status means the runner found at least one case that did not succeed; it is not a QEMU process failure and it does not mean the measured performance rows failed.

Correctness-only checks that did not pass (60). These are the `compute_public_d1` / `verify_negative` guards; a failure here is a correctness finding, not a performance result, and the fixture never generates its expectations from uECC itself.

| revision | board | curve | opt | operation | reason |
| --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp160r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp192r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp224r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256k1 | -O3 | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |

<!-- GENERATED O3LIB4 END -->

## `-Os` trade-off (secp256r1)

<!-- GENERATED -Os START -->

<!-- generated by scripts/bench_qemu.py from build/qemu-bench/results -->

### Revision identity

| revision | source origin | git commit | dirty |
| --- | --- | --- | --- |
| `baseline` | git object | `541b3a780264` | no |
| `mid` | git object | `7429e1603d51` | no |
| `worktree` | working tree | `4d2f412db6ae` | no |

### Library build configuration

`BENCH_CURVE_ID` selects which curve is *measured*; it does not decide which curves are *compiled*. In this matrix the library is built with 5 curve(s) enabled (secp160r1, secp192r1, secp224r1, secp256k1, secp256r1), because the firmware enables the upstream defaults and the runner does not override them. The measured curve is compiled in either way, so its numbers are valid, but code size and the word-width limit (`8`) include every enabled curve and must not be read as the footprint of a single-curve build.

| macro | `microbit` | `mps2-an386` |
| --- | --- | --- |
| `uECC_OPTIMIZATION_LEVEL` | `2` | `2` |
| `uECC_WORD_SIZE` | `4` | `4` |
| `uECC_VLI_NATIVE_LITTLE_ENDIAN` | `0` | `0` |
| `uECC_MAX_WORDS` | `8` | `8` |
| `uECC_PLATFORM` (varies by board) | `uECC_arm_thumb` | `uECC_arm_thumb2` |
| `uECC_SUPPORTS_secp160r1` | `1` | `1` |
| `uECC_SUPPORTS_secp192r1` | `1` | `1` |
| `uECC_SUPPORTS_secp224r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256r1` | `1` | `1` |
| `uECC_SUPPORTS_secp256k1` | `1` | `1` |
| `uECC_SQUARE_FUNC` | `0` | `0` |
| `uECC_ENABLE_VLI_API` | `0` | `0` |
| `__ARM_ARCH` (varies by board) | `6` | `7` |
| `__thumb__` | `1` | `1` |

These values were captured from the compiler itself (`arm-none-eabi-gcc -dM -E` with the exact compile flags of the `uECC.c` object) for each board, not inferred from the command line. CPU-specific macros (such as `__ARM_ARCH`) are listed per board; a single value would misrepresent the other target.

### Simulated tick medians and ratios

Timer unit reported by the firmware: `ticks` (nominal 16000000 Hz in the machine model). Every QEMU run uses a fixed `-icount shift=0,align=off,sleep=off`. The conversion from ticks to simulated time is `simulated_ns = ticks * 1e9 / f`, which follows from the timer's clock and does not depend on the icount shift. The extra statement that one tick corresponds to `1e9/f` *instructions* (62.5 at 16 MHz, 40 at 25 MHz) holds only because this matrix uses `shift=0`, where one retired instruction is modelled as 1 virtual ns; it is not an instruction-accurate cost and does not hold at other shifts. Individual readings are quantised to one tick and carry a +/-1 tick read uncertainty. These are QEMU-simulated counts, not silicon measurements: they must not be converted into a real frequency, a per-second figure, or a claim about speed on real hardware.

Only operations that succeeded with `perf_eligible=true` contribute samples; a ratio is printed only when both the revision and the baseline succeeded.

`microbit` / `secp256r1` / `Os-lib2-all`  (compiler `-Os`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 201703 | 201716 | 399846 | 1.000 | 1.982 | 3/3 |
| `shared_secret` | 201605 | 201608 | 399968 | 1.000 | 1.984 | 3/3 |
| `sign` | 212775 | 212775 | 410886 | 1.000 | 1.931 | 3/3 |
| `verify` | 234786 | 234786 | 403197 | 1.000 | 1.717 | 3/3 |
| `make_key` | 201793 | 201806 | 399882 | 1.000 | 1.982 | 3/3 |

`mps2-an386` / `secp256r1` / `Os-lib2-all`  (compiler `-Os`, library `uECC_OPTIMIZATION_LEVEL=2`, curve configuration `all`):

| operation | baseline (ticks) | mid (ticks) | worktree (ticks) | ratio mid | ratio worktree | usable runs |
| --- | --- | --- | --- | --- | --- | --- |
| `compute_public` | 162671 | 162690 | 330614 | 1.000 | 2.032 | 3/3 |
| `shared_secret` | 162531 | 162534 | 330656 | 1.000 | 2.034 | 3/3 |
| `sign` | 177456 | 177457 | 345384 | 1.000 | 1.946 | 3/3 |
| `verify` | 193446 | 193446 | 336839 | 1.000 | 1.741 | 3/3 |
| `make_key` | 162771 | 162790 | 330669 | 1.000 | 2.031 | 3/3 |

### Code and static RAM size

`code` is the linked ELF's `text + data` (the bytes a loader must place at reset); `static RAM` is `data + bss`. Neither is a flash-technology footprint: on `mps2-an386` the image is loaded into on-chip SSRAM, and the micro:bit model's flash is an emulated array, so treat these as link-model figures. `text`/`data`/`bss` are `uECC.o` alone; `max single frame` is the largest frame reported by `-fstack-usage` for one function, which is **not** a call-chain peak and must not be read as the stack requirement.

| revision | board | curve | opt | ELF code | ELF static RAM | uECC text | uECC data | uECC bss | max single frame | frame owner |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp256r1 | Os-lib2-all | 16668 | 3576 | 9226 | 0 | 4 | 528 | `uECC_verify` |
| `mid` | microbit | secp256r1 | Os-lib2-all | 17748 | 3576 | 10306 | 0 | 4 | 528 | `uECC_verify` |
| `worktree` | microbit | secp256r1 | Os-lib2-all | 16768 | 3576 | 9282 | 0 | 4 | 824 | `uECC_verify` |
| `baseline` | mps2-an386 | secp256r1 | Os-lib2-all | 16416 | 3576 | 9054 | 0 | 4 | 544 | `uECC_verify` |
| `mid` | mps2-an386 | secp256r1 | Os-lib2-all | 17420 | 3576 | 10056 | 0 | 4 | 544 | `uECC_verify` |
| `worktree` | mps2-an386 | secp256r1 | Os-lib2-all | 16492 | 3576 | 9084 | 0 | 4 | 824 | `uECC_verify` |

### Firmware-measured simulated stack high-water

Paint/scan high-water measured by the firmware for the benchmarked call, in the unit it reports (_bytes_below_baseline_sp_). Only measurements whose self-checks passed are listed: the firmware paints a sentinel below the harness baseline stack pointer, verifies the sentinel is readable at both ends of the window before the call, and refuses to certify the result otherwise. A harness/report path dipping below the baseline gap would overstate the figure (fail-safe); a paint that silently no-ops would understate it, which is why the self-check is mandatory. This is a dynamic figure for the observed path, not a static frame size and not an upper bound over every path. It is not the same as the `-fstack-usage` value above.

| board | curve | opt | operation | revision | high-water |
| --- | --- | --- | --- | --- | --- |
| microbit | secp256r1 | Os-lib2-all | `compute_public` | `baseline` | 808 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `compute_public` | `mid` | 896 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `compute_public` | `worktree` | 1392 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `shared_secret` | `baseline` | 768 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `shared_secret` | `mid` | 824 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `shared_secret` | `worktree` | 1384 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `sign` | `baseline` | 864 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `sign` | `mid` | 880 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `sign` | `worktree` | 1480 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `verify` | `baseline` | 832 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `verify` | `mid` | 832 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `verify` | `worktree` | 1624 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `make_key` | `baseline` | 816 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `make_key` | `mid` | 904 bytes_below_baseline_sp |
| microbit | secp256r1 | Os-lib2-all | `make_key` | `worktree` | 1400 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `compute_public` | `baseline` | 784 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `compute_public` | `mid` | 880 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `compute_public` | `worktree` | 1344 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `shared_secret` | `baseline` | 744 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `shared_secret` | `mid` | 800 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `shared_secret` | `worktree` | 1328 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `sign` | `baseline` | 856 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `sign` | `mid` | 864 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `sign` | `worktree` | 1440 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `verify` | `baseline` | 848 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `verify` | `mid` | 848 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `verify` | `worktree` | 1592 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `make_key` | `baseline` | 792 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `make_key` | `mid` | 888 bytes_below_baseline_sp |
| mps2-an386 | secp256r1 | Os-lib2-all | `make_key` | `worktree` | 1352 bytes_below_baseline_sp |

### Correctness-only checks (excluded from every ratio)

The firmware also emits `compute_public_d1` (private key `d=1` must yield the generator point) and `verify_negative` (a tampered signature must be rejected). Both are declared `perf_eligible=false`; their timings, where present at all, are not performance evidence.

| board | curve | opt | check | revision | result | ret | observed runs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| microbit | secp256r1 | Os-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| microbit | secp256r1 | Os-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | Os-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| microbit | secp256r1 | Os-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| microbit | secp256r1 | Os-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| microbit | secp256r1 | Os-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | Os-lib2-all | `compute_public_d1` | `baseline` | **fail** | `[0, 0, 0]` | 3 |
| mps2-an386 | secp256r1 | Os-lib2-all | `compute_public_d1` | `mid` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | Os-lib2-all | `compute_public_d1` | `worktree` | pass | `[1, 1, 1]` | 3 |
| mps2-an386 | secp256r1 | Os-lib2-all | `verify_negative` | `baseline` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | Os-lib2-all | `verify_negative` | `mid` | pass | `-` | 3 |
| mps2-an386 | secp256r1 | Os-lib2-all | `verify_negative` | `worktree` | pass | `-` | 3 |

### Repeat consistency

All 6 board/curve/opt/revision groups produced structurally identical output across their independent QEMU processes.

All 36 operation groups reproduced byte-identical tick samples across their independent processes (same ELF, same fixture, deterministic `-icount`).

### Cases that did not succeed

These cases are reported as failures and are **excluded** from every ratio above; a failing or unmeasured case is never treated as a fast result.

Counting: 0 failing case(s) and 2 failing correctness-only check(s), where a case is one board/curve/revision/operation with its repeats collapsed; those came from 0 and 6 independent QEMU process(es). `failures.csv` holds 12 reason row(s) because one case can carry several reasons.

QEMU process exit statuses in this matrix: 0 x18. A non-zero script exit status means the runner found at least one case that did not succeed; it is not a QEMU process failure and it does not mean the measured performance rows failed.

Correctness-only checks that did not pass (12). These are the `compute_public_d1` / `verify_negative` guards; a failure here is a correctness finding, not a performance result, and the fixture never generates its expectations from uECC itself.

| revision | board | curve | opt | operation | reason |
| --- | --- | --- | --- | --- | --- |
| `baseline` | microbit | secp256r1 | -Os | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -Os | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -Os | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -Os | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | microbit | secp256r1 | -Os | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | microbit | secp256r1 | -Os | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -Os | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -Os | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -Os | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -Os | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |
| `baseline` | mps2-an386 | secp256r1 | -Os | `compute_public_d1` | correctness-only check: op ok=False |
| `baseline` | mps2-an386 | secp256r1 | -Os | `compute_public_d1` | correctness-only check: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch |

<!-- GENERATED -Os END -->

## Limitations

* **Not hardware.** Nothing here is a measurement on silicon. QEMU is not
  cycle-accurate, models no caches/flash wait states/bus latency/pipeline, and
  charges approximately zero virtual time for MMIO and semihosting. Do not
  convert ticks into a real frequency, a per-second figure, or a speedup claim.
* **Not constant-time evidence.** This document says nothing about timing-
  attack resistance. Passing functional checks, sanitizers, or these
  reproducible QEMU numbers does not establish resistance to timing, cache,
  power or fault attacks.
* **Fixture, not average-case or worst-case.** The fixtures are fixed,
  high-density scalars and points (e.g. `n/3`, `n/5`, `n/7`) with a
  deterministic benchmark-only RNG. They are representative typical inputs, not
  a statistical sample and not a worst case over all inputs. The RNG is
  deliberately not a security RNG and excludes entropy cost.
* **Compile configuration.** All five curves are compiled in (see above), so
  code size is a multi-curve number and the word-width limit is set by the
  largest enabled curve. A single-curve build can reduce the retained curve
  code and data; `uECC_MAX_WORDS` decreases only if the largest retained
  curve/order needs fewer words, so a single-curve build is not automatically a
  smaller-stack or faster configuration.
* **Stack numbers.** The stack column is a dynamic paint/scan high-water
  measured below a harness baseline stack pointer, in firmware-reported units,
  and is published only when the firmware certifies its own paint self-check
  (a silently discarded paint would otherwise be reported as a plausible but
  wrong number). It is a figure for the observed path, not a static frame size
  and not an upper bound over all paths. The `-fstack-usage` value is a single
  function's frame, not a call-chain peak.
* **Size numbers.** `code` is the linked ELF's `text + data` and `static RAM` is
  `data + bss`. Neither is a flash-technology footprint: `mps2-an386` executes
  from on-chip SSRAM, and the micro:bit model's flash is an emulated array. The
  MPS2 firmware additionally keeps the micro:bit's 8 KiB global RAM window so
  the two boards stay comparable.
* **Reproducibility scope.** "Identical across independent processes" holds for
  one firmware revision. Ticks are not guaranteed identical across firmware
  revisions, and a ±1 tick difference between two iterations of the same
  operation within one run is expected at this resolution.

## Next steps

These are suggestions only; this round did not modify the cryptographic core.

1. In the `-O2` / `-lib2` / all-curves matrix (`O2-lib2-all`, both boards,
   all five curves, all three revisions), the `worktree` revision is ~1.6–2.0×
   slower than `baseline` on QEMU. The smallest gap is on `verify`
   (1.64–1.71×), which is also where the completeness work added validation.
   Profiling the point operations on real hardware is the way to decide whether
   that cost is acceptable.
2. `-Os` is available as a size option; the `-Os` section above shows the
   code-size saving and the associated tick cost for secp256r1, so the
   trade-off can be chosen per project rather than by default.
3. A single-curve build can reduce the retained curve code and data. The
   `uECC_MAX_WORDS` limit decreases only if the largest retained curve/order
   needs fewer words — selecting secp256r1 alone still leaves `MAX_WORDS = 8` —
   so benchmark that configuration before assuming a stack or speed benefit.
   The runner already supports selecting the curve, so this is a build-policy
   question rather than a code change.
4. Stack use should be re-measured on real hardware with the vendor toolchain,
   since the emulated figure cannot bound the real device's worst-case path.
