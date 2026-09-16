/* Bare-metal QEMU benchmark firmware for micro-ecc.
 *
 * Purpose: run the five public uECC operations on a Cortex-M0 (QEMU microbit)
 * and a Cortex-M4 (QEMU mps2-an386), check every result against an independent
 * fixture, and print machine-readable records for scripts/bench_qemu.py.
 *
 * Hard rules this firmware follows:
 *   - Expected values come from bench/qemu/vectors/bench_vectors.h, generated
 *     by bench/qemu/gen_vectors.py with a standalone Python group
 *     implementation. uECC never defines its own expected answer.
 *   - Correctness checking happens outside the timed region; a failed return
 *     value is never reported as a fast success.
 *   - The timed region contains only the uECC call: no printing, no checking,
 *     no RNG bookkeeping beyond the deterministic callback itself.
 *   - Timing uses the SysTick virtual-time counter, not SYS_ELAPSED (which QEMU
 *     implements as host CLOCK_MONOTONIC). The unit is reported as raw ticks
 *     with the counter frequency; this firmware makes no claim about real
 *     hardware cycles.
 *   - The RNG callback replays a fixed fixture value. It is a deterministic
 *     benchmark-only stand-in, not a security RNG, and it deliberately excludes
 *     the cost of a real entropy source.
 */

#include <stdint.h>

#include "uECC.h"
#include "vectors/bench_vectors.h"

#ifndef BENCH_CURVE_ID
#define BENCH_CURVE_ID 4
#endif
#ifndef BENCH_ITERATIONS
#define BENCH_ITERATIONS 3
#endif

#if BENCH_CURVE_ID < 1 || BENCH_CURVE_ID > BENCH_NUM_CURVES
#error "BENCH_CURVE_ID must select an existing fixture curve"
#endif
#if BENCH_ITERATIONS < 1 || BENCH_ITERATIONS > 8
#error "BENCH_ITERATIONS must be in 1..8"
#endif

#define BENCH_FW_VER 1
#define BENCH_MAX_ITER 8
/* Output buffer for one JSON record. The meta record is the longest (it now
   carries the timer, stack and RNG policy fields); the observed maximum on both
   boards is well under 1 KiB, and a record that ever overflows is replaced by
   an explicit truncated marker instead of being emitted short. */
#define BENCH_OUT_SIZE 2048

/* Stack measurement geometry.
 *   BENCH_STACK_GAP       bytes directly below the baseline SP that are left
 *                         unpainted so that the returning caller's spill slots
 *                         and the scan routine's own frame cannot be mistaken
 *                         for benchmark stack usage.
 *   BENCH_STACK_PAINT_CAP maximum painted span, so that the harness cost stays
 *                         bounded on a large RAM board.
 *   BENCH_STACK_GUARD     bytes painted once at the very bottom of the stack;
 *                         if the benchmark ever reaches them, that is a
 *                         stack overflow and the run fails.
 * All three are overridable with -D only for the deliberate stack-failure test
 * in build/qemu-firmware; the shipped build uses the defaults below.
 */
#ifndef BENCH_STACK_GAP
#define BENCH_STACK_GAP 256u
#endif
#ifndef BENCH_STACK_PAINT_CAP
#define BENCH_STACK_PAINT_CAP 16384u
#endif
#ifndef BENCH_STACK_GUARD
#define BENCH_STACK_GUARD 64u
#endif
#define BENCH_STACK_SENTINEL 0xA5A5A5A5u

#if BENCH_STACK_SENTINEL != 0xA5A5A5A5u
#error "bench_stack_paint/scan hard-code the 0xA5A5A5A5 sentinel"
#endif

/* ------------------------------------------------------------------ */
/* Linker-provided absolute symbols (their address *is* the value)     */
/* ------------------------------------------------------------------ */

extern uint32_t __bench_board_id;
extern uint32_t __bench_tick_hz;
extern uint32_t __stack_limit;
extern uint32_t _estack;

/* The address of a linker-provided absolute symbol *is* its value. GCC may
   nevertheless fold comparisons against constants (it assumes the address of a
   declared object is non-zero and suitably aligned), which silently erased the
   board-name branch at -O2. Values therefore pass through an optimization
   barrier so the compiler must use the linker's number. */
static uint32_t linker_u32(const uint32_t *sym)
{
    uint32_t v = (uint32_t)(uintptr_t)sym;

    __asm__ volatile("" : "+r"(v));
    return v;
}

static uint32_t stack_limit_value(void)
{
    return linker_u32(&__stack_limit);
}

static uint32_t stack_top_value(void)
{
    /* _estack is the initial SP: the address just past the stack region. */
    return linker_u32(&_estack);
}

static uint32_t board_id_value(void)
{
    return linker_u32(&__bench_board_id);
}

static uint32_t tick_hz_value(void)
{
    return linker_u32(&__bench_tick_hz);
}

static const char *board_name(uint32_t id)
{
    return (id == 1u) ? "mps2-an386" : "microbit";
}

static const char *board_cpu(uint32_t id)
{
    return (id == 1u) ? "cortex-m4" : "cortex-m0";
}

/* ------------------------------------------------------------------ */
/* SysTick as the virtual-time counter                                 */
/* ------------------------------------------------------------------ */

