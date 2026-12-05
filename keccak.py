"""Keccak-256 over bytes, using only the standard library.

`hashlib` cannot do this: `sha3_256` is FIPS-202 SHA3-256, which pads with
0x06. Ethereum uses the original Keccak submission, which pads with 0x01, so
the two produce different digests for the same input (compare the empty-string
vectors in `test_keccak.py`).

Scope: this computes `invoiceRef = keccak256(utf8(invoiceId))` so the MCP can
look up `PaymentBatch.executedInvoices`. It is a lookup key, never a seal and
never a signature. A wrong digest can only cause a missed detection or a
fail-closed exclusion, not an authorization.

Pinned by the official Keccak test vectors in `test_keccak.py`. Not constant
time, and not intended for secret inputs.
"""

MASK64 = (1 << 64) - 1
RATE_BYTES = 136  # 1088-bit rate for a 512-bit capacity
OUTPUT_BYTES = 32

_ROUND_CONSTANTS = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)

# _ROTATION[x][y] is the rho offset for lane (x, y).
_ROTATION = (
    (0, 36, 3, 41, 18),
    (1, 44, 10, 45, 2),
    (62, 6, 43, 15, 61),
    (28, 55, 25, 21, 56),
    (27, 20, 39, 8, 14),
)


def _rotl(value: int, shift: int) -> int:
    if shift == 0:
        return value
    return ((value << shift) | (value >> (64 - shift))) & MASK64


def _keccak_f1600(lanes: list[list[int]]) -> None:
    for round_constant in _ROUND_CONSTANTS:
        # theta
        parity = [lanes[x][0] ^ lanes[x][1] ^ lanes[x][2] ^ lanes[x][3] ^ lanes[x][4] for x in range(5)]
        delta = [parity[(x - 1) % 5] ^ _rotl(parity[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                lanes[x][y] ^= delta[x]
        # rho and pi
        shuffled = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                shuffled[y][(2 * x + 3 * y) % 5] = _rotl(lanes[x][y], _ROTATION[x][y])
        # chi
        for x in range(5):
            for y in range(5):
                lanes[x][y] = shuffled[x][y] ^ ((~shuffled[(x + 1) % 5][y] & MASK64) & shuffled[(x + 2) % 5][y])
        # iota
        lanes[0][0] ^= round_constant


def keccak256(data: bytes) -> bytes:
    """Keccak-256 digest of `data` as 32 raw bytes."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("keccak256 takes bytes")
    # Original Keccak padding: 0x01 .. 0x80, never FIPS-202's 0x06.
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % RATE_BYTES != 0:
        padded.append(0x00)
    padded[-1] ^= 0x80

    lanes = [[0] * 5 for _ in range(5)]
    for offset in range(0, len(padded), RATE_BYTES):
        block = padded[offset:offset + RATE_BYTES]
        for index in range(RATE_BYTES // 8):
            x, y = index % 5, index // 5
            lanes[x][y] ^= int.from_bytes(block[index * 8:index * 8 + 8], "little")
        _keccak_f1600(lanes)

    out = bytearray()
    while len(out) < OUTPUT_BYTES:
        for index in range(RATE_BYTES // 8):
            if len(out) >= OUTPUT_BYTES:
                break
            x, y = index % 5, index // 5
            out += lanes[x][y].to_bytes(8, "little")
        if len(out) < OUTPUT_BYTES:  # pragma: no cover - 32 < 136, never reached
            _keccak_f1600(lanes)
    return bytes(out[:OUTPUT_BYTES])


def keccak256_hex(data: bytes) -> str:
    """Keccak-256 digest as a 0x-prefixed lowercase hex string."""
    return "0x" + keccak256(data).hex()
