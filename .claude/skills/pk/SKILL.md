---
name: pk
description: >-
  pk: Piyush's saved buy condition, run as a scan of every NIFTY 200 stock and of
  NIFTY options priced Rs 100-150. The condition is trader-piyush's seven
  checkpoints on 5-minute bars: Supertrend (7, 0.8) and (7, 1.6) up, RSI (14) above
  50, SMI (10, 3, 3, 10) above its signal, NIFTY 50 agreeing, inside the entry
  window, and a stop that fits the max loss. Prints every stock that passes with
  entry, stop, 2R target and size, the NIFTY options on NIFTY's side (calls when
  NIFTY is up, puts when down) checked on their own 5-minute charts, and a one-line
  summary for a phone alert. Use when the user says "check with pk", "pk", "run pk",
  "pk scan", "scan with my condition", or when the pk market-hours alert fires.
argument-hint: "[--stocks SBIN,MARICO] [--now HH:MM] [--premium 100-150] [--new-only]"
---

# pk

Piyush named his condition **pk**. "Check with pk" means: run this scan now and
report the data.

`${CLAUDE_SKILL_DIR}` below is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan                        # NIFTY 200 + NIFTY options, now
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --all                  # every liquid NSE stock, not just NIFTY 200
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --stocks SBIN,MARICO   # your own list
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --premium 80-120       # another premium band
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --next-expiry          # options of the following expiry (use on expiry day)
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --new-only             # only signals not reported yet today
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --now "2026-11-03 13:00" --no-options   # replay stocks
```

A full scan takes about 2 minutes (200 stocks, one request each, a polite pause).
`--all` ("scan with pk in all") reads every stock in `trader/universe.txt`
(`scan.py universe`, about 2,600), keeps the ones with a price of Rs 20 or more and
250,000+ shares traded today or in the previous session (Yahoo's batch quotes; the
previous session keeps the list full in the first minutes after the open), and checks those with eight requests at a time:
about 750 stocks in 1.5 minutes including the liquidity step.

## What it reports

1. NIFTY 50: both Supertrends, RSI, SMI against its signal, and the side it gives:
   up (calls), down (puts) or mixed (no side).
2. Every NIFTY 200 stock that passes all seven checkpoints, cleanest first (no
   warnings, then the tightest stop): entry, stop at the Supertrend (7, 1.6) line,
   2R target, shares for `trader/config.json` (max loss, position cap, cash buffer)
   and the warnings (SMI above +40, RSI above 75, a 1-2 bar old Supertrend flip).
3. NIFTY options: the nearest weekly expiry, calls (CE) and puts (PE) with premium
   inside the band (`--sides auto` lists only NIFTY's side). An option can pass only
   on NIFTY's side: "NIFTY agrees" is one of its checkpoints. Each one's own 5-minute chart is built from NSE's intraday
   prices for the contract and gets the four chart checkpoints, NIFTY agreeing and the entry window. The chart starts
   at 9:15 each day, so the indicators are ready from about 11:25 IST; before that
   the option is listed with "indicators not ready". A passing option gets a stop
   at its Supertrend (7, 1.6) line, a 2R target and the lots (NIFTY lot: 65, from
   NSE) that fit the max loss, capped at `max_option_lots` in `trader/config.json`
   (1: Piyush trades one lot).
   The option chain line gives the put-call ratio of open interest and the strikes
   with the most call OI (resistance) and put OI (support); each option shows its
   implied volatility, OI and change in OI, and the confirmations its chart has.
4. Confirmations (VWAP, EMA 9/21, MACD, ADX, volume; see trader-piyush) for every
   stock and option, as "confirm 4/5 [VWAP+ EMA+ MACD+ ADX- VOL+]". Stocks are
   sorted by them. `--min-confirm N` (or `"pk_min_confirm"` in trader/config.json)
   drops stocks with fewer; the default 0 keeps Piyush's seven checkpoints as the
   only rule.
5. `SUMMARY ...`: one line under 200 characters, options first, then the top three
   stocks and "+N more".

`trader/state/pk.json` keeps what was already reported today, for `--new-only`.

## How to brief the user

Lead with NIFTY's side, then the stocks that passed with no warnings, then the
options. Give the time of the last bar and say the data is Yahoo's (stocks) and
NSE's (options). If dozens pass, say so: on a strong day most stocks agree with
NIFTY, and the list is a starting point, not a pick. Offer /trader-news for the
one the user looks at, and /trader-exit to set the plan.

## Market-hours alerts

The alert is a session scheduled job: every 5 minutes from 9:30 to 15:25 IST on
weekdays it runs `pk.py scan --new-only`. When something new passes, it sends a
phone notification with the SUMMARY line and posts the details in the chat. Jobs
like this last 7 days and only run while this Claude session is open; set it up
again after that.

## Rules

- A pass is a rule check, not a buy signal or a promise. Never call a trade sure or safe.
- Options can lose the whole premium quickly, and more so on expiry day. Say so when
  you report an option.
- Replays (`--now` in the past) are exact for stocks only: the option chain is
  always today's.

## Safety

- Education and tooling, not financial advice. A PASS is a rules check, not a recommendation.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.

## Guards and modes added 10 Dec 2026 (from the trade journal)

Every stock and option now also has to pass these, all set in `trader/config.json`:

- **Entry window 10:00-14:45** (`no_entries_before`, `no_entries_after`). The 9:30-9:45 signals of
  11 Nov, 25 Nov (7 of 7 stopped out) and 10 Dec (DMART) reversed within 20 minutes.
- **Room to the OI wall** (`pk_oi_wall_gap_pct`, 0.15%): no buy or call within 0.15% under the
  biggest call-OI strike (26000 on 10 Dec), no put within 0.15% over the biggest put-OI strike.
- **Stocks: stop at least 0.25% away** (`pk_min_stop_pct`) and **a 2R target worth 3x the
  round-trip charges** (`pk_min_reward_charges`); charges are estimated per trade and printed.
- **Options: open interest 5,000+** (`pk_min_option_oi`), so thin strikes are skipped.
- **Daily limits from `trader/journal.csv`**: today's losses shrink the max loss per trade to what
  is left of `max_daily_loss_usd`; at the limit or at `max_trades_per_day`, nothing passes.

New modes:

```
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --short            # intraday shorts: the mirror condition, NIFTY down
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --index BANKNIFTY --no-stocks --premium 150-400
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --index FINNIFTY --no-stocks
python3 "${CLAUDE_SKILL_DIR}/pk.py" scan --index MIDCPNIFTY --no-stocks
```

`--short` lists stocks whose own chart is fully down (both Supertrends red, RSI under 50, SMI under
its signal) while NIFTY is down, with the stop at the Supertrend (7, 1.6) line above the price and a
2R target below. Shorting stays off (`allow_short: false`) until you switch it on; MIS only, buy back
by 15:10. `--index` scans that index's options against its own 5-minute chart, OI walls and lot
(BANKNIFTY 30, FINNIFTY 60, MIDCPNIFTY 120). `tools/watch_option.py` takes `--index` too.

## Chart patterns, candlesticks and studies (added 11 Dec 2026)

- `tools/pattern_scan.py` (daily bars, 1-2 day holds): 20 chart patterns with entry level, stop and
  measured-move target, bullish (cup and handle, 52-week high, flat base, ascending triangle, double
  bottom, inverse head and shoulders, falling wedge, bull rectangle, bull flag, bull pennant,
  symmetrical-triangle breakout) and bearish (double top, head and shoulders, rising wedge, bear
  rectangle, bear flag, bear pennant, descending triangle, symmetrical-triangle breakdown); 15
  candlestick signals (hammer, engulfing, piercing, morning/evening star, three soldiers/crows,
  marubozu, shooting star, hanging man, dark cloud, doji). Bearish picks show the put.
  `python3 -I tools/pattern_scan.py .claude/skills/pk/pk.py --all --capital 80000 [--side long|short]`
- `studies.py` (this folder): about 33 indicators with a bullish/bearish vote each: SMA/EMA,
  Supertrend, Parabolic SAR, Ichimoku, Williams Alligator, ADX/DI, Aroon, Vortex, MACD, TRIX, RSI,
  Stochastic, Stochastic RSI, CCI, Williams %R, ROC, Ultimate Oscillator, Elder ray, Balance of Power,
  Bollinger (with squeeze), Keltner, ATR bands and ATR stops, Donchian, OBV, Chaikin Money Flow,
  MFI, volume ratio, VWAP (5-minute), classic pivots. Pattern picks are scored with these votes.
- `tools/study_check.py`: every study on named symbols:
  `python3 -I tools/study_check.py .claude/skills/pk/pk.py SBIN DEVYANI [--interval 5m]`
pk's own checkpoints (Supertrend 7/0.8 and 7/1.6, RSI, SMI, NIFTY, window, max loss) are unchanged;
the studies are extra confirmation, not new pass/fail rules.

## ADX guard (added 14 Dec 2026)
Options also need the index's 5-minute ADX (14) at `pk_min_nifty_adx` (default 20) or more. Under 20 the index is in a range, Supertrend flips back and forth, and option buyers lose to whipsaws and theta. The ADX value shows in the `Guards:` line and as a checkpoint in the option list and in `tools/watch_option.py`. Stocks are not affected.

## 15-minute checkpoint for BANKNIFTY options (added 15 Dec 2026, from Piyush's chart)
For indexes in `pk_tf15_indexes` (default `["BANKNIFTY"]`) every option gets one or two more checkpoints on 15-minute bars:
close vs EMA (10), MACD (12, 26, 9) vs its signal, RSI (14) vs 50.
- The index must agree: for a put, close under EMA 10, MACD under its signal and RSI under 50 (a call needs all three up).
- The option's own 15-minute chart must be up (close over EMA 10, MACD over signal, RSI over 50), reading whichever of the three its bars allow. NSE gives only today's option ticks, so pk keeps each option's 5-minute bars in `trader/state/optbars/` and the option's 15-minute MACD appears after about two sessions of scanning it.
The readings print on a `15-min:` line under each option. Add "NIFTY" to the list to use it for NIFTY too.

## Quantity check (added 15 Dec 2026)
Every option PASS prints `KITE QTY: N (= lots x lot size)` and what each extra lot adds to the loss at the stop; the SUMMARY/phone line carries `QTY N`, and `tools/watch_option.py` prints the same. `track_option.py` prints a SIZE WARNING (and a one-time phone EVENT) when the position holds more lots than `max_option_lots` in the config. Lot sizes: NIFTY 65, BANKNIFTY 30, FINNIFTY 60, MIDCPNIFTY 120. (15 Dec: 15 lots of a 1-lot BANKNIFTY signal turned a ~Rs 520 loss into Rs 4,156.)

## Rules added 18-19 Dec 2026
- **Options (index):** India VIX rank in its 1-year range must be 50% or less (`pk_max_vix_rank`), shown as `IV Rank check:`. Missing data does not block.
- **Stock options (`tools/stock_option_scan.py`):** no new entry after 13:30 (`--last-entry`), and the option's IV at most 1.3x the stock's 20-day realised volatility (`--max-iv-hv`).
- **Shares only: previous-day high / low / 50% sweep** (`day_levels.py`, from a reel the user shared). A 15-minute candle that trades through the previous day's high, low or midpoint and closes back across it is a sweep (PDH = bearish, PDL = bullish, 50% = the side it closed on). A share that would pass is dropped when a sweep in the last hour points against the trade; a same-side sweep is listed as a warning line ("confirms"). The user asked to keep this for share scans only, not options. Backtest (`tools/sweep_backtest.py`, 59 sessions): about break-even as a stand-alone signal on NIFTY (-0.04R per trade), +0.12R on BANKNIFTY, so it is a filter, not an entry signal.
- **BANKNIFTY calls only: no call within an hour after a BANKNIFTY PDH sweep** (bearish). In the backtest this was the only sweep kind with an edge on an index (+0.40R per trade, 22 trades, 59 sessions, a small sample: re-check it after a few weeks with `tools/sweep_backtest.py --symbols BANKNIFTY`). NIFTY options and stock options do not use the sweep check: NIFTY -0.04R (67 trades) and 16 F&O shares 0.00R (1,218 trades) showed no edge.

## 21 Dec 2026 review (tools/pk_signal_review.py)
Backtest of 600 pk index signals on 60 days of NIFTY and BANKNIFTY 5-minute bars (index R, stop at the
Supertrend 7, 1.6 line, 2R target, flat 15:10): average +0.18R. Changes, kept only where both halves of
the data agreed:
- **No entries before 11:00** (`no_entries_before`): 10:00-11:00 signals averaged -0.01R.
- **Don't fight the day** (`pk_max_against_day_pct` 0.3): no call when the index is down more than 0.3% on
  the day, no put when it is up more than 0.3%. Those signals averaged -0.01R. With both rules: +0.28R
  (1st half +0.08R -> +0.21R, 2nd half +0.27R -> +0.36R). Applied to index options and to stock options
  (checked on NIFTY).
- **Turned off** (they blocked trades that did as well or better): index ADX 20+ (ADX under 20 averaged
  +0.29R), 1-hour range 0.25%+ (under 0.25% averaged +0.41R), index RSI stretch 72/28 (RSI 65-70 our way
  averaged +0.59R). Set `pk_min_nifty_adx`, `pk_min_index_range_1h_pct` back above 0 or
  `pk_index_rsi_stretch` below 100 to turn one on again.
- Journal to 21 Dec: of Rs -16,362, Rs -11,672 came from trades sized 8-15 lots or taken without a pk
  pass. 1-lot index option trades on a pk pass were about break-even (+Rs 41 over 15 trades).
