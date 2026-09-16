/*
 * insnwin_thunk.S -- Thumb1-compatible instrumented indirect-call thunk.
 *
 * Part of the IC-01 instruction-window measurement tooling. This file is NOT
 * part of the production library, and it is NOT part of the frozen benchmark
 * firmware tree under bench/qemu (which is left byte-identical). It is
 * compiled only into a throw-away firmware copy under build/.
 *
 *   int bench_iccall(int (*fn)(void), int tag);
 *
 * The thunk performs an indirect call to fn while making the call window
 * visible to the QEMU TCG plugin bench/qemu-instructions/plugin/insnwin.c:
 *
 *   bench_icwin_begin_<tag>   address of the single "bx r4" that transfers
 *                             control to fn        (begin marker)
 *   bench_icwin_end_<tag>     address of the single "b .Lic_fin" reached when
 *                             fn returns           (end marker)
 *
 * Both markers are branch instructions, so each one is the last instruction of
 * its translation block; a counter incremented once per executed guest
 * instruction therefore has an exact value at the instant a marker executes,
 * and the difference of the two snapshots is exact to the instruction:
 *
 *   T(begin) = instructions executed through the begin marker inclusive
 *   T(end)   = instructions executed through the end marker inclusive
 *   window   = T(end) - T(begin) - 1
 *            = the dynamic instruction subtree of fn
 *
 * The "- 1" removes the end marker ("b .Lic_fin") itself. The begin marker is
 * the call instruction and is deliberately excluded from the window, so the
 * window is exactly the callee subtree: for the benchmark it is the bench op
 * wrapper plus the uECC public API plus every dynamically executed callee
 * (internal helpers, libgcc helpers, the RNG callback, ...).
 *
 * The prologue (push/dispatch) runs before the begin marker and the epilogue
 * (pop {r4, pc}) runs after the end marker, so neither is inside the window.
 *
 * The indirect call is written as "mov lr, <return>; bx fn" with an explicit
 * tagged return address rather than "blx fn": the window must begin at a
 * dedicated instruction carrying a global, nm-resolvable label and end at a
 * known branch reached only by that return. Writing the transfer this way makes
 * both boundaries explicit and independent of assembler/linker Thumb-bit
 * handling. The same source assembles for ARMv6-M (Cortex-M0) and ARMv7-M
 * (Cortex-M4), so the counting rule is identical on both boards.
 *
 * Only plain (non-func) labels are used for pool entries, and every stored
 * code address gets an explicit "+ 1" Thumb bit, so the value seen by the
 * plugin and by lr is exactly the odd/even address the assembler resolved
 * locally; no linker Thumb-bit rewriting is involved.
 */

    .syntax unified
    .thumb
    .text
    .align 2

/* Number of instrumented call sites (must match bench_ops[] and insnwin.c). */
#define INS_WINDOW_COUNT 6

    .global bench_iccall
    .type   bench_iccall, %function
    .thumb_func
bench_iccall:
    /* r0 = fn, r1 = tag (0 .. INS_WINDOW_COUNT-1) */
    push    {r4, lr}                /* prologue: outside the window */
    mov     r4, r0                  /* r4 (callee-saved) = fn */
    adr     r2, .Lic_stubtab        /* table of per-tag begin stubs */
    lsls    r3, r1, #2
    ldr     r1, [r2, r3]
    bx      r1                      /* -> bench_icstub_<tag> (still outside) */

/*
 * One stub per tag. Entered through the dispatcher above, so lr here is
 * meaningless; the stub installs the per-tag end marker as the return address
 * and then performs the real indirect call.
 */
    .macro INS_STUB n
    .global bench_icstub_\n
bench_icstub_\n:
    ldr     r1, .Lic_end\n          /* r1 = bench_icwin_end_\n plus Thumb bit */
    mov     lr, r1
    .global bench_icwin_begin_\n
bench_icwin_begin_\n:
    bx      r4                      /* BEGIN marker; ends its translation block */
    .global bench_icwin_end_\n
bench_icwin_end_\n:
    b       .Lic_fin                /* END marker; fn returned here */
    .endm

    INS_STUB 0
    INS_STUB 1
    INS_STUB 2
    INS_STUB 3
    INS_STUB 4
    INS_STUB 5

.Lic_fin:
    pop     {r4, pc}                /* epilogue: outside the window */

    .align 2
.Lic_stubtab:
    .word   bench_icstub_0 + 1
    .word   bench_icstub_1 + 1
    .word   bench_icstub_2 + 1
    .word   bench_icstub_3 + 1
    .word   bench_icstub_4 + 1
    .word   bench_icstub_5 + 1
.Lic_end0:
    .word   bench_icwin_end_0 + 1
.Lic_end1:
    .word   bench_icwin_end_1 + 1
.Lic_end2:
    .word   bench_icwin_end_2 + 1
.Lic_end3:
    .word   bench_icwin_end_3 + 1
.Lic_end4:
    .word   bench_icwin_end_4 + 1
.Lic_end5:
    .word   bench_icwin_end_5 + 1

    .size   bench_iccall, . - bench_iccall
