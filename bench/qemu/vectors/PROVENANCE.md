# Fixture provenance and measurement limits

Owner: QB-02 (firmware / independent vectors). This file describes how
`bench/qemu/vectors/bench_vectors.h` is produced, the stdout contract the runner
parses, and what the firmware is and is not allowed to claim.

## How the expected values are produced

`bench/qemu/gen_vectors.py` is a standalone generator using **only the Python
standard library**:

- Domain parameters (p, a, b, G, n) are written out explicitly from the
  published SEC/X9.62/NIST constants for secp160r1, secp192r1, secp224r1,
  secp256r1 and secp256k1.
- Group arithmetic is an independent affine double-and-add implementation using
  `pow(x, -1, m)` for inversion.
- At generation time the script asserts `G` is on the curve and that `n*G` is
  the point at infinity, and it verifies each generated signature with the
  standard verification equation.

**uECC is never compiled, executed or consulted by the generator.** A wrong uECC
implementation therefore cannot define its own expected answer. The firmware
compares uECC output against these numbers and reports a mismatch as a failure;
a failing operation is never reported as a fast success.

Regenerate with:

```
python3 bench/qemu/gen_vectors.py
```

which rewrites `vectors/bench_vectors.h` and a human-readable audit dump at
`build/qemu-firmware/vectors.json`. The header carries a `fixture_id` derived
from the fixture contents; the firmware echoes it in the `fixture` record so a
report can be tied to an exact fixture revision.

## Scalar selection

- `d = n/3` (private key for `compute_public_key`, ECDH and signing)
- `k = n/5` (nonce replayed by the benchmark RNG for `sign` and `make_key`)
- `peer_priv = n/7` (the other side of the ECDH exchange)

These are dense, high-bit-set values, so they exercise the full ladder rather
than a shortcut. `d = 1` and other trivial scalars are **not** used for the
performance operations; `d = 1` appears only as the separate, non-scored edge
case described below.

## RNG

`uECC_set_rng()` is given a deterministic callback that replays fixture bytes:

- The schedule holds four values, all `< min(p, n)`, so every draw is valid for
  both the `top = n` and `top = p` call sites.
- Values are replayed as **native little-endian words** in the byte order the
  library reads (`uECC_generate_random_int` fills a word array directly). This
  is deliberately not the public big-endian API encoding.
- The index is reset before every timed iteration, so each iteration sees the
  same schedule.
- This is a **benchmark-only stand-in, not a security RNG**: it has no entropy,
  it is fully predictable, and it deliberately excludes the cost of a real
  entropy source. The meta record repeats this in `rng_note`.

## Message representative

The search picks a hash whose `bits2int` result `e` is already `< n`. This makes
the compared revisions agree on the message representative: the older revisions
do not reduce a full-width hash modulo `n`, so a fixture with `e >= n` would
change which arithmetic the revision performs and the comparison would not be
like-for-like.

For secp160r1 the order is 161 bits while components are encoded in 20 bytes, so
the search additionally requires `r < 2^160` and `s < 2^160`. Nothing is
truncated and no retry loop is entered; a fixture that could not satisfy this
would be reported as a generation error instead of being silently accepted.

## Operations

Timed, correctness-checked, performance-eligible:

| op | call |
| --- | --- |
| `compute_public` | `uECC_compute_public_key(d, pub)` |
| `shared_secret` | `uECC_shared_secret(peer_pub, d, secret)` |
| `sign` | `uECC_sign(d, hash, sig)` (nonce from the deterministic RNG) |
| `verify` | `uECC_verify(pub_d, hash, sig)` |
| `make_key` | `uECC_make_key(pub, priv)` (private key from the deterministic RNG) |

Not performance-eligible, excluded from every ratio and table:

- `compute_public_d1` — `d = 1`, timed but `perf_eligible=false`. It must produce
  the generator point. This is the documented edge case that the oldest revision
  fails; a failure here does not fail the run, and its samples are not compared.
- `verify_negative` — a signature with a tampered `s` must be rejected. Not
  timed (`samples=[]`), and it guards against a stub `verify` that always
  returns 1.

