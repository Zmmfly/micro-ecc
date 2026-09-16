/*
 * selftest_targets.S -- calibration targets for the IC-01 instruction-window
 * counter.
 *
 * These functions have fully known, straight-line or fixed-trip-count bodies
 * written in Thumb1 assembly. scripts/bench_qemu_instructions.py derives the
 * exact expected dynamic instruction count of each one from objdump, and the
 * insnwin plugin must reproduce it. This validates the window boundary rule and
 * proves that a callee reached through a nested call is included.
 *
 * Labels with a "_body" / "_tail" suffix (not function-typed, so objdump does
 * not print a header for them) delimit the loop segments the script counts.
 */

    .syntax unified
    .thumb
    .text
    .align 2

/* int cal_empty(void): 2 instructions. */
    .global cal_empty
    .type   cal_empty, %function
    .thumb_func
cal_empty:
    movs    r0, #0
    bx      lr

/* int cal_nops(void): 7 nops + return = 9 instructions. */
    .global cal_nops
    .type   cal_nops, %function
    .thumb_func
cal_nops:
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    movs    r0, #0
    bx      lr

/* int cal_loop(void): fixed 5-trip loop; returns 1+2+3+4+5 = 15.
   dynamic = setup(2) + 5 * body(4) + tail(1) = 23. */
    .global cal_loop
    .type   cal_loop, %function
    .thumb_func
cal_loop:
    movs    r0, #0
    movs    r1, #0
cal_loop_body:
    adds    r1, r1, #1
    adds    r0, r0, r1
    cmp     r1, #5
    bne     cal_loop_body
cal_loop_tail:
    bx      lr
    .global cal_loop_limit
cal_loop_limit:

/* int cal_nested(void): own body 3 instructions + cal_nops subtree (9).
   Proves a callee reached through a real nested call is inside the window.
   push {r4, lr} / pop {r4, pc} keep SP 8-byte aligned at the nested call, as
   AAPCS requires; the instruction counts are 1 + 1 + 1 either way. */
    .global cal_nested
    .type   cal_nested, %function
    .thumb_func
cal_nested:
    push    {r4, lr}
    bl      cal_nops
    pop     {r4, pc}
    .global cal_nested_limit
cal_nested_limit:

/* int cal_reenter(void): negative-control / event-probe target. It starts a
   second instrumented window (tag 1) from inside an already open window (tag 0),
   which the plugin must reject as a nested begin. The returned value is
   meaningless; it exists to exercise the nesting check. */
    .global cal_reenter
    .type   cal_reenter, %function
    .thumb_func
cal_reenter:
    push    {r4, lr}
    ldr     r0, =cal_nops
    movs    r1, #1
    bl      bench_iccall
    pop     {r4, pc}
    .global cal_reenter_limit
cal_reenter_limit:

/* int cal_branch(void): a taken conditional branch skips one instruction.
   movs/cmp/beq are executed, the "movs r0, #99" is skipped, then bx lr.
   static = 5, executed = 4; returns 1. */
    .global cal_branch
    .type   cal_branch, %function
    .thumb_func
cal_branch:
    movs    r0, #1
    cmp     r0, #1
    beq     cal_branch_join
cal_branch_skipmid:
    movs    r0, #99
cal_branch_join:
    bx      lr
    .global cal_branch_limit
cal_branch_limit: