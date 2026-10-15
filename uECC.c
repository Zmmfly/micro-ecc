/* Copyright 2014, Kenneth MacKay. Licensed under the BSD 2-clause license. */

#include "uECC.h"
#include "uECC_vli.h"

#ifndef uECC_RNG_MAX_TRIES
    #define uECC_RNG_MAX_TRIES 64
#endif

#if uECC_ENABLE_VLI_API
    #define uECC_VLI_API
#else
    #define uECC_VLI_API static
#endif

#if (uECC_PLATFORM == uECC_avr) || \
    (uECC_PLATFORM == uECC_arm) || \
    (uECC_PLATFORM == uECC_arm_thumb) || \
    (uECC_PLATFORM == uECC_arm_thumb2)
    #define CONCATX(a, ...) a ## __VA_ARGS__
    #define CONCAT(a, ...) CONCATX(a, __VA_ARGS__)

    #define STRX(a) #a
    #define STR(a) STRX(a)

    #define EVAL(...)  EVAL1(EVAL1(EVAL1(EVAL1(__VA_ARGS__))))
    #define EVAL1(...) EVAL2(EVAL2(EVAL2(EVAL2(__VA_ARGS__))))
    #define EVAL2(...) EVAL3(EVAL3(EVAL3(EVAL3(__VA_ARGS__))))
    #define EVAL3(...) EVAL4(EVAL4(EVAL4(EVAL4(__VA_ARGS__))))
    #define EVAL4(...) __VA_ARGS__

    #define DEC_1  0
    #define DEC_2  1
    #define DEC_3  2
    #define DEC_4  3
    #define DEC_5  4
    #define DEC_6  5
    #define DEC_7  6
    #define DEC_8  7
    #define DEC_9  8
    #define DEC_10 9
    #define DEC_11 10
    #define DEC_12 11
    #define DEC_13 12
    #define DEC_14 13
    #define DEC_15 14
    #define DEC_16 15
    #define DEC_17 16
    #define DEC_18 17
    #define DEC_19 18
    #define DEC_20 19
    #define DEC_21 20
    #define DEC_22 21
    #define DEC_23 22
    #define DEC_24 23
    #define DEC_25 24
    #define DEC_26 25
    #define DEC_27 26
    #define DEC_28 27
    #define DEC_29 28
    #define DEC_30 29
    #define DEC_31 30
    #define DEC_32 31

    #define DEC(N) CONCAT(DEC_, N)

    #define SECOND_ARG(_, val, ...) val
    #define SOME_CHECK_0 ~, 0
    #define GET_SECOND_ARG(...) SECOND_ARG(__VA_ARGS__, SOME,)
    #define SOME_OR_0(N) GET_SECOND_ARG(CONCAT(SOME_CHECK_, N))

    #define EMPTY(...)
    #define DEFER(...) __VA_ARGS__ EMPTY()

    #define REPEAT_NAME_0() REPEAT_0
    #define REPEAT_NAME_SOME() REPEAT_SOME
    #define REPEAT_0(...)
    #define REPEAT_SOME(N, stuff) DEFER(CONCAT(REPEAT_NAME_, SOME_OR_0(DEC(N))))()(DEC(N), stuff) stuff
    #define REPEAT(N, stuff) EVAL(REPEAT_SOME(N, stuff))

    #define REPEATM_NAME_0() REPEATM_0
    #define REPEATM_NAME_SOME() REPEATM_SOME
    #define REPEATM_0(...)
    #define REPEATM_SOME(N, macro) macro(N) \
        DEFER(CONCAT(REPEATM_NAME_, SOME_OR_0(DEC(N))))()(DEC(N), macro)
    #define REPEATM(N, macro) EVAL(REPEATM_SOME(N, macro))
#endif

#include "platform-specific.inc"

#if (uECC_WORD_SIZE == 1)
    #if uECC_SUPPORTS_secp160r1
        #define uECC_MAX_WORDS 21 /* Due to the size of curve_n. */
    #endif
    #if uECC_SUPPORTS_secp192r1
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 24
    #endif
    #if uECC_SUPPORTS_secp224r1
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 28
    #endif
    #if (uECC_SUPPORTS_secp256r1 || uECC_SUPPORTS_secp256k1)
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 32
    #endif
#elif (uECC_WORD_SIZE == 4)
    #if uECC_SUPPORTS_secp160r1
        #define uECC_MAX_WORDS 6 /* Due to the size of curve_n. */
    #endif
    #if uECC_SUPPORTS_secp192r1
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 6
    #endif
    #if uECC_SUPPORTS_secp224r1
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 7
    #endif
    #if (uECC_SUPPORTS_secp256r1 || uECC_SUPPORTS_secp256k1)
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 8
    #endif
#elif (uECC_WORD_SIZE == 8)
    #if uECC_SUPPORTS_secp160r1
        #define uECC_MAX_WORDS 3
    #endif
    #if uECC_SUPPORTS_secp192r1
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 3
    #endif
    #if uECC_SUPPORTS_secp224r1
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 4
    #endif
    #if (uECC_SUPPORTS_secp256r1 || uECC_SUPPORTS_secp256k1)
        #undef uECC_MAX_WORDS
        #define uECC_MAX_WORDS 4
    #endif
#endif /* uECC_WORD_SIZE */

#define BITS_TO_WORDS(num_bits) ((num_bits + ((uECC_WORD_SIZE * 8) - 1)) / (uECC_WORD_SIZE * 8))
#define BITS_TO_BYTES(num_bits) ((num_bits + 7) / 8)

struct uECC_Curve_t {
    wordcount_t num_words;
    wordcount_t num_bytes;
    bitcount_t num_n_bits;
    uECC_word_t p[uECC_MAX_WORDS];
    uECC_word_t n[uECC_MAX_WORDS];
    uECC_word_t G[uECC_MAX_WORDS * 2];
    uECC_word_t b[uECC_MAX_WORDS];
    void (*double_jacobian)(uECC_word_t * X1,
                            uECC_word_t * Y1,
                            uECC_word_t * Z1,
                            uECC_Curve curve);
#if uECC_SUPPORT_COMPRESSED_POINT
    void (*mod_sqrt)(uECC_word_t *a, uECC_Curve curve);
#endif
    void (*x_side)(uECC_word_t *result, const uECC_word_t *x, uECC_Curve curve);
#if (uECC_OPTIMIZATION_LEVEL > 0)
    void (*mmod_fast)(uECC_word_t *result, uECC_word_t *product);
#endif
};

static cmpresult_t uECC_vli_cmp_unsafe(const uECC_word_t *left,
                                       const uECC_word_t *right,
                                       wordcount_t num_words);

#if (uECC_PLATFORM == uECC_arm || uECC_PLATFORM == uECC_arm_thumb || \
        uECC_PLATFORM == uECC_arm_thumb2)
    #include "asm_arm.inc"
#endif

#if (uECC_PLATFORM == uECC_avr)
    #include "asm_avr.inc"
#endif

#if default_RNG_defined
static uECC_RNG_Function g_rng_function = &default_RNG;
#else
static uECC_RNG_Function g_rng_function = 0;
#endif

void uECC_set_rng(uECC_RNG_Function rng_function) {
    g_rng_function = rng_function;
}

uECC_RNG_Function uECC_get_rng(void) {
    return g_rng_function;
}

int uECC_curve_private_key_size(uECC_Curve curve) {
    return BITS_TO_BYTES(curve->num_n_bits);
}

int uECC_curve_public_key_size(uECC_Curve curve) {
    return 2 * curve->num_bytes;
}

#if !asm_clear
uECC_VLI_API void uECC_vli_clear(uECC_word_t *vli, wordcount_t num_words) {
    wordcount_t i;
    for (i = 0; i < num_words; ++i) {
        vli[i] = 0;
    }
}
#endif /* !asm_clear */

/* Opaque compiler boundary: an empty inline-asm statement that forces `value`
   through a register, so the optimizer does not recognise the Boolean origin of
   a mask (the zero / all-ones pattern) when it inlines a selection. It emits no
   target instruction, but it may force register moves, so it is not a blanket
   zero-cost construct. Fallback for compilers without inline asm: a volatile
   copy, which also isolates the value at compile time. Neither form is a
   portable or end-to-end constant-time guarantee. */
static uECC_word_t vli_value_barrier(uECC_word_t value) {
#if defined(__GNUC__) || defined(__clang__)
    __asm__("" : "+r"(value));
    return value;
#else
    volatile uECC_word_t opaque = value;
    return opaque;
#endif
}

/* Branchless 0/1 equality flag: 1 when left == right, else 0. For unequal
   operands `diff | (0 - diff)` has the top bit set, so the shift yields 1 and
   the XOR flips it to 0; equal operands give 0 and the XOR returns 1. The value
   barrier is the opaque boundary that keeps the optimizer from folding this back
   into a comparison-driven branch in the configurations that were audited. */
static uECC_word_t vli_equal_flag(uECC_word_t left, uECC_word_t right) {
    uECC_word_t diff = left ^ right;
    uECC_word_t nonzero =
        vli_value_barrier(diff | (uECC_word_t)((uECC_word_t)0 - diff));
    return (uECC_word_t)((nonzero >> (uECC_WORD_BITS - 1)) ^ 1);
}

/* Constant-time comparison to zero - secure way to compare long integers */
/* Returns 1 if vli == 0, 0 otherwise. */
uECC_VLI_API uECC_word_t uECC_vli_isZero(const uECC_word_t *vli, wordcount_t num_words) {
    uECC_word_t bits = 0;
    wordcount_t i;
    for (i = 0; i < num_words; ++i) {
        bits |= vli[i];
    }
    return vli_equal_flag(bits, (uECC_word_t)0);
}

/* Returns nonzero if bit 'bit' of vli is set. */
uECC_VLI_API uECC_word_t uECC_vli_testBit(const uECC_word_t *vli, bitcount_t bit) {
    return (vli[bit >> uECC_WORD_BITS_SHIFT] & ((uECC_word_t)1 << (bit & uECC_WORD_BITS_MASK)));
}

/* Counts the number of words in vli. */
static wordcount_t vli_numDigits(const uECC_word_t *vli, const wordcount_t max_words) {
    wordcount_t i;
    /* Search from the end until we find a non-zero digit.
       We do it in reverse because we expect that most digits will be nonzero. */
    for (i = max_words - 1; i >= 0 && vli[i] == 0; --i) {
    }

    return (i + 1);
}

/* Counts the number of bits required to represent vli. */
uECC_VLI_API bitcount_t uECC_vli_numBits(const uECC_word_t *vli, const wordcount_t max_words) {
    uECC_word_t i;
    uECC_word_t digit;

    wordcount_t num_digits = vli_numDigits(vli, max_words);
    if (num_digits == 0) {
        return 0;
    }

    digit = vli[num_digits - 1];
    for (i = 0; digit; ++i) {
        digit >>= 1;
    }

    return (((bitcount_t)(num_digits - 1) << uECC_WORD_BITS_SHIFT) + i);
}

/* Sets dest = src. */
/* Outlining hint for helpers that the optimizer would otherwise clone into
   every caller. The word-copy/compare leaves just below are short loops over
   num_words: at -O2/-O3 each call site receives its own copy of the loop
   (uECC_vli_set alone is expanded at ~25 places) although the calls themselves
   are rare, and those copies dominated the verification ladder's frame. One
   out-of-line copy measured smaller in every cortex-m0/m4 x -O2/-O3/-Os
   configuration tried, and unchanged at -Os, where GCC already keeps them out
   of line. The scratch-heavy point helpers further down use the same hint for
   the same reason. This is an optimization hint only; a compiler without the
   attribute keeps the same math and the same results. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        #define uECC_NOINLINE __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        #define uECC_NOINLINE __attribute__((noinline))
    #else
        #define uECC_NOINLINE
    #endif
#elif defined(__GNUC__)
    #define uECC_NOINLINE __attribute__((noinline))
#elif defined(_MSC_VER)
    #define uECC_NOINLINE __declspec(noinline)
#else
    #define uECC_NOINLINE
#endif

#if !asm_set
uECC_NOINLINE
uECC_VLI_API void uECC_vli_set(uECC_word_t *dest, const uECC_word_t *src, wordcount_t num_words) {
    wordcount_t i;
    for (i = 0; i < num_words; ++i) {
        dest[i] = src[i];
    }
}
#endif /* !asm_set */

/* Returns sign of left - right. */
static cmpresult_t uECC_vli_cmp_unsafe(const uECC_word_t *left,
                                       const uECC_word_t *right,
                                       wordcount_t num_words) {
    wordcount_t i;
    for (i = num_words - 1; i >= 0; --i) {
        if (left[i] > right[i]) {
            return 1;
        } else if (left[i] < right[i]) {
            return -1;
        }
    }
    return 0;
}

/* Constant-time comparison function - secure way to compare long integers */
/* Returns one if left == right, zero otherwise. */
uECC_VLI_API uECC_word_t uECC_vli_equal(const uECC_word_t *left,
                                        const uECC_word_t *right,
                                        wordcount_t num_words) {
    uECC_word_t diff = 0;
    wordcount_t i;
    for (i = num_words - 1; i >= 0; --i) {
        diff |= (left[i] ^ right[i]);
    }
    return (diff == 0);
}

uECC_VLI_API uECC_word_t uECC_vli_sub(uECC_word_t *result,
                                      const uECC_word_t *left,
                                      const uECC_word_t *right,
                                      wordcount_t num_words);

/* Returns sign of left - right, in constant time. */
uECC_VLI_API cmpresult_t uECC_vli_cmp(const uECC_word_t *left,
                                      const uECC_word_t *right,
                                      wordcount_t num_words) {
    uECC_word_t tmp[uECC_MAX_WORDS];
    uECC_word_t neg = !!uECC_vli_sub(tmp, left, right, num_words);
    uECC_word_t equal = uECC_vli_isZero(tmp, num_words);
    return (!equal - 2 * neg);
}

/* Computes vli = vli >> 1. */
#if !asm_rshift1
uECC_VLI_API void uECC_vli_rshift1(uECC_word_t *vli, wordcount_t num_words) {
    uECC_word_t *end = vli;
    uECC_word_t carry = 0;

    vli += num_words;
    while (vli > end) {
        uECC_word_t temp;
        --vli; /* Never form a pointer before the first word at loop exit. */
        temp = *vli;
        *vli = (temp >> 1) | carry;
        carry = temp << (uECC_WORD_BITS - 1);
    }
}
#endif /* !asm_rshift1 */

/* Computes result = left + right, returning carry. Can modify in place. */
#if !asm_add
uECC_VLI_API uECC_word_t uECC_vli_add(uECC_word_t *result,
                                      const uECC_word_t *left,
                                      const uECC_word_t *right,
                                      wordcount_t num_words) {
    uECC_word_t carry = 0;
    wordcount_t i;
    for (i = 0; i < num_words; ++i) {
        uECC_word_t sum = left[i] + right[i] + carry;
        if (sum != left[i]) {
            carry = (sum < left[i]);
        }
        result[i] = sum;
    }
    return carry;
}
#endif /* !asm_add */

/* Computes result = left - right, returning borrow. Can modify in place. */
#if !asm_sub
uECC_VLI_API uECC_word_t uECC_vli_sub(uECC_word_t *result,
                                      const uECC_word_t *left,
                                      const uECC_word_t *right,
                                      wordcount_t num_words) {
    uECC_word_t borrow = 0;
    wordcount_t i;
    for (i = 0; i < num_words; ++i) {
        uECC_word_t diff = left[i] - right[i] - borrow;
        if (diff != left[i]) {
            borrow = (diff > left[i]);
        }
        result[i] = diff;
    }
    return borrow;
}
#endif /* !asm_sub */

#if !asm_mult || (uECC_SQUARE_FUNC && !asm_square) || \
    (uECC_SUPPORTS_secp256k1 && (uECC_OPTIMIZATION_LEVEL > 0) && \
        ((uECC_WORD_SIZE == 1) || (uECC_WORD_SIZE == 8)))
static void muladd(uECC_word_t a,
                   uECC_word_t b,
                   uECC_word_t *r0,
                   uECC_word_t *r1,
                   uECC_word_t *r2) {
#if uECC_WORD_SIZE == 8 && !SUPPORTS_INT128
    uint64_t a0 = a & 0xffffffffull;
    uint64_t a1 = a >> 32;
    uint64_t b0 = b & 0xffffffffull;
    uint64_t b1 = b >> 32;

    uint64_t i0 = a0 * b0;
    uint64_t i1 = a0 * b1;
    uint64_t i2 = a1 * b0;
    uint64_t i3 = a1 * b1;

    uint64_t p0, p1;

    i2 += (i0 >> 32);
    i2 += i1;
    if (i2 < i1) { /* overflow */
        i3 += 0x100000000ull;
    }

    p0 = (i0 & 0xffffffffull) | (i2 << 32);
    p1 = i3 + (i2 >> 32);

    *r0 += p0;
    *r1 += (p1 + (*r0 < p0));
    *r2 += ((*r1 < p1) || (*r1 == p1 && *r0 < p0));
#else
    uECC_dword_t p = (uECC_dword_t)a * b;
    uECC_dword_t r01 = ((uECC_dword_t)(*r1) << uECC_WORD_BITS) | *r0;
    r01 += p;
    *r2 += (r01 < p);
    *r1 = r01 >> uECC_WORD_BITS;
    *r0 = (uECC_word_t)r01;
#endif
}
#endif /* muladd needed */

#if !asm_mult
uECC_VLI_API void uECC_vli_mult(uECC_word_t *result,
                                const uECC_word_t *left,
                                const uECC_word_t *right,
                                wordcount_t num_words) {
    uECC_word_t r0 = 0;
    uECC_word_t r1 = 0;
    uECC_word_t r2 = 0;
    wordcount_t i, k;

    /* Compute each digit of result in sequence, maintaining the carries. */
    for (k = 0; k < num_words; ++k) {
        for (i = 0; i <= k; ++i) {
            muladd(left[i], right[k - i], &r0, &r1, &r2);
        }
        result[k] = r0;
        r0 = r1;
        r1 = r2;
        r2 = 0;
    }
    for (k = num_words; k < num_words * 2 - 1; ++k) {
        for (i = (k + 1) - num_words; i < num_words; ++i) {
            muladd(left[i], right[k - i], &r0, &r1, &r2);
        }
        result[k] = r0;
        r0 = r1;
        r1 = r2;
        r2 = 0;
    }
    result[num_words * 2 - 1] = r0;
}
#endif /* !asm_mult */

#if uECC_SQUARE_FUNC

#if !asm_square
static void mul2add(uECC_word_t a,
                    uECC_word_t b,
                    uECC_word_t *r0,
                    uECC_word_t *r1,
                    uECC_word_t *r2) {
#if uECC_WORD_SIZE == 8 && !SUPPORTS_INT128
    uint64_t a0 = a & 0xffffffffull;
    uint64_t a1 = a >> 32;
    uint64_t b0 = b & 0xffffffffull;
    uint64_t b1 = b >> 32;

    uint64_t i0 = a0 * b0;
    uint64_t i1 = a0 * b1;
    uint64_t i2 = a1 * b0;
    uint64_t i3 = a1 * b1;

    uint64_t p0, p1;

    i2 += (i0 >> 32);
    i2 += i1;
    if (i2 < i1)
    { /* overflow */
        i3 += 0x100000000ull;
    }

    p0 = (i0 & 0xffffffffull) | (i2 << 32);
    p1 = i3 + (i2 >> 32);

    *r2 += (p1 >> 63);
    p1 = (p1 << 1) | (p0 >> 63);
    p0 <<= 1;

    *r0 += p0;
    *r1 += (p1 + (*r0 < p0));
    *r2 += ((*r1 < p1) || (*r1 == p1 && *r0 < p0));
#else
    uECC_dword_t p = (uECC_dword_t)a * b;
    uECC_dword_t r01 = ((uECC_dword_t)(*r1) << uECC_WORD_BITS) | *r0;
    *r2 += (p >> (uECC_WORD_BITS * 2 - 1));
    p *= 2;
    r01 += p;
    *r2 += (r01 < p);
    *r1 = r01 >> uECC_WORD_BITS;
    *r0 = (uECC_word_t)r01;
#endif
}

uECC_VLI_API void uECC_vli_square(uECC_word_t *result,
                                  const uECC_word_t *left,
                                  wordcount_t num_words) {
    uECC_word_t r0 = 0;
    uECC_word_t r1 = 0;
    uECC_word_t r2 = 0;

    wordcount_t i, k;

    for (k = 0; k < num_words * 2 - 1; ++k) {
        uECC_word_t min = (k < num_words ? 0 : (k + 1) - num_words);
        for (i = min; i <= k && i <= k - i; ++i) {
            if (i < k-i) {
                mul2add(left[i], left[k - i], &r0, &r1, &r2);
            } else {
                muladd(left[i], left[k - i], &r0, &r1, &r2);
            }
        }
        result[k] = r0;
        r0 = r1;
        r1 = r2;
        r2 = 0;
    }

    result[num_words * 2 - 1] = r0;
}
#endif /* !asm_square */

#else /* uECC_SQUARE_FUNC */

#if uECC_ENABLE_VLI_API
uECC_VLI_API void uECC_vli_square(uECC_word_t *result,
                                  const uECC_word_t *left,
                                  wordcount_t num_words) {
    uECC_vli_mult(result, left, left, num_words);
}
#endif /* uECC_ENABLE_VLI_API */

#endif /* uECC_SQUARE_FUNC */

/* Computes result = (left + right) % mod.
   Assumes that left < mod and right < mod, and that result does not overlap mod. */
uECC_VLI_API void uECC_vli_modAdd(uECC_word_t *result,
                                  const uECC_word_t *left,
                                  const uECC_word_t *right,
                                  const uECC_word_t *mod,
                                  wordcount_t num_words) {
    uECC_word_t carry = uECC_vli_add(result, left, right, num_words);
    if (carry || uECC_vli_cmp_unsafe(mod, result, num_words) != 1) {
        /* result > mod (result = mod + remainder), so subtract mod to get remainder. */
        uECC_vli_sub(result, result, mod, num_words);
    }
}

/* Computes result = (left - right) % mod.
   Assumes that left < mod and right < mod, and that result does not overlap mod. */
uECC_VLI_API void uECC_vli_modSub(uECC_word_t *result,
                                  const uECC_word_t *left,
                                  const uECC_word_t *right,
                                  const uECC_word_t *mod,
                                  wordcount_t num_words) {
    uECC_word_t l_borrow = uECC_vli_sub(result, left, right, num_words);
    if (l_borrow) {
        /* In this case, result == -diff == (max int) - diff. Since -x % d == d - x,
           we can get the correct result from result + mod (with overflow). */
        uECC_vli_add(result, result, mod, num_words);
    }
}

/* Computes result = product % mod, where product is 2N words long. */
/* Currently only designed to work for curve_p or curve_n. */
uECC_VLI_API void uECC_vli_mmod(uECC_word_t *result,
                                uECC_word_t *product,
                                const uECC_word_t *mod,
                                wordcount_t num_words) {
    uECC_word_t mod_multiple[2 * uECC_MAX_WORDS];
    uECC_word_t tmp[2 * uECC_MAX_WORDS];
    uECC_word_t *v[2] = {tmp, product};
    uECC_word_t index;

    /* Shift mod so its highest set bit is at the maximum position. */
    bitcount_t shift = (num_words * 2 * uECC_WORD_BITS) - uECC_vli_numBits(mod, num_words);
    wordcount_t word_shift = shift / uECC_WORD_BITS;
    wordcount_t bit_shift = shift % uECC_WORD_BITS;
    uECC_word_t carry = 0;
    uECC_vli_clear(mod_multiple, word_shift);
    if (bit_shift > 0) {
        for(index = 0; index < (uECC_word_t)num_words; ++index) {
            mod_multiple[word_shift + index] = (mod[index] << bit_shift) | carry;
            carry = mod[index] >> (uECC_WORD_BITS - bit_shift);
        }
    } else {
        uECC_vli_set(mod_multiple + word_shift, mod, num_words);
    }

    for (index = 1; shift >= 0; --shift) {
        uECC_word_t borrow = 0;
        wordcount_t i;
        for (i = 0; i < num_words * 2; ++i) {
            uECC_word_t diff = v[index][i] - mod_multiple[i] - borrow;
            if (diff != v[index][i]) {
                borrow = (diff > v[index][i]);
            }
            v[1 - index][i] = diff;
        }
        index = !(index ^ borrow); /* Swap the index if there was no borrow */
#if !asm_rshift1
        /* The generic loop can shift the complete 2N-word array, carrying
           across its midpoint without a second call or explicit splice. */
        uECC_vli_rshift1(mod_multiple, 2 * num_words);
#else
        /* Fixed-unroll assembly (notably AVR) supports only one VLI's width.
           Keep both calls within that limit and splice the middle carry. */
        uECC_vli_rshift1(mod_multiple, num_words);
        mod_multiple[num_words - 1] |= mod_multiple[num_words] << (uECC_WORD_BITS - 1);
        uECC_vli_rshift1(mod_multiple + num_words, num_words);
#endif
    }
    uECC_vli_set(result, v[index], num_words);
}

/* Computes result = (left * right) % mod. */
uECC_VLI_API void uECC_vli_modMult(uECC_word_t *result,
                                   const uECC_word_t *left,
                                   const uECC_word_t *right,
                                   const uECC_word_t *mod,
                                   wordcount_t num_words) {
    uECC_word_t product[2 * uECC_MAX_WORDS];
    uECC_vli_mult(product, left, right, num_words);
    uECC_vli_mmod(result, product, mod, num_words);
}

/* Keep the field multiplication body, including its 2 * num_words product
   array, out of line: in measured GCC -O3 builds it is otherwise cloned into
   many point-operation callers, which duplicates both text and caller stack.
   Optimization hint only; unsupported compilers keep the same math. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
uECC_VLI_API void uECC_vli_modMult_fast(uECC_word_t *result,
                                        const uECC_word_t *left,
                                        const uECC_word_t *right,
                                        uECC_Curve curve) {
    uECC_word_t product[2 * uECC_MAX_WORDS];
    uECC_vli_mult(product, left, right, curve->num_words);
#if (uECC_OPTIMIZATION_LEVEL > 0)
    curve->mmod_fast(result, product);
#else
    uECC_vli_mmod(result, product, curve->p, curve->num_words);
#endif
}

#if uECC_SQUARE_FUNC

#if uECC_ENABLE_VLI_API
/* Computes result = left^2 % mod. */
uECC_VLI_API void uECC_vli_modSquare(uECC_word_t *result,
                                     const uECC_word_t *left,
                                     const uECC_word_t *mod,
                                     wordcount_t num_words) {
    uECC_word_t product[2 * uECC_MAX_WORDS];
    uECC_vli_square(product, left, num_words);
    uECC_vli_mmod(result, product, mod, num_words);
}
#endif /* uECC_ENABLE_VLI_API */

/* Same field-product outlining for the dedicated squaring body, which also
   owns a 2 * num_words product array. Only the uECC_SQUARE_FUNC=1 body is
   annotated; the uECC_SQUARE_FUNC=0 thin wrapper stays inlinable. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
uECC_VLI_API void uECC_vli_modSquare_fast(uECC_word_t *result,
                                          const uECC_word_t *left,
                                          uECC_Curve curve) {
    uECC_word_t product[2 * uECC_MAX_WORDS];
    uECC_vli_square(product, left, curve->num_words);
#if (uECC_OPTIMIZATION_LEVEL > 0)
    curve->mmod_fast(result, product);
#else
    uECC_vli_mmod(result, product, curve->p, curve->num_words);
#endif
}

#else /* uECC_SQUARE_FUNC */

#if uECC_ENABLE_VLI_API
uECC_VLI_API void uECC_vli_modSquare(uECC_word_t *result,
                                     const uECC_word_t *left,
                                     const uECC_word_t *mod,
                                     wordcount_t num_words) {
    uECC_vli_modMult(result, left, left, mod, num_words);
}
#endif /* uECC_ENABLE_VLI_API */

uECC_VLI_API void uECC_vli_modSquare_fast(uECC_word_t *result,
                                          const uECC_word_t *left,
                                          uECC_Curve curve) {
    uECC_vli_modMult_fast(result, left, left, curve);
}

#endif /* uECC_SQUARE_FUNC */

#define EVEN(vli) (!(vli[0] & 1))
static void vli_modInv_update(uECC_word_t *uv,
                              const uECC_word_t *mod,
                              wordcount_t num_words) {
    uECC_word_t carry = 0;
    if (!EVEN(uv)) {
        carry = uECC_vli_add(uv, uv, mod, num_words);
    }
    uECC_vli_rshift1(uv, num_words);
    if (carry) {
        uv[num_words - 1] |= HIGH_BIT_SET;
    }
}

/* Computes result = (1 / input) % mod. All VLIs are the same size.
   See "From Euclid's GCD to Montgomery Multiplication to the Great Divide" */
uECC_VLI_API void uECC_vli_modInv(uECC_word_t *result,
                                  const uECC_word_t *input,
                                  const uECC_word_t *mod,
                                  wordcount_t num_words) {
    uECC_word_t a[uECC_MAX_WORDS], b[uECC_MAX_WORDS], u[uECC_MAX_WORDS], v[uECC_MAX_WORDS];
    cmpresult_t cmpResult;

    if (uECC_vli_isZero(input, num_words)) {
        uECC_vli_clear(result, num_words);
        return;
    }

    uECC_vli_set(a, input, num_words);
    uECC_vli_set(b, mod, num_words);
    uECC_vli_clear(u, num_words);
    u[0] = 1;
    uECC_vli_clear(v, num_words);
    while ((cmpResult = uECC_vli_cmp_unsafe(a, b, num_words)) != 0) {
        if (EVEN(a)) {
            uECC_vli_rshift1(a, num_words);
            vli_modInv_update(u, mod, num_words);
        } else if (EVEN(b)) {
            uECC_vli_rshift1(b, num_words);
            vli_modInv_update(v, mod, num_words);
        } else if (cmpResult > 0) {
            uECC_vli_sub(a, a, b, num_words);
            uECC_vli_rshift1(a, num_words);
            uECC_vli_modSub(u, u, v, mod, num_words);
            vli_modInv_update(u, mod, num_words);
        } else {
            uECC_vli_sub(b, b, a, num_words);
            uECC_vli_rshift1(b, num_words);
            uECC_vli_modSub(v, v, u, mod, num_words);
            vli_modInv_update(v, mod, num_words);
        }
    }
    uECC_vli_set(result, u, num_words);
}

/* ------ Point operations ------ */

/* Field helpers that take the curve instead of an explicit (mod, num_words)
   pair. At every call site rewritten below the modulus is exactly curve->p and
   the word count is exactly curve->num_words, so the caller no longer has to
   materialise both. The arithmetic is the same as uECC_vli_modAdd /
   uECC_vli_modSub called with (curve->p, curve->num_words); it is restated on
   the VLI primitives rather than forwarded to those 5-argument wrappers, so no
   second call layer appears. Kept out of line like the other scratch-heavy
   helpers; optimization hints only, unsupported compilers keep the same math. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
static void vli_modSub_field(uECC_word_t *out, const uECC_word_t *a,
                             const uECC_word_t *b, uECC_Curve curve) {
    wordcount_t num_words = curve->num_words;
    uECC_word_t borrow = uECC_vli_sub(out, a, b, num_words);
    if (borrow) {
        uECC_vli_add(out, out, curve->p, num_words);
    }
}

#if defined(__has_attribute)
    #if __has_attribute(noclone)
        __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
static void vli_modAdd_field(uECC_word_t *out, const uECC_word_t *a,
                             const uECC_word_t *b, uECC_Curve curve) {
    wordcount_t num_words = curve->num_words;
    uECC_word_t carry = uECC_vli_add(out, a, b, num_words);
    if (carry || uECC_vli_cmp_unsafe(curve->p, out, num_words) != 1) {
        uECC_vli_sub(out, out, curve->p, num_words);
    }
}

#include "curve-specific.inc"

/* Returns 1 if 'point' is the point at infinity, 0 otherwise. */
#define EccPoint_isZero(point, curve) uECC_vli_isZero((point), (curve)->num_words * 2)

/* Modify (x1, y1) => (x1 * z^2, y1 * z^3) */
static void apply_z(uECC_word_t * X1,
                    uECC_word_t * Y1,
                    const uECC_word_t * const Z,
                    uECC_Curve curve) {
    uECC_word_t t1[uECC_MAX_WORDS];

    uECC_vli_modSquare_fast(t1, Z, curve);    /* z^2 */
    uECC_vli_modMult_fast(X1, X1, t1, curve); /* x1 * z^2 */
    uECC_vli_modMult_fast(t1, t1, Z, curve);  /* z^3 */
    uECC_vli_modMult_fast(Y1, Y1, t1, curve); /* y1 * z^3 */
}

/* Jacobian points use Z=0 for infinity. Only the first curve->num_words
   words of each coordinate are used. */
typedef struct {
    uECC_word_t x[uECC_MAX_WORDS];
    uECC_word_t y[uECC_MAX_WORDS];
    uECC_word_t z[uECC_MAX_WORDS];
} JacobianPoint;

/* Select b when use_b is 1, otherwise a. No scalar-indexed memory access. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
/* Select b when use_b is 1, otherwise a. No scalar-indexed memory access. */
static void vli_select(uECC_word_t *out, const uECC_word_t *a,
                       const uECC_word_t *b, uECC_word_t use_b, wordcount_t nw) {
    /* The value barrier is an opaque compiler boundary around the mask; the
       arithmetic select below then stays a select in the configurations that
       were audited. Compile-time isolation only: bounded codegen validation with
       no end-to-end constant-time guarantee. */
    uECC_word_t mask = vli_value_barrier((uECC_word_t)0 - use_b);
    wordcount_t i;
    for (i = 0; i < nw; ++i) {
        out[i] = (a[i] & ~mask) | (b[i] & mask);
    }
}

/* Select all three coordinates of a Jacobian point in one call: the same mask
   and the same select expression as three vli_select calls, but with a single
   value barrier and one loop, so the hot window loop issues one call per window
   instead of three. Each coordinate is selected by its own indexed assignment
   inside the loop body; nothing ever walks the member arrays with a combined
   index, so no assumption about the padding between them is made. Keeping the
   body out of line also keeps the mask's Boolean origin in the callee, as for
   vli_select. At -O3 GCC additionally duplicates this short loop (two words per
   iteration plus a residual copy) and that copy is larger than the three
   inlined call sites it replaces, so the body is pinned to its -O2 shape; the
   attribute is GCC-specific and a compiler without it keeps its own unroll
   choice and the same results. */
uECC_NOINLINE
#if defined(__GNUC__) && !defined(__clang__) && !defined(_MSC_VER) && \
        !defined(__OPTIMIZE_SIZE__)
__attribute__((optimize("O2")))
#endif
static void jacobian_select(JacobianPoint *out, const JacobianPoint *a,
                            const JacobianPoint *b, uECC_word_t use_b, uECC_Curve curve) {
    uECC_word_t mask = vli_value_barrier((uECC_word_t)0 - use_b);
    wordcount_t i, nw = curve->num_words;
    for (i = 0; i < nw; ++i) {
        out->x[i] = (a->x[i] & ~mask) | (b->x[i] & mask);
        out->y[i] = (a->y[i] & ~mask) | (b->y[i] & mask);
        out->z[i] = (a->z[i] & ~mask) | (b->z[i] & mask);
    }
}

/* Plain whole-point copy. The three coordinates were once three outlined
   uECC_vli_set calls (three prologues and three loops per copy, on the table
   build and the verify early-out); one loop over the point's three arrays
   copies the same words with no mask involved. */
uECC_NOINLINE
#if defined(__GNUC__) && !defined(__clang__) && !defined(_MSC_VER) && \
        !defined(__OPTIMIZE_SIZE__)
__attribute__((optimize("O2")))
#endif
static void jacobian_copy(JacobianPoint *out, const JacobianPoint *p, uECC_Curve curve) {
    wordcount_t i, nw = curve->num_words;
    for (i = 0; i < nw; ++i) {
        out->x[i] = p->x[i];
        out->y[i] = p->y[i];
        out->z[i] = p->z[i];
    }
}

static void jacobian_clear(JacobianPoint *p, uECC_Curve curve) {
    uECC_vli_clear(p->x, curve->num_words);
    uECC_vli_clear(p->y, curve->num_words);
    uECC_vli_clear(p->z, curve->num_words);
}

uECC_NOINLINE
static void jacobian_from_affine(JacobianPoint *out, const uECC_word_t *point,
                                 const uECC_word_t *initial_Z, uECC_Curve curve) {
    wordcount_t i, nw = curve->num_words;
    uECC_word_t mask = (uECC_word_t)0 - !EccPoint_isZero(point, curve);
    uECC_vli_set(out->x, point, nw);
    uECC_vli_set(out->y, point + nw, nw);
    uECC_vli_clear(out->z, nw);
    out->z[0] = 1;
    if (initial_Z) { /* Configuration, not a scalar-dependent choice. */
        uECC_vli_set(out->z, initial_Z, nw);
        apply_z(out->x, out->y, out->z, curve);
    } /* Otherwise Z=1: valid affine coordinates need no scaling. */
    for (i = 0; i < nw; ++i) {
        out->z[i] &= mask;
    }
}

