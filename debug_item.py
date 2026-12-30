"""Debug one or more items with live data: prints the site's full analysis plus the raw series (compact),
so it can be checked without a browser. Run by .github/workflows/debug-item.yml (Actions tab -> Run workflow)."""
import json, sys, urllib.request
import app
if len(sys.argv) == 2 and " " in sys.argv[1] and "," not in sys.argv[1] and sys.argv[1].split()[0].isalpha() and sys.argv[1].split()[0].lower() in ("spread", "trend", "plan", "spikes", "active", "nolimit", "limits", "guessflips", "cycletest", "plancrit"):
    sys.argv = [sys.argv[0]] + sys.argv[1].split()

import os as _os
_REPO = _os.environ.get("GITHUB_REPOSITORY", "")            # owner/name inside GitHub Actions
SITE = _os.environ.get("OSFS_SITE") or (f"https://{_REPO.split('/')[0].lower()}.github.io/{_REPO.split('/')[1]}" if "/" in _REPO else "http://localhost:8000")
UA = {"User-Agent": _os.environ.get("OSRS_USER_AGENT") or f"osfs ({'github.com/' + _REPO if _REPO else 'self-hosted'})"}
W = "https://prices.runescape.wiki/api/v1/osrs/"


def get(path):
    with urllib.request.urlopen(urllib.request.Request(W + path, headers=UA), timeout=30) as r:
        return json.load(r)


def compact(s):
    return ";".join(f'{x["timestamp"]},{x.get("avgHighPrice") or 0},{x.get("avgLowPrice") or 0},'
                    f'{x.get("highPriceVolume") or 0},{x.get("lowPriceVolume") or 0}' for x in s)


