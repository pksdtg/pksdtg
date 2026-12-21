#!/usr/bin/env python3
"""pk: Piyush's saved condition, run as a scan.

    python3 pk.py scan                       # NIFTY 200 stocks + NIFTY options, now (IST)
    python3 pk.py scan --now "2026-11-03 11:00"
    python3 pk.py scan --new-only            # only buy signals not reported yet today (for alerts)
    python3 pk.py scan --stocks SBIN,MARICO  # a list of your own instead of NIFTY 200

The condition (trader-piyush's seven checkpoints, 5-minute bars):
  Supertrend (7, 0.8) up, Supertrend (7, 1.6) up, RSI (14) above 50, SMI (10, 3, 3, 10)
  above its signal, NIFTY 50 agrees, inside the entry window, the stop fits the max loss.

Stocks: every NIFTY 200 stock (NSE's index list), Yahoo 5-minute bars.

NIFTY options: the nearest weekly expiry from NSE's option chain, the strikes whose
premium is between Rs 100 and Rs 150 (--premium 100-150). NIFTY's direction picks the
side: both Supertrends up, RSI above 50 and SMI above its signal -> calls (CE); all
three the other way -> puts (PE); mixed -> no side. Calls and puts are both listed
(--sides auto lists only NIFTY's side); an option passes only on NIFTY's side, so
"NIFTY agrees" is one of its checkpoints.
Each option's own 5-minute chart is built from NSE's intraday prices for that
contract (today only, so the indicators need about 26 bars: after ~11:25 IST) and
checked with the same four chart checkpoints plus the entry window. Lot size from
NSE (NIFTY: 65); lots are capped at "max_option_lots" in trader/config.json (1).

The last line is a one-line summary under 200 characters, for a phone alert.
Nothing is ever placed. Exit code 0 when anything passes, 1 otherwise.
"""
import argparse
import csv
import datetime
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS = os.path.dirname(HERE)
sys.path.insert(0, SKILLS)
import trader_market  # noqa: E402
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("piyush", os.path.join(SKILLS, "trader-piyush", "piyush.py"))
piyush = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(piyush)
_sspec = importlib.util.spec_from_file_location("pk_studies", os.path.join(HERE, "studies.py"))
studies_mod = importlib.util.module_from_spec(_sspec)
_sspec.loader.exec_module(studies_mod)
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
WORKERS = 8  # parallel chart requests in --all mode: about 750 charts in 75 s


def prev_session_volumes(today):
    """{SYMBOL: shares traded} from NSE's bhavcopy of the last session before `today`."""
    import zipfile
    session = trader_market.NSESession()
    d = today - datetime.timedelta(days=1)
    for _ in range(7):
        if d.weekday() < 5 and d.isoformat() not in trader_market.NSE_HOLIDAYS:
            try:
                raw = session.get(trader_market.NSE_BHAVCOPY % d.strftime("%Y%m%d"))
                z = zipfile.ZipFile(io.BytesIO(raw))
                rows = csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8", "replace")))
                return {r["TckrSymb"]: float(r["TtlTradgVol"] or 0) for r in rows if r.get("SctySrs") in ("EQ", "BE")}
            except Exception:
                pass
        d -= datetime.timedelta(days=1)
    return {}


def liquid_universe(path, min_price=20.0, min_volume=250000, today=None):
    """--all: every stock in trader/universe.txt (scan.py universe) priced min_price or more that
    traded at least min_volume shares today or in the last session, from Yahoo's batch quotes."""
    today = today or (piyush.utc_now() + piyush.IST).date()
    spec = importlib.util.spec_from_file_location("scan", os.path.join(SKILLS, "trader-scanner", "scan.py"))
    scan = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scan)
    with open(path, encoding="utf-8") as fh:
        syms = [ln.split("|")[0].strip() for ln in fh if ln.strip()]
    data, _ = scan.fetch_spark(syms, "5d", "1d", 0.2)
    prev = prev_session_volumes(today)
    keep = []
    for sym in syms:
        meta = (data.get(sym) or {}).get("meta") or {}
        price = meta.get("regularMarketPrice")
        # early in the session today's volume is tiny: take the bigger of today's and the last session's
        vol = max(meta.get("regularMarketVolume") or 0, prev.get(sym, 0))
        if price and vol and price >= min_price and vol >= min_volume:
            keep.append((price * vol, sym))
    return [sym for _, sym in sorted(keep, reverse=True)], len(syms)

NIFTY200 = trader_market.NSE_ARCHIVES + "/content/indices/ind_nifty200list.csv"
LOTS = trader_market.NSE_ARCHIVES + "/content/fo/fo_mktlots.csv"
STATE = "trader/state/pk.json"
JOURNAL = "trader/journal.csv"
OPT_MIN_BARS = 26
# index options pk can scan: NSE symbol -> (Yahoo chart for the index's own direction, label)
INDEXES = {"NIFTY": ("^NSEI", "NIFTY 50"), "BANKNIFTY": ("^NSEBANK", "NIFTY BANK"),
           "FINNIFTY": ("NIFTY_FIN_SERVICE.NS", "NIFTY FIN SERVICES"), "MIDCPNIFTY": ("NIFTY_MID_SELECT.NS", "NIFTY MIDCAP SELECT")}
# guards learned from the journal (all overridable in trader/config.json)
GUARD_DEFAULTS = {"pk_oi_wall_gap_pct": 0.15,   # no call/long within 0.15% under the biggest call-OI strike (put: over the put wall)
                  "pk_min_stop_pct": 0.25,      # stocks: a stop closer than 0.25% is noise plus charges
                  "pk_min_reward_charges": 3.0,  # stocks: the 2R target must earn 3x the round-trip charges
                  "pk_min_option_oi": 5000,     # options: thin contracts (wide spreads, hard exits) are skipped
                  "pk_min_nifty_adx": 20,
                  "pk_tf15_indexes": ["BANKNIFTY"],
                  "pk_min_index_range_1h_pct": 0.25,  # options: index moved under 0.25% in the last hour = chop (18 Dec)
                  "pk_index_rsi_stretch": 72,
                  "pk_max_vix_rank": 50,
                  "pk_max_against_day_pct": 0.3}  # options: no call when the index is down > 0.3% on the day, no put when up > 0.3% (21 Dec review)         # options: no call with index RSI above 72, no put below 28  # 15-minute EMA (10) / MACD (12, 26, 9) / RSI (14) checkpoint, from Piyush's chart       # options: index 5-min ADX (14) under 20 is a range day; Supertrend whipsaws


