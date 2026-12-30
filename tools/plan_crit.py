"""Critical check of the logged picks (plan_log.jsonl, plan-log branch): did the buys fill, WHY did they fill (a real
dip that came back vs a price that kept falling), and what came of it. 1-hour Wiki data, strict levels (no tolerance).
Per pick (top 8 of each list, every logged hour):
  fill    = an hour within 12h whose average insta-sell price was at/below the buy
  sold    = after the fill, an hour within 24h whose average insta-buy price reached the sell
  pnl     = sell - tax - buy if sold, else (mid 24h after the fill) - tax - buy; in % of the buy
  fall    = mid 24h after the pick vs mid at the pick (did the item keep falling?)
Also a baseline per pick: buy at the low at that moment (fills right away), sell at the high within 24h, else mid."""
import json, math, sys, time, urllib.request, collections, statistics
sys.path.insert(0, "."); from eval_plan import get as _get, W
get = lambda p: _get(W + p)
L = [json.loads(l) for l in urllib.request.urlopen("https://raw.githubusercontent.com/ubnickbarten-blip/osfs/plan-log/plan_log.jsonl", timeout=60).read().decode().splitlines() if l.strip()]
tax = lambda p, iid: 0 if iid == 13190 or p < 50 else min(5_000_000, math.floor(p * 0.02))
MODES = ("balanced", "max", "safe", "flips_fast", "flips_day", "standing")
ids = {p["id"] for e in L for m in MODES for p in (e.get(m) or [])[:8]}
H = {}
for i in ids:
    d = get(f"timeseries?id={i}&timestep=1h")
    if d and d.get("data"): H[i] = {x["timestamp"]: x for x in d["data"]}
    time.sleep(0.03)
def mid(x):
    a, b = x.get("avgLowPrice"), x.get("avgHighPrice")
    return (a + b) / 2 if a and b else a or b
def series(i, t0, n):
    h = H.get(i) or {}; s = (int(t0) // 3600 + 1) * 3600
    return [h.get(s + 3600 * k, {}) for k in range(n)]
R = collections.defaultdict(list)
since = float(sys.argv[1]) if len(sys.argv) > 1 else 0
TOL = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0   # 0.004 = an hour within 0.4% of the price counts (hourly averages hide the extremes)
for e in L:
    if e["t"] < since: continue
    for m in MODES:
        for p in (e.get(m) or [])[:8]:
            if (p.get("low") or 0) < 1000: continue   # tick-size items (Ancient essence 12 -> 13) can't be judged on hourly averages
            S = series(p["id"], e["t"], 12 + 24 + 25)
            if len([x for x in S if x]) < 30: continue
            m0 = next((mid(x) for x in S[:3] if mid(x)), None)
            m24 = next((mid(x) for x in S[24:28] if mid(x)), None)
            if not m0 or not m24: continue
            f = next((k for k in range(12) if S[k].get("avgLowPrice") and S[k]["avgLowPrice"] * (1 - TOL) <= p["buy"]), None)
            r = {"d1": p.get("d1"), "d18": p.get("d18"), "falling": p.get("falling"), "vs60": p.get("vs60"), "m": p.get("m"), "g": p.get("g"), "fill": f is not None, "fall": (m24 - m0) / m0 * 100, "pred_fill": p.get("fill"), "pred_sold": p.get("sold"), "pred_exp": p.get("exp"), "name": p["name"], "buy_vs_low": (p["buy"] - p["low"]) / p["low"] * 100 if p.get("low") else None}
            # baseline: buy at the low now, sell at the high within 24h
            g = next((k for k in range(24) if S[k].get("avgHighPrice") and S[k]["avgHighPrice"] * (1 + TOL) >= p["high"]), None)
            bx = p["high"] if g is not None else (m24 or p["low"])
            r["base_pnl"] = (bx - tax(bx, p["id"]) - p["low"]) / p["low"] * 100
            if f is not None:
                s = next((k for k in range(f + 1, f + 25) if S[k].get("avgHighPrice") and S[k]["avgHighPrice"] * (1 + TOL) >= p["sell"]), None)
                end = next((mid(x) for x in S[f + 24:f + 28] if mid(x)), m24)
                px = p["sell"] if s is not None else end
                s72 = next((k for k in range(f + 1, min(len(S), f + 61)) if S[k].get("avgHighPrice") and S[k]["avgHighPrice"] * (1 + TOL) >= p["sell"]), None)
                r["sold60"] = s72 is not None
                r.update(sold=s is not None, pnl=(px - tax(px, p["id"]) - p["buy"]) / p["buy"] * 100, after=(end - p["buy"]) / p["buy"] * 100)
            else:
                r.update(sold=None, pnl=0.0, after=None)
            R[m].append(r)
def pct(a): return f"{statistics.mean(a):+.2f}%" if a else "–"
print(f"PC tolerance {TOL:.1%} | logs {len(L)} since {time.strftime('%F %H:%M', time.gmtime(since or L[0]['t']))} UTC, items {len(H)}")
for m in MODES:
    X = R[m]
    if not X: continue
    F = [r for r in X if r["fill"]]; NF = [r for r in X if not r["fill"]]
    sold = [r for r in F if r["sold"]]; stuck = [r for r in F if not r["sold"]]
    print(f"PC == {m}: picks {len(X)} | filled {len(F)/len(X):.0%} (predicted {statistics.mean([r['pred_fill'] or 0 for r in X]):.0%}) | sold after fill {len(sold)/max(1,len(F)):.0%} (predicted {statistics.mean([r['pred_sold'] or 0 for r in X]):.0%})")
    print(f"PC    result per try {pct([r['pnl'] for r in X])} | per fill {pct([r['pnl'] for r in F])} | predicted per try {pct([r['pred_exp'] or 0 for r in X])} | baseline (buy at low now, sell at high) {pct([r['base_pnl'] for r in X])}")
    print(f"PC    price 24h after the pick: filled picks {pct([r['fall'] for r in F])} vs not filled {pct([r['fall'] for r in NF])} | stuck fills: price 24h after fill {pct([r['after'] for r in stuck])}, sold fills: {pct([r['after'] for r in sold])}")
    print(f"PC    buy vs the low at the pick: filled {pct([r['buy_vs_low'] for r in F if r['buy_vs_low'] is not None])} not filled {pct([r['buy_vs_low'] for r in NF if r['buy_vs_low'] is not None])}")
    print(f"PC    sold within 60h after fill {sum(1 for r in F if r.get('sold60'))/max(1,len(F)):.0%}")
    for lab, fn in (("d1 < -1%", lambda r: (r["d1"] or 0) < -1), ("d1 -1..+1%", lambda r: -1 <= (r["d1"] or 0) <= 1), ("d1 > +1%", lambda r: (r["d1"] or 0) > 1),
                    ("d18 < 0", lambda r: (r["d18"] or 0) < 0), ("d18 >= 0", lambda r: (r["d18"] or 0) >= 0), ("falling flag", lambda r: r["falling"]),
                    ("sell +m <= 1.5%", lambda r: (r["m"] or 9) <= 1.5), ("sell +m > 1.5%", lambda r: (r["m"] or 0) > 1.5)):
        G = [r for r in X if fn(r)]
        if len(G) >= 20:
            GF = [r for r in G if r["fill"]]
            print(f"PC      {lab:16} n {len(G):5} per try {pct([r['pnl'] for r in G])} fill {len(GF)/len(G):.0%} sold {sum(1 for r in GF if r['sold'])/max(1,len(GF)):.0%}")
    worst = collections.Counter(r["name"] for r in stuck).most_common(6)
    print(f"PC    stuck most: {worst}")
