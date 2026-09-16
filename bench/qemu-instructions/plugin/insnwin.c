/*
 * insnwin.c -- QEMU TCG plugin that counts the guest instructions executed
 * inside explicitly marked call windows.
 *
 * Part of the IC-01 instruction-window measurement tooling. It is built only
 * against QEMU's public plugin ABI header (include/qemu/qemu-plugin.h) of the
 * matching QEMU release; that header is treated as an external, non-vendored
 * build dependency (see scripts/bench_qemu_instructions.py).
 *
 * What it measures
 * ----------------
 * Every guest instruction gets its own per-vCPU inline "add 1" counter op. An
 * inline op is not a C callback: it is a few TCG instructions emitted directly
 * into the translated block, so counting every instruction stays cheap while
 * requiring no assumption about block execution, conditional execution or block
 * boundaries. Two guest addresses per window are passed on the command line: a
 * begin marker and an end marker. Both markers are branch instructions (the
 * begin marker is the indirect call itself, the end marker is the branch taken
 * when the callee returns), so each ends its translation block and the counter
 * value observed when a marker executes is exact:
 *
 *   T(begin) = instructions executed through the begin marker inclusive
 *   T(end)   = instructions executed through the end marker inclusive
 *   window   = T(end) - T(begin) - 1
 *
 * The "- 1" drops the end marker itself; the begin marker (the call
 * instruction) is also outside the window. The window therefore contains the
 * callee's own instructions, including its return, plus every instruction of
 * every nested call it makes: the benchmark op wrapper, the uECC public API,
 * internal helpers, libgcc helpers and the RNG callback. It is a dynamic
 * instruction count, NOT a cycle count and not a pipeline "retired" count;
 * QEMU TCG is not cycle-accurate.
 *
 * Marker matching normalises the low address bit, because a Thumb code address
 * is odd in a pointer or return address while the guest PC QEMU reports for the
 * instruction is the even address.
 *
 * Fail-hard checks (all reported in the output and in the stderr summary, and
 * the process is reported as not ok):
 *   - an end marker without a pending begin marker, or a nested begin marker;
 *   - non-positive window difference;
 *   - a marker that was never translated;
 *   - a pending window left open at exit.
 *
 * Arguments (QEMU "-plugin file=insnwin.so,cnt=N,b0=0x..,e0=0x..,..."):
 *   cnt=N     number of windows (marker pairs)
 *   b<i>=A    begin marker address of window i (0 <= i < N)
 *   e<i>=A    end marker address of window i
 *   out=PATH  write one JSON object per window to PATH (optional)
 *
 * Output is deliberately kept off stdout/stderr JSON streams: window records
 * go to the separate "out" file, and stderr only carries an "INSNWIN ..."
 * summary line, so it can never be confused with the firmware's semihosting
 * JSON records.
 */
#include <inttypes.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "qemu-plugin.h"

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

#define MAX_MARKERS 16
#define MAX_WINDOWS 8192
/* This tool is deliberately single-vCPU. QEMU's plugin callbacks are not fully
   serialised across vCPUs, so a shared window buffer would race; instead of
   appearing to support SMP, any configuration with more than one vCPU is
   rejected at install time and again at vCPU init. */
#define REQUIRED_VCPUS 1
#define MAX_ERRORS 32

typedef struct {
    uint64_t total;
} counters_t;

/* Single active window per vCPU: a begin marker while any window is already
   open is a nesting error, whatever its operation tag. */
typedef struct {
    int active_op;          /* -1 when no window is open */
    uint64_t begin_total;
} vcpu_state_t;

typedef struct {
    unsigned int seq;
    unsigned int vcpu;
    unsigned int op;
    uint64_t begin_total;
    uint64_t end_total;
    uint64_t delta;
} window_t;

static struct qemu_plugin_scoreboard *score;
static qemu_plugin_u64 total_entry;

static unsigned int marker_count;
static uint64_t marker_begin[MAX_MARKERS];
static uint64_t marker_end[MAX_MARKERS];
static unsigned int begin_seen[MAX_MARKERS];
static unsigned int end_seen[MAX_MARKERS];

