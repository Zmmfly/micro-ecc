#include "main.hpp"
#include "uECC.h"
#include "uECC_vli.h"

#include <cryptopp/eccrypto.h>
#include <cryptopp/hmac.h>
#include <cryptopp/integer.h>
#include <cryptopp/nbtheory.h>
#include <cryptopp/oids.h>
#include <cryptopp/sha.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <initializer_list>
#include <string>
#include <utility>
#include <vector>

#if !uECC_ENABLE_VLI_API
#error "edge_cases.cc requires uECC_ENABLE_VLI_API=1 for both uECC.c and this test"
#endif

extern "C" int uECC_sign_with_k(const uint8_t *private_key,
                                  const uint8_t *message_hash,
                                  unsigned hash_size,
                                  const uint8_t *k,
                                  uint8_t *signature,
                                  uECC_Curve curve);

namespace {

using CryptoPP::ASN1::secp160r1;
using CryptoPP::ASN1::secp192r1;
using CryptoPP::ASN1::secp224r1;
using CryptoPP::ASN1::secp256k1;
using CryptoPP::ASN1::secp256r1;
using CryptoPP::DL_GroupParameters_EC;
using CryptoPP::ECP;
using CryptoPP::Integer;
using CryptoPP::OID;
using CryptoPP::SHA256;

struct CurveCase {
    const char *name;
    uECC_Curve curve;
    OID oid;
    // The curve's order is larger than its field (secp160r1) and the field
    // element x = 0 is on the curve, i.e. b is a quadratic residue mod p. In
    // the supported set that holds for secp192r1 and secp256r1 only, so the
    // r + n == p boundary is testable there and nowhere else.
    bool x0_false_match_applicable;
};

std::vector<CurveCase> EnabledCurves() {
    std::vector<CurveCase> curves;
#if uECC_SUPPORTS_secp160r1
    curves.push_back({"secp160r1", uECC_secp160r1(), secp160r1(), false});
#endif
#if uECC_SUPPORTS_secp192r1
    curves.push_back({"secp192r1", uECC_secp192r1(), secp192r1(), true});
#endif
#if uECC_SUPPORTS_secp224r1
    curves.push_back({"secp224r1", uECC_secp224r1(), secp224r1(), false});
#endif
#if uECC_SUPPORTS_secp256r1
    curves.push_back({"secp256r1", uECC_secp256r1(), secp256r1(), true});
#endif
#if uECC_SUPPORTS_secp256k1
    curves.push_back({"secp256k1", uECC_secp256k1(), secp256k1(), false});
#endif
    return curves;
}

std::vector<uint8_t> Encode(const Integer &value, size_t size) {
    std::vector<uint8_t> bytes(size);
    value.Encode(bytes.data(), bytes.size());
    return bytes;
}

std::vector<uint8_t> ApiComponent(std::vector<uint8_t> canonical_big_endian) {
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    std::reverse(canonical_big_endian.begin(), canonical_big_endian.end());
#endif
    return canonical_big_endian;
}

std::vector<uint8_t> ApiInteger(const Integer &value, size_t size) {
    return ApiComponent(Encode(value, size));
}

Integer Decode(const uint8_t *bytes, size_t size) {
    Integer value;
    value.Decode(bytes, size, Integer::UNSIGNED);
    return value;
}

Integer Decode(const std::vector<uint8_t> &bytes) {
    return Decode(bytes.data(), bytes.size());
}

Integer DecodeApiComponent(const uint8_t *bytes, size_t size) {
    std::vector<uint8_t> canonical(bytes, bytes + size);
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    std::reverse(canonical.begin(), canonical.end());
#endif
    return Decode(canonical);
}

std::vector<uint8_t> Hex(const char *text) {
    const size_t length = std::strlen(text);
    EXPECT_EQ(length % 2, 0u);
    std::vector<uint8_t> bytes(length / 2);
    auto nibble = [](char c) -> uint8_t {
        if (c >= '0' && c <= '9') {
            return static_cast<uint8_t>(c - '0');
        }
        if (c >= 'a' && c <= 'f') {
            return static_cast<uint8_t>(c - 'a' + 10);
        }
        if (c >= 'A' && c <= 'F') {
            return static_cast<uint8_t>(c - 'A' + 10);
        }
        ADD_FAILURE() << "invalid hex digit: " << c;
        return 0;
    };
    for (size_t i = 0; i < bytes.size(); ++i) {
        bytes[i] = static_cast<uint8_t>((nibble(text[2 * i]) << 4) |
                                        nibble(text[2 * i + 1]));
    }
    return bytes;
}

// uECC_sign_with_k applies bits2int to its nonce argument. For a non-byte-aligned
// order (secp160r1 has 161 order bits), an integer therefore has to be encoded as
// a left-aligned bit string to request that exact nonce from this test-only API.
std::vector<uint8_t> EncodeBits2IntInput(const Integer &value,
                                         unsigned bit_count,
                                         size_t byte_count) {
    const unsigned padding = static_cast<unsigned>(byte_count * 8) - bit_count;
    return ApiComponent(Encode(value << padding, byte_count));
}

std::vector<uint8_t> PublicKeyBytes(const ECP::Point &point, size_t field_bytes) {
    std::vector<uint8_t> result(2 * field_bytes);
    point.x.Encode(result.data(), field_bytes);
    point.y.Encode(result.data() + field_bytes, field_bytes);
    return result;
}

std::vector<uint8_t> ApiPublicKeyBytes(const ECP::Point &point, size_t field_bytes) {
    std::vector<uint8_t> result = PublicKeyBytes(point, field_bytes);
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    std::reverse(result.begin(), result.begin() + field_bytes);
    std::reverse(result.begin() + field_bytes, result.end());
#endif
    return result;
}

struct ReferenceSignature {
    Integer r;
    Integer s;
};

ReferenceSignature CryptoPPSignature(const DL_GroupParameters_EC<ECP> &params,
                                     const Integer &d,
                                     const Integer &e,
                                     const Integer &k) {
    const Integer n = params.GetSubgroupOrder();
    const ECP::Point R = params.ExponentiateBase(k);
    const Integer r = R.x % n;
    const Integer s = a_times_b_mod_c(k.InverseMod(n),
                                      (e + a_times_b_mod_c(r, d, n)) % n,
                                      n);
    return {r, s};
}

bool CryptoPPVerify(const DL_GroupParameters_EC<ECP> &params,
                    const ECP::Point &public_key,
                    const Integer &e,
                    const ReferenceSignature &signature) {
    const Integer n = params.GetSubgroupOrder();
    if (signature.r <= Integer::Zero() || signature.r >= n ||
        signature.s <= Integer::Zero() || signature.s >= n) {
        return false;
    }
    const Integer w = signature.s.InverseMod(n);
    const ECP::Point point = params.CascadeExponentiate(
        params.GetSubgroupGenerator(), a_times_b_mod_c(e, w, n),
        public_key, a_times_b_mod_c(signature.r, w, n));
    return !point.identity && point.x % n == signature.r;
}

std::vector<uint8_t> RawSignature(const ReferenceSignature &signature,
                                  size_t field_bytes) {
    std::vector<uint8_t> result(2 * field_bytes);
    signature.r.Encode(result.data(), field_bytes);
    signature.s.Encode(result.data() + field_bytes, field_bytes);
#if uECC_VLI_NATIVE_LITTLE_ENDIAN
    std::reverse(result.begin(), result.begin() + field_bytes);
    std::reverse(result.begin() + field_bytes, result.end());
#endif
    return result;
}

std::vector<uECC_word_t> NativeScalar(const Integer &value, uECC_Curve curve) {
    const unsigned word_count = uECC_curve_num_n_words(curve);
    const unsigned byte_count = word_count * sizeof(uECC_word_t);
    std::vector<uECC_word_t> result(word_count);
    const std::vector<uint8_t> bytes = Encode(value, byte_count);
    uECC_vli_bytesToNative(result.data(), bytes.data(), bytes.size());
    return result;
}

// Inverse of the full-width helper above: rebuild the integer from a native VLI.
Integer DecodeNativeVli(const uECC_word_t *words, unsigned word_count) {
    const unsigned byte_count = word_count * sizeof(uECC_word_t);
    std::vector<uint8_t> canonical(byte_count);
    uECC_vli_nativeToBytes(canonical.data(), static_cast<int>(byte_count), words);
    return Decode(canonical);
}

std::vector<uint8_t> NativePointBytes(const uECC_word_t *point,
                                      uECC_Curve curve) {
    const unsigned word_count = uECC_curve_num_words(curve);
    const unsigned field_bytes = uECC_curve_num_bytes(curve);
    std::vector<uint8_t> result(2 * field_bytes);
    uECC_vli_nativeToBytes(result.data(), field_bytes, point);
    uECC_vli_nativeToBytes(result.data() + field_bytes, field_bytes,
                           point + word_count);
    return result;
}

bool IsNativeInfinity(const uECC_word_t *point, uECC_Curve curve) {
    return std::all_of(point, point + 2 * uECC_curve_num_words(curve),
                       [](uECC_word_t word) { return word == 0; });
}

class ScopedRng {
public:
    explicit ScopedRng(uECC_RNG_Function replacement)
        : saved_(uECC_get_rng()) {
        uECC_set_rng(replacement);
    }

    ~ScopedRng() {
        uECC_set_rng(saved_);
    }

    ScopedRng(const ScopedRng &) = delete;
    ScopedRng &operator=(const ScopedRng &) = delete;

private:
    uECC_RNG_Function saved_;
};

int FailingRng(uint8_t *, unsigned) {
    return 0;
}

struct CryptoPPSha256Context {
    uECC_HashContext uecc;
    SHA256 hash;
    std::array<uint8_t, 2 * SHA256::DIGESTSIZE + SHA256::BLOCKSIZE> tmp;

    CryptoPPSha256Context()
        : uecc{&Init, &Update, &Finish, SHA256::BLOCKSIZE,
               SHA256::DIGESTSIZE, tmp.data()} {}

    static CryptoPPSha256Context *Self(const uECC_HashContext *base) {
        return const_cast<CryptoPPSha256Context *>(
            reinterpret_cast<const CryptoPPSha256Context *>(base));
    }

    static void Init(const uECC_HashContext *base) {
        Self(base)->hash.Restart();
    }

    static void Update(const uECC_HashContext *base,
                       const uint8_t *data,
                       unsigned size) {
        Self(base)->hash.Update(data, size);
    }

    static void Finish(const uECC_HashContext *base, uint8_t *result) {
        Self(base)->hash.Final(result);
    }
};

Integer FindEncodableMessageRepresentative(
    const DL_GroupParameters_EC<ECP> &params,
    const Integer &d,
    const Integer &k,
    size_t signature_component_bytes) {
    const Integer limit = Integer::Power2(static_cast<unsigned>(8 * signature_component_bytes));
    for (unsigned candidate = 1; candidate < 4096; ++candidate) {
        const ReferenceSignature signature =
            CryptoPPSignature(params, d, Integer(candidate), k);
        if (signature.s > Integer::Zero() && signature.s < limit) {
            return Integer(candidate);
        }
    }
    ADD_FAILURE() << "could not find an encodable message representative";
    return Integer::One();
}

Integer Bits2IntCanonical(const std::vector<uint8_t> &bits, unsigned qlen) {
    const size_t take = std::min(bits.size(), static_cast<size_t>((qlen + 7) / 8));
    Integer value = Decode(bits.data(), take);
    if (take * 8 > qlen) {
        value >>= static_cast<unsigned>(take * 8 - qlen);
    }
    return value;
}

std::vector<uint8_t> HmacSha256(const std::vector<uint8_t> &key,
                                const std::vector<uint8_t> &data) {
    CryptoPP::HMAC<SHA256> hmac(key.data(), key.size());
    std::vector<uint8_t> result(SHA256::DIGESTSIZE);
    hmac.CalculateDigest(result.data(), data.data(), data.size());
    return result;
}

void Append(std::vector<uint8_t> &destination,
            const std::vector<uint8_t> &source) {
    destination.insert(destination.end(), source.begin(), source.end());
}

// Alternating bit patterns over bits [0, order_bits - 2]. The top order bit
// stays zero, so the value is below 2^(order_bits - 1) < n for every curve.
// This pins the odd 161-bit secp160r1 order with a zero high bit; the low bit
// of the pattern is 1 when ones_on_even_bits is true and 0 otherwise.
Integer AlternatingBitPattern(unsigned order_bits, bool ones_on_even_bits) {
    Integer value = Integer::Zero();
    for (unsigned bit = 0; bit + 1 < order_bits; ++bit) {
        if (((bit % 2) == 0) == ones_on_even_bits) {
            value += Integer::Power2(bit);
        }
    }
    return value;
}

class Rfc6979Sha256 {
public:
    Rfc6979Sha256(const Integer &private_key,
                  const std::vector<uint8_t> &message_hash,
                  const Integer &order,
                  unsigned order_bits)
        : order_(order), order_bits_(order_bits),
          order_bytes_((order_bits + 7) / 8),
          K_(SHA256::DIGESTSIZE, 0x00), V_(SHA256::DIGESTSIZE, 0x01) {
        const std::vector<uint8_t> x = Encode(private_key, order_bytes_);
        Integer z = Bits2IntCanonical(message_hash, order_bits_);
        if (z >= order_) {
            z -= order_;
        }
        const std::vector<uint8_t> h1 = Encode(z, order_bytes_);

        std::vector<uint8_t> seed = V_;
        seed.push_back(0x00);
        Append(seed, x);
        Append(seed, h1);
        K_ = HmacSha256(K_, seed);
        V_ = HmacSha256(K_, V_);

        seed = V_;
        seed.push_back(0x01);
        Append(seed, x);
        Append(seed, h1);
        K_ = HmacSha256(K_, seed);
        V_ = HmacSha256(K_, V_);
    }

