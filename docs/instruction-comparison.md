# Guest-instruction comparison: original 541b3a7 vs OPT03 674b800

Status: measurement report produced by `scripts/bench_qemu_instructions.py`; every number below was built and run fresh in the generating invocation. No previously published table was reused as data.

Reproduce: `python3 scripts/bench_qemu_instructions.py --curves all --profiles O2-lib2,O3-lib2,O3-lib4 --revisions original,opt03 --write-doc docs/instruction-comparison.md`

## 1. What the number is

For each benchmarked call, the QEMU TCG plugin `insnwin` counts the guest instructions attributed between two marker instructions that bracket the call. The measured window is:

> the benchmark op wrapper (its prologue, its call, its epilogue), the uECC public API, and every dynamically executed callee - internal helpers, libgcc helpers and the deterministic RNG callback.

So the window is the **complete op wrapper + API + callees dynamic instruction window**. It is not a "pure API" number: the wrapper's own instructions are inside it (section 6 quantifies them).

It is **not**:

- a real MCU cycle count - QEMU 10.2.1 TCG is not cycle-accurate;
- a SysTick reading - no tick-based number is used anywhere in this report;
- host time - `SYS_ELAPSED` is never used as a metric;
- a pipeline "retired" count - see the ARMv7-M IT caveat in section 3.

## 2. Method

1. `scripts/bench_qemu.py` (frozen, unmodified) exports the whitelisted library sources of each revision with `git show` into an isolated build directory; the worktree is never switched. Reused as an imported module for export, firmware discovery, compile command construction and semihosting record parsing.
2. The frozen firmware `bench/qemu/` is copied under `build/` (never edited in place) and patched at **exactly one call site**:
   `ret = op->fn();` becomes `ret = bench_iccall(op->fn, (int)(op - bench_ops));`. The needle is required to occur exactly once; original and copy hashes are recorded.
3. `bench/qemu-instructions/fw/insnwin_thunk.S` is added to the copy's source list and calls the operation through a thunk that assembles for both ARMv6-M and ARMv7-M. The call is written as `mov lr, <tagged return>; bx fn` rather than `blx fn`: the window must begin at a dedicated instruction carrying a global, nm-resolvable label and end at a known branch reached only by that return, which makes both boundaries explicit and independent of assembler/linker Thumb-bit handling. Each call site has two global marker labels: `bench_icwin_begin_<tag>` is the indirect call instruction itself and `bench_icwin_end_<tag>` is the branch reached when the callee returns. The prologue and epilogue of the thunk sit outside the window.
4. `bench/qemu-instructions/plugin/insnwin.c` gives every guest instruction its own per-vCPU inline `ADD_U64` counter op (an inline op, not a C callback) and installs a snapshot callback on the marker instructions. Marker matching normalises the low address bit, because a Thumb pointer is odd while the guest PC QEMU reports is even. Markers are located by their unique `nm` symbol per operation, not by call order, and the observed window sequence is additionally asserted against the deterministic (op x iteration) schedule.
5. Window rule, identical for both revisions and both boards:

   ```
   window = T(end_<tag>) - T(begin_<tag>) - 1
   ```

   `T()` is the counter snapshot at the marker, so `T(begin)` includes the call instruction and `T(end)` includes the end marker. Subtracting the end marker leaves exactly the callee subtree - including the callee's own return instruction. The begin marker is excluded by taking the difference, not by subtracting an extra constant.
6. The frozen runner's own contract checker (`bench_qemu.run_problems`) is applied to every run, so a run only counts when the fixture self-check, the DONE verdict, `samples_usable`, the stack attestation fields, the ABI identity and the board/curve/iteration metadata all pass and the exit status is 0; the plugin's records must be strictly well-formed too (exactly one meta record, integer non-bool counters, monotone `seq`, vCPU 0, `op` in range, `delta == end - begin`, `window == delta - 1`, positive window) and the observed window sequence must equal the deterministic (op x iteration) schedule. A missing or invalid repeat, an inconsistent sample set, an incomplete cell or an undetected control fails the run and suppresses the affected ratios instead of producing a report that claims everything was verified.
7. `--report-only` re-renders this document from a saved `results.json` without running QEMU, so the published text is exactly what the current template produces for the recorded data. It accepts results files from any version of this tool. A results file from before literal-pool exclusion stored a wrapper count that also included `.word` data; that count is not silently reused. Instead the corrected count is re-derived by re-running `objdump` on the cell's recorded ELF, and only when that ELF is still present and its SHA-256 still matches the hash recorded when it was measured; otherwise the wrapper count is reported as `unknown` rather than guessed.
8. Each run's raw semihosting stdout and stderr are written next to its `windows.jsonl` in the run directory and the per-run argv is recorded, so the contract checks can be re-run from the saved artifacts later; no metadata is re-synthesised from command-line arguments.

## 3. Calibration

`bench/qemu-instructions/selftest/` builds a small firmware whose targets have known bodies and calls them through the same thunk. The expected count is derived from `objdump -d` instruction addresses with `nm` symbol boundaries - never from ticks or from an assumption that a return is free.

