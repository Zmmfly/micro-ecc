#include "main.hpp"
#include "uECC.h"

TEST(keygen, generate)
{
    uECC_Curve curve = uECC_secp256r1();
    uint8_t private_key[32];
    uint8_t public_key[64];

    int result = uECC_make_key(public_key, private_key, curve);
    ASSERT_EQ(result, 1);
}