    Integer NextCandidate() {
        for (;;) {
            std::vector<uint8_t> T;
            while (T.size() < order_bytes_) {
                V_ = HmacSha256(K_, V_);
                Append(T, V_);
            }
            T.resize(order_bytes_);
            const Integer candidate = Bits2IntCanonical(T, order_bits_);
            if (candidate > Integer::Zero() && candidate < order_) {
                return candidate;
            }
            RejectCandidate();
        }
    }

    void RejectCandidate() {
        std::vector<uint8_t> data = V_;
        data.push_back(0x00);
        K_ = HmacSha256(K_, data);
        V_ = HmacSha256(K_, V_);
    }

private:
    Integer order_;
    unsigned order_bits_;
    size_t order_bytes_;
    std::vector<uint8_t> K_;
    std::vector<uint8_t> V_;
};

ReferenceSignature Rfc6979Reference(
    const DL_GroupParameters_EC<ECP> &params,
    const Integer &private_key,
    const std::vector<uint8_t> &canonical_hash,
    unsigned order_bits,
    size_t signature_component_bytes) {
    const Integer n = params.GetSubgroupOrder();
    const Integer e = Bits2IntCanonical(canonical_hash, order_bits) % n;
    const Integer component_limit = Integer::Power2(
        static_cast<unsigned>(8 * signature_component_bytes));
    Rfc6979Sha256 generator(private_key, canonical_hash, n, order_bits);
    for (unsigned tries = 0; tries < 64; ++tries) {
        const Integer k = generator.NextCandidate();
        const ReferenceSignature signature =
            CryptoPPSignature(params, private_key, e, k);
        if (signature.r > Integer::Zero() && signature.s > Integer::Zero() &&
            signature.r < component_limit && signature.s < component_limit) {
            return signature;
        }
        generator.RejectCandidate();
    }
    ADD_FAILURE() << "RFC 6979 reference exhausted retries";
    return {Integer::One(), Integer::One()};
}

class CanaryBuffer {
public:
    explicit CanaryBuffer(size_t payload_size, uint8_t fill = 0xA5)
        : storage_(payload_size + 48, kCanary), payload_size_(payload_size) {
        offset_ = 16;
        if (alignof(uECC_word_t) > 1) {
            while ((reinterpret_cast<uintptr_t>(storage_.data() + offset_) %
                    alignof(uECC_word_t)) == 0) {
                ++offset_;
            }
        }
        std::fill(data(), data() + payload_size_, fill);
    }

    uint8_t *data() { return storage_.data() + offset_; }
    const uint8_t *data() const { return storage_.data() + offset_; }
    size_t size() const { return payload_size_; }

    void Assign(const std::vector<uint8_t> &value) {
        ASSERT_EQ(value.size(), payload_size_);
        std::copy(value.begin(), value.end(), data());
    }

    std::vector<uint8_t> Payload() const {
        return std::vector<uint8_t>(data(), data() + payload_size_);
    }

    void ExpectCanaries() const {
        for (size_t i = 0; i < offset_; ++i) {
            EXPECT_EQ(storage_[i], kCanary) << "prefix offset=" << i;
        }
        for (size_t i = offset_ + payload_size_; i < storage_.size(); ++i) {
            EXPECT_EQ(storage_[i], kCanary) << "suffix offset=" << i;
        }
    }

private:
    static constexpr uint8_t kCanary = 0xD3;
    std::vector<uint8_t> storage_;
    size_t payload_size_;
    size_t offset_ = 0;
};

int OneRng(uint8_t *destination, unsigned size) {
    // RNG fills the internal native word array, not the public API encoding.
    const uECC_word_t one = 1;
    std::memset(destination, 0, size);
    std::memcpy(destination, &one, std::min<size_t>(size, sizeof(one)));
    return 1;
}

int SevenRng(uint8_t *destination, unsigned size) {
    // Non-unit projective Z for the secret-scalar path. This is a deterministic
    // test callback, not an entropy source.
    const uECC_word_t seven = 7;
    std::memset(destination, 0, size);
    std::memcpy(destination, &seven, std::min<size_t>(size, sizeof(seven)));
    return 1;
}

// A native-word p-1 coordinate blinding value, configured per test curve.
// This is only for the public-key/ECDH fixture, not a signing nonce source.
std::vector<uint8_t> g_prime_minus_one_rng_bytes;
int PrimeMinusOneRng(uint8_t *destination, unsigned size) {
    if (size != g_prime_minus_one_rng_bytes.size()) {
        return 0;
    }
    std::memcpy(destination, g_prime_minus_one_rng_bytes.data(), size);
    return 1;
}

unsigned g_fail_once_rng_calls = 0;
unsigned g_fail_once_rng_failure_call = 1;

int FailOnceThenOneRng(uint8_t *destination, unsigned size) {
    ++g_fail_once_rng_calls;
    if (g_fail_once_rng_calls == g_fail_once_rng_failure_call) {
        return 0;
    }
    return OneRng(destination, size);
}

std::vector<uECC_word_t> NativePoint(const ECP::Point &point, uECC_Curve curve) {
    const unsigned words = uECC_curve_num_words(curve);
    const unsigned bytes = uECC_curve_num_bytes(curve);
    const std::vector<uint8_t> canonical = PublicKeyBytes(point, bytes);
    std::vector<uECC_word_t> result(2 * words);
    uECC_vli_bytesToNative(result.data(), canonical.data(), bytes);
    uECC_vli_bytesToNative(result.data() + words, canonical.data() + bytes, bytes);
    return result;
}

// Builds the curve point with a prescribed x coordinate using Crypto++
// number theory only (Jacobi symbol + ModularSquareRoot) and verifies the
// result on the curve. Returns false when x is out of range or the right-hand
// side is not a quadratic residue, so callers can treat "no such point"
// explicitly. This reaches field boundaries (x >= n, x = p - 1) that repeated
// base-point multiplication would only hit with negligible probability.
bool TryCurvePointAtX(const DL_GroupParameters_EC<ECP> &params,
                      const Integer &x,
                      bool odd_y,
                      ECP::Point *out) {
    const ECP &ec = params.GetCurve();
    const Integer p = ec.FieldSize();
    if (x < Integer::Zero() || x >= p) {
        return false;
    }
    Integer rhs = a_times_b_mod_c(a_times_b_mod_c(x, x, p), x, p);
    rhs = (a_times_b_mod_c(ec.GetA(), x, p) + rhs + ec.GetB()) % p;
    if (rhs < Integer::Zero()) {
        rhs += p;
    }
    Integer y;
    if (rhs == Integer::Zero()) {
        y = Integer::Zero();
    } else {
        if (CryptoPP::Jacobi(rhs, p) != 1) {
            return false;
        }
        y = CryptoPP::ModularSquareRoot(rhs, p);
    }
    if (y.IsOdd() != odd_y) {
        y = p - y;
    }
    if (a_times_b_mod_c(y, y, p) != rhs) {
        return false;
    }
    *out = ECP::Point(x, y);
    return !out->identity && ec.VerifyPoint(*out);
}

}  // namespace

TEST(EdgeCases, Secp256r1GeneratorAndNegativeGeneratorVerifyK7E1) {
#if uECC_SUPPORTS_secp256r1
    DL_GroupParameters_EC<ECP> params;
    params.Initialize(secp256r1());
    const Integer n = params.GetSubgroupOrder();
    const Integer e = Integer::One();
    const Integer k(7);
    const size_t field_bytes = uECC_curve_num_bytes(uECC_secp256r1());
    const size_t hash_bytes = uECC_curve_num_n_bytes(uECC_secp256r1());
    const std::vector<uint8_t> hash =
        EncodeBits2IntInput(e, uECC_curve_num_n_bits(uECC_secp256r1()), hash_bytes);

    for (const auto &entry : std::vector<std::pair<const char *, Integer>>{
             {"Q=G", Integer::One()}, {"Q=-G", n - 1}}) {
        const ECP::Point public_point = params.ExponentiateBase(entry.second);
        ReferenceSignature signature =
            CryptoPPSignature(params, entry.second, e, k);
        ASSERT_TRUE(CryptoPPVerify(params, public_point, e, signature)) << entry.first;
        if (signature.s > n / 2) {
            signature.s = n - signature.s;
        }
        ASSERT_TRUE(CryptoPPVerify(params, public_point, e, signature)) << entry.first;

        const std::vector<uint8_t> public_key =
            ApiPublicKeyBytes(public_point, field_bytes);
        const std::vector<uint8_t> raw = RawSignature(signature, field_bytes);
        EXPECT_EQ(uECC_verify(public_key.data(), hash.data(), hash.size(), raw.data(),
                              uECC_secp256r1()),
                  1)
            << entry.first;
    }
#else
    GTEST_SKIP() << "secp256r1 is disabled";
#endif
}

TEST(EdgeCases, SecretMultiplicationWithPrimeMinusOneProjectiveZMatchesCryptoPP) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned words = uECC_curve_num_words(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const auto canonical_z = Encode(params.GetCurve().FieldSize() - 1,
                                        words * sizeof(uECC_word_t));
        std::vector<uECC_word_t> z(words);
        uECC_vli_bytesToNative(z.data(), canonical_z.data(), canonical_z.size());
        g_prime_minus_one_rng_bytes.resize(words * sizeof(uECC_word_t));
        std::memcpy(g_prime_minus_one_rng_bytes.data(), z.data(),
                    g_prime_minus_one_rng_bytes.size());
        ScopedRng fixed_rng(&PrimeMinusOneRng);

        for (const Integer &k : std::vector<Integer>{
                 Integer(2), Integer(7), Integer(14), n - 14, n - 1}) {
            const auto private_key = ApiInteger(k, order_bytes);
            std::vector<uint8_t> public_key(2 * field_bytes), secret(field_bytes);
            ASSERT_EQ(uECC_compute_public_key(private_key.data(), public_key.data(),
                                              curve_case.curve), 1);
            EXPECT_EQ(public_key, ApiPublicKeyBytes(params.ExponentiateBase(k), field_bytes));
            for (const auto &peer : {params.GetSubgroupGenerator(),
                                    params.GetCurve().Inverse(params.GetSubgroupGenerator())}) {
                const auto peer_key = ApiPublicKeyBytes(peer, field_bytes);
                ASSERT_EQ(uECC_shared_secret(peer_key.data(), private_key.data(),
                                             secret.data(), curve_case.curve), 1);
                EXPECT_EQ(secret, ApiInteger(params.GetCurve().Multiply(k, peer).x,
                                             field_bytes));
            }
        }
    }
}

// OPT11's p-Y negations require finite points on an odd-order, cofactor-one
// curve; Y=0 is not such a point. Pin the domain using the independent curve
// parameters and ensure invalid zero/noncanonical Y never reaches that path.
// The fixed-window tests below exercise the top digit for every supported order;
// keep their public bit-length bound explicit for the reciprocal window count.
TEST(EdgeCases, FiniteNegationDomainRejectsZeroAndNoncanonicalY) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        ScopedRng fixed_rng(&SevenRng);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const Integer p = params.GetCurve().FieldSize();
        const auto &generator = params.GetSubgroupGenerator();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        ASSERT_EQ(params.GetCofactor(), Integer::One());
        ASSERT_TRUE(n.IsOdd());
        ASSERT_EQ(n.BitCount(), order_bits);
        ASSERT_LE(order_bits, 256u);
        ASSERT_NE(generator.y, Integer::Zero());

        const Integer e = Integer::One();
        const auto hash = EncodeBits2IntInput(e, order_bits, order_bytes);
        auto signature = CryptoPPSignature(params, Integer::One(), e, Integer(7));
        if (signature.s > n / 2) {
            signature.s = n - signature.s;
        }
        ASSERT_TRUE(CryptoPPVerify(params, generator, e, signature));
        const auto raw = RawSignature(signature, field_bytes);
        const auto private_key = ApiInteger(Integer::One(), order_bytes);
        const auto valid_public = ApiPublicKeyBytes(generator, field_bytes);
        ASSERT_EQ(uECC_verify(valid_public.data(), hash.data(), hash.size(),
                              raw.data(), curve_case.curve), 1);

        for (const Integer &bad_y : {Integer::Zero(), p, p + 1}) {
            const ECP::Point invalid(generator.x, bad_y);
            ASSERT_FALSE(params.GetCurve().VerifyPoint(invalid));
            CanaryBuffer public_key(2 * field_bytes);
            public_key.Assign(ApiPublicKeyBytes(invalid, field_bytes));
            CanaryBuffer secret(field_bytes);
            EXPECT_EQ(uECC_valid_public_key(public_key.data(), curve_case.curve), 0);
            EXPECT_EQ(uECC_verify(public_key.data(), hash.data(), hash.size(),
                                  raw.data(), curve_case.curve), 0);
            EXPECT_EQ(uECC_shared_secret(public_key.data(), private_key.data(),
                                         secret.data(), curve_case.curve), 0);
            public_key.ExpectCanaries();
            secret.ExpectCanaries();
        }
    }
}

TEST(EdgeCases, ExternalCryptoPPSignaturesCoverExtremeKeysAndNonces) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const std::array<Integer, 3> private_keys = {
            Integer::One(), n - 1, n - 2};
        const std::array<Integer, 5> nonces = {
            Integer::One(), Integer(2), Integer(7), n - 2, n - 1};

        for (size_t di = 0; di < private_keys.size(); ++di) {
            const Integer &d = private_keys[di];
            const ECP::Point public_point = params.ExponentiateBase(d);
            const std::vector<uint8_t> public_key =
                ApiPublicKeyBytes(public_point, field_bytes);
            ASSERT_EQ(uECC_valid_public_key(public_key.data(), curve_case.curve), 1)
                << "d index=" << di;

            for (size_t ki = 0; ki < nonces.size(); ++ki) {
                const Integer e(static_cast<unsigned long>(1 + di * 17 + ki * 29));
                ReferenceSignature signature =
                    CryptoPPSignature(params, d, e, nonces[ki]);
                ASSERT_NE(signature.r, Integer::Zero()) << "k index=" << ki;
                ASSERT_NE(signature.s, Integer::Zero()) << "k index=" << ki;
                if (signature.s > n / 2) {
                    signature.s = n - signature.s;
                }
                ASSERT_TRUE(CryptoPPVerify(params, public_point, e, signature))
                    << "d index=" << di << " k index=" << ki;

                const std::vector<uint8_t> hash =
                    EncodeBits2IntInput(e, order_bits, order_bytes);
                const std::vector<uint8_t> raw =
                    RawSignature(signature, field_bytes);
                EXPECT_EQ(uECC_verify(public_key.data(), hash.data(), hash.size(),
                                      raw.data(), curve_case.curve),
                          1)
                    << "d index=" << di << " k index=" << ki;
            }
        }
    }
}

TEST(EdgeCases, VliReductionAcrossProductHalvesMatchesCryptoPP) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        for (bool use_order : {false, true}) {
            SCOPED_TRACE(use_order ? "order modulus" : "field modulus");
            const unsigned words = use_order ? uECC_curve_num_n_words(curve_case.curve)
                                             : uECC_curve_num_words(curve_case.curve);
            const uECC_word_t *mod = use_order ? uECC_curve_n(curve_case.curve)
                                               : uECC_curve_p(curve_case.curve);
            const Integer modulus = use_order ? params.GetSubgroupOrder()
                                               : params.GetCurve().FieldSize();
            const unsigned half_bits = words * sizeof(uECC_word_t) * 8;
            const Integer half = Integer::Power2(half_bits);
            const Integer limit = Integer::Power2(2 * half_bits);
            ASSERT_EQ(DecodeNativeVli(mod, words), modulus);
            const std::vector<Integer> products = {
                Integer::Zero(), Integer::One(), modulus - 1, modulus, modulus + 1,
                half - 1, half, half + 1, half + modulus - 1,
                limit / 2, limit - 1, modulus * modulus - 1};
            for (size_t i = 0; i < products.size(); ++i) {
                SCOPED_TRACE(i);
                ASSERT_GE(products[i], Integer::Zero());
                ASSERT_LT(products[i], limit);
                const auto bytes = Encode(products[i], 2 * words * sizeof(uECC_word_t));
                const uECC_word_t canary = static_cast<uECC_word_t>(0xA5);
                std::vector<uECC_word_t> product(2 * words + 2, canary);
                std::vector<uECC_word_t> result(words + 2, canary);
                uECC_vli_bytesToNative(product.data() + 1, bytes.data(), bytes.size());
                uECC_vli_mmod(result.data() + 1, product.data() + 1, mod, words);
                EXPECT_EQ(DecodeNativeVli(result.data() + 1, words), products[i] % modulus);
                EXPECT_EQ(product.front(), canary);
                EXPECT_EQ(product.back(), canary);
                EXPECT_EQ(result.front(), canary);
                EXPECT_EQ(result.back(), canary);
            }
        }
    }
}

TEST(EdgeCases, VliPointMultiplicationBoundariesAndInPlaceAliasMatchCryptoPP) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned point_words = 2 * uECC_curve_num_words(curve_case.curve);
        const unsigned scalar_bits =
            uECC_curve_num_n_words(curve_case.curve) * sizeof(uECC_word_t) * 8;
        const Integer storage_limit = Integer::Power2(scalar_bits);
        std::vector<std::pair<const char *, Integer>> scalars = {
            {"0", Integer::Zero()},
            {"1", Integer::One()},
            {"2", Integer::Two()},
            {"n-2", n - 2},
            {"n-1", n - 1},
            {"n", n},
            {"n+1", n + 1},
            {"n+2", n + 2},
            {"storage-high-bit", Integer::Power2(scalar_bits - 1)},
            {"storage-max", storage_limit - 1},
        };
        for (const auto &extra : std::vector<std::pair<const char *, Integer>>{
                 {"2n-1", 2 * n - 1}, {"2n", 2 * n}, {"2n+1", 2 * n + 1},
                 {"4n+2", 4 * n + 2}}) {
            if (extra.second < storage_limit) {
                scalars.push_back(extra);
            }
        }

        for (const auto &entry : scalars) {
            SCOPED_TRACE(entry.first);
            const std::vector<uECC_word_t> scalar =
                NativeScalar(entry.second, curve_case.curve);
            const Integer reduced = entry.second % n;

            std::vector<uECC_word_t> result(point_words, ~uECC_word_t(0));
            uECC_point_mult(result.data(), uECC_curve_G(curve_case.curve),
                            scalar.data(), curve_case.curve);

            std::vector<uECC_word_t> alias(uECC_curve_G(curve_case.curve),
                                           uECC_curve_G(curve_case.curve) + point_words);
            uECC_point_mult(alias.data(), alias.data(), scalar.data(), curve_case.curve);

            std::vector<uECC_word_t> scalar_alias(std::max<size_t>(point_words, scalar.size()));
            std::copy(scalar.begin(), scalar.end(), scalar_alias.begin());
            uECC_point_mult(scalar_alias.data(), uECC_curve_G(curve_case.curve),
                            scalar_alias.data(), curve_case.curve);
            std::vector<uECC_word_t> infinity(point_words, 0), infinity_result(point_words, 1);
            uECC_point_mult(infinity_result.data(), infinity.data(), scalar.data(), curve_case.curve);
            EXPECT_TRUE(IsNativeInfinity(infinity_result.data(), curve_case.curve));
            EXPECT_EQ(scalar_alias, result);

            if (reduced.IsZero()) {
                EXPECT_TRUE(IsNativeInfinity(result.data(), curve_case.curve));
                EXPECT_TRUE(IsNativeInfinity(alias.data(), curve_case.curve));
            } else {
                const ECP::Point expected = params.ExponentiateBase(reduced);
                const std::vector<uint8_t> expected_bytes = PublicKeyBytes(
                    expected, uECC_curve_num_bytes(curve_case.curve));
                EXPECT_EQ(NativePointBytes(result.data(), curve_case.curve), expected_bytes);
                EXPECT_EQ(NativePointBytes(alias.data(), curve_case.curve), expected_bytes);
            }
        }
#if uECC_WORD_SIZE == 8 && uECC_SUPPORTS_secp224r1
        if (curve_case.curve == uECC_secp224r1()) {
            // Keep this legacy normalization behavior when padded storage can
            // hold G.x + p. This does not promise arbitrary invalid-point support.
            const unsigned nw = uECC_curve_num_words(curve_case.curve);
            const auto two = NativeScalar(Integer::Two(), curve_case.curve);
            const auto expected = PublicKeyBytes(params.ExponentiateBase(Integer::Two()),
                                                uECC_curve_num_bytes(curve_case.curve));
            for (unsigned multiple : {1u, 2u}) {
                const Integer lifted = params.GetSubgroupGenerator().x +
                    multiple * params.GetCurve().FieldSize();
                ASSERT_LT(lifted, Integer::Power2(nw * sizeof(uECC_word_t) * 8));
                auto x = NativeScalar(lifted, curve_case.curve);
                std::vector<uECC_word_t> point(uECC_curve_G(curve_case.curve),
                                               uECC_curve_G(curve_case.curve) + point_words);
                std::copy_n(x.begin(), nw, point.begin());
                std::vector<uECC_word_t> result(point_words);
                uECC_point_mult(result.data(), point.data(), two.data(), curve_case.curve);
                EXPECT_EQ(NativePointBytes(result.data(), curve_case.curve), expected);
                uECC_point_mult(point.data(), point.data(), two.data(), curve_case.curve);
                EXPECT_EQ(NativePointBytes(point.data(), curve_case.curve), expected);
            }
        }
#endif
    }
}

TEST(EdgeCases, CompactApiUnalignedBuffersPreserveCanariesAndMatchCryptoPP) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        ScopedRng fixed_rng(&OneRng);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t public_bytes = 2 * field_bytes;
        const Integer d(7);
        const Integer peer_d(11);
        const ECP::Point public_point = params.ExponentiateBase(d);
        const ECP::Point peer_point = params.ExponentiateBase(peer_d);
        const std::vector<uint8_t> private_api = ApiInteger(d, order_bytes);
        const std::vector<uint8_t> public_api =
            ApiPublicKeyBytes(public_point, field_bytes);
        const std::vector<uint8_t> peer_api =
            ApiPublicKeyBytes(peer_point, field_bytes);

        CanaryBuffer made_public(public_bytes);
        CanaryBuffer made_private(order_bytes);
#if uECC_WORD_SIZE > 1
        EXPECT_NE(reinterpret_cast<uintptr_t>(made_public.data()) % alignof(uECC_word_t),
                  0u);
        EXPECT_NE(reinterpret_cast<uintptr_t>(made_private.data()) % alignof(uECC_word_t),
                  0u);
#endif
        ASSERT_EQ(uECC_make_key(made_public.data(), made_private.data(),
                                curve_case.curve),
                  1);
        made_public.ExpectCanaries();
        made_private.ExpectCanaries();
        EXPECT_EQ(made_private.Payload(), ApiInteger(Integer::One(), order_bytes));
        EXPECT_EQ(made_public.Payload(), ApiPublicKeyBytes(
                                               params.GetSubgroupGenerator(), field_bytes));

        CanaryBuffer compute_private(order_bytes);
        CanaryBuffer computed_public(public_bytes);
        compute_private.Assign(private_api);
        ASSERT_EQ(uECC_compute_public_key(compute_private.data(), computed_public.data(),
                                          curve_case.curve),
                  1);
        compute_private.ExpectCanaries();
        computed_public.ExpectCanaries();
        EXPECT_EQ(compute_private.Payload(), private_api);
        EXPECT_EQ(computed_public.Payload(), public_api);

        CanaryBuffer valid_public(public_bytes);
        valid_public.Assign(public_api);
        EXPECT_EQ(uECC_valid_public_key(valid_public.data(), curve_case.curve), 1);
        valid_public.ExpectCanaries();
        EXPECT_EQ(valid_public.Payload(), public_api);

        CanaryBuffer shared_peer(public_bytes);
        CanaryBuffer shared_private(order_bytes);
        CanaryBuffer shared_secret(field_bytes);
        shared_peer.Assign(peer_api);
        shared_private.Assign(private_api);
        ASSERT_EQ(uECC_shared_secret(shared_peer.data(), shared_private.data(),
                                     shared_secret.data(), curve_case.curve),
                  1);
        shared_peer.ExpectCanaries();
        shared_private.ExpectCanaries();
        shared_secret.ExpectCanaries();
        EXPECT_EQ(shared_peer.Payload(), peer_api);
        EXPECT_EQ(shared_private.Payload(), private_api);
        const ECP::Point shared_point = params.GetCurve().Multiply(d, peer_point);
        EXPECT_EQ(shared_secret.Payload(), ApiInteger(shared_point.x, field_bytes));

        const Integer e = FindEncodableMessageRepresentative(
            params, d, Integer::One(), field_bytes);
        const std::vector<uint8_t> hash_api =
            EncodeBits2IntInput(e, order_bits, order_bytes);
        const ReferenceSignature expected_signature =
            CryptoPPSignature(params, d, e, Integer::One());
        const std::vector<uint8_t> expected_signature_api =
            RawSignature(expected_signature, field_bytes);
        CanaryBuffer sign_private(order_bytes);
        CanaryBuffer sign_hash(order_bytes);
        CanaryBuffer signature(2 * field_bytes);
        sign_private.Assign(private_api);
        sign_hash.Assign(hash_api);
        ASSERT_EQ(uECC_sign(sign_private.data(), sign_hash.data(), sign_hash.size(),
                            signature.data(), curve_case.curve),
                  1);
        sign_private.ExpectCanaries();
        sign_hash.ExpectCanaries();
        signature.ExpectCanaries();
        EXPECT_EQ(sign_private.Payload(), private_api);
        EXPECT_EQ(sign_hash.Payload(), hash_api);
        EXPECT_EQ(signature.Payload(), expected_signature_api);

        CanaryBuffer verify_public(public_bytes);
        CanaryBuffer verify_hash(order_bytes);
        CanaryBuffer verify_signature(2 * field_bytes);
        verify_public.Assign(public_api);
        verify_hash.Assign(hash_api);
        verify_signature.Assign(expected_signature_api);
        EXPECT_EQ(uECC_verify(verify_public.data(), verify_hash.data(), verify_hash.size(),
                              verify_signature.data(), curve_case.curve),
                  1);
        verify_public.ExpectCanaries();
        verify_hash.ExpectCanaries();
        verify_signature.ExpectCanaries();
        EXPECT_EQ(verify_public.Payload(), public_api);
        EXPECT_EQ(verify_hash.Payload(), hash_api);
        EXPECT_EQ(verify_signature.Payload(), expected_signature_api);

#if uECC_SUPPORT_COMPRESSED_POINT
        CanaryBuffer compress_public(public_bytes);
        CanaryBuffer compressed(field_bytes + 1);
        compress_public.Assign(public_api);
        uECC_compress(compress_public.data(), compressed.data(), curve_case.curve);
        compress_public.ExpectCanaries();
        compressed.ExpectCanaries();
        EXPECT_EQ(compress_public.Payload(), public_api);
        std::vector<uint8_t> expected_compressed(field_bytes + 1);
        expected_compressed[0] = static_cast<uint8_t>(2 + public_point.y.IsOdd());
        std::copy(public_api.begin(), public_api.begin() + field_bytes,
                  expected_compressed.begin() + 1);
        EXPECT_EQ(compressed.Payload(), expected_compressed);

        CanaryBuffer compressed_input(field_bytes + 1);
        CanaryBuffer decompressed(public_bytes);
        compressed_input.Assign(expected_compressed);
        uECC_decompress(compressed_input.data(), decompressed.data(), curve_case.curve);
        compressed_input.ExpectCanaries();
        decompressed.ExpectCanaries();
        EXPECT_EQ(compressed_input.Payload(), expected_compressed);
        EXPECT_EQ(decompressed.Payload(), public_api);
#endif

        EXPECT_GT(n, d);
    }
}

TEST(EdgeCases, VliPseudoRandomPointMultiplicationUsesBigEndianExports) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned point_words = 2 * uECC_curve_num_words(curve_case.curve);
        const unsigned scalar_words = uECC_curve_num_n_words(curve_case.curve);
        const uECC_word_t canary = ~uECC_word_t(0) - 0x35;

        for (unsigned round = 0; round < 12; ++round) {
            SCOPED_TRACE(round);
            std::array<uint8_t, SHA256::DIGESTSIZE> base_digest{};
            std::array<uint8_t, SHA256::DIGESTSIZE> scalar_digest{};
            const std::string base_seed = std::string(curve_case.name) + "-base-" +
                                          std::to_string(round);
            const std::string scalar_seed = std::string(curve_case.name) + "-scalar-" +
                                            std::to_string(round);
            SHA256().CalculateDigest(
                base_digest.data(),
                reinterpret_cast<const uint8_t *>(base_seed.data()), base_seed.size());
            SHA256().CalculateDigest(
                scalar_digest.data(),
                reinterpret_cast<const uint8_t *>(scalar_seed.data()), scalar_seed.size());
            const Integer base_scalar =
                (Decode(base_digest.data(), base_digest.size()) % (n - 1)) + 1;
            const Integer scalar_value =
                (Decode(scalar_digest.data(), scalar_digest.size()) % (n - 1)) + 1;
            const ECP::Point input_point = params.ExponentiateBase(base_scalar);
            const ECP::Point expected =
                params.GetCurve().Multiply(scalar_value, input_point);
            const std::vector<uECC_word_t> native_point =
                NativePoint(input_point, curve_case.curve);
            const std::vector<uECC_word_t> native_scalar =
                NativeScalar(scalar_value, curve_case.curve);

            std::vector<uECC_word_t> point(point_words + 2, canary);
            std::vector<uECC_word_t> scalar(scalar_words + 2, canary);
            std::vector<uECC_word_t> result(point_words + 2, canary);
            std::copy(native_point.begin(), native_point.end(), point.begin() + 1);
            std::copy(native_scalar.begin(), native_scalar.end(), scalar.begin() + 1);
            uECC_point_mult(result.data() + 1, point.data() + 1, scalar.data() + 1,
                            curve_case.curve);

            EXPECT_EQ(point.front(), canary);
            EXPECT_EQ(point.back(), canary);
            EXPECT_EQ(scalar.front(), canary);
            EXPECT_EQ(scalar.back(), canary);
            EXPECT_EQ(result.front(), canary);
            EXPECT_EQ(result.back(), canary);
            EXPECT_EQ(NativePointBytes(result.data() + 1, curve_case.curve),
                      PublicKeyBytes(expected,
                                     uECC_curve_num_bytes(curve_case.curve)));
        }
    }
}

TEST(EdgeCases, BoundedSecretMultiplicationMatchesIndependentRandomPoints) {
    // A non-unit projective Z checks that the leading-zero infinity selection
    // keeps the randomized base. This callback is for tests, not entropy.
    const auto seven_rng = +[](uint8_t *destination, unsigned size) -> int {
        const uECC_word_t seven = 7;
        std::memset(destination, 0, size);
        std::memcpy(destination, &seven, std::min<size_t>(size, sizeof(seven)));
        return 1;
    };
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const size_t bytes = uECC_curve_num_bytes(curve_case.curve);
        for (unsigned round = 0; round < 3; ++round) {
            std::array<uint8_t, SHA256::DIGESTSIZE> digest{};
            const std::string seed = std::string(curve_case.name) + "-bounded-" +
                                     std::to_string(round);
            SHA256().CalculateDigest(digest.data(),
                reinterpret_cast<const uint8_t *>(seed.data()), seed.size());
            const Integer d = Decode(digest.data(), digest.size()) % (n - 1) + 1;
            const ECP::Point point = params.ExponentiateBase(d);
            const auto public_key = ApiPublicKeyBytes(point, bytes);
            for (const Integer &k : std::vector<Integer>{Integer::One(), Integer::Two(),
                                                        n - 2, n - 1, d}) {
                const auto private_key = ApiInteger(k, uECC_curve_num_n_bytes(curve_case.curve));
                const auto expected = params.GetCurve().Multiply(k, point);
                for (uECC_RNG_Function rng : {uECC_RNG_Function(nullptr), seven_rng}) {
                    ScopedRng scoped_rng(rng);
                    std::vector<uint8_t> secret(bytes), computed(2 * bytes);
                    ASSERT_EQ(uECC_shared_secret(public_key.data(), private_key.data(),
                                                 secret.data(), curve_case.curve), 1);
                    EXPECT_EQ(secret, ApiInteger(expected.x, bytes));
                    ASSERT_EQ(uECC_compute_public_key(private_key.data(), computed.data(),
                                                      curve_case.curve), 1);
                    EXPECT_EQ(computed, ApiPublicKeyBytes(params.ExponentiateBase(k), bytes));
                }
            }
        }
    }
}

// Independent coverage for the scheduled secret-scalar multiplication behind
// uECC_compute_public_key and uECC_shared_secret. Every expected point comes
// from Crypto++ and SHA-256 only: the library under test never produces an
// expectation. The scalar set pins the small window digits 0..3 in low, high
// and interior positions, the 3P precomputation (k = 3), the odd-length
// 161-bit secp160r1 order with a zero high bit, and k = n - 1, whose trailing
// window must not leave infinity selected.
// It also pins the signed-odd radix-4 window boundary: that schedule uses
// K = k (odd k) or K = n - k (even k), the equal-point last window is reachable
// only for K = n - 2 or K = n - 6, and every K is reached from the small scalar
// and from n - k itself, so a removed last-window doubling fix cannot pass
// unnoticed. The radix-8 set is built the same way: K in
// {n - 2, n - 6, n - 10, n - 14} pins its final-window repair, and scalars at
// the 3 * (ceil(num_n_bits / 3) - 1) top-window boundary pin the highest digit
// group when num_n_bits is not a multiple of three. Buffers are built and
// compared with the existing compact API helpers (ApiInteger /
// ApiPublicKeyBytes), so no native word padding is assumed here.
TEST(EdgeCases, SecretMultiplicationFixedWindowScalarsMatchCryptoPP) {
    const std::array<Integer, 10> small_scalars = {
        Integer(1), Integer(2), Integer(3), Integer(4), Integer(7),
        Integer(8), Integer(12), Integer(15), Integer(16), Integer(17)};

    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const ECP &ec = params.GetCurve();
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);

        // Peer points: G, -G and one SHA-256 derived valid point. -G is the
        // k = n - 1 public key and exercises an opposite-point window.
        const ECP::Point generator = params.GetSubgroupGenerator();
        const ECP::Point negative_generator = ec.Inverse(generator);
        ASSERT_FALSE(negative_generator.identity);
        ASSERT_TRUE(ec.Equal(negative_generator, params.ExponentiateBase(n - 1)));
        std::array<uint8_t, SHA256::DIGESTSIZE> peer_digest{};
        const std::string peer_seed = std::string(curve_case.name) + "-window-peer";
        SHA256().CalculateDigest(peer_digest.data(),
                                 reinterpret_cast<const uint8_t *>(peer_seed.data()),
                                 peer_seed.size());
        const Integer peer_d =
            Decode(peer_digest.data(), peer_digest.size()) % (n - 1) + 1;
        const ECP::Point derived_point = params.ExponentiateBase(peer_d);
        ASSERT_FALSE(derived_point.identity);
        const std::array<ECP::Point, 3> peer_points = {
            generator, negative_generator, derived_point};

        std::vector<Integer> scalars;
        for (const Integer &value : small_scalars) {
            scalars.push_back(value);
        }
        scalars.push_back(n - 4);
        scalars.push_back(n - 3);
        scalars.push_back(n - 2);
        scalars.push_back(n - 1);
        for (unsigned round = 0; round < 3; ++round) {
            std::array<uint8_t, SHA256::DIGESTSIZE> digest{};
            const std::string seed = std::string(curve_case.name) + "-window-" +
                                     std::to_string(round);
            SHA256().CalculateDigest(digest.data(),
                                     reinterpret_cast<const uint8_t *>(seed.data()),
                                     seed.size());
            scalars.push_back(Decode(digest.data(), digest.size()) % (n - 1) + 1);
        }
        const Integer alternating_low_one = AlternatingBitPattern(order_bits, true);
        const Integer alternating_low_zero = AlternatingBitPattern(order_bits, false);
        scalars.push_back(alternating_low_one);
        scalars.push_back(alternating_low_zero);
        // Signed radix-4 window boundary. The equal-point addition in the last
        // window is reachable only for K = n - 2 (k = 2 or k = n - 2) and
        // K = n - 6 (k = 6 or k = n - 6); 2 and n - 2 are already listed above,
        // so 6 and n - 6 complete the pair on every curve. secp160r1 reaches
        // K = n - 6 through k = 6 as well as through k = n - 6, and secp224r1
        // reaches K = n - 2 through k = 2 as well as through k = n - 2. The two
        // adjacent odd values add further +-3 digit windows around the boundary.
        scalars.push_back(Integer(5));
        scalars.push_back(Integer(6));
        scalars.push_back(n - 5);
        scalars.push_back(n - 6);
        // Signed radix-8 window boundary (w = ceil(num_n_bits / 3)). Its
        // final-window equal-point repair is reachable for K in
        // {n - 2, n - 6, n - 10, n - 14}; 2, 6, n - 2 and n - 6 are above, so
        // 10, 14, n - 10 and n - 14 complete the set on every curve. Odd k uses
        // K = k and even k uses K = n - k, so each value pins the boundary from
        // both directions.
        scalars.push_back(Integer(10));
        scalars.push_back(Integer(14));
        scalars.push_back(n - 10);
        scalars.push_back(n - 14);
        // Top radix-8 window. The most significant 3-bit digit group starts at
        // bit 3 * (w - 1) and is shorter than three bits whenever num_n_bits is
        // not a multiple of three; these scalars pin that group and the
        // num_n_bits ceil-3 boundary. They are added only when they are valid
        // private keys, which every enabled curve allows.
        const unsigned radix8_windows = (order_bits + 2) / 3;
        for (const Integer &candidate :
             {Integer::Power2(order_bits - 1),
              Integer::Power2(3 * (radix8_windows - 1)),
              Integer::Power2(3 * (radix8_windows - 1)) - Integer::One()}) {
            if (candidate > Integer::Zero() && candidate < n) {
                scalars.push_back(candidate);
            }
        }
        // The accounting below uses the real vector size, so adding or removing
        // a scalar can never leave a stale hardcoded total behind. This floor
        // only guards against an accidentally emptied list.
        ASSERT_GE(scalars.size(), 19u);
        const unsigned scalar_count = static_cast<unsigned>(scalars.size());

        const std::array<uECC_RNG_Function, 2> rngs = {
            uECC_RNG_Function(nullptr), uECC_RNG_Function(&SevenRng)};

        unsigned compute_cases = 0;
        unsigned ecdh_cases = 0;
        for (size_t si = 0; si < scalars.size(); ++si) {
            const Integer &k = scalars[si];
            SCOPED_TRACE("scalar #" + std::to_string(si));
            ASSERT_GT(k, Integer::Zero()) << "the compact API needs a valid private key";
            ASSERT_LT(k, n);
            const std::vector<uint8_t> private_key = ApiInteger(k, order_bytes);
            const std::vector<uint8_t> expected_public =
                ApiPublicKeyBytes(params.ExponentiateBase(k), field_bytes);

            for (uECC_RNG_Function rng : rngs) {
                ScopedRng scoped_rng(rng);
                std::vector<uint8_t> computed(2 * field_bytes);
                ASSERT_EQ(uECC_compute_public_key(private_key.data(), computed.data(),
                                                  curve_case.curve),
                          1);
                EXPECT_EQ(computed, expected_public);
                ++compute_cases;

                for (const ECP::Point &peer : peer_points) {
                    const std::vector<uint8_t> peer_api =
                        ApiPublicKeyBytes(peer, field_bytes);
                    const ECP::Point expected_shared = ec.Multiply(k, peer);
                    std::vector<uint8_t> secret(field_bytes);
                    ASSERT_EQ(uECC_shared_secret(peer_api.data(), private_key.data(),
                                                 secret.data(), curve_case.curve),
                              1);
                    EXPECT_EQ(secret, ApiInteger(expected_shared.x, field_bytes));
                    ++ecdh_cases;
                }
            }
        }
        // Independent case accounting: 2 RNG modes x (1 public key + 3 peers)
        // for every scalar actually in the list. A silently skipped scalar or
        // peer, or an early return that never reaches the comparison, fails
        // here. The expected counts are derived from scalars.size(), never from
        // a hardcoded literal, so the list above cannot drift out of sync.
        EXPECT_EQ(compute_cases, 2u * scalar_count);
        EXPECT_EQ(ecdh_cases, 2u * 3u * scalar_count);
    }
}

