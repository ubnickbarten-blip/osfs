"""Open the live site in a headless browser (fresh profile = default settings) and report what every Flip finder view
shows: row count, first rows, and for the spikes-based views how many items had each setup before the filters."""
import asyncio, json, sys
from playwright.async_api import async_playwright
URL = "https://ubnickbarten-blip.github.io/osfs/"
W = int(sys.argv[2]) if len(sys.argv) > 2 else 1400
TABS = sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] != "all" else ["fnext", "fonline", "fnight", "fstand", "flinlo", "flinhi", "fbig", "fwide"]
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await b.new_page(viewport={"width": W, "height": 900}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(URL + "#fnext"); await pg.wait_for_timeout(15000)
        print("VERSION", await pg.evaluate("(document.querySelector('#ver')||{}).textContent || ''"), "DATA", await pg.evaluate("DATA.length"))
        print("COUNTS", await pg.evaluate("""JSON.stringify({
          lines_any: DATA.filter(r=>r.lines).length, lines_now: DATA.filter(r=>r.lines&&r.lines.now).length,
          lines_ok: DATA.filter(r=>r.lines&&r.lines.now&&r.lines.bid&&r.lines.mean>0&&r.lines.fill>=0.4).length,
          dip_edge: DATA.filter(r=>r.dipbid&&r.dipbid.edge).length, night_edge: DATA.filter(r=>r.nightbid&&r.nightbid.edge).length,
          crash: DATA.filter(r=>crashingNow(r)).length, live: Object.keys(LIVE||{}).length})"""))
        for t in TABS:
            await pg.evaluate(f"location.hash='#{t}'"); await pg.wait_for_timeout(2500)
            sec = await pg.evaluate("document.querySelector('section.on').id")
            sel = {"plan": "#tplan tbody tr", "spikes": "#tspikesHi tbody tr, #tspikesLo tbody tr", "active": "#tactive tbody tr"}.get(sec, "tbody tr")
            vis = await pg.evaluate(f"[...document.querySelectorAll('{sel}')].filter(e=>e.offsetParent!==null).length")
            cards = await pg.evaluate("[...document.querySelectorAll('section.on .cardlist > *')].filter(e=>e.offsetParent!==null).length")
            vis = f"{vis} (cards visible {cards})"
            rows = [x.replace("\\t", " | ")[:200] for x in await pg.locator(sel).all_inner_texts()]
            extra = await pg.evaluate("""(()=>{ const o={}; document.querySelectorAll('section.on .bar input[id], section.on .bar select[id]').forEach(f=>o[f.id]=f.value); return JSON.stringify(o); })()""")
            msg = await pg.evaluate("(document.querySelector('section.on .empty, section.on .note')||{}).textContent || ''")
            print(f"=== {t} [{sec}] visible rows {vis} | filters {extra} | count {await pg.evaluate('($(\"#scount\")||{}).textContent||\"\"')} {msg[:150]}")
            for r in rows[:6]: print("   ", r)
        print("ERRORS", errs[:5]); await b.close()
asyncio.run(main())
