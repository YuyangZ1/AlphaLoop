"""
The queue study's record file (queue_study/records.py) and an end-to-end run
of the C++ tool itch_queue on a small synthetic ITCH day.

The tool is looked for in cpp/build (a local build) and cpp/build-py (where
scripts/build_kernel.sh builds every target). Without it the end-to-end test
is skipped locally; in CI, ALPHALOOP_REQUIRE_KERNEL=1 turns the skip into a
failure.
"""

from __future__ import annotations

import gzip
import json
import os
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest

from queue_study import records as qr

ROOT = Path(__file__).resolve().parent.parent
TOOLS = [ROOT / "cpp" / "build" / "itch_queue", ROOT / "cpp" / "build-py" / "itch_queue"]
TOOL = next((t for t in TOOLS if t.exists()), TOOLS[0])

# The same offsets as QueueRecordLayout.OffsetsAreFixed in
# cpp/tests/test_itch_queue.cpp.
OFFSETS = {
    "ref": 0, "add_time": 8, "end_time": 16, "first_fill_time": 24,
    "price": 32, "own_best_before": 36, "other_best": 40, "mid2_at_fill": 44,
    "mid2_after_1s": 48, "mid2_after_10s": 52, "mid2_after_60s": 56,
    "shares": 60, "ahead_orders": 64, "ahead_shares": 68,
    "ahead_attributed_shares": 72, "filled_shares": 76, "filled_at_price": 80,
    "ahead_mean_age_ms": 84, "ahead_weighted_age_ms": 88,
    "locate": 92, "side": 94, "outcome": 95, "flags": 96,
}


def test_dtype_matches_the_cpp_layout() -> None:
    assert qr.DTYPE.itemsize == 104
    assert {name: qr.DTYPE.fields[name][1] for name in qr.DTYPE.names} == OFFSETS


def _write(path: Path, header: bytes, body: bytes) -> None:
    with gzip.open(path, "wb") as f:
        f.write(header + body)


def _header(version: int = qr.VERSION, size: int = 104) -> bytes:
    return qr.MAGIC + struct.pack("<3I", version, size, 0)


def test_reads_records_in_chunks(tmp_path: Path) -> None:
    recs = np.zeros(5, dtype=qr.DTYPE)
    recs["ref"] = [1, 2, 3, 4, 5]
    recs["mid2_after_60s"] = qr.NO_MID
    recs["ahead_mean_age_ms"] = 1.5
    path = tmp_path / "orders.bin.gz"
    _write(path, _header(), recs.tobytes())
    chunks = list(qr.iter_records(path, chunk=2))
    assert [len(c) for c in chunks] == [2, 2, 1]
    back = qr.read_records(path)
    assert back.tolist() == recs.tolist()


def test_an_empty_file_has_no_records(tmp_path: Path) -> None:
    path = tmp_path / "orders.bin.gz"
    _write(path, _header(), b"")
    assert len(qr.read_records(path)) == 0


@pytest.mark.parametrize(
    "header, body, message",
    [
        (b"XXXX" + bytes(12), b"", "not an itch_queue record file"),
        (_header(version=2), b"", "record version 2"),
        (_header(size=96), b"", "size 96"),
        (b"ALQS", b"", "shorter than the header"),
        (_header(), bytes(150), "ends inside a record"),
    ],
)
def test_rejects_files_it_cannot_read(tmp_path: Path, header: bytes, body: bytes, message: str) -> None:
    path = tmp_path / "orders.bin.gz"
    _write(path, header, body)
    with pytest.raises(ValueError, match=message):
        qr.read_records(path)


# ---- End to end ---------------------------------------------------------------------

def _hdr(kind: str, locate: int, ts: int) -> bytes:
    return kind.encode() + struct.pack(">HH", locate, 0) + ts.to_bytes(6, "big")


def _px(dollars: float) -> int:
    return round(dollars * 10_000)


def _level(dollars: float) -> int:
    p = _px(dollars)
    return p if p < 10_000 else 10_000 + (p - 10_000) // 100


def _t(h: int, m: int, s: float = 0) -> int:
    return round(((h * 60 + m) * 60 + s) * 1e9)


class Day:
    """A synthetic ITCH 5.0 day, length-prefixed as NASDAQ's files are."""

    def __init__(self) -> None:
        self.msgs: list[bytes] = []

    def put(self, m: bytes) -> None:
        self.msgs.append(m)

    def event(self, ts: int, code: str) -> None:
        self.put(_hdr("S", 0, ts) + code.encode())

    def stock(self, locate: int, name: str, issue: str = "C", etp: str = "N") -> None:
        m = bytearray((_hdr("R", locate, 1) + name.ljust(8).encode()).ljust(39, b" "))
        m[26], m[33] = ord(issue), ord(etp)  # issue classification, ETP flag
        self.put(bytes(m))

    def add(self, locate: int, ts: int, ref: int, side: str, shares: int, dollars: float,
            mpid: str | None = None) -> None:
        body = struct.pack(">Q", ref) + side.encode() + struct.pack(">I", shares)
        body += b"STOCK   " + struct.pack(">I", _px(dollars))
        if mpid is None:
            self.put(_hdr("A", locate, ts) + body)
        else:
            self.put(_hdr("F", locate, ts) + body + mpid.ljust(4).encode())

    def execute(self, locate: int, ts: int, ref: int, shares: int) -> None:
        self.put(_hdr("E", locate, ts) + struct.pack(">QIQ", ref, shares, 0))

    def delete(self, locate: int, ts: int, ref: int) -> None:
        self.put(_hdr("D", locate, ts) + struct.pack(">Q", ref))

    def write(self, path: Path) -> None:
        with gzip.open(path, "wb") as f:
            for m in self.msgs:
                f.write(struct.pack(">H", len(m)) + m)


