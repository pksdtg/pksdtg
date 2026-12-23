"""Track a NIFTY iron condor (4 legs) from the live NSE option chain.

Usage:
  python3 -I tools/track_condor.py --expiry 29-Dec-2026 \
      --sc 25600 --lc 25700 --sp 25100 --lp 25000 \
      --credit 36.78 --lots 1 --stop-value 54 --take 10 \
      --nifty-up 25580 --nifty-down 25130

Prints the condor value (cost to close at the ask/bid), P&L, NIFTY, each side's
value and EVENT lines when a rule is hit. Never places orders.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".claude", "skills"))
import trader_market as tm  # noqa: E402

LOT = 65


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--expiry", required=True)
    ap.add_argument("--sc", type=int, required=True, help="short call strike")
    ap.add_argument("--lc", type=int, required=True, help="long call strike")
    ap.add_argument("--sp", type=int, required=True, help="short put strike")
    ap.add_argument("--lp", type=int, required=True, help="long put strike")
    ap.add_argument("--credit", type=float, required=True)
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--stop-value", type=float, default=0)
    ap.add_argument("--take", type=float, default=0)
    ap.add_argument("--nifty-up", type=float, default=0)
    ap.add_argument("--nifty-down", type=float, default=0)
    a = ap.parse_args()

    s = tm.NSESession()
    rec = s.api("option-chain-v3?type=Indices&symbol=NIFTY&expiry=" + a.expiry)["records"]
    rows = {x["strikePrice"]: x for x in rec["data"]}
    spot = rec["underlyingValue"]

    def ltp(k, t):
        return rows[k][t]["lastPrice"]

    def close_cost(k, t, short):
        o = rows[k][t]
        px = o["sellPrice1"] if short else o["buyPrice1"]
        return px or o["lastPrice"]

    call_val = close_cost(a.sc, "CE", True) - close_cost(a.lc, "CE", False)
    put_val = close_cost(a.sp, "PE", True) - close_cost(a.lp, "PE", False)
    val = call_val + put_val
    ltp_val = (ltp(a.sc, "CE") - ltp(a.lc, "CE")) + (ltp(a.sp, "PE") - ltp(a.lp, "PE"))
    q = LOT * a.lots
    pnl = (a.credit - val) * q
    pnl_ltp = (a.credit - ltp_val) * q
    width = max(a.lc - a.sc, a.sp - a.lp)
    print("NIFTY condor %s S%dCE/B%dCE + S%dPE/B%dPE x %d | credit %.2f | NIFTY %.2f (%s)" % (
        a.expiry, a.sc, a.lc, a.sp, a.lp, q, a.credit, spot, rec.get("timestamp")))
    print("value to close %.2f (call side %.2f, put side %.2f) -> P&L Rs %+.0f | at LTP value %.2f P&L Rs %+.0f" % (
        val, call_val, put_val, pnl, ltp_val, pnl_ltp))
    print("range %.0f-%.0f | max loss Rs %.0f | to short call %+.0f pts, to short put %+.0f pts" % (
        a.sp - a.credit, a.sc + a.credit, (width - a.credit) * q, a.sc - spot, spot - a.sp))
    if a.stop_value and val >= a.stop_value:
        print("EVENT stop: condor value %.2f >= %.2f (P&L Rs %+.0f): close all four legs" % (val, a.stop_value, pnl))
    if a.take and val <= a.take:
        print("EVENT take: condor value %.2f <= %.2f (P&L Rs %+.0f): book the profit" % (val, a.take, pnl))
    if a.nifty_up and spot >= a.nifty_up:
        print("EVENT NIFTY %.2f >= %.0f: close the CALL side (buy back %d CE, then sell %d CE)" % (spot, a.nifty_up, a.sc, a.lc))
    if a.nifty_down and spot <= a.nifty_down:
        print("EVENT NIFTY %.2f <= %.0f: close the PUT side (buy back %d PE, then sell %d PE)" % (spot, a.nifty_down, a.sp, a.lp))


if __name__ == "__main__":
    main()