static vcpu_state_t vstate[REQUIRED_VCPUS];
static window_t windows[MAX_WINDOWS];
static unsigned int nwindows;

static uint64_t grand_total;

static const char *out_path;

static char errors[MAX_ERRORS][192];
static unsigned int nerrors;

static void add_error(const char *fmt, ...)
{
    va_list ap;

    if (nerrors >= MAX_ERRORS) {
        return;
    }
    va_start(ap, fmt);
    vsnprintf(errors[nerrors], sizeof(errors[0]), fmt, ap);
    va_end(ap);
    nerrors++;
}

static uint64_t parse_u64(const char *s)
{
    return (uint64_t)strtoull(s, NULL, 0);
}

/* Which marker (if any) lives at this instruction address. The low bit is
 * normalised: Thumb pointers/return addresses are odd, the guest PC is even. */
static int marker_index(uint64_t va, unsigned int *kind)
{
    unsigned int i;
    uint64_t pc = va & ~(uint64_t)1;

    for (i = 0; i < marker_count; i++) {
        if (pc == (marker_begin[i] & ~(uint64_t)1)) {
            *kind = 0;
            return (int)i;
        }
        if (pc == (marker_end[i] & ~(uint64_t)1)) {
            *kind = 1;
            return (int)i;
        }
    }
    return -1;
}

static void window_cb(unsigned int vcpu, void *userdata)
{
    uintptr_t v = (uintptr_t)userdata;
    unsigned int kind = (unsigned int)(v & 1u);
    unsigned int op = (unsigned int)(v >> 1);
    uint64_t t;
    vcpu_state_t *st;

    if (vcpu >= REQUIRED_VCPUS || op >= marker_count) {
        add_error("callback with unsupported vcpu=%u op=%u", vcpu, op);
        return;
    }
    st = &vstate[vcpu];
    t = qemu_plugin_u64_get(total_entry, vcpu);

    if (kind == 0) {
        /* One window at a time on this vCPU, across all operation tags: a begin
           while any window is open means the markers no longer describe a
           well-formed serialised call tree, so the counts are unusable. */
        if (st->active_op >= 0) {
            add_error("nested begin marker for op %u while op %d is still open",
                      op, st->active_op);
            return;
        }
        st->active_op = (int)op;
        st->begin_total = t;
        return;
    }

    if (st->active_op < 0) {
        add_error("end marker for op %u without a pending begin marker", op);
        return;
    }
    if ((unsigned int)st->active_op != op) {
        add_error("end marker for op %u closes open op %d", op, st->active_op);
        return;
    }
    st->active_op = -1;
    /* window = t - begin_total - 1 must be at least 1: a delta of 1 would mean
       the window contains no executed instruction at all. */
    if (t < st->begin_total + 2u) {
        add_error("window for op %u too small: begin=%" PRIu64 " end=%" PRIu64
                  " (window would be %d)", op, st->begin_total, t,
                  (int)(t - st->begin_total) - 1);
        return;
    }
    if (nwindows >= MAX_WINDOWS) {
        add_error("more than %d windows", MAX_WINDOWS);
        return;
    }
    windows[nwindows].seq = nwindows;
    windows[nwindows].vcpu = vcpu;
    windows[nwindows].op = op;
    windows[nwindows].begin_total = st->begin_total;
    windows[nwindows].end_total = t;
    windows[nwindows].delta = t - st->begin_total;
    nwindows++;
}

