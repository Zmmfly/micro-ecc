/*
 * selftest_targets_m4.S -- M4-only calibration target that uses an IT block.
 *
 * IT (conditional execution) is a Thumb-2 feature, so this file is compiled
 * only into the Cortex-M4 calibration firmware. Its purpose is to pin down the
 * TCG event semantics of the counter: the counter counts the instructions whose
 * execution hook ran, i.e. the instructions actually executed along the taken
 * path. An instruction skipped by a false IT condition is not counted, and it is
 * not a pipeline "retired" count.
 *
 *   int cal_cond(void): r0 = 1, cmp eq, then ITE eq:
 *       moveq r1, #2   (executed)
 *       movne r1, #3   (skipped)
 *   returns 2.
 *
 * Static instruction count = 7; the one conditionally skipped instruction makes
 * the expected dynamic count 6 - i.e. own count minus the skipped one.
 */

    .syntax unified
    .thumb
    .text
    .align 2

    .global cal_cond
    .type   cal_cond, %function
    .thumb_func
cal_cond:
    movs    r0, #1
    cmp     r0, #1
    ite     eq
    moveq   r1, #2
    movne   r1, #3
cal_cond_join:
    movs    r0, r1
    bx      lr
    .global cal_cond_limit
cal_cond_limit:
