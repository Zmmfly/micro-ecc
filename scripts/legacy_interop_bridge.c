/*
 * Test-only thin interoperability bridge for scripts/test_legacy_interop.py.
 *
 * One copy of this file is compiled into each shared object together with an
 * unmodified copy of exactly one micro-ecc revision (its own uECC.c and its own
 * headers, identical flags on both sides).  It performs no elliptic-curve
 * arithmetic, keeps no RNG state and hides no workarounds: every entry point
 * forwards to that copy's public uECC_* API.  A curve is always resolved from an
 * integer id *inside* the module, so no native curve pointer, limb array or
 * native word ever crosses a library boundary.
 *
 * Object layout: built with -fvisibility=hidden, so all uECC_* symbols stay
 * private and only the lbridge_* functions marked LB are exported; callers load
 * the object with RTLD_LOCAL.  uECC.h is included with angle brackets and the
 * compiler is given -I <own source snapshot> only, so the bridge can never pick
 * up a stray uECC.h from another directory (for example scripts/).  The test RNG
 * itself (a reproducible Python callback) is supplied by the harness through
 * lbridge_set_rng, which only forwards to uECC_set_rng; lbridge_get_rng forwards
 * to uECC_get_rng so the harness can verify per-module RNG isolation.
 */

#include <uECC.h>

#include <stddef.h>
#include <stdint.h>

#ifndef LBRIDGE_IMPL_TAG
#error "LBRIDGE_IMPL_TAG must be defined to a short provenance tag"
#endif
#ifndef uECC_WORD_SIZE
#error "uECC_WORD_SIZE must be defined (1, 4 or 8)"
#endif

#if defined(_WIN32)
#define LB __declspec(dllexport)
#else
#define LB __attribute__((visibility("default")))
#endif

/* Curve lookup stays inside the module; the id is the only thing exchanged. */
static uECC_Curve lb_curve(int cid) {
    switch (cid) {
    case 1: return uECC_secp160r1();
    case 2: return uECC_secp192r1();
    case 3: return uECC_secp224r1();
    case 4: return uECC_secp256r1();
    case 5: return uECC_secp256k1();
    default: return (uECC_Curve)0;
    }
}

/* -------- provenance / ABI metadata -------- */

LB const char *lbridge_impl_tag(void) { return LBRIDGE_IMPL_TAG; }
LB unsigned lbridge_bridge_abi(void) { return 1u; }
LB unsigned lbridge_word_size(void) { return (unsigned)uECC_WORD_SIZE; }
LB unsigned lbridge_native_little_endian(void) { return (unsigned)uECC_VLI_NATIVE_LITTLE_ENDIAN; }
LB unsigned lbridge_platform(void) { return (unsigned)uECC_PLATFORM; }
LB unsigned lbridge_vli_api(void) { return (unsigned)uECC_ENABLE_VLI_API; }
LB unsigned lbridge_support_compressed(void) { return (unsigned)uECC_SUPPORT_COMPRESSED_POINT; }
LB unsigned lbridge_curve_count(void) { return 5u; }
LB unsigned lbridge_hashcontext_sizeof(void) { return (unsigned)sizeof(uECC_HashContext); }

/* field: 0 init_hash, 1 update_hash, 2 finish_hash, 3 block_size, 4 result_size, 5 tmp */
LB unsigned lbridge_hashcontext_offsetof(unsigned field) {
    switch (field) {
    case 0: return (unsigned)offsetof(uECC_HashContext, init_hash);
    case 1: return (unsigned)offsetof(uECC_HashContext, update_hash);
    case 2: return (unsigned)offsetof(uECC_HashContext, finish_hash);
    case 3: return (unsigned)offsetof(uECC_HashContext, block_size);
    case 4: return (unsigned)offsetof(uECC_HashContext, result_size);
    case 5: return (unsigned)offsetof(uECC_HashContext, tmp);
    default: return 0xffffffffu;
    }
}

/* -------- RNG forwarding (the harness owns the callback and its state) -------- */

LB int lbridge_set_rng(uECC_RNG_Function rng) { uECC_set_rng(rng); return 1; }
LB uECC_RNG_Function lbridge_get_rng(void) { return uECC_get_rng(); }

/* -------- sizes -------- */

LB int lbridge_public_key_size(int cid) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_curve_public_key_size(curve) : -1;
}

LB int lbridge_private_key_size(int cid) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_curve_private_key_size(curve) : -1;
}

LB int lbridge_curve_bytes(int cid) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_curve_public_key_size(curve) / 2 : -1;
}

/* -------- public API forwarding -------- */

LB int lbridge_compute_public(int cid, const uint8_t *private_key, uint8_t *public_key) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_compute_public_key(private_key, public_key, curve) : -1;
}

LB int lbridge_make_key(int cid, uint8_t *public_key, uint8_t *private_key) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_make_key(public_key, private_key, curve) : -1;
}

LB int lbridge_shared_secret(int cid, const uint8_t *peer_public, const uint8_t *private_key,
                            uint8_t *secret) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_shared_secret(peer_public, private_key, secret, curve) : -1;
}

LB int lbridge_valid_public_key(int cid, const uint8_t *public_key) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_valid_public_key(public_key, curve) : -1;
}

LB int lbridge_sign(int cid, const uint8_t *private_key, const uint8_t *message_hash,
                    unsigned hash_size, uint8_t *signature) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_sign(private_key, message_hash, hash_size, signature, curve) : -1;
}

LB int lbridge_sign_deterministic(int cid, const uint8_t *private_key,
                                  const uint8_t *message_hash, unsigned hash_size,
                                  const uECC_HashContext *hash_context, uint8_t *signature) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_sign_deterministic(private_key, message_hash, hash_size, hash_context,
                                           signature, curve) : -1;
}

LB int lbridge_verify(int cid, const uint8_t *public_key, const uint8_t *message_hash,
                      unsigned hash_size, const uint8_t *signature) {
    uECC_Curve curve = lb_curve(cid);
    return curve ? uECC_verify(public_key, message_hash, hash_size, signature, curve) : -1;
}

LB void lbridge_compress(int cid, const uint8_t *public_key, uint8_t *compressed) {
    uECC_Curve curve = lb_curve(cid);
    if (curve) { uECC_compress(public_key, compressed, curve); }
}

LB void lbridge_decompress(int cid, const uint8_t *compressed, uint8_t *public_key) {
    uECC_Curve curve = lb_curve(cid);
    if (curve) { uECC_decompress(compressed, public_key, curve); }
}