def _synthetic_day(path: Path) -> None:
    d = Day()
    d.event(_t(3, 0), "O")
    d.stock(1, "AAA")
    d.stock(2, "BBB", issue="Q", etp="Y")
    d.stock(3, "CCC")
    d.event(_t(4, 0), "S")
    d.event(_t(9, 30), "Q")
    # BBB and CCC: fewer executions than AAA; CCC is not chosen with --top 2.
    d.add(2, _t(9, 40), 100, "B", 100, 20.00)
    d.add(2, _t(9, 40), 101, "B", 100, 20.00)
    d.execute(2, _t(9, 41), 100, 100)
    d.add(3, _t(9, 40), 200, "B", 100, 30.00)
    # AAA, from 10:00 (the window opens 30 minutes after the open).
    d.add(1, _t(10, 0, 0), 2, "S", 500, 10.02)
    d.add(1, _t(10, 0, 0), 1, "B", 100, 10.00)
    d.add(1, _t(10, 0, 1), 3, "B", 200, 10.00, mpid="ABCD")
    d.add(1, _t(10, 0, 3), 4, "B", 300, 10.00)
    d.execute(1, _t(10, 0, 5), 1, 100)
    d.add(1, _t(10, 0, 7), 5, "B", 100, 9.99)  # behind the best; resolves +1 s
    d.execute(1, _t(10, 0, 20), 3, 50)         # resolves +10 s
    d.execute(1, _t(10, 1, 10), 3, 50)         # resolves +60 s
    d.event(_t(16, 0), "M")
    for locate, ref in [(1, 2), (1, 3), (1, 4), (1, 5), (2, 101), (3, 200)]:
        d.delete(locate, _t(16, 1), ref)
    d.event(_t(20, 0), "E")
    d.event(_t(20, 5), "C")
    d.write(path)


def _run(day: Path, out: Path, book: str) -> dict:
    proc = subprocess.run(
        [str(TOOL), str(day), "--out", str(out), "--top", "2", "--book", book],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads((out / "summary.json").read_text())


def test_the_tool_writes_the_records_of_a_synthetic_day(tmp_path: Path) -> None:
    if not TOOL.exists():
        msg = "itch_queue not built (cmake --build cpp/build, or scripts/build_kernel.sh)"
        if os.getenv("ALPHALOOP_REQUIRE_KERNEL") == "1":
            pytest.fail(msg, pytrace=False)
        pytest.skip(msg)
    day = tmp_path / "day.gz"
    _synthetic_day(day)
    summary = _run(day, tmp_path / "opt", "opt")
    assert summary["consistent"] is True
    assert summary["instruments"] == 2
    assert summary["window_start"] == _t(10, 0)
    assert summary["window_end"] == _t(15, 30)
    assert summary["did_not_land"] == 0
    stocks = (tmp_path / "opt" / "stocks.csv").read_text().splitlines()
    assert stocks == [
        "rank,locate,symbol,executions,issue_classification,etp",
        "1,1,AAA,3,C,N",
        "2,2,BBB,1,Q,Y",
    ]

    recs = qr.read_records(tmp_path / "opt" / "orders.bin.gz")
    by_ref = {int(r["ref"]): r for r in recs}
    assert sorted(by_ref) == [1, 2, 3, 4]  # 5 is behind the best; BBB's adds are before 10:00
    assert summary["records"] == 4

    first = by_ref[1]
    assert first["outcome"] == qr.FILLED
    assert first["flags"] & qr.IMPROVES
    assert first["mid2_at_fill"] == _level(10.00) + _level(10.02)
    assert first["mid2_after_1s"] == _level(10.00) + _level(10.02)

    joined = by_ref[4]
    assert joined["ahead_orders"] == 2
    assert joined["ahead_shares"] == 300
    assert joined["ahead_attributed_shares"] == 200
    assert joined["ahead_mean_age_ms"] == pytest.approx(2500.0)
    assert joined["outcome"] == qr.CANCELLED  # deleted after the close
    assert joined["filled_shares"] == 0

    attributed = by_ref[3]
    assert attributed["flags"] & qr.ATTRIBUTED
    assert attributed["filled_shares"] == 100
    assert attributed["first_fill_time"] == _t(10, 0, 20)
    assert attributed["mid2_after_60s"] == _level(10.00) + _level(10.02)

    # The same day on the baseline book gives the same records, byte for byte.
    _run(day, tmp_path / "map", "map")
    a = gzip.decompress((tmp_path / "opt" / "orders.bin.gz").read_bytes())
    b = gzip.decompress((tmp_path / "map" / "orders.bin.gz").read_bytes())
    assert a == b