`sign` is exercised through `uECC_sign()` with the deterministic RNG, not
`uECC_sign_with_k()`. RFC 6979 deterministic signing
(`uECC_sign_deterministic`) is **not** covered in this round because it needs an
external SHA-256/hash-context implementation; adding one would mean shipping a
hash implementation whose own correctness is not part of this task's scope.

## Correctness gating

Every timed call is made with inputs refreshed from the fixture, and the return
value plus the output bytes are checked against the fixture **outside** the timed
region. Failures are recorded per operation:

- `ret != 1` → `ret_unexpected`
- output bytes differ from the fixture → `output_mismatch`
- a sample of exactly 0 ticks → `tick_delta_zero` (below counter resolution)
- COUNTFLAG raised inside the window → `tick_wrap_detected` (see Timing)
- a paint/guard bound that is not word-aligned → `stack_align_invalid`

An operation reporting `ok=false` is excluded from performance comparisons by
the runner, never folded into a ratio.

## Timing

The firmware times only the uECC call, using the SysTick counter at
`0xE000E010` polled in software (reload `0xFFFFFF`, processor clock, no
interrupt). On both QEMU machines that counter is driven by QEMU's virtual
clock, so under `-icount shift=0,align=off,sleep=off` its ticks are a
deterministic function of virtual time driven by instruction retirement.

- Unit: **ticks**, reported together with `timer_hz` from the linker script
  (16 MHz microbit, 25 MHz mps2-an386), the raw 24-bit reload mask
  (`timer_reload_mask`) and the full cycle length (`timer_period_ticks =
  reload + 1`).
- Wrap handling is fail-closed. The harness clears COUNTFLAG at the start of
  every timed window (`timer_begin`) and reads it immediately at the end
  (`timer_end`). Masking alone cannot distinguish one wrap from a window that
  wrapped several times and landed on a small residue, so a window in which
  COUNTFLAG was raised is reported as `timer_wrapped[i]=true` /
  `tick_wrap_detected=true` / `timer_wrap_ok=false`, `ok=false`, and the run
  exit status becomes 2 with `done.samples_usable=false`. Cross-wrap timing is
  not supported; it is rejected. A zero delta (`tick_delta_zero`) is also
  treated as a timing failure and sets `ok=false`.
- The 24-bit counter cannot be used to time an operation that takes longer
  than one cycle (16777216 ticks); such a run fails instead of producing a
  plausible-looking number. `-DBENCH_TIMER_RELOAD=<small>` is a test-only
  override used to inject a wrapping window cheaply.
- `SYS_ELAPSED` / `SYS_TICKFREQ` are deliberately **not** used: in this QEMU they
  are host wall-clock (`get_clock()` = `CLOCK_MONOTONIC`), so they measure the
  host, not the guest.
- Nothing in the firmware converts ticks to real hardware cycles or to a real
  CPU frequency. These are simulated virtual-time ticks, not silicon cycles, and
  QEMU is not cycle-accurate.
- SysTick on the QEMU microbit machine is an emulation artifact (the modelled
  nRF51 SoC has no SysTick); it is a measurement interface, not a claim about
  real micro:bit hardware.

## Stack high-water

`stack_peak` is a **paint/scan high-water mark of bytes actually written below
the harness baseline SP**:

- The window `[lo, sp - BENCH_STACK_GAP)` is painted with `0xA5A5A5A5` by an
  assembly leaf helper (no push, no frame of its own), then scanned after the
  call for the lowest overwritten word.
- `lo` is `__stack_limit + BENCH_STACK_GUARD` from the linker script, clamped so
  at most `BENCH_STACK_PAINT_CAP` (16384) bytes are painted; the guard bytes are
  never inside the measured window.
- `BENCH_STACK_GAP` (256 bytes) directly below the baseline SP is left unpainted
  so the caller's spill slots and the scan routine's own frame cannot be
  mistaken for benchmark stack usage; a clean window therefore reports the depth
  as exactly the gap, i.e. "at most 256 bytes".