TEST(EdgeCases, PublicMixedAdditionHandlesEqualityAndOppositePoints) {
    ScopedRng no_rng(nullptr);
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const size_t bytes = uECC_curve_num_bytes(curve_case.curve);
        const Integer n = params.GetSubgroupOrder();
        // d=1, k=2, e=r gives s=r, hence u1=u2=1. Verification must
        // explicitly add G+G, not just ordinary unequal mixed additions.
        const Integer r = params.ExponentiateBase(Integer::Two()).x % n;
        ASSERT_LE(r.ByteCount(), bytes);
        const auto hash = EncodeBits2IntInput(r, uECC_curve_num_n_bits(curve_case.curve),
                                              uECC_curve_num_n_bytes(curve_case.curve));
        const ReferenceSignature signature{r, r};
        const auto raw = RawSignature(signature, bytes);
        const auto generator = params.GetSubgroupGenerator();
        const auto positive = ApiPublicKeyBytes(generator, bytes);
        const auto negative_point = params.GetCurve().Inverse(generator);
        const auto negative = ApiPublicKeyBytes(negative_point, bytes);
        ASSERT_TRUE(CryptoPPVerify(params, generator, r, signature));
        ASSERT_FALSE(CryptoPPVerify(params, negative_point, r, signature));
        EXPECT_EQ(uECC_verify(positive.data(), hash.data(), hash.size(), raw.data(),
                              curve_case.curve), 1);
        EXPECT_EQ(uECC_verify(negative.data(), hash.data(), hash.size(), raw.data(),
                              curve_case.curve), 0);

        // u1=3, u2=2, Q=-G: the high bit adds G+(-G), producing infinity
        // with potentially nonzero internal X/Y; the next bit must recover G.
        const Integer recover_r = generator.x % n;
        const Integer recover_s = a_times_b_mod_c(recover_r, Integer::Two().InverseMod(n), n);
        const Integer recover_e = (3 * recover_s) % n;
        ASSERT_LE(recover_s.ByteCount(), bytes);
        const ReferenceSignature recover_signature{recover_r, recover_s};
        ASSERT_TRUE(CryptoPPVerify(params, negative_point, recover_e, recover_signature));
        const auto recover_raw = RawSignature(recover_signature, bytes);
        const auto recover_hash = EncodeBits2IntInput(recover_e,
            uECC_curve_num_n_bits(curve_case.curve), uECC_curve_num_n_bytes(curve_case.curve));
        EXPECT_EQ(uECC_verify(negative.data(), recover_hash.data(), recover_hash.size(),
                              recover_raw.data(), curve_case.curve), 1);
    }
}

// Regression for the complete Shamir-style joint multiplication in uECC_verify:
// the implementation precomputes the public points G, Q = dG and G + Q and picks
// one entry per bit through the public index (u1_bit + 2*u2_bit). That table can
// hold infinity (Q = -G, d = n-1) or the doubling 2G (Q = G, d = 1), and the
// selection must stay complete for every combination. All inputs here are chosen
// by construction and every expected point is computed with Crypto++ only; no
// vector is produced by the library under test.
TEST(EdgeCases, VerifyJointScalarsCoverPublicShamirTableForAllCurves) {
    ScopedRng no_rng(nullptr);
    const std::array<std::pair<unsigned, unsigned>, 7> joint_scalars = {{
        {0x0000, 0x0001},  // pure Q: only index 2 is ever selected
        {0x0001, 0x0001},  // index 3 at bit 0; G + Q = 2G for d = 1
        {0x0003, 0x0002},  // index 3 at bit 1; G + Q = infinity for d = n-1
        {0x0002, 0x0003},  // index 3 at bit 1; Q = -G leaves R = -G
        {0x5555, 0xAAAA},  // disjoint bit sets, index 3 never selected
        {0xFFFF, 0xFFFF},  // a == b, so d = n-1 gives R = infinity
        {0xAAAA, 0x5555},  // disjoint bit sets, dense scalars
    }};

    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const std::array<Integer, 4> private_keys = {
            Integer::One(), n - 1, Integer::Two(), Integer(0x12345)};

        unsigned verified = 0;
        unsigned rejected_infinity = 0;
        for (size_t di = 0; di < private_keys.size(); ++di) {
            const Integer d = private_keys[di];
            // Q = dG is the verification public key; it is always a valid point,
            // including the opposite generator for d = n-1.
            const ECP::Point public_point = params.ExponentiateBase(d);
            ASSERT_FALSE(public_point.identity);
            const std::vector<uint8_t> public_api =
                ApiPublicKeyBytes(public_point, field_bytes);

            for (const auto &entry : joint_scalars) {
                const Integer a(entry.first);
                const Integer b(entry.second);
                SCOPED_TRACE("d index " + std::to_string(di) +
                             ", a=" + std::to_string(entry.first) +
                             ", b=" + std::to_string(entry.second));

                // Verification recovers R = (a + b*d)G from u1 = e/s = a and
                // u2 = r/s = b.
                const Integer joint = (a + a_times_b_mod_c(b, d, n)) % n;
                if (joint == Integer::Zero()) {
                    // a + b*d == 0 (mod n): only reachable for Q = -G (d = n-1)
                    // with a == b, where the joint result is the point at infinity
                    // and no r exists. Assert the exact degeneracy and require
                    // rejection instead of skipping the case silently.
                    EXPECT_EQ(d, n - 1);
                    EXPECT_EQ(a, b);
                    const ReferenceSignature infinite_signature{b, Integer::One()};
                    const std::vector<uint8_t> infinite_raw =
                        RawSignature(infinite_signature, field_bytes);
                    const std::vector<uint8_t> infinite_hash =
                        EncodeBits2IntInput(a, order_bits, order_bytes);
                    ASSERT_FALSE(
                        CryptoPPVerify(params, public_point, a, infinite_signature));
                    EXPECT_EQ(uECC_verify(public_api.data(), infinite_hash.data(),
                                          infinite_hash.size(), infinite_raw.data(),
                                          curve_case.curve),
                              0)
                        << "R = infinity must be rejected, never mapped to a point";
                    ++rejected_infinity;
                    continue;
                }

                const ECP::Point R = params.ExponentiateBase(joint);
                ASSERT_FALSE(R.identity) << "a nonzero joint scalar cannot be infinity";
                const Integer r = R.x % n;
                ASSERT_NE(r, Integer::Zero());
                ASSERT_LE(r.ByteCount(), field_bytes);
                const Integer s = a_times_b_mod_c(r, b.InverseMod(n), n);
                ASSERT_NE(s, Integer::Zero());
                ASSERT_LE(s.ByteCount(), field_bytes)
                    << "r/s must fit the compact signature (secp160r1 is 20 bytes)";
                const Integer e = a_times_b_mod_c(a, s, n);
                const ReferenceSignature signature{r, s};
                const std::vector<uint8_t> raw = RawSignature(signature, field_bytes);
                const std::vector<uint8_t> hash =
                    EncodeBits2IntInput(e, order_bits, order_bytes);

                // Independent reference: e/s = a and r/s = b, so Crypto++ must
                // recover the same R before the library under test is consulted.
                ASSERT_TRUE(CryptoPPVerify(params, public_point, e, signature));
                EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(),
                                      raw.data(), curve_case.curve),
                          1);
                ++verified;
            }
        }
        // 4 private keys x 7 joint scalar pairs, minus the two a == b pairs whose
        // joint scalar is a multiple of the order for d = n-1: every remaining
        // case must have been executed, not skipped.
        EXPECT_EQ(verified, 26u);
        EXPECT_EQ(rejected_infinity, 2u);
    }
}

// Explicit joint-infinity contract: Q = -G and a = b = 1 make R = aG + bQ the
// point at infinity. The canonical signature r = s = 1 with e = 1 gives
// u1 = u2 = 1 on the verification side. Infinity is not a valid ECDSA
// verification result, so both the Crypto++ reference and uECC_verify must
// reject it (the assertion does not prescribe the internal rejection path).
TEST(EdgeCases, VerifyRejectsJointInfinityForNegativeGeneratorPublicKey) {
    ScopedRng no_rng(nullptr);
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const ECP &ec = params.GetCurve();
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const ECP::Point generator = params.GetSubgroupGenerator();
        const ECP::Point negative_point = ec.Inverse(generator);
        ASSERT_FALSE(negative_point.identity);
        ASSERT_TRUE(ec.Equal(params.ExponentiateBase(n - 1), negative_point));

        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const std::vector<uint8_t> public_api =
            ApiPublicKeyBytes(negative_point, field_bytes);
        const ReferenceSignature signature{Integer::One(), Integer::One()};
        const std::vector<uint8_t> raw = RawSignature(signature, field_bytes);
        const std::vector<uint8_t> hash =
            EncodeBits2IntInput(Integer::One(), order_bits, order_bytes);

        ASSERT_FALSE(CryptoPPVerify(params, negative_point, Integer::One(), signature));
        EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(), raw.data(),
                              curve_case.curve),
                  0)
            << "u1 = u2 = 1 with Q = -G must not be accepted";

        // Control on the same public key: a != b cannot reach infinity, so the
        // signature must be accepted. a = 1, b = 2 keeps R = (1 - 2)G = -G.
        const Integer a(1);
        const Integer b(2);
        const ECP::Point control_point = ec.Inverse(generator);
        const Integer control_r = control_point.x % n;
        ASSERT_NE(control_r, Integer::Zero());
        ASSERT_LE(control_r.ByteCount(), field_bytes);
        const Integer control_s = a_times_b_mod_c(control_r, b.InverseMod(n), n);
        ASSERT_NE(control_s, Integer::Zero());
        ASSERT_LE(control_s.ByteCount(), field_bytes);
        const Integer control_e = a_times_b_mod_c(a, control_s, n);
        const ReferenceSignature control_signature{control_r, control_s};
        const std::vector<uint8_t> control_raw =
            RawSignature(control_signature, field_bytes);
        const std::vector<uint8_t> control_hash =
            EncodeBits2IntInput(control_e, order_bits, order_bytes);
        ASSERT_TRUE(CryptoPPVerify(params, negative_point, control_e, control_signature));
        EXPECT_EQ(uECC_verify(public_api.data(), control_hash.data(),
                              control_hash.size(), control_raw.data(),
                              curve_case.curve),
                  1)
            << "only the infinity result may be rejected for Q = -G";
    }
}

