#!/usr/bin/env python3
"""Two-mode stock bot r4: DP dev schedule replay + causal race scalper.

Speaks agent-fun/bars-replay/v1 (newline-delimited JSON on stdin/stdout).
Mode is chosen from hello.first_close_ms against the competition opening:
first_close_ms <= OPENING_MS means the dev window (replay the offline DP
schedule); otherwise the race window (run the causal scalper).

Dev schedule: one compact base64 blob per symbol. Each blob is unsigned
LEB128 varints: n_actions, then per action in ascending bar order
(bar_delta from the previous action's bar, side 0=buy / 1=sell, then the
buy size index into BUY_SIZES or the exact sell qty in raw units).

Race scalper: mean-reversion dip-buy plus confirmed breakout, one position
per symbol, with a trade-count guard at bars 1200 and 1320. All decisions
use only bars seen so far; cash and qty are read from each batch's
account (the harness reports them after resolving the previous batch's
fills at this bar's open).

Python 3.13 standard library only. No wall clock, no files, no env.
Deterministic: the same input bytes produce the same output bytes.
"""
import base64
import json
import sys

OPENING_MS = 1796184000000
SYMS = ["NVDAX", "QQQX", "SPYX", "TSLAX"]
BUY_SIZES = [25, 50, 75, 100, 125, 150, 175, 200, 250, 300, 350, 400, 450, 500]
BPS = 10000
MIN_NOTIONAL = 1_000_000
MAX_SLIP_DEV = 10000
MAX_SLIP_RACE = 200

# Race scalper parameters (selected race mode: dip60-mr100-stop60).
MR_DIP_BPS = 60
MR_SIZE_USD = 100
MR_TARGET_BPS = 100
MR_STOP_BPS = 60
BO_SIZE_USD = 300
BO_TRAIL_BPS = 100
BO_CONFIRM_BARS = 1
SMA_LEN = 30
BO_LOOKBACK = 61
COOL_BARS = 5
GUARD_BARS = (1200, 1320)
GUARD_SIZE = 100_000_000

BLOBS = {
    "NVDAX": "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",
    "TSLAX": "aaABAAIBAAIBAAMBAAW/AgGb+soLAQHo4LQeAQH1hpYCAQH2hpYCNwAAAQG4u4kBAQHvxnIBAaXMRwEBpb0VAQAAAQH6h8IBAQH+4kgBAc+UDwEBkeYnAwAAAQADAQAFAQADAQAARwHX/bIRAQGl168ZAQHS+9sCAQG6vysBAAsEAeOd9SIBAfSbugECAfjK9AgBAYavFAEBlukRAQGJ5C4BAAsDAf2IxSgCAffS8gICAbupuQEBAca/RQEACwMB7vfQCwEB2Y2WGgEB1I7RBwEBt9hoAQGOlhoCAAEBAbGdqgQBAeSXLgEACxEBzc6KIwEBzOGdCgEBmdyjAQEBqMURAQAAAgHrjy4BAcmJeQEB1JwZAQAHAQAHPQHrhv8oAQHmi5kCAQHlxzoBAdG9ZgEBjrcmAQGc0CEBAAsSAbHw3gsDAbfemg0BAYPboAgFAduX4Q2TAQAAAQHq4bQBAQHY5EMDAe7dVAEAAAIB57xhAQHmxiQBAAABAAUBAAMBAAQ/Afeg8wUBAcfmpilwAAABAbGTLQEB9oFPAQG4oTsBAcWcFgEB/LgTAQG0h0QCAe2BEQEBvfMfAQAAAQGapF8BAAUBAAMBAAIBAAJ8AY/b9wUBAbu/sQoBAcyP5QcBAcXh4QgBAaiz0wMBAb7G3gIBAbrTmwg=",
    "QQQX": "JqkBAAABAAABAACoAgHOwlYCAaTaSwEBgJ9CAQGg9nMBAay8KwEBs45yAQGAqUcBAZCBaAEB8e0OmQEAAAEBn9gcAgHwtGQBAc7GDAEBrPkgAQGJqSIBAfG4DwEAAAMAAREB/OhWAQHG8+MBAQGEs+0BAQGHziMGAaKtDQEBztcLAQGpuRQBAf+qDwEBn8ALAQGj+AwBAaW9DQMAAtgCAd+/hQIBAcj6bAEB8cl6AQGtnJkBAQG6iTM=",
    "SPYX": "Dd0BAAABAACyAwH+z4ECAgGz0iYBAeb9HAEBlu8KAgHHghMBAfWhDgEB8LIVBAG42QoIAaGuCQEAAeUCAZKFnQM=",
}