static void vcpu_tb_trans(qemu_plugin_id_t id, struct qemu_plugin_tb *tb)
{
    size_t n = qemu_plugin_tb_n_insns(tb);
    size_t i;

    (void)id;

    /* Pass 1: one inline "add 1" per guest instruction. Registering these
       before any marker callback guarantees that the snapshot taken at a marker
       already includes the marker instruction itself. */
    for (i = 0; i < n; i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        qemu_plugin_register_vcpu_insn_exec_inline_per_vcpu(
            insn, QEMU_PLUGIN_INLINE_ADD_U64, total_entry, 1);
    }

    if (marker_count == 0) {
        return;
    }

    /* Pass 2: snapshot callbacks on the marker instructions. */
    for (i = 0; i < n; i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint64_t va = qemu_plugin_insn_vaddr(insn);
        unsigned int kind = 0;
        int idx = marker_index(va, &kind);
        uintptr_t encoded;

        if (idx < 0) {
            continue;
        }
        if (kind == 0) {
            begin_seen[idx]++;
        } else {
            end_seen[idx]++;
        }
        encoded = (uintptr_t)(((uintptr_t)idx << 1) | (uintptr_t)kind);
        qemu_plugin_register_vcpu_insn_exec_cb(insn, window_cb,
                                               QEMU_PLUGIN_CB_NO_REGS,
                                               (void *)encoded);
    }
}

static void emit_json(FILE *f, const window_t *w)
{
    fprintf(f,
            "{\"kind\":\"window\",\"seq\":%u,\"vcpu\":%u,\"op\":%u,"
            "\"begin_total\":%" PRIu64 ",\"end_total\":%" PRIu64 ","
            "\"delta\":%" PRIu64 ",\"window\":%" PRIu64 "}\n",
            w->seq, w->vcpu, w->op, w->begin_total, w->end_total, w->delta,
            w->delta - 1u);
}

static void vcpu_init_cb(qemu_plugin_id_t id, unsigned int vcpu_index)
{
    (void)id;

    if (vcpu_index >= REQUIRED_VCPUS) {
        fprintf(stderr, "INSNWIN fatal: %d vCPUs present; this tool only "
                "supports a single-vCPU guest\n", vcpu_index + 1);
        add_error("more than one vCPU present (saw index %u)", vcpu_index);
    }
}

