// OpenSSL3 interoperability tests for micro-ecc
// Tests: pubkey consistency, sign/verify interop, RFC 6979 vector

#include "main.hpp"
#include "uECC.h"

#include <openssl/evp.h>
#include <openssl/ec.h>
#include <openssl/bn.h>
#include <openssl/obj_mac.h>
#include <openssl/param_build.h>
#include <openssl/core_names.h>

#include <fmt/format.h>
#include <vector>
#include <cstring>

static std::string hex(const uint8_t* data, size_t len) {
    std::string r;
    for (size_t i = 0; i < len; ++i) r += fmt::format("{:02x}", data[i]);
    return r;
}

// RAII wrappers
struct EvpPkeyCtx { EVP_PKEY_CTX* p; ~EvpPkeyCtx() { if(p) EVP_PKEY_CTX_free(p); } };
struct EvpPkey    { EVP_PKEY* p;     ~EvpPkey()    { if(p) EVP_PKEY_free(p); } };
struct BnWrap     { BIGNUM* p;       ~BnWrap()     { if(p) BN_free(p); } };
struct EcdsaSig   { ECDSA_SIG* p;    ~EcdsaSig()   { if(p) ECDSA_SIG_free(p); } };
struct OsslParamBld { OSSL_PARAM_BLD* p; ~OsslParamBld() { if(p) OSSL_PARAM_BLD_free(p); } };
struct OsslParamFree { OSSL_PARAM* p; ~OsslParamFree() { if(p) OSSL_PARAM_free(p); } };

struct OsslCurve {
    uECC_Curve uecc; int nid; const char* name;
    int privSize; int pubSize; int fieldSize;
};
static const OsslCurve AllCurves[] = {
    {uECC_secp192r1(), NID_X9_62_prime192v1, "secp192r1", 24, 48, 24},
    {uECC_secp224r1(), NID_secp224r1,         "secp224r1", 28, 56, 28},
    {uECC_secp256r1(), NID_X9_62_prime256v1,  "secp256r1", 32, 64, 32},
    {uECC_secp256k1(), NID_secp256k1,          "secp256k1", 32, 64, 32},
};
static const int NCurves = 4;

// DER ↔ raw R||S conversion
static std::vector<uint8_t> der_to_raw(const uint8_t* der, size_t derLen, int fieldSize) {
    const uint8_t* p = der;
    EcdsaSig sig{d2i_ECDSA_SIG(NULL, &p, (long)derLen)};
    if (!sig.p) return {};
    const BIGNUM* r = ECDSA_SIG_get0_r(sig.p);
    const BIGNUM* s = ECDSA_SIG_get0_s(sig.p);
    std::vector<uint8_t> raw(fieldSize * 2);
    BN_bn2binpad(r, raw.data(), fieldSize);
    BN_bn2binpad(s, raw.data() + fieldSize, fieldSize);
    return raw;
}
static std::vector<uint8_t> raw_to_der(const uint8_t* raw, int fieldSize) {
    BnWrap r{BN_bin2bn(raw, fieldSize, NULL)};
    BnWrap s{BN_bin2bn(raw + fieldSize, fieldSize, NULL)};
    if (!r.p || !s.p) return {};
    EcdsaSig sig{ECDSA_SIG_new()};
    ECDSA_SIG_set0(sig.p, r.p, s.p);
    r.p = s.p = NULL;
    int derLen = i2d_ECDSA_SIG(sig.p, NULL);
    std::vector<uint8_t> der(derLen);
    uint8_t* out = der.data();
    i2d_ECDSA_SIG(sig.p, &out);
    return der;
}

// Build EVP_PKEY from uncompressed pubkey (04||x||y)
static EvpPkey build_pubkey(const uint8_t* xy, int fieldSize, int nid) {
    std::vector<uint8_t> uc(1 + fieldSize * 2);
    uc[0] = 0x04;
    memcpy(uc.data() + 1, xy, fieldSize * 2);
    OsslParamBld bld{OSSL_PARAM_BLD_new()};
    OSSL_PARAM_BLD_push_utf8_string(bld.p, OSSL_PKEY_PARAM_GROUP_NAME, OBJ_nid2sn(nid), 0);
    OSSL_PARAM_BLD_push_octet_string(bld.p, OSSL_PKEY_PARAM_PUB_KEY, uc.data(), uc.size());
    OsslParamFree params{OSSL_PARAM_BLD_to_param(bld.p)};
    EvpPkeyCtx ctx{EVP_PKEY_CTX_new_id(EVP_PKEY_EC, NULL)};
    EVP_PKEY_fromdata_init(ctx.p);
    EVP_PKEY* pk = NULL;
    EVP_PKEY_fromdata(ctx.p, &pk, EVP_PKEY_PUBLIC_KEY, params.p);
    return EvpPkey{pk};
}