/* Always execute the curve doubling, including when p is infinity. Substitute
   the valid generator for infinity, then mask the dummy result away.
   out may equal p: infinity is cached before the independent coordinate selects,
   and the curve doubling itself operates in place. */
static void jacobian_double(JacobianPoint *out, const JacobianPoint *p, uECC_Curve curve) {
    uECC_word_t infinity = uECC_vli_isZero(p->z, curve->num_words);
    uECC_word_t mask;
    wordcount_t i, nw = curve->num_words;
    vli_select(out->x, p->x, curve->G, infinity, nw);
    vli_select(out->y, p->y, curve->G + nw, infinity, nw);
    /* infinity is 0/1, and it is 1 only when every input Z word is zero. */
    uECC_vli_set(out->z, p->z, nw);
    out->z[0] |= infinity;
    curve->double_jacobian(out->x, out->y, out->z, curve);
    /* Only Z represents infinity internally; a finite input whose double is
       infinity already has Z=0. Leave the unused X/Y coordinates alone. */
    mask = (uECC_word_t)0 - !infinity;
    for (i = 0; i < nw; ++i) {
        out->z[i] &= mask;
    }
}

/* The policy is fixed by the caller, never selected from secret scalar bits. */
typedef enum {
    mixed_full,      /* Arbitrary VLI scalars: always compute doubling too. */
    mixed_bounded,   /* Validated k < n: the input to addition cannot equal q. */
    mixed_public    /* Verification only: exceptional inputs may branch. */
} MixedPolicy;

/* These scratch-heavy point helpers are kept out of the scalar loop and out of
   the verification ladder. In measured GCC -O3 builds, inlining them grows the
   caller's live stack and cloning duplicates their bodies. This is an
   optimization hint only; unsupported compilers keep the same math. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        #define uECC_NOINLINE __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        #define uECC_NOINLINE __attribute__((noinline))
    #else
        #define uECC_NOINLINE
    #endif
#elif defined(__GNUC__)
    #define uECC_NOINLINE __attribute__((noinline))
#elif defined(_MSC_VER)
    #define uECC_NOINLINE __declspec(noinline)
#else
    #define uECC_NOINLINE
#endif

/* Standard mixed addition with complete infinity/opposite-point handling. Full mode
   also computes the doubling candidate unconditionally; public mode computes
   it only on equality. Bounded mode requires the invariant proved below.
   qx/qy are the affine coordinates of q as separate pointers, so a caller may
   hand over one coordinate per JacobianPoint without assuming a packed 2*nw
   layout across uECC_MAX_WORDS strides; qj represents affine q with a possibly
   randomized Z. Public mode never reads qj, so callers pass 0 there.
   neg_q negates q before use. It is set only in public mode (every other caller
   passes 0) and lets one in-place complete addition serve both q and -q.
   qx/qy must never alias out.
   Public mode also supports out == p: the equal-point case is taken before any
   out coordinate is written, and each p coordinate is consumed before it is
   overwritten. Full and bounded modes still require out != p. */
#if defined(__has_attribute)
    #if __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
static void jacobian_add_mixed_core(JacobianPoint *out, const JacobianPoint *p,
                                    const uECC_word_t *qx, const uECC_word_t *qy,
                                    const JacobianPoint *qj, MixedPolicy policy,
                                    uECC_word_t neg_q, uECC_Curve curve) {
    JacobianPoint doubled;
    uECC_word_t h[uECC_MAX_WORDS], r[uECC_MAX_WORDS];
    uECC_word_t t3[uECC_MAX_WORDS], t4[uECC_MAX_WORDS];
    uECC_word_t same = 0;
    wordcount_t nw = curve->num_words;

    /* Public mode: q is public, so the exceptional inputs may be taken by an
       explicit branch instead of a masked select against qj. Both cases below
       are complete: adding affine infinity yields p, and adding to p=infinity
       yields the affine q (or -q). q is affine infinity exactly when both of
       its coordinates are zero. */
    if (policy == mixed_public) {
        if (uECC_vli_isZero(qx, nw) & uECC_vli_isZero(qy, nw)) {
            jacobian_copy(out, p, curve);
            return;
        }
        if (uECC_vli_isZero(p->z, nw)) {
            /* q is known finite here, so its coordinates can be copied into out
               directly; only y is negated for neg_q, and t3 is free here. */
            uECC_vli_set(out->x, qx, nw);
            uECC_vli_set(out->y, qy, nw);
            uECC_vli_clear(out->z, nw);
            out->z[0] = 1;
            if (neg_q) {
                /* q is finite on an odd-prime-order, cofactor-one curve:
                   its canonical y is nonzero, so p-y is already reduced. */
                uECC_vli_sub(out->y, curve->p, out->y, nw);
            }
            return;
        }
    }

    uECC_vli_modSquare_fast(h, p->z, curve);
    uECC_vli_modMult_fast(r, qx, h, curve);            /* U2 */
    uECC_vli_modMult_fast(t3, h, p->z, curve);
    uECC_vli_modMult_fast(t4, qy, t3, curve);          /* S2 */
    if (neg_q) {
        /* Only public mode passes neg_q != 0, after rejecting q=infinity and
           returning for p=infinity. Thus q.y and Z1 are nonzero field elements,
           so S2=q.y*Z1^3 is nonzero and p-S2 is its canonical negation. */
        uECC_vli_sub(t4, curve->p, t4, nw);
    }
    vli_modSub_field(h, r, p->x, curve);         /* H */
    vli_modSub_field(r, t4, p->y, curve);        /* R */

    if (policy == mixed_public && uECC_vli_isZero(h, nw) && uECC_vli_isZero(r, nw)) {
        /* Equal points: the formula below would produce the internal infinity
           representation. No out coordinate has been written yet and p is still
           intact, so an in-place double of p is the complete answer. */
        jacobian_double(out, p, curve);
        return;
    }

    /* Capture full-mode equality before h is reused for S1*H^3. Preserve the
       original reduced H/R test rather than comparing field representations.
       Public mode already handled equality without writing out. */
    if (policy == mixed_full) {
        same = uECC_vli_isZero(h, nw) & uECC_vli_isZero(r, nw);
    }

    /* Each p coordinate is consumed before a possibly aliased out overwrites
       it: Z1 here, U1 in the t4 product, and S1 in the h product. Reusing dead
       H and S2 storage removes the fifth scratch array without a new frame. */
    uECC_vli_modMult_fast(out->z, h, p->z, curve);     /* Z3 = H*Z1 */
    uECC_vli_modSquare_fast(t3, h, curve);             /* H^2 */
    uECC_vli_modMult_fast(t4, p->x, t3, curve);        /* U1*H^2 (S2 dead) */
    uECC_vli_modMult_fast(t3, t3, h, curve);           /* H^3; H dead */
    uECC_vli_modMult_fast(h, p->y, t3, curve);         /* h = S1*H^3 */
    uECC_vli_modSquare_fast(out->x, r, curve);         /* R^2 */
    vli_modSub_field(out->x, out->x, t3, curve);       /* R^2 - H^3 */
    vli_modSub_field(out->x, out->x, t4, curve);
    vli_modSub_field(out->x, out->x, t4, curve);       /* X3 */
    vli_modSub_field(t4, t4, out->x, curve);           /* U1*H^2 - X3 */
    uECC_vli_modMult_fast(t4, r, t4, curve);           /* R*(U1*H^2 - X3) */
    vli_modSub_field(out->y, t4, h, curve);            /* Y3 */

    /* H=0 already gives Z3=0, the internal infinity representation; its X/Y
       need not be zero. All consumers test Z, and affine export masks X/Y.
       Equal points alone require replacing that infinity with doubling, and
       public mode has already returned for that case above. */
    if (policy == mixed_full) {
        /* H/R were captured before their scratch was reused. Bounded inputs
           cannot be equal, so only full mode keeps the unconditional candidate
           and mask; out is distinct from p in this mode. */
        jacobian_double(&doubled, p, curve);
        jacobian_select(out, out, &doubled, same, curve);
    }
    if (policy != mixed_public) {
        /* Secret-scalar modes keep the fixed point-operation schedule and
           randomized qj. Bounded callers additionally guarantee q != infinity. */
        jacobian_select(out, out, qj, uECC_vli_isZero(p->z, nw), curve);
        if (policy == mixed_full) {
            jacobian_select(out, out, p,
                            uECC_vli_isZero(qx, nw) & uECC_vli_isZero(qy, nw), curve);
        }
    }
}

#if uECC_ENABLE_VLI_API
/* Affine-q wrapper preserving the original private/VLI call surface. In this
   tree its only remaining caller is the full-storage VLI EccPoint_mult: the
   validated private-key path uses EccPoint_mult_window3, and uECC_verify calls
   jacobian_add_mixed_core directly. Guarding the definition keeps a VLI-disabled
   build free of an unused-function warning, exactly as A guards EccPoint_mult. */
static void jacobian_add_mixed(JacobianPoint *out, const JacobianPoint *p,
                               const uECC_word_t *q, const JacobianPoint *qj,
                               MixedPolicy policy, uECC_Curve curve) {
    jacobian_add_mixed_core(out, p, q, q + curve->num_words, qj, policy, 0, curve);
}
#endif /* uECC_ENABLE_VLI_API */

/* Keep affine-export scratch out of the window-table frame, even when public
   verification no longer calls this helper. Inlining can otherwise increase
   the private call-chain stack despite removing an inversion from verify. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
static void jacobian_to_affine(uECC_word_t *out, const JacobianPoint *p, uECC_Curve curve) {
    uECC_word_t inverse[uECC_MAX_WORDS];
    uECC_word_t infinity = uECC_vli_isZero(p->z, curve->num_words);
    uECC_word_t mask = (uECC_word_t)0 - !infinity;
    wordcount_t i, nw = curve->num_words;
    /* Do not take modInv's zero-input shortcut when the result is infinity.
       Its all-zero Z becomes one; every nonzero Z stays unchanged. */
    uECC_vli_set(inverse, p->z, nw);
    inverse[0] |= infinity;
    uECC_vli_modInv(inverse, inverse, curve->p, nw);
    uECC_vli_set(out, p->x, nw);
    uECC_vli_set(out + nw, p->y, nw);
    apply_z(out, out + nw, inverse, curve);
    for (i = 0; i < 2 * nw; ++i) {
        out[i] &= mask;
    }
}

/* Public verification helper: convert two points to canonical affine
   coordinates with a SINGLE field inversion (batch normalisation).
   inv and tmp are caller-provided scratch of at least nw words each; existing
   scalar arrays are reused, so no array is allocated here.
   A zero Z is replaced by one so modInv's zero-input shortcut cannot swallow a
   real factor, then the infinity masks zero X/Y and Z is restored to 0/1, which
   leaves a normal Jacobian container that the ladder and the mixed addition can
   consume. A zero denominator can only come from an infinity input, which the
   mask handles; every finite input keeps its true Z. */
uECC_NOINLINE
static void normalize_pair(JacobianPoint *a, JacobianPoint *b,
                           uECC_word_t *inv, uECC_word_t *tmp, uECC_Curve curve) {
    wordcount_t i, nw = curve->num_words;
    uECC_word_t inf_a = uECC_vli_isZero(a->z, nw);
    uECC_word_t inf_b = uECC_vli_isZero(b->z, nw);
    uECC_word_t mask_a = (uECC_word_t)0 - !inf_a;
    uECC_word_t mask_b = (uECC_word_t)0 - !inf_b;

    a->z[0] |= inf_a;                                  /* zero Z becomes one */
    b->z[0] |= inf_b;                                  /* nonzero Z unchanged */
    uECC_vli_modMult_fast(inv, a->z, b->z, curve);     /* Z_A * Z_B */
    uECC_vli_modInv(inv, inv, curve->p, nw);
    uECC_vli_modMult_fast(tmp, inv, b->z, curve);      /* 1 / Z_A */
    apply_z(a->x, a->y, tmp, curve);
    uECC_vli_modMult_fast(tmp, inv, a->z, curve);      /* 1 / Z_B; a->z was not touched */
    apply_z(b->x, b->y, tmp, curve);
    for (i = 0; i < nw; ++i) {
        a->x[i] &= mask_a;
        a->y[i] &= mask_a;
        b->x[i] &= mask_b;
        b->y[i] &= mask_b;
    }
    uECC_vli_clear(a->z, nw);
    uECC_vli_clear(b->z, nw);
    a->z[0] = !inf_a;
    b->z[0] = !inf_b;
}

