"""Weekly NIFTY iron condor backtest on daily closes.

Option prices are not in free history, so each leg is priced with Black-Scholes from that
day's NIFTY close and India VIX (a small put skew added). That is an estimate, not a fill.

Entry: every Tuesday close (next trading day on a holiday), expiry the next Tuesday
(previous trading day on a holiday). Short strikes k% out of the money, long wings W
points further. Exits checked on daily closes: profit take, stop on a multiple of the
credit, stop on a rupee loss, else settle at the expiry close.

  python3 -I tools/condor_backtest.py [--k 1.0 1.5 2.0] [--wing 200] [--lot 65]
  nifty.algo reel rule: --mode vix --k 1.0 --wing 200 --entry-day 4   (add --trading-days for the
  stricter price that leaves weekend decay out; the truth sits between the two)
"""
import argparse, datetime as dt, json, math, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--k", type=float, nargs="+", default=[1.0, 1.5, 2.0])
ap.add_argument("--wing", type=int, default=200)
ap.add_argument("--lot", type=int, default=65)
ap.add_argument("--slip", type=float, default=1.0, help="rupees per unit per leg each way")
ap.add_argument("--charges", type=float, default=250.0, help="rupees per condor round trip")
ap.add_argument("--range", default="2y")
ap.add_argument("--max-vix", type=float, default=None, help="skip weeks when India VIX is above this at entry")
ap.add_argument("--mode", choices=["pct", "vix"], default="pct",
                help="pct: --k is percent out of the money; vix: --k multiplies the VIX range S*VIX*sqrt(days/365)")
ap.add_argument("--entry-day", type=int, default=1, help="entry weekday, 0=Mon ... 4=Fri; expiry is the next Tuesday")
ap.add_argument("--trading-days", action="store_true",
                help="time to expiry in trading days / 252 instead of calendar days / 365 (no weekend decay in the price)")
ap.add_argument("--weeks", action="store_true", help="print every week of the main rule")
a = ap.parse_args()


def get(sym):
    u = "https://query2.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d" % (sym, a.range)
    r = json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())
    r = r["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    tz = dt.timezone(dt.timedelta(hours=5, minutes=30))
    return {dt.datetime.fromtimestamp(t, tz).date(): c for t, c in zip(r["timestamp"], q["close"]) if c}


N, V = get("%5ENSEI"), get("%5EINDIAVIX")
days = sorted(d for d in N if d in V)
R = 0.065


def cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, iv, typ):
    if T <= 0:
        return max(S - K, 0) if typ == "C" else max(K - S, 0)
    s = iv * math.sqrt(T)
    d1 = (math.log(S / K) + (R + iv * iv / 2) * T) / s
    d2 = d1 - s
    c = S * cdf(d1) - K * math.exp(-R * T) * cdf(d2)
    return c if typ == "C" else c - S + K * math.exp(-R * T)


def tyears(d0, d1):
    if a.trading_days:
        return sum(1 for x in days if d0 < x <= d1) / 252.0
    return (d1 - d0).days / 365.0


def condor(S, T, vix, sp, lp, sc, lc):
    """Value per unit of short (sp put, sc call) minus long wings; puts carry skew."""
    v = vix / 100.0
    return (bs(S, sp, T, v + 0.015, "P") - bs(S, lp, T, v + 0.03, "P")
            + bs(S, sc, T, v - 0.01, "C") - bs(S, lc, T, v - 0.015, "C"))


def weeks():
    out = []
    for d in [d for d in days if d.weekday() == a.entry_day]:
        nxt = d + dt.timedelta(days=(1 - d.weekday()) % 7 or 7)
        exp = max((x for x in days if x <= nxt), default=None)
        if exp is None or exp <= d or nxt > days[-1]:
            continue
        out.append((d, exp))
    return out