if sys.argv[1:] and sys.argv[1].strip().lower() == "trend":
    # top 10 per view from the live scan, each with its last ~30h of 5-minute prices: is the recommended bid still
    # reachable, and which way did the price go?
    import statistics as _st
    with urllib.request.urlopen(urllib.request.Request(SITE + "/data/scan.json", headers=UA), timeout=60) as f:
        R = json.load(f)["results"]
    def cell(r):
        rp = r.get("replay") or {}
        return rp.get("max") or rp.get("bal")
    views = {}
    best = [(c["mean"] / 100 * (r.get("low") or 0) * c.get("q", 1), r, c) for r in R for c in [cell(r)] if c and c.get("mean", 0) > 0 and c.get("pstuck", 1) <= 0.4 and c.get("fill", 0) >= 0.6]
    views["best"] = [(r, round(r["low"] * (1 - c["g"] / 100)), f'g{c["g"]} m{c["m"]} q{c.get("q")}') for _, r, c in sorted(best, key=lambda x: -x[0])[:10]]
    fl = [((r.get("fast") or {}).get("net", 0) * min(r.get("limit") or 8, 50), r) for r in R if (r.get("fast") or {}).get("buy")]
    views["flips_fast"] = [(r, r["fast"]["buy"], f'sell {r["fast"].get("sell")}') for _, r in sorted(fl, key=lambda x: -x[0])[:10]]
    dp = [((r.get("dipbid") or {}).get("day", 0), r) for r in R if (r.get("dipbid") or {}).get("edge")]
    views["standing"] = [(r, r["dipbid"]["bid"], f'g{r["dipbid"]["g"]} fill{r["dipbid"]["fill"]}') for _, r in sorted(dp, key=lambda x: -x[0])[:10]]
    lb = []
    for r in R:
        L = r.get("lowball") or {}
        if isinstance(L, dict) and L.get("bid"):
            lb.append((L.get("ev") or 0, r, L["bid"]))
    views["lowball"] = [(r, b, "") for _, r, b in sorted(lb, key=lambda x: -x[0])[:10]]
    for v, rows in views.items():
        print(f"=== {v}")
        for r, bid, info in rows:
            try:
                ts = get(f"timeseries?id={r['id']}&timestep=5m")["data"]
            except Exception as e:
                print("  ", r["name"], "no 5m", e); continue
            lo = [x.get("avgLowPrice") for x in ts]; hi = [x.get("avgHighPrice") for x in ts]
            l0 = _st.median([x for x in lo[:36] if x] or [0]); l1 = _st.median([x for x in lo[-12:] if x] or [0])
            h0 = _st.median([x for x in hi[:36] if x] or [0]); h1 = _st.median([x for x in hi[-12:] if x] or [0])
            l6 = [x for x in lo[-72:] if x]; l30 = [x for x in lo if x]
            hit6 = sum(1 for x in l6 if x <= bid * 1.006); hit30 = sum(1 for x in l30 if x <= bid * 1.006)
            # hourly lows of the 30h, for the shape
            hrs = [_st.median([x for x in lo[k:k + 12] if x] or [0]) for k in range(0, len(lo), 12)]
            print(f"  {r['name'][:26]:26} bid {bid:>12,} ({(bid / l1 - 1) * 100 if l1 else 0:+.1f}% vs low now {l1:,.0f}) | low 30h {l0:,.0f}->{l1:,.0f} ({(l1 / l0 - 1) * 100 if l0 else 0:+.1f}%) high {h0:,.0f}->{h1:,.0f} | 5m lows <= bid: 6h {hit6}/{len(l6)}, 30h {hit30}/{len(l30)} | tr24 {r.get('tr24')} tr3d {r.get('tr3d')} d1 {r.get('d1')} falling {r.get('falling')} lvl {r.get('level')} | {info}")
            print("     hourly lows:", ",".join(str(round(x)) for x in hrs))
    sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "plancrit":
    sys.argv = [sys.argv[0]] + sys.argv[2:]; import runpy; runpy.run_path("tools/plan_crit.py"); sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "cycletest":
    # out-of-sample check of cycle.py on liquid items: choose levels on the first ~15h of 5m data, trade the next ~15h
    import cycle, time as _t
    mp = {m["id"]: m for m in get("mapping")}; D = get("24h")["data"]
    lim_extra = json.load(open("static/limits_extra.json"))
    items = []
    for k, d in D.items():
        iid = int(k); m = mp.get(iid)
        if not m: continue
        v = min(d.get("highPriceVolume") or 0, d.get("lowPriceVolume") or 0); p = d.get("avgLowPrice") or 0
        if v >= 200 and p >= 20: items.append((v * p, iid, m["name"], m.get("limit") or (lim_extra.get(k) or [8])[0]))
    items.sort(reverse=True); items = items[:int(sys.argv[2]) if len(sys.argv) > 2 else 300]
    P, R, rows = 0, 0, []
    for _, iid, name, lim in items:
        try:
            s5 = get(f"timeseries?id={iid}&timestep=5m")["data"]
            t = cycle.cycle_test(s5, lim, iid)
        except Exception as e:
            continue
        if not t: continue
        rows.append((t[0], t[1], name, t[2], t[3]))
        _t.sleep(0.05)
    rows.sort(key=lambda x: -x[0])
    pos = [x for x in rows if x[0] > 0]
    print(f"CYCLE items {len(rows)} with a band {len(pos)} | predicted/day {sum(x[0] for x in pos)/1e6:,.1f}m real/day {sum(x[1] for x in pos)/1e6:,.1f}m | real>0 {sum(1 for x in pos if x[1] > 0)}/{len(pos)}")
    for q in (0, 50_000, 200_000, 1_000_000):
        g = [x for x in pos if x[0] >= q]
        if g: print(f"CYCLE predicted>={q:,}: n {len(g)} pred {sum(x[0] for x in g)/len(g):,.0f}/day real {sum(x[1] for x in g)/len(g):,.0f}/day real>0 {sum(1 for x in g if x[1] > 0)}/{len(g)}")
    for x in rows[:40]: print(f"C {x[2][:28]:28} pred {x[0]:>12,.0f} real {x[1]:>12,.0f} | {x[3]:,} -> {x[4]:,}")
    sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "guessflips":
    # items whose buy limit was matched/estimated: what the deployed scan expects from them per day
    req = urllib.request.Request("https://ubnickbarten-blip.github.io/osfs/data/scan.json", headers={"User-Agent": "osfs-debug"})
    S = json.load(urllib.request.urlopen(req, timeout=90)); R = S.get("results") or []
    tax = lambda p: 0 if p < 50 else min(int(p * 0.02), 5_000_000)
    out = []
    for r in R:
        if not r.get("limitGuess"): continue
        vth = min(r.get("volHigh24") or 0, r.get("volLow24") or 0); lim = r.get("limit") or 8; best = []
        nb, dp, ln, rp = r.get("nightbid") or {}, r.get("dipbid") or {}, r.get("lines") or {}, r.get("replay") or {}
        if nb.get("edge") and nb.get("day"): best.append(("overnight bid", nb["day"] * 0.56, f"bid {nb.get('bid'):,} -> {nb.get('list'):,} fill {nb.get('fill', 0):.0%} sold {nb.get('sold', 0):.0%}"))
        if dp.get("edge") and dp.get("day"): best.append(("standing bid", dp["day"] * 0.6, f"bid {dp.get('bid'):,} -> {dp.get('list'):,} fill {dp.get('fill', 0):.0%} sold {dp.get('sold', 0):.0%}"))
        if ln.get("now") and ln.get("bid") and (ln.get("mean") or 0) > 0 and (ln.get("fill") or 0) >= 0.4:
            q = max(1, min(lim, 0.5 * vth / 4)); best.append(("line", ln["mean"] / 100 * ln["bid"] * q * 0.53 / 2, f"bid {ln['bid']:,} -> {ln.get('list'):,} mean {ln['mean']:.2f}% fill {ln['fill']:.0%}"))
        b = rp.get("bal")
        if b and b.get("mean", 0) > 0: best.append(("flip (replay)", None, f"mean {b.get('mean'):.2f}%/try stuck {b.get('pstuck', 0):.0%} q {b.get('q')}"))
        lo, hi = r.get("low"), r.get("high"); mg = (hi - tax(hi) - lo) if lo and hi else None
        top = max([x for x in best if x[1]], key=lambda x: x[1], default=None)
        out.append((top[1] if top else -1, r["name"], lim, r.get("limitHow"), vth, lo, mg, best))
    out.sort(key=lambda x: -x[0])
    print("GUESS items", len(out), "with a tested setup", sum(1 for x in out if x[0] > 0))
    for x in out[:40]:
        print(f"G {x[1]} | limit {x[2]} ({(x[3] or '')[:40]}) | vol {x[4]} | low {x[5]} margin {x[6]} | best/day {x[0]:,.0f}")
        for k, v, t in x[7]: print(f"G     {k}: {'' if v is None else f'{v:,.0f}/day '}{t}")
    sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "limits":
    import runpy; runpy.run_path("limits_match.py"); sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "nolimit":
    # tradeable items the Wiki mapping has no buy limit for, with 24h volume and price
    D = get("24h")["data"]
    rows = []
    for m in get("mapping"):
        if m.get("limit"): continue
        d = D.get(str(m["id"])) or {}
        v = (d.get("highPriceVolume") or 0) + (d.get("lowPriceVolume") or 0)
        rows.append((v, m["id"], m["name"], d.get("avgHighPrice") or d.get("avgLowPrice") or 0, m.get("members")))
    rows.sort(key=lambda x: -x[0])
    print(f"NOLIMIT total {len(rows)}, traded in 24h {sum(1 for r in rows if r[0])}")
    for v, iid, n, p, mem in rows:
        if v: print(f"NL {iid}|{n}|{v}|{p}|{'m' if mem else 'f2p'}")
    sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "active":
    # the site's Active flips tab with its default filters, plus why the big osrs.cloud items drop out
    import time as _t
    mp = {m["id"]: m for m in get("mapping")}
    L, H1, D = get("latest")["data"], get("1h")["data"], get("24h")["data"]
    now = _t.time(); rb = lambda p: p + 5505 if p % 100000 == 0 else p + 505 if p % 1000 == 0 else p
    rs = lambda p: p - 5505 if p % 100000 == 0 else p - 505 if p % 1000 == 0 else p
    rows, why = [], {}
    for k, l in L.items():
        iid = int(k); m = mp.get(iid); a1 = H1.get(k) or {}; d = D.get(k) or {}
        if not m or not l.get("low") or not l.get("high") or iid == 13190 or (not a1 and not d): continue
        def no(r): why[m["name"]] = r
        if l["low"] < 1000: continue
        la, ha = (now - (l.get("lowTime") or 0)) / 60, (now - (l.get("highTime") or 0)) / 60
        age = 60 if l["low"] >= 1e8 else 30 if l["low"] >= 1e7 else 10
        v1 = min(a1.get("lowPriceVolume") or 0, a1.get("highPriceVolume") or 0)
        hiReal = min(l["high"], a1["avgHighPrice"]) if a1.get("avgHighPrice") and (a1.get("highPriceVolume") or 0) >= 1 else l["high"]
        buy, sell = rb(l["low"] + 1), rs(hiReal - 1); net = sell - app.ge_tax(sell, iid) - buy; roi = net / buy * 100
        rawnet = l["high"] - app.ge_tax(l["high"], iid) - l["low"]
        tag = f"raw margin {rawnet:,} | capped sell {sell:,} (1h avg high {a1.get('avgHighPrice')}) margin {net:,} roi {roi:.2f}% | ages {la:.0f}/{ha:.0f}m (max {age}) | v1 {v1}"
        if la > age or ha > age: no("too old: " + tag); continue
        if v1 < 1 or v1 * l["low"] < 1e6: no("volume: " + tag); continue
        if net < 1: no("margin<=0 after cap: " + tag); continue
        if roi < 0.5 or roi > 15: no("roi filter: " + tag); continue
        qty = max(1, round(min(m.get("limit") or 8, 0.5 * 4 * v1))) if min(m.get("limit") or 8, 2 * v1) >= 0.5 else 0
        rows.append((qty * net, m["name"], buy, sell, net, roi, qty, v1, rawnet, l["high"], a1.get("avgHighPrice")))
    rows.sort(key=lambda x: -x[0])
    print("=== ACTIVE top 20 (default filters, sorted by potential/4h)")
    for r in rows[:20]:
        print(f"  {r[1][:28]:28} buy {r[2]:>13,} sell {r[3]:>13,} margin {r[4]:>10,} roi {r[5]:5.2f}% qty {r[6]:>5} pot {r[0]/1e3:>9,.0f}k v1 {r[7]:>6} | raw margin {r[8]:,} live high {r[9]:,} 1h avg high {r[10]}")
    print("=== by margin")
    for r in sorted(rows, key=lambda x: -x[4])[:10]:
        print(f"  {r[1][:28]:28} margin {r[4]:>10,} roi {r[5]:5.2f}% qty {r[6]} pot {r[0]/1e3:,.0f}k")
    for n in ("Horn of Bran", "Obligator (uncharged)", "Scythe of Vitur (uncharged)", "Tormented synapse", "Twisted bow", "Arcane sigil", "Necklace of rupture", "Elysian spirit shield", "Ultor ring", "Dragon hunter lance", "Voidwaker", "Soulreaper axe"):
        print(f"  WHY {n}: {why.get(n, 'shown')}")
    sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "spread":
    # osrs.cloud-style live margin list (buy = latest insta-sell, sell = latest insta-buy, ranked by margin x 24h vol)
    # and a 5-minute replay of exactly that flip over the last ~30h: list the buy at the 5m low (+1), fill if a later
    # 5m low (within 2h) trades at/below it, then list the sell at that moment's 5m high (-1), fill if a later 5m high
    # (within 12h) reaches it, else dump at the low 12h later. Same with the site's Active sell (capped at the 1h avg high).
    mp = {m["id"]: m for m in get("mapping")}
    L, H1, D = get("latest")["data"], get("1h")["data"], get("24h")["data"]
    rows = []
    for k, l in L.items():
        iid = int(k); m = mp.get(iid); d = D.get(k) or {}
        if not m or not l.get("low") or not l.get("high") or iid == 13190: continue
        net = l["high"] - app.ge_tax(l["high"], iid) - l["low"]
        vol = (d.get("highPriceVolume") or 0) + (d.get("lowPriceVolume") or 0)
        if net <= 0 or l["low"] < 1e6: continue
        rows.append((net * vol, iid, m["name"], l, net, vol, m.get("limit")))
    rows.sort(key=lambda x: -x[0])
    for score, iid, name, l, net, vol, lim in rows[:int(sys.argv[2]) if len(sys.argv) > 2 else 20]:
        s5 = get(f"timeseries?id={iid}&timestep=5m")["data"]
        lo = [x.get("avgLowPrice") for x in s5]; hi = [x.get("avgHighPrice") for x in s5]
        h1 = (H1.get(str(iid)) or {}).get("avgHighPrice")
        def run(capped):
            res = []
            for t in range(len(s5) - 24 - 144):
                if not lo[t] or not hi[t]: continue
                buy = lo[t] + 1
                f = next((u for u in range(t + 1, t + 25) if lo[u] and lo[u] <= buy), None)
                if f is None: res.append(None); continue
                sell = hi[t] - 1
                if capped:
                    w = [v for v in hi[max(0, t - 11):t + 1] if v]; sell = min(sell, sum(w) / len(w)) if w else sell
                g = next((u for u in range(f + 1, f + 145) if hi[u] and hi[u] >= sell), None)
                if g is None:
                    end = next((lo[u] for u in range(min(f + 144, len(s5) - 1), f, -1) if lo[u]), buy); px = end
                else: px = sell
                res.append((px - app.ge_tax(px, iid) - buy, g is not None, (sell - app.ge_tax(sell, iid) - buy)))
            n = len(res); fl = [r for r in res if r]
            if not n: return "n0"
            sold = sum(1 for r in fl if r[1])
            return (f"tries {n} buy-fill {len(fl) / n * 100:.0f}% sold {sold / max(1, len(fl)) * 100:.0f}% "
                    f"shown {sum(r[2] for r in fl) / max(1, len(fl)) / 1e3:,.0f}k real/fill {sum(r[0] for r in fl) / max(1, len(fl)) / 1e3:,.0f}k "
                    f"real/try {sum(r[0] for r in fl) / n / 1e3:,.0f}k")
        age = lambda ts: round((__import__("time").time() - ts) / 60) if ts else None
        print(f"=== {name[:26]:26} buy {l['low']:>13,} ({age(l.get('lowTime'))}m) sell {l['high']:>13,} ({age(l.get('highTime'))}m) margin {net:>11,} vol {vol:>5} lim {lim} | h1avg {h1}")
        print("   raw   :", run(False))
        print("   capped:", run(True))
    sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "plan":
    # items whose replay clears the bar in the published scan (what Best plan can pick from)
    with urllib.request.urlopen(urllib.request.Request(SITE + "/data/scan.json", headers=UA), timeout=60) as f:
        R = json.load(f)["results"]
    rp = [r for r in R if r.get("replay")]
    ok = [r for r in rp if r["replay"].get("edge") and r["replay"]["fill"] >= 0.6]
    print(f"=== {len(R)} items, {len(rp)} with a replay, {sum(1 for r in rp if r['replay'].get('edge'))} with an edge, {len(ok)} also fill >= 60%")
    # the site's Best plan (replayCand + filters), top 20
    P = []
    for r in ok:
        x = r["replay"]
        if (r.get("d1") or 0) > 2 or ("rally" in (r.get("risk") or []) and "falling" in (r.get("risk") or [])) or (r.get("vs60") or 0) > 25:
            continue
        buy = r["low"] * (1 - x["g"] / 100)
        v = min(x["qB"], x["qS"]) if x.get("qB") is not None else min(r.get("volHigh24") or 0, r.get("volLow24") or 0) / 2
        q = int(min(r.get("limit") or 1e9, x.get("q") or max(1, 0.5 * v)))
        if q < 1:
            continue
        P.append((x["lcb"] / 100 * buy * q, r, buy, q, v))
    P.sort(key=lambda p: -p[0])
    # Balanced (site default): replay.bal, ranked by expected gp
    Bq = []
    for r in rp:
        x = r["replay"].get("bal")
        if not x or (r.get("d1") or 0) > 2 or (r.get("vs60") or 0) > 25 or ("rally" in (r.get("risk") or []) and "falling" in (r.get("risk") or [])):
            continue
        buy = r["low"] * (1 - x["g"] / 100)
        v = min(x["qB"], x["qS"]) if x.get("qB") is not None else min(r.get("volHigh24") or 0, r.get("volLow24") or 0) / 2
        q = int(min(r.get("limit") or 1e9, x.get("q") or max(1, 0.5 * v)))
        if q >= 1:
            Bq.append((x["mean"] / 100 * buy * q, r, buy, q, v, x))
    Bq.sort(key=lambda p: -p[0])
    print("=== BALANCED top 12")
    used = 0
    for e, r, buy, q, v, x in Bq[:12]:
        print(f"  {r['name'][:28]:28} buy {buy:>13,.0f} q {q:>5} cap {buy*q/1e6:6.0f}m exp {e/1e6:5.2f}m g {x['g']} m {x['m']} fill {x['fill']} sold {x['sold']} exp% {x['mean']} pstuck {x['pstuck']} stuck {x['stuck']} d1 {r.get('d1')} vs60 {r.get('vs60')}")
    print("=== SAFE top")
    for e, r, buy, q, v in P[:20]:
        x = r["replay"]
        print(f"  {r['name'][:28]:28} buy {buy:>13,.0f} q {q:>5} v24 {v:>6} exp {e/1e6:6.2f}m g {x['g']} m {x['m']} fill {x['fill']} sold {x['sold']} "
              f"exp {x['mean']} safe {x['lcb']} pstuck {x.get('pstuck')} stuck {x.get('stuck')} d1 {r.get('d1')} d18 {r.get('d18')} vs60 {r.get('vs60')} ltv {r.get('ltv')} risk {r.get('risk')}")
    sys.exit(0)