/* Fixed point-operation schedule for ALL scalars, with no exceptional-scalar
   fallback and no scalar-indexed point table. This is NOT an overall constant-
   time guarantee: field arithmetic, inversion and generated machine code still
   require a separate side-channel audit. result may overlap point or scalar.
   mixed_bounded is used ONLY with validated 0 < k < n, odd n, and a valid
   nonzero point of order n (G, or a validated point on a cofactor-one curve).
   Before each addition, D=[2*prefix]P, with prefix a proper binary prefix of k.
   Thus 0 <= 2*prefix <= 2*floor(k/2) < n. Since n is odd and 2*prefix is even,
   it cannot equal 1 modulo n: D != P. Infinity and D=-P still need masks.
   The full-storage VLI API explicitly uses mixed_full, regardless of bit size. */
#if uECC_ENABLE_VLI_API
/* Only the full-storage VLI point-multiplication API still takes this path; the
   validated private-key callers use EccPoint_mult_window3 below. Guarding the
   definition keeps a VLI-disabled build free of an unused-function warning. */
static void EccPoint_mult(uECC_word_t *result, const uECC_word_t *point,
                          const uECC_word_t *scalar, const uECC_word_t *initial_Z,
                          bitcount_t num_bits, MixedPolicy policy, uECC_Curve curve) {
    JacobianPoint r, added, base;
    bitcount_t i;
    jacobian_clear(&r, curve);
    jacobian_from_affine(&base, point, initial_Z, curve);
    if (policy == mixed_full && !initial_Z) {
        /* Retain the VLI path's historical initial coordinate reduction.
           Its contract still requires a valid point or infinity. */
        apply_z(base.x, base.y, base.z, curve);
    }
    for (i = num_bits - 1; i >= 0; --i) {
        jacobian_double(&r, &r, curve);
        jacobian_add_mixed(&added, &r, point, &base, policy, curve);
        jacobian_select(&r, &r, &added, !!uECC_vli_testBit(scalar, i), curve);
    }
    jacobian_to_affine(result, &r, curve);
}
#endif /* uECC_ENABLE_VLI_API */

/* Raw Jacobian-Jacobian addition of p and the signed point table[index], with
   both the table entry and the sign selected by fixed-address masks. table
   holds the four randomized Jacobian entries P, 3P, 5P, 7P and count is public
   (1 while precomputing the table, 4 in the scalar windows). index is secret
   and in [0, count-1]; after the initial table[0] read the selector loops over
   every remaining fixed address with an equality mask, so no array access is
   ever indexed by the digit, and neg_q applies the digit sign as a mask instead
   of branching on it.
   Four VLI scratch arrays (a..d) suffice by reusing p's coordinates after
   their original values are consumed. Each selected q coordinate goes directly
   into scratch; no separate selected-point array is needed. U1's last use is
   the U1*H^2 product in d, so X3 can be built in p.x without a final copy.
   No exceptional-argument handling is performed: every caller proves that p
   and the selected q are neither equal nor opposite before the final window,
   and only the final window repairs the equal pair. H=0 produces the Z=0
   sentinel with arbitrary X/Y; the caller's non-opposite invariant is essential.
   p is in/out and must not alias any table entry. The table is read-only here
   and remains available for the final-window repair.
   Keep this scratch-heavy helper out of the scalar loop; see the note on
   jacobian_add_mixed above. These are optimization hints only; unsupported
   compilers keep the same math. */
#if defined(__has_attribute)
    #if __has_attribute(noclone)
        __attribute__((noinline, noclone))
    #elif __has_attribute(noinline)
        __attribute__((noinline))
    #endif
#elif defined(__GNUC__)
    __attribute__((noinline))
#elif defined(_MSC_VER)
    __declspec(noinline)
#endif
static void jacobian_add_window3(JacobianPoint *p, const JacobianPoint *table,
                                 uECC_Curve curve, wordcount_t count,
                                 uECC_word_t index, uECC_word_t neg_q) {
    uECC_word_t a[uECC_MAX_WORDS], b[uECC_MAX_WORDS];
    uECC_word_t c[uECC_MAX_WORDS], d[uECC_MAX_WORDS];
    wordcount_t nw = curve->num_words;
    wordcount_t t;

    /* 1. a = Z1^2, b = q.z; c = Z1^3 keeps Z1^2 alive one step longer. */
    uECC_vli_modSquare_fast(a, p->z, curve);
    uECC_vli_set(b, table[0].z, nw);
    for (t = 1; t < count; ++t) {
        vli_select(b, b, table[t].z, vli_equal_flag((uECC_word_t)t, index), nw);
    }
    uECC_vli_modMult_fast(c, p->z, a, curve);
    /* 2. p.z = Z1*Z2 (original Z1 dead), d = Z2^2. */
    uECC_vli_modMult_fast(p->z, p->z, b, curve);
    uECC_vli_modSquare_fast(d, b, curve);
    /* 3. p.x = U1 = X1*Z2^2 (original X1 dead), d = Z2^3, p.y = S1. */
    uECC_vli_modMult_fast(p->x, p->x, d, curve);
    uECC_vli_modMult_fast(d, d, b, curve);
    uECC_vli_modMult_fast(p->y, p->y, d, curve);
    /* 4+5. d = Z1^2 (backup; d died with Z2^3 above), then ONE loop selects
       X2 into b and Y2 into a over the same public addresses with the same
       secret index. U2 = X2*Z1^2 uses the backup; the masked negation then
       turns a into +/-Y2 for S2 = +/-Y2*Z1^3 below. */
    uECC_vli_set(d, a, nw);                              /* d = Z1^2 backup */
    uECC_vli_set(b, table[0].x, nw);
    uECC_vli_set(a, table[0].y, nw);
    for (t = 1; t < count; ++t) {
        uECC_word_t eq = vli_equal_flag((uECC_word_t)t, index);
        vli_select(b, b, table[t].x, eq, nw);
        vli_select(a, a, table[t].y, eq, nw);
    }
    uECC_vli_modMult_fast(b, b, d, curve);               /* b = U2; backup dead */
    /* Each table entry is finite with nonzero canonical Y on the supported
       odd-prime-order curves; p-Y2 is reduced without a zero/modSub pair. */
    uECC_vli_sub(d, curve->p, a, nw);                    /* d = -Y2 */
    vli_select(a, a, d, neg_q, nw);                      /* a = neg_q ? -Y2 : Y2 */
    uECC_vli_modMult_fast(a, a, c, curve);               /* a = S2; Z1^3 dead */
    /* 6. b = H = U2-U1, a = R = S2-S1, p.z = Z3, c = H^2. */
    vli_modSub_field(b, b, p->x, curve);
    vli_modSub_field(a, a, p->y, curve);
    uECC_vli_modMult_fast(p->z, p->z, b, curve);
    uECC_vli_modSquare_fast(c, b, curve);
    /* 7. d = U1*H^2 (U1 dead), c = H^3 (H dead), b = S1*H^3.
       Reuse dead H storage for the Y3 term before overwriting p's coordinates. */
    uECC_vli_modMult_fast(d, p->x, c, curve);            /* d = U1*H^2 */
    uECC_vli_modMult_fast(c, c, b, curve);               /* c = H^3 */
    uECC_vli_modMult_fast(b, p->y, c, curve);            /* b = S1*H^3 */
    /* 8. X3 is built directly in p.x; d keeps U1*H^2 alive for Y3. */
    uECC_vli_modSquare_fast(p->x, a, curve);             /* p.x = R^2 */
    vli_modSub_field(p->x, p->x, c, curve);              /* p.x = R^2-H^3 */
    vli_modSub_field(p->x, p->x, d, curve);
    vli_modSub_field(p->x, p->x, d, curve);              /* p.x = X3 */
    /* 9. Y3 = R*(U1*H^2 - X3) - S1*H^3, with R still in a. */
    vli_modSub_field(d, d, p->x, curve);                 /* d = U1*H^2 - X3 */
    uECC_vli_modMult_fast(a, a, d, curve);
    vli_modSub_field(p->y, a, b, curve);                /* p.y = Y3 */
}

/* Signed-odd radix-8 fixed-window scalar multiplication for validated private
   scalars. Input contract, enforced by every caller: 0 < k < n with n an odd
   prime greater than 31, and a valid nonzero point of order n. K = k for odd k
   and K = n - k for even k is then an odd integer with 0 < K < n. Writing
   w = ceil(num_n_bits / 3) and

       d_j = 2*bit(K,3j+1) + 4*bit(K,3j+2) + 8*bit(K,3j+3) - 7  in +/-{1,3,5,7},
       K_j = floor(K / 8^j) + 1 - bit(K,3j),   K_0 = K, K_w = 1,

   gives K_j = 8*K_(j+1) + d_j. The accumulator therefore starts at P = K_w P
   and each of the w windows runs three doublings and one signed addition from
   the randomized Jacobian table P, 3P, 5P, 7P, so every accumulator is an odd
   multiple of P below n and every doubling input is finite. An equal pair can
   only appear when K_j = 2*d_j (mod n), which needs K_j in
   {n-2,n-6,n-10,n-14}; for j >= 1, 0 < K_j <= floor((n-2)/8)+1 < n-14 when
   n > 31, so only the final window can hit it. An opposite pair would need
   K_j = 0 (mod n), which never happens. The final window always materialises
   2q and replaces a Z=0 sum by it through a mask: when D=q, 2q=2D. Every digit
   is looked up by fixed address and its sign is applied as a mask in the helper. The
   recoded scalar is kept in result to avoid a separate array, so result must
   NOT alias scalar; it may alias point, and the point and initial_Z are copied
   into the table before result is first written. Not an overall constant-time
   guarantee: field arithmetic, inversion and generated machine code still need
   a separate side-channel audit. */
