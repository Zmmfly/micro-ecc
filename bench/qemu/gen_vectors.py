#!/usr/bin/env python3
"""Generate the benchmark fixtures consumed by bench/qemu/bench.c.

Design rules (see bench/qemu/vectors/PROVENANCE.md):

* Expected values (public keys, shared secrets, signatures) are produced by the
  independent pure-Python elliptic-curve implementation in this file.  Only the
  Python standard library is used.  uECC is never executed or consulted, so a
  wrong uECC implementation cannot define its own "expected" answer.
* Scalars are typical dense values with high bits set (n/3, n/5, n/7, ...),
  not d=1 or other small scalars, because small scalars take a shortcut through
  the co-Z ladder and would hide real work.
* The message representative is chosen so that it is already < n, which makes
  every compared revision take the same bits2int path (old revisions do not
  reduce a full-width hash modulo n; a fixture with e >= n would change which
  arithmetic the revision performs).
* For secp160r1 the order n is 161 bits while the API encodes components in 20
  bytes; the fixture search requires r < 2^160 and s < 2^160 so nothing is
  truncated and no retry loop is entered.

Run:  python3 bench/qemu/gen_vectors.py
"""

import argparse
import hashlib
import json
import os
import sys

# ---------------------------------------------------------------------------
# Curves (standard published domain parameters)
# ---------------------------------------------------------------------------


class Curve(object):
    def __init__(self, cid, name, p, a, b, gx, gy, n, num_bytes, num_n_bits):
        self.id = cid
        self.name = name
        self.p = p
        self.a = a % p
        self.b = b
        self.gx = gx
        self.gy = gy
        self.n = n
        self.num_bytes = num_bytes
        self.num_n_bits = num_n_bits
        self.num_words = (num_bytes + 3) // 4
        self.num_n_bytes = (num_n_bits + 7) // 8
        self.num_n_words = (num_n_bits + 31) // 32
        self.g = (gx, gy)


CURVES = [
    Curve(
        1, "secp160r1",
        p=0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF7FFFFFFF,
        a=-3,
        b=0x1C97BEFC54BD7A8B65ACF89F81D4D4ADC565FA45,
        gx=0x4A96B5688EF573284664698968C38BB913CBFC82,
        gy=0x23A628553168947D59DCC912042351377AC5FB32,
        n=0x0100000000000000000001F4C8F927AED3CA752257,
        num_bytes=20, num_n_bits=161,
    ),
    Curve(
        2, "secp192r1",
        p=0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFFFFFFFFFFFF,
        a=-3,
        b=0x64210519E59C80E70FA7E9AB72243049FEB8DEECC146B9B1,
        gx=0x188DA80EB03090F67CBF20EB43A18800F4FF0AFD82FF1012,
        gy=0x07192B95FFC8DA78631011ED6B24CDD573F977A11E794811,
        n=0xFFFFFFFFFFFFFFFFFFFFFFFF99DEF836146BC9B1B4D22831,
        num_bytes=24, num_n_bits=192,
    ),
    Curve(
        3, "secp224r1",
        p=0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF000000000000000000000001,
        a=-3,
        b=0xB4050A850C04B3ABF54132565044B0B7D7BFD8BA270B39432355FFB4,
        gx=0xB70E0CBD6BB4BF7F321390B94A03C1D356C21122343280D6115C1D21,
        gy=0xBD376388B5F723FB4C22DFE6CD4375A05A07476444D5819985007E34,
        n=0xFFFFFFFFFFFFFFFFFFFFFFFFFFFF16A2E0B8F03E13DD29455C5C2A3D,
        num_bytes=28, num_n_bits=224,
    ),
    Curve(
        4, "secp256r1",
        p=0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF,
        a=-3,
        b=0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B,
        gx=0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
        gy=0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
        n=0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551,
        num_bytes=32, num_n_bits=256,
    ),
    Curve(
        5, "secp256k1",
        p=0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F,
        a=0,
        b=7,
        gx=0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
        gy=0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8,
        n=0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141,
        num_bytes=32, num_n_bits=256,
    ),
]

MAX_BYTES = 32
MAX_NBYTES = 32
MAX_PUB = 64
MAX_RNG = 32