| board | target | expected | measured |
|---|---|---:|---:|
| microbit | `cal_empty` | 2 | 2 |
| microbit | `cal_nops` | 9 | 9 |
| microbit | `cal_loop` | 23 | 23 |
| microbit | `cal_nested` | 12 | 12 |
| microbit | `cal_branch` | 4 | 4 |
| mps2-an386 | `cal_empty` | 2 | 2 |
| mps2-an386 | `cal_nops` | 9 | 9 |
| mps2-an386 | `cal_loop` | 23 | 23 |
| mps2-an386 | `cal_nested` | 12 | 12 |
| mps2-an386 | `cal_branch` | 4 | 4 |
| mps2-an386 | `cal_cond` | 7 | 7 |

Targets and what they pin down:

- `cal_empty` (`movs` + `bx lr`): 2 - the callee's return is inside the window, so a straight-line leaf is not 0.
- `cal_nops`: 9 (7 nops + `movs` + `bx lr`).
- `cal_loop`: 23 = setup(2) + 5 x body(4) + tail(1) - a fixed-trip loop with a taken back-branch; iterations are counted per execution.
- `cal_nested`: 12 = 3 own instructions + the whole `cal_nops` subtree - proves a callee reached through a real nested call is included.
- `cal_branch` (M0 and M4): 4 of 5 static instructions. A taken conditional branch leaves the skipped instruction in a translation block that is never entered, so it is not counted.
- `cal_cond` (M4 only): 7 of 7 static instructions. **Measured TCG semantics:** when an ARMv7-M `IT` condition is false, QEMU 10.2.1 generates a skip branch *inside* the same translation block and emits the per-instruction instrumentation before that branch, so the IT-skipped instruction is still counted. QEMU source evidence: `arm_skip_unless()` -> `arm_gen_condlabel()` ("Generate a label used for skipping this instruction") is emitted before the instruction body and `arm_post_translate_insn()` releases the label after it, while a regular conditional branch exits the block and is reached as a separate block. This is why `cal_branch` excludes its skipped instruction and `cal_cond` does not.

Consequence for the numbers in section 7: the metric is "guest instruction slots whose counter ran along the executed translation-block path". For branch-based control flow this equals the executed path; for ARMv7-M code it can additionally include instructions inside an `IT` region whose condition was false. Both revisions are counted under the identical rule, so the comparison stays like-for-like, but the absolute values must not be read as executed-instruction counts or as cycles.

Cortex-M0 is Thumb-1, which has no `IT` instruction at all, so no Cortex-M0 window can contain an IT-skipped slot and its counts are exact executed-path counts. Cortex-M4 is Thumb-2 and its ELFs do contain `IT` blocks, so its windows may include such slots. The **dynamic** size of that effect is not quantified here: a static `IT` count cannot bound it (a loop body repeats), and the Cortex-M0 and Cortex-M4 builds differ in instruction set, register allocation and code layout, so a difference between the two boards' ratios cannot be attributed to the `IT` semantics. What is established is only the event rule measured in `cal_cond` (7 of 7 static) and the caveat itself.

## 4. Controls

| control | expected | outcome |
|---|---|---|
| `negative_bad_plugin_arg_rejected` | plugin refuses to install | detected |
| `negative_marker_collision_rejected` | plugin refuses colliding marker addresses | detected |
| `negative_missing_header_reported` | explicit error naming the header | detected |
| `negative_nested_begin_rejected` | cross-op nested begin reported | detected |
| `negative_sample_count_mismatch_rejected` | sample-count mismatch reported | detected |
| `negative_shifted_markers_rejected` | mismatch detected | detected |
| `plugin_perturbation_check` | firmware's own results identical with and without the plugin | detected |
| `positive_selftest_accepted` | accepted | detected |

The positive control requires that an unmodified calibration cell is accepted. The negative controls require that shifted markers, colliding/shared marker addresses, an out-of-range plugin argument, a sample count that disagrees with the requested iterations, a cross-operation nested begin marker, and a missing plugin header are all rejected rather than silently producing a number. `plugin_perturbation_check` requires that the firmware reports the same results with and without the plugin.

### Gating self-checks (offline falsification)

The gating logic is itself tested: each case below mutates the collected results (or feeds deliberately malformed plugin JSONL) and the tool must refuse to publish the affected ratio and must fail the run.

| self-check | expected | outcome |
|---|---|---|
| `correctness_only_op_never_gets_ratio` | rejected / reported | detected |
| `inconsistent_window_withholds_ratio_and_fails` | rejected / reported | detected |
| `inject_run_problem_withholds_ratio_and_fails` | rejected / reported | detected |
| `missing_repeat_invalidates_cell` | rejected / reported | detected |
| `strict_plugin_parser` | rejected / reported | detected |
| `undetected_control_fails_run` | rejected / reported | detected |

## 5. Reproducibility and consistency

- matrix: boards=microbit,mps2-an386 curves=secp160r1,secp192r1,secp224r1,secp256r1,secp256k1 profiles=O2-lib2,O3-lib2,O3-lib4 revisions=original,opt03, iterations=3, independent repeats per cell=3
- cells: 60, QEMU processes: 180
- runs rejected by the frozen firmware contract check: 0
- non-reportable comparison rows (validity gate): 0
- reported rows with non-constant repeats: 0 (each reported row pools 3 repeats x 3 iterations samples)
- window records per run: 18 (6 operations x 3 iterations)

The run fails (non-zero exit) if any repeat violates the frozen contract, any cell is incomplete, any comparison row is gated, or any control is not detected.