static void EccPoint_mult_window3(uECC_word_t *result, const uECC_word_t *point,
                                  const uECC_word_t *scalar,
                                  const uECC_word_t *initial_Z, uECC_Curve curve) {
    JacobianPoint table[4], r;
    uECC_word_t negate_result;
    wordcount_t nw = curve->num_words;
    wordcount_t nnw = BITS_TO_WORDS(curve->num_n_bits);
    /* ceil(bits/3), without pulling a division runtime into small MCU builds.
       All supported orders have at most 256 bits. For x=bits+2=3q+r <= 258,
       171*x = 512*q + q + 171*r, with 0 <= q+171*r < 512. The product is
       at most 44118, so it also fits a 16-bit unsigned int. The explicit
       uint16_t intermediate keeps this public counter computation narrow. */
    bitcount_t w = (bitcount_t)((uint16_t)((curve->num_n_bits + 2) * 171u) >> 9);
    bitcount_t j;
    wordcount_t t;

    /* Build the table first: this copies the caller's point and initial_Z, so
       result may afterwards be reused as the recoded-scalar buffer even when
       result == point (uECC_shared_secret passes the same array as the input
       point and the result). All four entries are finite and pairwise unequal
       because P has order n > 31. */
    jacobian_from_affine(&table[0], point, initial_Z, curve);
    jacobian_double(&r, &table[0], curve);                      /* r = 2P */
    jacobian_copy(&table[1], &r, curve);                        /* table[1] = 2P */
    jacobian_add_window3(&table[1], &table[0], curve, 1, 0, 0); /* table[1] = 3P */
    jacobian_copy(&table[2], &table[1], curve);                 /* table[2] = 3P */
    jacobian_add_window3(&table[2], &r, curve, 1, 0, 0);        /* table[2] = 5P */
    jacobian_copy(&table[3], &table[2], curve);                 /* table[3] = 5P */
    jacobian_add_window3(&table[3], &r, curve, 1, 0, 0);        /* table[3] = 7P */
    jacobian_copy(&r, &table[0], curve);                        /* r = K_w P = P */

    /* K = k when k is odd, else n - k (n is odd); K is odd with 0 < K < n. The
       recoding scratch is result itself, so the caller's scalar is neither
       modified nor borrowed: it must not alias result (all private callers pass
       a separate buffer) and it is only read here, before the accumulator
       conversion overwrites result. nnw <= 2*num_words on every supported
       curve, so result is large enough. */
    negate_result = (scalar[0] & 1) ^ 1;
    uECC_vli_sub(result, curve->n, scalar, nnw);
    vli_select(result, scalar, result, negate_result, nnw);

    for (j = w - 1; j >= 0; --j) {
        bitcount_t i = (bitcount_t)(3 * j);
        /* Bit positions are public: a position at or above num_n_bits reads as
           zero and is never fetched out of range. */
        uECC_word_t b1 = (i + 1 < curve->num_n_bits)
                           ? (uECC_word_t)!!uECC_vli_testBit(result, i + 1) : 0;
        uECC_word_t b2 = (i + 2 < curve->num_n_bits)
                           ? (uECC_word_t)!!uECC_vli_testBit(result, i + 2) : 0;
        uECC_word_t b3 = (i + 3 < curve->num_n_bits)
                           ? (uECC_word_t)!!uECC_vli_testBit(result, i + 3) : 0;
        /* |d_j| = 1 + 2*b1 + 4*b2 when b3 == 1 and 7 - 2*b1 - 4*b2 when b3 == 0;
           the table index is (|d_j| - 1)/2 in [0,3] and the sign is negative
           exactly when b3 == 0. For an index in [0,3], 3 - idx_pos == idx_pos ^ 3,
           so the digit is the plain XOR form below: no mask whose Boolean origin
           the optimizer could recover. */
        uECC_word_t idx_pos = b1 | (b2 << 1);
        uECC_word_t index = idx_pos ^ ((b3 ^ 1) * 3);
        uECC_word_t neg_q = b3 ^ 1;
        /* Only finite multiples of P are doubled here, so the raw curve
           doubling is equivalent to jacobian_double and needs no infinity
           select. The schedule is fixed; no window is skipped. */
        {
            /* The immutable curve uses the same doubling function throughout
               this fixed three-call window; load the pointer only once. */
            void (*double_jacobian)(uECC_word_t *, uECC_word_t *, uECC_word_t *,
                                    uECC_Curve) = curve->double_jacobian;
            double_jacobian(r.x, r.y, r.z, curve);
            double_jacobian(r.x, r.y, r.z, curve);
            double_jacobian(r.x, r.y, r.z, curve);
        }
        jacobian_add_window3(&r, table, curve, 4, index, neg_q);
        if (j == 0) {
            /* Final window: the only place where the accumulator and the
               selected point may be equal, which needs K = n-2|d_j|, i.e. one
               of n-2, n-6, n-10, n-14. Add first, then repair; the table is
               still intact because the helper only read it. Select the same
               signed point into the now-dead table[0] by fixed address, double
               it unconditionally, and replace a Z=0 sum by 2q through a mask.
               The selection is per coordinate into table[0] itself: table[t]
               for t >= 1 is not written, so every source stays valid. */
            for (t = 1; t < 4; ++t) {
                /* Per-coordinate selects folded into the shared helper: the
                   sources are never written, so every one stays valid. */
                jacobian_select(&table[0], &table[0], &table[t],
                                vli_equal_flag((uECC_word_t)t, index), curve);
            }
            /* The selected table point is finite, so its Y is nonzero. */
            uECC_vli_sub(table[1].x, curve->p, table[0].y, nw);
            vli_select(table[0].y, table[0].y, table[1].x, neg_q, nw);
            curve->double_jacobian(table[0].x, table[0].y, table[0].z, curve);
            jacobian_select(&r, &r, &table[0], uECC_vli_isZero(r.z, nw), curve);
        }
    }
    /* For even k the accumulator is (n - k)P = -kP: negate Y with a mask.
       The repaired accumulator is finite, so its Y is nonzero. table[0].y
       is dead at this point and is reused as scratch. */
    uECC_vli_sub(table[0].y, curve->p, r.y, nw);
    vli_select(r.y, r.y, table[0].y, negate_result, nw);
    jacobian_to_affine(result, &r, curve);
}

/* Generates a random integer in the range 0 < random < top.
   Both random and top have num_words words. */
uECC_VLI_API int uECC_generate_random_int(uECC_word_t *random,
                                          const uECC_word_t *top,
                                          wordcount_t num_words) {
    uECC_word_t mask = (uECC_word_t)-1;
    uECC_word_t tries;
    bitcount_t num_bits = uECC_vli_numBits(top, num_words);

    if (!g_rng_function) {
        return 0;
    }

    for (tries = 0; tries < uECC_RNG_MAX_TRIES; ++tries) {
        if (!g_rng_function((uint8_t *)random, num_words * uECC_WORD_SIZE)) {
            return 0;
        }
        random[num_words - 1] &= mask >> ((bitcount_t)(num_words * uECC_WORD_SIZE * 8 - num_bits));
        if (!uECC_vli_isZero(random, num_words) &&
                uECC_vli_cmp(top, random, num_words) == 1) {
            return 1;
        }
    }
    return 0;
}

static uECC_word_t EccPoint_compute_public_key(uECC_word_t *result,
                                               uECC_word_t *private_key,
                                               uECC_Curve curve) {
    uECC_word_t initial_Z[uECC_MAX_WORDS];
    if (g_rng_function &&
            !uECC_generate_random_int(initial_Z, curve->p, curve->num_words)) {
        return 0;
    }
    EccPoint_mult_window3(result, curve->G, private_key,
                          g_rng_function ? initial_Z : 0, curve);
    return !EccPoint_isZero(result, curve);
}

#if uECC_WORD_SIZE == 1

uECC_VLI_API void uECC_vli_nativeToBytes(uint8_t *bytes,
                                         int num_bytes,
                                         const uint8_t *native) {
    wordcount_t i;
    for (i = 0; i < num_bytes; ++i) {
        bytes[i] = native[(num_bytes - 1) - i];
    }
}

uECC_VLI_API void uECC_vli_bytesToNative(uint8_t *native,
                                         const uint8_t *bytes,
                                         int num_bytes) {
    uECC_vli_nativeToBytes(native, num_bytes, bytes);
}

#else

uECC_VLI_API void uECC_vli_nativeToBytes(uint8_t *bytes,
                                         int num_bytes,
                                         const uECC_word_t *native) {
    int i;
    for (i = 0; i < num_bytes; ++i) {
        unsigned b = num_bytes - 1 - i;
        bytes[i] = native[b / uECC_WORD_SIZE] >> (8 * (b % uECC_WORD_SIZE));
    }
}

uECC_VLI_API void uECC_vli_bytesToNative(uECC_word_t *native,
                                         const uint8_t *bytes,
                                         int num_bytes) {
    int i;
    uECC_vli_clear(native, (num_bytes + (uECC_WORD_SIZE - 1)) / uECC_WORD_SIZE);
    for (i = 0; i < num_bytes; ++i) {
        unsigned b = num_bytes - 1 - i;
        native[b / uECC_WORD_SIZE] |=
            (uECC_word_t)bytes[i] << (8 * (b % uECC_WORD_SIZE));
    }
}

#endif /* uECC_WORD_SIZE */

/* Public byte arrays are tightly packed, even when coordinates or the order
   do not occupy a whole word. Never cast them to padded/aligned word arrays. */
static void vli_from_api(uECC_word_t *native, const uint8_t *bytes, unsigned size) {
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    unsigned i;
    uECC_vli_clear(native, BITS_TO_WORDS(size * 8));
    for (i = 0; i < size; ++i) {
        native[i / uECC_WORD_SIZE] |=
            (uECC_word_t)bytes[i] << (8 * (i % uECC_WORD_SIZE));
    }
#else
    uECC_vli_bytesToNative(native, bytes, size);
#endif
}

static void vli_to_api(uint8_t *bytes, unsigned size, const uECC_word_t *native) {
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    unsigned i;
    for (i = 0; i < size; ++i) {
        bytes[i] = native[i / uECC_WORD_SIZE] >> (8 * (i % uECC_WORD_SIZE));
    }
#else
    uECC_vli_nativeToBytes(bytes, size, native);
#endif
}

/* Export a packed native affine point, not a JacobianPoint with MAX_WORDS
   coordinate strides. Keep this cold two-coordinate conversion shared. */
uECC_NOINLINE
static void point_to_api(uint8_t *public_key, const uECC_word_t *point, uECC_Curve curve) {
    vli_to_api(public_key, curve->num_bytes, point);
    vli_to_api(public_key + curve->num_bytes, curve->num_bytes, point + curve->num_words);
}

uECC_VLI_API int uECC_valid_point(const uECC_word_t *point, uECC_Curve curve);

static int vli_valid_private(const uECC_word_t *key, uECC_Curve curve) {
    wordcount_t nw = BITS_TO_WORDS(curve->num_n_bits);
    return !uECC_vli_isZero(key, nw) && uECC_vli_cmp(curve->n, key, nw) == 1;
}

int uECC_make_key(uint8_t *public_key, uint8_t *private_key, uECC_Curve curve) {
    uECC_word_t priv[uECC_MAX_WORDS], pub[uECC_MAX_WORDS * 2];
    uECC_word_t tries;
    for (tries = 0; tries < uECC_RNG_MAX_TRIES; ++tries) {
        if (!uECC_generate_random_int(priv, curve->n, BITS_TO_WORDS(curve->num_n_bits))) {
            return 0;
        }
        if (EccPoint_compute_public_key(pub, priv, curve)) {
            vli_to_api(private_key, BITS_TO_BYTES(curve->num_n_bits), priv);
            point_to_api(public_key, pub, curve);
            return 1;
        }
    }
    return 0;
}

int uECC_shared_secret(const uint8_t *public_key, const uint8_t *private_key,
                       uint8_t *secret, uECC_Curve curve) {
    uECC_word_t pub[uECC_MAX_WORDS * 2], priv[uECC_MAX_WORDS];
    uECC_word_t initial_Z[uECC_MAX_WORDS];
    wordcount_t nw = curve->num_words, nb = curve->num_bytes;
    vli_from_api(priv, private_key, BITS_TO_BYTES(curve->num_n_bits));
    vli_from_api(pub, public_key, nb);
    vli_from_api(pub + nw, public_key + nb, nb);
    /* All supported curves have cofactor one. Reject invalid points before
       multiplying an untrusted peer point by a private scalar. */
    if (!vli_valid_private(priv, curve) || !uECC_valid_point(pub, curve)) {
        return 0;
    }
    if (g_rng_function && !uECC_generate_random_int(initial_Z, curve->p, nw)) {
        return 0;
    }
    EccPoint_mult_window3(pub, pub, priv, g_rng_function ? initial_Z : 0, curve);
    if (EccPoint_isZero(pub, curve)) {
        return 0;
    }
    vli_to_api(secret, nb, pub);
    return 1;
}

#if uECC_SUPPORT_COMPRESSED_POINT
void uECC_compress(const uint8_t *public_key, uint8_t *compressed, uECC_Curve curve) {
    wordcount_t i;
    for (i = 0; i < curve->num_bytes; ++i) {
        compressed[i+1] = public_key[i];
    }
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    compressed[0] = 2 + (public_key[curve->num_bytes] & 0x01);
#else
    compressed[0] = 2 + (public_key[curve->num_bytes * 2 - 1] & 0x01);
#endif
}

void uECC_decompress(const uint8_t *compressed, uint8_t *public_key, uECC_Curve curve) {
    uECC_word_t point[uECC_MAX_WORDS * 2];
    uECC_word_t *y = point + curve->num_words;
    vli_from_api(point, compressed + 1, curve->num_bytes);
    curve->x_side(y, point, curve);
    curve->mod_sqrt(y, curve);
    if ((y[0] & 0x01) != (compressed[0] & 0x01)) {
        uECC_vli_sub(y, curve->p, y, curve->num_words);
    }
    point_to_api(public_key, point, curve);
}

#endif /* uECC_SUPPORT_COMPRESSED_POINT */

uECC_VLI_API int uECC_valid_point(const uECC_word_t *point, uECC_Curve curve) {
    uECC_word_t tmp1[uECC_MAX_WORDS];
    uECC_word_t tmp2[uECC_MAX_WORDS];
    wordcount_t num_words = curve->num_words;

    /* The point at infinity is invalid. */
    if (EccPoint_isZero(point, curve)) {
        return 0;
    }

    /* x and y must be smaller than p. */
    if (uECC_vli_cmp_unsafe(curve->p, point, num_words) != 1 ||
            uECC_vli_cmp_unsafe(curve->p, point + num_words, num_words) != 1) {
        return 0;
    }

    uECC_vli_modSquare_fast(tmp1, point + num_words, curve);
    curve->x_side(tmp2, point, curve); /* tmp2 = x^3 + ax + b */

    /* Make sure that y^2 == x^3 + ax + b */
    return (int)(uECC_vli_equal(tmp1, tmp2, num_words));
}

