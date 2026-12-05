"""Pins keccak.keccak256 against official Keccak vectors and against viem.

The viem rows were produced with the same call the OPS layer uses to build a
real invoiceRef, keccak256(stringToHex(id)) (ops/src/data/invoices.ts), so a
drift here is a drift from the deployed invoice identity, not just from a spec.
"""

import hashlib
import unittest

from keccak import OUTPUT_BYTES, RATE_BYTES, keccak256, keccak256_hex

# Official Keccak-256 vectors.
OFFICIAL = {
    "": "0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470",
    "abc": "0x4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45",
    "testing": "0x5f16f4c7f149ac4f9510d9cf8cf384038ad348b3bcdc01915f95de12df9d1b02",
    "The quick brown fox jumps over the lazy dog":
        "0x4d741b6f1eb29cb2a9b9911c82f56fa8d73b04959d3d9d222895df6c0b28aa15",
}

# Produced by viem: keccak256(stringToHex(id)). Covers plain ASCII IDs, a real
# fixture ID, a case/whitespace variant pair, multibyte UTF-8, a zero-width
# space, and an input longer than the 136-byte rate (multi-block absorption).
VIEM = {
    "andina-1042": "0xa826f9b93be349446439879cc586854685891fdff1deec15f56a36082abb62cc",
    "FC-A-1": "0x0ebbfa74b43ab7ffd3d8c0f2c026741323abc2ab24a155d4eaf55c682626156a",
    "fc-a-1 ": "0x8cb9b9069b41272fae71b9d716fd55d5e06c967bd99fa04c35ffbaf25a0717b7",
    "NF-e 123": "0xd4423e9c77bfda2508f0178c53a6746567665d798e86ad8f8ee646f469e16894",
    "Ñoño-Ü-факт-1":
        "0x43c4a58095cac165df3b4f4414e574e9fe42797e864f63e22fbf3fe164f58a57",
    "FC​-A-1": "0x53562054611bc085fffb79ffe75c1c3a4c7887479a4ffd00bbd5ccf2bde572f2",
    "a" * 200: "0x96ea54061def936c4be90b518992fdc6f12f535068a256229aca54267b4d084d",
}


class KeccakVectorTests(unittest.TestCase):
    def test_official_vectors(self):
        for text, expected in OFFICIAL.items():
            with self.subTest(text=text[:20]):
                self.assertEqual(keccak256_hex(text.encode("utf-8")), expected)

    def test_viem_vectors(self):
        for text, expected in VIEM.items():
            with self.subTest(text=text[:20]):
                self.assertEqual(keccak256_hex(text.encode("utf-8")), expected)

    def test_is_not_fips202_sha3(self):
        """The reason this module exists: hashlib would silently give a
        different digest, and the lookup would never match the chain."""
        self.assertNotEqual(keccak256(b"").hex(), hashlib.sha3_256(b"").hexdigest())
        self.assertNotEqual(keccak256(b"abc").hex(), hashlib.sha3_256(b"abc").hexdigest())

    def test_digest_shape(self):
        digest = keccak256(b"abc")
        self.assertIsInstance(digest, bytes)
        self.assertEqual(len(digest), OUTPUT_BYTES)
        self.assertEqual(keccak256_hex(b"abc"), "0x" + digest.hex())
        self.assertEqual(len(keccak256_hex(b"abc")), 66)

    def test_block_boundaries(self):
        """One byte below, at, and above the rate: the padding path that a
        hand-written sponge is most likely to get wrong."""
        for length in (RATE_BYTES - 1, RATE_BYTES, RATE_BYTES + 1, 2 * RATE_BYTES):
            with self.subTest(length=length):
                self.assertEqual(len(keccak256(b"x" * length)), OUTPUT_BYTES)
        # Distinct lengths must not collide into the same digest.
        digests = {keccak256(b"x" * n) for n in (135, 136, 137, 272)}
        self.assertEqual(len(digests), 4)

    def test_bytearray_and_memory_are_accepted_or_rejected_explicitly(self):
        self.assertEqual(keccak256(bytearray(b"abc")), keccak256(b"abc"))
        for bad in ("abc", 1, None, ["a"]):
            with self.subTest(bad=bad):
                with self.assertRaises(TypeError):
                    keccak256(bad)


if __name__ == "__main__":
    unittest.main()