# ---------------------------------------------------------------------------
# Independent group arithmetic (affine, modular inverse from pow())
# ---------------------------------------------------------------------------


def pinv(x, m):
    return pow(x % m, -1, m)


def is_on_curve(P, c):
    if P is None:
        return True
    x, y = P
    return (y * y - (x * x * x + c.a * x + c.b)) % c.p == 0


def padd(P, Q, c):
    if P is None:
        return Q
    if Q is None:
        return P
    x1, y1 = P
    x2, y2 = Q
    if x1 == x2:
        if (y1 + y2) % c.p == 0 or y1 == 0:
            return None
        lam = (3 * x1 * x1 + c.a) * pinv(2 * y1, c.p) % c.p
    else:
        lam = (y2 - y1) * pinv(x2 - x1, c.p) % c.p
    x3 = (lam * lam - x1 - x2) % c.p
    y3 = (lam * (x1 - x3) - y1) % c.p
    return (x3, y3)


def pmul(k, P, c):
    """Double-and-add.  Not constant time; only used offline to build fixtures."""
    R = None
    Q = P
    while k > 0:
        if k & 1:
            R = padd(R, Q, c)
        Q = padd(Q, Q, c)
        k >>= 1
    return R


def x_be(P, c):
    return P[0].to_bytes(c.num_bytes, "big")


def point_be(P, c):
    return x_be(P, c) + P[1].to_bytes(c.num_bytes, "big")


# ---------------------------------------------------------------------------
# uECC message-representative semantics (bits2int)
# ---------------------------------------------------------------------------


def msg_repr(hash_bytes, c):
    """Replicate uECC's bits2int (clamp, right shift, one subtraction).

    The fixtures below assert the result is < n, which makes the old revisions
    (no reduction for a full-width hash) and the current revision agree on the
    message representative.
    """
    hs = hash_bytes[:c.num_n_bytes]
    v = int.from_bytes(hs, "big")
    shift = len(hs) * 8 - c.num_n_bits
    if shift > 0:
        v >>= shift
    if v >= c.n:
        v -= c.n
    return v


def ecdsa_verify_independent(e, r, s, Q, c):
    """Standard verification formula, used only to cross-check the fixture."""
    if not (0 < r < c.n and 0 < s < c.n):
        return False
    w = pinv(s, c.n)
    u1 = (e * w) % c.n
    u2 = (r * w) % c.n
    P = padd(pmul(u1, c.g, c), pmul(u2, Q, c), c)
    if P is None:
        return False
    return P[0] % c.n == r


# ---------------------------------------------------------------------------
# Fixture construction
# ---------------------------------------------------------------------------


def le_words(v):
    return v.to_bytes(MAX_RNG, "little")