if sys.argv[1:] and sys.argv[1].strip().lower() == "spikes":
    # what the Spikes & dumps tab shows with its default filters, from the published scan, per volume tier
    with urllib.request.urlopen(urllib.request.Request(SITE + "/data/scan.json", headers=UA), timeout=60) as f:
        R = json.load(f)["results"]
    rows = []
    for r in R:
        if r["id"] == 13190:
            continue
        for kind in ("spike", "dump", "highballEv", "lowballEv"):
            e = r.get(kind) or {}
            if not e.get("events") or e.get("days", 0) < 3 or (e.get("roi") or 0) < 5:
                continue
            if r.get("stability") is not None and r["stability"] > 25:
                continue
            v = min(r.get("volHigh24") or 0, r.get("volLow24") or 0)
            tier = "high" if v >= 100000 else "med" if v >= 1000 else "low"
            rows.append((tier, kind, r["name"], r["low"], e["ratio"], e["thr"] if "thr" in e else None, e["days"], e["events"], e["bid"], e["list"], e["net"], e["roi"], v, e["lastH"]))
    for t in ("high", "med", "low"):
        sel = sorted([x for x in rows if x[0] == t], key=lambda x: -(x[6] * x[10]))   # ~ the tab's score: days x net
        print(f"=== {t}: {len(sel)} rows")
        for x in sel[:25]:
            print(f"  {x[1]:5} {x[2][:30]:30} low {x[3]:>11,} move x{x[4]} thr {x[5]}% days {x[6]} ev {x[7]} bid {x[8]:,} list {x[9]:,} net {x[10]:,} roi {x[11]}% vol {x[12]:,} last {x[13]}h")
    sys.exit(0)

