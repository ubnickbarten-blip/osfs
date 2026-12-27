"""Check the logged Best plan picks (plan_log.jsonl from the plan-log branch) against what really happened.

Per logged pick: how many units filled within 12h (half of what traded at the bid; hours whose average insta-sell x 0.996 reached it), did the sell
fill within 24h after that (average insta-buy x 1.004), else the mid price after 24h minus tax. Compares with what
was predicted (fill, sold, expected result, the score in gp) per mode, per day and per plan round (top 8).
Only picks whose 36h are over are judged. Prints a summary and writes plan_check.csv."""
import csv, json, math, statistics, sys, time, urllib.request
from collections import defaultdict

import os as _os
_REPO = _os.environ.get("GITHUB_REPOSITORY", "")            # owner/name inside GitHub Actions
SITE = _os.environ.get("OSFS_SITE") or (f"https://{_REPO.split('/')[0].lower()}.github.io/{_REPO.split('/')[1]}" if "/" in _REPO else "http://localhost:8000")
UA = {"User-Agent": _os.environ.get("OSRS_USER_AGENT") or f"osfs ({'github.com/' + _REPO if _REPO else 'self-hosted'})"}
W = "https://prices.runescape.wiki/api/v1/osrs/"
BUY_H, SELL_H, SLOTS = 12, 24, 8


def get(url):
    for a in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return json.load(r)
        except Exception:
            time.sleep(2 + a * 3)
    return None


def tax(p, iid):
    return 0 if iid == 13190 or p < 50 else min(5_000_000, math.floor(p * 0.02))


SHARE = 0.5                              # your share of the units traded at your price


def judge(h, t0, p):
    """fill / sold = the share of the UNITS that went through (your share of what traded at the price), so 70 offered
    where 20 traded is not a full fill. An hour whose average only came within 0.4% of the price counts half."""
    idx = [i for i, x in enumerate(h) if x["timestamp"] >= t0 - 3599]
    if not idx:
        return None
    i0 = idx[0]
    if i0 + BUY_H + SELL_H >= len(h):
        return None                      # not over yet
    f, vb = None, 0.0
    for u in range(i0 + 1, i0 + 1 + BUY_H):
        x = h[u].get("avgLowPrice")
        if x and x * 0.996 <= p["buy"]:
            f = f if f is not None else u
            vb += (h[u].get("lowPriceVolume") or 0) * (1 if x <= p["buy"] else 0.5)
    got = min(p["q"], SHARE * vb)
    if f is None or got <= 0:
        return dict(fill=0, sold="", pnl=0.0, gp=0)
    vs, first = 0.0, None
    for v in range(f + 1, f + 1 + SELL_H):
        x = h[v].get("avgHighPrice")
        if x and x * 1.004 >= p["sell"]:
            first = first if first is not None else v
            vs += (h[v].get("highPriceVolume") or 0) * (1 if x >= p["sell"] else 0.5)
    sold = min(got, SHARE * vs)
    e = h[f + SELL_H]
    mids = [y for y in (e.get("avgLowPrice"), e.get("avgHighPrice")) if y]
    end = statistics.fmean(mids) if mids else p["buy"]
    gp = sold * (p["sell"] - tax(p["sell"], p["id"]) - p["buy"]) + (got - sold) * (end - tax(end, p["id"]) - p["buy"])
    return dict(fill=round(got / p["q"], 3), sold=round(sold / got, 3), pnl=gp / (p["buy"] * p["q"]) * 100, gp=round(gp),
                hours=first - i0 if first is not None else None)


def status(h, t0, p):
    """partial judging for picks still playing out: where is each one now?"""
    idx = [i for i, x in enumerate(h) if x["timestamp"] >= t0 - 3599]
    if not idx:
        return None
    i0, n = idx[0], len(h)
    f = None
    for u in range(i0 + 1, min(n, i0 + 1 + BUY_H)):
        x = h[u].get("avgLowPrice")
        if x and x * 0.996 <= p["buy"]:
            f = u
            break
    if f is None:
        return ("no fill", None, None) if i0 + BUY_H < n else ("buy open", None, None)
    for v in range(f + 1, min(n, f + 1 + SELL_H)):
        x = h[v].get("avgHighPrice")
        if x and x * 1.004 >= p["sell"]:
            return ("sold", (p["sell"] - tax(p["sell"], p["id"]) - p["buy"]) / p["buy"] * 100, v - f)
    last = h[min(n - 1, f + SELL_H)]
    mids = [y for y in (last.get("avgLowPrice"), last.get("avgHighPrice")) if y]
    now = (statistics.fmean(mids) - tax(statistics.fmean(mids), p["id"]) - p["buy"]) / p["buy"] * 100 if mids else None
    return ("stuck" if f + SELL_H < n else "sell open", now, n - 1 - f)