#define SYST_CSR (*(volatile uint32_t *)0xE000E010u)
#define SYST_RVR (*(volatile uint32_t *)0xE000E014u)
#define SYST_CVR (*(volatile uint32_t *)0xE000E018u)
#define SYST_CALIB (*(volatile uint32_t *)0xE000E01Cu)

#define SYST_CSR_ENABLE (1u << 0)
#define SYST_CSR_TICKINT (1u << 1)
#define SYST_CSR_CLKSOURCE (1u << 2)
#define SYST_CSR_COUNTFLAG (1u << 16)

/* The 24-bit SysTick reload value is a mask; the number of ticks in a full
   cycle is one more than that. Keeping the two apart matters: a window of
   exactly SYST_RELOAD_MASK ticks wraps once, and the wrapped count is
   indistinguishable from a tiny one. */
#define SYST_RELOAD_MAX 0x00FFFFFFu

/* Test-only override. build/qemu-firmware uses a tiny reload value to inject a
   wrapping window cheaply and prove that wrap detection fires; the shipped
   build never defines it. */
#ifndef BENCH_TIMER_RELOAD
#define BENCH_TIMER_RELOAD SYST_RELOAD_MAX
#endif

#define SYST_RELOAD_MASK BENCH_TIMER_RELOAD
#define SYST_PERIOD_TICKS (SYST_RELOAD_MASK + 1u)

static void timer_init(void)
{
    SYST_RVR = SYST_RELOAD_MASK;
    SYST_CVR = 0u; /* clears CVR and COUNTFLAG; reloads from RVR next clock */
    /* Processor clock (mandatory choice on microbit, explicit on mps2-an386),
       no TICKINT: the counter is polled, it never raises an exception. */
    SYST_CSR = SYST_CSR_CLKSOURCE | SYST_CSR_ENABLE;
}

/* Start a measurement window. Reading SYST_CSR clears COUNTFLAG, so a wrap is
   reported only if it happens inside this window. */
static uint32_t timer_begin(void)
{
    (void)SYST_CSR; /* clear COUNTFLAG */
    return SYST_CVR;
}

/* End a measurement window.
   COUNTFLAG is authoritative: masking a delta cannot tell one wrap from a
   window that wrapped many times and landed on a small residue, because the
   two produce the same 24-bit value. A wrap therefore invalidates the sample
   instead of being silently folded into a plausible-looking number.
   The reload mask is still applied so the arithmetic stays defined, but a
   wrapped sample is never accepted as a tick count. */
static uint32_t timer_end(uint32_t start, int *wrapped)
{
    uint32_t end = SYST_CVR;
    uint32_t csr = SYST_CSR; /* counts as the flag read; clears COUNTFLAG */

    *wrapped = ((csr & SYST_CSR_COUNTFLAG) != 0u) ? 1 : 0;
    return (uint32_t)((start - end) & SYST_RELOAD_MASK);
}

/* ------------------------------------------------------------------ */
/* Semihosting: SYS_WRITE0 output, SYS_EXIT_EXTENDED termination       */
/* ------------------------------------------------------------------ */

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

/* ------------------------------------------------------------------ */
/* Minimal JSON-lines emitter (no printf, no newlib)                   */
/* ------------------------------------------------------------------ */

static char out_buf[BENCH_OUT_SIZE];
static unsigned out_len;
static int out_overflow;
static int out_truncated_seen;
static const char *out_kind = "";

static void out_reset(void)
{
    out_len = 0u;
    out_overflow = 0;
}

static void out_ch(char c)
{
    if (out_len < (unsigned)(BENCH_OUT_SIZE - 2)) {
        out_buf[out_len++] = c;
    } else {
        /* A record that does not fit must never be emitted as if it were
           complete: line_end() replaces it with an explicit marker. */
        out_overflow = 1;
    }
}

static void out_str(const char *s)
{
    while (*s != '\0') {
        out_ch(*s++);
    }
}

static void out_u32(uint32_t v)
{
    char tmp[10];
    unsigned n = 0u;

    if (v == 0u) {
        out_ch('0');
        return;
    }
    while (v != 0u && n < 10u) {
        tmp[n++] = (char)('0' + (char)(v % 10u));
        v /= 10u;
    }
    while (n != 0u) {
        out_ch(tmp[--n]);
    }
}

static void out_i32(int32_t v)
{
    if (v < 0) {
        out_ch('-');
        out_u32(0u - (uint32_t)v);
    } else {
        out_u32((uint32_t)v);
    }
}

static void out_bool(int v)
{
    out_str(v ? "true" : "false");
}

static void kv_u32(const char *k, uint32_t v)
{
    out_ch(',');
    out_ch('"');
    out_str(k);
    out_str("\":");
    out_u32(v);
}

static void kv_i32(const char *k, int32_t v)
{
    out_ch(',');
    out_ch('"');
    out_str(k);
    out_str("\":");
    out_i32(v);
}

static void kv_bool(const char *k, int v)
{
    out_ch(',');
    out_ch('"');
    out_str(k);
    out_str("\":");
    out_bool(v);
}

static void kv_str(const char *k, const char *v)
{
    out_ch(',');
    out_ch('"');
    out_str(k);
    out_str("\":\"");
    out_str(v);
    out_ch('"');
}

