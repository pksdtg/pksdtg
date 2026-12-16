"""M (double top) scan on all liquid NSE stocks, daily bars: CONFIRMED (close under the neckline) and FORMING (second top in, falling toward it).

Usage: python3 -I tools/m_pattern_scan.py .claude/skills/pk/pk.py
"""
import sys, json, urllib.request, urllib.parse, datetime as dt, importlib.util
from concurrent.futures import ThreadPoolExecutor
spec = importlib.util.spec_from_file_location("pk", sys.argv[1]); pk = importlib.util.module_from_spec(spec); spec.loader.exec_module(pk)
p, tm = pk.piyush, pk.trader_market
IST = dt.timedelta(hours=5, minutes=30); now = p.parse_now(None)
def daily(sym):
    ys = urllib.parse.quote(tm.nse_yahoo(sym), safe=".^-")
    r = json.loads(urllib.request.urlopen(urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%s?range=1y&interval=1d" % ys, headers={"User-Agent": p.UA}), timeout=30).read())["chart"]["result"][0]
    q, meta, rows = r["indicators"]["quote"][0], r["meta"], []
    for i, t in enumerate(r["timestamp"]):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        d = (dt.datetime(1970, 1, 1) + dt.timedelta(seconds=t) + IST).date()
        if c is None and d == now.date() and meta.get("regularMarketPrice"):
            c = meta["regularMarketPrice"]; h = max(h or c, meta.get("regularMarketDayHigh") or c); l = min(l or c, meta.get("regularMarketDayLow") or c); o = o or c
        if None not in (o, h, l, c): rows.append((d, o, h, l, c, v or 0))
    return rows
def swings(rows, k=3):
    hs, ls = [], []
    for i in range(k, len(rows) - k):
        if rows[i][2] >= max(r[2] for r in rows[i-k:i+k+1]): hs.append(i)
        if rows[i][3] <= min(r[3] for r in rows[i-k:i+k+1]): ls.append(i)
    return hs, ls
def mtop(sym):
    try: rows = daily(sym)
    except Exception: return None
    n = len(rows)
    if n < 80: return None
    c = rows[-1][4]; best = None
    hs, ls = swings(rows[:-1])
    hs = [i for i in hs if i >= n - 90]
    for ai in range(len(hs)):
        for bi in range(ai + 1, len(hs)):
            a, b = hs[ai], hs[bi]
            if b - a < 10: continue
            h1, h2 = rows[a][2], rows[b][2]
            if abs(h1 / h2 - 1) > 0.03: continue
            top = max(h1, h2)
            if max(r[2] for r in rows[a:n]) > top * 1.01: continue          # no higher high after tops
            tr_i = min(range(a, b + 1), key=lambda i: rows[i][3]); trough = rows[tr_i][3]
            depth = (top - trough) / top
            if depth < 0.06: continue
            prior_low = min(r[3] for r in rows[max(0, a - 60):a])
            if (top - prior_low) / top < 0.10: continue                     # needs an uptrend before
            if c < trough:
                if min(r[4] for r in rows[b:n - 1]) < trough * 0.97: continue   # broke long ago
                stage = "CONFIRMED (neckline toota)"
            elif c <= top * 0.985 and c < rows[b][4] and n - 1 - b <= 25:
                stage = "FORMING (doosra top bana, neckline ki taraf)"
            else: continue
            vol1 = sum(r[5] for r in rows[a-2:a+3]); vol2 = sum(r[5] for r in rows[b-2:b+3])
            cand = dict(sym=sym, stage=stage, h1=h1, h2=h2, d1=str(rows[a][0]), d2=str(rows[b][0]), neck=trough, close=c,
                        to_neck=(c / trough - 1) * 100, depth=depth * 100, target=trough - (top - trough), vol2_vs_1=vol2 / vol1 if vol1 else 0, top=top)
            if best is None or b > best["_b"]: cand["_b"] = b; best = cand
    return best
uni = pk.liquid_universe("trader/universe.txt")[0]
with ThreadPoolExecutor(8) as ex: res = [r for r in ex.map(mtop, uni) if r]
print("checked %d stocks, M patterns %d" % (len(uni), len(res)))
for stg in ("CONFIRMED", "FORMING"):
    rs = sorted([r for r in res if r["stage"].startswith(stg)], key=lambda r: abs(r["to_neck"]))
    print("\n== %s: %d" % (stg, len(rs)))
    for r in rs[:15]:
        print("%-12s close %.2f | tops %.2f (%s) & %.2f (%s) | neckline %.2f (%+.1f%%) | depth %.0f%% | target %.2f | 2nd-top vol %.2fx" % (r["sym"], r["close"], r["h1"], r["d1"], r["h2"], r["d2"], r["neck"], r["to_neck"], r["depth"], r["target"], r["vol2_vs_1"]))