// Persistent independent reference coverage for uECC_vli_modInv: every result is
// compared against Crypto++ Integer::InverseMod for the real field modulus p and
// the real group order n of every enabled curve. The cases pin the externally
// observable inverse, so the internal cmp/add/sub sequence may be rewritten (for
// example in terms of uECC_vli_modSub) without losing regression coverage.
// Independent coverage for the public NAF joint multiplication in uECC_verify.
// The joint scalars a = u1 = e/s and b = u2 = r/s are chosen by construction,
// and every modulus and expected point comes from Crypto++ only. The same
// construction reaches R = infinity for some (d, a, b) triples; those cases are
// built with a reference-valid signature and must be rejected by both the
// Crypto++ reference and the library under test, never skipped. The pair set
// forces the high carry of the 3u term to be 0, 1 or 2, produces negative NAF
// digits through the alternating and near-order scalars, and covers Q = G
// (d = 1) and Q = -G (d = n - 1). The small odd/even pairs (3,2), (5,2), (2,3)
// and (2,5) additionally pin the low digits shared by every signed recoding of
// the joint scalars: each pair is one odd and one even scalar, so the odd one
// contributes a non-zero low digit while the even one shifts with digit 0, and
// the 5 pairs force the low digit of 5 = 3 + 2 to be negative (5 mod 4 == 1 is
// represented as 5 - 4) instead of the plain low bit. This test keeps its NAF
// name until a joint-signed-digit recoding candidate is accepted. This is the
// public verification path, so no constant-time claim is made here.
TEST(EdgeCases, VerifyPublicNafJointScalarsCoverCarriesAndNegativeDigits) {
    ScopedRng no_rng(nullptr);
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        // 2^storage_bits / 3 straddles the carry boundary of the 3u term that
        // the NAF schedule builds from u = u1 + 2*u2.
        const unsigned storage_bits =
            uECC_curve_num_n_words(curve_case.curve) * sizeof(uECC_word_t) * 8;
        const Integer carry_scale = Integer::Power2(storage_bits) / Integer(3);

        const Integer alternating_low_one = AlternatingBitPattern(order_bits, true);
        const Integer alternating_low_zero = AlternatingBitPattern(order_bits, false);
        ASSERT_GT(alternating_low_one, Integer::Zero());
        ASSERT_GT(alternating_low_zero, Integer::Zero());
        ASSERT_LT(alternating_low_one, n);
        ASSERT_LT(alternating_low_zero, n);

        std::vector<std::pair<Integer, Integer>> pairs = {
            {Integer::Zero(), Integer::One()},
            {Integer(3), Integer(2)},
            {Integer(5), Integer(2)},
            {Integer(2), Integer(3)},
            {Integer(2), Integer(5)},
            {Integer(7), Integer(7)},
            {n - 1, Integer::One()},
            {Integer::One(), n - 1},
            {n - 2, n - 1},
            {alternating_low_one, alternating_low_zero},
        };
        for (const Integer &candidate :
             {carry_scale + Integer::One(), carry_scale - Integer::One()}) {
            // Included only when the value is an in-range verification scalar;
            // secp160r1 has no such candidate at any supported word size.
            if (candidate > Integer::Zero() && candidate < n) {
                pairs.push_back({candidate, Integer(2)});
                pairs.push_back({Integer(2), candidate});
            }
        }
        for (const auto &pair : pairs) {
            ASSERT_GE(pair.first, Integer::Zero());
            ASSERT_LT(pair.first, n);
            // b = u2 must stay invertible modulo n, so it is always nonzero.
            ASSERT_GT(pair.second, Integer::Zero());
            ASSERT_LT(pair.second, n);
        }

        unsigned finite = 0;
        unsigned rejected_infinity = 0;
        unsigned constructed = 0;
        // d = 1 gives Q = G, d = n - 1 gives Q = -G and d = 2 gives Q = 2G.
        const std::array<Integer, 3> private_keys = {
            Integer::One(), n - 1, Integer(2)};
        for (const Integer &d : private_keys) {
            const ECP::Point public_point = params.ExponentiateBase(d);
            ASSERT_FALSE(public_point.identity);
            const std::vector<uint8_t> public_api =
                ApiPublicKeyBytes(public_point, field_bytes);
            for (size_t pi = 0; pi < pairs.size(); ++pi) {
                const Integer &a = pairs[pi].first;
                const Integer &b = pairs[pi].second;
                SCOPED_TRACE("pair #" + std::to_string(pi));
                ++constructed;
                const Integer joint = (a + a_times_b_mod_c(b, d, n)) % n;

                if (joint == Integer::Zero()) {
                    // R = (a + b*d)G = infinity. Any nonzero encodable r gives a
                    // signature whose reference verification must fail because
                    // the recovered point is the identity.
                    const Integer r = params.GetSubgroupGenerator().x % n;
                    ASSERT_GT(r, Integer::Zero());
                    ASSERT_LE(r.ByteCount(), field_bytes);
                    const Integer s = a_times_b_mod_c(r, b.InverseMod(n), n);
                    ASSERT_GT(s, Integer::Zero());
                    ASSERT_LE(s.ByteCount(), field_bytes);
                    const Integer e = a_times_b_mod_c(a, s, n);
                    const ReferenceSignature signature{r, s};
                    ASSERT_FALSE(CryptoPPVerify(params, public_point, e, signature))
                        << "the reference must reject the infinity result";
                    const std::vector<uint8_t> raw =
                        RawSignature(signature, field_bytes);
                    const std::vector<uint8_t> hash =
                        EncodeBits2IntInput(e, order_bits, order_bytes);
                    EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(),
                                          raw.data(), curve_case.curve),
                              0)
                        << "R = infinity must be rejected, never mapped to a point";
                    ++rejected_infinity;
                    continue;
                }

                const ECP::Point R = params.ExponentiateBase(joint);
                ASSERT_FALSE(R.identity) << "a nonzero joint scalar cannot be infinity";
                const Integer r = R.x % n;
                ASSERT_GT(r, Integer::Zero());
                ASSERT_LE(r.ByteCount(), field_bytes)
                    << "r must fit the compact signature (secp160r1 is 20 bytes)";
                const Integer s = a_times_b_mod_c(r, b.InverseMod(n), n);
                ASSERT_GT(s, Integer::Zero());
                ASSERT_LE(s.ByteCount(), field_bytes)
                    << "s must fit the compact signature (secp160r1 is 20 bytes)";
                const Integer e = a_times_b_mod_c(a, s, n);
                const ReferenceSignature signature{r, s};
                const std::vector<uint8_t> raw = RawSignature(signature, field_bytes);
                const std::vector<uint8_t> hash =
                    EncodeBits2IntInput(e, order_bits, order_bytes);

                // e/s = a and r/s = b, so the Crypto++ reference recovers the
                // constructed R before the library under test is consulted.
                ASSERT_TRUE(CryptoPPVerify(params, public_point, e, signature));
                EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(),
                                      raw.data(), curve_case.curve),
                          1);
                ++finite;
            }
        }
        EXPECT_EQ(constructed, static_cast<unsigned>(pairs.size()) * 3u);
        EXPECT_EQ(finite + rejected_infinity, constructed);
        EXPECT_GT(rejected_infinity, 0u)
            << "the construction must reach R = infinity at least once";
        EXPECT_GT(finite, 0u);
        EXPECT_GT(n, Integer(7));
    }
}

// API-level regression for the projective final comparison in uECC_verify. A
// candidate may keep the recovered point in Jacobian form and decide
// X == (r + j*n) * Z^2 (mod p) instead of mapping to affine first, so this test
// pins the externally observable contract: the recovered affine x reduced
// modulo n must still equal r, with the same finite/infinity rejection. Every
// point, signature and expected r comes from Crypto++ only (a point at a
// prescribed x is built from the Jacobi symbol and ModularSquareRoot and then
// re-verified on the curve); the library under test never produces an
// expectation. The cases force
//   - a recovered x strictly between n and p, where only j = 1 can match,
//   - x = p - n, where r + n == p exactly and j must stay 0,
//   - x = p - 1 whenever that field element is on the curve,
//   - the near-maximum r below p for secp160r1, whose 161-bit order carries a
//     zero padding word above the 160-bit field (byte order padding),
//   - secp160r1 signatures with r >= p, which can never match x mod n < p,
//   - the point at infinity, whose internal sentinel is x = y = z = 0, so a
//     comparison that skips the finite check would accept 0 == r*0.
TEST(EdgeCases, VerifyProjectiveFinalComparePreservesAffineModN) {
    ScopedRng no_rng(nullptr);
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const ECP &ec = params.GetCurve();
        const Integer p = ec.FieldSize();
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);

        // Q = R with e = 0 and s = r gives u1 = 0 and u2 = 1, so verification
        // recovers exactly R and accepts iff r == R.x mod n. r is derived from
        // the constructed point, never from the library.
        const auto round_trip = [&](const ECP::Point &point, bool expected) {
            const Integer r = point.x % n;
            ASSERT_GT(r, Integer::Zero());
            const ReferenceSignature signature{r, r};
            const std::vector<uint8_t> raw = RawSignature(signature, field_bytes);
            const std::vector<uint8_t> hash =
                EncodeBits2IntInput(Integer::Zero(), order_bits, order_bytes);
            const std::vector<uint8_t> public_api =
                ApiPublicKeyBytes(point, field_bytes);
            EXPECT_EQ(CryptoPPVerify(params, point, Integer::Zero(), signature),
                      expected)
                << "the Crypto++ reference disagreed";
            EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(),
                                  raw.data(), curve_case.curve),
                      expected ? 1 : 0);
        };

        // Positive coverage. Each required boundary asserts that the expected
        // x was actually constructed, so shrinking a search window cannot
        // silently retire a case (no shared "at least one case ran" flag).
        {
            ECP::Point point;
            if (TryCurvePointAtX(params, p - 1, false, &point)) {
                // Only some orders have p - 1 on the curve (secp192r1 here);
                // the required boundaries below are asserted unconditionally.
                SCOPED_TRACE("x = p - 1");
                round_trip(point, true);
            }
        }
        if (p > n) {
            // j = 0 at the exact p boundary: r + n == p must still be accepted,
            // but only through the j = 0 candidate. Required.
            ECP::Point boundary;
            ASSERT_TRUE(TryCurvePointAtX(params, p - n, false, &boundary))
                << "x = p - n must be on the curve for this order";
            {
                SCOPED_TRACE("x = p - n (r + n == p)");
                round_trip(boundary, true);
            }

            // Smallest x >= n + 1 on the curve: only j = 1 matches. Required.
            bool found_j1 = false;
            for (Integer x = n + Integer::One(); x < p && x < n + Integer(64); ++x) {
                ECP::Point point;
                if (TryCurvePointAtX(params, x, false, &point)) {
                    SCOPED_TRACE("x = n + r (j = 1)");
                    round_trip(point, true);
                    found_j1 = true;
                    break;
                }
            }
            ASSERT_TRUE(found_j1)
                << "the j = 1 branch must be reachable on every p > n curve";
        } else {
            // n > p (secp160r1): no field element reaches [p, n), so the
            // largest accepted r sits just below p and the 161-bit order word
            // above the 160-bit field must stay zero on both sides. Required.
            ASSERT_GE(order_bytes, field_bytes + 1u);
            bool found_largest = false;
            for (Integer x = p - Integer::One(); x > p - Integer(256); --x) {
                ECP::Point point;
                if (TryCurvePointAtX(params, x, false, &point)) {
                    SCOPED_TRACE("largest x < p (order padding)");
                    round_trip(point, true);
                    found_largest = true;
                    break;
                }
            }
            ASSERT_TRUE(found_largest)
                << "a largest in-field x must exist for the n > p padding case";
            // r >= p cannot equal any x mod n = x < p. s = 1 and e = 1 keep
            // the signature well formed and inside the 20-byte component width.
            const Integer max_field = Integer::Power2(8u * (unsigned)field_bytes);
            ASSERT_LT(p, max_field);
            std::vector<Integer> unreachable = {p, p + Integer::One()};
            if (max_field - Integer::One() < n) {
                unreachable.push_back(max_field - Integer::One());
            }
            for (const Integer &r : unreachable) {
                SCOPED_TRACE("n > p, r >= p");
                ASSERT_GE(r, p);
                ASSERT_LT(r, n);
                const ReferenceSignature signature{r, Integer::One()};
                const std::vector<uint8_t> raw =
                    RawSignature(signature, field_bytes);
                const std::vector<uint8_t> hash =
                    EncodeBits2IntInput(Integer::One(), order_bits, order_bytes);
                const std::vector<uint8_t> public_api =
                    ApiPublicKeyBytes(params.GetSubgroupGenerator(), field_bytes);
                EXPECT_FALSE(CryptoPPVerify(params, params.GetSubgroupGenerator(),
                                            Integer::One(), signature));
                EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(),
                                      raw.data(), curve_case.curve),
                          0)
                    << "r >= p cannot equal x mod n when n > p";
            }
        }

        // u1 = u2 = 1 against Q = -G recovers the point at infinity. The
        // internal sentinel is x = y = z = 0, so a comparison that skips the
        // finite check would accept 0 == r*0 and must be caught here.
        {
            const ECP::Point negative = ec.Inverse(params.GetSubgroupGenerator());
            ASSERT_FALSE(negative.identity);
            const ReferenceSignature signature{Integer::One(), Integer::One()};
            const std::vector<uint8_t> raw = RawSignature(signature, field_bytes);
            const std::vector<uint8_t> hash =
                EncodeBits2IntInput(Integer::One(), order_bits, order_bytes);
            const std::vector<uint8_t> public_api =
                ApiPublicKeyBytes(negative, field_bytes);
            EXPECT_FALSE(CryptoPPVerify(params, negative, Integer::One(), signature));
            EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(),
                                  raw.data(), curve_case.curve),
                      0)
                << "R = infinity must be rejected by the finite check";
        }
    }
}