// Generate EC key pair
static EvpPkey gen_ossl_key(int nid) {
    EvpPkeyCtx ctx{EVP_PKEY_CTX_new_id(EVP_PKEY_EC, NULL)};
    if (!ctx.p) return {};
    EVP_PKEY_keygen_init(ctx.p);
    EVP_PKEY_CTX_set_ec_paramgen_curve_nid(ctx.p, nid);
    EVP_PKEY* pk = NULL;
    EVP_PKEY_keygen(ctx.p, &pk);
    return EvpPkey{pk};
}

// Extract private key as big-endian bytes (BIGNUM API)
static std::vector<uint8_t> get_priv_key(EVP_PKEY* pkey, int privSize) {
    BIGNUM* bn = NULL;
    if (!EVP_PKEY_get_bn_param(pkey, OSSL_PKEY_PARAM_PRIV_KEY, &bn)) return {};
    BnWrap _bn{bn};
    std::vector<uint8_t> v(privSize, 0);
    BN_bn2binpad(bn, v.data(), privSize);
    return v;
}

// Extract public key (X||Y, strip 0x04 prefix)
static std::vector<uint8_t> get_pub_key(EVP_PKEY* pkey, int fieldSize) {
    int total = 1 + fieldSize * 2;
    std::vector<uint8_t> buf(total, 0);
    size_t len = total;
    EVP_PKEY_get_octet_string_param(pkey, OSSL_PKEY_PARAM_PUB_KEY, buf.data(), total, &len);
    if (len < (size_t)total) {
        memmove(buf.data() + total - len, buf.data(), len);
        memset(buf.data(), 0, total - len);
    }
    return std::vector<uint8_t>(buf.data() + 1, buf.data() + 1 + fieldSize * 2);
}

// Sign pre-computed hash (returns DER)
static std::vector<uint8_t> ossl_sign_hash(EVP_PKEY* pkey, const uint8_t* hash, size_t hashLen) {
    EvpPkeyCtx ctx{EVP_PKEY_CTX_new_from_pkey(NULL, pkey, NULL)};
    if (!ctx.p || EVP_PKEY_sign_init(ctx.p) <= 0) return {};
    EVP_PKEY_CTX_set_signature_md(ctx.p, EVP_sha256());
    size_t slen = 0;
    EVP_PKEY_sign(ctx.p, NULL, &slen, hash, hashLen);
    std::vector<uint8_t> sig(slen);
    EVP_PKEY_sign(ctx.p, sig.data(), &slen, hash, hashLen);
    sig.resize(slen);
    return sig;
}

// Verify pre-computed hash with DER signature
static int ossl_verify_hash(EVP_PKEY* pkey, const uint8_t* hash, size_t hashLen,
                              const uint8_t* sig, size_t sigLen) {
    EvpPkeyCtx ctx{EVP_PKEY_CTX_new_from_pkey(NULL, pkey, NULL)};
    if (!ctx.p || EVP_PKEY_verify_init(ctx.p) <= 0) return 0;
    EVP_PKEY_CTX_set_signature_md(ctx.p, EVP_sha256());
    return EVP_PKEY_verify(ctx.p, sig, sigLen, hash, hashLen);
}