def build(curve):
    c = curve
    # --- self checks on the domain parameters -----------------------------
    assert is_on_curve(c.g, c), "%s: G is not on the curve" % c.name
    assert pmul(c.n, c.g, c) is None, "%s: n*G is not the point at infinity" % c.name

    m = min(c.p, c.n)

    # Dense, typical scalars: n/3, n/5, n/7.  Never 1 or a tiny value.
    d = c.n // 3
    k = c.n // 5
    peer_d = c.n // 7
    for nm, v in (("d", d), ("k", k), ("peer_d", peer_d)):
        assert 0 < v < c.n, "%s: %s out of range" % (c.name, nm)

    # Benchmark-only deterministic RNG schedule.  Every entry is < min(p, n)
    # so it is valid for both the "top = n" and the "top = p" draws, and dense
    # enough to look like a real random draw.
    rng_vals = [k, m // 11, m // 13, (2 * m) // 3]
    for v in rng_vals:
        assert 0 < v < m, "%s: rng entry out of range" % c.name

    Q = pmul(d, c.g, c)
    P_peer = pmul(peer_d, c.g, c)
    S1 = pmul(d, P_peer, c)
    S2 = pmul(peer_d, Q, c)
    assert S1 == S2 and S1 is not None, "%s: ECDH asymmetry" % c.name

    # --- hash / nonce search ---------------------------------------------
    limit = 1 << (8 * c.num_bytes)
    chosen = None
    for i in range(4096):
        seed = ("micro-ecc qemu bench fixtures v1|%s|%d" % (c.name, i)).encode()
        h = hashlib.sha256(seed).digest()[:c.num_bytes]
        e = msg_repr(h, c)
        if e == 0 or e >= c.n:
            continue
        R = pmul(k, c.g, c)
        r = R[0] % c.n
        if r == 0 or r >= limit:
            continue
        s = (pinv(k, c.n) * (e + r * d)) % c.n
        if s == 0 or s >= limit:
            continue
        if not ecdsa_verify_independent(e, r, s, Q, c):
            continue
        chosen = (i, h, e, r, s)
        break
    if chosen is None:
        raise SystemExit("%s: no usable fixture hash found" % c.name)

    hi, h, e, r, s = chosen

    # --- make_key: the first RNG draw becomes the private key ------------
    mk_priv = rng_vals[0]
    mk_pub = pmul(mk_priv, c.g, c)
    assert mk_pub is not None

    return {
        "name": c.name,
        "curve_id": c.id,
        "num_bytes": c.num_bytes,
        "num_n_bytes": c.num_n_bytes,
        "num_words": c.num_words,
        "num_n_words": c.num_n_words,
        "hash_size": c.num_bytes,
        "hash_search_index": hi,
        "e": e,
        "priv_d": d.to_bytes(c.num_n_bytes, "big"),
        "pub_d": point_be(Q, c),
        "peer_priv": peer_d.to_bytes(c.num_n_bytes, "big"),
        "peer_pub": point_be(P_peer, c),
        "secret": x_be(S1, c),
        "hash": h,
        "sig_r": r.to_bytes(c.num_bytes, "big"),
        "sig_s": s.to_bytes(c.num_bytes, "big"),
        "mk_priv": mk_priv.to_bytes(c.num_n_bytes, "big"),
        "mk_pub": point_be(mk_pub, c),
        "pub_d1": point_be(c.g, c),
        "rng": [le_words(v) for v in rng_vals],
        "scalars": {
            "d": hex(d),
            "k": hex(k),
            "peer_priv": hex(peer_d),
            "rng": [hex(v) for v in rng_vals],
            "e": hex(e),
            "r": hex(r),
            "s": hex(s),
        },
    }


# ---------------------------------------------------------------------------
# Emit C header
# ---------------------------------------------------------------------------

HDR = """/* AUTO-GENERATED by bench/qemu/gen_vectors.py -- DO NOT EDIT BY HAND.
 *
 * Independent fixtures for the bare-metal QEMU benchmark.  See
 * bench/qemu/vectors/PROVENANCE.md for the generation rules and limits.
 *
 * fixture_id %(fid)s
 */
#ifndef BENCH_VECTORS_H
#define BENCH_VECTORS_H

#include <stdint.h>

#define BENCH_MAX_BYTES  %(max_bytes)d
#define BENCH_MAX_NBYTES %(max_nbytes)d
#define BENCH_MAX_PUB    %(max_pub)d
#define BENCH_MAX_RNG    %(max_rng)d
#define BENCH_NUM_CURVES %(ncurves)d
#define BENCH_FIXTURE_ID "%(fid)s"
#define BENCH_FIXTURE_GENERATOR "bench/qemu/gen_vectors.py"

typedef struct {
    const char *name;
    unsigned curve_id;
    unsigned num_bytes;
    unsigned num_n_bytes;
    unsigned num_words;
    unsigned num_n_words;
    unsigned hash_size;
    uint8_t priv_d[BENCH_MAX_NBYTES];
    uint8_t pub_d[BENCH_MAX_PUB];
    uint8_t peer_priv[BENCH_MAX_NBYTES];
    uint8_t peer_pub[BENCH_MAX_PUB];
    uint8_t secret[BENCH_MAX_BYTES];
    uint8_t hash[BENCH_MAX_BYTES];
    uint8_t sig_r[BENCH_MAX_BYTES];
    uint8_t sig_s[BENCH_MAX_BYTES];
    uint8_t mk_priv[BENCH_MAX_NBYTES];
    uint8_t mk_pub[BENCH_MAX_PUB];
    uint8_t pub_d1[BENCH_MAX_PUB];
    /* Deterministic benchmark-only RNG schedule (native little-endian words).
       Not a security RNG and not a source of entropy; every timed iteration
       restarts at index 0 so each iteration sees the same values. */
    uint8_t rng[4][BENCH_MAX_RNG];
} bench_vector_t;

static const bench_vector_t bench_vectors[BENCH_NUM_CURVES] = {
"""

FIELDS = (
    ("priv_d", MAX_NBYTES),
    ("pub_d", MAX_PUB),
    ("peer_priv", MAX_NBYTES),
    ("peer_pub", MAX_PUB),
    ("secret", MAX_BYTES),
    ("hash", MAX_BYTES),
    ("sig_r", MAX_BYTES),
    ("sig_s", MAX_BYTES),
    ("mk_priv", MAX_NBYTES),
    ("mk_pub", MAX_PUB),
    ("pub_d1", MAX_PUB),
)


def fmt_bytes(name, data, width):
    body = ", ".join("0x%02x" % b for b in data)
    if len(data) < width:
        body += ", " + ", ".join(["0x00"] * (width - len(data)))
    return "        .%s = { %s }," % (name, body)


def fmt_rng(rng):
    out = ["            { %s }," % ", ".join("0x%02x" % b for b in entry)
           for entry in rng]
    return "        .rng = {\n%s\n        }," % "\n".join(out)


def emit_c(vectors, fid):
    parts = [HDR % {
        "fid": fid,
        "max_bytes": MAX_BYTES,
        "max_nbytes": MAX_NBYTES,
        "max_pub": MAX_PUB,
        "max_rng": MAX_RNG,
        "ncurves": len(vectors),
    }]
    for v in vectors:
        parts.append("    {")
        parts.append('        .name = "%s",' % v["name"])
        parts.append("        .curve_id = %d," % v["curve_id"])
        parts.append("        .num_bytes = %d," % v["num_bytes"])
        parts.append("        .num_n_bytes = %d," % v["num_n_bytes"])
        parts.append("        .num_words = %d," % v["num_words"])
        parts.append("        .num_n_words = %d," % v["num_n_words"])
        parts.append("        .hash_size = %d," % v["hash_size"])
        for field, width in FIELDS:
            parts.append(fmt_bytes(field, v[field], width))
        parts.append(fmt_rng(v["rng"]))
        parts.append("    },")
    parts.append("};\n")
    parts.append("#endif /* BENCH_VECTORS_H */\n")
    return "\n".join(parts)


def serializable(v):
    out = {}
    for k in v:
        if k == "scalars":
            continue
        val = v[k]
        if isinstance(val, bytes):
            out[k] = val.hex()
        elif k == "rng":
            out[k] = [e.hex() for e in val]
        else:
            out[k] = val
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="bench/qemu/vectors/bench_vectors.h")
    ap.add_argument("--audit", default="build/qemu-firmware/vectors.json")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    vectors = [build(c) for c in CURVES]

    payload = json.dumps([serializable(v) for v in vectors],
                         sort_keys=True).encode()
    fid = hashlib.sha256(payload).hexdigest()[:16]

    if args.audit:
        d = os.path.dirname(args.audit)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with open(args.audit, "w") as f:
            json.dump({"fixture_id": fid, "curves": [
                dict(scalars=v["scalars"], **serializable(v)) for v in vectors]},
                f, indent=1, sort_keys=True)
        if not args.quiet:
            print("audit: %s" % args.audit)

    text = emit_c(vectors, fid)
    d = os.path.dirname(args.out)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    if os.path.exists(args.out):
        with open(args.out) as f:
            if f.read() == text:
                if not args.quiet:
                    print("%s unchanged (fixture_id %s)" % (args.out, fid))
                return 0
    with open(args.out, "w") as f:
        f.write(text)
    if not args.quiet:
        print("wrote %s (fixture_id %s)" % (args.out, fid))
        for v in vectors:
            print("  %-10s hash#%-4d e<n=True r<s<2^%d" % (
                v["name"], v["hash_search_index"], 8 * v["num_bytes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