mapping = {m["id"]: m for m in get("mapping")}
byname = {m["name"].lower(): m["id"] for m in mapping.values()}
if len(sys.argv) > 1 and sys.argv[1] == "recipes":   # check every name in static/recipes.json against the Wiki mapping
    mp = {m["name"].lower(): m for m in mapping.values()}
    R = json.load(open("static/recipes.json"))
    names = {n for s in R["sets"] for n in [s["set"], *s["parts"]]} | {n for c in R["crafts"] for n, _ in c["in"] + c["out"]}
    bad = sorted(n for n in names if n.lower() not in mp)
    print("RECIPES", len(names), "names,", len(bad), "unknown:", bad)
    for n in bad:
        w = n.lower().split()[0]
        print("  ", n, "-> similar:", [m["name"] for k, m in mp.items() if w in k][:8])
    sys.exit(0)

# ids or names; names with spaces as one argument separated by commas: "Masori chaps,Zaryte crossbow"
args = [a.strip() for a in " ".join(sys.argv[1:]).split(",")] if "," in " ".join(sys.argv[1:]) else sys.argv[1:]
for arg in args:
    iid = int(arg) if arg.isdigit() else byname.get(arg.lower())
    if iid not in mapping:
        print(f"=== unknown item: {arg}")
        continue
    meta = mapping[iid]
    live = get(f"latest?id={iid}")["data"][str(iid)]
    h = get(f"timeseries?id={iid}&timestep=1h")["data"]
    m5 = get(f"timeseries?id={iid}&timestep=5m")["data"]
    s6 = get(f"timeseries?id={iid}&timestep=6h")["data"]
    m60 = [v for v in (app.mid_of(x) for x in s6[-240:]) if v]
    lt = app.med(m60)
    ltv = round(app.med([abs(v / lt - 1) for v in m60]) * 100, 2)
    r = app.analyse(meta, live, {}, h, lt, ltv, m5)
    print(f"=== {meta['name']} ({iid}) live {live}")
    keep = {k: r.get(k) for k in ("level", "low", "high", "d1", "d3", "d7", "downs", "drift", "falling", "risk",
                                  "tr24", "tr3d", "vs60", "lt", "ltv", "kL", "kH", "limit", "d18", "dd12", "dd24", "dd12u", "dd24u",
                                  "rangeBound", "stability", "volHigh24", "volLow24")}
    print("SUMMARY " + json.dumps(keep))
    for k in ("typ", "fast", "wide"):
        print(f"BAND {k} " + json.dumps(r.get(k)))
    L = r.get("ladder") or {}
    print("LADDER b " + json.dumps(L.get("b")) + " s " + json.dumps(L.get("s")))
    print("LOWBALL " + json.dumps(r.get("lowball")))
    for k in ("replay", "range", "dipbid", "nightbid", "lines"):
        x = r.get(k)
        print(f"REPLAY {k} " + json.dumps({kk: v for kk, v in x.items() if kk != "cells"} if isinstance(x, dict) else x))
    print("EVENTS spike " + json.dumps(r.get("spike")) + " dump " + json.dumps(r.get("dump")) + " state " + json.dumps(r.get("state")))
    print("EVENTS highball " + json.dumps(r.get("highballEv")) + " lowball " + json.dumps(r.get("lowballEv")))
    print(f"RAW1H {iid} {compact(h)}")
    print(f"RAW5M {iid} {compact(m5)}")
    print(f"RAWLIVE {iid} {json.dumps(live)} LT {lt} LTV {ltv}")

# what the deployed site has for these items (the last scan), to compare with the fresh analysis above
try:
    req = urllib.request.Request("https://ubnickbarten-blip.github.io/osfs/data/scan.json", headers={"User-Agent": "osfs-debug"})
    S = json.load(urllib.request.urlopen(req, timeout=60))
    items = (S.get("results") or S.get("items")) if isinstance(S, dict) else S
    print("SITE scan keys", list(S.keys())[:20] if isinstance(S, dict) else type(S), "items", len(items or []))
    want = {(int(a) if a.isdigit() else byname.get(a.lower())) for a in args}
    for it in items or []:
        if it.get("id") in want:
            print(f"SITE {it.get('name')} " + json.dumps({k: (({kk: v for kk, v in it[k].items() if kk != 'cells'}) if isinstance(it.get(k), dict) else it.get(k))
                  for k in ("low", "high", "level", "volHigh24", "volLow24", "members", "falling", "d1", "tr24", "tr3d", "dd12", "dipbid", "nightbid", "lines", "range", "replay", "state", "stability")}))
            print("SITEFULL " + json.dumps(it))
    print("SITE missing", [w for w in want if w not in {it.get('id') for it in items or []}])
except Exception as e:
    print("SITE error", e)