### Environment and hashes

- cc: arm-none-eabi-gcc (15:14.2.rel1-1) 14.2.1 20241119
- host_gcc: gcc (Ubuntu 15.2.0-16ubuntu1) 15.2.0
- nm: GNU nm (2.45.50.20251209-1ubuntu1+23build1) 2.45.50.20251209
- objdump: GNU objdump (2.45.50.20251209-1ubuntu1+23build1) 2.45.50.20251209
- qemu: QEMU emulator version 10.2.1 (Debian 1:10.2.1+ds-1ubuntu3.2)
- plugin: `build/instruction-comparison/final-r2b/insnwin.so` sha256 `ddb07e9a06b10160627e17c087a311b239e26f14db5bb62dbb14a0053e446aeb`
- plugin source sha256: `3c80d26746c2e1f358827ff99f06763e3017379018d839e7739c947aa06aecf0`
- QEMU plugin header: build/qemu-methodology sha256 `aebc639d01685893a9d71b9ef3afa7ea67e0be6a8959781c4057bd4974d05d4d` (external, GPL-2.0-or-later, not vendored into the repository)
- plugin build argv: `gcc -shared -fPIC -O2 -Wall -Wextra -I build/qemu-methodology/src -I build/qemu-methodology/compat -o build/instruction-comparison/final-r2b/insnwin.so bench/qemu-instructions/plugin/insnwin.c`

### Firmware copy and patch

- patch needle: `        ret = op->fn();` -> `        ret = bench_iccall(op->fn, (int)(op - bench_ops));` (replaced 1 occurrence)
- declaration added: `extern int bench_iccall(int (*fn)(void), int tag);`

| file | original sha256 | copy sha256 |
|---|---|---|
| bench.c | `5f1ddfbe85511a4eda26fb83753b93d2697d6a3d141f6313a9c9b29ffde1470c` | `007b316ba03a3e3d590be872c16f1bb933689fa22cffd6e0a3a00f705a65b8e7` |
| build.json | `d0115c730ad471e08cef036bcc567d7832db9f04c1be836b16d41f4a29898379` | `9793604d053cb2f0d297892958f53e4e8792a3543d400552b43facb6d29615b8` |
| microbit.ld | `cc39977cf75f696e56a1b4f67cd06ecc6f6d4e9fbbc175c7a76be148479415c4` | `cc39977cf75f696e56a1b4f67cd06ecc6f6d4e9fbbc175c7a76be148479415c4` |
| mps2-an386.ld | `ade9944bcc7f6df2358311699652bfe20fec487141b17e6b954151515ddcb582` | `ade9944bcc7f6df2358311699652bfe20fec487141b17e6b954151515ddcb582` |
| stack_probe.S | `9fcda0c16206c0593b56f8331fbb5f2d5b741abdb6be03ee710cce20d93e9cdd` | `9fcda0c16206c0593b56f8331fbb5f2d5b741abdb6be03ee710cce20d93e9cdd` |
| startup.c | `fdc7ac5d3058fbcd7a8f560eb468b537c88a3484c623194898cf52698f6401b7` | `fdc7ac5d3058fbcd7a8f560eb468b537c88a3484c623194898cf52698f6401b7` |
| vectors/PROVENANCE.md | `30051c6ec1bfbc9e1cf565f16c93b5d12e73117467124c535b0c7c7e2010feaf` | `30051c6ec1bfbc9e1cf565f16c93b5d12e73117467124c535b0c7c7e2010feaf` |
| vectors/bench_vectors.h | `1c7f943c27e4e8e6e0adc4f297473ce2b6ab62a607c69b74ced95c38cdc0dc71` | `1c7f943c27e4e8e6e0adc4f297473ce2b6ab62a607c69b74ced95c38cdc0dc71` |

### Exported revision sources

- opt03 = `674b800a29cd58c8b12301276f716e50346fb9c1`
  - asm_arm.inc: `248a384adac2818cd5c913ab7b127e2702979081cb2cd3685578ca97f451953f`
  - asm_arm_mult_square.inc: `0e88a8691784dcde6ad283dd8c4e0ca99799d9826e3924f5d7a084c39c8b07f3`
  - asm_arm_mult_square_umaal.inc: `da318a86761206601a7210eca9987803bf7f3bc24ac0549c2bb28f91a6e3b7b2`
  - asm_avr.inc: `bc29567dfe556f669c64fbb8ec1b352a0dfcb2ca00a1a5378ae2a8b7fb2b4749`
  - asm_avr_mult_square.inc: `5f6a0775622d011b88fa717d4b7d8e6f09798e749728460850afdbf681702d94`
  - curve-specific.inc: `9e9d8d6771731dce2e084a4469d0dd2e9ac6245c8773766198a83f82d24b6313`
  - platform-specific.inc: `e0f036628b47fb7180bfaeb0903a41edbbcda8e1ef99098456eb3b1cdcb4531e`
  - types.h: `61bd255c0dca4c69dfc779cc5c1fe1cbff47039d4bb7f37578a88f63b7fca466`
  - uECC.c: `bf78fed69aa9cc60c88a732912de687b7b9db8ad999181cff85260285d6c77b4`
  - uECC.h: `94beaf6c565fa2a2c8b2b52565f01f080938fa97367f31169ecf993a306f61bd`
  - uECC_vli.h: `c96e1ddc00c1b57d49dab6a69d61de4596fd5ddd40642901f6063ab97c01ccfe`
