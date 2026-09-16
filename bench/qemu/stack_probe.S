/* Leaf assembly helpers for the stack paint/scan high-water measurement.
 *
 * Both routines are pure leaves: they push nothing, keep no frame, allocate no
 * locals and touch only r0-r3 and r12 (all caller-clobbered in AAPCS), so they
 * cannot disturb the stack depth they are measuring.
 *
 * Exactly one instruction set is used, so a single object file is valid for
 * both Cortex-M0 (Thumb-1) and Cortex-M4 (Thumb-2):
 *   - no post-indexed STR (Thumb-2 only),
 *   - no memcpy/memset call and no literal pool load inside the loop,
 *   - the sentinel 0xA5A5A5A5 is built with movs/lsls/adds only.
 * bench.c statically asserts BENCH_STACK_SENTINEL == 0xA5A5A5A5 so the two
 * files cannot drift apart.
 *
 * The caller passes the boundaries in registers, so these routines never need
 * to materialise a linker constant and no absolute immediate is used.
 *
 *  void bench_stack_paint(uint32_t lo, uint32_t hi);
 *      writes the sentinel to every 4-byte word in [lo, hi)
 *  uint32_t bench_stack_scan(uint32_t lo, uint32_t hi);
 *      returns the address of the LOWEST word in [lo, hi) whose content is not
 *      the sentinel, or `hi` when every word is still intact.
 *      Returning `hi` (rather than `lo`) keeps "region clean" and "the lowest
 *      painted word was already overwritten" distinguishable: the latter means
 *      the paint window was fully consumed and the real high-water mark may lie
 *      below it, so the caller must not report it as a peak.
 */

    .syntax unified
    .thumb
    .text

    .global bench_stack_paint
    .type   bench_stack_paint, %function
    .thumb_func
bench_stack_paint:
    movs    r3, #0xA5
    lsls    r3, r3, #8
    adds    r3, #0xA5
    lsls    r3, r3, #8
    adds    r3, #0xA5
    lsls    r3, r3, #8
    adds    r3, #0xA5
1:
    cmp     r0, r1
    bhs     2f
    str     r3, [r0]
    adds    r0, r0, #4
    b       1b
2:
    bx      lr
    .size   bench_stack_paint, . - bench_stack_paint

    .global bench_stack_scan
    .type   bench_stack_scan, %function
    .thumb_func
bench_stack_scan:
    movs    r2, #0xA5
    lsls    r2, r2, #8
    adds    r2, #0xA5
    lsls    r2, r2, #8
    adds    r2, #0xA5
    lsls    r2, r2, #8
    adds    r2, #0xA5
    movs    r3, r0
1:
    cmp     r3, r1
    bhs     2f
    ldr     r0, [r3]
    cmp     r0, r2
    bne     3f
    adds    r3, r3, #4
    b       1b
2:
    movs    r0, r1          /* region intact: report hi */
    bx      lr
3:
    movs    r0, r3          /* lowest dirty word */
    bx      lr
    .size   bench_stack_scan, . - bench_stack_scan

    .end