static void line_begin(const char *kind)
{
    out_reset();
    out_kind = kind;
    out_str("{\"kind\":\"");
    out_str(kind);
    out_ch('"');
}

static void line_end(void)
{
    if (out_overflow) {
        out_len = 0u;
        out_overflow = 0;
        out_truncated_seen = 1;
        out_str("{\"kind\":\"");
        out_str(out_kind);
        out_str("\",\"truncated\":true,\"record_too_long\":true}\n");
    } else {
        out_ch('}');
        out_ch('\n');
    }
    out_buf[out_len] = '\0';
    semi_write0(out_buf);
    out_reset();
}

static void emit_raw_line(const char *s)
{
    semi_write0(s);
    semi_write0("\n");
}

/* ------------------------------------------------------------------ */
/* Deterministic benchmark-only RNG                                    */
/* ------------------------------------------------------------------ */

#define BENCH_RNG_SLOTS 4

static const uint8_t *rng_schedule; /* BENCH_RNG_SLOTS * BENCH_MAX_RNG */
static unsigned rng_index;
static unsigned rng_calls;

static void rng_reset(void)
{
    rng_index = 0u;
    rng_calls = 0u;
}

static int bench_rng(uint8_t *dest, unsigned size)
{
    const uint8_t *src;
    unsigned i;

    if (size > (unsigned)BENCH_MAX_RNG) {
        return 0; /* refuse rather than silently truncate */
    }
    src = rng_schedule + (unsigned)(rng_index % BENCH_RNG_SLOTS) * (unsigned)BENCH_MAX_RNG;
    for (i = 0; i < size; ++i) {
        dest[i] = src[i];
    }
    rng_index++;
    rng_calls++;
    return 1;
}

/* ------------------------------------------------------------------ */
/* Stack paint / scan (assembly leaves)                                */
/* ------------------------------------------------------------------ */

extern void bench_stack_paint(uint32_t lo, uint32_t hi);
extern uint32_t bench_stack_scan(uint32_t lo, uint32_t hi);

#define BENCH_READ_SP(dst) __asm__ volatile("mov %0, sp" : "=r"(dst))

/* --- stack paint geometry and self-check --------------------------------
 *
 * QEMU does not model a stack-limit fault, and a write to an address that is
 * not backed by RAM may be silently discarded (the mps2-an386 SSRAM alias
 * region is one such case). A "clean" scan of a window that never actually
 * received the sentinel would therefore look like a plausible, tiny stack
 * peak. Every measurement is consequently guarded by:
 *   - an alignment check: baseline SP and both window bounds are word-aligned
 *   - a range check    : stack_limit < sp <= stack_top and non-empty window
 *   - a read-back      : both ends of the painted window still hold the sentinel
 *                        immediately after painting
 *   - a consumed check : the scan must not report the lowest painted word dirty
 *   - a guard check    : the 64-byte floor is excluded from the paint window and
 *                        is verified after EVERY iteration, so a transient
 *                        intrusion cannot be repainted over by the next one
 * If any of these fail, the sample is invalid and the operation reports
 * stack_peak = -1 instead of a number that would look trustworthy.
 *
 * The measured window is [stack_limit + guard, sp - gap): the guard bytes are
 * never painted by the measurement and the gap keeps the caller's spill slots
 * and the scan frame out of the count, so an intrusion into either one is
 * detected rather than absorbed.
 */

#define BENCH_DEPTH_UNKNOWN (-1)

static void stack_guard_paint(void)
{
    uint32_t lo = stack_limit_value();
    bench_stack_paint(lo, lo + BENCH_STACK_GUARD);
}

/* 1 while the guarded floor is untouched. Called at startup, before every
   paint and after every timed call, so a transient intrusion is recorded even
   though the guard is never repainted during the run. */
static int stack_guard_ok(void)
{
    uint32_t lo = stack_limit_value();
    return (bench_stack_scan(lo, lo + BENCH_STACK_GUARD) == lo + BENCH_STACK_GUARD) ? 1 : 0;
}

/* Paint [lo, hi) and confirm the memory really accepted the sentinel. */
static int stack_paint_verified(uint32_t lo, uint32_t hi)
{
    if (hi <= lo) {
        return 0;
    }
    bench_stack_paint(lo, hi);
    if (*(volatile uint32_t *)lo != BENCH_STACK_SENTINEL) {
        return 0;
    }
    if (*(volatile uint32_t *)(hi - 4u) != BENCH_STACK_SENTINEL) {
        return 0;
    }
    return 1;
}

/* ------------------------------------------------------------------ */
/* Work buffers and fixture binding                                    */
/* ------------------------------------------------------------------ */

static const bench_vector_t *V;

static uint8_t buf_pub[BENCH_MAX_PUB];
static uint8_t buf_priv[BENCH_MAX_NBYTES];
static uint8_t buf_peer[BENCH_MAX_PUB];
static uint8_t buf_secret[BENCH_MAX_BYTES];
static uint8_t buf_sig[2 * BENCH_MAX_BYTES];
static uint8_t buf_mkpub[BENCH_MAX_PUB];
static uint8_t buf_mkpriv[BENCH_MAX_NBYTES];