- original = `541b3a78026420a3e369c4c9281c396b5e531113`
  - asm_arm.inc: `248a384adac2818cd5c913ab7b127e2702979081cb2cd3685578ca97f451953f`
  - asm_arm_mult_square.inc: `0e88a8691784dcde6ad283dd8c4e0ca99799d9826e3924f5d7a084c39c8b07f3`
  - asm_arm_mult_square_umaal.inc: `da318a86761206601a7210eca9987803bf7f3bc24ac0549c2bb28f91a6e3b7b2`
  - asm_avr.inc: `bc29567dfe556f669c64fbb8ec1b352a0dfcb2ca00a1a5378ae2a8b7fb2b4749`
  - asm_avr_mult_square.inc: `5f6a0775622d011b88fa717d4b7d8e6f09798e749728460850afdbf681702d94`
  - curve-specific.inc: `9e9d8d6771731dce2e084a4469d0dd2e9ac6245c8773766198a83f82d24b6313`
  - platform-specific.inc: `e0f036628b47fb7180bfaeb0903a41edbbcda8e1ef99098456eb3b1cdcb4531e`
  - types.h: `61bd255c0dca4c69dfc779cc5c1fe1cbff47039d4bb7f37578a88f63b7fca466`
  - uECC.c: `e9db3217c2e8aacb2e1930004a9236b7502d4f0d44fd5796f45e3923f61eaeba`
  - uECC.h: `9d480aa6920155f68503064bebefb815a82aab318ab305efdcf04674d2a9cba7`
  - uECC_vli.h: `a8ff7957855e6520674cad4bcaf8f3e752d40f6c3f7501915c3504c777be1e7a`

## 6. Wrapper share of each window

The window starts at the call instruction, so the op wrapper's own code is included. The figures are **instruction counts of the wrapper symbol from `objdump -d`, excluding literal-pool `.word` data entries** (objdump prints those inside the symbol block but they are data, not executed instructions). They are the same for both revisions in every measured cell:

| board | op | wrapper instructions | pool `.word` excluded |
|---|---|---:|---:|
| microbit | compute_public | 10 | 2 |
| microbit | make_key | 8 | 2 |
| microbit | shared_secret | 12 | 3 |
| microbit | sign | 16 | 2 |
| microbit | verify | 16 | 3 |
| mps2-an386 | compute_public | 11 | 2 |
| mps2-an386 | make_key | 7 | 2 |
| mps2-an386 | shared_secret | 11 | 3 |
| mps2-an386 | sign | 14 | 2 |
| mps2-an386 | verify | 15 | 3 |

Provenance: these counts were recorded by the measurement run itself.

Each window contains exactly one wrapper call per iteration, so the wrapper accounts for at most (count x 3) of the window's attributed instructions - a few tens out of millions. The wrapper is included, not subtracted.

The plugin's own perturbation of the measured program is controlled separately: the same ELF was run once without the plugin and once with it, under the same QEMU options, and the firmware's own reported results (fixture verdict, per-operation `ok` and sample counts, DONE status) were compared. Result: identical. Wall time on this host was 0.087s without and 0.104s with the plugin; that single observation shows the cost is within the run budget but does not by itself establish a precise overhead percentage, because no host-load or repeated-timing control was run.

## 7. Results

Median is over all samples of the cell (valid repeats x iterations). All valid repeats were identical, so the median equals the single observed value. `ratio = OPT03 / original`. A row whose data did not pass the validity gate shows `not reported` with its reason instead of a ratio.

### O2-lib2

