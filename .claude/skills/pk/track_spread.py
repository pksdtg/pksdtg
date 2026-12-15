#!/usr/bin/env python3
"""Track an open NIFTY credit spread (sell one option, buy a further one as the hedge).

    python3 track_spread.py --expiry 08-Dec-2026 --type PE --short 25500 --long 25300 \
        --credit 42.50 --lots 2 --nifty-exit 25600 --events

The spread's value is what closing it costs now: buy back the short leg at its ask and
sell the long leg at its bid. P&L = (credit - value) x units. With --events it prints an
EVENT line, once each, for: the spread value at the max-loss level (default: config
max_loss_per_trade_usd), NIFTY's 5-minute close past --nifty-exit, NIFTY near the short
strike, the profit target (value at or under --take, default 35% of the credit), P&L
crossing another Rs 1,000 step, and the expiry-day close-out reminder (after 14:45 on
expiry day). Exit code 0 when there is an EVENT. It reads prices only; it never places
or changes an order.
"""
import argparse
import datetime
import importlib.util
import json
import os
import sys

SKILLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("piyush", os.path.join(SKILLS, "trader-piyush", "piyush.py"))
piyush = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(piyush)
sys.path.insert(0, SKILLS)
import trader_market  # noqa: E402

STATE = "trader/state/track_spread.json"
LOT = 65
STEP = 1000