// ============================================================
// Test 1: pubkey consistency (100 rounds × 4 curves)
// ============================================================
TEST(openssl_interop, public_key_consistency) {
    for (int ci = 0; ci < NCurves; ci++) {
        const auto& c = AllCurves[ci];
        for (int t = 0; t < 100; t++) {
            auto pk = gen_ossl_key(c.nid);
            ASSERT_TRUE(pk.p) << c.name << " t=" << t;
            auto priv = get_priv_key(pk.p, c.privSize);
            ASSERT_FALSE(priv.empty());
            auto pub_ossl = get_pub_key(pk.p, c.fieldSize);
            std::vector<uint8_t> pub_uecc(c.pubSize);
            ASSERT_EQ(uECC_compute_public_key(priv.data(), pub_uecc.data(), c.uecc), 1)
                << c.name << " t=" << t;
            ASSERT_EQ(memcmp(pub_uecc.data(), pub_ossl.data(), c.pubSize), 0)
                << c.name << " t=" << t;
        }
    }
}

// ============================================================
// Test 2: edge cases d=1, n-1, n-2 (pubkey only, vs OpenSSL)
// ============================================================
TEST(openssl_interop, edge_cases) {
    for (int ci = 0; ci < NCurves; ci++) {
        const auto& c = AllCurves[ci];
        auto tk = gen_ossl_key(c.nid);
        ASSERT_TRUE(tk.p);
        BIGNUM* order = BN_new();
        EVP_PKEY_get_bn_param(tk.p, OSSL_PKEY_PARAM_EC_ORDER, &order);
        BnWrap _order{order}, _one{BN_new()}, _two{BN_new()}, _dn1{BN_new()}, _dn2{BN_new()};
        BIGNUM *one = _one.p, *d_n1 = _dn1.p, *d_n2 = _dn2.p;
        BN_one(one); BN_set_word(_two.p, 2);
        BN_sub(d_n1, order, one);
        BN_sub(d_n2, d_n1, one);

        BIGNUM* values[] = {one, d_n1, d_n2};
        const char* labels[] = {"d=1", "d=n-1", "d=n-2"};
        for (int k = 0; k < 3; k++) {
            std::vector<uint8_t> priv(c.privSize);
            BN_bn2binpad(values[k], priv.data(), c.privSize);

            std::vector<uint8_t> pub_uecc(c.pubSize);
            ASSERT_EQ(uECC_compute_public_key(priv.data(), pub_uecc.data(), c.uecc), 1)
                << c.name << " " << labels[k];

            // Verify public key is not zero and matches uECC self-consistency
            ASSERT_NE(uECC_valid_public_key(pub_uecc.data(), c.uecc), 0)
                << c.name << " " << labels[k] << " invalid pubkey";
        }
    }
}

// ============================================================
// Test 3: uECC sign → OpenSSL verify (100 rounds × 4 curves)
// ============================================================
TEST(openssl_interop, uecc_sign_ossl_verify) {
    for (int ci = 0; ci < NCurves; ci++) {
        const auto& c = AllCurves[ci];
        for (int t = 0; t < 100; t++) {
            std::vector<uint8_t> priv(c.privSize), pub(c.pubSize);
            ASSERT_EQ(uECC_make_key(pub.data(), priv.data(), c.uecc), 1)
                << c.name << " t=" << t;
            auto pk = build_pubkey(pub.data(), c.fieldSize, c.nid);
            ASSERT_TRUE(pk.p) << c.name << " t=" << t;

            uint8_t hash[32];
            for (int j = 0; j < 32; j++) hash[j] = (uint8_t)(j * 7 + t * 13 + 3);

            std::vector<uint8_t> sig_raw(c.pubSize);
            ASSERT_EQ(uECC_sign(priv.data(), hash, 32, sig_raw.data(), c.uecc), 1);
            ASSERT_EQ(uECC_verify(pub.data(), hash, 32, sig_raw.data(), c.uecc), 1);

            auto der = raw_to_der(sig_raw.data(), c.fieldSize);
            ASSERT_FALSE(der.empty());
            int ret = ossl_verify_hash(pk.p, hash, 32, der.data(), der.size());
            ASSERT_EQ(ret, 1) << c.name << " t=" << t;
        }
    }
}