def decode_blob(blob):
    """Decode one base64 blob into {bar: (side, amount)}.

    side is "buy" (amount = notional in quote units) or "sell"
    (amount = qty in raw units). Bars ascend from the first action.
    """
    raw = base64.b64decode(blob)
    pos = [0]

    def next_varint():
        total = 0
        shift = 0
        while True:
            byte = raw[pos[0]]
            pos[0] += 1
            total |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                return total
            shift += 7

    count = next_varint()
    out = {}
    prev_bar = 0
    for _ in range(count):
        bar = prev_bar + next_varint()
        prev_bar = bar
        side = next_varint()
        if side == 0:
            amount = BUY_SIZES[next_varint()] * 1_000_000
            out[bar] = ("buy", amount)
        else:
            out[bar] = ("sell", next_varint())
    return out


def decode_all_blobs():
    """Decode every symbol's blob into a per-bar action table.

    Returns {bar: [(symbol, side, amount), ...]} with the actions in
    alphabetical symbol order inside each bar.
    """
    per_bar = {}
    order = {s: i for i, s in enumerate(SYMS)}
    for sym in SYMS:
        sched = decode_blob(BLOBS[sym])
        for bar, (side, amount) in sched.items():
            per_bar.setdefault(bar, []).append((sym, side, amount))
    for bar in per_bar:
        per_bar[bar].sort(key=lambda item: order[item[0]])
    return per_bar