| board | curve | op | original | OPT03 | ratio | delta | consistent |
|---|---|---|---:|---:|---:|---:|---|
| microbit | secp160r1 | compute_public | 3629739 | 4999868 | 1.377 | +37.7% | yes |
| microbit | secp160r1 | shared_secret | 3630485 | 5004015 | 1.378 | +37.8% | yes |
| microbit | secp160r1 | sign | 4031481 | 5399948 | 1.339 | +33.9% | yes |
| microbit | secp160r1 | verify | 4460134 | 5232437 | 1.173 | +17.3% | yes |
| microbit | secp160r1 | make_key | 3629831 | 4997375 | 1.377 | +37.7% | yes |
| microbit | secp192r1 | compute_public | 5071651 | 6992322 | 1.379 | +37.9% | yes |
| microbit | secp192r1 | shared_secret | 5070209 | 7003032 | 1.381 | +38.1% | yes |
| microbit | secp192r1 | sign | 5440979 | 7362952 | 1.353 | +35.3% | yes |
| microbit | secp192r1 | verify | 6101379 | 7095513 | 1.163 | +16.3% | yes |
| microbit | secp192r1 | make_key | 5073639 | 6994642 | 1.379 | +37.9% | yes |
| microbit | secp224r1 | compute_public | 7693447 | 10599682 | 1.378 | +37.8% | yes |
| microbit | secp224r1 | shared_secret | 7698872 | 10609797 | 1.378 | +37.8% | yes |
| microbit | secp224r1 | sign | 8179372 | 11086371 | 1.355 | +35.5% | yes |
| microbit | secp224r1 | verify | 9424847 | 11139445 | 1.182 | +18.2% | yes |
| microbit | secp224r1 | make_key | 7695353 | 10601255 | 1.378 | +37.8% | yes |
| microbit | secp256r1 | compute_public | 12406420 | 17027400 | 1.372 | +37.2% | yes |
| microbit | secp256r1 | shared_secret | 12400323 | 17035150 | 1.374 | +37.4% | yes |
| microbit | secp256r1 | sign | 13026068 | 17645948 | 1.355 | +35.5% | yes |
| microbit | secp256r1 | verify | 14384468 | 17292932 | 1.202 | +20.2% | yes |
| microbit | secp256r1 | make_key | 12411535 | 17030191 | 1.372 | +37.2% | yes |
| microbit | secp256k1 | compute_public | 13975710 | 18089273 | 1.294 | +29.4% | yes |
| microbit | secp256k1 | shared_secret | 13974839 | 18098457 | 1.295 | +29.5% | yes |
| microbit | secp256k1 | sign | 14591765 | 18700909 | 1.282 | +28.2% | yes |
| microbit | secp256k1 | verify | 15723146 | 18834819 | 1.198 | +19.8% | yes |
| microbit | secp256k1 | make_key | 13974727 | 18082647 | 1.294 | +29.4% | yes |
| mps2-an386 | secp160r1 | compute_public | 1929354 | 2660093 | 1.379 | +37.9% | yes |
| mps2-an386 | secp160r1 | shared_secret | 1929679 | 2661716 | 1.379 | +37.9% | yes |
| mps2-an386 | secp160r1 | sign | 2276998 | 3006405 | 1.320 | +32.0% | yes |
| mps2-an386 | secp160r1 | verify | 2444772 | 2851359 | 1.166 | +16.6% | yes |
| mps2-an386 | secp160r1 | make_key | 1929074 | 2657782 | 1.378 | +37.8% | yes |
| mps2-an386 | secp192r1 | compute_public | 2439579 | 3377708 | 1.385 | +38.5% | yes |
| mps2-an386 | secp192r1 | shared_secret | 2438850 | 3384561 | 1.388 | +38.8% | yes |
| mps2-an386 | secp192r1 | sign | 2756955 | 3695648 | 1.340 | +34.0% | yes |
| mps2-an386 | secp192r1 | verify | 3019876 | 3499887 | 1.159 | +15.9% | yes |
| mps2-an386 | secp192r1 | make_key | 2441790 | 3379754 | 1.384 | +38.4% | yes |
| mps2-an386 | secp224r1 | compute_public | 3587725 | 4972090 | 1.386 | +38.6% | yes |
| mps2-an386 | secp224r1 | shared_secret | 3592590 | 4978407 | 1.386 | +38.6% | yes |
| mps2-an386 | secp224r1 | sign | 4008181 | 5393732 | 1.346 | +34.6% | yes |
| mps2-an386 | secp224r1 | verify | 4513624 | 5324871 | 1.180 | +18.0% | yes |
| mps2-an386 | secp224r1 | make_key | 3589262 | 4973997 | 1.386 | +38.6% | yes |
| mps2-an386 | secp256r1 | compute_public | 6356834 | 8751263 | 1.377 | +37.7% | yes |
| mps2-an386 | secp256r1 | shared_secret | 6351029 | 8752463 | 1.378 | +37.8% | yes |
| mps2-an386 | secp256r1 | sign | 6897068 | 9291242 | 1.347 | +34.7% | yes |
| mps2-an386 | secp256r1 | verify | 7507680 | 9000941 | 1.199 | +19.9% | yes |
| mps2-an386 | secp256r1 | make_key | 6360565 | 8753836 | 1.376 | +37.6% | yes |
| mps2-an386 | secp256k1 | compute_public | 5406051 | 7032627 | 1.301 | +30.1% | yes |
| mps2-an386 | secp256k1 | shared_secret | 5405029 | 7035819 | 1.302 | +30.2% | yes |
| mps2-an386 | secp256k1 | sign | 5943029 | 7564735 | 1.273 | +27.3% | yes |
| mps2-an386 | secp256k1 | verify | 6242653 | 7472718 | 1.197 | +19.7% | yes |
| mps2-an386 | secp256k1 | make_key | 5405565 | 7026368 | 1.300 | +30.0% | yes |

### O3-lib2