def to15(bars, now):
    """Completed 5-minute bars -> completed 15-minute bars anchored at 09:15."""
    out = {}
    for b in bars:
        m = (b[0].hour * 60 + b[0].minute - 555) // 15 * 15 + 555
        k = b[0].replace(hour=m // 60, minute=m % 60)
        o = out.get(k)
        out[k] = [k, b[1], b[2], b[3], b[4]] if o is None else [k, o[1], max(o[2], b[2]), min(o[3], b[3]), b[4]]
    return [tuple(v) for k, v in sorted(out.items()) if k + datetime.timedelta(minutes=15) <= now]


def tf15_read(bars15, up=True):
    """(ok or None, text): close vs EMA (10), MACD (12, 26, 9) vs signal, RSI (14) vs 50, using what the bars allow."""
    c = [b[4] for b in bars15]
    parts, oks = [], []
    if len(c) >= 10:
        e = studies_mod.ema(c, 10)[-1]
        oks.append(c[-1] > e if up else c[-1] < e)
        parts.append("close %.2f %s EMA10 %.2f" % (c[-1], ">" if c[-1] > e else "<", e))
    if len(c) >= 35:
        m, sg = studies_mod.macd(c)
        oks.append(m[-1] > sg[-1] if up else m[-1] < sg[-1])
        parts.append("MACD %.2f vs %.2f" % (m[-1], sg[-1]))
    if len(c) >= 15:
        r = studies_mod.rsi(c)[-1]
        oks.append(r > 50 if up else r < 50)
        parts.append("RSI %.1f" % r)
    return (all(oks) if oks else None), ", ".join(parts) or "only %d bars" % len(c)


def option_bar_cache(ident, bars):
    """Keep each option's completed 5-minute bars across days, so its 15-minute MACD can be read."""
    d = os.path.join("trader", "state", "optbars")
    path = os.path.join(d, ident.replace("/", "_") + ".json")
    old = {}
    try:
        with open(path) as fh:
            old = {datetime.datetime.fromisoformat(r[0]): tuple([datetime.datetime.fromisoformat(r[0])] + r[1:]) for r in json.load(fh)}
    except (OSError, ValueError):
        pass
    for b in bars:
        old[b[0]] = tuple(b)
    allb = [old[k] for k in sorted(old)][-600:]
    try:
        os.makedirs(d, exist_ok=True)
        with open(path, "w") as fh:
            json.dump([[b[0].isoformat()] + list(b[1:5]) for b in allb], fh)
    except OSError:
        pass
    return allb


def tf15_checks(index, typ, opt_bars, cfg, now, cache={}):
    """Piyush's 15-minute checkpoint for the indexes in pk_tf15_indexes: the index and the option both agree."""
    if index not in cfg.get("pk_tf15_indexes", GUARD_DEFAULTS["pk_tf15_indexes"]):
        return [], None
    if index not in cache:
        try:
            cache[index] = to15(piyush.fetch_bars(INDEXES[index][0]), now)
        except Exception:
            cache[index] = []
    ok, txt = tf15_read(cache[index], up=(typ == "CE"))
    checks = [("%s 15-min EMA10/MACD/RSI %s" % (index, "up" if typ == "CE" else "down"), ok is True)]
    ook, otxt = tf15_read(to15(opt_bars, now), up=True)
    if ook is not None:
        checks.append(("option 15-min EMA10/MACD/RSI up", ook))
    return checks, "%s 15m: %s | option 15m: %s" % (index, txt, otxt)


def india_vix():
    """India VIX now and its change from the previous close (Yahoo, free); None when unavailable. Context only."""
    import urllib.request
    try:
        req = urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%5EINDIAVIX?range=1d&interval=5m",
                                     headers={"User-Agent": piyush.UA})
        m = json.loads(urllib.request.urlopen(req, timeout=15).read())["chart"]["result"][0]["meta"]
        return m["regularMarketPrice"], (m["regularMarketPrice"] / m["chartPreviousClose"] - 1) * 100
    except Exception:
        return None


_VIX_RANK = []


def vix_rank():
    """India VIX's place in its own 1-year daily range, 0-100 (IV Rank proxy for index options); None when
    unavailable. Low = option premiums cheap for buyers. Cached for the run."""
    if _VIX_RANK:
        return _VIX_RANK[0]
    import urllib.request
    val = None
    try:
        req = urllib.request.Request("https://query2.finance.yahoo.com/v8/finance/chart/%5EINDIAVIX?range=1y&interval=1d",
                                     headers={"User-Agent": piyush.UA})
        r = json.loads(urllib.request.urlopen(req, timeout=15).read())["chart"]["result"][0]
        closes = [c for c in r["indicators"]["quote"][0]["close"] if c]
        now = r["meta"]["regularMarketPrice"]
        lo, hi = min(closes + [now]), max(closes + [now])
        val = (now, (now - lo) / (hi - lo) * 100 if hi > lo else 50.0, lo, hi)
    except Exception:
        val = None
    _VIX_RANK.append(val)
    return val


def iv_rank_check(cfg):
    """(name, ok): buy index options only when India VIX sits in the lower part of its 1-year range.
    Missing data does not block (named n/a)."""
    mx = float(cfg.get("pk_max_vix_rank", GUARD_DEFAULTS["pk_max_vix_rank"]))
    v = vix_rank()
    if not v:
        return ("India VIX rank n/a (data missing, not blocking)", True)
    return ("India VIX rank %.0f%% of 1-yr range (%.1f-%.1f) <= %g = premiums not dear" % (v[1], v[2], v[3], mx), v[1] <= mx)


