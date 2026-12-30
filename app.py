"""
OSRS GE Flip Scanner - self-hosted backend
Data: OSRS Wiki real-time prices API (prices.runescape.wiki) + Weird Gloop GE history (api.weirdgloop.org)

Run:  uvicorn app:app --host 0.0.0.0 --port 8080
"""
import asyncio
import cycle
import json
import math
import os
import random
import statistics
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


# ----------------------------------------------------------------------------- config
_HERE = Path(__file__).parent


def _load_config_env():
    """Read KEY=VALUE lines from config.env (next to app.py). Real environment variables win."""
    f = _HERE / "config.env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_config_env()

# pythonw.exe (no console window) has no stdout/stderr: send output to data/osfs.log instead
if sys.stdout is None or sys.stderr is None:
    (_HERE / "data").mkdir(exist_ok=True)
    _log = open(_HERE / "data" / "osfs.log", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _log
    sys.stderr = sys.stderr or _log


def _int(name, default):
    return int(os.getenv(name, default))


def _float(name, default):
    return float(os.getenv(name, default))


CFG = {
    # The Wiki asks for a descriptive User-Agent with contact info. PLEASE set this.
    "user_agent": os.getenv("OSRS_USER_AGENT", "osrs-flip-scanner (self-hosted, personal use)"),
    "scan_interval_min": _int("SCAN_INTERVAL_MIN", 15),     # how often the scan re-runs
    "pool_size": _int("POOL_SIZE", 500),                    # top items by daily turnover
    "pool_spread_extra": _int("POOL_SPREAD_EXTRA", 150),    # + items with the widest 24h spread
    "pool_min_volume": _int("POOL_MIN_VOLUME", 30),         # min(insta-buy, insta-sell) volume / 24h
    "concurrency": _int("CONCURRENCY", 4),                  # parallel API calls
    "timeseries_ttl_min": _int("TIMESERIES_TTL_MIN", 55),   # 1h series only change hourly
    "spike_pct": _float("SPIKE_PCT", 0.10),                 # spike/dump threshold vs local base
    "event_log_pct": _float("EVENT_LOG_PCT", 0.06),         # smallest move kept in the long-term event log
    "backfill_per_run": _int("BACKFILL_PER_RUN", 400),      # items per scan that get their 90-day (6h) backfill
    "event_keep_days": _int("EVENT_KEEP_DAYS", 730),        # how long events stay in the log
    "tz": os.getenv("DISPLAY_TZ", "Europe/Amsterdam"),
    "mock": os.getenv("OSRS_MOCK", "0") == "1",             # synthetic data for testing
}

BASE = "https://prices.runescape.wiki/api/v1/osrs"
WG = "https://api.weirdgloop.org/exchange/history/osrs"
ROOT = Path(__file__).parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
TZ = ZoneInfo(CFG["tz"])
BOND_ID = 13190  # Old school bond is GE-tax exempt


# ----------------------------------------------------------------------------- helpers
# items without GE tax (besides the bond): beginner tools, per the GE tax update
TAX_FREE_NAMES = {"chisel", "seed dibber", "gardening trowel", "glassblowing pipe", "hammer", "needle",
                  "pestle and mortar", "rake", "saw", "secateurs", "shears", "spade", "watering can(0)"}
TAX_FREE_IDS = set()   # filled from the item mapping


def ge_tax(price, item_id=None):
    if price is None or item_id == BOND_ID or item_id in TAX_FREE_IDS or price < 50:
        return 0
    return min(math.floor(price * 0.02), 5_000_000)


def pct(values, p):
    s = sorted(values)
    return s[int((len(s) - 1) * p)]


def med(values):
    return statistics.median(values)


def mid_of(x):
    lo, hi = x.get("avgLowPrice"), x.get("avgHighPrice")
    if lo and hi:
        return (lo + hi) / 2
    return lo or hi or None


# ----------------------------------------------------------------------------- cache + api
class Cache:
    def __init__(self):
        self.d = {}

    def get(self, key):
        v = self.d.get(key)
        return v[1] if v and v[0] > time.time() else None

    def stale(self, key):
        v = self.d.get(key)
        return v[1] if v else None

    def set(self, key, value, ttl):
        self.d[key] = (time.time() + ttl, value)


class Api:
    def __init__(self):
        self.client = None
        self.sem = asyncio.Semaphore(CFG["concurrency"])
        self.cache = Cache()
        self.calls = 0

    async def start(self):
        self.client = httpx.AsyncClient(headers={"User-Agent": CFG["user_agent"]}, timeout=30)

    async def stop(self):
        if self.client:
            await self.client.aclose()

    async def get(self, url, ttl):
        cached = self.cache.get(url)
        if cached is not None:
            return cached
        if CFG["mock"]:
            data = mock_response(url)
            self.cache.set(url, data, ttl)
            return data
        last_err = None
        async with self.sem:
            for attempt in range(3):
                try:
                    r = await self.client.get(url)
                    self.calls += 1
                    if r.status_code == 429:
                        last_err = RuntimeError("429 rate limited")
                        await asyncio.sleep(5 * (attempt + 1))
                        continue
                    r.raise_for_status()
                    data = r.json()
                    await asyncio.sleep(0.05)  # be gentle
                    self.cache.set(url, data, ttl)
                    return data
                except (httpx.HTTPError, ValueError) as e:
                    last_err = e
                    await asyncio.sleep(2 * (attempt + 1))
        stale = self.cache.stale(url)
        if stale is not None:
            return stale
        raise RuntimeError(f"GET {url} failed: {last_err!r}")

    async def mapping(self):
        return await self.get(f"{BASE}/mapping", 6 * 3600)

    async def latest(self):
        return (await self.get(f"{BASE}/latest", 60))["data"]

    async def day24(self):
        return (await self.get(f"{BASE}/24h", 300))["data"]

    async def timeseries(self, item_id, step="1h"):
        ttl = {"5m": 240, "1h": CFG["timeseries_ttl_min"] * 60, "6h": 3600, "24h": 6 * 3600}[step]
        return (await self.get(f"{BASE}/timeseries?timestep={step}&id={item_id}", ttl))["data"]

    async def agg(self, step):
        """All-item averages for the last 5 minutes or 1 hour."""
        return (await self.get(f"{BASE}/{step}", 60 if step == "5m" else 300))["data"]

    async def history(self, item_id, span="all"):
        data = await self.get(f"{WG}/{span}?id={item_id}", 6 * 3600)
        return data.get(str(item_id), [])


api = Api()


# ----------------------------------------------------------------------------- analysis
def centered_mids(mids, half=12):
    """Price level around each hour: median of the mids within +/-12h. Used to measure intraday swings
    relative to that day's own level, so a trend (or a crash) doesn't leak old prices into new levels."""
    out = []
    for i in range(len(mids)):
        w = [v for v in mids[max(0, i - half):i + half + 1] if v]
        out.append(med(w) if len(w) >= 6 else None)
    return out


def current_level(mids, live):
    """Today's level: median of the last 24 hourly mids (a full daily cycle, the same kind of reference the daily
    windows are measured against), plus the live mid if both sides are known. A 6-hour median sat high in the
    evening part of a daily cycle and put sells above anything traded (Ghrazi rapier, Dec 2026)."""
    w = [v for v in mids[-24:] if v]
    lo, hi = live.get("low"), live.get("high")
    if lo and hi and lo <= hi * 1.05:
        w.append((lo + hi) / 2)
    return med(w) if w else None


def abs_windows(h, length, step, days):
    """Absolute version of windows() over only the last `days`: per window the highest hourly insta-buy and the
    lowest hourly insta-sell (hours with >= 2 trades), and how many days ago the window's middle was."""
    n = len(h)
    out = []
    for i in range(max(0, n - days * 24), n - length + 1, step):
        w = h[i:i + length]
        hi = [x["avgHighPrice"] for x in w if x.get("avgHighPrice") and (x.get("highPriceVolume") or 0) >= 2]
        lo = [x["avgLowPrice"] for x in w if x.get("avgLowPrice") and (x.get("lowPriceVolume") or 0) >= 2]
        if hi and lo:
            out.append((max(hi), min(lo), (n - i - length / 2) / 24))
    return out


def range_bound(mids):
    """True when the price has no multi-day trend: no drift, and the 3-day and 7-day slopes don't agree on a clear
    rise (>= +0.5%/day) or fall (<= -0.3%/day). Only then a fixed recent ceiling/floor makes sense. Deliberately not
    decided by the last 24h alone: Masori chaps rose 4.7% in 3 days with a flat last day, and the old ceiling from
    before the rise then capped its sells under the current insta-buy."""
    drift, d1, d3, d7, _ = drift_parts(mids)
    if drift != 0:
        return False
    if d3 is not None and d7 is not None:
        avg = (d3 + d7) / 2
        if (d3 > 0 and d7 > 0 and avg >= 0.5) or (d3 < 0 and d7 < 0 and avg <= -0.3):
            return False
    return True


# Buy side (Dec 27): buys follow the price of the last 6h like sells (level x r), a downward trend no longer pushes bids
# lower (3-7 day sliders were ~1% HIGHER 3-5 days later), and the recent-floor rule applies to every item. Replay
# (373 items, Dec 4-19): the old buys were reached only 52/44/50% (Fast/Day/Hold, promised 90/70/60) when the price had
# risen and 44/37/31% for items flagged falling (Horn of Bran Dec 27: bid -2.2% under a low that had stepped up 5%,
# Inquisitor's great helm -4.3%: never touched in 30h); now 79/71/71 risen, 72/67/70 falling, 85/81/77 overall.
B_FOLLOW, B_UP, B_DN = True, 1.0, 1.0
B_NODOWN, B_FLOORALL = True, True
B_FROM_NOW = False   # Fast/Day buys from the current price's own dip odds (see analyse)
B_HOLD_OLD = True    # Hold (72h) keeps the old patient bids (see targets)
A_UP, A_DN = 0.75, 1.25     # see targets(): how far sells follow the price of the last 6h above / below the 24h level


def targets(h, mids, ws, level, length, reach, drift, abs_days=None, rb=None):
    """Buy/sell for an offer that sits `length` hours and should fill in `reach` of the windows. Two estimates:
      relative: the dip/peak vs each window's own median (15 days), applied to today's level
      absolute: the dip/peak actually traded in the windows of the last 7 days (10 for 72h), moved along the trend
    and per side the one that was really reached that often: buy = the higher, sell = the lower. The relative one
    alone assumes the swing grows with the level; a range-bound item (Ghrazi rapier capped at ~18.0m for 11 days
    while its median crept up) then got sells nobody paid. Both move with the trend (drift) to when they fill;
    today's level is a 24h median, ~½ day old, so that half day is added."""
    tb, ts = DRIFT_T[length]
    ds = 0.0                 # sells don't move with the trend at all: a rise doesn't lift them (extrapolating a rally:
                             # Dragon warhammer/Tumeken's shadow sells nobody had paid in 7 days), and a fall doesn't
                             # lower them either: replay test Dec 11-17, items flagged falling reached their (lowered)
                             # targets 91-97% of the time, the right targets were +2.9% / +4.7% / +8.1% over the low
                             # (Fast / Day / Hold) while the projection had put them AT the low ('quick dump')
    # Sell side follows where the price is NOW: the 24h level lags a move by ~half a day. r = median of the last 6
    # hourly mids / 24h level; sells use level x r^0.75 when r > 1.01 (recovered / rising) and level x r^1.25 when
    # r < 0.99 (dumped / sliding). Replay test (373 items, Dec 4-19): with the old rules (24h level, fresh-dump 8h /
    # recovery 4h) sells above the level were reached 94 / 88 / 72% (Fast / Day / Hold) vs 81 / 71 / 61% at the level:
    # too low, money left on the table (Zaryte vambraces Dec 22 back at 84-87m, sells at 84.5m). Below the level only
    # 66 / 55 / 51%: too high. Now above 85 / 76 / 62%, below 83 / 74 / 66%. Replaces the fresh-dump and recovery rules.
    lvl_s = level
    r6 = [v for v in mids[-6:] if v]
    if level and len(r6) >= 4:
        rr = med(r6) / level
        if rr > 1.01:
            lvl_s = level * rr ** A_UP
        elif rr < 0.99:
            lvl_s = level * rr ** A_DN
    lvl_b, db = level, drift
    new_b = not (B_HOLD_OLD and length > 24)
    if new_b and B_FOLLOW and level and len(r6) >= 4:
        rr = med(r6) / level
        lvl_b = level * rr ** (B_UP if rr > 1 else B_DN)
    if new_b and B_NODOWN:
        db = max(0.0, drift)
    lb, ls = lvl_b * (1 + db / 100 * (tb + 0.5)), lvl_s * (1 + ds / 100 * (ts + 0.5))   # level when it fills
    qb, qs = pct([w[1] for w in ws], reach), pct([w[0] for w in ws], 1 - reach)
    buy, sell = lb * qb, ls * qs
    # The absolute check is for items WITHOUT a trend (range-bound: a fixed ceiling/floor). A trending item has no
    # fixed ceiling, and shifting old peaks along the trend counted the decline twice (Primordial boots: a Fast sell
    # under the current low). So: no trend + price still inside its recent range -> also cap by what really traded.
    if rb is None:
        rb = range_bound(mids)
    if rb:   # recent range only: the last 5 days (8 for 72h windows)
        aw = abs_windows(h, length, 3 if length <= 24 else 6, abs_days or (5 if length <= 24 else 8))
        if len(aw) >= 5:
            if level <= pct([hi for hi, lo, age in aw], 0.5):     # not broken out above its usual tops
                sell = min(sell, pct([hi for hi, lo, age in aw], 1 - reach))
            if level >= pct([lo for hi, lo, age in aw], 0.5):     # not broken down below its usual bottoms
                buy = max(buy, pct([lo for hi, lo, age in aw], reach))
    # Recent floor: never bid under every low of the last H hours (H = how long the offer should take to fill:
    # Fast/Day ~12-14h, Hold ~2 days; less reach = longer). Without a clear trend the drift is 0, so a market that
    # stepped up overnight kept getting yesterday's dip as its buy (Masori body: 54.8m bid, lows 55.3m+ for 13h).
    # Not for falling items (they bid under the live low, see band) and only with enough hours of real trading.
    if drift >= 0 or (B_FLOORALL and new_b):
        H = max(6, round(24 * tb * (1.9 - reach)))
        rl = [x["avgLowPrice"] for x in h[-H:] if x.get("avgLowPrice") and (x.get("lowPriceVolume") or 0) >= 2]
        if len(rl) >= H * 0.6:
            buy = max(buy, min(rl))
    # relative depth of the final prices vs each window's own level (for counting the volume traded that deep)
    return buy, sell, buy / lb, sell / ls


def windows(h, mids, length, step):
    """Rolling windows of `length` hours (every `step` hours): the highest hourly insta-buy price and the
    lowest hourly insta-sell price in the window, relative to the window's median price."""
    out = []
    for i in range(0, len(h) - length + 1, step):
        m = [v for v in mids[i:i + length] if v]
        if len(m) < length * 0.5:
            continue
        c = med(m)
        # only hours with real trading on that side (>= 2 trades): single junk trades (1 gp dumps) don't count
        his = [x["avgHighPrice"] for x in h[i:i + length] if x.get("avgHighPrice") and (x.get("highPriceVolume") or 0) >= 2]
        los = [x["avgLowPrice"] for x in h[i:i + length] if x.get("avgLowPrice") and (x.get("lowPriceVolume") or 0) >= 2]
        if his and los:
            out.append((max(his) / c, min(los) / c))
    return out


def trend(mids):
    """Direction over the last days, from hourly mids (oldest first). Returns (d3, d7, downs):
      d3    = %/day, least-squares slope of the last 72 hours
      d7    = %/day, median slope (Theil-Sen) of the last 7 daily medians
      downs = how many of the last 6 day-to-day changes were down
    Absolute, not scaled to the item's swing: a steady bleed of 1%/day is a trend even on an item that swings 4%."""
    xs = mids[-168:]
    days = [med([v for v in xs[i:i + 24] if v]) for i in range(len(xs) - 168, len(xs), 24) if i >= 0]
    days = [d for d in days if d]
    d7 = downs = None
    if len(days) >= 5:
        sl = [(days[j] - days[i]) / (j - i) for i in range(len(days)) for j in range(i + 1, len(days))]
        d7 = med(sl) / days[-1] * 100
        downs = sum(1 for a, b in zip(days[-7:], days[-6:]) if b < a)
    pts = [(i, math.log(v)) for i, v in enumerate(mids[-72:]) if v]
    d3 = None
    if len(pts) >= 36:
        mx = statistics.fmean(p[0] for p in pts); my = statistics.fmean(p[1] for p in pts)
        den = sum((p[0] - mx) ** 2 for p in pts)
        if den:
            d3 = sum((p[0] - mx) * (p[1] - my) for p in pts) / den * 24 * 100
    return d3, d7, downs


def day_change(mids):
    """%/day: average of the last 24 hours vs the 24 hours before. A full daily up-and-down cancels out, so an item
    that just swings between the same values every day reads ~0 (a straight-line fit over 24h would follow the
    phase of the swing: Dragon warhammer read -3.2%/day while flat vs the day before)."""
    a = [v for v in mids[-24:] if v]
    b = [v for v in mids[-48:-24] if v]
    if len(a) < 12 or len(b) < 12:
        return None
    return (statistics.fmean(a) / statistics.fmean(b) - 1) * 100


def recent_slope(mids, hours=18):
    """%/day, least-squares slope of the last `hours` hourly mids. Display only: a falling item that has stopped
    falling (Tonalztics: 121m -> 103m in 2 days, then 100-107m for 18h) still reads -5%/day on the day-vs-day test."""
    pts = [(i, v) for i, v in enumerate(mids[-hours:]) if v]
    if len(pts) < hours * 0.6:
        return None
    mx, my = statistics.fmean(p[0] for p in pts), statistics.fmean(p[1] for p in pts)
    den = sum((p[0] - mx) ** 2 for p in pts)
    return sum((p[0] - mx) * (p[1] - my) for p in pts) / den * 24 / my * 100 if den else None


def drift_parts(mids):
    """(drift %/day, d1, d3, d7, downs). Drift = where the price is heading, used to move every target
    (Flips, ladder, lowball, backtest, Positions) to the level expected when the offer fills:
      down: the steeper of the 3d/7d average (both down) and the last 24h vs the day before (if clearly down, <= -1%,
            which also catches a decline after a spike while the 3 days still look up)
      up:   the 3d/7d average when 24h, 3d and 7d all point up (otherwise a bid under a rising price never fills)
    Down wins when the horizons disagree. Capped at -5 / +3 %/day."""
    d3, d7, downs = trend(mids)
    d1 = day_change(mids)
    # dead band: a few tenths of a % per day is noise, and projected over days it shifts prices noticeably
    # (Ghrazi rapier +0.15%/day moved its 7-day ceiling up by 134k)
    down = []
    if d3 is not None and d7 is not None and d3 < 0 and d7 < 0 and (d3 + d7) / 2 <= -0.3:
        down.append((d3 + d7) / 2)
    if d1 is not None and d1 <= -1.0:
        down.append(d1)
    if down:
        return max(-5.0, min(down)), d1, d3, d7, downs
    if d1 is not None and d3 is not None and d7 is not None and d1 > 0 and d3 > 0 and d7 > 0 and (d3 + d7) / 2 >= 0.5:
        return min(3.0, (d3 + d7) / 2), d1, d3, d7, downs
    return 0.0, d1, d3, d7, downs


def drift_of(mids):
    """Expected move in %/day (see drift_parts)."""
    return drift_parts(mids)[0]


def is_falling(d3, d7, downs, ltv=None, d1=None):
    """Absolute floors (0.3%/day over a week, 0.8%/day over 3 days); very swingy cheap items (ltv = their normal
    deviation in %) need a proportionally bigger slope, so noise isn't read as a trend."""
    dv = ltv if ltv is not None else 4.0
    return bool((d7 is not None and downs is not None and d7 <= -max(0.3, dv / 8) and downs >= 4)
                or (d3 is not None and d7 is not None and d3 <= -max(0.8, dv / 3) and d7 < -max(0.15, dv / 20))
                # sharp drop in the last 24h (also right after a spike, while the 3 days still look up)
                or (d1 is not None and d1 <= -max(1.5, dv / 2)))


# how long until the buy / the sell typically happens (days), per offer length; a falling level keeps falling meanwhile
DRIFT_T = {24: (0.5, 1.5), 72: (1.5, 4.0)}


def band(h, mids, cm, length, step, reach, item_id, level, live_low, M=None, drift=0.0, falling=False, rb=None):
    """Buy/sell for an offer that sits for `length` hours: the dip and the peak that were reached within such a
    window in `reach` (e.g. 70%) of the windows of the last ~15 days, relative to that window's own price
    level, applied to today's level. Volumes: traded per day in hours at/below the buy, at/above the sell."""
    if not level:
        return None
    ws = windows(h, mids, length, step)
    if len(ws) < 6:
        return None
    tb, ts = DRIFT_T[length]
    b_, s_, qb, qs = targets(h, mids, ws, level, length, reach, drift, rb=rb)
    buy, sell = round(b_), round(s_)
    if live_low and sell < live_low:           # never a sell under what buyers pay instantly (level lags a jump)
        sell = live_low
    if buy <= 0 or sell > buy * 3:                # not a realistic flip (junk prices on a thin item)
        return None
    now_fill = False
    if live_low and buy >= live_low:
        if falling:
            # falling: always UNDER the current low, by at least the slide expected until it fills (min 0.5%)
            buy = round(live_low * (0.995 if B_NODOWN and not (B_HOLD_OLD and length > 24) else min(1 + min(drift, 0) / 100 * tb, 0.995)))
        else:
            buy, now_fill = live_low, True    # at its dip already: bid at the low (the site adds the outbid margin)
    days = len(h) / 24
    vb = sum(x.get("lowPriceVolume") or 0 for x, c in zip(h, cm) if c and x.get("avgLowPrice") and x["avgLowPrice"] / c <= qb) / days
    vs = sum(x.get("highPriceVolume") or 0 for x, c in zip(h, cm) if c and x.get("avgHighPrice") and x["avgHighPrice"] / c >= qs) / days
    # real volumes of the last 24h at these prices (5-minute data) replace the hourly estimate when available:
    # hourly averages hide most trades at the extremes (Zaryte crossbow: 0.5/day vs 9.9/day really at the sell)
    hc = {x["timestamp"] // 3600: c for x, c in zip(h, cm) if c}
    vb, vs = blend_vol(vb, m5_vol(M, hc, qb=qb)), blend_vol(vs, m5_vol(M, hc, qs=qs))
    net = sell - ge_tax(sell, item_id) - buy
    res = {"buy": buy, "sell": sell, "net": net, "roi": round(net / buy * 100, 2) if buy else 0, "tb": tb,
           "vB": round(vb, 1), "vS": round(vs, 1), "now": now_fill, "reach": round(reach * 100)}
    if net > 0:
        try:
            res["bt"] = backtest(h, mids, length, step, reach, *BT_WAIT[length], item_id, M=M)
            res["drift"] = round(drift, 2)
        except Exception:
            res["bt"] = None
    return res


def m5_model(m5, h):
    """What hourly averages hide. From the item's 5-minute data (last ~30h):
      - kL/kH: how far the real lowest insta-sell / highest insta-buy inside an hour typically go beyond that
        hour's average (median over the hours both series cover). Used so the backtest sees real fills.
      - lows/highs: every 5-minute slot of the last 24h as (price, units), for volumes at today's real prices."""
    if not m5:
        return None
    hourly = {x["timestamp"] // 3600: x for x in h}
    by_h = {}
    for x in m5:
        by_h.setdefault(x["timestamp"] // 3600, []).append(x)
    rl, rh = [], []
    for hr, xs in by_h.items():
        a = hourly.get(hr)
        if not a or len(xs) < 2:
            continue
        lo = [x["avgLowPrice"] for x in xs if x.get("avgLowPrice") and (x.get("lowPriceVolume") or 0) >= 1]
        hi = [x["avgHighPrice"] for x in xs if x.get("avgHighPrice") and (x.get("highPriceVolume") or 0) >= 1]
        if lo and a.get("avgLowPrice") and (a.get("lowPriceVolume") or 0) >= 2:
            r = min(lo) / a["avgLowPrice"]
            if 0.8 < r <= 1.0:
                rl.append(r)
        if hi and a.get("avgHighPrice") and (a.get("highPriceVolume") or 0) >= 2:
            r = max(hi) / a["avgHighPrice"]
            if 1.0 <= r < 1.25:
                rh.append(r)
    span = (max(x["timestamp"] for x in m5) - min(x["timestamp"] for x in m5) + 300) / 86400
    return {"kL": max(0.9, med(rl)) if len(rl) >= 4 else 1.0,
            "kH": min(1.1, med(rh)) if len(rh) >= 4 else 1.0,
            "span": span,
            "lows": [(x["timestamp"] // 3600, x["avgLowPrice"], x.get("lowPriceVolume") or 0) for x in m5 if x.get("avgLowPrice")],
            "highs": [(x["timestamp"] // 3600, x["avgHighPrice"], x.get("highPriceVolume") or 0) for x in m5 if x.get("avgHighPrice")]}


def m5_vol(M, hc, qb=None, qs=None):
    """Units per day that really traded in the 5-minute data (~30h) at/below the buy or at/above the sell, measured
    relative to each hour's own level (hc: hour -> centered mid), the same way the prices are set, so one day that
    sat higher or lower doesn't zero it out. None when there is too little 5-minute coverage."""
    if not M or M["span"] < 0.5:
        return None
    if qb is not None:
        return sum(v for hr, p, v in M["lows"] if hc.get(hr) and qb * 0.8 <= p / hc[hr] <= qb) / M["span"]
    return sum(v for hr, p, v in M["highs"] if hc.get(hr) and qs <= p / hc[hr] <= qs * 1.25) / M["span"]


def blend_vol(hourly, five):
    """Hourly averages undercount trades at the extremes; the 5-minute data is exact but covers only ~30h.
    Use the average of both (the 5-minute figure alone if the hourly one has nothing)."""
    if five is None:
        return hourly
    return (hourly + five) / 2 if hourly else five


def hit_low(x, B, kL):
    """Did this hour trade at/below B? Hourly average stretched by the item's intra-hour factor; a single trade
    counts only near the price (a 1 gp junk dump is not a fill)."""
    p, v = x.get("avgLowPrice"), x.get("lowPriceVolume") or 0
    if not p or v < 1:
        return False
    return p * kL <= B if v >= 2 else B * 0.8 <= p <= B


def hit_high(x, S, kH):
    p, v = x.get("avgHighPrice"), x.get("highPriceVolume") or 0
    if not p or v < 1:
        return False
    return p * kH >= S if v >= 2 else S <= p <= S * 1.25


def exit_price(h, end, start, fallback):
    """Stuck after the sell wait: relist at the market (between insta-sell and insta-buy, like the Quick option),
    instead of dumping at the insta-sell price."""
    for i in range(end, start, -1):
        x = h[i]
        if x.get("avgLowPrice") and x.get("avgHighPrice"):
            return (x["avgLowPrice"] + x["avgHighPrice"]) / 2
        if x.get("avgLowPrice"):
            return x["avgLowPrice"]
    return fallback


BT_WAIT = {24: (24, 48), 72: (48, 96)}   # day: buy within 24h, sell within 48h after; hold: 48h / 96h


LADDER_STEPS = (0.5, 0.6, 0.7, 0.8, 0.9, 0.95)


def ladder(h, mids, cm, level, live_low, item_id=None, M=None, drift=0.0, falling=False, rb=None):
    """Price ladder for a day flip: for each step, the buy price that is reached within 24h on that share of days
    (50% = deep bid ... 95% = tight bid) with the volume traded per day at or below it, and the same for the sell
    side (price reached on that share of days, volume traded at or above it). Higher bid = more volume = more fills."""
    if not level:
        return None
    ws = windows(h, mids, 24, 3)
    if len(ws) < 6:
        return None
    days = len(h) / 24
    lows = [(x["avgLowPrice"] / c, x.get("lowPriceVolume") or 0) for x, c in zip(h, cm)
            if c and x.get("avgLowPrice") and (x.get("lowPriceVolume") or 0) >= 2]
    highs = [(x["avgHighPrice"] / c, x.get("highPriceVolume") or 0) for x, c in zip(h, cm)
             if c and x.get("avgHighPrice") and (x.get("highPriceVolume") or 0) >= 2]
    b, s = [], []
    hc = {x["timestamp"] // 3600: c for x, c in zip(h, cm) if c}
    for r in LADDER_STEPS:
        b_, s_, qb, qs = targets(h, mids, ws, level, 24, r, drift, rb=rb)
        bp, sp = round(b_), round(max(s_, live_low or 0))
        if live_low and bp >= live_low:   # falling: under the low by the expected slide (min 0.5%); else at the low
            bp = round(live_low * min(1 + min(drift, 0) / 100 * DRIFT_T[24][0], 0.995)) if falling else live_low
        b.append([round(r * 100), bp, round(blend_vol(sum(v for q, v in lows if q <= qb) / days, m5_vol(M, hc, qb=qb)), 1)])
        s.append([round(r * 100), sp, round(blend_vol(sum(v for q, v in highs if q >= qs) / days, m5_vol(M, hc, qs=qs)), 1)])
    out = {"b": b, "s": s}
    try:
        out["bt"] = backtest_grid(h, mids, item_id, M=M)
    except Exception:
        out["bt"] = None
    return out


def backtest_grid(h, mids, item_id, hist=120, every=12, buy_wait=24, sell_wait=48, M=None):
    kL, kH = (M["kL"], M["kH"]) if M else (1.0, 1.0)
    """Walk-forward backtest of every ladder combination (buy step i x sell step j), same rules as backtest():
    levels from only the `hist` hours before each start, buy within 24h, sell within 48h after, else dumped.
    Returns per pair: average result per attempt (% of buy), worst attempt, times sold at target; and per
    buy step: times the buy filled."""
    n, k = len(h), len(LADDER_STEPS)
    pnl = [[[] for _ in range(k)] for _ in range(k)]
    wins = [[0] * k for _ in range(k)]
    fills = [0] * k
    starts = 0
    for t0 in range(hist, n - buy_wait - sell_wait + 1, every):
        ws = windows(h[t0 - hist:t0], mids[t0 - hist:t0], 24, 3)
        lv = [v for v in mids[t0 - 24:t0] if v]
        if len(ws) < 6 or not lv:
            continue
        level, starts = med(lv), starts + 1
        dr = drift_of(mids[max(0, t0 - 168):t0])
        rb_ = range_bound(mids[max(0, t0 - 168):t0])
        tg = [targets(h[t0 - hist:t0], mids[t0 - hist:t0], ws, level, 24, r, dr, rb=rb_) for r in LADDER_STEPS]
        B = [x[0] for x in tg]
        S = [x[1] for x in tg]
        for i, b in enumerate(B):
            hb = next((t for t in range(t0, t0 + buy_wait) if hit_low(h[t], b, kL)), None)
            if hb is None:
                for j in range(k):
                    pnl[i][j].append(0.0)
                continue
            fills[i] += 1
            end = min(n - 1, hb + sell_wait)
            ex = exit_price(h, end, hb, b)
            for j, sp in enumerate(S):
                if sp <= b or sp > b * 3:
                    pnl[i][j].append(0.0)
                    continue
                hs = next((t for t in range(hb + 1, min(n, hb + 1 + sell_wait)) if hit_high(h[t], sp, kH)), None)
                if hs is not None:
                    wins[i][j] += 1
                    pnl[i][j].append((sp - ge_tax(sp, item_id) - b) / b)
                else:
                    pnl[i][j].append((ex - ge_tax(ex, item_id) - b) / b)
    if starts < 4:
        return None
    return {"n": starts, "fill": fills, "win": wins,
            "ev": [[round(statistics.fmean(c) * 100, 1) for c in row] for row in pnl],
            "worst": [[round(min(c) * 100, 1) for c in row] for row in pnl]}


def backtest(h, mids, length, step, reach, buy_wait, sell_wait, item_id, hist=120, every=12, M=None):
    """Walk-forward test of the strategy on the last ~2 weeks, without hindsight: at each start hour t0, compute
    buy/sell from ONLY the `hist` hours before t0 (same method as band()), then replay what happened:
      - buy fills if within `buy_wait` hours an hour traded at/below the buy (hourly avg insta-sell <= buy, >= 2 trades)
      - then sell fills if within `sell_wait` hours an hour traded at/above the sell (avg insta-buy >= sell, >= 2 trades)
      - not sold in time = stuck: relisted at the market at the end (mid of insta-sell and insta-buy)
      - fills use the real intra-hour extremes: the hourly average stretched by the item's 5-minute factor
      - buy never filled = no trade (0)
    Results are % of the buy price, so they compare with today's prices."""
    n = len(h)
    kL, kH = (M["kL"], M["kH"]) if M else (1.0, 1.0)
    out = []
    for t0 in range(hist, n - buy_wait - sell_wait + 1, every):
        ws = windows(h[t0 - hist:t0], mids[t0 - hist:t0], length, step)
        lv = [v for v in mids[t0 - 24:t0] if v]
        if len(ws) < 6 or not lv:
            continue
        level = med(lv)
        dr = drift_of(mids[max(0, t0 - 168):t0])
        B, S = targets(h[t0 - hist:t0], mids[t0 - hist:t0], ws, level, length, reach, dr,
                       rb=range_bound(mids[max(0, t0 - 168):t0]))[:2]
        if B <= 0 or S > B * 3 or S - ge_tax(S, item_id) - B <= 0:
            continue                                   # strategy would not have suggested a trade
        # a fill needs real trading at that price: hourly average beyond the price AND at least 2 trades that hour
        hb = next((i for i in range(t0, t0 + buy_wait) if hit_low(h[i], B, kL)), None)
        if hb is None:
            out.append(("nofill", 0.0, None))
            continue
        hs = next((i for i in range(hb + 1, min(n, hb + 1 + sell_wait)) if hit_high(h[i], S, kH)), None)
        if hs is not None:
            out.append(("win", (S - ge_tax(S, item_id) - B) / B, hs - t0))
        else:
            end = min(n - 1, hb + sell_wait)
            ex = exit_price(h, end, hb, B)
            out.append(("stuck", (ex - ge_tax(ex, item_id) - B) / B, end - t0))
    if len(out) < 4:
        return None
    pnl = [o[1] for o in out]
    wins = [o for o in out if o[0] == "win"]
    return {"n": len(out), "fill": sum(o[0] != "nofill" for o in out), "win": len(wins),
            "stuck": sum(o[0] == "stuck" for o in out),
            "ev": round(statistics.fmean(pnl) * 100, 2),                 # avg result per attempt, % of buy
            "worst": round(min(pnl) * 100, 2),                           # worst single attempt, % of buy
            "hrs": round(med([o[2] for o in wins])) if wins else None}   # typical hours to a completed flip


# ---------------------------------------------------------------- lowball overnight offers
LOWBALL_REACH = (0.3, 0.5, 0.7)   # the dip is reached in 30% / 50% / 70% of 12-hour windows
LOWBALL_HOURS = 12                # the offer sits ~8-12 hours (overnight)


def slope_pd(mids, hours=72):
    """%/day, least-squares slope of the last `hours` hourly mids (log scale)."""
    pts = [(i, math.log(v)) for i, v in enumerate(mids[-hours:]) if v]
    if len(pts) < hours * 0.5:
        return None
    mx = statistics.fmean(p[0] for p in pts); my = statistics.fmean(p[1] for p in pts)
    den = sum((p[0] - mx) ** 2 for p in pts)
    return sum((p[0] - mx) * (p[1] - my) for p in pts) / den * 24 * 100 if den else None


def drops12(h):
    """For every hour with real selling: the lowest insta-sell within the next 12 hours relative to that hour's
    insta-sell price (1.0 = never went lower). = how much further it slid overnight."""
    out = []
    for i in range(len(h) - LOWBALL_HOURS):
        a = h[i]
        if not a.get("avgLowPrice") or (a.get("lowPriceVolume") or 0) < 2:
            continue
        nxt = [x["avgLowPrice"] for x in h[i + 1:i + 1 + LOWBALL_HOURS] if x.get("avgLowPrice") and (x.get("lowPriceVolume") or 0) >= 2]
        if len(nxt) >= 4:
            out.append(min(min(nxt) / a["avgLowPrice"], 1.0))
    return out


def lowball_prices(h, mids, level, ref_low, reaches=LOWBALL_REACH):
    """Low overnight bids: the current insta-sell price x how far it slid within the next 12 hours on `reach` of
    the hours in the last ~2 weeks, deeper still if it is sliding faster now than over that period.
    Sell = the usual daily peak at the level expected 1½ days out (same as Day), i.e. the rebound to normal.
    Returns ([(reach, buy), ...], sell, slide) or None."""
    dr, ws24 = drops12(h), windows(h, mids, 24, 3)
    if len(dr) < 48 or len(ws24) < 6 or not level or not ref_low:
        return None
    s1, s3, base = day_change(mids), slope_pd(mids, 72), slope_pd(mids, len(mids))
    cand = [x for x in (s1, s3) if x is not None]
    if not cand:
        sl = 0.0
    elif min(cand) < 0:
        sl = min(cand)                     # falling: the steeper of the last 24h and the last 3 days
    else:
        sl = min(cand) if len(cand) == 2 else 0.0   # rising: only what both horizons agree on
    sl = max(-8.0, min(3.0, sl))
    # move beyond what the 2-week history already contains (both directions: a rising price lifts the bid,
    # otherwise it never fills; a faster slide pushes it deeper)
    extra = sl - (base or 0.0)
    S = targets(h, mids, ws24, level, 24, 0.70, drift_of(mids))[1]   # = the Day sell (relative and absolute, see targets)
    return [(r, ref_low * pct(dr, r) * (1 + extra / 100 * 0.5)) for r in reaches], S, sl


def lowball_backtest(h, mids, item_id, M=None, hist=120, every=6, sell_wait=48):
    """Walk-forward, no hindsight, for all depths at once: every 6 hours compute the bids/sell from only the 120h
    before (reference = that hour's insta-sell), then: a bid fills if within 12h real trades reached it; then sold if
    within 48h the sell was reached, else relisted at the market (mid) at the end. No fill = 0 (the point of a
    lowball: often nothing happens). Also counts the units that traded at/below the bid on nights it filled."""
    n = len(h)
    kL, kH = (M["kL"], M["kH"]) if M else (1.0, 1.0)
    res = {r: [] for r in LOWBALL_REACH}
    units, units_s = {r: [] for r in LOWBALL_REACH}, {r: [] for r in LOWBALL_REACH}   # bought at the bid / sold at the target
    for t0 in range(hist, n - LOWBALL_HOURS - sell_wait + 1, every):
        lv = [v for v in mids[t0 - 24:t0] if v]
        ref = next((h[i]["avgLowPrice"] for i in range(t0 - 1, t0 - 4, -1) if h[i].get("avgLowPrice")), None)
        if not lv or not ref:
            continue
        pr = lowball_prices(h[t0 - hist:t0], mids[t0 - hist:t0], med(lv), ref)
        if not pr:
            continue
        bids, S, _ = pr
        for r, B in bids:
            if B <= 0 or S - ge_tax(S, item_id) - B <= 0 or S > B * 3:
                continue
            hits = [i for i in range(t0, t0 + LOWBALL_HOURS) if hit_low(h[i], B, kL)]
            if not hits:
                res[r].append(("nofill", 0.0, None))
                continue
            hb = hits[0]
            units[r].append(sum(h[i].get("lowPriceVolume") or 0 for i in hits))
            hs = next((i for i in range(hb + 1, min(n, hb + 1 + sell_wait)) if hit_high(h[i], S, kH)), None)
            if hs is not None:
                units_s[r].append(sum(h[i].get("highPriceVolume") or 0 for i in range(hs, min(n, hb + 1 + sell_wait)) if hit_high(h[i], S, kH)))
                res[r].append(("win", (S - ge_tax(S, item_id) - B) / B, hs - t0))
            else:
                end = min(n - 1, hb + sell_wait)
                ex = exit_price(h, end, hb, B)
                res[r].append(("stuck", (ex - ge_tax(ex, item_id) - B) / B, end - t0))
    out = {}
    for r, o in res.items():
        if len(o) < 6:
            continue
        pnl = [x[1] for x in o]
        wins = [x for x in o if x[0] == "win"]
        out[r] = {"n": len(o), "fill": sum(x[0] != "nofill" for x in o), "win": len(wins),
                  "stuck": sum(x[0] == "stuck" for x in o), "ev": round(statistics.fmean(pnl) * 100, 2),
                  "worst": round(min(pnl) * 100, 2), "hrs": round(med([x[2] for x in wins])) if wins else None,
                  "units": round(med(units[r]), 1) if units[r] else 0,
                  "unitsS": round(med(units_s[r]), 1) if units_s[r] else 0}
    return out


def lowball(h, mids, cm, item_id, level, live_low, M=None):
    """Overnight lowball offers at 3 depths (see lowball_prices). Only bids below the current low count.
    Reference = the current low, but never above the item's normal low for today's level (a spiked low would
    put the 'lowball' in the middle of the spike). Each offer carries its depth factor (bid / reference) so the
    site re-anchors it to the live low, plus the lowest real trade of the last 6h (5-minute data)."""
    lr = med([x["avgLowPrice"] / c for x, c in zip(h, cm) if c and x.get("avgLowPrice") and (x.get("lowPriceVolume") or 0) >= 2])
    ref = min(live_low, level * lr) if (live_low and level and lr) else live_low
    pr = lowball_prices(h, mids, level, ref)
    if not pr:
        return None
    bids, S, dl = pr
    S = round(S)
    try:
        bts = lowball_backtest(h, mids, item_id, M)
    except Exception:
        bts = {}
    out = []
    for r, B in bids:
        B = round(B)
        if B <= 0 or (live_low and B >= live_low) or S > B * 3:
            continue
        net = S - ge_tax(S, item_id) - B
        if net <= 0:
            continue
        out.append({"reach": round(r * 100), "buy": B, "sell": S, "net": net, "roi": round(net / B * 100, 2),
                    "below": round((live_low - B) / live_low * 100, 2) if live_low else None,
                    "f": round(B / ref, 6) if ref else None, "ref": round(ref) if ref else None,
                    "slide": round(dl, 2), "bt": bts.get(r)})
    if out and M:
        t_hr = max(hr for hr, _, _ in M["lows"]) if M["lows"] else None
        rec = [(p, v) for hr, p, v in M["lows"] if t_hr is not None and hr > t_hr - 6]
        if rec:
            m6 = round(min(p for p, v in rec))
            for o in out:
                o["min6h"] = m6
                o["u6"] = sum(v for p, v in rec if p <= o["buy"])
    return out or None


def daily_edge(h, item_id):
    """Per local calendar day: 15th pct low -> 85th pct high, after tax. Median edge + hit rate >= 1.5%."""
    days = {}
    for x in h:
        k = datetime.fromtimestamp(x["timestamp"], TZ).date()
        days.setdefault(k, []).append(x)
    edges = []
    for rows in days.values():
        lo = [x["avgLowPrice"] for x in rows if x.get("avgLowPrice")]
        hi = [x["avgHighPrice"] for x in rows if x.get("avgHighPrice")]
        if len(lo) < 6 or len(hi) < 6:
            continue
        b, s = pct(lo, 0.15), pct(hi, 0.85)
        edges.append((s - ge_tax(s, item_id) - b) / b)
    if len(edges) < 5:
        return None, None
    return round(med(edges) * 100, 2), round(sum(e >= 0.015 for e in edges) / len(edges) * 100)


def hour_pattern(h):
    """Local hours where insta-sell is cheapest / insta-buy is highest relative to that day's median."""
    by_day = {}
    for x in h:
        m = mid_of(x)
        if m:
            by_day.setdefault(datetime.fromtimestamp(x["timestamp"], TZ).date(), []).append(m)
    day_med = {k: med(v) for k, v in by_day.items() if len(v) >= 6}
    lo_r, hi_r = {}, {}
    for x in h:
        dt = datetime.fromtimestamp(x["timestamp"], TZ)
        dm = day_med.get(dt.date())
        if not dm:
            continue
        if x.get("avgLowPrice"):
            lo_r.setdefault(dt.hour, []).append(x["avgLowPrice"] / dm)
        if x.get("avgHighPrice"):
            hi_r.setdefault(dt.hour, []).append(x["avgHighPrice"] / dm)
    lo_avg = {hr: statistics.fmean(v) for hr, v in lo_r.items() if len(v) >= 3}
    hi_avg = {hr: statistics.fmean(v) for hr, v in hi_r.items() if len(v) >= 3}
    buy_hours = sorted(lo_avg, key=lo_avg.get)[:3]
    sell_hours = sorted(hi_avg, key=hi_avg.get, reverse=True)[:3]
    return buy_hours, sell_hours


MIN_TICKS = 4   # a spike/dump must move at least 4 gp: on a 2-5 gp item one gp is 20-50% and means nothing


def event_threshold(mids, x_max):
    """Per-item spike/dump threshold: ~4x the item's normal hourly deviation from its 48h median, between 4% and
    x_max. A calm, very liquid item (Astral rune: ~1% normal swing) counts an 8% dump; a jumpy item keeps x_max."""
    dev = []
    for i in range(48, len(mids), 2):
        win = [v for v in mids[i - 48:i] if v]
        if mids[i] and len(win) >= 30:
            dev.append(abs(mids[i] / med(win) - 1))
    if len(dev) < 20:
        return x_max
    return min(x_max, max(0.04, 4 * med(dev)))


SURGE_X = 1.5      # a real dump/spike: that side traded >= 1.5x its normal hourly volume ...
SURGE_MAX_H = 3    # ... and the move was over within 3 hours. Otherwise it's a slow dip/peak: a lowball/highball


def side_norm(h, i, key, nb=48):
    """Median volume of one side (lowPriceVolume / highPriceVolume) per bucket over the nb buckets before i."""
    return med([(h[j].get(key) or 0) for j in range(max(0, i - nb), i)]) if i > 0 else 0


def episodes_of(hits, gap):
    """Group detected buckets [(i, ts, ratio, vol, norm), ...] into episodes: buckets <= gap apart are one move."""
    out = []
    for e in hits:
        if out and e[0] - out[-1][-1][0] <= gap:
            out[-1].append(e)
        else:
            out.append([e])
    return out


def classify(ep, low, step_h=1):
    """One episode -> (ts, ratio, vol, norm, surge, hours). Extreme bucket = lowest insta-sell (dump) or highest
    insta-buy (spike). surge = short and a real volume burst on that side; else it's a slow dip/peak."""
    ext = min(ep, key=lambda e: e[2]) if low else max(ep, key=lambda e: e[2])
    hours = (ep[-1][0] - ep[0][0] + 1) * step_h
    burst = max((e[3] / e[4]) if e[4] else (9 if e[3] >= 5 else 0) for e in ep)
    return ext[1], ext[2], ext[3], ext[4], hours <= max(SURGE_MAX_H, step_h) and burst >= SURGE_X, hours


def events(h, mids, item_id, base_now):
    """Short-lived moves that RETURN to the local 48h base within 12h (level shifts / pumps are ignored).
    X is per item (event_threshold) and the move must be at least MIN_TICKS gp. Consecutive hours are ONE move.
    Each move is either
      dump / spike      : fast (<= 3h) with a volume burst (>= 1.5x the normal hourly volume on that side):
                          people panic-sell / panic-buy; catch it with an offer while it happens
      lowball / highball: a slow dip / peak at normal volume (hours long): just a few sales below/above the
                          usual range; you catch these with a standing low bid / high listing."""
    x_pct = event_threshold(mids, CFG["spike_pct"])
    n = len(h)
    hs, hd = [], []
    for i in range(48, n):
        win = [v for v in mids[i - 48:i] if v]
        if len(win) < 30:
            continue
        base = med(win)
        fut = [v for v in mids[i + 1:i + 13] if v]
        if len(fut) < 4 and i < n - 3:
            continue
        if abs((med(fut) if fut else base) / base - 1) >= 0.05:
            continue
        x = h[i]
        # troll trades on thin items (Rocking chair "x292" on one sale) are not events: >= 2 trades and within x3 / x0.33
        hp, lp = x.get("avgHighPrice"), x.get("avgLowPrice")
        if hp and hp >= base * (1 + x_pct) and hp - base >= MIN_TICKS and hp <= base * 3 \
                and (x.get("highPriceVolume") or 0) >= 2:
            hs.append((i, x["timestamp"], hp / base, x.get("highPriceVolume") or 0, side_norm(h, i, "highPriceVolume")))
        if lp and lp <= base * (1 - x_pct) and base - lp >= MIN_TICKS and lp >= base / 3 \
                and (x.get("lowPriceVolume") or 0) >= 2:
            hd.append((i, x["timestamp"], lp / base, x.get("lowPriceVolume") or 0, side_norm(h, i, "lowPriceVolume")))

    def summary(ev, kind):
        if not ev:
            return {"events": 0, "days": 0}
        ratio = med([e[1] for e in ev])
        vol = med([e[2] for e in ev])
        days = len({datetime.fromtimestamp(e[0], TZ).date() for e in ev})
        if kind in ("spike", "highball"):
            bid = round(base_now * 0.99)
            lst = round(base_now * ratio)
        else:
            bid = round(base_now * ratio)
            lst = round(base_now * 1.01)
        net = lst - ge_tax(lst, item_id) - bid
        return {"events": len(ev), "days": days, "ratio": round(ratio, 3), "vol": round(vol),
                "norm": round(med([e[3] for e in ev]), 1), "hours": round(med([e[5] for e in ev]), 1),
                "lastH": round((time.time() - ev[-1][0]) / 3600), "bid": bid, "list": lst, "net": net,
                "roi": round(net / bid * 100, 1) if bid else 0,
                "times": [e[0] for e in ev][-12:]}

    out = {}
    for hits, low, fast, slow in ((hs, False, "spike", "highball"), (hd, True, "dump", "lowball")):
        eps = [classify(ep, low) for ep in episodes_of(hits, 2)]
        out[fast] = summary([e for e in eps if e[4]], fast)
        out[slow] = summary([e for e in eps if not e[4]], slow)
    for v in out.values():
        v["thr"] = round(x_pct * 100, 1)
    return out


def detect(h, step_h, thr):
    """Dumps/spikes for the long-term log, same rules as events() but for any timestep: base = median of the prior
    48h, the price must be back within 5% of base within 12h; consecutive buckets are ONE move (its extreme bucket).
    Returns (first timestamp where detection was possible,
             [(ts, kind, ratio, vol, recovery_h, price, surge 1/0, hours)]). surge 0 = slow dip/peak (lowball/highball)."""
    nb, nf = 48 // step_h, 12 // step_h
    min_b, min_f, tail = max(3, int(nb * 0.62)), max(1, 4 // step_h), max(1, 3 // step_h)
    mids = [mid_of(x) for x in h]
    n = len(h)
    if n <= nb:
        return None, []
    hits = {0: [], 1: []}
    for i in range(nb, n):
        win = [v for v in mids[i - nb:i] if v]
        if len(win) < min_b:
            continue
        base = med(win)
        fut = [v for v in mids[i + 1:i + 1 + nf] if v]
        if len(fut) < min_f and i < n - tail:
            continue
        if abs((med(fut) if fut else base) / base - 1) >= 0.05:
            continue
        x = h[i]
        lp, hp = x.get("avgLowPrice"), x.get("avgHighPrice")
        if lp and lp <= base * (1 - thr) and base - lp >= MIN_TICKS and lp >= base / 3 \
                and (x.get("lowPriceVolume") or 0) >= 2:
            hits[0].append((i, x["timestamp"], lp / base, x.get("lowPriceVolume") or 0,
                            side_norm(h, i, "lowPriceVolume", nb), base, lp))
        if hp and hp >= base * (1 + thr) and hp - base >= MIN_TICKS and hp <= base * 3 \
                and (x.get("highPriceVolume") or 0) >= 2:
            hits[1].append((i, x["timestamp"], hp / base, x.get("highPriceVolume") or 0,
                            side_norm(h, i, "highPriceVolume", nb), base, hp))
    out = []
    for k, hl in hits.items():
        for ep in episodes_of(hl, max(1, 2 // step_h)):
            ts, ratio, vol, _, surge, hours = classify(ep, k == 0, step_h)
            ext = next(e for e in ep if e[1] == ts)
            i, base = ep[-1][0], ext[5]
            rec = -1
            for j in range(i + 1, min(n, i + 1 + nf * 2)):
                if mids[j] and abs(mids[j] / base - 1) < 0.05:
                    rec = (j - ext[0]) * step_h
                    break
            out.append((ts, k, ratio, vol, rec, ext[6], 1 if surge else 0, hours))
    out.sort()
    return h[nb]["timestamp"], out


# ----------------------------------------------------------------------------- long-term event log
# items[id] = {"n": name, "h": [...hourly events], "h0": first covered hour, "ht": last update hour,
#              "q": [...6h backfill events], "q0": first covered hour, "qt": last backfill hour}
# event = [hour index (unix ts // 3600), kind 0=dump 1=spike, price/base x1000, volume, recovery h (-1 = n/a), price,
#          surge 1 = fast + volume burst (dump/spike) / 0 = slow dip/peak (lowball/highball), hours the move lasted]
# (older entries have no surge/hours: shown as dump/spike)
EVENTS_FILE = DATA / "events.json"
LOG = {"v": 1, "updated": None, "items": {}}


def log_load(obj):
    if isinstance(obj, dict) and isinstance(obj.get("items"), dict):
        LOG.update(v=1, updated=obj.get("updated"), items=obj["items"])
        return True
    return False


def log_merge(item_id, name, step_h, win_start, evs):
    """Replace the events inside the freshly scanned window, keep the older ones."""
    if win_start is None:
        return
    rec = LOG["items"].setdefault(str(item_id), {})
    rec["n"] = name
    key = "h" if step_h == 1 else "q"
    ws = int(win_start // 3600)
    kept = [e for e in rec.get(key, []) if e[0] < ws]
    new = [[int(ts // 3600), k, round(r * 1000), int(v), int(rh), round(p), int(sg), int(hr)] for ts, k, r, v, rh, p, sg, hr in evs]
    cut = int(time.time() // 3600) - CFG["event_keep_days"] * 24
    rec[key] = [e for e in kept + new if e[0] >= cut]
    rec[key + "0"] = max(min(rec.get(key + "0", ws), ws), cut)
    rec[key + "t"] = int(time.time() // 3600)


def log_prune():
    cut = int(time.time() // 3600) - CFG["event_keep_days"] * 24
    for k in [k for k, r in LOG["items"].items() if max(r.get("ht", 0), r.get("qt", 0)) < cut]:
        del LOG["items"][k]


def log_dump():
    LOG["updated"] = time.time()
    return json.dumps(LOG, separators=(",", ":"))


def drop_quantiles(h, H, kL=1.0, mids=None, up=False):
    """How far the insta-sell price drops below the current one within the next H hours, over the last ~15 days:
    19 quantiles (5%..95%) of 'deepest low in the next H hours vs the low now', in %. The frontend turns this into
    the chance that a bid X% under the live low fills within H hours: a backtest fill rate is an average over all
    starts, but a bid 3% under the low while the item is spiking fills far less often (Masori body)."""
    lows = [x.get("avgLowPrice") if (x.get("lowPriceVolume") or 0) >= 1 else None for x in h]
    d = []
    for i in range(max(0, len(lows) - 360), len(lows) - H):
        if not lows[i]:
            continue
        if up:   # only starts that came after a rising 18h, like now (a rally makes a dip back less likely)
            sl = recent_slope(mids[:i + 1])
            if sl is None or sl <= 0.5:
                continue
        fut = [v for v in lows[i + 1:i + 1 + H] if v]
        if len(fut) < H * 0.4:
            continue
        d.append(max(0.0, (1 - min(fut) * kL / lows[i]) * 100))   # kL: real lows within an hour sit under the average
    if len(d) < 48:
        return None
    d.sort()
    return [round(d[min(len(d) - 1, int(len(d) * q / 20))], 2) for q in range(1, 20)]


RP_PSTUCK = 0.30   # max stuck risk for Best plan picks (see replay_grid)
RP_G = (0, 0.5, 1, 1.5, 2, 3, 4)          # bid this % under the insta-sell price at the start
RP_M = (0.3, 0.6, 1.0, 1.5, 2.0, 3.0)      # sell at buy + this % AFTER tax
RP_BUY_H, RP_SELL_H, RP_TRAIN = 12, 24, 240
RP_TOL = 0.006       # real trades go this far beyond an hour's AVERAGE price (61 real fills Dec 15-26: median 0.55% each side)
RP_EXT_H = 72        # a sell not done within 24h stays listed 3 more days at its price before it counts as dumped (how it's really played)
RP_ACF = 24                                # hourly starts overlap a lot: ~24 of them make one independent try


def _safe(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception as e:   # an optional extra must never cost the item its whole analysis
        print(f"  {fn.__name__} failed: {e}", flush=True)
        return None


RP_SHARE = 0.5                             # your share of the units traded at your price (site default)
RP_PSTUCK_MAX = 0.60                       # Max profit mode: more stuck risk for more expected gp. Was 0.40; since a
# sell that misses 24h stays listed 3 more days (RP_EXT_H) a 'stuck' flip mostly still sells. Out-of-sample Dec 4-19 (choose
# on 7 days, judge the next 7): cap 0.40 -> 202 items, real +0.94% per try, 87% positive, 43m in total; cap 0.60 -> 242
# items, +1.06%, 86% positive, 121m (10-250m items +0.23% -> +0.37%); 0.80 was worse (+0.57%, 74%). Nightmare staff Dec 28:
# bid at the 17.64m low, sell 18.37m, +0.99% per try but 'stuck' 72% of 24h windows at only -0.6% -> left out at 0.40.
RP_BIG = 2.5e8                             # from here the 5m tax cap makes the tax less than 2%: one unit per offer
RP_QK = (0.25, 0.5, 0.75, 1)               # parts of the full quantity that are tried


RANGE_W, RANGE_QB, RANGE_QS, RANGE_FLAT, RANGE_EP = 24, 0.25, 0.75, 0.5, 4


def level_hit(vals, k, low=True):
    """Lowest (low=True) / highest price that the hourly series reached in >= k separate stretches (runs of hours)."""
    import numpy as np
    v = np.asarray(vals, float)
    cands = np.unique(v[~np.isnan(v)])
    if not len(cands):
        return None
    for c in (cands if low else cands[::-1]):
        hit = (v <= c) if low else (v >= c)
        hit = np.where(np.isnan(v), False, hit)
        if int((hit & ~np.r_[False, hit[:-1]]).sum()) >= k:
            return float(c)
    return None


def range_grid(h, iid, limit=None, tol=None):
    """Range now: when the last 24h went sideways (slope < 0.5%/day), bid at the 25% quantile of its hourly insta-sell
    prices and sell at the 75% quantile of its insta-buy prices - reading the band off the chart (Bow of Faerdhinen
    Dec 27: 69.62m / 71.6m all evening while the 10-day replay saw only the slide from 77m). Replayed per item over the
    last ~10 days, sideways starts only: fill within 12h, sold within 24h, else listed RP_EXT_H more, else mid minus tax.
    Test over all items Dec 4-19 (sideways 24h, 25/75%): fill 84%, sold within 24h 70%, 78% of tries in profit;
    10-250m items +0.21% per try (76% in profit), 250m+ +0.21% (88%)."""
    import numpy as np
    TB, TS = tol or (RP_TOL, RP_TOL)
    n = len(h)
    if n < RANGE_W + 12 + 24 + RP_EXT_H + 60:
        return None
    lo = np.array([x.get("avgLowPrice") or np.nan for x in h], float)
    hi = np.array([x.get("avgHighPrice") or np.nan for x in h], float)
    vol = np.array([(x.get("lowPriceVolume") or 0) + (x.get("highPriceVolume") or 0) for x in h], float)
    mid = np.where(np.isnan(lo), hi, np.where(np.isnan(hi), lo, (lo + hi) / 2))
    tx = (lambda p: min(p * 0.02, 5e6) if p >= 50 else 0.0) if iid != 13190 else (lambda p: 0.0)
    x = np.arange(RANGE_W)

    def setup(t):
        L, H, M = lo[t - RANGE_W + 1:t + 1], hi[t - RANGE_W + 1:t + 1], mid[t - RANGE_W + 1:t + 1]
        if np.isnan(L).sum() > RANGE_W * 0.3 or np.isnan(H).sum() > RANGE_W * 0.3 or np.median(vol[t - RANGE_W + 1:t + 1]) < 2:
            return None
        ok = ~np.isnan(M)
        if ok.sum() < RANGE_W * 0.6 or abs(np.polyfit(x[ok], np.log(M[ok]), 1)[0] * 24 * 100) >= RANGE_FLAT:
            return None
        # the levels you'd read off the chart: the LOWEST price the insta-sells reached in >= 4 separate stretches of the
        # last 24h, and the HIGHEST price the insta-buys reached in >= 4 (Nightmare staff Dec 28: lows under 17.7m again
        # and again while the 25% band said 17.78m). All items Dec 4-19, sideways 24h, 10m+: +0.35% per try (fill 74%,
        # 61% in profit) vs +0.16% for the 25/75% bands (fill 87%, 81% in profit).
        # the levels themselves are prices that really showed up in the hourly data, NOT shifted by the fill tolerance:
        # 'lowest hourly low x (1 - tolerance)' put a Zaryte crossbow bid at 301.7m, a price not seen in 6 days (Dec 28).
        # (The tolerance only decides, in the replay, whether such a bid would have filled.)
        B, S = level_hit(L, RANGE_EP, True), level_hit(H, RANGE_EP, False)
        if B is None or S is None:
            return None
        return (B, S) if S - tx(S) - B > 0 else None

    last = n - 1 - 12 - 24 - RP_EXT_H
    res, fills, solds = [], 0, 0
    for t in range(max(RANGE_W, last - RP_TRAIN), last + 1):
        st = setup(t)
        if not st:
            continue
        B, S = st
        fi = next((k for k in range(t + 1, t + 13) if not np.isnan(lo[k]) and lo[k] * (1 - TB) <= B), None)
        if fi is None:
            res.append(0.0)
            continue
        fills += 1
        sk = next((k for k in range(fi + 1, fi + 25 + RP_EXT_H) if not np.isnan(hi[k]) and hi[k] * (1 + TS) >= S), None)
        if sk is not None:
            solds += sk <= fi + 24
            res.append((S - tx(S) - B) / B * 100)
        else:
            em = mid[min(n - 1, fi + 24 + RP_EXT_H)]
            res.append((em - tx(em) - B) / B * 100 if not np.isnan(em) else -5.0)
    if len(res) < 24:
        return None
    r = np.array(res)
    ne = len(res) / 24
    out = {"n": len(res), "fill": round(fills / len(res), 3), "sold": round(solds / fills, 3) if fills else 0,
           "mean": round(float(r.mean()), 3), "lcb": round(float(r.mean() - 1.28 * r.std() / max(1.0, ne) ** 0.5), 3)}
    now = setup(n - 1)
    out["now"] = bool(now)
    if now:
        out["bid"], out["list"] = int(now[0]), int(now[1])
    return out


def lines_grid(h, iid, limit=None, tol=None, W=72, k=3, flat=1.0, bw=24, sw=48, span=None):
    """Lines (Spikes & dumps): the lines you'd draw on a multi-day chart. Over the last W hours (sideways: slope under
    `flat` %/day): buy line = the LOWEST price the insta-sells reached in >= k separate stretches (a recurring dip /
    lowball level), sell line = the HIGHEST price the insta-buys reached in >= k separate stretches (a recurring spike).
    A buy offer at the buy line stands `bw` hours, then the sell at the sell line `sw` hours, else listed RP_EXT_H more,
    else mid minus tax. Replayed per item over the last ~10 days (every hour a start)."""
    import numpy as np
    TB, TS = tol or (RP_TOL, RP_TOL)
    n = len(h)
    if n < W + bw + sw + RP_EXT_H + 48:
        return None
    lo = np.array([x.get("avgLowPrice") or np.nan for x in h], float)
    hi = np.array([x.get("avgHighPrice") or np.nan for x in h], float)
    vol = np.array([(x.get("lowPriceVolume") or 0) + (x.get("highPriceVolume") or 0) for x in h], float)
    mid = np.where(np.isnan(lo), hi, np.where(np.isnan(hi), lo, (lo + hi) / 2))
    tx = (lambda p: min(p * 0.02, 5e6) if p >= 50 else 0.0) if iid != 13190 else (lambda p: 0.0)
    x = np.arange(W)

    def setup(t):
        L, H, M = lo[t - W + 1:t + 1], hi[t - W + 1:t + 1], mid[t - W + 1:t + 1]
        if np.isnan(L).sum() > W * 0.3 or np.isnan(H).sum() > W * 0.3 or np.median(vol[t - W + 1:t + 1]) < 2:
            return None
        ok = ~np.isnan(M)
        if ok.sum() < W * 0.6 or abs(np.polyfit(x[ok], np.log(M[ok]), 1)[0] * 24 * 100) >= flat:
            return None
        # the levels themselves are prices that really showed up in the hourly data, NOT shifted by the fill tolerance:
        # 'lowest hourly low x (1 - tolerance)' put a Zaryte crossbow bid at 301.7m, a price not seen in 6 days (Dec 28).
        # (The tolerance only decides, in the replay, whether such a bid would have filled.)
        B, S = level_hit(L, k, True), level_hit(H, k, False)
        if B is None or S is None or S - tx(S) - B <= 0:
            return None
        return B, S

    last = n - 1 - bw - sw - RP_EXT_H
    rng = range(max(W, last - RP_TRAIN), last + 1) if span is None else range(max(W, span[0]), min(last, span[1]) + 1)
    res, fills, solds = [], 0, 0
    for t in rng:
        st = setup(t)
        if not st:
            continue
        B, S = st
        fi = next((j for j in range(t + 1, t + 1 + bw) if not np.isnan(lo[j]) and lo[j] * (1 - TB) <= B), None)
        if fi is None:
            res.append(0.0)
            continue
        fills += 1
        sk = next((j for j in range(fi + 1, fi + 1 + sw + RP_EXT_H) if not np.isnan(hi[j]) and hi[j] * (1 + TS) >= S), None)
        if sk is not None:
            solds += sk <= fi + sw
            res.append((S - tx(S) - B) / B * 100)
        else:
            em = mid[min(n - 1, fi + sw + RP_EXT_H)]
            res.append((em - tx(em) - B) / B * 100 if not np.isnan(em) else -5.0)
    if len(res) < (24 if span is None else 12):
        return None
    r = np.array(res)
    ne = len(res) / 24
    out = {"n": len(res), "fill": round(fills / len(res), 3), "sold": round(solds / fills, 3) if fills else 0,
           "mean": round(float(r.mean()), 3), "lcb": round(float(r.mean() - 1.28 * r.std() / max(1.0, ne) ** 0.5), 3)}
    if span is None:
        now = setup(n - 1)
        out["now"] = bool(now)
        if now:
            out["bid"], out["list"] = int(now[0]), int(now[1])
    return out


def night_start_utc():
    """UTC hour of 23:00 in DISPLAY_TZ (Europe/Amsterdam: 22 in winter, 21 in summer)."""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(os.environ.get("DISPLAY_TZ") or "Europe/Amsterdam")
        loc = datetime.now(tz).replace(hour=23, minute=0, second=0, microsecond=0)
        return (loc.utcoffset() and (23 - int(loc.utcoffset().total_seconds() // 3600)) % 24) or 22
    except Exception:
        return 22


# buy limits the Wiki doesn't have, matched to similar items by limits_match.py (Dec 28): {id: [limit, how]}
try:
    LIMITS_EXTRA = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "limits_extra.json")))
except Exception:
    LIMITS_EXTRA = {}


def item_tol(M):
    """How far real trades go beyond an hour's AVERAGE price, per item (from its 5-minute data: kL / kH = the usual
    lowest / highest 5-minute average within an hour vs the hour's average). One 0.6% for every item let the replay
    'fill' a Twisted bow bid 0.5% under the low every hour (0.6% of 1.39b = 8m) while no trade came near it for 12h
    (its kL = 0.9988: 0.12%). Mid-priced items average ~0.4% / 0.55%, matching the 61 real fills (median 0.55%)."""
    if not M or not M.get("kL") or not M.get("kH"):
        return None
    return (min(0.015, max(0.001, 1 - M["kL"])), min(0.015, max(0.001, M["kH"] - 1)))


DIP_G = (2, 3, 4, 6, 8, 10, 13, 16, 20)      # standing bid: % under the 48h base
DIP_S = (-2, -1, 0, 1)
# base = median mid of the last 6 hours, not 48 (Antidote++(4) Dec 27: 48h base 8,822 while it traded at 9,300 -> a bid
# of 7,940, -15% under the live low). Out-of-sample (Dec 4-19, 303 items, choose on 5 days, judge the next 9): real gp/day
# per item 268k (48h base) -> 516k (6h base), 92% positive (was 88%), real/predicted 0.61 (was 0.30). And the chosen setup
# must sell within 24h at least half the time (Antidote: the pick sold only 32% within 24h and lived off long holds).
DIP_BASE_H = 6
DIP_MIN_SOLD = 0.5                        # its sell: % vs the 48h base (taxed)


def dip_grid(h, iid, limit=None, span=None, cells_out=None, tol=None, bw=24, sw=24, start_utc=None):
    """Standing dip bid (Spikes & dumps): a buy offer that sits g% under the 48h base for a day and sells back near
    the base. Many items dip deep several times a week (Ancient brew(4): hourly lows 10-25% under its base on most
    days) while the event detector only counted the few 'clean' >= 10% moves and bid at their median depth, which then
    rarely filled. Replay over the last ~10 days, every hour as a start: the bid fills if an hour's average insta-sell
    comes within RP_TOL of it within 24h (qty = a quarter of what traded at/below it, max one buy limit); the sell at
    base x (1+s) goes if an hour's insta-buy reaches it within 24h, else stays listed RP_EXT_H more hours, else sold at
    the mid minus tax. Score per setup = average gp per day the offer stands; pick the best pessimistic one."""
    import numpy as np
    TB, TS = tol or (RP_TOL, RP_TOL)
    if not h or len(h) < 48 + 24 + 24 + RP_EXT_H + 48:
        return None
    lim = limit or 8
    n = len(h)
    lo = np.array([x.get("avgLowPrice") or np.nan for x in h], float)
    hi = np.array([x.get("avgHighPrice") or np.nan for x in h], float)
    lv = np.array([x.get("lowPriceVolume") or 0 for x in h], float)
    mids = [mid_of(x) for x in h]
    mid = np.array([v or np.nan for v in mids], float)
    base = np.full(n, np.nan)
    for t in range(48, n):
        w = [v for v in mids[t - DIP_BASE_H:t] if v]
        if len(w) >= DIP_BASE_H * 0.6:
            base[t] = med(w)
    last = n - 1 - bw - sw - RP_EXT_H
    rng = range(max(48, last - RP_TRAIN), last + 1) if span is None else range(max(48, span[0]), min(last, span[1]) + 1)
    T = [t for t in rng if not np.isnan(base[t]) and (start_utc is None or time.gmtime(h[t]["timestamp"]).tm_hour == start_utc)]
    if len(T) < ((96 if span is None else 48) if start_utc is None else (8 if span is None else 4)):
        return None
    T = np.array(T)
    tax = (lambda p: np.where(p >= 50, np.minimum(p * 0.02, 5e6), 0.0)) if iid != 13190 else (lambda p: p * 0.0)
    K = np.arange(1, bw + 1)
    LOW = lo[T[:, None] + K]                         # starts x the 24 hours the bid stands
    LV = lv[T[:, None] + K]
    bt = base[T]
    J = np.arange(1, sw + 1 + RP_EXT_H)
    cells = []
    for g in DIP_G:
        B = bt * (1 - g / 100)
        hit = np.nan_to_num(LOW, nan=np.inf) * (1 - TB) <= B[:, None]
        filled = hit.any(1)
        if not filled.any():
            continue
        fi = T + 1 + hit.argmax(1)
        units = np.maximum(1.0, np.minimum(lim, (LV * hit).sum(1) * 0.25))
        HWm = hi[np.minimum(fi[:, None] + J, n - 1)] * (1 + TS)
        em = mid[np.minimum(fi + sw + RP_EXT_H, n - 1)]
        for sp in DIP_S:
            if sp / 100 + 1 <= (1 - g / 100) / 0.98 + 0.002:
                continue
            S = bt * (1 + sp / 100)
            ok = np.nan_to_num(HWm, nan=0) >= S[:, None]
            done = ok.any(1)
            in24 = ok[:, :sw].any(1)
            pnl = np.where(done, S - tax(S) - B, np.where(np.isnan(em), -B * 0.05, np.nan_to_num(em) - tax(np.nan_to_num(em)) - B))
            r = np.where(filled, units * pnl, 0.0)
            ne = len(T) / 24 if start_utc is None else len(T) / 1.5   # overnight: one start a day, neighbouring days overlap a bit
            mean = float(r.mean())
            lcb = mean - 1.28 * float(r.std()) / max(1.0, ne) ** 0.5
            nf = int(filled.sum())
            cells.append({"g": g, "s": sp, "fill": round(nf / len(T), 3), "sold": round(float((in24 & filled).sum()) / nf, 3) if nf else 0,
                          "day": round(mean), "lcb": round(lcb), "n": len(T)})
    if cells_out is not None:
        cells_out.extend(cells)
    if not cells:
        return None
    ok = [c for c in cells if c["sold"] >= DIP_MIN_SOLD] or cells
    best = max(ok, key=lambda c: c["lcb"])
    w = [v for v in mids[-DIP_BASE_H:] if v]
    bn = med(w) if len(w) >= DIP_BASE_H * 0.6 else None
    if not bn or best["lcb"] <= 0:
        return {"edge": False, **best}
    return {"edge": True, **best, "bid": int(bn * (1 - best["g"] / 100)), "list": int(bn * (1 + best["s"] / 100)), "base": int(bn)}


def replay_grid(h, iid, limit=None, ext=None, span=None, tol=None):
    """What the Day/Night plan does, replayed on this item's last 5 days of hourly starts: bid g% under the insta-sell
    price, it must fill within 12h (an hour whose average insta-sell x 0.996 reached it), then sell at +m% after tax
    within 24h (average insta-buy x 1.004 reached it); otherwise it counts at the mid price minus tax after 24h.
    Volume (Dec 24): a price that was touched by one trade is not a full offer. qB / qS = the units that typically traded
    at/below the bid in those 12h and at/above the sell in those 24h; the offer (q) is at most RP_SHARE of the smaller
    one and one buy limit (no gp budget). Fill and sold are the share OF THOSE UNITS that went through, not 'price touched'.
    Per (g, m): fill rate, sold rate, expected result per attempt and a safe one (pessimistic chance of getting stuck
    x a stuck loss tied to the item's normal 24h move). The plan only uses a cell whose safe result is above zero. Replay test (eval_plan.py) Dec 13-17: the old backtest picks lost ~0.2-0.6% per try
    (buys at the low on pricey items, predicted +), this rule was the most robust of the ones tested."""
    import numpy as np
    n = len(h)
    EXT = RP_EXT_H if ext is None else ext
    TB, TS = tol or (RP_TOL, RP_TOL)
    if n < 96 + RP_BUY_H + RP_SELL_H + EXT + 20:     # up to 10 days of starts, at least 4
        return None
    lo = np.array([x.get("avgLowPrice") or np.nan for x in h], float)
    hi = np.array([x.get("avgHighPrice") or np.nan for x in h], float)
    mid = np.where(np.isnan(lo), hi, np.where(np.isnan(hi), lo, (lo + hi) / 2))
    last = n - 1 - RP_BUY_H - RP_SELL_H - EXT
    T = np.arange(max(0, last - RP_TRAIN), last + 1) if span is None else np.arange(max(0, span[0]), min(last, span[1]) + 1)
    T = T[~np.isnan(lo[T])]
    if len(T) < 40:
        return None
    LW = np.stack([lo[T + k] for k in range(1, RP_BUY_H + 1)], 1) * (1 - TB)          # starts x 12
    HW = np.stack([hi[np.minimum(np.arange(n) + k, n - 1)] for k in range(1, RP_SELL_H + 1)], 1) * (1 + TS)   # all hours x 24
    # units per hour; an hour whose average only came within 0.4% of the price counts half (part of it traded there)
    lv = np.array([x.get("lowPriceVolume") or 0 for x in h], float)
    hv = np.array([x.get("highPriceVolume") or 0 for x in h], float)
    LQ = np.stack([lv[T + k] for k in range(1, RP_BUY_H + 1)], 1)
    HQ = np.stack([hv[np.minimum(np.arange(n) + k, n - 1)] for k in range(1, RP_SELL_H + 1)], 1)
    end_mid = mid[np.minimum(np.arange(n) + RP_SELL_H + EXT, n - 1)]
    # still listed after the 24h window: sold later at the same price if an hour's insta-buy reaches it within EXT hours
    HW2 = np.stack([hi[np.minimum(np.arange(n) + k, n - 1)] for k in range(RP_SELL_H + 1, RP_SELL_H + EXT + 1)], 1) * (1 + TS) if EXT else None
    # the item's normal 24h move: what a stuck sell typically costs on top of the tax when it hasn't happened yet
    r24 = mid[T + RP_SELL_H] / mid[T] - 1
    vol24 = float(np.nanstd(r24) * 100) if np.sum(~np.isnan(r24)) > 20 else 5.0
    cells = []
    for g in RP_G:
        B = lo[T] * (1 - g / 100)
        # even a bid AT the insta-sell price only fills once someone sells into it later (no instant fill)
        hit = LW <= B[:, None]
        ok = hit.any(1)
        f = T + 1 + hit.argmax(1)
        ub = (LQ * hit * np.where(LW / (1 - TB) <= B[:, None], 1.0, 0.5)).sum(1)     # units traded at/below the bid
        for m in RP_M:
            S = B * (1 + m / 100) / 0.98
            S = np.where(S * 0.02 > 5e6, B * (1 + m / 100) + 5e6, S)
            if not ok.any():
                cells.append({"g": g, "m": m, "n": int(len(T)), "fill": 0.0, "sold": 0, "mean": 0.0, "lcb": 0.0, "stuck": None, "obs": 0.0})
                continue
            fi, Bk, Sk = f[ok], B[ok], S[ok]
            sh = HW[fi] >= Sk[:, None]
            us = (HQ[fi] * sh * np.where(HW[fi] / (1 + TS) >= Sk[:, None], 1.0, 0.5)).sum(1)   # units traded at/above the sell
            qB = float(np.median(ub[ok]))
            qS = float(np.median(us[us > 0])) if (us > 0).any() else 0.0
            # how many to offer: the full amount (one buy limit / your share of the volume) or a part of it; whatever earns
            # most. From 250m (where the 2% tax hits its 5m cap) always ONE: full offers there lost up to 350m a round
            full = max(1, math.floor(min(limit or 8, RP_SHARE * min(qB, qS))))
            qs = {1} if float(np.median(Bk)) >= RP_BIG else {max(1, math.floor(full * k)) for k in RP_QK} | {1}
            tx = lambda p: np.minimum(5e6, np.floor(p * 0.02))
            win = (Sk - tx(Sk) - Bk) / Bk * 100
            em = end_mid[fi]
            em = np.where(np.isnan(em), Bk, em)
            stuck = (em - tx(em) - Bk) / Bk * 100
            if EXT:
                stuck = np.where(np.nan_to_num(HW2[fi]) .__ge__(Sk[:, None]).any(1), win, stuck)
            for q in sorted(qs):
                ff = np.minimum(1.0, RP_SHARE * ub[ok] / q)                                      # share of the offer that fills
                sf = np.where(ff > 0, np.minimum(1.0, RP_SHARE * us / np.maximum(q * ff, 1e-9)), 0.0)   # of those: share that sells
                pnl = ff * (sf * win + (1 - sf) * stuck)
                # Risk, Bayesian on EFFECTIVE tries (24 overlapping hourly starts ~ 1 independent day): 0 stuck in 10 days
                # is not 'never stuck' (a wide permanent spread made thin items look certain: Chasm teleport scroll 3%
                # 'safe' at +47% vs its 60-day price). Stuck loss = what was seen, pulled toward -(tax + normal 24h move).
                nf, ns = float(ff.sum()), float((ff * (1 - sf)).sum())      # in full offers
                if nf <= 0:
                    cells.append({"g": g, "m": m, "n": int(len(T)), "fill": 0.0, "sold": 0, "mean": 0.0, "lcb": 0.0, "stuck": None, "obs": 0.0})
                    continue
                ne = nf / RP_ACF
                p = (ns / RP_ACF + 1) / (ne + 2)
                p_hi = min(1.0, p + 1.28 * math.sqrt(p * (1 - p) / (ne + 2)))
                # tax part of the prior: 2%, but capped at 5m -> on a 2b item only 0.25% (was always 2%: overstated the
                # stuck loss of expensive items, Obligator / Twisted bow Dec 25)
                L_prior = -(min(2.0, 5e6 / max(float(np.median(Bk)), 1.0) * 100) + vol24)
                L = float(((stuck * ff * (1 - sf)).sum() + RP_ACF * L_prior) / (ns + RP_ACF))
                wsold = ff * sf
                Wv = float((win * wsold).sum() / wsold.sum()) if wsold.sum() > 0 else float(win.mean())
                fr = float(ff.sum() / len(T))
                exp_ = fr * ((1 - p) * Wv + p * L)
                safe = fr * ((1 - p_hi) * Wv + p_hi * L)
                cell = {"g": g, "m": m, "n": int(len(T)), "fill": round(fr, 3), "sold": round(1 - ns / nf, 3),
                        "mean": round(float(exp_), 3), "lcb": round(float(safe), 3), "stuck": round(L, 2), "obs": round(float(pnl.sum() / len(T)), 3),
                        "q": int(q), "qB": round(qB, 1), "qS": round(qS, 1),
                        "pstuck": round(float(p_hi), 3), "vol24": round(vol24, 2)}
                cells.append(cell)
    # Balanced: the setup with the best EXPECTED result among those with stuck risk <= 30% and fill >= 60%.
    # Was <= 50% (replay Dec 11-17: +7.7m per round of 8). The live log (Dec 19-23, 88 hourly plans, judged 36h later)
    # said otherwise: Balanced predicted +7.9m per round, really -5.5m (sold within 24h 57% vs 82% predicted); its picks
    # with stuck risk 0.4-0.5 lost ~0.5m each. Only picks <= 0.3: +1.9m per round, 93% of rounds in profit, worst -3.6m.
    # by expected gp for one offer (result x units), not by % alone: a big margin that only a few units reach loses
    gp = lambda c, k: c[k] * (1 - c["g"] / 100) * c.get("q", 1)
    def top(cap):
        ok_ = [c for c in cells if c.get("pstuck") is not None and c["pstuck"] <= cap and c["fill"] >= 0.6 and c["mean"] > 0]
        return dict(max(ok_, key=lambda c: gp(c, "mean"))) if ok_ else None
    bal, mx = top(RP_PSTUCK), top(RP_PSTUCK_MAX)     # Max profit: replay Dec 12-22, see README
    capped = [c for c in cells if c.get("pstuck") is not None and c["pstuck"] <= RP_PSTUCK]   # Safe too (log: <= 0.3 in profit 86% of rounds)
    pos = [c for c in capped if c["lcb"] > 0]
    best = max(pos, key=lambda c: gp(c, "lcb")) if pos else max(capped or cells, key=lambda c: c["lcb"])
    if best["lcb"] > 0:
        best["edge"] = True
        best["bal"], best["max"] = bal, mx
        return best
    # no cell clears the bar: report the best one that fills at least a fifth of the time, marked as no edge
    alt = [c for c in cells if c["fill"] >= 0.2]
    best = dict(max(alt, key=lambda c: c["mean"]) if alt else best)
    best["edge"] = False
    best["bal"], best["max"] = bal, mx
    return best


def analyse(meta, live, d24, h, lt=None, ltv=None, m5=None):
    if len(h) < 120:
        return None
    iid = meta["id"]
    mids = [mid_of(x) for x in h]
    valid = [m for m in mids if m]
    if len(valid) < 72:
        return None
    base_now = med([m for m in mids[-48:] if m] or valid[-24:])
    low, high = live.get("low"), live.get("high")
    now = time.time()
    cm = centered_mids(mids)
    level = current_level(mids, live)
    try:
        M = m5_model(m5, h)
    except Exception:
        M = None

    # daily-median stability over the window (how much the level itself moves)
    dm = []
    for d in range(0, len(mids), 24):
        w = [v for v in mids[d:d + 24] if v]
        if len(w) > 6:
            dm.append(med(w))
    stability = round((max(dm) / min(dm) - 1) * 100) if len(dm) > 2 else None

    def mean_range(a, b):
        w = [v for v in mids[a:b] if v]
        return statistics.fmean(w) if w else None

    n = len(mids)
    m_last3, m_prev3 = mean_range(n - 72, n), mean_range(n - 144, n - 72)
    m_first2, m_last2 = mean_range(0, 48), mean_range(n - 48, n)
    tr3d = round((m_last3 / m_prev3 - 1) * 100, 1) if m_last3 and m_prev3 else None
    trwin = round((m_last2 / m_first2 - 1) * 100, 1) if m_last2 and m_first2 else None
    m_l24, m_p24 = mean_range(n - 24, n), mean_range(n - 48, n - 24)
    tr24 = round((m_l24 / m_p24 - 1) * 100, 1) if m_l24 and m_p24 else None   # last 24h vs the 24h before

    drift, d1, d3, d7, downs = drift_parts(mids)
    rb = range_bound(mids)
    falling = is_falling(d3, d7, downs, ltv, d1)
    vs60_ = (level / lt - 1) * 100 if level and lt else None
    # below its 60-day normal AND still going down over the last week = an ongoing slide (Bow of Faerdhinen Dec 2026)
    if vs60_ is not None and d7 is not None and vs60_ <= -max(5, 2.0 * (ltv if ltv is not None else 4.0)) and d7 < 0:
        falling = True
    edge, hit = daily_edge(h, iid)
    buy_h, sell_h = hour_pattern(h)
    ev = events(h, mids, iid, level or base_now)

    # long-term context: today's level vs the 60-day median (from the 6h data). Catches buying into a pump/rally
    # that only looks "normal" in the last 2 weeks (e.g. the BGS rally of Dec 2026).
    # Thresholds scale with the item's own normal deviation (ltv): volatile cheap items need a bigger move.
    vs60 = round((level / lt - 1) * 100, 1) if level and lt else None
    dev = ltv if ltv is not None else 4.0
    risk = []
    if vs60 is not None and vs60 >= max(5, 2.0 * dev):
        risk.append("above normal")
    if trwin is not None and trwin >= max(8, 2.5 * dev):
        risk.append("rally")
    if ((tr3d is not None and tr3d <= -max(4, 1.5 * dev)) or (trwin is not None and trwin <= -max(10, 2.5 * dev))
            or (tr24 is not None and tr24 <= -max(3, 1.0 * dev)) or falling):
        risk.append("falling")

    state = "normal"
    if high and high >= base_now * 1.08:
        state = "spiking"
    elif low and low <= base_now * 0.92:
        state = "dumping"

    # the Wiki has no buy limit for ~500 items (Wilderness crabs teleport, new skilling items...). 8 made a 26k/day tablet
    # look like 32 fills a day. Estimate instead: half of what trades on the thinner side per 4h window, at least 8,
    # at most 10,000 (Dec 28). Shown as "~990?" with the reason.
    vthin = min(d24.get("highPriceVolume") or 0, d24.get("lowPriceVolume") or 0)
    lim_how = None
    if not meta.get("limit") and str(iid) in LIMITS_EXTRA:   # matched to a similar item (limits_match.py)
        lim_est, lim_how = LIMITS_EXTRA[str(iid)][0], "matched: " + LIMITS_EXTRA[str(iid)][1]
    else:
        lim_est = max(8, min(10000, round(0.5 * vthin / 6))) if not meta.get("limit") else None
        if lim_est is not None: lim_how = "estimated from volume (half of the thinner side per 4h, min 8, max 10,000)"
    meta = {**meta, "limit": meta.get("limit") or lim_est}
    res = {
        "id": iid, "name": meta["name"], "members": meta.get("members", True),
        # the Wiki has no buy limit for some items (e.g. Bow of Faerdhinen (inactive)): assume 8 for expensive ones
        "limit": meta.get("limit") or 8,          # real limit, or the volume estimate above (shown as "990?")
        "limitGuess": lim_est is not None, "limitHow": lim_how, "highalch": meta.get("highalch"), "value": meta.get("value"),
        "low": low, "high": high,
        "lowAge": round((now - live["lowTime"]) / 60) if live.get("lowTime") else None,
        "highAge": round((now - live["highTime"]) / 60) if live.get("highTime") else None,
        "volHigh24": d24.get("highPriceVolume") or 0, "volLow24": d24.get("lowPriceVolume") or 0,
        "avgHigh24": d24.get("avgHighPrice"), "avgLow24": d24.get("avgLowPrice"),
        "instaNet": (high - ge_tax(high, iid) - low) if low and high else None,
        "level": round(level) if level else None,
        "typ": band(h, mids, cm, 24, 3, 0.70, iid, level, low, M, drift, falling, rb),    # day / overnight: fills within 24h on ~70% of days
        "fast": band(h, mids, cm, 24, 3, 0.90, iid, level, low, M, drift, falling, rb),   # fast: tighter prices, reached within 24h on ~90% of days
        "wide": band(h, mids, cm, 72, 6, 0.60, iid, level, low, M, drift, falling, rb),   # hold 2-3 days: fills within 72h ~60% of the time
        "ladder": ladder(h, mids, cm, level, low, iid, M, drift, falling, rb), "rangeBound": rb,
        "lowball": lowball(h, mids, cm, iid, level, low, M),
        "d1": round(d1, 2) if d1 is not None else None, "d18": (lambda v: round(v, 2) if v is not None else None)(recent_slope(mids)), "d3": round(d3, 2) if d3 is not None else None, "d7": round(d7, 2) if d7 is not None else None,
        "downs": downs, "drift": round(drift, 2), "falling": falling,
        "kL": round(M["kL"], 4) if M else None, "kH": round(M["kH"], 4) if M else None, "tr24": tr24,
        "dd12": drop_quantiles(h, 12, M["kL"] if M else 1.0), "dd24": drop_quantiles(h, 24, M["kL"] if M else 1.0),
        "replay": _safe(replay_grid, h, iid, meta.get("limit") or 8, tol=item_tol(M)),
        "dipbid": _safe(dip_grid, h, iid, meta.get("limit") or 8, tol=item_tol(M)),
        # overnight cycle: the same standing bid, but put up at 23:00 (Amsterdam), filling overnight within 9h and sold
        # during the next day within 15h (the evening peak). Out-of-sample Dec 4-19 (choose on 5 nights, judge the next 9):
        # 98 items, real 350k per night per item, 89% positive, fill 73% predicted / 67% real, sold 85%, real/pred 0.56.
        "range": _safe(range_grid, h, iid, meta.get("limit") or 8, tol=item_tol(M)),
        # lines (Dips & spikes): buy at the lowest price hit in >= 4 separate stretches of the last 3 days, sell at the
        # highest hit >= 4 times; sideways 3 days only. Out-of-sample Dec 4-19 (qualify on days 1-6, judge days 7-10):
        # 148 items, real +1.69% per try (predicted 3.16%), 78% positive, fill 79% -> 66%; 10m+ items +0.67%, 80% positive.
        "lines": _safe(lines_grid, h, iid, meta.get("limit") or 8, tol=item_tol(M), W=72, k=4),
        # intraday range on the 5-minute data (Blood rune 288 -> 298 several times a day, invisible in hourly averages)
        "cycle": _safe(cycle.cycle_now, m5, meta.get("limit") or 8, iid) if m5 else None,
        "bounce": _safe(cycle.bounce_now, m5, meta.get("limit") or 8, iid) if m5 else None,
        "nightbid": _safe(dip_grid, h, iid, meta.get("limit") or 8, tol=item_tol(M), bw=9, sw=15, start_utc=night_start_utc()),
        "dd12u": drop_quantiles(h, 12, M["kL"] if M else 1.0, mids, True), "dd24u": drop_quantiles(h, 24, M["kL"] if M else 1.0, mids, True),
        "dailyEdge": edge, "hitRate": hit,
        "buyHours": buy_h, "sellHours": sell_h,
        "tr3d": tr3d, "trWin": trwin, "stability": stability,
        "base": round(base_now), "state": state, "vs60": vs60, "lt": round(lt) if lt else None, "ltv": ltv, "risk": risk,
        "spike": ev["spike"], "dump": ev["dump"], "lowballEv": ev["lowball"], "highballEv": ev["highball"],
    }
    if B_FROM_NOW and low:
        # Fast / Day buy measured from the CURRENT insta-sell price: the drop below it that came within 24h in `reach` of
        # the hours of the last ~15 days (after a rising 18h: only starts after a rise). The level-based buy is a dip vs
        # the 24h median, which after a step up sits far under today's prices (Antidote++(4) Dec 27: Fast 8,876 = -4.5%
        # under a 9,294 low while from the current price a -0.5% dip is what came on 90% of days).
        up = res["d18"] is not None and res["d18"] > 0.5
        dd = (res["dd24u"] if up and res["dd24u"] else res["dd24"])
        for k, reach in (("fast", 0.90), ("typ", 0.70)):
            b = res.get(k)
            if not b or not dd:
                continue
            q = dd[max(0, min(18, round((1 - reach) * 20) - 1))]
            nb = round(low * (1 - q / 100))
            if nb > b["buy"]:
                b["buy"], b["now"] = min(nb, low), nb >= low
                b["net"] = b["sell"] - ge_tax(b["sell"], iid) - b["buy"]
                b["roi"] = round(b["net"] / b["buy"] * 100, 2) if b["buy"] else None
    return res


# ----------------------------------------------------------------------------- scan job
STATE = {"results": [], "scanned_at": None, "duration": None, "running": False, "error": None,
         "pool": 0, "analysed": 0, "eligible": 0, "logged": 0, "backfilled": 0}
SCAN_FILE = DATA / "scan.json"


async def run_scan():
    if STATE["running"]:
        return
    STATE["running"] = True
    t0 = time.time()
    try:
        mapping, latest, d24 = await asyncio.gather(api.mapping(), api.latest(), api.day24())
        TAX_FREE_IDS.update(m["id"] for m in mapping if m.get("name", "").lower() in TAX_FREE_NAMES)
        now = time.time()
        cands = []
        for m in mapping:
            iid = m["id"]
            l, d = latest.get(str(iid)), d24.get(str(iid))
            if not l or not d or not l.get("low") or not l.get("high"):
                continue
            vol = min(d.get("highPriceVolume") or 0, d.get("lowPriceVolume") or 0)
            if vol < CFG["pool_min_volume"]:
                continue
            last = max(l.get("lowTime") or 0, l.get("highTime") or 0)
            if now - last > 12 * 3600:
                continue
            p = (l["low"] + l["high"]) / 2
            spread = 0
            if d.get("avgHighPrice") and d.get("avgLowPrice"):
                spread = (d["avgHighPrice"] * 0.98 - d["avgLowPrice"]) / d["avgLowPrice"]
            cands.append((m, l, d, vol * p, spread, vol))
        STATE["eligible"] = len(cands)
        if CFG["pool_size"] <= 0:          # 0 = scan every eligible item
            pool = sorted(cands, key=lambda c: c[3], reverse=True)
        else:
            by_turnover = sorted(cands, key=lambda c: c[3], reverse=True)[:CFG["pool_size"]]
            chosen = {c[0]["id"] for c in by_turnover}
            by_spread = sorted((c for c in cands if c[0]["id"] not in chosen and c[5] >= 100),
                               key=lambda c: c[4], reverse=True)[:CFG["pool_spread_extra"]]
            pool = by_turnover + by_spread
        STATE["pool"] = len(pool)

        # 6h data (~90 days) first: long-term normal for the risk check + backfill of the event log.
        # Items without a long-term normal first (all of them), then the oldest backfills (max BACKFILL_PER_RUN).
        now_h = int(time.time() // 3600)
        rec_of = lambda c: LOG["items"].get(str(c[0]["id"]), {})
        missing = [c for c in pool if "ltv" not in rec_of(c)]
        stale = sorted((c for c in pool if "ltv" in rec_of(c) and now_h - rec_of(c).get("qt", -10**9) >= 20),
                       key=lambda c: rec_of(c).get("qt", -10**9))[:max(0, CFG["backfill_per_run"])]
        todo = missing + stale
        series6 = await asyncio.gather(*[api.timeseries(c[0]["id"], "6h") for c in todo], return_exceptions=True)
        for c, s6 in zip(todo, series6):
            if isinstance(s6, Exception) or not s6:
                continue
            try:
                log_merge(c[0]["id"], c[0]["name"], 6, *detect(s6, 6, CFG["event_log_pct"]))
                m60 = [v for v in (mid_of(x) for x in s6[-240:]) if v]          # last 60 days
                if len(m60) >= 40:
                    m = med(m60)
                    rec = LOG["items"].setdefault(str(c[0]["id"]), {"n": c[0]["name"]})
                    rec["lt"] = round(m)                                                    # 60-day median
                    rec["ltv"] = round(med([abs(v / m - 1) for v in m60]) * 100, 2)         # its normal deviation, %
            except Exception:
                pass

        series = await asyncio.gather(*[api.timeseries(c[0]["id"], "1h") for c in pool],
                                      return_exceptions=True)
        # 5-minute data (~30h): real intra-hour extremes and real volumes of the last 24h (see m5_model)
        series5 = await asyncio.gather(*[api.timeseries(c[0]["id"], "5m") for c in pool],
                                       return_exceptions=True)
        results = []
        for c, s, s5 in zip(pool, series, series5):
            if isinstance(s, Exception) or not s:
                continue
            try:
                r = analyse(c[0], c[1], c[2], s, rec_of(c).get("lt"), rec_of(c).get("ltv"),
                            None if isinstance(s5, Exception) else s5)
            except Exception:  # one odd item must not kill the scan
                r = None
            if r:
                results.append(r)
            try:
                log_merge(c[0]["id"], c[0]["name"], 1, *detect(s, 1, CFG["event_log_pct"]))
            except Exception:
                pass

        log_prune()
        STATE["backfilled"] = len(todo)
        STATE["logged"] = len(LOG["items"])

        STATE.update(results=results, scanned_at=time.time(), duration=round(time.time() - t0, 1),
                     analysed=len(results), error=None)
        SCAN_FILE.write_text(json.dumps({k: STATE[k] for k in ("results", "scanned_at", "duration", "pool", "analysed", "eligible")}))
        EVENTS_FILE.write_text(log_dump())
    except Exception as e:
        STATE["error"] = repr(e)
    finally:
        STATE["running"] = False


async def scan_loop():
    while True:
        await run_scan()
        await asyncio.sleep(CFG["scan_interval_min"] * 60)


@asynccontextmanager
async def lifespan(_app):
    await api.start()
    if SCAN_FILE.exists():
        try:
            STATE.update(json.loads(SCAN_FILE.read_text()))
        except Exception:
            pass
    if EVENTS_FILE.exists():
        try:
            log_load(json.loads(EVENTS_FILE.read_text()))
            STATE["logged"] = len(LOG["items"])
        except Exception:
            pass
    task = asyncio.create_task(scan_loop())
    yield
    task.cancel()
    await api.stop()


app = FastAPI(title="OSRS GE Flip Scanner", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


# ----------------------------------------------------------------------------- endpoints
@app.get("/")
async def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/status")
async def status():
    nxt = STATE["scanned_at"] + CFG["scan_interval_min"] * 60 if STATE["scanned_at"] else None
    return {"scanned_at": STATE["scanned_at"], "next_scan": nxt, "duration": STATE["duration"],
            "running": STATE["running"], "error": STATE["error"], "pool": STATE["pool"],
            "analysed": STATE["analysed"], "eligible": STATE.get("eligible", 0),
            "pool_size_cfg": CFG["pool_size"], "min_volume": CFG["pool_min_volume"],
            "api_calls": api.calls, "mock": CFG["mock"],
            "tz": CFG["tz"], "spike_pct": CFG["spike_pct"], "interval_min": CFG["scan_interval_min"],
            "logged": STATE.get("logged", 0), "backfilled": STATE.get("backfilled", 0),
            "event_log_pct": CFG["event_log_pct"]}


@app.get("/api/scan")
async def scan():
    return {"scanned_at": STATE["scanned_at"], "results": STATE["results"]}


@app.get("/api/events")
async def events_log():
    """Long-term spike/dump log (see the event log section above for the format)."""
    return LOG


@app.post("/api/rescan")
async def rescan():
    if STATE["running"]:
        return {"started": False, "reason": "scan already running"}
    asyncio.create_task(run_scan())
    return {"started": True}


@app.get("/api/active")
async def active():
    """Live data for ALL traded items (no per-item calls): latest insta prices + 5m / 1h / 24h averages."""
    mapping, latest, m5, h1, d24 = await asyncio.gather(api.mapping(), api.latest(), api.agg("5m"),
                                                         api.agg("1h"), api.day24())
    out = []
    for m in mapping:
        k = str(m["id"])
        l = latest.get(k)
        if not l or not l.get("low") or not l.get("high"):
            continue
        a5, a1, a24 = m5.get(k) or {}, h1.get(k) or {}, d24.get(k) or {}
        if not (a1 or a24):
            continue
        out.append([m["id"], m["name"], 1 if m.get("members") else 0, m.get("limit"),
                    l["low"], l.get("lowTime"), l["high"], l.get("highTime"),
                    a5.get("avgLowPrice"), a5.get("lowPriceVolume") or 0, a5.get("avgHighPrice"), a5.get("highPriceVolume") or 0,
                    a1.get("avgLowPrice"), a1.get("lowPriceVolume") or 0, a1.get("avgHighPrice"), a1.get("highPriceVolume") or 0,
                    a24.get("lowPriceVolume") or 0, a24.get("highPriceVolume") or 0])
    return {"t": time.time(), "cols": ["id", "name", "mem", "limit", "low", "lowT", "high", "highT",
                                       "l5", "lv5", "h5", "hv5", "l1", "lv1", "h1", "hv1", "lv24", "hv24"],
            "rows": out}


@app.get("/api/items")
async def items():
    return [{"id": m["id"], "name": m["name"], "limit": m.get("limit"), "members": m.get("members"), "icon": m.get("icon")}
            for m in await api.mapping()]


@app.get("/api/item/{item_id}")
async def item(item_id: int):
    mapping = await api.mapping()
    meta = next((m for m in mapping if m["id"] == item_id), None)
    if not meta:
        raise HTTPException(404, "unknown item")
    latest, d24 = await asyncio.gather(api.latest(), api.day24())
    scan_rec = next((r for r in STATE["results"] if r["id"] == item_id), None)
    return {"meta": meta, "latest": latest.get(str(item_id)), "day24": d24.get(str(item_id)),
            "scan": scan_rec}


@app.get("/api/timeseries/{item_id}")
async def timeseries(item_id: int, timestep: str = Query("1h", pattern="^(5m|1h|6h|24h)$")):
    return await api.timeseries(item_id, timestep)


@app.get("/api/history/{item_id}")
async def history(item_id: int, span: str = Query("all", pattern="^(all|last90d|sample)$")):
    try:
        return await api.history(item_id, span)
    except RuntimeError as e:
        raise HTTPException(502, str(e))


# ----------------------------------------------------------------------------- mock data (OSRS_MOCK=1)
_MOCK_ITEMS = None


def _mock_items():
    global _MOCK_ITEMS
    if _MOCK_ITEMS is None:
        rnd = random.Random(7)
        names = ["Abyssal bludgeon", "Camphor plank", "Wyrm bones", "Inquisitor's mace", "Dragon claws",
                 "Summer pie", "Wilderness crabs teleport", "Osmumten's fang", "Berserker ring",
                 "Toxic blowpipe (empty)", "Crystal armour seed", "Rune pouch note", "Old school bond",
                 "Raw moonlight antelope", "Bandos godsword", "Nightmare staff"]
        _MOCK_ITEMS = []
        for i, nm in enumerate(names * 4):
            base = rnd.choice([150, 2000, 3000, 12000, 350_000, 3_300_000, 17_000_000, 30_000_000, 125_000_000])
            _MOCK_ITEMS.append({"id": 1000 + i, "name": nm if i < len(names) else f"{nm} #{i}",
                                "members": rnd.random() > 0.2, "limit": rnd.choice([8, 70, 2000, 13000, None]),
                                "value": base // 2, "highalch": base // 3, "base": base,
                                "spiky": rnd.random() < 0.4, "trend": rnd.uniform(-0.002, 0.002),
                                "recur": i % 3 == 0, "period": rnd.choice([24, 72, 168]), "phase": rnd.randint(0, 23)})
    return _MOCK_ITEMS


def _mock_series(it, step):
    rnd = random.Random(it["id"] * 31 + len(step))
    sec = {"5m": 300, "1h": 3600, "6h": 21600, "24h": 86400}[step]
    now = int(time.time()) // sec * sec
    out, p = [], it["base"]
    for k in range(365):
        ts = now - (364 - k) * sec
        p *= 1 + it["trend"] + rnd.gauss(0, 0.004)
        lo, hi = p * 0.985, p * 1.015
        if it["spiky"] and rnd.random() < 0.012:
            hi *= 1.18
        if it["spiky"] and rnd.random() < 0.010:
            lo *= 0.84
        if it["recur"]:  # recurring dump, e.g. every Tuesday ~03:00
            hours = range(ts // 3600, ts // 3600 + max(1, sec // 3600))
            if any((hh - it["phase"]) % it["period"] == 0 for hh in hours):
                lo *= 0.80 if sec <= 3600 else 0.90
        out.append({"timestamp": ts, "avgHighPrice": round(hi), "avgLowPrice": round(lo),
                    "highPriceVolume": rnd.randint(5, 400), "lowPriceVolume": rnd.randint(5, 400)})
    return out


def mock_response(url):
    items = _mock_items()
    now = int(time.time())
    if url.endswith("/mapping"):
        return [{k: it[k] for k in ("id", "name", "members", "limit", "value", "highalch")} for it in items]
    if url.endswith("/latest"):
        return {"data": {str(it["id"]): {"low": round(it["base"] * 0.985), "lowTime": now - 120,
                                         "high": round(it["base"] * 1.015), "highTime": now - 60} for it in items}}
    if url.endswith("/5m") or url.endswith("/1h"):
        rnd = random.Random(int(time.time()) // 60)
        return {"data": {str(it["id"]): {"avgHighPrice": round(it["base"] * rnd.uniform(1.0, 1.03)),
                                         "highPriceVolume": rnd.randint(0, 900),
                                         "avgLowPrice": round(it["base"] * rnd.uniform(0.97, 1.0)),
                                         "lowPriceVolume": rnd.randint(0, 900)} for it in items}}
    if url.endswith("/24h"):
        return {"data": {str(it["id"]): {"avgHighPrice": round(it["base"] * 1.015), "highPriceVolume": 3000,
                                         "avgLowPrice": round(it["base"] * 0.985), "lowPriceVolume": 2800}
                         for it in items}}
    if "/timeseries" in url:
        step = url.split("timestep=")[1].split("&")[0]
        iid = int(url.split("id=")[1])
        it = next(i for i in items if i["id"] == iid)
        return {"data": _mock_series(it, step)}
    if "weirdgloop" in url:
        iid = int(url.split("id=")[1])
        it = next(i for i in items if i["id"] == iid)
        s = _mock_series(it, "24h")
        return {str(iid): [{"id": str(iid), "timestamp": x["timestamp"] * 1000,
                            "price": round((x["avgHighPrice"] + x["avgLowPrice"]) / 2),
                            "volume": x["highPriceVolume"] * 10} for x in s]}
    return {}