| board | curve | op | original | OPT03 | ratio | delta | consistent |
|---|---|---|---:|---:|---:|---:|---|
| microbit | secp160r1 | compute_public | 3450087 | 4781023 | 1.386 | +38.6% | yes |
| microbit | secp160r1 | shared_secret | 3450721 | 4784654 | 1.387 | +38.7% | yes |
| microbit | secp160r1 | sign | 3847527 | 5176649 | 1.345 | +34.5% | yes |
| microbit | secp160r1 | verify | 4255049 | 5009029 | 1.177 | +17.7% | yes |
| microbit | secp160r1 | make_key | 3450147 | 4778426 | 1.385 | +38.5% | yes |
| microbit | secp192r1 | compute_public | 4965260 | 6873047 | 1.384 | +38.4% | yes |
| microbit | secp192r1 | shared_secret | 4963925 | 6882737 | 1.387 | +38.7% | yes |
| microbit | secp192r1 | sign | 5330231 | 7239167 | 1.358 | +35.8% | yes |
| microbit | secp192r1 | verify | 5982551 | 6965211 | 1.164 | +16.4% | yes |
| microbit | secp192r1 | make_key | 4967091 | 6875158 | 1.384 | +38.4% | yes |
| microbit | secp224r1 | compute_public | 7583266 | 10480324 | 1.382 | +38.2% | yes |
| microbit | secp224r1 | shared_secret | 7588694 | 10489779 | 1.382 | +38.2% | yes |
| microbit | secp224r1 | sign | 8064108 | 10961607 | 1.359 | +35.9% | yes |
| microbit | secp224r1 | verify | 9298810 | 11005826 | 1.184 | +18.4% | yes |
| microbit | secp224r1 | make_key | 7584863 | 10481355 | 1.382 | +38.2% | yes |
| microbit | secp256r1 | compute_public | 12280465 | 16892780 | 1.376 | +37.6% | yes |
| microbit | secp256r1 | shared_secret | 12274364 | 16898757 | 1.377 | +37.7% | yes |
| microbit | secp256r1 | sign | 12894579 | 17505463 | 1.358 | +35.8% | yes |
| microbit | secp256r1 | verify | 14244588 | 17135200 | 1.203 | +20.3% | yes |
| microbit | secp256r1 | make_key | 12285560 | 16895378 | 1.375 | +37.5% | yes |
| microbit | secp256k1 | compute_public | 12191078 | 15812550 | 1.297 | +29.7% | yes |
| microbit | secp256k1 | shared_secret | 12190317 | 15819448 | 1.298 | +29.8% | yes |
| microbit | secp256k1 | sign | 12801401 | 16418532 | 1.283 | +28.3% | yes |
| microbit | secp256k1 | verify | 13738079 | 16484712 | 1.200 | +20.0% | yes |
| microbit | secp256k1 | make_key | 12190014 | 15806079 | 1.297 | +29.7% | yes |
| mps2-an386 | secp160r1 | compute_public | 1710027 | 2379255 | 1.391 | +39.1% | yes |
| mps2-an386 | secp160r1 | shared_secret | 1710201 | 2380397 | 1.392 | +39.2% | yes |
| mps2-an386 | secp160r1 | sign | 2052915 | 2720619 | 1.325 | +32.5% | yes |
| mps2-an386 | secp160r1 | verify | 2189556 | 2562507 | 1.170 | +17.0% | yes |
| mps2-an386 | secp160r1 | make_key | 1709826 | 2376874 | 1.390 | +39.0% | yes |
| mps2-an386 | secp192r1 | compute_public | 2338069 | 3251106 | 1.391 | +39.1% | yes |
| mps2-an386 | secp192r1 | shared_secret | 2337440 | 3257404 | 1.394 | +39.4% | yes |
| mps2-an386 | secp192r1 | sign | 2650072 | 3563619 | 1.345 | +34.5% | yes |
| mps2-an386 | secp192r1 | verify | 2899951 | 3364980 | 1.160 | +16.0% | yes |
| mps2-an386 | secp192r1 | make_key | 2340075 | 3252922 | 1.390 | +39.0% | yes |
| mps2-an386 | secp224r1 | compute_public | 3487753 | 4854962 | 1.392 | +39.2% | yes |
| mps2-an386 | secp224r1 | shared_secret | 3492513 | 4861099 | 1.392 | +39.2% | yes |
| mps2-an386 | secp224r1 | sign | 3901380 | 5269733 | 1.351 | +35.1% | yes |
| mps2-an386 | secp224r1 | verify | 4391895 | 5191318 | 1.182 | +18.2% | yes |
| mps2-an386 | secp224r1 | make_key | 3489123 | 4856639 | 1.392 | +39.2% | yes |
| mps2-an386 | secp256r1 | compute_public | 6189964 | 8534825 | 1.379 | +37.9% | yes |
| mps2-an386 | secp256r1 | shared_secret | 6184279 | 8535368 | 1.380 | +38.0% | yes |
| mps2-an386 | secp256r1 | sign | 6720066 | 9064403 | 1.349 | +34.9% | yes |
| mps2-an386 | secp256r1 | verify | 7311039 | 8766886 | 1.199 | +19.9% | yes |
| mps2-an386 | secp256r1 | make_key | 6193604 | 8537072 | 1.378 | +37.8% | yes |
| mps2-an386 | secp256k1 | compute_public | 4877951 | 6348665 | 1.302 | +30.2% | yes |
| mps2-an386 | secp256k1 | shared_secret | 4876985 | 6351269 | 1.302 | +30.2% | yes |
| mps2-an386 | secp256k1 | sign | 5406647 | 6872381 | 1.271 | +27.1% | yes |
| mps2-an386 | secp256k1 | verify | 5638242 | 6756342 | 1.198 | +19.8% | yes |
| mps2-an386 | secp256k1 | make_key | 4877591 | 6342456 | 1.300 | +30.0% | yes |

### O3-lib4