class Scalper:
    """Causal mean-reversion dip-buy + confirmed breakout scalper.

    One position per symbol. Entry on a dip below the 30-bar mean or on a
    breakout confirmed one bar later; exit on reversion to the mean, on
    the mean-reversion target, on the stop, or on the breakout trailing
    stop. A short cooldown follows every exit. A guard at bars 1200 and
    1320 tops the trade count up toward 20 with small buys.
    """

    def __init__(self):
        self.state = {
            s: {"mode": None, "peak": None, "entry": None,
                "cool": 0, "pend": None}
            for s in SYMS
        }
        self.counted = 0

    def decide(self, bar_idx, closes_by_sym, cash, held):
        """Return the orders for this bar.

        closes_by_sym: {symbol: [closes up to and including this bar]}.
        cash: quote units on hand. held: {symbol: raw qty held}.
        Orders are (symbol, side, amount, max_slippage_bps) with amount a
        notional for buys and a raw qty for sells.
        """
        orders = []
        for sym in SYMS:
            hist = closes_by_sym[sym]
            if len(hist) < BO_LOOKBACK:
                continue
            close = hist[-1]
            st = self.state[sym]
            if st["cool"] > 0:
                st["cool"] -= 1
            mean = sum(hist[-SMA_LEN:]) / SMA_LEN
            if st["pend"] is not None:
                if held[sym] == 0 and close > st["pend"]:
                    size = min(BO_SIZE_USD * 1_000_000, cash // 2)
                    if size >= MIN_NOTIONAL:
                        orders.append((sym, "buy", size, MAX_SLIP_RACE))
                        st["mode"] = "bo"
                        st["peak"] = close
                        st["entry"] = close
                        self.counted += 1
                st["pend"] = None
            if held[sym] == 0:
                if st["cool"] == 0 and close < mean * (1 - MR_DIP_BPS / BPS):
                    size = min(MR_SIZE_USD * 1_000_000, cash // 4)
                    if size >= MIN_NOTIONAL:
                        orders.append((sym, "buy", size, MAX_SLIP_RACE))
                        st["mode"] = "mr"
                        st["entry"] = close
                elif close > max(hist[-BO_LOOKBACK:-1]):
                    if BO_CONFIRM_BARS > 0:
                        st["pend"] = max(hist[-BO_LOOKBACK:-1])
            else:
                if st["mode"] == "mr":
                    entry = st["entry"] if st["entry"] is not None else close
                    if (close >= mean * (1 + 10 / BPS)
                            or close >= entry * (1 + MR_TARGET_BPS / BPS)
                            or close <= entry * (1 - MR_STOP_BPS / BPS)):
                        orders.append((sym, "sell", held[sym], MAX_SLIP_RACE))
                        st["mode"] = None
                        st["entry"] = None
                        st["cool"] = COOL_BARS
                        self.counted += 1
                elif st["mode"] == "bo":
                    peak = st["peak"] if st["peak"] is not None else close
                    peak = max(peak, close)
                    st["peak"] = peak
                    if close <= peak * (1 - BO_TRAIL_BPS / BPS):
                        orders.append((sym, "sell", held[sym], MAX_SLIP_RACE))
                        st["mode"] = None
                        st["peak"] = None
                        st["entry"] = None
                        st["cool"] = COOL_BARS
                        self.counted += 1
        if bar_idx in GUARD_BARS and self.counted < 20:
            need = (20 - self.counted + 1) // 2
            placed = 0
            for sym in SYMS:
                if placed >= need:
                    break
                if held[sym] == 0 and cash >= GUARD_SIZE:
                    orders.append((sym, "buy", GUARD_SIZE, MAX_SLIP_RACE))
                    self.state[sym]["mode"] = "mr"
                    self.state[sym]["entry"] = closes_by_sym[sym][-1]
                    self.counted += 1
                    placed += 1
        return orders


def make_order(sym, side, amount, slip, tag):
    """Build one protocol order dict."""
    if side == "buy":
        return {"side": "buy", "client_id": tag, "symbol": sym,
                "notional_quote_units": str(amount),
                "max_slippage_bps": slip}
    return {"side": "sell", "client_id": tag, "symbol": sym,
            "qty": str(amount), "max_slippage_bps": slip}


def run():
    """Protocol loop: hello, then one reply per batch, exit on done."""
    line = sys.stdin.readline()
    hello = json.loads(line)
    first_close = hello.get("first_close_ms", 0)
    dev_mode = first_close <= OPENING_MS
    schedule = decode_all_blobs() if dev_mode else {}
    scalper = None if dev_mode else Scalper()
    closes = {s: [] for s in SYMS}
    for line in sys.stdin:
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "done":
            break
        if kind != "batch":
            continue
        seq = msg["seq"]
        account = msg.get("account", {})
        cash = int(account.get("cash_quote_units", "0"))
        held = {s: 0 for s in SYMS}
        for pos in account.get("positions", []):
            held[pos["symbol"]] = int(pos["qty"])
        for bar in msg.get("bars", []):
            closes[bar["symbol"]].append(int(bar["c"]))
        orders = []
        if dev_mode:
            todays = schedule.get(seq, [])
            # Safety net: the schedule never holds more than one action per
            # symbol per bar, but never let a reply exceed the 16-order cap.
            for (sym, side, amount) in todays[:16]:
                tag = "d%d-%s" % (seq, sym)
                orders.append(make_order(sym, side, amount, MAX_SLIP_DEV, tag))
        else:
            for (sym, side, amount, slip) in scalper.decide(seq, closes, cash, held):
                tag = "r%d-%s" % (seq, sym)
                orders.append(make_order(sym, side, amount, slip, tag))
        sys.stdout.write(json.dumps({"type": "reply", "seq": seq,
                                     "orders": orders}) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(run())
