"""Fill missing GE buy limits by matching items to similar items that do have one (Dec 28).
Rules, first hit wins:
  1. strip a variant word ('Seeking', 'Extended', 'Super', 'Raw', 'Grimy', '(unf)', '(tablet)', 'incendiary', dose...) and
     look the rest up: Seeking amethyst arrow -> Amethyst arrow, Super hunter potion(3) -> Hunter potion(3)
  2. same last word (category) where known items mostly agree: '... teleport', '... logs', '... ore', '... fur', '... arrow'
Prints a JSON {id: [limit, how]} for limits_extra.json and the items it could not match."""
import json, re, sys, collections, urllib.request
UA = {"User-Agent": "osfs-limits-match (github.com/ubnickbarten-blip/osfs)"}
get = lambda p: json.load(urllib.request.urlopen(urllib.request.Request("https://prices.runescape.wiki/api/v1/osrs/" + p, headers=UA), timeout=60))
M = get("mapping"); D = get("24h")["data"]
known = {m["name"].lower(): m["limit"] for m in M if m.get("limit")}
dose = re.compile(r"\s*\(\d\)$")
def base(n):
    n = n.lower().strip()
    cands = [n]
    cands.append("raw " + n)   # cooked fish -> its raw version (Bluefin -> Raw bluefin 15,000)
    for pre in ("seeking ", "extended ", "super ", "raw ", "grimy ", "ensouled ", "divine super ", "divine ", "blighted ", "uncut "):
        if n.startswith(pre): cands.append(n[len(pre):])
    for suf in (" (unf)", " (tablet)", " (item)", " (full)", " (empty)", " seed", " sapling"):
        if n.endswith(suf): cands.append(n[: -len(suf)])
    cands += [c.replace(" incendiary", "") for c in list(cands)]
    out = []
    for c in cands:
        out += [c, dose.sub("", c)] + [dose.sub("", c) + f"({k})" for k in (4, 3, 2, 1)]
    return [c for c in dict.fromkeys(out) if c != n]
px = lambda iid: (lambda d: d.get("avgHighPrice") or d.get("avgLowPrice") or 0)(D.get(str(iid)) or {})
PX = {m["name"].lower(): px(m["id"]) for m in M}
by_last = collections.defaultdict(list)   # last word -> [(limit, price)]
for nm, lim in known.items():
    w = dose.sub("", nm).split()
    if w: by_last[w[-1]].append((lim, PX.get(nm, 0)))
res, left = {}, []
for m in M:
    if m.get("limit"): continue
    d = D.get(str(m["id"])) or {}
    vol = (d.get("highPriceVolume") or 0) + (d.get("lowPriceVolume") or 0)
    if not vol: continue
    n = m["name"]; hit = None
    for c in base(n):
        if c in known: hit = (known[c], f"like {c}"); break
    p = px(m["id"])
    if not hit and "teleport" in n.lower() and p < 1e6:   # tablets and teleport scrolls
        hit = (10000, "teleport tablet/scroll")
    if not hit:   # same category word AND a similar price (x0.1..x10), most of them agree
        w = dose.sub("", n.lower()).split()
        L = [lim for lim, q in (by_last.get(w[-1]) or []) if p and q and p / 10 <= q <= p * 10] if w else []
        if len(L) >= 3:
            lim, k = collections.Counter(L).most_common(1)[0]
            if k / len(L) >= 0.6: hit = (lim, f"most '{w[-1]}' items at a similar price ({k}/{len(L)})")
    if not hit and p < 1e6:   # same category word at any price, if 70%+ agree (logs, ore, bones...)
        w = dose.sub("", n.lower()).split(); L = [lim for lim, q in (by_last.get(w[-1]) or [])] if w else []
        if len(L) >= 4:
            lim, k = collections.Counter(L).most_common(1)[0]
            if k / len(L) >= 0.7: hit = (lim, f"most '{w[-1]}' items ({k}/{len(L)})")
    if not hit and p >= 5e6:   # expensive gear: almost always 8
        hit = (8, "expensive item (5m+): 8 like most gear")
    if hit: res[m["id"]] = [hit[0], hit[1], n, vol]
    else: left.append((vol, m["id"], n))
print("MATCHED", len(res), "LEFT", len(left))
print("JSON " + json.dumps({str(k): [v[0], v[1]] for k, v in res.items()}, separators=(",", ":")))
for iid, (lim, how, n, vol) in sorted(res.items(), key=lambda x: -x[1][3]): print(f"M {iid}|{n}|{lim}|{how}|{vol}")
for vol, iid, n in sorted(left, reverse=True): print(f"L {iid}|{n}|{vol}")