- The measurement excludes the harness frame above the baseline SP and is
  word-granular (4 bytes). It is **not** a static frame size and **not** an upper
  bound over all paths.
- A `BENCH_STACK_GUARD`-byte (64) guard region at the very bottom of the stack is
  painted once at startup and checked before the first paint of every operation
  and after EVERY iteration. A transient intrusion is therefore recorded even
  though later paints never touch the guard again; the flag is sticky for the
  operation and for the run.

Because QEMU does not model a stack-limit fault, and because a write into
unbacked or aliased memory can be silently discarded and read back as zero, a
"clean" scan of a window that never received the sentinel would look like a
suspiciously small, plausible peak. Every measurement is therefore validated:

| field | meaning |
| --- | --- |
| `stack_align_ok` | baseline SP, `__stack_limit` and `_estack` are all word-aligned |
| `stack_range_ok` | baseline SP is inside `(__stack_limit, _estack]` and leaves room for the guard, the window and the gap |
| `stack_paint_verified` | both ends of the painted window still read back as the sentinel right after painting |
| `stack_paint_exhausted` | the scan found the lowest painted word already overwritten: the window was fully consumed, so the true high-water mark may lie below it |
| `stack_guard_ok` | the guarded floor was untouched at the last check of this operation |
| `stack_peak_valid` | all of the above held and the value may be used |
| `stack_peak` | measured bytes, or `-1` when `stack_peak_valid=false` |
| `stack_peak_by_iter` | per-iteration values, `-1` for an iteration that could not be measured |

If any check fails, the operation is marked `ok=false`, the peak is suppressed
(`-1`), and the process exit status becomes 2 (correctness) or 3 (stack
overflow/paint failure). A plausible-looking number is never reported for a
measurement that did not actually take place.

## Stdout contract (frozen, fw_ver 1)

Output is ASCII JSON Lines written with `SYS_WRITE0`, one object per line, in
this exact order: `meta`, `fixture`, the five scored `op` records, the
`compute_public_d1` `op`, the `verify_negative` `op`, `done`, then the literal
line `BENCH_DONE`, then `SYS_EXIT_EXTENDED`. QEMU delivers `SYS_WRITE0` to its
**stderr**, so a host parser must read both streams; stdout stays empty.

`{"kind":"meta",...}` — `fw`, `fw_ver`, `board`, `board_id`, `cpu`, `curve_id`,
`curve`, `num_bytes`, `num_n_bytes`, `num_words`, `num_n_words`, `hash_size`,
`iterations`, `timer`, `timer_units`, `timer_hz`, `timer_hz_source`,
`timer_period_ticks`, `timer_reload_mask`, `timer_reload_is_default`,
`timer_period_note`, `syst_calib`, `syst_csr_snapshot`, `stack_limit`,
`stack_top`, `stack_paint_max_bytes`, `stack_gap_bytes`, `stack_guard_bytes`,
`stack_guard_painted`, `stack_measure`, `stack_measure_unit_note`,
`fixture_abi_ok`, `rng`, `rng_note`, `semihost`.

`{"kind":"fixture","ok":true,"fixture_id":...,"curve":...,"source":...,"generator":...}`

`{"kind":"op","op":...,"ok":...,"edge":...,"perf_eligible":...,"iterations":N,
"ret":[...],"samples":[...],"timer_wrapped":[bool,...],"stack_peak_by_iter":[...],
"checks":[...],"stack_peak":N,"stack_peak_valid":true,"stack_peak_units":...,
"stack_peak_window_bytes":N,"stack_peak_gap_bytes":N,"stack_paint_cap_bytes":N,
"stack_paint_exhausted":false,"stack_paint_verified":true,"stack_range_ok":true,
"stack_align_ok":true,"stack_guard_ok":true,"tick_delta_zero":false,
"tick_wrap_detected":false,"timer_wrap_ok":true,"errors":[...]}`

- `op` values, in order: `compute_public`, `shared_secret`, `sign`, `verify`,
  `make_key`, `compute_public_d1`, `verify_negative`.