def partial(lines, series):
    from collections import Counter
    print("\nPARTIAL (picks still playing out; top 8 per hour)")
    for mode in ("max", "balanced", "safe", "flips_fast", "flips_day", "standing"):
        st = []
        for L in lines:
            for p in L.get(mode, [])[:SLOTS]:
                s = status(series.get(p["id"], []), L["t"], p)
                if s:
                    st.append((p, s))
        if not st:
            continue
        c = Counter(s[0] for _, s in st)
        print(f"  {mode}: " + ", ".join(f"{k} {v}" for k, v in c.most_common()))
        filled = [x for x in st if x[1][0] in ("sold", "sell open", "stuck")]
        decided = [x for x in st if x[1][0] != "buy open"]
        if decided:
            print(f"    fill within 12h so far: {sum(1 for x in decided if x[1][0] != 'no fill')}/{len(decided)} (predicted {statistics.fmean(x[0]['fill'] for x in decided):.0%})")
        if filled:
            print(f"    of the filled ones sold so far: {sum(1 for x in filled if x[1][0] == 'sold')}/{len(filled)} (predicted within 24h {statistics.fmean(x[0]['sold'] for x in filled):.0%})")
        per = {}
        for p, s in st:
            per.setdefault(p["name"], Counter())[s[0]] += 1
        for name, cc in sorted(per.items(), key=lambda kv: -sum(kv[1].values()))[:12]:
            open_ = [s for q, s in st if q["name"] == name and s[0] == "sell open" and s[1] is not None]
            extra = f" · open ones now {statistics.fmean(s[1] for s in open_):+.1f}% at mid" if open_ else ""
            print(f"    {name[:26]:26} " + ", ".join(f"{k} {v}" for k, v in cc.most_common()) + extra)


def main(path):
    lines = [json.loads(l) for l in open(path) if l.strip()]
    ids = {p["id"] for L in lines for m in ("max", "balanced", "safe", "flips_fast", "flips_day", "standing") for p in L.get(m, [])}
    series = {}
    for i in ids:
        d = get(f"{W}timeseries?id={i}&timestep=1h")
        series[i] = (d or {}).get("data", [])
    rows = []
    for L in lines:
        for mode in ("max", "balanced", "safe", "flips_fast", "flips_day", "standing"):
            for rank, p in enumerate(L.get(mode, []), 1):
                j = judge(series.get(p["id"], []), L["t"], p)
                if j is None:
                    continue
                rows.append(dict(t=int(L["t"]), mode=mode, rank=rank, market_d1=L.get("market_d1"), **{k: p.get(k) for k in
                            ("id", "name", "buy", "sell", "q", "g", "m", "fill", "sold", "pstuck", "exp", "safe", "score", "d1", "vs60", "falling")},
                            **{"r_" + k: v for k, v in j.items()}))
    partial(lines, series)
    if not rows:
        print("\nnothing fully judged yet (picks need 36h to play out)")
        return
    with open("plan_check.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=sorted({k for r in rows for k in r}))
        w.writeheader()
        w.writerows(rows)
    print(f"logged hours {len(lines)}, judged picks {len(rows)}, from {time.strftime('%Y-%m-%d %H:%M', time.gmtime(min(r['t'] for r in rows)))} UTC")
    for mode in ("max", "balanced", "safe", "flips_fast", "flips_day", "standing"):
        R = [r for r in rows if r["mode"] == mode]
        if not R:
            continue
        top = [r for r in R if r["rank"] <= SLOTS]
        F = [r for r in top if r["r_fill"]]
        print(f"\n{mode.upper()} (top {SLOTS} per hour, {len(top)} picks)")
        print(f"  fill within 12h: predicted {statistics.fmean(r['fill'] for r in top):.0%}  real {statistics.fmean(r['r_fill'] for r in top):.0%}")
        if F:
            print(f"  sold within 24h of those: predicted {statistics.fmean(r['sold'] for r in F):.0%}  real {statistics.fmean(r['r_sold'] for r in F):.0%}")
        print(f"  result per try: predicted {statistics.fmean(r['exp'] for r in top):+.2f}%  real {statistics.fmean(r['r_pnl'] for r in top):+.2f}%")
        rounds = defaultdict(lambda: [0, 0])
        for r in top:
            rounds[r["t"]][0] += r["r_gp"]
            rounds[r["t"]][1] += r["score"]
        real = [v[0] for v in rounds.values()]
        pred = [v[1] for v in rounds.values()]
        print(f"  per round of {SLOTS}: predicted {statistics.fmean(pred)/1e6:.2f}m  real {statistics.fmean(real)/1e6:.2f}m  "
              f"(median {statistics.median(real)/1e6:.2f}m, in profit {sum(1 for x in real if x > 0)/len(real):.0%} of {len(real)} rounds)")
        days = defaultdict(list)
        for t, v in rounds.items():
            days[time.strftime("%m-%d", time.gmtime(t + 3600))].append(v[0])
        print("  per day (avg per round): " + "  ".join(f"{d} {statistics.fmean(v)/1e6:+.2f}m" for d, v in sorted(days.items())))
        worst = sorted(top, key=lambda r: r["r_gp"])[:5]
        print("  worst picks: " + "; ".join(f"{r['name']} {r['r_gp']/1e6:+.2f}m" for r in worst))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "plan_log.jsonl")