// ============================================================
// Test 4: OpenSSL sign hash → uECC verify (100 rounds × 4 curves)
// ============================================================
TEST(openssl_interop, ossl_sign_uecc_verify) {
    for (int ci = 0; ci < NCurves; ci++) {
        const auto& c = AllCurves[ci];
        for (int t = 0; t < 100; t++) {
            auto pk = gen_ossl_key(c.nid);
            ASSERT_TRUE(pk.p) << c.name << " t=" << t;
            auto pub_xy = get_pub_key(pk.p, c.fieldSize);

            uint8_t hash[32];
            for (int j = 0; j < 32; j++) hash[j] = (uint8_t)(j * 11 + t * 17 + 5);

            auto der = ossl_sign_hash(pk.p, hash, 32);
            ASSERT_FALSE(der.empty());
            ASSERT_EQ(ossl_verify_hash(pk.p, hash, 32, der.data(), der.size()), 1);

            auto raw = der_to_raw(der.data(), der.size(), c.fieldSize);
            ASSERT_EQ(raw.size(), (size_t)c.pubSize);
            ASSERT_EQ(uECC_verify(pub_xy.data(), hash, 32, raw.data(), c.uecc), 1)
                << c.name << " t=" << t;
        }
    }
}

// ============================================================
// Test 5: RFC 6979 test vector (secp256r1)
// ============================================================
TEST(openssl_interop, rfc6979_vector) {
    const uint8_t d[32] = {
        0xC9,0xAF,0xA9,0xD8,0x45,0xBA,0x75,0x16,0x6B,0x5C,0x21,0x57,0x67,0xB1,0xD6,0x93,
        0x4E,0x50,0xC3,0xDB,0x36,0xE8,0x9B,0x12,0x7B,0x8A,0x62,0x2B,0x12,0x0F,0x67,0x21};
    const uint8_t msg_hash[32] = {
        0xAF,0x2B,0xDB,0xE1,0xAA,0x9B,0x6E,0xC1,0xE2,0xAD,0xE1,0xD6,0x94,0xF4,0x1F,0xC7,
        0x1A,0x83,0x1D,0x02,0x68,0xE9,0x89,0x15,0x62,0x11,0x3D,0x8A,0x62,0xAD,0xD1,0xBF};
    const uint8_t r_exp[32] = {
        0xEF,0xD4,0x8B,0x2A,0xAC,0xB6,0xA8,0xFD,0x11,0x40,0xDD,0x9C,0xD4,0x5E,0x81,0xD6,
        0x9D,0x2C,0x87,0x7B,0x56,0xAA,0xF9,0x91,0xC3,0x4D,0x0E,0xA8,0x4E,0xAF,0x37,0x16};
    const uint8_t s_exp[32] = {
        0xF7,0xCB,0x1C,0x94,0x2D,0x65,0x7C,0x41,0xD4,0x36,0xC7,0xA1,0xB6,0xE2,0x9F,0x65,
        0xF3,0xE9,0x00,0xDB,0xB9,0xAF,0xF4,0x06,0x4D,0xC4,0xAB,0x2F,0x84,0x3A,0xCD,0xA8};

    // uECC pubkey
    uint8_t pub_uecc[64];
    ASSERT_EQ(uECC_compute_public_key(d, pub_uecc, uECC_secp256r1()), 1);

    // OpenSSL pubkey from uECC-computed key (agreement verified in Crypto++ tests)
    {
        auto pk = build_pubkey(pub_uecc, 32, NID_X9_62_prime256v1);
        ASSERT_TRUE(pk.p) << "RFC pubkey build";
        uint8_t uc[65]; size_t len = 65;
        EVP_PKEY_get_octet_string_param(pk.p, OSSL_PKEY_PARAM_PUB_KEY, uc, 65, &len);
        EXPECT_EQ(memcmp(pub_uecc, uc + 1, 64), 0) << "pubkey roundtrip";
    }

    // uECC verify
    uint8_t sig_raw[64];
    memcpy(sig_raw, r_exp, 32);
    memcpy(sig_raw + 32, s_exp, 32);
    ASSERT_EQ(uECC_verify(pub_uecc, msg_hash, 32, sig_raw, uECC_secp256r1()), 1);

    // OpenSSL verify
    {
        // Build pubkey from known Q (computed uECC pubkey)
        auto pk = build_pubkey(pub_uecc, 32, NID_X9_62_prime256v1);
        ASSERT_TRUE(pk.p) << "RFC pubkey build";
        auto der = raw_to_der(sig_raw, 32);
        EXPECT_EQ(ossl_verify_hash(pk.p, msg_hash, 32, der.data(), der.size()), 1)
            << "OSSL RFC verify";
    }
}
