/*
 * selftest.c -- bare-metal calibration driver for the IC-01 instruction-window
 * counter (QEMU microbit / mps2-an386).
 *
 * It calls each known calibration target exactly once through the instrumented
 * thunk bench_iccall(), checks the returned values, prints a short semihosting
 * summary, and exits with status 0 (all good) or 2 (a returned value was
 * wrong). The instruction counts themselves are measured by the insnwin TCG
 * plugin and compared against objdump-derived expectations by
 * scripts/bench_qemu_instructions.py; this firmware only guarantees that each
 * target was actually entered once with the expected argument.
 *
 * Reused read-only from the frozen benchmark firmware: the linker scripts and
 * startup.c under bench/qemu/ (startup.c calls bench_main()).
 */

#include <stdint.h>

extern int bench_iccall(int (*fn)(void), int tag);

extern int cal_empty(void);
extern int cal_nops(void);
extern int cal_loop(void);
extern int cal_nested(void);
extern int cal_branch(void);
extern int cal_reenter(void);
#ifdef INS_SELFTEST_COND
extern int cal_cond(void);
#endif

/* Windows, in tag order; the script asserts this exact mapping. */
enum { TAG_EMPTY = 0, TAG_NOPS = 1, TAG_LOOP = 2, TAG_NESTED = 3, TAG_BRANCH = 4,
#ifdef INS_SELFTEST_COND
       TAG_COND = 5,
#endif
       TAG_LIMIT };
#define TAG_COUNT ((int)TAG_LIMIT)

/* The frozen startup.c puts HardFault_Handler in the vector table; in the
   benchmark firmware it lives in bench.c, which this selftest does not build. */
void HardFault_Handler(void)
{
    for (;;) {
    }
}

static void semi_write0(const char *s)
{
    register unsigned long op __asm__("r0") = 0x04u;
    register const char *arg __asm__("r1") = s;
    __asm__ volatile("bkpt 0xab" : "+r"(op) : "r"(arg) : "memory");
}
static void semi_exit(int status) __attribute__((noreturn));

static void semi_exit(int status)
{
    static uint32_t blk[2];
    register unsigned long op __asm__("r0") = 0x20u; /* SYS_EXIT_EXTENDED */
    register const uint32_t *arg __asm__("r1") = blk;

    blk[0] = 0x20026u; /* ADP_Stopped_ApplicationExit */
    blk[1] = (uint32_t)status;
    __asm__ volatile("bkpt 0xab" : "+r"(op) : "r"(arg) : "memory");
    for (;;) {
    }
}

static char *put_str(char *p, const char *s)
{
    while (*s != '\0') {
        *p++ = *s++;
    }
    return p;
}

static char *put_i32(char *p, int32_t v)
{
    char tmp[12];
    unsigned n = 0u;

    if (v < 0) {
        *p++ = '-';
        v = -v;
    }
    if (v == 0) {
        tmp[n++] = '0';
    }
    while (v > 0) {
        tmp[n++] = (char)('0' + (int)(v % 10));
        v /= 10;
    }
    while (n > 0u) {
        *p++ = tmp[--n];
    }
    return p;
}

void bench_main(void)
{
    char line[96];
    char *p = line;
    int rets[TAG_COUNT];
    int i;
    int bad = 0;

#ifdef INS_SELFTEST_NEST
    /* Nesting negative control: open window 0 and, from inside it, window 1.
       The plugin must reject this; the firmware only reports the call values. */
    rets[TAG_EMPTY] = bench_iccall(cal_reenter, TAG_EMPTY);
    p = put_str(p, "SELFTEST nest ret=");
    p = put_i32(p, rets[TAG_EMPTY]);
    *p++ = '\n';
    *p = '\0';
    semi_write0(line);
    semi_write0("SELFTEST NEST\n");
    semi_exit(0);
#else
    rets[TAG_EMPTY] = bench_iccall(cal_empty, TAG_EMPTY);
    rets[TAG_NOPS] = bench_iccall(cal_nops, TAG_NOPS);
    rets[TAG_LOOP] = bench_iccall(cal_loop, TAG_LOOP);
    rets[TAG_NESTED] = bench_iccall(cal_nested, TAG_NESTED);
    rets[TAG_BRANCH] = bench_iccall(cal_branch, TAG_BRANCH);

    if (rets[TAG_EMPTY] != 0 || rets[TAG_NOPS] != 0 ||
        rets[TAG_LOOP] != 15 || rets[TAG_NESTED] != 0 ||
        rets[TAG_BRANCH] != 1) {
        bad = 1;
    }
#ifdef INS_SELFTEST_COND
    rets[TAG_COND] = bench_iccall(cal_cond, TAG_COND);
    if (rets[TAG_COND] != 2) {
        bad = 1;
    }
#endif
    /* The thunk transfers control with "bx r4", so the function pointer must
       carry the Thumb bit (bit 0 set) and the end marker stored in lr is coded
       with an explicit "+ 1". Verify the pointer half of that contract rather
       than assuming the toolchain sets it. */
    if (((uintptr_t)(void (*)(void))cal_empty & 1u) == 0u) {
        bad = 1;
    }

    p = put_str(p, "SELFTEST rets=");
    for (i = 0; i < TAG_COUNT; i++) {
        p = put_i32(p, rets[i]);
        if (i != TAG_COUNT - 1) {
            *p++ = ',';
        }
    }
    *p++ = '\n';
    *p = '\0';
    semi_write0(line);

    semi_write0(bad ? "SELFTEST FAIL\n" : "SELFTEST OK\n");
    semi_exit(bad ? 2 : 0);
#endif
}