static void bench_memcpy(void *dst, const void *src, unsigned n)
{
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    while (n-- != 0u) {
        *d++ = *s++;
    }
}

static int bench_memcmp(const void *a, const void *b, unsigned n)
{
    const unsigned char *x = (const unsigned char *)a;
    const unsigned char *y = (const unsigned char *)b;
    while (n-- != 0u) {
        if (*x != *y) {
            return 1;
        }
        ++x;
        ++y;
    }
    return 0;
}

static void bench_memset(void *dst, unsigned char v, unsigned n)
{
    unsigned char *d = (unsigned char *)dst;
    while (n-- != 0u) {
        *d++ = v;
    }
}

static uECC_Curve bench_curve(void)
{
#if BENCH_CURVE_ID == 1
    return uECC_secp160r1();
#elif BENCH_CURVE_ID == 2
    return uECC_secp192r1();
#elif BENCH_CURVE_ID == 3
    return uECC_secp224r1();
#elif BENCH_CURVE_ID == 4
    return uECC_secp256r1();
#else
    return uECC_secp256k1();
#endif
}

/* Refresh every timed call's inputs from the fixture, so one operation cannot
   leave state behind for the next iteration. */
static void op_prepare(void)
{
    unsigned nb = V->num_bytes;
    unsigned nnb = V->num_n_bytes;

    bench_memset(buf_pub, 0, sizeof buf_pub);
    bench_memset(buf_priv, 0, sizeof buf_priv);
    bench_memset(buf_peer, 0, sizeof buf_peer);
    bench_memset(buf_secret, 0, sizeof buf_secret);
    bench_memset(buf_mkpub, 0, sizeof buf_mkpub);
    bench_memset(buf_mkpriv, 0, sizeof buf_mkpriv);

    bench_memcpy(buf_pub, V->pub_d, 2u * nb);
    bench_memcpy(buf_priv, V->priv_d, nnb);
    bench_memcpy(buf_peer, V->peer_pub, 2u * nb);
    bench_memcpy(buf_sig, V->sig_r, nb);
    bench_memcpy(buf_sig + nb, V->sig_s, nb);
}

/* ------------------------------------------------------------------ */
/* The five timed operations plus one edge case                        */
/* ------------------------------------------------------------------ */

static int op_compute_public(void)
{
    return uECC_compute_public_key(V->priv_d, buf_pub, bench_curve());
}

static int op_compute_public_d1(void)
{
    uint8_t d1[BENCH_MAX_NBYTES];
    uint32_t nb = V->num_n_bytes;

    bench_memset(d1, 0, sizeof d1);
    d1[nb - 1u] = 1u; /* d = 1 (big-endian), must yield the generator point */
    return uECC_compute_public_key(d1, buf_pub, bench_curve());
}

static int op_shared_secret(void)
{
    return uECC_shared_secret(buf_peer, V->priv_d, buf_secret, bench_curve());
}

static int op_sign(void)
{
    return uECC_sign(V->priv_d, V->hash, V->hash_size, buf_sig, bench_curve());
}

static int op_verify(void)
{
    return uECC_verify(buf_pub, V->hash, V->hash_size, buf_sig, bench_curve());
}

static int op_make_key(void)
{
    return uECC_make_key(buf_mkpub, buf_mkpriv, bench_curve());
}

static int check_public(void)
{
    return (bench_memcmp(buf_pub, V->pub_d, 2u * V->num_bytes) == 0) ? 1 : 0;
}

static int check_public_d1(void)
{
    return (bench_memcmp(buf_pub, V->pub_d1, 2u * V->num_bytes) == 0) ? 1 : 0;
}

static int check_secret(void)
{
    return (bench_memcmp(buf_secret, V->secret, V->num_bytes) == 0) ? 1 : 0;
}

static int check_sign(void)
{
    unsigned nb = V->num_bytes;
    return ((bench_memcmp(buf_sig, V->sig_r, nb) == 0) &&
            (bench_memcmp(buf_sig + nb, V->sig_s, nb) == 0)) ? 1 : 0;
}

static int check_verify(void)
{
    unsigned nb = V->num_bytes;
    return ((bench_memcmp(buf_pub, V->pub_d, 2u * nb) == 0) &&
            (bench_memcmp(buf_sig, V->sig_r, nb) == 0) &&
            (bench_memcmp(buf_sig + nb, V->sig_s, nb) == 0)) ? 1 : 0;
}

static int check_make_key(void)
{
    return ((bench_memcmp(buf_mkpriv, V->mk_priv, V->num_n_bytes) == 0) &&
            (bench_memcmp(buf_mkpub, V->mk_pub, 2u * V->num_bytes) == 0)) ? 1 : 0;
}

typedef struct {
    const char *name;
    int (*fn)(void);
    int (*check)(void);
    int edge;
    int perf_eligible;
} bench_op_t;

static const bench_op_t bench_ops[] = {
    {"compute_public", op_compute_public, check_public, 0, 1},
    {"shared_secret", op_shared_secret, check_secret, 0, 1},
    {"sign", op_sign, check_sign, 0, 1},
    {"verify", op_verify, check_verify, 0, 1},
    {"make_key", op_make_key, check_make_key, 0, 1},
    {"compute_public_d1", op_compute_public_d1, check_public_d1, 1, 0},
};

