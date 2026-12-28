"""
Read the order records that cpp/build/itch_queue writes (orders.bin.gz).

The file is gzip: a 16-byte header (b"ALQS", version, record size, 0, as
little-endian uint32) followed by fixed 104-byte records, one per order that
joined its side's best price inside the study window. The layout mirrors
QueueRecord in cpp/include/alphaloop/itch_queue.hpp; both sides are tested
against the same offsets.

Prices are book levels (a cent above $1); midpoints are in half levels (best
bid plus best ask). NO_PRICE and NO_MID mark a missing value.
"""

from __future__ import annotations

import gzip
from collections.abc import Iterator
from pathlib import Path

import numpy as np

MAGIC = b"ALQS"
VERSION = 1
HEADER_BYTES = 16
NO_PRICE = np.iinfo(np.int32).min
NO_MID = np.iinfo(np.int32).min

# Outcome codes.
OPEN, FILLED, CANCELLED, REPLACED = 0, 1, 2, 3
# Flag bits.
IMPROVES, ATTRIBUTED, AGE_MISSING, LOCKED_OR_CROSSED = 1, 2, 4, 8

DTYPE = np.dtype(
    {
        "names": [
            "ref", "add_time", "end_time", "first_fill_time",
            "price", "own_best_before", "other_best", "mid2_at_fill",
            "mid2_after_1s", "mid2_after_10s", "mid2_after_60s",
            "shares", "ahead_orders", "ahead_shares", "ahead_attributed_shares",
            "filled_shares", "filled_at_price",
            "ahead_mean_age_ms", "ahead_weighted_age_ms",
            "locate", "side", "outcome", "flags",
        ],
        "formats": [
            "<u8", "<u8", "<u8", "<u8",
            "<i4", "<i4", "<i4", "<i4",
            "<i4", "<i4", "<i4",
            "<u4", "<u4", "<u4", "<u4",
            "<u4", "<u4",
            "<f4", "<f4",
            "<u2", "u1", "u1", "u1",
        ],
        "offsets": [
            0, 8, 16, 24,
            32, 36, 40, 44,
            48, 52, 56,
            60, 64, 68, 72,
            76, 80,
            84, 88,
            92, 94, 95, 96,
        ],
        "itemsize": 104,
    }
)


def _check_header(raw: bytes, path: Path) -> None:
    if len(raw) < HEADER_BYTES:
        raise ValueError(f"{path}: shorter than the header")
    if raw[:4] != MAGIC:
        raise ValueError(f"{path}: not an itch_queue record file")
    version, size = np.frombuffer(raw[4:12], dtype="<u4")
    if version != VERSION or size != DTYPE.itemsize:
        raise ValueError(
            f"{path}: record version {version}, size {size}; "
            f"this reader knows version {VERSION}, size {DTYPE.itemsize}"
        )


def iter_records(path: str | Path, chunk: int = 1_000_000) -> Iterator[np.ndarray]:
    """Yield the records in arrays of at most `chunk`, so a large day never
    has to fit in memory at once."""
    path = Path(path)
    with gzip.open(path, "rb") as f:
        _check_header(f.read(HEADER_BYTES), path)
        while True:
            raw = f.read(chunk * DTYPE.itemsize)
            if not raw:
                return
            if len(raw) % DTYPE.itemsize:
                raise ValueError(f"{path}: ends inside a record")
            yield np.frombuffer(raw, dtype=DTYPE)


def read_records(path: str | Path) -> np.ndarray:
    """All records of one file, as one structured array."""
    parts = list(iter_records(path))
    return np.concatenate(parts) if parts else np.empty(0, dtype=DTYPE)