static void plugin_exit(qemu_plugin_id_t id, void *p)
{
    unsigned int i;
    FILE *f = NULL;

    (void)id;
    (void)p;

    grand_total = qemu_plugin_u64_sum(
        qemu_plugin_scoreboard_u64_in_struct(score, counters_t, total));

    for (i = 0; i < REQUIRED_VCPUS; i++) {
        if (vstate[i].active_op >= 0) {
            add_error("window op %d on vcpu %u left open at exit",
                      vstate[i].active_op, i);
        }
    }
    for (i = 0; i < marker_count; i++) {
        if (begin_seen[i] == 0) {
            add_error("begin marker of op %u was never translated", i);
        }
        if (end_seen[i] == 0) {
            add_error("end marker of op %u was never translated", i);
        }
    }

    if (out_path != NULL) {
        f = fopen(out_path, "w");
        if (f == NULL) {
            add_error("cannot open out file '%s'", out_path);
        }
    }

    if (f != NULL) {
        fprintf(f,
                "{\"kind\":\"plugin_meta\",\"plugin\":\"insnwin\","
                "\"api_version\":%d,\"markers\":%u,\"windows\":%u,"
                "\"guest_instructions_total\":%" PRIu64 "}\n",
                QEMU_PLUGIN_VERSION, marker_count, nwindows, grand_total);
        for (i = 0; i < nwindows; i++) {
            emit_json(f, &windows[i]);
        }
        for (i = 0; i < nerrors; i++) {
            fprintf(f, "{\"kind\":\"plugin_error\",\"error\":\"%s\"}\n",
                    errors[i]);
        }
        fclose(f);
    }

    fprintf(stderr, "INSNWIN ok=%d windows=%u markers=%u total=%" PRIu64
            " errors=%u\n", nerrors == 0 ? 1 : 0, nwindows, marker_count,
            grand_total, nerrors);
    for (i = 0; i < nerrors; i++) {
        fprintf(stderr, "INSNWIN error: %s\n", errors[i]);
    }
    fflush(stderr);

    qemu_plugin_scoreboard_free(score);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id,
                                           const qemu_info_t *info,
                                           int argc, char **argv)
{
    int i;
    int have_count = 0;

    (void)info;

    for (i = 0; i < argc; i++) {
        const char *a = argv[i];

        if (strncmp(a, "cnt=", 4) == 0) {
            long v = strtol(a + 4, NULL, 0);
            if (v < 0 || v > MAX_MARKERS) {
                fprintf(stderr, "INSNWIN fatal: cnt out of range: %s\n", a);
                return -1;
            }
            marker_count = (unsigned int)v;
            have_count = 1;
        } else if (strncmp(a, "out=", 4) == 0) {
            out_path = a + 4;
        } else if (a[0] == 'b' && a[1] >= '0' && a[1] <= '9') {
            unsigned long idx = strtoul(a + 1, NULL, 10);
            if (idx >= MAX_MARKERS || a[2] != '=') {
                fprintf(stderr, "INSNWIN fatal: bad begin arg '%s'\n", a);
                return -1;
            }
            marker_begin[idx] = parse_u64(a + 3);
        } else if (a[0] == 'e' && a[1] >= '0' && a[1] <= '9') {
            unsigned long idx = strtoul(a + 1, NULL, 10);
            if (idx >= MAX_MARKERS || a[2] != '=') {
                fprintf(stderr, "INSNWIN fatal: bad end arg '%s'\n", a);
                return -1;
            }
            marker_end[idx] = parse_u64(a + 3);
        } else {
            fprintf(stderr, "INSNWIN fatal: unknown arg '%s'\n", a);
            return -1;
        }
    }

    if (!have_count || marker_count == 0) {
        fprintf(stderr, "INSNWIN fatal: missing cnt=\n");
        return -1;
    }
    for (i = 0; i < (int)marker_count; i++) {
        if (marker_begin[i] == 0 || marker_end[i] == 0) {
            fprintf(stderr, "INSNWIN fatal: window %d has no begin/end address\n",
                    i);
            return -1;
        }
        if ((marker_begin[i] & ~(uint64_t)1) == (marker_end[i] & ~(uint64_t)1)) {
            fprintf(stderr, "INSNWIN fatal: window %d has begin and end at the "
                    "same address 0x%" PRIx64 "\n", i, marker_begin[i]);
            return -1;
        }
    }
    /* Marker addresses must be unique after normalisation, otherwise a single
       guest instruction would denote two different boundaries and the window
       would be ambiguous. */
    {
        int j;
        for (i = 0; i < (int)marker_count; i++) {
            for (j = 0; j < i; j++) {
                if ((marker_begin[i] & ~(uint64_t)1) == (marker_begin[j] & ~(uint64_t)1) ||
                    (marker_end[i] & ~(uint64_t)1) == (marker_end[j] & ~(uint64_t)1) ||
                    (marker_begin[i] & ~(uint64_t)1) == (marker_end[j] & ~(uint64_t)1) ||
                    (marker_end[i] & ~(uint64_t)1) == (marker_begin[j] & ~(uint64_t)1)) {
                    fprintf(stderr, "INSNWIN fatal: marker address collision "
                            "between windows %d and %d\n", i, j);
                    return -1;
                }
            }
        }
    }

    /* Single-vCPU only: see REQUIRED_VCPUS. */
    if (qemu_plugin_num_vcpus() > REQUIRED_VCPUS) {
        fprintf(stderr, "INSNWIN fatal: %d vCPUs; this tool supports "
                "single-vCPU guests only\n", qemu_plugin_num_vcpus());
        return -1;
    }

    for (i = 0; i < REQUIRED_VCPUS; i++) {
        vstate[i].active_op = -1;
    }

    score = qemu_plugin_scoreboard_new(sizeof(counters_t));
    if (score == NULL) {
        fprintf(stderr, "INSNWIN fatal: scoreboard alloc failed\n");
        return -1;
    }
    total_entry = qemu_plugin_scoreboard_u64_in_struct(score, counters_t,
                                                       total);

    qemu_plugin_register_vcpu_init_cb(id, vcpu_init_cb);
    qemu_plugin_register_vcpu_tb_trans_cb(id, vcpu_tb_trans);
    qemu_plugin_register_atexit_cb(id, plugin_exit, NULL);
    return 0;
}