| board | curve | op | original | OPT03 | ratio | delta | consistent |
|---|---|---|---:|---:|---:|---:|---|
| microbit | secp160r1 | compute_public | 3450087 | 4781023 | 1.386 | +38.6% | yes |
| microbit | secp160r1 | shared_secret | 3450721 | 4784654 | 1.387 | +38.7% | yes |
| microbit | secp160r1 | sign | 3847527 | 5176649 | 1.345 | +34.5% | yes |
| microbit | secp160r1 | verify | 4255049 | 5009029 | 1.177 | +17.7% | yes |
| microbit | secp160r1 | make_key | 3450147 | 4778426 | 1.385 | +38.5% | yes |
| microbit | secp192r1 | compute_public | 4965260 | 6873047 | 1.384 | +38.4% | yes |
| microbit | secp192r1 | shared_secret | 4963925 | 6882737 | 1.387 | +38.7% | yes |
| microbit | secp192r1 | sign | 5330231 | 7239167 | 1.358 | +35.8% | yes |
| microbit | secp192r1 | verify | 5982551 | 6965211 | 1.164 | +16.4% | yes |
| microbit | secp192r1 | make_key | 4967091 | 6875158 | 1.384 | +38.4% | yes |
| microbit | secp224r1 | compute_public | 7583266 | 10480324 | 1.382 | +38.2% | yes |
| microbit | secp224r1 | shared_secret | 7588694 | 10489779 | 1.382 | +38.2% | yes |
| microbit | secp224r1 | sign | 8064108 | 10961607 | 1.359 | +35.9% | yes |
| microbit | secp224r1 | verify | 9298810 | 11005826 | 1.184 | +18.4% | yes |
| microbit | secp224r1 | make_key | 7584863 | 10481355 | 1.382 | +38.2% | yes |
| microbit | secp256r1 | compute_public | 12280465 | 16892780 | 1.376 | +37.6% | yes |
| microbit | secp256r1 | shared_secret | 12274364 | 16898757 | 1.377 | +37.7% | yes |
| microbit | secp256r1 | sign | 12894579 | 17505463 | 1.358 | +35.8% | yes |
| microbit | secp256r1 | verify | 14244588 | 17135200 | 1.203 | +20.3% | yes |
| microbit | secp256r1 | make_key | 12285560 | 16895378 | 1.375 | +37.5% | yes |
| microbit | secp256k1 | compute_public | 12191078 | 15812550 | 1.297 | +29.7% | yes |
| microbit | secp256k1 | shared_secret | 12190317 | 15819448 | 1.298 | +29.8% | yes |
| microbit | secp256k1 | sign | 12801401 | 16418532 | 1.283 | +28.3% | yes |
| microbit | secp256k1 | verify | 13738079 | 16484712 | 1.200 | +20.0% | yes |
| microbit | secp256k1 | make_key | 12190014 | 15806079 | 1.297 | +29.7% | yes |
| mps2-an386 | secp160r1 | compute_public | 964589 | 1369164 | 1.419 | +41.9% | yes |
| mps2-an386 | secp160r1 | shared_secret | 964764 | 1369425 | 1.419 | +41.9% | yes |
| mps2-an386 | secp160r1 | sign | 1305644 | 1708679 | 1.309 | +30.9% | yes |
| mps2-an386 | secp160r1 | verify | 1322981 | 1550316 | 1.172 | +17.2% | yes |
| mps2-an386 | secp160r1 | make_key | 964340 | 1366709 | 1.417 | +41.7% | yes |
| mps2-an386 | secp192r1 | compute_public | 1136592 | 1623522 | 1.428 | +42.8% | yes |
| mps2-an386 | secp192r1 | shared_secret | 1135950 | 1628516 | 1.434 | +43.4% | yes |
| mps2-an386 | secp192r1 | sign | 1446862 | 1934184 | 1.337 | +33.7% | yes |
| mps2-an386 | secp192r1 | verify | 1513561 | 1764321 | 1.166 | +16.6% | yes |
| mps2-an386 | secp192r1 | make_key | 1138647 | 1625262 | 1.427 | +42.7% | yes |
| mps2-an386 | secp224r1 | compute_public | 1604138 | 2303559 | 1.436 | +43.6% | yes |
| mps2-an386 | secp224r1 | shared_secret | 1608877 | 2307861 | 1.434 | +43.4% | yes |
| mps2-an386 | secp224r1 | sign | 2015351 | 2716109 | 1.348 | +34.8% | yes |
| mps2-an386 | secp224r1 | verify | 2164606 | 2577523 | 1.191 | +19.1% | yes |
| mps2-an386 | secp224r1 | make_key | 1605491 | 2305398 | 1.436 | +43.6% | yes |
| mps2-an386 | secp256r1 | compute_public | 3408728 | 4767679 | 1.399 | +39.9% | yes |
| mps2-an386 | secp256r1 | shared_secret | 3403002 | 4765949 | 1.401 | +40.1% | yes |
| mps2-an386 | secp256r1 | sign | 3935686 | 5294032 | 1.345 | +34.5% | yes |
| mps2-an386 | secp256r1 | verify | 4183660 | 5020755 | 1.200 | +20.0% | yes |
| mps2-an386 | secp256r1 | make_key | 3412318 | 4769788 | 1.398 | +39.8% | yes |
| mps2-an386 | secp256k1 | compute_public | 2097477 | 2783708 | 1.327 | +32.7% | yes |
| mps2-an386 | secp256k1 | shared_secret | 2096437 | 2784001 | 1.328 | +32.8% | yes |
| mps2-an386 | secp256k1 | sign | 2622957 | 3304345 | 1.260 | +26.0% | yes |
| mps2-an386 | secp256k1 | verify | 2581894 | 3111290 | 1.205 | +20.5% | yes |
| mps2-an386 | secp256k1 | make_key | 2096995 | 2777507 | 1.325 | +32.5% | yes |