#define BENCH_NUM_OPS ((unsigned)(sizeof bench_ops / sizeof bench_ops[0]))

typedef struct {
    int ret[BENCH_MAX_ITER];
    uint8_t cmp[BENCH_MAX_ITER];
    uint32_t samples[BENCH_MAX_ITER];
    int32_t stack[BENCH_MAX_ITER];
    uint8_t wrap[BENCH_MAX_ITER];
    unsigned iterations;
    int ok;
    int32_t stack_peak;
    uint32_t window_bytes;
    int exhausted;
    int tick_zero;
    int wrap_seen;
    int paint_verified;
    int range_ok;
    int align_ok;
    int guard_ok;
    int sample_invalid;
    const char *errors[6];
    unsigned nerrors;
} op_report_t;

static op_report_t reports[BENCH_NUM_OPS];
static int stack_guard_violated;

static void add_error(op_report_t *r, const char *msg)
{
    if (r->nerrors < 6u) {
        r->errors[r->nerrors++] = msg;
    }
}

static void run_timed_op(const bench_op_t *op, op_report_t *r)
{
    unsigned i;

    r->iterations = (unsigned)BENCH_ITERATIONS;
    r->ok = 1;
    r->stack_peak = BENCH_DEPTH_UNKNOWN;
    r->window_bytes = 0u;
    r->exhausted = 0;
    r->tick_zero = 0;
    r->wrap_seen = 0;
    r->paint_verified = 1;
    r->range_ok = 1;
    r->align_ok = 1;
    r->guard_ok = 1;
    r->sample_invalid = 0;
    r->nerrors = 0u;

    /* The guard is verified before the first paint of this operation too: an
       earlier operation must not be able to leave the floor dirty unnoticed. */
    if (!stack_guard_ok()) {
        r->guard_ok = 0;
    }

    for (i = 0; i < (unsigned)BENCH_ITERATIONS; ++i) {
        uint32_t sp;
        uint32_t limit;
        uint32_t top;
        uint32_t lo;
        uint32_t hi;
        uint32_t first;
        uint32_t t0;
        uint32_t delta;
        int32_t depth = BENCH_DEPTH_UNKNOWN;
        int wrapped = 0;
        int ret;
        int cmp;
        int painted = 0;

        rng_reset();
        op_prepare();

        BENCH_READ_SP(sp);
        limit = stack_limit_value();
        top = stack_top_value();
        lo = limit;
        hi = 0u;

        /* Explicit alignment and range validation (not a tautology). The paint
           window is word-granular, so every bound it is derived from must be
           word-aligned, and there must be room below the gap for a non-empty
           window above the guard. */
        if (((sp & 3u) != 0u) || ((limit & 3u) != 0u) || ((top & 3u) != 0u)) {
            r->align_ok = 0;
        }
        if ((sp <= limit) || (sp > top) ||
            ((limit + BENCH_STACK_GUARD + 8u) >= (sp - BENCH_STACK_GAP))) {
            r->range_ok = 0;
        }

        if (!r->align_ok || !r->range_ok) {
            r->sample_invalid = 1;
            painted = 0;
            first = 0u;
        } else {
            /* Window excludes the guarded floor and the unpainted gap. */
            lo = (limit + BENCH_STACK_GUARD + 3u) & ~3u;
            hi = (sp - BENCH_STACK_GAP) & ~3u;
            if ((hi - lo) > BENCH_STACK_PAINT_CAP) {
                lo = (hi - BENCH_STACK_PAINT_CAP) & ~3u;
            }
            painted = stack_paint_verified(lo, hi);
            if (!painted) {
                r->paint_verified = 0;
                r->sample_invalid = 1;
                first = 0u;
            }
        }

        t0 = timer_begin();
        ret = op->fn();
        delta = timer_end(t0, &wrapped);
        r->samples[i] = delta;
        r->wrap[i] = (uint8_t)(wrapped ? 1 : 0);

        /* End-of-iteration guard check, before the next paint can cover an
           intrusion: recorded durably, never repainted away. */
        if (!stack_guard_ok()) {
            r->guard_ok = 0;
            r->sample_invalid = 1;
            depth = BENCH_DEPTH_UNKNOWN;
            stack_guard_violated = 1;
        }

        if (painted) {
            first = bench_stack_scan(lo, hi);
            if (first == hi) {
                /* Nothing below the unpainted gap was touched: the depth is at
                   most BENCH_STACK_GAP and is reported as a bounded value. */
                depth = (int32_t)(BENCH_STACK_GAP);
            } else if (first == lo) {
                /* The lowest painted word is dirty: the window was fully
                   consumed (or truncated by the paint cap), so the real
                   high-water mark may lie below it. Not a reportable peak. */
                r->exhausted = 1;
                r->sample_invalid = 1;
                depth = BENCH_DEPTH_UNKNOWN;
            } else {
                depth = (int32_t)(sp - first);
            }
            r->window_bytes = hi - lo;
        }

        if (depth > r->stack_peak) {
            r->stack_peak = depth;
        }

        /* Everything below this line is outside the timed region. */
        cmp = op->check();
        r->ret[i] = ret;
        r->cmp[i] = (uint8_t)(cmp ? 1 : 0);
        r->stack[i] = depth;

        if (delta == 0u) {
            r->tick_zero = 1;
        }
        if (wrapped) {
            r->wrap_seen = 1;
        }
        if (ret != 1) {
            add_error(r, "ret_unexpected");
            r->ok = 0;
        }
        if (cmp == 0) {
            add_error(r, "output_mismatch");
            r->ok = 0;
        }
    }

    /* A timing failure must never be reported as a passing measurement: a zero
       delta means the counter could not resolve the window, and a wrap means
       the masked delta is a residue that could look arbitrarily small. */
    if (r->tick_zero) {
        add_error(r, "tick_delta_zero");
        r->ok = 0;
    }
    if (r->wrap_seen) {
        add_error(r, "tick_wrap_detected");
        r->ok = 0;
    }
    if (r->exhausted) {
        add_error(r, "stack_paint_at_limit");
        r->ok = 0;
    }
    if (!r->align_ok) {
        add_error(r, "stack_align_invalid");
        r->ok = 0;
    }
    if (!r->range_ok) {
        add_error(r, "stack_range_invalid");
        r->ok = 0;
    }
    if (!r->paint_verified) {
        add_error(r, "stack_paint_not_writable");
        r->ok = 0;
    }
    if (!r->guard_ok) {
        add_error(r, "stack_guard_violated");
        r->ok = 0;
        stack_guard_violated = 1;
    }
    if (r->sample_invalid) {
        r->stack_peak = BENCH_DEPTH_UNKNOWN; /* never report an untrusted peak */
    }
}