_spec_dl = importlib.util.spec_from_file_location("day_levels", os.path.join(os.path.dirname(os.path.abspath(__file__)), "day_levels.py"))
day_levels = importlib.util.module_from_spec(_spec_dl)
_spec_dl.loader.exec_module(day_levels)
_IDX_BARS = {}


def sweep_guard(index, typ, now, kinds=None):
    """(name, ok): previous-day high/low/50% sweep on an index's 15-minute bars (reel rule, 19 Dec).
    Options: used only for BANKNIFTY calls with kinds={"PDH"} (the one kind with a backtest edge). Data trouble does not block."""
    try:
        if index not in _IDX_BARS:
            _IDX_BARS[index] = piyush.fetch_bars(INDEXES.get(index, (index,))[0], rng="5d")
        n, ok, e = day_levels.sweep_check(_IDX_BARS[index], now, typ, index)
        if not ok and kinds and e and e["kind"] not in kinds:
            return ("%s %s sweep at %s against the trade, not a blocking kind here (backtest showed no edge)"
                    % (index, e["kind"], e["time"].strftime("%H:%M")), True)
        return (n, ok)
    except Exception as e:
        return ("%s day-level sweep n/a (%s, not blocking)" % (index, str(e)[:40]), True)


def regime_checks(market, cfg, typ, index="NIFTY"):
    """Two option guards from the journal: the index is not in a tight one-hour chop, and not stretched
    in the trade's direction (a call bought at index RSI 75+ or a put at 25- mostly caught the turn)."""
    m = market or {}
    need = float(cfg.get("pk_min_index_range_1h_pct", GUARD_DEFAULTS["pk_min_index_range_1h_pct"]))
    hi0 = float(cfg.get("pk_index_rsi_stretch", GUARD_DEFAULTS["pk_index_rsi_stretch"]))
    if need <= 0 and hi0 >= 100:
        return []  # both off since the 21 Dec review: blocked trades did as well as the rest
    rng = m.get("range_1h")
    hi = float(cfg.get("pk_index_rsi_stretch", GUARD_DEFAULTS["pk_index_rsi_stretch"]))
    r = m.get("rsi")
    stretch_ok = r is not None and (r <= hi if typ == "CE" else r >= 100 - hi)
    return [("%s moved %s in the last hour (%.2f%%+ = not a chop)" % (index, "n/a" if rng is None else "%.2f%%" % rng, need),
             rng is not None and rng >= need),
            ("%s RSI %s not stretched (%s %g)" % (index, "n/a" if r is None else "%.1f" % r,
                                                  "<=" if typ == "CE" else ">=", hi if typ == "CE" else 100 - hi), stretch_ok)]


def adx_check(market, cfg, index="NIFTY"):
    """(name, ok): the index's 5-minute ADX (14) shows a trend, not a range."""
    need = float(cfg.get("pk_min_nifty_adx", GUARD_DEFAULTS["pk_min_nifty_adx"]))
    v = (market or {}).get("adx")
    if need <= 0:
        return ("%s 5-min ADX %s (guard off)" % (index, "n/a" if v is None else "%.1f" % v), True)
    return ("%s 5-min ADX %s (%.0f+ = trending)" % (index, "n/a" if v is None else "%.1f" % v, need), v is not None and v >= need)


def day_move_check(market, cfg, typ, index="NIFTY"):
    """(name, ok): don't fight the day. 21 Dec review of 600 index signals (60 days): signals against a
    > 0.3% day move averaged -0.01R; dropping them (and entries before 11:00) lifted +0.18R to +0.28R."""
    lim = float(cfg.get("pk_max_against_day_pct", GUARD_DEFAULTS["pk_max_against_day_pct"]))
    v = (market or {}).get("day_move_pct")
    if lim <= 0 or v is None:
        return ("%s day move %s (not blocking)" % (index, "n/a" if v is None else "%+.2f%%" % v), True)
    ok = v >= -lim if typ == "CE" else v <= lim
    return ("%s day move %+.2f%% not against the %s (limit %g%%)" % (index, v, "call" if typ == "CE" else "put", lim), ok)


# ---------------------------------------------------------------- inputs

def load_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(path, st):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1)


def nifty200(session, st, today):
    """Cached once a day in the state file."""
    if st.get("nifty200_day") == today and st.get("nifty200"):
        return st["nifty200"]
    rows = csv.DictReader(io.StringIO(session.get(NIFTY200).decode("utf-8", "replace")))
    syms = [r["Symbol"].strip().upper() for r in rows if r.get("Symbol")]
    st["nifty200"], st["nifty200_day"] = syms, today
    return syms


def nifty_lot(session, st, today, name="NIFTY"):
    lots = st.get("lots") if st.get("lot_day") == today else None
    if not lots:
        lots = {}
        for line in session.get(LOTS).decode("utf-8", "replace").splitlines():
            cells = [c.strip() for c in line.split(",")]
            if len(cells) > 2 and cells[1] in INDEXES:
                lots[cells[1]] = int(next(c for c in cells[2:] if c.isdigit()))
        st["lots"], st["lot_day"] = lots, today
    st["lot"] = lots.get(name)
    return lots.get(name)


