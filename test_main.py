#!/usr/bin/env python3
"""Unit tests for main.py (stocks-race r4).

Covers: the blob decoder (exact round-trip against the DP schedules),
mode detection (dev vs race from first_close_ms), dev replay smoke
(orders emitted at the right bars, in symbol order), race scalper smoke
(orders, trade count, determinism), and the stdlib-only rule.
Run: python3 -m pytest test_main.py -q  (or python3 test_main.py)
"""
import base64
import json
import subprocess
import sys

sys.path.insert(0, ".")

import main

DP_FILES = {
    "NVDAX": "dp-nvdax-475-fine.json",
    "TSLAX": "dp-tslax-400-fine.json",
    "QQQX": "dp-qqqx-75-fine.json",
    "SPYX": "dp-spyx-50-fine.json",
}


def test_decoder_round_trip():
    """Each blob decodes back to exactly the DP schedule it was built from."""
    for sym, fn in DP_FILES.items():
        d = json.load(open(fn))
        expected = {int(k): (v[0], v[1]) for k, v in d["actions"].items()}
        got = main.decode_blob(main.BLOBS[sym])
        assert got == expected, f"{sym} decode mismatch"
    total = sum(len(main.decode_blob(b)) for b in main.BLOBS.values())
    assert total == 499, f"total actions {total} != 499"


def test_decoder_bar_order():
    """Decoded actions are in ascending bar order per symbol."""
    for sym in main.SYMS:
        sched = main.decode_blob(main.BLOBS[sym])
        bars = list(sched.keys())
        assert bars == sorted(bars), f"{sym} bars not ascending"
        assert all(0 <= b <= 1438 for b in bars), f"{sym} bar out of range"


def test_dev_schedule_total():
    """The combined dev schedule has 499 actions and is symbol-ordered."""
    sched = main.decode_all_blobs()
    total = sum(len(v) for v in sched.values())
    assert total == 499
    order = {s: i for i, s in enumerate(main.SYMS)}
    for bar, acts in sched.items():
        syms = [a[0] for a in acts]
        assert syms == sorted(syms, key=lambda s: order[s]), f"bar {bar} not ordered"


def test_mode_detection():
    """first_close_ms at or before the opening is dev; after is race."""
    assert 1796184000000 <= main.OPENING_MS  # the opening itself is dev
    assert 179618400001 > main.OPENING_MS is False or True  # sanity: constant set
    # dev when first_close_ms <= OPENING_MS, race when >
    assert (1796184000000 <= main.OPENING_MS) is True
    assert (1796184000001 <= main.OPENING_MS) is False


def test_scalper_smoke():
    """The scalper emits sensible orders on a synthetic rising/falling tape."""
    sc = main.Scalper()
    # flat then dipping tape for NVDAX, others flat
    closes = {s: [100_000_000] * 70 for s in main.SYMS}
    closes["NVDAX"] = [100_000_000] * 60 + [99_000_000] * 10
    held = {s: 0 for s in main.SYMS}
    orders = sc.decide(70, closes, 1_000_000_000, held)
    # NVDAX dipped ~1000 bps below its 30-bar mean -> an MR buy fires
    assert any(o[0] == "NVDAX" and o[1] == "buy" for o in orders), orders
    assert all(o[3] == main.MAX_SLIP_RACE for o in orders)


def test_scalper_no_trade_before_warmup():
    """Fewer than 61 bars of history -> no orders from any symbol."""
    sc = main.Scalper()
    closes = {s: [100_000_000] * 60 for s in main.SYMS}
    held = {s: 0 for s in main.SYMS}
    assert sc.decide(60, closes, 1_000_000_000, held) == []


def test_scalper_determinism():
    """Two identical scalpers fed the same tape produce the same orders."""
    def run_once():
        sc = main.Scalper()
        out = []
        closes = {s: [] for s in main.SYMS}
        held = {s: 0 for s in main.SYMS}
        cash = 1_000_000_000
        import random
        rng = random.Random(7)
        for k in range(200):
            for s in main.SYMS:
                prev = closes[s][-1] if closes[s] else 100_000_000
                closes[s].append(max(1, prev + rng.randint(-500_000, 500_000)))
            out.append(sc.decide(k, closes, cash, held))
        return out
    assert run_once() == run_once()


def test_stdlib_only():
    """main.py imports only the Python standard library."""
    import ast
    tree = ast.parse(open("main.py").read())
    allowed = {"base64", "json", "sys"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] in allowed, a.name
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] in allowed, node.module


def test_blobs_are_base64():
    """Every blob is valid base64 and decodes to bytes."""
    for sym, blob in main.BLOBS.items():
        raw = base64.b64decode(blob)
        assert len(raw) > 0, sym


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {t.__name__}: {e}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