- `samples` are tick deltas, one per iteration, valid only when that
  iteration's `timer_wrapped` entry is false; `verify_negative` has
  `samples: []` and `iterations: 1` because it is not timed.
- `timer_wrapped` is a per-iteration boolean array (one entry per iteration):
  true means SysTick COUNTFLAG was raised inside that timed window, so the
  masked delta is a residue and must be discarded. `tick_wrap_detected` is the
  per-op OR of it and `timer_wrap_ok` is its negation. A wrapped sample is
  emitted for diagnostics only (so the detector is visible in a log), the op
  reports `ok=false`, and the run fails with exit status 2 and
  `done.samples_usable=false`.
- `verify_negative` additionally reports `baseline_ret` (the untampered
  fixture signature must verify, expected 1), `tampered_ret` (expected 0) and
  `tamper_changed_bytes`. It fails if the untampered signature is rejected, so
  a verify stub that always returns 0 cannot pass it.
- `stack_peak` and `stack_peak_by_iter` are `-1` when not validly measured.
- `errors` holds short ASCII codes: `ret_unexpected`, `output_mismatch`,
  `tick_delta_zero`, `tick_wrap_detected`, `stack_align_invalid`,
  `stack_range_invalid`, `stack_paint_not_writable`, `stack_paint_at_limit`,
  `stack_guard_violated`, `baseline_signature_rejected`,
  `tamper_did_not_change_bytes`, `tampered_signature_accepted`.

`{"kind":"done","status":"PASS"|"FAIL","exit_status":0|2|3|4,
"all_perf_ops_ok":...,"timer_wrap_ok":...,"tick_zero_seen":...,
"timer_reload_is_default":...,"samples_usable":...,"edge_d1_ok":...,"abi_ok":...,
"verify_negative_ok":...,"stack_guard_ok":...,"record_truncated_seen":false,
"verdict_note":...}`

The three timing fields have deliberately different scopes:

| field | true means |
| --- | --- |
| `timer_wrap_ok` | no iteration in any operation raised COUNTFLAG (wrap-specific; same meaning as the per-op field) |
| `tick_zero_seen` | at least one iteration's delta was 0 (unresolvable window) |
| `samples_usable` | neither of the above happened: every sample may be used |

`samples_usable` is the aggregate gate a report must check; `timer_wrap_ok` is
NOT that gate, because a run with only zero deltas has `timer_wrap_ok=true` and
`samples_usable=false`. `timer_reload_is_default` must be true on every cell of
a reported matrix: false means the test-only `-DBENCH_TIMER_RELOAD` override was
compiled in and the tick numbers are not comparable.

Exit status: `0` all five scored operations correct, `2` a correctness failure
(including an unrepresentable fixture/ABI mismatch or a truncated record), `3`
stack paint/guard failure, `4` hard fault.

A record that would exceed the output buffer is replaced by
`{"kind":"<kind>","truncated":true,"record_too_long":true}` and forces status 2,
so a parser can never see a silently shortened JSON object.

`bench/qemu/build.json` lists the sources, the per-board linker scripts
(relative to `bench/qemu/`) and the compile flags. It deliberately carries **no**
`BENCH_CURVE_ID` / `BENCH_ITERATIONS` default: the runner must pass both for
every matrix cell, otherwise the reported curve label could disagree with the
compiled curve. `bench.c` only falls back to 4 / 3 when neither is supplied.

The only other firmware-side `-D` overrides are test-only knobs used to prove
the negative paths (`BENCH_TIMER_RELOAD`, `BENCH_STACK_PAINT_CAP`,
`BENCH_STACK_GAP`, `BENCH_STACK_GUARD`). A reported matrix cell must show
`timer_reload_is_default=true` in `done` (or `meta`); the other three only
affect the stack geometry, which is reported per op as
`stack_paint_cap_bytes` / `stack_peak_gap_bytes` / the meta `stack_guard_bytes`,
so a reader can tell whether a cell used the shipped geometry.