// Deliberate false-match regressions for the projective final comparison. Each
// case is a *valid* ECDSA signature (e = 0, s = r, Q = R) that the reference
// rejects, and each one specifically fails if the predicate forgets a
// different guard, so a single "true" round trip cannot stand in for them:
//   (1) n > p: r = p + x with a small on-curve x. Reducing r modulo p maps it
//       onto X, so a missing r < p guard accepts it even though r >= p can
//       never be a valid answer (the field is smaller than the order).
//   (2) p > n: X = 0 and r = p - n, so r + n == p exactly. Treating the
//       addition as inclusive (<= p) matches p * Z^2 == 0 == X; the p boundary
//       must stay exclusive. This case needs x = 0 on the curve, i.e. b a
//       quadratic residue mod p: true for secp192r1 and secp256r1, false for
//       secp224r1 and secp256k1 (and secp160r1 is n > p). It is therefore
//       asserted on exactly the curves where it is constructible; a build made
//       only of the others still needs a local synthetic internal-predicate
//       test for this boundary, which is documented here rather than failed.
//   (3) p > n: r = 2^(8*field_bytes) - n + x, so r + n overflows the field
//       width by exactly x. Discarding that addition carry yields X again.
// Every expected rejection comes from Crypto++ first; the library under test is
// only consulted afterwards.
TEST(EdgeCases, VerifyProjectiveFinalCompareRejectsDeliberateFalseMatches) {
    ScopedRng no_rng(nullptr);
    unsigned x0_applicable = 0;
    unsigned x0_covered = 0;
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const ECP &ec = params.GetCurve();
        const Integer p = ec.FieldSize();
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const Integer field_scale = Integer::Power2(8u * (unsigned)field_bytes);

        // e = 0 and s = r give u1 = 0 and u2 = 1, so verification must recover
        // exactly the public point R; r is the deliberately mismatched value.
        const auto expect_reject = [&](const ECP::Point &point,
                                       const Integer &r) {
            ASSERT_GT(r, Integer::Zero());
            ASSERT_LT(r, n);
            ASSERT_LE(r.ByteCount(), field_bytes)
                << "r must fit the compact signature component";
            const ReferenceSignature signature{r, r};
            const std::vector<uint8_t> raw = RawSignature(signature, field_bytes);
            const std::vector<uint8_t> hash =
                EncodeBits2IntInput(Integer::Zero(), order_bits, order_bytes);
            const std::vector<uint8_t> public_api =
                ApiPublicKeyBytes(point, field_bytes);
            ASSERT_FALSE(CryptoPPVerify(params, point, Integer::Zero(), signature))
                << "the Crypto++ reference must reject this signature";
            EXPECT_EQ(uECC_verify(public_api.data(), hash.data(), hash.size(),
                                  raw.data(), curve_case.curve),
                      0);
        };

        if (n > p) {
            // (1) r = p + x < n with a small on-curve x, and r != x.
            const Integer limit = std::min(n, field_scale) - p;
            ASSERT_GT(limit, Integer::One());
            bool found = false;
            for (Integer x = Integer::One(); x < limit && x < Integer(256); ++x) {
                ECP::Point point;
                if (!TryCurvePointAtX(params, x, false, &point)) {
                    continue;
                }
                const Integer r = p + x;
                ASSERT_NE(r, x);
                ASSERT_LT(r, n);
                ASSERT_LT(r, field_scale);
                SCOPED_TRACE("case (1): r = p + x (missing r < p guard)");
                expect_reject(point, r);
                found = true;
                break;
            }
            ASSERT_TRUE(found) << "no usable n > p false-match case was built";
        } else {
            // (2) X = 0 and r = p - n, so r + n == p exactly. See the header
            // comment: required exactly on the curves where x = 0 is a point.
            if (curve_case.x0_false_match_applicable) {
                ++x0_applicable;
                ECP::Point zero_point;
                ASSERT_TRUE(
                    TryCurvePointAtX(params, Integer::Zero(), false, &zero_point))
                    << "x = 0 must be on the curve for this order";
                ASSERT_FALSE(zero_point.identity);
                const Integer r = p - n;
                ASSERT_GT(r, Integer::Zero());
                ASSERT_LT(r, n);
                SCOPED_TRACE("case (2): X = 0, r + n == p (inclusive boundary)");
                expect_reject(zero_point, r);
                ++x0_covered;
            }

            // (3) r = 2^(8*field_bytes) - n + x, so r + n overflows by x.
            const Integer headroom = Integer::Two() * n - field_scale;
            ASSERT_GT(headroom, Integer::One());
            bool found = false;
            for (Integer x = Integer::One(); x < headroom && x < Integer(256); ++x) {
                ECP::Point point;
                if (!TryCurvePointAtX(params, x, false, &point)) {
                    continue;
                }
                const Integer r = field_scale - n + x;
                ASSERT_GT(r, Integer::Zero());
                ASSERT_LT(r, n);
                ASSERT_NE(r, x);
                ASSERT_EQ(r + n, field_scale + x)
                    << "the construction must overflow the field width by x";
                SCOPED_TRACE("case (3): r + n = 2^(8*field_bytes) + x (dropped carry)");
                expect_reject(point, r);
                found = true;
                break;
            }
            ASSERT_TRUE(found) << "no usable p > n overflow false-match case was built";
        }
    }
    // Every curve that declares x = 0 on the curve and p > n must have run
    // case (2); the count is derived from the enabled curve list, so a build
    // containing only secp224r1/secp256k1/secp160r1 has nothing to fail here
    // while a secp192r1 or secp256r1 build can never silently drop the case.
    EXPECT_EQ(x0_covered, x0_applicable)
        << "the r + n == p case was skipped on a curve where x = 0 is a point";
}

TEST(EdgeCases, VliModInverseMatchesReference) {
    unsigned checked = 0;
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer p = params.GetCurve().FieldSize();
        const Integer n = params.GetSubgroupOrder();
        const unsigned words = uECC_curve_num_n_words(curve_case.curve);
        const unsigned byte_count = words * sizeof(uECC_word_t);
        // The full-width helper emits uECC_curve_num_n_words words. That width also
        // represents the field modulus (secp160r1 has 161 order bits but only a
        // 160-bit field), so p and n can share one num_words; the ByteCount guards
        // below reject any modulus the width could not hold.
        ASSERT_LE(p.ByteCount(), byte_count);
        ASSERT_LE(n.ByteCount(), byte_count);

        const std::array<std::pair<const char *, Integer>, 2> moduli = {{
            {"p", p}, {"n", n}}};

        for (const auto &modulus : moduli) {
            const char *modulus_name = modulus.first;
            const Integer &mod = modulus.second;
            SCOPED_TRACE(modulus_name);
            // InverseMod is only defined for a nonzero coprime input; both moduli
            // of every curve are prime, so 0 < input < mod is always invertible.
            ASSERT_TRUE(CryptoPP::IsPrime(mod));

            std::vector<Integer> inputs = {Integer::Zero(), Integer::One(),
                                           Integer::Two(), mod - 2, mod - 1};
            for (unsigned i = 0; i < 6; ++i) {
                const std::string tag = std::string(curve_case.name) + "/" +
                                        modulus_name + "/" + std::to_string(i);
                std::vector<uint8_t> digest(SHA256::DIGESTSIZE);
                SHA256 sha;
                sha.CalculateDigest(digest.data(),
                                    reinterpret_cast<const uint8_t *>(tag.data()),
                                    tag.size());
                const Integer derived = Decode(digest) % mod;
                ASSERT_NE(derived, Integer::Zero())
                    << "SHA256-derived input must stay inside the multiplicative group";
                inputs.push_back(derived);
            }

            const std::vector<uECC_word_t> mod_words =
                NativeScalar(mod, curve_case.curve);
            for (size_t index = 0; index < inputs.size(); ++index) {
                const Integer input = inputs[index];
                SCOPED_TRACE("input #" + std::to_string(index));
                ASSERT_LT(input, mod);
                const Integer expected = input == Integer::Zero()
                    ? Integer::Zero()
                    : input.InverseMod(mod);
                const std::vector<uECC_word_t> input_words =
                    NativeScalar(input, curve_case.curve);

                // Non-aliased call: distinct result buffer; truncate the poison
                // explicitly for one-byte words without changing its value.
                std::vector<uECC_word_t> result(
                    words, static_cast<uECC_word_t>(0xA5A5A5A5u));
                uECC_vli_modInv(result.data(), input_words.data(), mod_words.data(),
                                static_cast<wordcount_t>(words));
                EXPECT_EQ(DecodeNativeVli(result.data(), words), expected);
                if (input == Integer::Zero()) {
                    EXPECT_TRUE(std::all_of(result.begin(), result.end(),
                                            [](uECC_word_t word) { return word == 0; }))
                        << "modInv(0) must clear the whole result VLI";
                }

                // Aliased call: result == input, the documented in-place form.
                std::vector<uECC_word_t> in_place = input_words;
                uECC_vli_modInv(in_place.data(), in_place.data(), mod_words.data(),
                                static_cast<wordcount_t>(words));
                EXPECT_EQ(DecodeNativeVli(in_place.data(), words), expected);
                EXPECT_EQ(in_place, result);
                ++checked;
            }
        }
    }
    // 2 moduli x 11 inputs per curve, each checked in both aliasing modes. The
    // counting assertion keeps a silently skipped case from passing.
    EXPECT_EQ(checked, 2u * 11u * static_cast<unsigned>(EnabledCurves().size()));
}

TEST(EdgeCases, Secp256r1ValidXZeroPointWorksAcrossCompactAndVliApis) {
#if uECC_SUPPORTS_secp256r1
    const uECC_Curve curve = uECC_secp256r1();
    DL_GroupParameters_EC<ECP> params;
    params.Initialize(secp256r1());
    const ECP &ec = params.GetCurve();
    const Integer y = CryptoPP::ModularSquareRoot(ec.GetB(), ec.FieldSize());
    const ECP::Point point(Integer::Zero(), y);
    ASSERT_TRUE(ec.VerifyPoint(point));
    ASSERT_EQ((y * y) % ec.FieldSize(), ec.GetB());

    const size_t field_bytes = uECC_curve_num_bytes(curve);
    const size_t public_bytes = 2 * field_bytes;
    const std::vector<uint8_t> public_api = ApiPublicKeyBytes(point, field_bytes);
    CanaryBuffer public_input(public_bytes);
    public_input.Assign(public_api);
    EXPECT_EQ(uECC_valid_public_key(public_input.data(), curve), 1);
    public_input.ExpectCanaries();

    const Integer d(7);
    const std::vector<uint8_t> private_api =
        ApiInteger(d, uECC_curve_num_n_bytes(curve));
    CanaryBuffer shared_public(public_bytes);
    CanaryBuffer shared_private(private_api.size());
    CanaryBuffer shared_secret(field_bytes);
    shared_public.Assign(public_api);
    shared_private.Assign(private_api);
    {
        ScopedRng no_blinding_rng(nullptr);
        ASSERT_EQ(uECC_shared_secret(shared_public.data(), shared_private.data(),
                                     shared_secret.data(), curve),
                  1);
    }
    const ECP::Point expected_shared = ec.Multiply(d, point);
    EXPECT_EQ(shared_secret.Payload(), ApiInteger(expected_shared.x, field_bytes));
    shared_public.ExpectCanaries();
    shared_private.ExpectCanaries();
    shared_secret.ExpectCanaries();

#if uECC_SUPPORT_COMPRESSED_POINT
    CanaryBuffer compressed(field_bytes + 1);
    uECC_compress(public_input.data(), compressed.data(), curve);
    CanaryBuffer decompressed(public_bytes);
    uECC_decompress(compressed.data(), decompressed.data(), curve);
    compressed.ExpectCanaries();
    decompressed.ExpectCanaries();
    EXPECT_EQ(decompressed.Payload(), public_api);
#endif

    const std::vector<uECC_word_t> native_point = NativePoint(point, curve);
    const std::vector<uECC_word_t> scalar = NativeScalar(d, curve);
    std::vector<uECC_word_t> result(2 * uECC_curve_num_words(curve));
    uECC_point_mult(result.data(), native_point.data(), scalar.data(), curve);
    EXPECT_EQ(NativePointBytes(result.data(), curve),
              PublicKeyBytes(expected_shared, field_bytes));
#else
    GTEST_SKIP() << "secp256r1 is disabled";
#endif
}

TEST(EdgeCases, SignWithKMatchesCryptoPPForExtremePrivateKeys) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        ScopedRng no_blinding_rng(nullptr);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const std::array<Integer, 3> private_keys = {
            Integer::One(), n - 1, n - 2};
        const std::array<Integer, 3> nonces = {
            Integer::One(), Integer(7), n - 1};

        for (size_t di = 0; di < private_keys.size(); ++di) {
            const std::vector<uint8_t> private_key =
                ApiInteger(private_keys[di], order_bytes);
            for (size_t ki = 0; ki < nonces.size(); ++ki) {
                const Integer e = FindEncodableMessageRepresentative(
                    params, private_keys[di], nonces[ki], field_bytes);
                const ReferenceSignature expected =
                    CryptoPPSignature(params, private_keys[di], e, nonces[ki]);
                ASSERT_GT(expected.r, Integer::Zero());
                ASSERT_LT(expected.r, n);
                ASSERT_GT(expected.s, Integer::Zero());
                ASSERT_LT(expected.s, n);
                ASSERT_LT(expected.s, Integer::Power2(static_cast<unsigned>(8 * field_bytes)));

                const std::vector<uint8_t> hash =
                    EncodeBits2IntInput(e, order_bits, order_bytes);
                const std::vector<uint8_t> nonce =
                    EncodeBits2IntInput(nonces[ki], order_bits, order_bytes);
                std::vector<uint8_t> signature(2 * field_bytes, 0xA5);
                ASSERT_EQ(uECC_sign_with_k(private_key.data(), hash.data(), hash.size(),
                                           nonce.data(), signature.data(), curve_case.curve),
                          1)
                    << "d index=" << di << " k index=" << ki;
                EXPECT_EQ(DecodeApiComponent(signature.data(), field_bytes), expected.r);
                EXPECT_EQ(DecodeApiComponent(signature.data() + field_bytes, field_bytes),
                          expected.s);
            }
        }
    }
}