/* Signature-validation check, deliberately stronger than "a tampered
   signature is rejected": a verify that always returns 0 would satisfy that
   on its own. The untampered fixture signature must be accepted AND the
   tampered one rejected, both against the fixture public key.
   Not timed. */
typedef struct {
    int baseline_ret;
    int tampered_ret;
    int changed;
    int ok;
} verify_negative_t;

static void run_verify_negative(verify_negative_t *out)
{
    unsigned nb = V->num_bytes;
    uint8_t saved[BENCH_MAX_BYTES];

    out->baseline_ret = -1;
    out->tampered_ret = -1;
    out->changed = 0;
    out->ok = 0;

    if ((nb == 0u) || (nb > (unsigned)BENCH_MAX_BYTES)) {
        return;
    }

    /* Rebuild the fixture inputs: without this the check would verify whatever
       the previous operation happened to leave in the shared buffers. */
    op_prepare();

    out->baseline_ret = uECC_verify(buf_pub, V->hash, V->hash_size, buf_sig,
                                    bench_curve());

    bench_memcpy(saved, buf_sig + nb, nb);
    buf_sig[(2u * nb) - 1u] ^= 0x01u;
    out->changed = (bench_memcmp(saved, buf_sig + nb, nb) != 0) ? 1 : 0;
    out->tampered_ret = uECC_verify(buf_pub, V->hash, V->hash_size, buf_sig,
                                    bench_curve());
    bench_memcpy(buf_sig + nb, saved, nb);

    out->ok = ((out->baseline_ret == 1) && (out->changed != 0) &&
               (out->tampered_ret == 0)) ? 1 : 0;
}

/* ------------------------------------------------------------------ */
/* Records                                                             */
/* ------------------------------------------------------------------ */

static void emit_meta(uint32_t board, unsigned abi_ok)
{
    line_begin("meta");
    kv_str("fw", "bench-qemu");
    kv_u32("fw_ver", BENCH_FW_VER);
    kv_str("board", board_name(board));
    kv_u32("board_id", board);
    kv_str("cpu", board_cpu(board));
    kv_u32("curve_id", (uint32_t)BENCH_CURVE_ID);
    kv_str("curve", V->name);
    kv_u32("num_bytes", V->num_bytes);
    kv_u32("num_n_bytes", V->num_n_bytes);
    kv_u32("num_words", V->num_words);
    kv_u32("num_n_words", V->num_n_words);
    kv_u32("hash_size", V->hash_size);
    kv_u32("iterations", (uint32_t)BENCH_ITERATIONS);
    kv_str("timer", "systick_cpuclk_polled");
    kv_str("timer_units", "ticks");
    kv_u32("timer_hz", tick_hz_value());
    kv_str("timer_hz_source", "linker_constant");
    kv_u32("timer_period_ticks", SYST_PERIOD_TICKS);
    kv_u32("timer_reload_mask", SYST_RELOAD_MASK);
    kv_bool("timer_reload_is_default",
            (SYST_RELOAD_MASK == SYST_RELOAD_MAX) ? 1 : 0);
    kv_str("timer_period_note",
           "timer_period_ticks = reload + 1, the full 24-bit cycle; a timed "
           "window that wraps is invalid, never folded by masking");
    kv_u32("syst_calib", SYST_CALIB);
    kv_u32("syst_csr_snapshot", SYST_CSR);
    kv_u32("stack_limit", stack_limit_value());
    kv_u32("stack_top", stack_top_value());
    kv_u32("stack_paint_max_bytes", BENCH_STACK_PAINT_CAP);
    kv_u32("stack_gap_bytes", BENCH_STACK_GAP);
    kv_u32("stack_guard_bytes", BENCH_STACK_GUARD);
    kv_bool("stack_guard_painted", 1);
    kv_str("stack_measure", "paint_scan_highwater_below_baseline_sp");
    kv_str("stack_measure_unit_note",
           "bytes actually written below the harness baseline SP; not a static "
           "frame size and not an upper bound over all paths");
    kv_bool("fixture_abi_ok", abi_ok);
    kv_str("rng", "fixed_dense_fixture_native_le");
    kv_str("rng_note",
           "deterministic benchmark-only RNG; excludes entropy cost; not a "
           "security RNG");
    kv_str("semihost", "sys_write0_out_sys_exit_extended_status");
    line_end();
}