### Ratio range per board

| profile | op | M0 ratio range | M4 ratio range |
|---|---|---|---|
| O2-lib2 | compute_public | 1.294-1.379 | 1.301-1.386 |
| O2-lib2 | shared_secret | 1.295-1.381 | 1.302-1.388 |
| O2-lib2 | sign | 1.282-1.355 | 1.273-1.347 |
| O2-lib2 | verify | 1.163-1.202 | 1.159-1.199 |
| O2-lib2 | make_key | 1.294-1.379 | 1.300-1.386 |
| O3-lib2 | compute_public | 1.297-1.386 | 1.302-1.392 |
| O3-lib2 | shared_secret | 1.298-1.387 | 1.302-1.394 |
| O3-lib2 | sign | 1.283-1.359 | 1.271-1.351 |
| O3-lib2 | verify | 1.164-1.203 | 1.160-1.199 |
| O3-lib2 | make_key | 1.297-1.385 | 1.300-1.392 |
| O3-lib4 | compute_public | 1.297-1.386 | 1.327-1.436 |
| O3-lib4 | shared_secret | 1.298-1.387 | 1.328-1.434 |
| O3-lib4 | sign | 1.283-1.359 | 1.260-1.348 |
| O3-lib4 | verify | 1.164-1.203 | 1.166-1.205 |
| O3-lib4 | make_key | 1.297-1.385 | 1.325-1.436 |

Cortex-M0 and Cortex-M4 ratios are shown side by side as measured; the difference between them is **not** attributed to the `IT` counting caveat (section 3), because the two builds also differ in instruction set, register allocation and code layout.

### Edge operation (excluded from the comparison)

- opt03 `compute_public_d1`: observed (ok, samples, firmware status) = [(True, 3, 'PASS')]
- original `compute_public_d1`: observed (ok, samples, firmware status) = [(False, 3, 'PASS')]
  - compute_public_d1: firmware errors: ret_unexpected; output_mismatch; ret_unexpected; output_mismatch; ret_unexpected; output_mismatch
  - compute_public_d1: op ok=False

`compute_public_d1` is a correctness-only edge case. On the original revision its fixture check fails; it is therefore listed here and never used as a performance result. The five measured operations are fixture-verified in every run of every cell.

The comparison table therefore has **150 performance ratios** (5 operations x boards x curves x profiles) and **30 correctness-only diagnostic rows** (`compute_public_d1`), which carry their raw windows, medians and verdicts but are structurally incapable of a ratio: the summary row is marked `correctness_only` and its `ratio`/`delta_pct` are `None`.

## 8. Relation to the earlier SysTick tick measurements

The performance report in `docs/qemu-performance.md` reports QEMU *SysTick virtual-time ticks* (wrap-guarded, with the timer's read overhead stated) measured by the **un-instrumented** benchmark firmware. That rig's timed region was exactly the `op->fn()` call, so its ticks excluded the thunk and the markers because the thunk did not exist and the timer read the call directly. In the instrumented copy used here the timed region is `bench_iccall(...)`, so `timer_begin`/`timer_end` bracket the thunk prologue/epilogue and both marker instructions as well: tick values from an instrumented run are therefore not the same quantity as the historical un-instrumented ticks, and this document does not compare or convert them.

The guest-instruction counts here come only from the TCG plugin, never from ticks, and the two units are not interchangeable:

- the tick number is a virtual-time interval derived from QEMU's icount clock; the instruction count is what the TCG plugin attributes between the two markers.
- the instruction window excludes the thunk prologue/epilogue and the two markers by the `- 1` rule and includes the wrapper; the historical ticks excluded the newly added thunk and the markers, because the call was direct and those instructions did not exist in that rig.
- neither number is a real MCU cycle count, and the ratio of the two must not be read as an IPC or a clock-frequency estimate.

What the two agree on qualitatively is the direction: the OPT03 revision executes more instructions and more virtual ticks for the same operations, because the completeness fixes add work to the common path (see `docs/performance-optimization.md`).

## 9. Limitations

- QEMU 10.2.1 TCG is not cycle-accurate. Real MCU cycles require real hardware on a bench with a cycle counter; this environment does not have one, so no cycle claim is made here.
- The counter counts attributed instruction slots (section 3); on ARMv7-M an instruction skipped by a false `IT` condition inside the executed block is still counted, and the dynamic size of that effect is not quantified here. It is not a pipeline retired count.
- One fixture input set per curve is used (fixed dense vectors, including the deterministic RNG replay). Counts are exact for those inputs, not an average over all inputs, and not a worst case.
- The plugin's wall-time cost was observed once with and once without the plugin (section 6); that bounds the run budget but is not a precise overhead measurement.
- The edge operation `compute_public_d1` is measured too, but it is correctness-only and is excluded from the performance comparison; on the original revision it is a known fixture failure and is reported separately rather than as a fast result.
- The window includes the deterministic RNG callback and libgcc helpers when they execute, so it is not a pure API arithmetic cost.