def rs(x):
    return "{:+,.0f}".format(x)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--expiry", required=True)
    ap.add_argument("--type", choices=["CE", "PE"], required=True)
    ap.add_argument("--short", type=float, required=True, help="strike sold")
    ap.add_argument("--long", type=float, required=True, help="strike bought (the hedge)")
    ap.add_argument("--credit", type=float, help="net credit per unit at entry (credit spread)")
    ap.add_argument("--debit", type=float, help="net debit per unit at entry (debit spread: bull call / bear put); "
                    "the NIFTY exit is then read on the close (after 15:20), as a daily-close stop")
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--nifty-exit", type=float, help="exit if a 5-minute NIFTY bar closes past this level")
    ap.add_argument("--take", type=float, help="profit target: spread value to close at (default 35%% of the credit)")
    ap.add_argument("--max-loss", type=float, help="rupees (default: config max_loss_per_trade_usd)")
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--state", default=STATE)
    ap.add_argument("--events", action="store_true")
    a = ap.parse_args(argv)
    if (a.credit is None) == (a.debit is None):
        ap.error("give exactly one of --credit or --debit")
    debit = a.debit is not None
    now, cfg = piyush.parse_now(None), piyush.read_config(a.config)
    qty = a.lots * LOT
    max_loss = a.max_loss if a.max_loss is not None else float(cfg["max_loss_per_trade_usd"])
    width = abs(a.short - a.long)
    if debit:  # value = what the position is worth (sell long at bid, buy back short at ask)
        stop_value = round(a.debit - max_loss / qty, 2)
        take = a.take if a.take is not None else round(a.debit + (width - a.debit) * 0.65, 2)
    else:
        stop_value = round(a.credit + max_loss / qty, 2)
        take = a.take if a.take is not None else round(a.credit * 0.35, 2)

    rec = trader_market.NSESession().api("option-chain-v3?type=Indices&symbol=NIFTY&expiry=%s" % a.expiry)["records"]
    by = {float(r["strikePrice"]): r for r in rec["data"]}
    sl, ll = (by.get(a.short) or {}).get(a.type) or {}, (by.get(a.long) or {}).get(a.type) or {}
    if not sl.get("lastPrice") or not ll.get("lastPrice"):
        print("track_spread.py: a leg is missing from NSE's chain for %s" % a.expiry, file=sys.stderr)
        return 2
    s_ask = sl.get("sellPrice1") or sl["lastPrice"]
    l_bid = ll.get("buyPrice1") or ll["lastPrice"]
    value = (l_bid - s_ask) if debit else (s_ask - l_bid)
    pnl = ((value - a.debit) if debit else (a.credit - value)) * qty
    spot = rec["underlyingValue"]
    m = piyush.evaluate("NIFTY 50", piyush.fetch_bars(piyush.INDEX), now)
    side = "up" if (m["st_fast"][1] and m["st_slow"][1] and m["rsi"] > 50 and m["smi"] > m["signal"]) else \
        "down" if (not m["st_fast"][1] and not m["st_slow"][1] and m["rsi"] < 50 and m["smi"] < m["signal"]) else "mixed"
    expiry_day = datetime.datetime.strptime(a.expiry, "%d-%b-%Y").date()

    kind = ("bull call" if a.type == "CE" else "bear put") if debit else ("bull put" if a.type == "PE" else "bear call")
    print("%s %s spread %s: BUY %g / SELL %g x %d lot(s), %s %.2f | value now %.2f (long bid %.2f, short ask %.2f) | P&L Rs %s"
          % (a.expiry, a.type, kind, a.long, a.short, a.lots, "debit" if debit else "credit", a.debit if debit else a.credit,
             value, l_bid, s_ask, rs(pnl)))
    if debit:
        print("levels: take profit at value %.2f (Rs %s) | Rs %s loss at value %.2f | NIFTY close exit %s | max loss Rs %s, max profit Rs %s"
              % (take, rs((take - a.debit) * qty), "{:,.0f}".format(max_loss), stop_value,
                 "%.0f" % a.nifty_exit if a.nifty_exit else "-", rs(-a.debit * qty), rs((width - a.debit) * qty)))
    else:
        print("levels: take profit at value %.2f (Rs %s) | Rs %s max loss at value %.2f | NIFTY exit %s | max possible loss Rs %s"
              % (take, rs((a.credit - take) * qty), "{:,.0f}".format(max_loss), stop_value,
                 "%.0f" % a.nifty_exit if a.nifty_exit else "-", rs(-(width - a.credit) * qty)))
    print("NIFTY %.2f (5-min %s bar close %.2f): Supertrends %s/%s, RSI %.1f, SMI %.1f vs signal %.1f -> %s | %.0f points from the short strike"
          % (spot, m["bar"].strftime("%H:%M"), m["close"], "up" if m["st_fast"][1] else "down",
             "up" if m["st_slow"][1] else "down", m["rsi"], m["smi"], m["signal"], side, abs(spot - a.short)))
    if not a.events:
        return 0
    try:
        with open(a.state, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        st = {}
    key = "%s|%s|%g|%g|%s%.2f|%d" % (a.expiry, a.type, a.short, a.long, "D" if debit else "", a.debit if debit else a.credit, a.lots)
    seen = st.get(key, {"flags": [], "band": 0})
    flags, events = set(seen["flags"]), []
    if debit:  # a bull call loses below the exit, a bear put above it; read on the day's close
        past_exit = a.nifty_exit and now.time() >= datetime.time(15, 20) and (
            (a.type == "CE" and m["close"] < a.nifty_exit) or (a.type == "PE" and m["close"] > a.nifty_exit))
        near = False
    else:
        past_exit = a.nifty_exit and ((a.type == "PE" and m["close"] < a.nifty_exit) or (a.type == "CE" and m["close"] > a.nifty_exit))
        near = abs(spot - a.short) <= 100
    checks = [
        ("stop", (value <= stop_value) if debit else (value >= stop_value), "spread value %.2f reached the Rs %s max-loss level %.2f: per the plan close both legs now"
         % (value, "{:,.0f}".format(max_loss), stop_value)),
        ("nifty", bool(past_exit), "NIFTY 5-minute close %.2f is past the exit level %.0f: per the plan close both legs"
         % (m["close"], a.nifty_exit or 0)),
        ("near", near, "NIFTY %.2f is within 100 points of the short strike %g: danger zone" % (spot, a.short)),
        ("take", (value >= take) if debit else (value <= take), "spread value %.2f is at the profit target %.2f: you can close both legs and keep about Rs %s"
         % (value, take, "{:,.0f}".format(pnl))),
        ("expiry", now.date() == expiry_day and now.time() >= datetime.time(14, 45),
         "expiry day: close both legs before 15:00"),
    ]
    for name, cond, text in checks:
        if cond and name not in flags:
            events.append(text)
            flags.add(name)
        elif not cond and name in ("near", "nifty"):
            flags.discard(name)
    band = int(pnl // STEP) if pnl >= 0 else -int(-pnl // STEP)
    if band != seen["band"]:
        events.append("P&L now Rs %s" % rs(pnl))
    st[key] = {"flags": sorted(flags), "band": band}
    os.makedirs(os.path.dirname(a.state), exist_ok=True)
    with open(a.state, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1)
    for e in events:
        print("EVENT " + e)
    print("PUSH NIFTY %g/%g%s spread %.2f P&L Rs %s%s" % (a.short, a.long, a.type, value, rs(pnl),
                                                        (" | " + events[0])[:140] if events else ""))
    return 0 if events else 1


if __name__ == "__main__":
    sys.exit(main())