static void emit_fixture(void)
{
    line_begin("fixture");
    kv_bool("ok", 1);
    kv_str("fixture_id", BENCH_FIXTURE_ID);
    kv_str("curve", V->name);
    kv_str("source", "bench/qemu/vectors/bench_vectors.h");
    kv_str("generator", BENCH_FIXTURE_GENERATOR);
    line_end();
}

static void emit_op(const bench_op_t *op, const op_report_t *r)
{
    unsigned i;

    line_begin("op");
    kv_str("op", op->name);
    kv_bool("ok", r->ok);
    kv_bool("edge", op->edge);
    kv_bool("perf_eligible", op->perf_eligible);
    kv_u32("iterations", r->iterations);

    out_str(",\"ret\":[");
    for (i = 0; i < r->iterations; ++i) {
        if (i != 0u) {
            out_ch(',');
        }
        out_i32((int32_t)r->ret[i]);
    }
    out_ch(']');

    out_str(",\"samples\":[");
    for (i = 0; i < r->iterations; ++i) {
        if (i != 0u) {
            out_ch(',');
        }
        out_u32(r->samples[i]);
    }
    out_ch(']');

    out_str(",\"timer_wrapped\":[");
    for (i = 0; i < r->iterations; ++i) {
        if (i != 0u) {
            out_ch(',');
        }
        out_bool(r->wrap[i] != 0u);
    }
    out_ch(']');

    out_str(",\"stack_peak_by_iter\":[");
    for (i = 0; i < r->iterations; ++i) {
        if (i != 0u) {
            out_ch(',');
        }
        out_i32(r->stack[i]); /* -1 means "not validly measured" */
    }
    out_ch(']');

    out_str(",\"checks\":[");
    for (i = 0; i < r->iterations; ++i) {
        if (i != 0u) {
            out_ch(',');
        }
        out_bool(r->cmp[i] != 0u);
    }
    out_ch(']');

    kv_i32("stack_peak", r->stack_peak);
    kv_bool("stack_peak_valid", r->sample_invalid ? 0 : 1);
    kv_str("stack_peak_units", "bytes_below_baseline_sp");
    kv_u32("stack_peak_window_bytes", r->window_bytes);
    kv_u32("stack_peak_gap_bytes", BENCH_STACK_GAP);
    kv_u32("stack_paint_cap_bytes", BENCH_STACK_PAINT_CAP);
    kv_bool("stack_paint_exhausted", r->exhausted);
    kv_bool("stack_paint_verified", r->paint_verified);
    kv_bool("stack_range_ok", r->range_ok);
    kv_bool("stack_align_ok", r->align_ok);
    kv_bool("stack_guard_ok", r->guard_ok && stack_guard_ok() ? 1 : 0);
    kv_bool("tick_delta_zero", r->tick_zero);
    kv_bool("tick_wrap_detected", r->wrap_seen);
    kv_bool("timer_wrap_ok", r->wrap_seen ? 0 : 1);

    out_str(",\"errors\":[");
    for (i = 0; i < r->nerrors; ++i) {
        if (i != 0u) {
            out_ch(',');
        }
        out_ch('"');
        out_str(r->errors[i]);
        out_ch('"');
    }
    out_ch(']');
    line_end();
}

static void emit_verify_negative(const verify_negative_t *v)
{
    line_begin("op");
    kv_str("op", "verify_negative");
    kv_bool("ok", v->ok);
    kv_bool("edge", 1);
    kv_bool("perf_eligible", 0);
    kv_u32("iterations", 1u);
    kv_str("note",
           "fixture signature must verify (baseline_ret=1) and the tampered "
           "signature must be rejected (tampered_ret=0); not timed");
    kv_i32("baseline_ret", v->baseline_ret);
    kv_i32("tampered_ret", v->tampered_ret);
    kv_bool("tamper_changed_bytes", v->changed);
    out_str(",\"samples\":[]");
    out_str(",\"timer_wrapped\":[]");
    out_str(",\"stack_peak_by_iter\":[]");
    kv_i32("stack_peak", -1);
    kv_bool("stack_peak_valid", 0);
    kv_str("stack_peak_units", "bytes_below_baseline_sp");
    kv_bool("stack_paint_exhausted", 0);
    kv_bool("stack_paint_verified", 1);
    kv_bool("stack_range_ok", 1);
    kv_bool("stack_align_ok", 1);
    kv_bool("stack_guard_ok", stack_guard_ok());
    kv_bool("tick_delta_zero", 0);
    kv_bool("tick_wrap_detected", 0);
    kv_bool("timer_wrap_ok", 1);
    out_str(",\"errors\":[");
    if (!v->ok) {
        if (v->baseline_ret != 1) {
            out_str("\"baseline_signature_rejected\"");
        }
        if (v->changed == 0) {
            out_str(v->baseline_ret != 1 ? "," : "");
            out_str("\"tamper_did_not_change_bytes\"");
        }
        if (v->tampered_ret != 0) {
            out_str((v->baseline_ret != 1 || v->changed == 0) ? "," : "");
            out_str("\"tampered_signature_accepted\"");
        }
    }
    out_ch(']');
    line_end();
}