int uECC_valid_public_key(const uint8_t *public_key, uECC_Curve curve) {
    uECC_word_t pub[uECC_MAX_WORDS * 2];
    vli_from_api(pub, public_key, curve->num_bytes);
    vli_from_api(pub + curve->num_words, public_key + curve->num_bytes, curve->num_bytes);
    return uECC_valid_point(pub, curve);
}

int uECC_compute_public_key(const uint8_t *private_key, uint8_t *public_key, uECC_Curve curve) {
    uECC_word_t priv[uECC_MAX_WORDS], pub[uECC_MAX_WORDS * 2];
    vli_from_api(priv, private_key, BITS_TO_BYTES(curve->num_n_bits));
    if (!vli_valid_private(priv, curve) || !EccPoint_compute_public_key(pub, priv, curve)) {
        return 0;
    }
    point_to_api(public_key, pub, curve);
    return 1;
}

/* -------- ECDSA code -------- */

/* RFC 6979 bits2int: take the leftmost qlen bits, without reducing modulo n.
   Nonces must be rejected, not silently reduced, when they are >= n.
   little_endian is a build constant at every call site: bits2int and
   uECC_sign_with_k pass uECC_VLI_NATIVE_LITTLE_ENDIAN itself and
   uECC_sign_deterministic passes 0 for the RFC-mandated big-endian candidate T.
   Its little-endian arms therefore have no caller when that macro is 0 and are
   compiled out; the selector stays in the interface either way. */
static void bits2int_raw(uECC_word_t *native, const uint8_t *bits,
                         unsigned bits_size, uECC_Curve curve, int little_endian) {
    unsigned num_n_bytes = BITS_TO_BYTES(curve->num_n_bits);
    wordcount_t num_n_words = BITS_TO_WORDS(curve->num_n_bits);
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    unsigned i;
#endif
    int shift;
    uECC_word_t carry = 0;
    wordcount_t word;
    uECC_vli_clear(native, num_n_words);
    if (bits_size > num_n_bytes) {
        if (little_endian) {
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
            bits += bits_size - num_n_bytes;
#endif
        }
        bits_size = num_n_bytes;
    }
    if (little_endian) {
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
        for (i = 0; i < bits_size; ++i) {
            native[i / uECC_WORD_SIZE] |=
                (uECC_word_t)bits[i] << (8 * (i % uECC_WORD_SIZE));
        }
#endif
    } else {
        uECC_vli_bytesToNative(native, bits, bits_size);
    }
    shift = (int)(bits_size * 8) - curve->num_n_bits;
    if (shift > 0) {
        for (word = num_n_words - 1; word >= 0; --word) {
            uECC_word_t temp = native[word];
            native[word] = (temp >> shift) | carry;
            carry = temp << (uECC_WORD_BITS - shift);
        }
    }
}

/* Reduced message representative for ECDSA and RFC 6979 bits2octets. */
static void bits2int(uECC_word_t *native, const uint8_t *bits,
                     unsigned bits_size, uECC_Curve curve) {
    wordcount_t nw = BITS_TO_WORDS(curve->num_n_bits);
    bits2int_raw(native, bits, bits_size, curve, uECC_VLI_NATIVE_LITTLE_ENDIAN);
    if (uECC_vli_cmp(native, curve->n, nw) >= 0) {
        uECC_vli_sub(native, native, curve->n, nw);
    }
}

/* 1 = signature, 0 = invalid key/nonce or retryable r/s, -1 = RNG failure. */
static int uECC_sign_with_k_internal(const uint8_t *private_key,
                                     const uint8_t *message_hash, unsigned hash_size,
                                     uECC_word_t *k, uint8_t *signature, uECC_Curve curve) {
    uECC_word_t tmp[uECC_MAX_WORDS], s[uECC_MAX_WORDS];
    uECC_word_t p[uECC_MAX_WORDS * 2];
    wordcount_t num_words = curve->num_words;
    wordcount_t num_n_words = BITS_TO_WORDS(curve->num_n_bits);

    if (!vli_valid_private(k, curve)) {
        return 0;
    }
    vli_from_api(tmp, private_key, BITS_TO_BYTES(curve->num_n_bits));
    if (!vli_valid_private(tmp, curve)) {
        return 0;
    }
    if (g_rng_function && !uECC_generate_random_int(tmp, curve->p, num_words)) {
        return -1;
    }
    EccPoint_mult_window3(p, curve->G, k, g_rng_function ? tmp : 0, curve);
    if (EccPoint_isZero(p, curve)) {
        return 0;
    }

    /* ECDSA uses r = x(kG) mod n, not the unreduced field coordinate.
       For the supported curves p < 2*n, so at most one subtraction is needed.
       Pad the order-sized value on secp160r1 before comparing it with n. */
    if (num_n_words > num_words) {
        p[num_words] = 0;
    }
    if (uECC_vli_cmp(p, curve->n, num_n_words) >= 0) {
        uECC_vli_sub(p, p, curve->n, num_n_words);
    }
    if (uECC_vli_isZero(p, num_n_words)) {
        return 0;
    }

    /* If an RNG function was specified, get a random number
       to prevent side channel analysis of k. */
    if (!g_rng_function) {
        uECC_vli_clear(tmp, num_n_words);
        tmp[0] = 1;
    } else if (!uECC_generate_random_int(tmp, curve->n, num_n_words)) {
        return -1;
    }

    /* Prevent side channel analysis of uECC_vli_modInv() to determine
       bits of k / the private key by premultiplying by a random number */
    uECC_vli_modMult(k, k, tmp, curve->n, num_n_words); /* k' = rand * k */
    uECC_vli_modInv(k, k, curve->n, num_n_words);       /* k = 1 / k' */
    uECC_vli_modMult(k, k, tmp, curve->n, num_n_words); /* k = 1 / k */

    vli_from_api(tmp, private_key, BITS_TO_BYTES(curve->num_n_bits)); /* tmp = d */

    s[num_n_words - 1] = 0;
    uECC_vli_set(s, p, num_words);
    uECC_vli_modMult(s, tmp, s, curve->n, num_n_words); /* s = r*d */

    bits2int(tmp, message_hash, hash_size, curve);
    uECC_vli_modAdd(s, tmp, s, curve->n, num_n_words); /* s = e + r*d */
    uECC_vli_modMult(s, s, k, curve->n, num_n_words);  /* s = (e + r*d) / k */
    /* A zero s is not a signature: let the caller try another nonce. */
    if (uECC_vli_isZero(s, num_n_words) ||
            uECC_vli_numBits(s, num_n_words) > (bitcount_t)curve->num_bytes * 8) {
        return 0;
    }
    /* Publish neither component until both are valid. */
    vli_to_api(signature, curve->num_bytes, p);
    vli_to_api(signature + curve->num_bytes, curve->num_bytes, s);
    return 1;
}

/* For testing - sign with an explicitly specified k value */
int uECC_sign_with_k(const uint8_t *private_key,
                            const uint8_t *message_hash,
                            unsigned hash_size,
                            const uint8_t *k,
                            uint8_t *signature,
                            uECC_Curve curve) {
    uECC_word_t k2[uECC_MAX_WORDS];
    bits2int_raw(k2, k, BITS_TO_BYTES(curve->num_n_bits), curve, uECC_VLI_NATIVE_LITTLE_ENDIAN);
    return uECC_sign_with_k_internal(private_key, message_hash, hash_size, k2, signature, curve) == 1;
}

int uECC_sign(const uint8_t *private_key,
              const uint8_t *message_hash,
              unsigned hash_size,
              uint8_t *signature,
              uECC_Curve curve) {
    uECC_word_t k[uECC_MAX_WORDS];
    uECC_word_t tries;

    for (tries = 0; tries < uECC_RNG_MAX_TRIES; ++tries) {
        if (!uECC_generate_random_int(k, curve->n, BITS_TO_WORDS(curve->num_n_bits))) {
            return 0;
        }

        {
            int result = uECC_sign_with_k_internal(private_key, message_hash, hash_size, k, signature, curve);
            if (result != 0) {
                return result == 1;
            }
        }
    }
    return 0;
}

/* Compute an HMAC using K as a key (as in RFC 6979). Note that K is always
   the same size as the hash result size. */
uECC_NOINLINE
static void HMAC_init(const uECC_HashContext *hash_context, const uint8_t *K) {
    uint8_t *pad = hash_context->tmp + 2 * hash_context->result_size;
    unsigned i;
    for (i = 0; i < hash_context->result_size; ++i)
        pad[i] = K[i] ^ 0x36;
    for (; i < hash_context->block_size; ++i)
        pad[i] = 0x36;

    hash_context->init_hash(hash_context);
    hash_context->update_hash(hash_context, pad, hash_context->block_size);
}

static void HMAC_update(const uECC_HashContext *hash_context,
                        const uint8_t *message,
                        unsigned message_size) {
    hash_context->update_hash(hash_context, message, message_size);
}

static void HMAC_finish(const uECC_HashContext *hash_context,
                        const uint8_t *K,
                        uint8_t *result) {
    uint8_t *pad = hash_context->tmp + 2 * hash_context->result_size;
    unsigned i;
    for (i = 0; i < hash_context->result_size; ++i)
        pad[i] = K[i] ^ 0x5c;
    for (; i < hash_context->block_size; ++i)
        pad[i] = 0x5c;

    hash_context->finish_hash(hash_context, result);

    hash_context->init_hash(hash_context);
    hash_context->update_hash(hash_context, pad, hash_context->block_size);
    hash_context->update_hash(hash_context, result, hash_context->result_size);
    hash_context->finish_hash(hash_context, result);
}

/* V = HMAC_K(V) */
uECC_NOINLINE
static void update_V(const uECC_HashContext *hash_context, uint8_t *K, uint8_t *V) {
    HMAC_init(hash_context, K);
    HMAC_update(hash_context, V, hash_context->result_size);
    HMAC_finish(hash_context, K, V);
}

static void hmac_seed_V(const uECC_HashContext *hash_context, uint8_t *K, uint8_t *V,
                        const uint8_t *x, const uint8_t *h, unsigned rolen, uint8_t byte) {
    HMAC_init(hash_context, K);
    V[hash_context->result_size] = byte;
    HMAC_update(hash_context, V, hash_context->result_size + 1);
    HMAC_update(hash_context, x, rolen);
    HMAC_update(hash_context, h, rolen);
    HMAC_finish(hash_context, K, K);
    update_V(hash_context, K, V);
}

/* RFC 6979 section 3.2. HMAC input octets and candidate T are always
   big-endian as specified by the RFC, independent of the public API byte order.
   This intentionally changes signatures produced by the former "similar to
   RFC 6979" algorithm (native-word T and unreduced H(m)). */
int uECC_sign_deterministic(const uint8_t *private_key,
                            const uint8_t *message_hash, unsigned hash_size,
                            const uECC_HashContext *hash_context,
                            uint8_t *signature, uECC_Curve curve) {
    uint8_t *K, *V;
    uint8_t x[uECC_MAX_WORDS * uECC_WORD_SIZE];
    uint8_t h[uECC_MAX_WORDS * uECC_WORD_SIZE];
    uint8_t T[uECC_MAX_WORDS * uECC_WORD_SIZE];
    uECC_word_t k[uECC_MAX_WORDS];
    unsigned rolen = BITS_TO_BYTES(curve->num_n_bits);
    uECC_word_t tries;
    unsigned i, filled;

    if (!hash_context || !hash_context->tmp || !hash_context->init_hash ||
            !hash_context->update_hash || !hash_context->finish_hash ||
            !hash_context->result_size || hash_context->result_size > hash_context->block_size) {
        return 0;
    }
    vli_from_api(k, private_key, rolen);
    if (!vli_valid_private(k, curve)) {
        return 0;
    }
    uECC_vli_nativeToBytes(x, rolen, k); /* int2octets(x), including p160's 21st byte */
    bits2int(k, message_hash, hash_size, curve);
    uECC_vli_nativeToBytes(h, rolen, k); /* bits2octets(H(m)) */
    K = hash_context->tmp;
    V = K + hash_context->result_size;
    for (i = 0; i < hash_context->result_size; ++i) {
        V[i] = 0x01;
        K[i] = 0;
    }

    hmac_seed_V(hash_context, K, V, x, h, rolen, 0x00);
    hmac_seed_V(hash_context, K, V, x, h, rolen, 0x01);

    for (tries = 0; tries < uECC_RNG_MAX_TRIES; ++tries) {
        filled = 0;
        while (filled < rolen) {
            update_V(hash_context, K, V);
            for (i = 0; i < hash_context->result_size && filled < rolen; ++i) {
                T[filled++] = V[i];
            }
        }
        bits2int_raw(k, T, rolen, curve, 0);
        {
            int result = uECC_sign_with_k_internal(private_key, message_hash, hash_size, k, signature, curve);
            if (result != 0) {
                return result == 1;
            }
        }
        /* Invalid nonce, zero r/s, or unrepresentable p160 s: RFC retry step. */
        HMAC_init(hash_context, K);
        V[hash_context->result_size] = 0x00;
        HMAC_update(hash_context, V, hash_context->result_size + 1);
        HMAC_finish(hash_context, K, K);
        update_V(hash_context, K, V);
    }
    return 0;
}