TEST(EdgeCases, SignWithKRejectsZeroSInvalidPrivateKeysAndNonceBoundaries) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        ScopedRng no_blinding_rng(nullptr);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const Integer d = Integer::One();
        const Integer k(7);
        const ReferenceSignature base =
            CryptoPPSignature(params, d, Integer::One(), k);
        const Integer zero_s_e = (n - base.r) % n;
        const std::vector<uint8_t> private_one = ApiInteger(d, order_bytes);
        const std::vector<uint8_t> private_zero(order_bytes, 0);
        const std::vector<uint8_t> private_n = ApiInteger(n, order_bytes);
        const std::vector<uint8_t> hash_one =
            EncodeBits2IntInput(Integer::One(), order_bits, order_bytes);
        const std::vector<uint8_t> hash_zero_s =
            EncodeBits2IntInput(zero_s_e, order_bits, order_bytes);
        const std::vector<uint8_t> nonce_k =
            EncodeBits2IntInput(k, order_bits, order_bytes);
        std::vector<uint8_t> signature(2 * field_bytes, 0xA5);

        EXPECT_EQ(uECC_sign_with_k(private_one.data(), hash_zero_s.data(),
                                   hash_zero_s.size(), nonce_k.data(), signature.data(),
                                   curve_case.curve),
                  0)
            << "ECDSA requires retry when s == 0";
        EXPECT_EQ(uECC_sign_with_k(private_zero.data(), hash_one.data(), hash_one.size(),
                                   nonce_k.data(), signature.data(), curve_case.curve),
                  0);
        EXPECT_EQ(uECC_sign_with_k(private_n.data(), hash_one.data(), hash_one.size(),
                                   nonce_k.data(), signature.data(), curve_case.curve),
                  0);

        // Boundary contract for this test-only entry point: the input bit string names an
        // exact nonce, so n and n+1 must be rejected rather than silently reduced modulo n.
        const std::array<std::pair<const char *, Integer>, 5> nonce_boundaries = {{
            {"0", Integer::Zero()},
            {"1", Integer::One()},
            {"n-1", n - 1},
            {"n", n},
            {"n+1", n + 1},
        }};
        for (const auto &entry : nonce_boundaries) {
            SCOPED_TRACE(entry.first);
            const std::vector<uint8_t> nonce =
                EncodeBits2IntInput(entry.second, order_bits, order_bytes);
            const int expected =
                (entry.second > Integer::Zero() && entry.second < n) ? 1 : 0;
            const Integer boundary_e = expected
                ? FindEncodableMessageRepresentative(params, d, entry.second, field_bytes)
                : Integer::One();
            const std::vector<uint8_t> boundary_hash =
                EncodeBits2IntInput(boundary_e, order_bits, order_bytes);
            EXPECT_EQ(uECC_sign_with_k(private_one.data(), boundary_hash.data(),
                                       boundary_hash.size(), nonce.data(), signature.data(),
                                       curve_case.curve),
                      expected);
            if (expected == 1) {
                const Integer r = DecodeApiComponent(signature.data(), field_bytes);
                const Integer s = DecodeApiComponent(signature.data() + field_bytes,
                                                     field_bytes);
                EXPECT_GT(r, Integer::Zero());
                EXPECT_LT(r, n);
                EXPECT_GT(s, Integer::Zero());
                EXPECT_LT(s, n);
            }
        }
    }
}

TEST(EdgeCases, Rfc6979P256Sha256SampleMatchesKnownSignature) {
#if uECC_SUPPORTS_secp256r1
    const std::vector<uint8_t> private_key_canonical = Hex(
        "C9AFA9D845BA75166B5C215767B1D6934E50C3DB36E89B127B8A622B120F6721");
    const std::vector<uint8_t> private_key = ApiComponent(private_key_canonical);
    const std::vector<uint8_t> expected_r = Hex(
        "EFD48B2AACB6A8FD1140DD9CD45E81D69D2C877B56AAF991C34D0EA84EAF3716");
    const std::vector<uint8_t> expected_s = Hex(
        "F7CB1C942D657C41D436C7A1B6E29F65F3E900DBB9AFF4064DC4AB2F843ACDA8");
    const char message[] = "sample";
    std::array<uint8_t, SHA256::DIGESTSIZE> digest{};
    SHA256().CalculateDigest(digest.data(),
                             reinterpret_cast<const uint8_t *>(message),
                             sizeof(message) - 1);
    const std::vector<uint8_t> api_digest =
        ApiComponent(std::vector<uint8_t>(digest.begin(), digest.end()));
    CryptoPPSha256Context hash_context;
    std::array<uint8_t, 64> signature{};

    {
        ScopedRng no_blinding_rng(nullptr);
        ASSERT_EQ(uECC_sign_deterministic(private_key.data(), api_digest.data(),
                                          api_digest.size(),
                                          &hash_context.uecc, signature.data(),
                                          uECC_secp256r1()),
                  1);
    }
    EXPECT_EQ(DecodeApiComponent(signature.data(), 32), Decode(expected_r));
    EXPECT_EQ(DecodeApiComponent(signature.data() + 32, 32), Decode(expected_s));

    DL_GroupParameters_EC<ECP> params;
    params.Initialize(secp256r1());
    const Integer d = Decode(private_key_canonical);
    const Integer e = Decode(digest.data(), digest.size());
    const ECP::Point public_point = params.ExponentiateBase(d);
    const ReferenceSignature reference{Decode(expected_r), Decode(expected_s)};
    ASSERT_TRUE(CryptoPPVerify(params, public_point, e, reference));
    const std::vector<uint8_t> public_key = ApiPublicKeyBytes(public_point, 32);
    EXPECT_EQ(uECC_verify(public_key.data(), api_digest.data(), api_digest.size(),
                          signature.data(), uECC_secp256r1()),
              1);
#else
    GTEST_SKIP() << "secp256r1 is disabled";
#endif
}

TEST(EdgeCases, Rfc6979Sha256HandlesHashAtLeastNAndHashLongerThanCurve) {
    for (const CurveCase &curve_case : EnabledCurves()) {
        SCOPED_TRACE(curve_case.name);
        ScopedRng no_blinding_rng(nullptr);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(curve_case.oid);
        const Integer n = params.GetSubgroupOrder();
        const Integer d = n - 2;
        const unsigned order_bits = uECC_curve_num_n_bits(curve_case.curve);
        const size_t order_bytes = uECC_curve_num_n_bytes(curve_case.curve);
        const size_t field_bytes = uECC_curve_num_bytes(curve_case.curve);
        const std::vector<uint8_t> private_key = ApiInteger(d, order_bytes);

        std::vector<uint8_t> long_hash(2 * SHA256::DIGESTSIZE);
        const std::string seed_a = std::string(curve_case.name) + "-long-hash-a";
        const std::string seed_b = std::string(curve_case.name) + "-long-hash-b";
        SHA256().CalculateDigest(
            long_hash.data(), reinterpret_cast<const uint8_t *>(seed_a.data()),
            seed_a.size());
        SHA256().CalculateDigest(
            long_hash.data() + SHA256::DIGESTSIZE,
            reinterpret_cast<const uint8_t *>(seed_b.data()), seed_b.size());
        const std::array<std::pair<const char *, std::vector<uint8_t>>, 2> hashes = {{
            {"bits2int(hash)>=n", Encode((n + 5) << (order_bytes * 8 - order_bits), order_bytes)},
            {"hash-longer-than-curve", long_hash},
        }};

        for (const auto &entry : hashes) {
            SCOPED_TRACE(entry.first);
            const ReferenceSignature expected = Rfc6979Reference(
                params, d, entry.second, order_bits, field_bytes);
            const std::vector<uint8_t> api_hash = ApiComponent(entry.second);
            CryptoPPSha256Context hash_context;
            std::vector<uint8_t> signature(2 * field_bytes, 0xA5);
            ASSERT_EQ(uECC_sign_deterministic(
                          private_key.data(), api_hash.data(), api_hash.size(),
                          &hash_context.uecc, signature.data(), curve_case.curve),
                      1);
            EXPECT_EQ(DecodeApiComponent(signature.data(), field_bytes), expected.r);
            EXPECT_EQ(DecodeApiComponent(signature.data() + field_bytes, field_bytes),
                      expected.s);

            const Integer e = Bits2IntCanonical(entry.second, order_bits) % n;
            const ECP::Point public_point = params.ExponentiateBase(d);
            ASSERT_TRUE(CryptoPPVerify(params, public_point, e, expected));
            const std::vector<uint8_t> public_key =
                ApiPublicKeyBytes(public_point, field_bytes);
            EXPECT_EQ(uECC_verify(public_key.data(), api_hash.data(), api_hash.size(),
                                  signature.data(), curve_case.curve),
                      1);
        }
    }
}

TEST(EdgeCases, DeterministicRngFailureIsFatalAndBlindingDoesNotChangeSignature) {
#if uECC_SUPPORTS_secp256r1
    const uECC_RNG_Function original = uECC_get_rng();
    const std::vector<uint8_t> private_key = ApiInteger(Integer(7), 32);
    std::array<uint8_t, SHA256::DIGESTSIZE> canonical_digest{};
    SHA256().CalculateDigest(canonical_digest.data(),
                             reinterpret_cast<const uint8_t *>("fatal-rng"), 9);
    const std::vector<uint8_t> digest = ApiComponent(
        std::vector<uint8_t>(canonical_digest.begin(), canonical_digest.end()));
    std::array<uint8_t, 64> unblinded_signature{};
    std::array<uint8_t, 64> blinded_signature{};
    std::array<uint8_t, 64> failed_signature{};

    {
        CryptoPPSha256Context hash_context;
        ScopedRng no_blinding_rng(nullptr);
        ASSERT_EQ(uECC_sign_deterministic(
                      private_key.data(), digest.data(), digest.size(),
                      &hash_context.uecc, unblinded_signature.data(), uECC_secp256r1()),
                  1);
    }
    {
        CryptoPPSha256Context hash_context;
        ScopedRng successful_blinding_rng(&OneRng);
        ASSERT_EQ(uECC_sign_deterministic(
                      private_key.data(), digest.data(), digest.size(),
                      &hash_context.uecc, blinded_signature.data(), uECC_secp256r1()),
                  1);
    }
    EXPECT_EQ(blinded_signature, unblinded_signature);

    // Check both initial-Z and inverse blinding failures, without publishing
    // either component of an incomplete signature or advancing the nonce.
    for (unsigned failure_call : {1u, 2u}) {
        g_fail_once_rng_calls = 0;
        g_fail_once_rng_failure_call = failure_call;
        failed_signature.fill(0xA5);
        const auto untouched = failed_signature;
        {
            CryptoPPSha256Context hash_context;
            ScopedRng fail_once_rng(&FailOnceThenOneRng);
            EXPECT_EQ(uECC_sign_deterministic(
                          private_key.data(), digest.data(), digest.size(),
                          &hash_context.uecc, failed_signature.data(), uECC_secp256r1()),
                      0);
        }
        EXPECT_EQ(g_fail_once_rng_calls, failure_call)
            << "a fatal blinding RNG error must not advance the RFC6979 nonce";
        EXPECT_EQ(failed_signature, untouched);
    }
    g_fail_once_rng_failure_call = 1;
    EXPECT_EQ(uECC_get_rng(), original);
#else
    GTEST_SKIP() << "secp256r1 is disabled";
#endif
}

TEST(EdgeCases, InvalidPublicPointsAndPrivateKeysAreRejectedBeforeEcdh) {
    ScopedRng no_rng(nullptr);
    for (const auto &c : EnabledCurves()) {
        SCOPED_TRACE(c.name);
        DL_GroupParameters_EC<ECP> params;
        params.Initialize(c.oid);
        const Integer n = params.GetSubgroupOrder();
        const Integer prime = params.GetCurve().GetField().GetModulus();
        const size_t bytes = uECC_curve_num_bytes(c.curve);
        const size_t private_bytes = uECC_curve_num_n_bytes(c.curve);
        const auto private_key = ApiInteger(Integer(7), private_bytes);
        const auto hash = EncodeBits2IntInput(Integer::One(), uECC_curve_num_n_bits(c.curve), private_bytes);
        auto reference = CryptoPPSignature(params, Integer(7), Integer::One(), Integer(7));
        if (reference.s > n / 2) {
            reference.s = n - reference.s;
        }
        const auto signature = RawSignature(reference, bytes);
        const std::vector<std::vector<uint8_t>> invalid_points = {
            std::vector<uint8_t>(2 * bytes, 0),
            ApiPublicKeyBytes(ECP::Point(Integer::One(), Integer::One()), bytes),
            ApiPublicKeyBytes(ECP::Point(prime, Integer::One()), bytes),
        };
        std::vector<uint8_t> secret(bytes, 0xA5);
        const auto untouched = secret;
        for (const auto &pub : invalid_points) {
            EXPECT_EQ(uECC_valid_public_key(pub.data(), c.curve), 0);
            EXPECT_EQ(uECC_verify(pub.data(), hash.data(), hash.size(), signature.data(), c.curve), 0);
            EXPECT_EQ(uECC_shared_secret(pub.data(), private_key.data(), secret.data(), c.curve), 0);
            EXPECT_EQ(secret, untouched);
        }
        const auto valid_peer = ApiPublicKeyBytes(params.GetSubgroupGenerator(), bytes);
        for (const Integer &d : {Integer::Zero(), n}) {
            const auto invalid_private = ApiInteger(d, private_bytes);
            EXPECT_EQ(uECC_shared_secret(valid_peer.data(), invalid_private.data(), secret.data(), c.curve), 0);
            EXPECT_EQ(secret, untouched);
        }
    }
}

TEST(EdgeCases, FailingRngPropagatesAndScopedOverrideRestoresPreviousRng) {
#if uECC_SUPPORTS_secp256r1
    const uECC_RNG_Function original = uECC_get_rng();
    const std::vector<uint8_t> private_key = ApiInteger(Integer::One(), 32);
    std::array<uint8_t, SHA256::DIGESTSIZE> canonical_digest{};
    SHA256().CalculateDigest(canonical_digest.data(),
                             reinterpret_cast<const uint8_t *>("rng"), 3);
    const std::vector<uint8_t> digest = ApiComponent(
        std::vector<uint8_t>(canonical_digest.begin(), canonical_digest.end()));
    std::array<uint8_t, 64> signature{};
    CryptoPPSha256Context hash_context;

    {
        ScopedRng failing_rng(&FailingRng);
        EXPECT_EQ(uECC_sign(private_key.data(), digest.data(), digest.size(),
                            signature.data(), uECC_secp256r1()),
                  0);
        EXPECT_EQ(uECC_sign_deterministic(private_key.data(), digest.data(), digest.size(),
                                          &hash_context.uecc, signature.data(),
                                          uECC_secp256r1()),
                  0);
    }
    EXPECT_EQ(uECC_get_rng(), original);
#else
    GTEST_SKIP() << "secp256r1 is disabled";
#endif
}