static void emit_fatal(const char *what)
{
    line_begin("fatal");
    kv_str("fault", what);
    kv_str("board", board_name(board_id_value()));
    kv_u32("curve_id", (uint32_t)BENCH_CURVE_ID);
    line_end();
    emit_raw_line("BENCH_DONE");
    semi_exit(4);
}

void HardFault_Handler(void)
{
    emit_fatal("hardfault");
}

/* ------------------------------------------------------------------ */
/* Entry point                                                         */
/* ------------------------------------------------------------------ */

void bench_main(void)
{
    uint32_t board = board_id_value();
    unsigned abi_ok;
    unsigned i;
    unsigned edge_idx = 0u;
    int status = 0;
    unsigned perf_fail = 0;
    int timer_broken = 0;
    int wrap_seen_any = 0;
    int tick_zero_any = 0;
    verify_negative_t neg;

    V = &bench_vectors[BENCH_CURVE_ID - 1];
    rng_schedule = (const uint8_t *)V->rng;

    timer_init();
    uECC_set_rng(&bench_rng);
    rng_reset();
    stack_guard_paint();

    abi_ok = ((uECC_curve_private_key_size(bench_curve()) == (int)V->num_n_bytes) &&
              (uECC_curve_public_key_size(bench_curve()) == (int)(2u * V->num_bytes)) &&
              (V->curve_id == (unsigned)BENCH_CURVE_ID) &&
              (V->num_bytes > 0u) &&
              (V->num_bytes <= (unsigned)BENCH_MAX_BYTES) &&
              (V->num_n_bytes > 0u) &&
              (V->num_n_bytes <= (unsigned)BENCH_MAX_NBYTES)) ? 1u : 0u;

    emit_meta(board, abi_ok);
    emit_fixture();

    for (i = 0; i < BENCH_NUM_OPS; ++i) {
        run_timed_op(&bench_ops[i], &reports[i]);
        emit_op(&bench_ops[i], &reports[i]);
        if (bench_ops[i].perf_eligible && !reports[i].ok) {
            perf_fail = 1;
        }
        if (bench_ops[i].edge) {
            edge_idx = i; /* reported for information only, never scored */
        }
    }

    run_verify_negative(&neg);
    emit_verify_negative(&neg);

    if (!abi_ok) {
        status = 2;
    }
    if (perf_fail) {
        status = 2;
    }
    if (!neg.ok) {
        status = 2;
    }
    if (stack_guard_violated) {
        status = 3;
    }
    if (out_truncated_seen) {
        status = 2;
    }
    for (i = 0; i < BENCH_NUM_OPS; ++i) {
        if (reports[i].exhausted) {
            status = 3;
        }
    }

    /* A timing failure is a benchmark-integrity failure, not just a property
       of one operation: any wrap or unresolvable window in any operation
       (scored or edge) makes the run FAIL, and its samples are not usable.
       The three done-level timing fields have distinct meanings:
         timer_wrap_ok     - wrap-specific: no iteration wrapped (matches the
                             per-op field of the same name)
         tick_zero_seen    - an iteration's delta was 0, i.e. unresolvable
         samples_usable    - no timing failure of any kind occurred
       Only samples_usable is the aggregate gate; a reader that wants the
       wrap-only verdict must use timer_wrap_ok. */
    for (i = 0; i < BENCH_NUM_OPS; ++i) {
        if (reports[i].wrap_seen) {
            wrap_seen_any = 1;
        }
        if (reports[i].tick_zero) {
            tick_zero_any = 1;
        }
    }
    if (wrap_seen_any || tick_zero_any) {
        timer_broken = 1;
        status = 2;
    }

    line_begin("done");
    kv_str("status", (status == 0) ? "PASS" : "FAIL");
    kv_i32("exit_status", status);
    kv_bool("all_perf_ops_ok", perf_fail ? 0 : 1);
    kv_bool("timer_wrap_ok", wrap_seen_any ? 0 : 1);
    kv_bool("tick_zero_seen", tick_zero_any ? 1 : 0);
    kv_bool("timer_reload_is_default",
            (SYST_RELOAD_MASK == SYST_RELOAD_MAX) ? 1 : 0);
    kv_bool("samples_usable", timer_broken ? 0 : 1);
    kv_bool("edge_d1_ok", reports[edge_idx].ok);
    kv_bool("abi_ok", abi_ok);
    kv_bool("verify_negative_ok", neg.ok);
    kv_bool("stack_guard_ok", stack_guard_violated ? 0 : 1);
    kv_bool("record_truncated_seen", out_truncated_seen);
    kv_str("verdict_note",
           "ticks are SysTick virtual-time ticks; not real hardware cycles");
    line_end();

    emit_raw_line("BENCH_DONE");
    semi_exit(status);
}