def day_so_far(today, path=JOURNAL, losers=False):
    """(net P&L in rupees, trades) logged in the journal for today; with losers=True also the losing trades."""
    pnl, n, lost = 0.0, 0, 0
    try:
        with open(path, encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r.get("date") == today:
                    if "RECONCILE" in (r.get("symbol") or ""):
                        try:
                            pnl += float(r.get("pnl_rs") or 0)
                        except ValueError:
                            pass
                        continue
                    n += 1
                    try:
                        v = float(r.get("pnl_rs") or 0)
                        pnl += v
                        lost += v < 0
                    except ValueError:
                        pass
    except OSError:
        pass
    return (pnl, n, lost) if losers else (pnl, n)


def charges(entry, qty, exit_price=None):
    """Zerodha-style intraday equity round trip: brokerage 0.03% or Rs 20 a side, STT 0.025% on the sell,
    exchange 0.00297%, SEBI 0.0001%, stamp 0.003% on the buy, GST 18% on brokerage + exchange + SEBI."""
    buy, sell = entry * qty, (exit_price or entry) * qty
    brok = min(20, buy * 0.0003) + min(20, sell * 0.0003)
    exch = (buy + sell) * 0.0000297
    sebi = (buy + sell) * 0.000001
    return round(brok + sell * 0.00025 + exch + sebi + buy * 0.00003 + 0.18 * (brok + exch + sebi), 2)


def guards(kind, side, spot, walls, cfg, plan=None):
    """Extra checkpoints learned from the journal. kind 'stock' or 'option'; side 'long' (calls) or 'short' (puts)."""
    g = dict(GUARD_DEFAULTS, **{k: v for k, v in cfg.items() if k in GUARD_DEFAULTS})
    out = []
    if spot and walls and walls.get("ce_wall") and walls.get("pe_wall"):
        gap = spot * g["pk_oi_wall_gap_pct"] / 100.0
        if side == "long":
            room = walls["ce_wall"] - spot
            out.append(("room under the call-OI wall", not (0 <= room < gap),
                        "NIFTY %.0f, biggest call OI at %s (%.0f points away, need %.0f+)" % (spot, walls["ce_wall"], room, gap)))
        else:
            room = spot - walls["pe_wall"]
            out.append(("room over the put-OI wall", not (0 <= room < gap),
                        "NIFTY %.0f, biggest put OI at %s (%.0f points away, need %.0f+)" % (spot, walls["pe_wall"], room, gap)))
    if kind == "stock" and plan and plan.get("qty"):
        pct = plan["risk"] / plan["entry"] * 100
        out.append(("stop at least %.2f%% away" % g["pk_min_stop_pct"], pct >= g["pk_min_stop_pct"], "stop %.2f%% away" % pct))
        ch = charges(plan["entry"], plan["qty"], plan["target"])
        gain = plan["qty"] * abs(plan["target"] - plan["entry"])
        plan["charges"] = ch
        out.append(("target beats charges %.0fx" % g["pk_min_reward_charges"], gain >= g["pk_min_reward_charges"] * ch,
                    "target Rs %.0f vs charges about Rs %.0f" % (gain, ch)))
    return out


def short_checkpoints(ev, market, cfg, now):
    """The mirror of trader-piyush's seven checkpoints, for an intraday short (MIS sell)."""
    c = [("Supertrend (7, 0.8) down", ev["st_fast"][1] is False, "line %.2f" % ev["st_fast"][0]),
         ("Supertrend (7, 1.6) down", ev["st_slow"][1] is False, "line %.2f" % ev["st_slow"][0]),
         ("RSI (14) below 50", ev["rsi"] < 50, "RSI %.2f" % ev["rsi"]),
         ("SMI below its signal", ev["smi"] < ev["signal"], "SMI %.2f, signal %.2f" % (ev["smi"], ev["signal"]))]
    ok = bool(market) and (not market["st_fast"][1]) and (not market["st_slow"][1]) and market["rsi"] < 50
    c.append(("NIFTY 50 agrees (down)", ok, "Supertrends %s/%s, RSI %.2f" % (
        "up" if market["st_fast"][1] else "down", "up" if market["st_slow"][1] else "down", market["rsi"]) if market else "no data"))
    c.append(("inside the entry window", in_window(now, cfg), "%s" % now.strftime("%a %H:%M")))
    risk = ev["st_slow"][0] - ev["close"] if ev["st_slow"][1] is False else None
    c.append(("stop fits the max loss", bool(risk and risk > 0 and cfg["max_loss_per_trade_usd"] // risk >= 1), "risk %s" % risk))
    warn = []
    if ev["smi"] < -piyush.SMI_EXTREME:
        warn.append("SMI %.1f is below -40: stretched down" % ev["smi"])
    if ev["rsi"] < 25:
        warn.append("RSI %.1f is below 25: oversold, bounces are common" % ev["rsi"])
    if ev["st_fast"][1] is False and ev["bars_since_fast_flip"] <= 2:
        warn.append("Supertrend (7, 0.8) turned down %d bar(s) ago: it can flip back" % ev["bars_since_fast_flip"])
    return c, warn


def short_plan(ev, cfg):
    entry, stop = ev["close"], int(ev["st_slow"][0] * 100 + 0.999) / 100.0
    risk = stop - entry
    cap = cfg["budget"] * cfg["max_position_pct"] / 100.0
    qty = int(min(cfg["max_loss_per_trade_usd"] // risk, cap // entry)) if risk > 0 else 0
    return {"entry": entry, "stop": stop, "risk": risk, "target": round(entry - 2 * risk, 2), "qty": qty,
            "cost": qty * entry, "max_loss": qty * risk}


def chain_walls(session, now, symbol="NIFTY", skip=0):
    """Spot, expiry and the biggest call-OI / put-OI strikes of an index's nearest live expiry."""
    info = session.api("option-chain-contract-info?symbol=%s" % symbol)
    expiries = sorted(datetime.datetime.strptime(e, "%d-%b-%Y").date() for e in info.get("expiryDates", []))
    live = [e for e in expiries if e > now.date() or (e == now.date() and now.time() < datetime.time(15, 30))]
    if not live:
        raise piyush.PiyushError("no live %s expiry in NSE's list" % symbol)
    expiry = live[min(skip, len(live) - 1)]
    chain = session.api("option-chain-v3?type=Indices&symbol=%s&expiry=%s" % (symbol, expiry.strftime("%d-%b-%Y")))
    rec = chain.get("records") or {}
    rows = rec.get("data") or []
    ce_oi = sum((r.get("CE") or {}).get("openInterest") or 0 for r in rows)
    pe_oi = sum((r.get("PE") or {}).get("openInterest") or 0 for r in rows)
    wall = lambda t: max(rows, key=lambda r: (r.get(t) or {}).get("openInterest") or 0)["strikePrice"] if rows else None
    return {"expiry": expiry, "spot": rec.get("underlyingValue"), "rows": rows,
            "pcr": pe_oi / ce_oi if ce_oi else None, "ce_wall": wall("CE"), "pe_wall": wall("PE")}


# ---------------------------------------------------------------- options

def ticks_to_bars(points, now):
    """NSE grapthData [[ms, price], ...] (IST wall clock as epoch) -> completed 5-minute OHLC."""
    bars = {}
    for ms, price in points:
        t = datetime.datetime(1970, 1, 1) + datetime.timedelta(milliseconds=ms)
        start = t.replace(second=0, microsecond=0, minute=t.minute - t.minute % 5)
        if start + piyush.BAR > now or price is None:
            continue
        b = bars.get(start)
        bars[start] = [start, price, price, price, price] if b is None else \
            [start, b[1], max(b[2], price), min(b[3], price), price]
    return [tuple(b) for _, b in sorted(bars.items())]


def in_window(now, cfg):
    """An NSE trading day, between no_entries_before and no_entries_after (09:30-15:00)."""
    lo, hi = piyush.hhmm(cfg["no_entries_before"]), piyush.hhmm(cfg["no_entries_after"])
    return now.weekday() < 5 and now.date().isoformat() not in trader_market.NSE_HOLIDAYS and lo <= now.time() <= hi


def nifty_direction(m):
    up = m["st_fast"][1] and m["st_slow"][1] and m["rsi"] > 50 and m["smi"] > m["signal"]
    down = (not m["st_fast"][1]) and (not m["st_slow"][1]) and m["rsi"] < 50 and m["smi"] < m["signal"]
    return "CE" if up else "PE" if down else None


def option_scan(session, market, now, lo, hi, cfg, lot, sides="both", min_bars=OPT_MIN_BARS, skip=0, index="NIFTY", cw=None):
    cw = cw or chain_walls(session, now, index, skip)  # skip=1: the expiry after the nearest
    expiry, rows = cw["expiry"], cw["rows"]
    rec = {"underlyingValue": cw["spot"]}
    side = nifty_direction(market) if market else None
    chain_stats = {"pcr": cw["pcr"], "ce_wall": cw["ce_wall"], "pe_wall": cw["pe_wall"]}
    out = []
    for row in rows:
        for typ in ("CE", "PE"):
            leg = row.get(typ) or {}
            ltp = leg.get("lastPrice")
            if not ltp or not lo <= ltp <= hi or (sides == "auto" and side and typ != side):
                continue
            item = {"strike": row["strikePrice"], "type": typ, "ltp": ltp, "id": leg.get("identifier"),
                    "oi": leg.get("openInterest"), "oi_change": leg.get("changeinOpenInterest"),
                    "iv": leg.get("impliedVolatility"), "volume": leg.get("totalTradedVolume"), "checks": None}
            try:
                time.sleep(0.3)
                try:
                    g = session.api("chart-databyindex?index=%s" % leg["identifier"])
                except Exception:  # NSE sometimes drops one request after a busy scan: one retry
                    time.sleep(2)
                    g = session.api("chart-databyindex?index=%s" % leg["identifier"])
                bars = ticks_to_bars(g.get("grapthData") or [], now)
                if len(bars) >= min_bars:
                    fast, slow = piyush.supertrend(bars, *piyush.ST_FAST), piyush.supertrend(bars, *piyush.ST_SLOW)
                    r = piyush.rsi([b[4] for b in bars])
                    s, sg = piyush.smi(bars, *piyush.SMI_ARGS)
                    checks = [("Supertrend (7, 0.8) up", fast[-1][1] is True), ("Supertrend (7, 1.6) up", slow[-1][1] is True),
                              ("RSI (14) above 50", r[-1] is not None and r[-1] > 50),
                              ("SMI above signal", None not in (s[-1], sg[-1]) and s[-1] > sg[-1]),
                              ("%s agrees" % index, side == typ), ("inside the entry window", in_window(now, cfg))]
                    checks += [(n, ok) for n, ok, _ in guards("option", "long" if typ == "CE" else "short", cw["spot"], cw, cfg)]
                    checks.append(adx_check(market, cfg, index))
                    checks += regime_checks(market, cfg, typ, index)
                    checks.append(day_move_check(market, cfg, typ, index))
                    checks.append(iv_rank_check(cfg))
                    if index == "BANKNIFTY" and typ == "CE":
                        # only BANKNIFTY's PDH sweep had an edge in the 19 Dec backtest (+0.40R, 22 trades): no call after it
                        checks.append(sweep_guard(index, typ, now, kinds={"PDH"}))
                    t15, item["tf15"] = tf15_checks(index, typ, option_bar_cache(leg["identifier"], bars), cfg, now)
                    checks += t15
                    checks.append(("open interest %s+" % "{:,}".format(int(cfg.get("pk_min_option_oi", GUARD_DEFAULTS["pk_min_option_oi"]))),
                                   (leg.get("openInterest") or 0) >= cfg.get("pk_min_option_oi", GUARD_DEFAULTS["pk_min_option_oi"])))
                    item.update(checks=checks, bars=len(bars), close=bars[-1][4], stop=int(slow[-1][0] * 20) / 20.0,
                                rsi=r[-1] or 0, smi=s[-1] or 0, signal=sg[-1] or 0, bar=bars[-1][0].strftime("%H:%M"),
                                studies=piyush.studies(bars)[0])
                    item["confirm"] = piyush.confirm_score(item)
                    item["pass"] = all(ok for _, ok in checks)
                    if item["pass"] and lot:
                        risk = item["close"] - item["stop"]
                        lots = int(cfg["max_loss_per_trade_usd"] // (risk * lot)) if risk > 0 else 0
                        if lots < 1:
                            item["pass"] = False
                            item["checks"].append(("1 lot fits the max loss", False))
                        lots = min(lots, int(cfg["budget"] * (1 - cfg["cash_buffer_pct"] / 100.0) // (item["close"] * lot)),
                                   int(cfg.get("max_option_lots", 1)))
                        item.update(risk=risk, target=round(item["close"] + 2 * risk, 2), lots=lots,
                                    cost=lots * lot * item["close"], max_loss=lots * lot * risk)
                else:
                    item["bars"] = len(bars)
            except Exception as e:  # one contract's chart failing must not stop the scan
                item["error"] = str(e)
            out.append(item)
    out.sort(key=lambda x: (x["type"] != side, x["type"], abs(x["ltp"] - (lo + hi) / 2)))
    return dict(chain_stats, expiry=expiry.isoformat(), spot=rec.get("underlyingValue"), side=side, options=out)


# ---------------------------------------------------------------- the scan

SHORT = {"above VWAP": "VWAP", "EMA 9 above EMA 21": "EMA", "MACD histogram above 0": "MACD",
         "ADX above 20, +DI above -DI": "ADX", "volume 1.5x the 20-bar average": "VOL"}


def short_studies(studies):
    return " ".join("%s%s" % (SHORT.get(n, n), "+" if ok else "-" if ok is not None else "?") for n, ok, _ in studies)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("scan")
    p.add_argument("--stocks", help="comma-separated NSE symbols instead of NIFTY 200")
    p.add_argument("--all", action="store_true",
                   help="every liquid NSE stock (Rs 20+, 250,000+ shares) from trader/universe.txt instead of NIFTY 200")
    p.add_argument("--universe", default="trader/universe.txt")
    p.add_argument("--now", help='India time "YYYY-MM-DD HH:MM" (default: now)')
    p.add_argument("--premium", default="100-150", help="option premium band in rupees (100-150)")
    p.add_argument("--no-options", action="store_true")
    p.add_argument("--no-stocks", action="store_true", help="options only (fast)")
    p.add_argument("--min-option-bars", type=int, default=OPT_MIN_BARS,
                   help="5-minute bars an option needs before its indicators are read (%d; 15 = earlier, rougher)" % OPT_MIN_BARS)
    p.add_argument("--next-expiry", action="store_true",
                   help="use the expiry after the nearest one (e.g. on expiry day, when premiums decay fastest)")
    p.add_argument("--sides", default="both", choices=["both", "auto"],
                   help="options to list: calls and puts (both, default) or only NIFTY's side (auto)")
    p.add_argument("--new-only", action="store_true", help="only signals not reported earlier today")
    p.add_argument("--min-confirm", type=int, default=None,
                   help="stocks also need this many of the 5 confirmations (default: config pk_min_confirm, 0)")
    p.add_argument("--index", default="NIFTY", choices=sorted(INDEXES),
                   help="index whose options to scan (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY); its own chart picks the side")
    p.add_argument("--short", action="store_true",
                   help="stocks: look for intraday shorts (the mirror condition, NIFTY down) instead of buys")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--journal", default=JOURNAL)
    p.add_argument("--state", default=STATE)
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd != "scan":
        ap.print_help()
        return 1
    t0 = time.time()
    now, cfg = piyush.parse_now(a.now), piyush.read_config(a.config)
    if a.min_confirm is None:
        a.min_confirm = int(cfg.get("pk_min_confirm", 0))
    today = now.date().isoformat()
    # daily limits from the journal: what today's closed trades left of the daily loss and the trade count
    day_pnl, day_n, day_lost = day_so_far(today, a.journal, losers=True)
    left = float(cfg.get("max_daily_loss_usd", cfg["max_loss_per_trade_usd"])) + min(day_pnl, 0)
    day_note = "today so far: %d trade(s), P&L Rs %s; daily loss left Rs %s of %s, trades left %d of %d" % (
        day_n, "{:+,.0f}".format(day_pnl), "{:,.0f}".format(max(left, 0)), "{:,.0f}".format(cfg.get("max_daily_loss_usd", 0)),
        max(int(cfg.get("max_trades_per_day", 99)) - day_n, 0), int(cfg.get("max_trades_per_day", 99)))
    target = float(cfg.get("daily_profit_target", 0) or 0)
    if target > 0:
        day_note += "; profit target Rs %s%s" % ("{:,.0f}".format(target), " (REACHED)" if day_pnl >= target else "")
    max_lost = int(cfg.get("pk_max_losing_trades", 0) or 0)
    # one-day override the user asked for: {"date": "YYYY-MM-DD", "extra_losing_trades": n}; ignored on other days
    ov = cfg.get("pk_day_override") or {}
    if max_lost and ov.get("date") == today:
        max_lost += int(ov.get("extra_losing_trades", 0) or 0)
    if max_lost:
        day_note += "; losing trades %d of %d" % (day_lost, max_lost)
    day_blocked = (left <= 0 or day_n >= int(cfg.get("max_trades_per_day", 99)) or (target > 0 and day_pnl >= target)
                   or (max_lost and day_lost >= max_lost))
    cfg["max_loss_per_trade_usd"] = max(min(float(cfg["max_loss_per_trade_usd"]), left), 0)
    st = load_state(a.state)
    seen = st.get("alerted", {}).get(today, [])
    session = trader_market.NSESession()
    try:
        universe_note = "NIFTY 200"
        if a.no_stocks:
            syms, universe_note = [], "none (--no-stocks)"
        elif a.stocks:
            syms, universe_note = [s.strip().upper() for s in a.stocks.split(",")], "your list"
        elif a.all:
            syms, total = liquid_universe(a.universe, today=now.date())
            universe_note = "all NSE: %d liquid of %d listed (Rs 20+, 250,000+ shares)" % (len(syms), total)
        else:
            syms = nifty200(session, st, today)
        market = piyush.evaluate("NIFTY 50", piyush.fetch_bars(piyush.INDEX), now)
        idx_market = market if a.index == "NIFTY" else piyush.evaluate(INDEXES[a.index][1], piyush.fetch_bars(INDEXES[a.index][0]), now)
        try:
            cw = chain_walls(session, now, a.index, 1 if a.next_expiry else 0)
        except Exception:
            cw = None
        nifty_cw = cw if a.index == "NIFTY" else None
        if nifty_cw is None and not a.no_stocks:
            try:
                nifty_cw = chain_walls(session, now, "NIFTY")
            except Exception:
                nifty_cw = None
    except Exception as e:
        print("pk.py: %s" % e, file=sys.stderr)
        return 1
    passes, failed, scanned = [], 0, 0

    sbars = {}

    def one(sym):
        try:
            sbars[sym] = piyush.fetch_bars(sym)
            return sym, piyush.evaluate(sym, sbars[sym], now)
        except Exception:
            return sym, None
    if a.all:
        with ThreadPoolExecutor(WORKERS) as pool:
            evs = list(pool.map(one, syms))
    else:
        evs = []
        for k, sym in enumerate(syms):
            if k:
                time.sleep(piyush.PAUSE)
            evs.append(one(sym))
    for sym, ev in evs:
        if ev is None:
            failed += 1
            continue
        scanned += 1
        if a.short:
            cps, warn = short_checkpoints(ev, market, cfg, now)
        else:
            cps, warn = piyush.checkpoints(ev, market, cfg, now)
        if all(c[1] for c in cps):
            pl = short_plan(ev, cfg) if a.short else piyush.plan(ev, cfg)
            g = guards("stock", "short" if a.short else "long", (nifty_cw or {}).get("spot"), nifty_cw, cfg, pl)
            if not all(ok for _, ok, _ in g) or day_blocked:
                continue
            # previous-day high/low/50% sweep on the stock's 15-minute bars (reel rule, 19 Dec): shares only
            try:
                sw_name, sw_ok, sw_ev = day_levels.sweep_check(sbars.get(sym) or [], now, "PE" if a.short else "CE", sym)
            except Exception:
                sw_name, sw_ok, sw_ev = "day-level sweep n/a", True, None
            if not sw_ok:
                continue
            if sw_ev:
                warn = list(warn) + [sw_name]
            sc = piyush.confirm_score(ev)
            if a.short:  # confirmations point the other way for a short: count the ones that are off
                sc = (sum(1 for _, ok, _ in ev.get("studies") or [] if ok is False), sc[1])
            if sc[0] >= a.min_confirm:
                passes.append({"symbol": sym, "ev": ev, "warnings": warn, "plan": pl, "confirm": sc})
    # most confirmations first, then fewest warnings, then the tightest stop as a share of the price
    passes.sort(key=lambda p: (-p["confirm"][0], len(p["warnings"]), p["plan"]["risk"] / p["plan"]["entry"]))
    opts = None
    if not a.no_options:
        lo, hi = (float(x) for x in a.premium.split("-"))
        try:
            opts = option_scan(session, idx_market, now, lo, hi, cfg, nifty_lot(session, st, today, a.index), a.sides,
                               a.min_option_bars, 1 if a.next_expiry else 0, a.index, cw)
            if day_blocked:
                for o in opts["options"]:
                    if o.get("pass"):
                        o["pass"] = False
                        o["checks"].append(("daily limits leave room", False))
        except Exception as e:
            opts = {"error": str(e)}
    opt_pass = [o for o in (opts or {}).get("options", []) if o.get("pass")]
    okey = lambda o: "O:%s%s%s" % ("" if a.index == "NIFTY" else a.index + ":", o["strike"], o["type"])
    keys = [("X:" if a.short else "S:") + p["symbol"] for p in passes] + [okey(o) for o in opt_pass]
    new = [k for k in keys if k not in seen]
    st.setdefault("alerted", {})[today] = sorted(set(seen) | set(keys))
    st["alerted"] = {d: v for d, v in st["alerted"].items() if d >= (now.date() - datetime.timedelta(days=7)).isoformat()}
    save_state(a.state, st)
    if a.new_only:
        passes = [p for p in passes if ("X:" if a.short else "S:") + p["symbol"] in new]
        opt_pass_new = [o for o in opt_pass if okey(o) in new]
    else:
        opt_pass_new = opt_pass

    if a.json:
        print(json.dumps({"now": now.isoformat(), "scanned": scanned, "failed": failed,
                          "passes": [dict(p, ev=dict(p["ev"], bar=p["ev"]["bar"].isoformat())) for p in passes],
                          "options": opts, "new": new, "day": day_note, "day_blocked": day_blocked}, indent=2, default=str))
        return 0 if (passes or opt_pass_new) else 1

    m = market
    print("pk scan, %s IST (%d s). Stocks (%s): %d of %d checked (Yahoo 5-minute bars, free, can lag)."
          % (now.strftime("%a %Y-%m-%d %H:%M"), time.time() - t0, universe_note, scanned, len(syms)))
    print("NIFTY 50 %.2f (bar %s): Supertrends %s/%s, RSI %.2f, SMI %.2f vs signal %.2f -> %s"
          % (m["close"], m["bar"].strftime("%H:%M"), "up" if m["st_fast"][1] else "down", "up" if m["st_slow"][1] else "down",
             m["rsi"], m["smi"], m["signal"],
             {"CE": "up: calls", "PE": "down: puts", None: "mixed: no side"}[nifty_direction(m)]))
    if a.index != "NIFTY":
        im = idx_market
        print("%s %.2f (bar %s): Supertrends %s/%s, RSI %.2f, SMI %.2f vs signal %.2f -> %s"
              % (INDEXES[a.index][1], im["close"], im["bar"].strftime("%H:%M"), "up" if im["st_fast"][1] else "down",
                 "up" if im["st_slow"][1] else "down", im["rsi"], im["smi"], im["signal"],
                 {"CE": "up: calls", "PE": "down: puts", None: "mixed: no side"}[nifty_direction(im)]))
    print("Daily limits (journal): %s%s" % (day_note, "  -> NO NEW TRADES TODAY" if day_blocked else ""))
    if not a.no_options:
        vx = india_vix()
        if vx:
            print("India VIX %.2f (%+.1f%% today): %s" % (vx[0], vx[1], "rising fear: premiums get dearer, buyers gain"
                  if vx[1] > 3 else "falling: premiums cheapen even if the index moves your way" if vx[1] < -3 else "steady"))
        print("IV Rank check: %s" % iv_rank_check(cfg)[0])
    if nifty_cw:
        print("Guards: NIFTY %.0f, call-OI wall %s, put-OI wall %s; no long/call within %.2f%% under the call wall, no put within"
              " %.2f%% over the put wall; options need %s; stocks need a stop %.2f%%+ away and a 2R target worth %.0fx the charges"
              % (nifty_cw["spot"] or 0, nifty_cw["ce_wall"], nifty_cw["pe_wall"],
                 cfg.get("pk_oi_wall_gap_pct", GUARD_DEFAULTS["pk_oi_wall_gap_pct"]), cfg.get("pk_oi_wall_gap_pct", GUARD_DEFAULTS["pk_oi_wall_gap_pct"]),
                 adx_check(idx_market, cfg, a.index)[0],
                 cfg.get("pk_min_stop_pct", GUARD_DEFAULTS["pk_min_stop_pct"]), cfg.get("pk_min_reward_charges", GUARD_DEFAULTS["pk_min_reward_charges"])))
    what = "shorts (MIS sell)" if a.short else "stocks"
    label = ("New %s passing all checkpoints and guards" if a.new_only else "%s passing all checkpoints and guards") % what
    label = label[0].upper() + label[1:]
    print("\n%s: %d" % (label, len(passes)))
    for p in passes:
        pl, ev = p["plan"], p["ev"]
        print("  %-11s Rs %9.2f  stop %.2f  target %.2f  risk %.2f  %d sh = Rs %s, max loss Rs %s, charges ~Rs %.0f  (RSI %.1f, SMI %.1f)"
              "  confirm %d/%d [%s]%s"
              % (p["symbol"], pl["entry"], pl["stop"], pl["target"], pl["risk"], pl["qty"], "{:,.0f}".format(pl["cost"]),
                 "{:,.0f}".format(pl["max_loss"]), pl.get("charges", 0), ev["rsi"], ev["smi"], p["confirm"][0], p["confirm"][1],
                 short_studies(ev["studies"]), ("  note: " + "; ".join(p["warnings"])) if p["warnings"] else ""))
    if a.short and passes and not cfg.get("allow_short"):
        print("  (shorting is off in trader/config.json, allow_short: false; these are for information until you switch it on)")
    if opts is not None:
        if "error" in opts:
            print("\n%s options: %s" % (a.index, opts["error"]))
        else:
            print("\n%s options, expiry %s, spot %s, premium Rs %s, lot %s, side %s:"
                  % (a.index, opts["expiry"], opts["spot"], a.premium, st.get("lot"), opts["side"] or "none (index mixed): none can pass"))
            print("  chain: put-call ratio (OI) %s, most call OI (resistance) at %s, most put OI (support) at %s"
                  % ("%.2f" % opts["pcr"] if opts.get("pcr") else "n/a", opts.get("ce_wall"), opts.get("pe_wall")))
            for o in opts["options"]:
                if o.get("checks"):
                    n = sum(ok for _, ok in o["checks"])
                    line = "  %s %s  LTP %.2f  chart %s Rs %.2f: %d of %d checkpoints%s\n      confirm %d/%d [%s]  IV %s  OI %s (change %s)" % (
                        o["strike"], o["type"], o["ltp"], o["bar"], o["close"], n, len(o["checks"]),
                        " " + ", ".join(nm for nm, ok in o["checks"] if not ok) + " fail" if n < len(o["checks"]) else "",
                        o["confirm"][0], o["confirm"][1], short_studies(o["studies"]), o.get("iv"),
                        "{:,}".format(o["oi"]) if o.get("oi") is not None else "n/a",
                        "{:+,}".format(o["oi_change"]) if o.get("oi_change") is not None else "n/a")
                    if o.get("tf15"):
                        line += "\n      15-min: " + o["tf15"]
                    if o.get("pass"):
                        line += "\n      PASS: stop %.2f (Supertrend 7, 1.6), target %.2f, %d lot(s) x %d = Rs %s, max loss Rs %s" % (
                            o["stop"], o["target"], o["lots"], st.get("lot") or 0, "{:,.0f}".format(o["cost"]),
                            "{:,.0f}".format(o["max_loss"]))
                        line += "\n      SL ORDER with the entry: SL-limit trigger %.2f, limit %.2f (room to fill on a fast move)" % (
                            o["stop"], max(o["stop"] - max(4.0, o["stop"] * 0.03), 0.05))
                        line += "\n      KITE QTY: %d (= %d lot x %d). Every extra lot adds Rs %s to the loss at the stop." % (
                            o["lots"] * (st.get("lot") or 0), o["lots"], st.get("lot") or 0,
                            "{:,.0f}".format(o["max_loss"] / max(o["lots"], 1)))
                    print(line)
                else:
                    print("  %s %s  LTP %.2f  %s" % (o["strike"], o["type"], o["ltp"], o.get("error") or
                          "only %d five-minute bars today: indicators not ready" % o.get("bars", 0)))
    bits = ["%s %s %s %.1f SL %.1f QTY %d" % (a.index, o["strike"], o["type"], o["close"], o["stop"], o["lots"] * (st.get("lot") or 0))
            for o in opt_pass_new]
    bits += ["%s %.2f SL %.2f T %.2f" % (p["symbol"], p["plan"]["entry"], p["plan"]["stop"], p["plan"]["target"]) for p in passes]
    more = len(bits) - 3
    summary = (("PK sell: " if a.short and passes and not opt_pass_new else "PK: " if a.short else "PK buy: ") + " | ".join(bits[:3]) + (" | +%d more" % more if more > 0 else "")) if bits else "PK: no new signal"
    print("\n%s\nA checkpoint pass is a rule check, not a promise; nothing was placed." % (
        "SUMMARY " + (summary if len(summary) <= 190 else summary[:186] + "...")))
    return 0 if bits else 1


if __name__ == "__main__":
    sys.exit(main())