def run(k, profit_take=None, stop_mult=None, stop_rs=None, verbose=False):
    rows = []
    for d, exp in weeks():
        if a.max_vix and V[d] > a.max_vix:
            continue
        S = N[d]
        if a.mode == "vix":  # strikes just outside spot +- k * S * VIX * sqrt(calendar days / 365)
            half = k * S * V[d] / 100 * math.sqrt((exp - d).days / 365.0)
            sp, sc = math.floor((S - half) / 50) * 50, math.ceil((S + half) / 50) * 50
        else:
            sp = round(S * (1 - k / 100) / 50) * 50
            sc = round(S * (1 + k / 100) / 50) * 50
        lp, lc = sp - a.wing, sc + a.wing
        T = tyears(d, exp)
        credit = condor(S, T, V[d], sp, lp, sc, lc) - 4 * a.slip
        if credit <= 0:
            continue
        exit_v, why, when = None, "expiry", exp
        for x in days:
            if x <= d or x > exp:
                continue
            if x == exp:
                Sx = N[x]
                exit_v = (max(sp - Sx, 0) - max(lp - Sx, 0) + max(Sx - sc, 0) - max(Sx - lc, 0))
                break
            val = condor(N[x], tyears(x, exp), V[x], sp, lp, sc, lc) + 4 * a.slip
            pnl = (credit - val) * a.lot
            if profit_take and val <= credit * (1 - profit_take):
                exit_v, why, when = val, "profit", x
                break
            if (stop_mult and val >= credit * stop_mult) or (stop_rs and -pnl >= stop_rs):
                exit_v, why, when = val, "stop", x
                break
        pnl = (credit - exit_v) * a.lot - a.charges
        rows.append((d, exp, S, N[exp], sp, sc, credit, pnl, why, when))
        if verbose:
            print("  %s->%s NIFTY %.0f->%.0f  short %d/%d  credit %.1f  %-6s %s  P&L %+7.0f"
                  % (d, exp, S, N[exp], sp, sc, credit, why, when, pnl))
    return rows


def stats(rows):
    p = [r[7] for r in rows]
    eq, peak, dd = 0, 0, 0
    for x in p:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    wins = [x for x in p if x > 0]
    return {"weeks": len(p), "win%": 100.0 * len(wins) / len(p), "total": sum(p), "avg": sum(p) / len(p),
            "best": max(p), "worst": min(p), "max_dd": dd,
            "avg_win": sum(wins) / max(len(wins), 1), "avg_loss": sum(x for x in p if x <= 0) / max(len(p) - len(wins), 1)}


print("NIFTY weekly iron condor, %s to %s, lot %d, wings %d pts, slippage Rs %.1f/leg, charges Rs %.0f/trade"
      % (days[0], days[-1], a.lot, a.wing, a.slip, a.charges))
print("Prices are Black-Scholes estimates from India VIX, not real fills; exits on daily closes only.\n")
rules = [("hold to expiry", {}),
         ("take 50% profit", {"profit_take": 0.5}),
         ("stop at 2x credit", {"stop_mult": 2.0}),
         ("50% profit + 2x stop", {"profit_take": 0.5, "stop_mult": 2.0}),
         ("50% profit + Rs 2,000 stop", {"profit_take": 0.5, "stop_rs": 2000}),
         ("50% profit + Rs 3,000 stop", {"profit_take": 0.5, "stop_rs": 3000})]
for k in a.k:
    print(("Short strikes outside %.2fx the VIX range:" if a.mode == "vix" else "Short strikes %.1f%% out of the money:") % k)
    for name, kw in rules:
        s = stats(run(k, **kw))
        print("  %-28s weeks %3d  win %4.0f%%  total %+8.0f  avg %+6.0f  avg win %+5.0f  avg loss %+6.0f  worst %+7.0f  max drawdown %6.0f"
              % (name, s["weeks"], s["win%"], s["total"], s["avg"], s["avg_win"], s["avg_loss"], s["worst"], s["max_dd"]))
    print()
if a.weeks:
    print("Every week, %.1f%%, 50%% profit + Rs 3,000 stop:" % a.k[0])
    run(a.k[0], profit_take=0.5, stop_rs=3000, verbose=True)