/* Public verification helper: signed-digit (NAF) digit of a public scalar u,
   given the low nnw words of 3*u and its scalar high part (0..2):
       digit(i) = bit(3*u, i + 1) - bit(u, i + 1)   in {-1, 0, 1}
   Both operand bits are normalised to 0/1 (uECC_vli_testBit returns a bit mask)
   and the difference is signed on purpose. Bits at or above the nnw-word
   boundary are read from the high part for 3*u and as zero for u: u < n and
   n < 2^num_n_bits <= 2^(nnw * uECC_WORD_BITS) for every supported curve. */
static int vli_naf_digit(const uECC_word_t *u, const uECC_word_t *three_low,
                         uECC_word_t three_high, wordcount_t nnw, bitcount_t i) {
    bitcount_t bit = i + 1;
    int bit_three, bit_u;
    if (bit < nnw * uECC_WORD_BITS) {
        bit_three = !!(uECC_vli_testBit(three_low, bit));
        bit_u = !!(uECC_vli_testBit(u, bit));
    } else {
        bit_three = (int)((three_high >> (bit - nnw * uECC_WORD_BITS)) & 1u);
        bit_u = 0;
    }
    return bit_three - bit_u;
}

/* Final verification predicate for the joint multiplication in uECC_verify:
   does the affine x of the result, reduced modulo the curve order, equal the
   already validated 0 < r < n? Instead of exporting the affine point and
   reducing x mod n, compare the projective X directly:

       X == (r + j*n) * Z^2   (mod p),   for a representative r + j*n < p.

   The infinity check below rejects Z == 0, so Z^2 is invertible mod p and
   this holds exactly when the affine x = X / Z^2 equals r + j*n in the field.
   The affine x is always in [0, p), so each candidate representative
   must itself be < p. Every supported curve has p < 2n (secp160r1 even has
   n > p), so at most j = 0 and j = 1 are reachable; j = 1 additionally needs
   n < p and r + n < p. r is decoded from curve->num_bytes field bytes (and
   validated < n), so it always fits in nw words; when the order needs more
   words than the field (161-bit secp160r1 with 1- or 4-byte words) then n > p
   and the second representative is impossible instead of being truncated.

   scratch supplies 2 * num_words words: the first half receives Z^2 and the
   second the compared product. It must not alias p or r; uECC_verify passes
   its dead public-key buffer. r is advanced in place to r + n when the second
   candidate is probed. */
static int jacobian_x_matches_r(const JacobianPoint *p, uECC_word_t *r,
                                uECC_word_t *scratch, uECC_Curve curve) {
    wordcount_t nw = curve->num_words, nnw = BITS_TO_WORDS(curve->num_n_bits);
    uECC_word_t *z_squared = scratch;
    uECC_word_t *product = scratch + nw;

    if (uECC_vli_isZero(p->z, nw)) {
        return 0;
    }
    /* First representative: r itself, possible only while 0 < r < p. */
    if (uECC_vli_cmp_unsafe(r, curve->p, nw) >= 0) {
        return 0;
    }
    uECC_vli_modSquare_fast(z_squared, p->z, curve);     /* Z^2 mod p */
    uECC_vli_modMult_fast(product, r, z_squared, curve); /* r * Z^2 mod p */
    if (uECC_vli_equal(product, p->x, nw)) {
        return 1;
    }
    /* Second representative r + n: reachable only while the order still fits
       the field width, so n is never added truncated. Curves with n >= p
       (secp160r1) always fail the carry/field check below instead, because
       r + n > p there. */
    if (nnw > nw) {
        return 0;
    }
    /* Reject both storage overflow and a candidate outside the field; a carry
       out of the nw-word add also covers n >= p. */
    if (uECC_vli_add(r, r, curve->n, nw) ||
            uECC_vli_cmp_unsafe(r, curve->p, nw) >= 0) {
        return 0;
    }
    uECC_vli_modMult_fast(product, r, z_squared, curve); /* (r + n) * Z^2 mod p */
    return (int)uECC_vli_equal(product, p->x, nw);
}

int uECC_verify(const uint8_t *public_key, const uint8_t *message_hash,
                unsigned hash_size, const uint8_t *signature, uECC_Curve curve) {
    uECC_word_t u1[uECC_MAX_WORDS], u2[uECC_MAX_WORDS];
    uECC_word_t r[uECC_MAX_WORDS] = {0};
    uECC_word_t pub[uECC_MAX_WORDS * 2];
    JacobianPoint acc, sum, diff;
    /* Storage lifetime: s and inverse are views into the two point containers,
       so the two former scalar arrays no longer exist. They hold s and s^-1
       only until u1/u2 are formed; after that the containers hold G+Q and G-Q
       and finally 3*u1 and 3*u2, i.e. every value that used to live in the
       removed arrays. */
    uECC_word_t *s = sum.z, *inverse = diff.z;
    wordcount_t nw = curve->num_words, nnw = BITS_TO_WORDS(curve->num_n_bits);
    uECC_word_t high1, high2;
    bitcount_t i;

    vli_from_api(pub, public_key, curve->num_bytes);
    vli_from_api(pub + nw, public_key + curve->num_bytes, curve->num_bytes);
    vli_from_api(r, signature, curve->num_bytes);
    /* s lives in sum.z now. vli_from_api clears only the nw field words it
       writes, so the order-padding words are cleared here first: secp160r1
       carries num_n_bits=161 against a 160-bit field, and s must keep the zero
       padding that the former s[uECC_MAX_WORDS] = {0} provided. r keeps its
       own initialiser because it is compared/consumed over nnw words too. */
    uECC_vli_clear(s, nnw);
    vli_from_api(s, signature + curve->num_bytes, curve->num_bytes);
    if (!uECC_valid_point(pub, curve) || !vli_valid_private(r, curve) || !vli_valid_private(s, curve)) {
        return 0;
    }
    uECC_vli_modInv(inverse, s, curve->n, nnw);
    bits2int(u1, message_hash, hash_size, curve);
    uECC_vli_modMult(u1, u1, inverse, curve->n, nnw);
    uECC_vli_modMult(u2, r, inverse, curve->n, nnw);

    /* Signed-digit (NAF) Shamir ladder over the two public scalars. The only
       two combinations a pair of nonzero digits can need are precomputed once
       as G+Q and G-Q and batch-normalised with a single inversion. s and
       inverse (sum.z / diff.z) are dead once u1/u2 exist, so that same storage
       is rebuilt as G+Q / G-Q and then as the low words of 3*u1 and 3*u2: no
       array is added, and the (still untouched) s^-1 products are never
       recomputed. normalize_pair must not take s/inverse as its scratch here,
       because they are its own inputs' Z coordinates; it uses the not yet
       initialised acc coordinates instead. After normalisation the two points
       are canonical affine, so their Z words are pure scalar scratch from then
       on and the ladder reads only their X/Y.
       3*u1, 3*u2, the digits and every branch below are public data, so no
       table is indexed by a secret; the complete public mixed addition still
       handles Q=G, Q=-G, equal points and every intermediate infinity. */
    jacobian_from_affine(&sum, curve->G, 0, curve);
    jacobian_from_affine(&diff, curve->G, 0, curve);
    jacobian_add_mixed_core(&sum, &sum, pub, pub + nw, 0, mixed_public, 0, curve); /* G + Q */
    jacobian_add_mixed_core(&diff, &diff, pub, pub + nw, 0, mixed_public, 1, curve); /* G - Q */
    normalize_pair(&sum, &diff, acc.x, acc.y, curve);

    /* sum.z / diff.z are no longer point coordinates: rebuild them as the low
       nnw words of 3*u1 / 3*u2. The points stay affine; the ladder below reads
       only their X/Y, and the mixed core never touches their Z (qj is 0). */
    high1 = uECC_vli_add(s, u1, u1, nnw);
    high1 += uECC_vli_add(s, s, u1, nnw); /* 2*u1 + u1 = 3*u1, high in 0..2 */
    high2 = uECC_vli_add(inverse, u2, u2, nnw);
    high2 += uECC_vli_add(inverse, inverse, u2, nnw);

    jacobian_clear(&acc, curve);
    for (i = curve->num_n_bits; i >= 0; --i) {
        int d1, d2, neg;
        const uECC_word_t *qx, *qy;
        /* Public doubling: both curve doublings return immediately when the
           internal infinity representation Z=0 is seen, so no dummy point is
           needed and no secret-dependent exceptional case exists here. The
           extra top iteration covers the digits that 3*u carries above
           num_n_bits; it doubles infinity and adds nothing in that case. */
        curve->double_jacobian(acc.x, acc.y, acc.z, curve);
        d1 = vli_naf_digit(u1, s, high1, nnw, i);
        d2 = vli_naf_digit(u2, inverse, high2, nnw, i);
        if (d1 == 0 && d2 == 0) {
            continue;
        }
        if (d1 == 0) {                     /* only Q contributes */
            qx = pub, qy = pub + nw;
            neg = d2 < 0;
        } else if (d2 == 0) {              /* only G contributes */
            qx = curve->G, qy = curve->G + nw;
            neg = d1 < 0;
        } else if ((d1 > 0) == (d2 > 0)) { /* same sign: +-(G+Q) */
            qx = sum.x, qy = sum.y;
            neg = d1 < 0;
        } else {                           /* opposite signs: +-(G-Q) */
            qx = diff.x, qy = diff.y;
            neg = d1 < 0;
        }
        jacobian_add_mixed_core(&acc, &acc, qx, qy, 0, mixed_public,
                                (uECC_word_t)neg, curve);
    }
    /* The public key is dead by now, so its buffer becomes the predicate's
       scratch: no affine export and no modular inversion, just the projective
       x test against the one or two representatives below p. */
    return jacobian_x_matches_r(&acc, r, pub, curve);
}

#if uECC_ENABLE_VLI_API

unsigned uECC_curve_num_words(uECC_Curve curve) {
    return curve->num_words;
}

unsigned uECC_curve_num_bytes(uECC_Curve curve) {
    return curve->num_bytes;
}

unsigned uECC_curve_num_bits(uECC_Curve curve) {
    return curve->num_bytes * 8;
}

unsigned uECC_curve_num_n_words(uECC_Curve curve) {
    return BITS_TO_WORDS(curve->num_n_bits);
}

unsigned uECC_curve_num_n_bytes(uECC_Curve curve) {
    return BITS_TO_BYTES(curve->num_n_bits);
}

unsigned uECC_curve_num_n_bits(uECC_Curve curve) {
    return curve->num_n_bits;
}

const uECC_word_t *uECC_curve_p(uECC_Curve curve) {
    return curve->p;
}

const uECC_word_t *uECC_curve_n(uECC_Curve curve) {
    return curve->n;
}

const uECC_word_t *uECC_curve_G(uECC_Curve curve) {
    return curve->G;
}

const uECC_word_t *uECC_curve_b(uECC_Curve curve) {
    return curve->b;
}

#if uECC_SUPPORT_COMPRESSED_POINT
void uECC_vli_mod_sqrt(uECC_word_t *a, uECC_Curve curve) {
    curve->mod_sqrt(a, curve);
}
#endif

void uECC_vli_mmod_fast(uECC_word_t *result, uECC_word_t *product, uECC_Curve curve) {
#if (uECC_OPTIMIZATION_LEVEL > 0)
    curve->mmod_fast(result, product);
#else
    uECC_vli_mmod(result, product, curve->p, curve->num_words);
#endif
}

void uECC_point_mult(uECC_word_t *result, const uECC_word_t *point,
                     const uECC_word_t *scalar, uECC_Curve curve) {
    /* The VLI API accepts the entire order-sized word array, including 0, n
       and values above n. Multiplication naturally reduces valid subgroup
       points modulo their order, without truncating the scalar's high bits. */
    EccPoint_mult(result, point, scalar, 0,
                  BITS_TO_WORDS(curve->num_n_bits) * uECC_WORD_BITS, mixed_full, curve);
}

#endif /* uECC_ENABLE_VLI_API */
