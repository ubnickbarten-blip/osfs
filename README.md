# OSRS GE Flip Scanner (self-hosted)

A small web app that pulls Grand Exchange data from the **OSRS Wiki real-time prices API**
(`prices.runescape.wiki`) and the **Weird Gloop GE history API** (`api.weirdgloop.org`), runs the
same analyses we did in chat, and shows them in your browser with filters.

## What it does

| Tab | What you get |
|---|---|
| **Flips (overnight / day)** | Buy/sell levels per item in two modes: *typical* (3-day 25th/75th percentile of hourly prices) and *wide spread* (7-day 20th/80th percentile). Profit after 2% GE tax, ROI, expected fills/day (buy limit × volume actually traded at your prices × your share), capital, profit/day, gap between current price and your buy level, 3-day trend, daily low→high edge + hit rate, and the cheapest/priciest hours of the day in your timezone. |
| **Active flips (live)** | Live margins for **every** traded item (not limited by the scan pool): buy at insta-sell + 1, sell at insta-buy − 1, margin after tax, ROI, trade freshness, 5 min / 1 h volume, Δ vs last-hour margin, qty per 4h and potential profit per 4h. Auto-refreshes every 30/60/120 s while the tab is open. |
| **Positions** | Enter what you bought (item, qty, buy price — `12,222`, `14050k`, `14.8m` and `294,1m` all work) and get four ways to sell it: **Quick** (just under the current insta-buy), **Day / overnight** (72 h 75th percentile, with how often that price was reached), **Hold** (7-day 90th percentile) and the **instant exit**, each with profit after tax, ROI, a break-even warning and an **estimated sell time** (⏱ first sale / all items: the median wait over the last week until the market traded at or above that price, and until enough volume went through assuming you get half of it). Also shows the priciest hours and, if the item spikes regularly, the spike target. Log (partial) sales; a position is checked off automatically once everything is sold, or close it by hand. Finished positions with realised profit, totals for today / 7 / 30 days / all time, export/import as JSON. Saved in your browser; optional sync between devices via a secret GitHub gist (Settings). “+ I bought this” on an item page fills in the form. |
| **Spikes & dumps** | Short spikes/dumps (default ±10 %) that **return to the 48 h base within 12 h**. Pumps and crashes (level shifts, like the Summer pie) are filtered out. Shows bid/list prices, how many days it happened in the last ~15 days, typical size, volume per event hour, hours since the last event, and whether the item is spiking or dumping *right now*. Split into a **high-volume** and **low-volume** table (threshold adjustable, default 1,000 trades/24h). |
| **Recurring** | Long-term analysis of items that dump (or spike) **again and again**, like the Wilderness crabs teleport. Every scan adds the short dumps/spikes it finds to a permanent event log (`events.json`), and a 6 h backfill adds ~90 days of history right away. Per item: number of events in the period, events per week, % of weeks with an event, typical gap ("every 3d"), how regular that gap is, typical depth, recovery time, peak weekdays and hours, last event, **next expected**, trend (more/less often lately), bid/list at today's base and estimated profit per event and per week. Filters for period (30 d → everything logged), min depth, min events, regularity, state, volume split. |
| **Item lookup** | Current insta-buy/insta-sell, margin after tax, buy limit, 24 h volume, scan stats, and a chart (5 min ≈ 30 h, 1 h ≈ 15 days, 6 h ≈ 90 days, 24 h ≈ 1 year, or the full GE guide-price history) with a "show last X" range filter and min/max/avg stats. Logged dumps/spikes are marked on the chart (red/purple triangles), and below it the recurring pattern: weekday and hour heat strips plus the last 12 events. |
| **Desktop tables** | About 12 key columns by default; **Columns ▾** above each table to show/hide the rest (saved per browser), click a row for every field plus *Chart & details* / *+ I bought this*, hover a column name for what it means. |
| **Phone** | Every table turns into cards with all fields per item, a sort dropdown (+ direction) and "show more". Settings → Phone layout switches back to a table if you prefer. |
| **Settings** | Your volume share %, buy windows per day, budget per slot, and the price rule (`,000` → buy `,505` / sell `,495`; multiples of 100k → ±5,505). Saved in your browser. |

The backend rescans automatically (default every 15 min) and caches everything, so you only hit the
API once per hour per item for hourly data. The last scan is saved in `data/scan.json` and reloaded on
restart. All filters run in your browser, so you can change them freely without extra API calls.

## Before you start

The Wiki asks every tool to send a **descriptive User-Agent with contact info** (Discord or email).
Set `OSRS_USER_AGENT` in `config.env` (Windows) or `docker-compose.yml` (Docker), e.g.
`osrs-flip-scanner personal - contact: your-discord#0000`.

## Option A: Windows (no Docker)

1. Install **Python 3.10+** from python.org (tick *Add python.exe to PATH*).
2. Unzip this folder, e.g. to `C:\Tools\osrs-flipper`.
3. Edit `config.env` (at least `OSRS_USER_AGENT`).
4. Run in Windows PowerShell 5.1:
   ```powershell
   cd C:\Tools\osrs-flipper
   powershell -ExecutionPolicy Bypass -File .\start.ps1
   ```
   The first run creates a `.venv` and installs the requirements.
5. Open <http://localhost:8080>. The first scan takes ~1–3 minutes; the status bar shows progress.

### Autostart with Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1          # install + start now
powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1 -Remove  # uninstall
```
Creates the Task Scheduler task **"OSFS - OSRS GE Flip Scanner"** that starts at your logon (30 s delay, restarts
up to 3× if it crashes). It runs `.venv\Scripts\pythonw.exe serve.py` — Python *without a console* — so there is
**no window or taskbar icon at all**. No admin rights needed. Log: `data\osfs.log`.
Re-run `install-autostart.ps1` after updating to a new version or changing `PORT`.

## Making changes — what needs a restart?

| You changed… | Do this |
|---|---|
| `static\index.html` (layout, columns, filters, titles) | Just refresh the browser (**Ctrl+F5**). No restart. |
| `app.py` (scan logic, endpoints) | Run `.\restart.ps1`, or start with `.\start.ps1 -Reload` while editing so it restarts itself on save. |
| `config.env` (User-Agent, POOL_SIZE, interval…) | Run `.\restart.ps1`. |
| `requirements.txt` | Run `.\restart.ps1` (start.ps1 reinstalls automatically when the file changed). |

## Navigation

- Every view has its own URL (`#flips`, `#active`, `#spikes`, `#settings`, `#lookup/<id>/<step>/<range>`),
  so the browser **Back/Forward** buttons work and you can bookmark views.
- Item names are real links: **Shift+click / Ctrl+click / middle-click** opens the item chart in a new browser tab.
- Browser tab titles: the first tab is **OSFS**, extra tabs are **OSFS - 1, 2, 3…**,
  and any tab showing an item uses the item's initials, e.g. Inquisitor's mace → **OSFS - IM**.

## How many items are scanned?

The status bar shows `analysed / scanned / eligible`. *Eligible* = items traded on both sides at least
`POOL_MIN_VOLUME` times in 24 h and in the last 12 h (most of the ~4,400 GE items barely trade, so they
can't be analysed). `POOL_SIZE=0` (the default in `config.env` and `docker-compose.yml`) scans **all**
eligible items. Each scanned item costs one API call per hour (cached), so set e.g. `POOL_SIZE=500` if
you want to keep the load lower. The **Active flips** tab always covers every traded item.

## Option B: Docker (NAS, home server, VPS)

```bash
# edit OSRS_USER_AGENT in docker-compose.yml first
docker compose up -d --build
docker compose logs -f
```
Open `http://<server-ip>:8080`. Scan results are stored in `./data`.

## Access from your phone / outside your house

- **Inside your LAN:** browse to `http://<pc-or-server-ip>:8080`. On Windows, allow the port once:
  `New-NetFirewallRule -DisplayName "OSRS Flipper" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow`
- **From outside:** don't port-forward it unprotected — the app has no login. Use a VPN into your
  network (WireGuard on the MikroTik works well), or Tailscale, or put it behind a reverse proxy with
  authentication (Caddy/Nginx with basic auth).

## Settings (`config.env` or environment variables)

On Windows edit `config.env`; real environment variables (e.g. from Docker) take precedence.


| Variable | Default | Meaning |
|---|---|---|
| `OSRS_USER_AGENT` | generic | **Set this.** Tool name + contact. |
| `SCAN_INTERVAL_MIN` | 15 | Minutes between automatic scans. |
| `PORT` | 8080 | Web port. |
| `POOL_SIZE` | 500 (0 in config.env/compose) | Items scanned, picked by 24 h turnover. **0 = all eligible items.** |
| `POOL_SPREAD_EXTRA` | 150 | With a cap: extra items with the widest 24 h spread (catches bulk items like teleport tablets). |
| `POOL_MIN_VOLUME` | 30 | Minimum 24 h volume (lower of insta-buy / insta-sell). |
| `CONCURRENCY` | 4 | Parallel API requests. Keep it low — be nice to the Wiki. |
| `TIMESERIES_TTL_MIN` | 55 | Cache time for hourly series. |
| `SPIKE_PCT` | 0.10 | Spike/dump threshold vs the 48 h base (0.10 = 10 %). |
| `EVENT_LOG_PCT` | 0.06 | Smallest move stored in the long-term event log (the Recurring tab filters on depth itself). |
| `BACKFILL_PER_RUN` | 400 | Items per scan that get their 90-day (6 h) backfill; every item is refreshed about once a day. |
| `EVENT_KEEP_DAYS` | 730 | How long events stay in the log. |
| `DISPLAY_TZ` | Europe/Amsterdam | Timezone for "buy hours / sell hours". |
| `OSRS_MOCK` | 0 | `1` = synthetic data, for testing without internet. |

## API endpoints (if you want to script against it)

- `GET /api/status` – scan status
- `GET /api/scan` – all scan results (JSON)
- `POST /api/rescan` – start a scan now
- `GET /api/active` – live prices + 5 min / 1 h / 24 h averages for all traded items
- `GET /api/items` – item list (id, name, limit, members)
- `GET /api/item/{id}` – live price, 24 h stats, scan record
- `GET /api/timeseries/{id}?timestep=5m|1h|6h|24h` – Wiki time series (cached)
- `GET /api/history/{id}?span=all|last90d` – Weird Gloop GE guide-price history
- `GET /api/events` – the long-term spike/dump log

## How to read the numbers

- **Low / High now**: the last insta-sell (low) and insta-buy (high) trade. Paying the high buys instantly;
  a buy offer at the low waits for the next seller.
- **Buy at / Sell at** are built from *today's* price level (median of the last 6 hours + the live price)
  times how far the price usually dips / peaks within a day (each hour compared with that day's own level).
  So after a price drop the levels follow the new price instead of old, higher prices. The buy level is
  never above the current low ("at low" = the price is already at its usual dip).
  Modes: *Day* = buy/sell each reached within 24 h on ~70 % of days; *Fast* = tighter prices reached on ~90 % of
  days (smaller margin, more fills); *Hold* = reached within 3 days ~60 % of the time. "Best" shows, per item,
  the mode with the highest Exp/day; the others are listed under *Alternatives*.

- **Fills/day** = how many to put up: min(buy limit × windows/day, your share × what trades at your buy AND at
  your sell per day, budget ÷ buy price). Default share is 50 %: as the best bid near the low you get most of
  what is sold there (10 % said "2" for a Bowfa that really bought 8). Orange "(buys ≤ N)" = at this bid you
  would buy up to N per day, but only the Fills number sells again at the target, so list only that many.
- **Falling items** (risk tag "falling −x%/d"): the trend is measured in absolute %/day, not scaled to the item's
  swing: slope of the last 3 days and median slope of the last 7 daily medians, plus how many of the last 6 days
  closed lower. Falling = most days lower and the week sloping down, or a clear drop on both horizons, or below
  its 60-day normal and still sliding. Then (Flips, ladder, backtest and Positions alike):
  buy/sell targets are set for the level expected when they fill (Day: buy ½ day, sell 1½ days ahead; Hold:
  1½ / 4 days), and the buy is never raised above the current low. Rising items keep today's targets.
- **Trend in both directions** (drift): down = the steeper of the 3d/7d slope and a clear 24h drop (last 24h average vs the
  24h before ≤ −1%, so a normal daily up-and-down cancels out; also catches a decline right after a spike); up = only when 24h, 3d and 7d all rise (max +3%/day). All targets
  move to the level expected when the offer fills, so a bid under a rising price still fills and a bid on a
  falling item sits where it is heading.
- **Level = 24h median** (a full daily cycle; a 6h median sat high in the evening part of a daily cycle).
- **Relative AND absolute**: every buy/sell is computed two ways, the dip/peak relative to each window's median
  (15 days) applied to today's level, and the dip/peak actually traded in the windows of the last 7 days (10 for
  Hold), moved along the trend. Per side the one that was really reached that often: buy = the higher, sell = the
  lower. Range-bound items (Ghrazi rapier capped at ~18.0m while its median crept up) no longer get sells
  nobody paid. Same in Flips, ladder, Lowball sell, backtest and Positions. Trend dead band: ≥ +0.5 / ≤ −0.3 %/day.
  The absolute check only applies to range-bound items: no drift and the 3-day/7-day slopes don't agree on a
  clear rise or fall (a trending item has no fixed ceiling), using the last 5 days (8 for Hold). A sell is never
  set under the current insta-sell price.
- **Positions**: Fast/Day/Hold are shown only when they beat the shorter option; otherwise the card says "buyers
  already pay more right now: use Quick" or "waiting longer doesn't get a better price".
- **Falling = never at the low**: the buy is always under the live low by at least the slide expected until it
  fills (min 0.5%), in Flips, the ladder and Lowball. Not falling and already at its dip: just above the low.
- **Re-anchoring**: the scan runs hourly; if the live low moved further in the trend direction since, the site
  moves the buy/sell with it (live low ÷ scan low).
- **Lowball checks**: bid = depth factor × min(live low, the item's normal low for today's level, so a spike
  doesn't count); shown only when it is under the live low AND under every real trade of the last 6 hours.
- **Buy limit**: if the Wiki has none (e.g. Bow of Faerdhinen (inactive)), 8 is assumed for items ≥ 10m ("8?").
- **Gap now** = how far the current insta-sell is above your buy level. ≤ 0 % means it should fill fast.
- **Spikes & dumps → Est/event** assumes you catch ~3 hours of the typical event volume at your share.
  Spikes come irregularly (every 2–7 days), so expect to hold.
- GE tax: 2 % of the sell price, max 5m per item, nothing below 50 gp, bonds exempt.
- Hourly averages smooth out single trades, so real spike prices can be a bit higher than shown.
- **Backtest** (Flips): the same strategy replayed on the last ~2 weeks without hindsight. At each test start
  (every 12 h) the buy/sell are computed from only the 5 days before; the buy must fill within 24 h (Hold: 48 h),
  then the sell within 48 h (Hold: 96 h), otherwise the item counts as dumped at the insta-sell price.
  "bought 9/15 · sold 8/9 · avg +1.2% · worst −3%" = the buy filled in 9 of 15 test starts, 8 of those sold at target; average result per attempt (no fill = 0)
  and the worst attempt, as % of the buy price. **Exp/day** = fills/day × that average result: expected profit
  including the chance of not filling or getting stuck. The Flips tab sorts on it and by default only shows
  items with a positive backtest.
- **Price ladder** (row details / phone cards): 6 buy steps from a deep bid (reached within 24 h on 50 % of days)
  to a tight bid (95 %), each with the buys/day you can expect (volume traded at or below that price × your
  volume share, capped by buy limit × windows and budget), and the same for selling. The highlighted pair gives
  the highest **backtested** expected profit per day: all 36 combinations are replayed on the last 2 weeks
  (judged together with their neighbouring steps, min. 3 test fills, so one lucky combination doesn't win).
  That combination is the **ladder** mode and competes with Day/Fast/Hold for Exp/day.
- **Risk (60-day check)**: compares today's price with the 60-day median (from the 6 h data). *above normal*,
  *rally* (2 weeks) and *falling* (3 days / 2 weeks) = a move of 2× (rally and falling 2 weeks: 2.5×, falling 3 days: 1.5×) the item's own
  normal deviation from that median (minimum 5 % / 8 % / 4 % / 10 %), so volatile cheap items need a bigger move.
  The last 2 weeks alone can make a rally look normal (the BGS in Dec 2026: ~12 m in Nov, 15 m mid Dec,
  back to 13.9 m), so the Flips tab hides risky items by default.
- **Recurring**: moves less than 12 h apart count as one event. *Every* = median gap between events.
  *Regularity* = how much the gaps vary (regular < 0.35 < semi < 0.8 < random). *Next* = last event +
  typical gap, so it is a rough expectation, not a promise. Depth and bid come from hourly events when
  there are at least 3; otherwise from 6 h averages (marked "6h"), which understate the real depth.

## 5-minute data: real fills instead of hourly averages

Hourly averages hide most trades at the extremes. Zaryte crossbow, Dec 2026: 9.9 sold per day at or above the
day sell price in the 5-minute data, versus 0.5 per day according to the hourly averages. So the scan also
fetches each item's 5-minute series (~30h) and uses it for:
- **Volumes / Fills per day:** units that really traded at/below the buy and at/above the sell, measured relative
  to each hour's own level (like the prices), averaged with the 15-day hourly estimate.
- **Backtest fills:** the item's typical intra-hour reach (lowest trade vs the hourly average, highest vs the
  hourly average) is applied to the 15 days of hourly data, so a buy/sell counts as filled when real trades reached it.
- **Stuck in the backtest** = relisted at the market (mid of insta-sell and insta-buy, like the Quick option) after
  the sell wait, instead of dumped at the insta-sell price.
- **Risk "falling"** now also checks the last 24h against the 24h before.

The buy/sell prices themselves are unchanged (they still come from 15 days of daily windows applied to today's level).

## Lowball (overnight)

A bid under the current low that sits ~8–12h (overnight), meant to often NOT fill: when it does, you caught the
overnight overshoot. Per item, three depths:
- **Bid** = the current low × how far the price slid further within the next 12 hours on 3 / 5 / 7 of 10 hours
  in the last ~2 weeks (deep / medium / shallow), deeper still if the 3-day slope is steeper now than over that period.
- **Sell** = the usual daily peak 1½ days out, lowered for an ongoing slide (the rebound to normal).
- **Fill chance / result**: walk-forward backtest every 6h without hindsight. No fill = 0; filled but not sold
  within 48h = relisted at the market (mid).
- **Qty** = your share × the units that traded at/below the bid on nights it filled (or at/above the sell in the 48h
  after, if less), max 3 buy-limit windows and
  your budget. **Exp/night** = qty × average result per attempt (capped at today's margin × completion rate).
Filters: depth, trend (sliding / falling / not falling), backtest, min/max fill chance (low max = buys rarely).

## Item page: Suggestions now

Opening an item shows the same options as Flips with live prices: **Best now** (highest expected profit per day)
with expected fills per day, how often the bid filled in the backtest, profit per item and per day if everything
sells, and the backtested expected profit (which includes days without a fill and stuck sells). Below it all modes
side by side: Day, Fast, Hold, the best ladder pair and the best lowball offer. Chart tooltips show insta-buy and
insta-sell at the touched moment.

## Trend column and filter

Flips, Active flips, Lowball, Spikes and Recurring have a **Trend** column and filter: green ▲ rising, yellow ●
flat, red ▼ falling, using the same trend test as the prices (3-day & 7-day slope, last 24h vs the day before).
Hover for the 24h / 3d / 7d numbers. Filter: All / Rising / Flat / Falling / Not falling.

## Fill chance from where the price is now

A backtest fill rate is an average over all test starts. A bid 3% under the low while the item is spiking fills
far less often (Masori body: 80% in the backtest, ~10-20% from a spike). The scan now stores how far the low
dropped within 12h / 24h over the last ~15 days (dd12 / dd24, 19 quantiles). Every flip (Fast 12h, Day 24h,
Hold ~60h, ladder 24h) gets **Fill now** = the chance its bid is reached from the current low, and Exp/day,
Exp/offer, the ladder's best step and the Best plan are scaled by Fill now ÷ the backtest fill rate (never up).
Lowball offers already start from the live low in their backtest, so they keep their own fill rate.
When the last 18h rose (d18 > +0.5%/day) it uses dd12u / dd24u: only past starts that also came after a rise.
Some items keep climbing after a rally, others fall back; the item's own history decides.

## Replay test and the replay-based Best plan (Dec 19)

`eval_plan.py` (Actions -> "OSFS eval plan") replays the Day suggestions: at past hours it runs the scan on the
history up to that hour only, applies the site's rules, then checks what really happened (buy within 12h, sell
within 24h, else counted at the insta-sell / mid price). Results go to the `eval-data` branch.

Findings over ~200 items, Dec 13-17:
- The fill chance was well calibrated, but **the easier a buy filled, the worse the trade**: buys at the current
  low lost ~0.6% per try (predicted +). The old backtest's expected profit had almost no predictive value, and the
  ranking by gp pushed expensive items, where the real edge after the 2% tax is about zero.
- A filled flip earned ~+1.7% when it sold, ~-4% when it got stuck; about 1 in 3 got stuck.
- The market as a whole fell ~2.4% from Dec 17 to Dec 19.

New: the scan replays every item's last 5 days of hourly starts (`replay`): bid 0-4% under the insta-sell price,
must fill within 12h, then sell at +0.3-3% after tax within 24h, else counted at the mid price after 24h. Per
setup: fill rate, sold rate, average result and a strict lower bound (mean - 3 x sd / sqrt(starts/24)). Best plan
only uses items whose best setup has a lower bound above zero, ranked by that safe number x one offer; it shows
Fill <=12h, Sold <=24h, Avg result, Exp (safe) and Typical. If fewer items qualify than you have slots, it says so.
A "Market 24h" card warns when the whole market is down. Flips gets a Replay column (✓ / ✗), the item page a
"Replay pick" box. Lowball offers aren't replay-tested yet and only show under Next best.

Out-of-sample check with the exact scan code (eval run on 120 past hours, Dec 11-17, 8 slots): the new plan made
**+1.7m per round** and money in 76% of rounds; the old plan **-6.0m** and 36%. Replay picks sold within 24h 93% of
the time (old 61-72%). The safe estimate was still ~2x the real result, so Best plan shows "≈ half real" next to it.
Items up more than 2% in a day (or tagged rally + falling) stay out of "Put these up now": replay picks earned
~0% there (+0.02% vs ~+0.24% otherwise); leaving them out lifted the test from +2.1m to +2.7m per round.

### Replay v2 (Dec 19, afternoon): a safe number that is actually safe

The first replay counted 120 overlapping hourly starts as 120 tries, so items with a permanently wide spread
(thin items, avg insta-buy always 3%+ over avg insta-sell) showed fill 100% / sold 100% / zero risk and a "safe"
result equal to the average (Chasm teleport scroll, +47% vs its 60-day price). Now:
- 10 days of starts, but ~24 overlapping starts count as ONE independent try (≈10 tries);
- stuck chance = Bayesian on those effective tries, pessimistic end (a clean record still leaves real risk);
- stuck loss = what was seen, pulled toward -(2% tax + the item's normal 24h move), so swingy items need big margins;
- no instant fills: even a bid at the insta-sell price waits for a later seller;
- far above its 60-day price (> +25%) or mid-rally -> Next best, not "Put these up now".
Test (eval_plan.py, 131 past hours, 360 items from 100k, 60-day stats included): new plan +1.6m per round of 8
slots, money in 71% of rounds, worst day -1.7m; old plan -6.9m, 44%, worst day -18.7m. Safe estimate 0.92m vs
real 1.35m per round (real beat safe in 65% of rounds); "Typical" came in at ~1/3 at plan level, so it's marked
optimistic. Best plan shows Stuck risk (chance and cost), Exp result, Exp (safe), Typical.

### Risk: Balanced (default) vs Safe

Ranking by the safe number made the plan pick small, cheap flips (~0.5m each, ~0.6b capital used). Replay of all
42 setups per item at every 2nd hour, Dec 11-17, 369 items, 8 slots, 3.2b:

| | per round | per flip | capital | worst day | rounds in profit |
|---|---|---|---|---|---|
| Safe (best safe setup, rank by safe gp) | +4.2m | 0.52m | 0.6b | -1.0m | 75% |
| **Balanced** (best expected setup with stuck risk <= 50%, rank by expected gp) | **+7.7m** | **0.97m** | 2.0b | **+2.2m** | 66% |
| Aggressive (best expected, no stuck cap) | -0.4m | -0.05m | 2.3b | -18.2m | 45% |
| Balanced, only items >= 10m | +2.0m | 0.25m | 2.6b | -11.5m | 50% |

Balanced held up for stuck caps from 35% to 60%. Real came in at ~0.7x its expected number, shown next to it.
The scan stores the balanced setup as `replay.bal`; Best plan has a Risk switch (Balanced default, Safe).

**Replay everywhere (Dec 19 evening):** Flips now has the replay-tested setup as a mode ("replay ✓", the same
Balanced setup as Best plan); "Best" picks it first whenever the item has one, and the new default filter "Tested:
Replay-tested items only" hides items without one (the older fast / day / hold / ladder modes stay selectable,
marked untested). Its Backtest cell shows the replay record. Lowball and Active flips get a Replay column (info:
those strategies themselves aren't replay-tested). The item page labels the older suggestion as untested under the
replay pick. The market-drop warning is site-wide (all tabs).

**Replay test of the other views (Dec 19 evening, 373 items, `eval_plan.py` + `eval_active.py`):**

| View | Predicted | Really (per try) | Verdict |
|---|---|---|---|
| Lowball offers (shown ones, backtest > 0) | fill 30/45/59%, +1.2/1.5/1.9% | fill 27/43/56%, **+1.0/1.2/1.5%** | calibrated, kept as is |
| Spikes: dumps | ROI 13% | **+6.8%** | works, ~half the shown ROI |
| Spikes: slow dips (lowball) | 8.8% | +2.9% | ~1/3 |
| Spikes: highballs / spikes | 9.9% / 8.2% | +1.7% / +0.6% | weak: the sell into the spike came ~50% of the time |
| Positions sell targets, normal items | Fast 90 / Day 70 / Hold 60% | 86 / 78 / 68% reached | fine |
| Positions sell targets, **falling** items | same | **97 / 94 / 91%** — the targets sat AT the low | fixed: sells no longer follow a fall (right targets were +2.9 / +4.7 / +8.1% over the low) |
| Active flips (5-minute data, ~24h) | +0.2 … 2.6% (4 lower fifths) | +0.07 … 1.9% (~0.7×), fill 84%, sold 96% | works; 20%+ margins are thin-item noise (really ~6%) -> "thin" tag |

Spikes & dumps and Recurring now show **Exp/event** / Est/week scaled by those real shares (dump 0.52, slow dip
0.33, highball 0.17, spike 0.08) and sort by it; the raw number is "If it works".

**Sells follow the current price:** sell targets don't follow a trend (no extrapolating either way), but the 24h
level lags a move by ~half a day, so sells use level × r^0.75 when the last 6 hours' median is > 1% above it
(recovered / rising) and level × r^1.25 when it's > 1% below (dumped / sliding), r = 6h median / 24h level. Replay
(373 items, Dec 4-19): the old rules (24h level + fresh-dump 8h / recovery 4h) were reached 94 / 88 / 72% of the time
(Fast / Day / Hold) above the level and 66 / 55 / 51% below it, vs 81 / 71 / 61% at the level; now 85 / 76 / 62 and
83 / 74 / 66. Every view that uses `targets()` (Flips, ladder, lowball, backtests) and Positions.

**Highball (recovery), Positions:** when a held item bounced (6h median > 1% over the 24h level) but is still >= 2%
under its 7-day median, an extra sell option at that 7-day median (max +10%). Replay (373 items, Dec 4-19): such bounces
reached +4% within 3 days 84% of the time (+6%: 73%) vs 66% (51%) for bounces already above their 7d median; the median
itself within 3 days 85% (2-5% under) / 58% (> 5% under). A bounce on its own (no gap to the 7d median) showed no extra rise.

**Swing (<= 5 days), Positions + the 'falling' note:** replay on 90 days of 6h data (373 items, `fetch_6h.py` ->
`eval-6h` branch): items 'falling' over 3-7 days were on average ~1% higher 3-5 days later (up 56-62% of the time,
vs ~0% for everything), also when their 30-day trend was down; so Positions no longer says "every day you wait costs
x%". Swing = today's price x a quantile of the item's own 30-day "highest insta-buy within 5 days / mid" ratios,
picked by where the price sits in its 30-day range (10-90% band): 0.55 below it, 0.45 lower half, 0.30 upper half,
0.25 above it -> reached within 5 days 62 / 60 / 62 / 60% (one fixed quantile gave 74% low in the range vs 46% high).

**Live check of the plan log (Dec 19-23, 88 hourly plans, each judged 36h later):** Balanced (stuck cap 50%)
predicted +7.9m per round of 8, really -5.5m (median +1.85m, 55% of rounds in profit): sold within 24h 57% vs 82%
predicted, picks with stuck risk 0.4-0.5 lost ~0.5m each (Masori body -30m several times). Safe predicted 1.8m and
made 1.7m (73% of rounds in profit). Picks with stuck risk <= 0.3: Balanced +1.9m per round, 93% in profit, worst
-3.6m; Safe 86% in profit. So both modes now only use setups with stuck risk <= 30% (`RP_PSTUCK`). The down market of
Dec 19-20 (-1.6%/h at times) weighs on these numbers; re-check after more days.

**Volume (Dec 24):** the replay counted a bid as filled as soon as the price was touched, and the quantity was half of a
FULL day's volume, so thin items showed a whole buy limit (Berserker necklace, Dragon sq shield: 70 of 70). Now each setup
also stores the units that typically trade at/below the bid within 12h (`qB`) and at/above the sell within 24h (`qS`).
Qty = your volume share x the smaller one (max one buy limit and the budget), and Fill / Sold / stuck risk / expected are
the share of those UNITS that went through. The best setup is picked on expected gp per offer, not on % alone. Best plan
shows the volume under the quantity. Same rule in Flips (replay, and Fast uses 12h of buy volume), the item page, the
plan log and its checker; Lowball quantities are also capped by what trades at the sell. Out-of-sample test on the
saved series (373 items, Dec 4-19, top 8, judged on units): Balanced real
fill 83% vs 82% predicted (was 62% vs 92%), sold 94% vs 97% (was 76% vs 97%), +0.13m per round, 90% of rounds in profit
(was -0.26m, 73%). Safe: +0.20m per round (was +0.44m), worst round -0.7m (was -6.4m). Short history early in the test,
so few picks per round; fewer items qualify (last hour: Balanced 49 instead of 119).

### Max profit mode, no gp limit (Dec 24)

After the volume fix the plan filled 8 slots with 75m of cheap items for ~0.5m in total. Tested on real 1h data (373 items,
rounds started Dec 12-22, judged on units): loosening the stuck cap or allowing 48h to sell lost more; what earned was the most expensive
items, because the 2% tax is capped at 5m (a 1.4b Twisted bow pays 0.36%), and the 400m budget per slot hid exactly those.
- No gp limit by default in any view (Settings: max gp per slot, 0 = none; Best plan: Total gp empty = no limit).
- The replay also picks the quantity (1, 25/50/75/100% of the full offer), on expected gp. From 250m always one unit: full
  offers of those lost up to 350m in one round.
- Mode **Max profit** (default, `replay.max`): stuck risk <= 40%. Balanced <= 30%. Safe unchanged.
- **Min profit / slot** (250k): smaller offers go to Next best instead of filling slots.

| exact scan code, 44 rounds | per round | in profit | worst | gp in use |
|---|---|---|---|---|
| Max profit | +9.0m | 73% | -19m | 3.5b |
| Balanced | +5.3m | 61% | -18m | 1.4b |

Nearly all of it came from three items (Twisted bow, Obligator, Scythe) in 11 days, so it is thin evidence: re-check with the plan
log, which now has `max` too. Rules were chosen on the same period.

**Replay calibrated on real flips (Dec 27):** 49 real flips (Dec 15-26, mostly 10-250m items: Ghrazi rapier, Masori,
Tormented synapse, rings) made +72m, 42 winners, while the replay rejected almost every mid-priced item. Two reasons:
real fills were a median 0.55% under the hour's average insta-sell and sells 0.54% over its average insta-buy (the
replay credited only 0.4%), and a sell that didn't go within 24h was kept listed (stuck flips ended near break-even, not
at the replay's 24h dump of about -3 to -4%). Now `RP_TOL` = 0.6% and `RP_EXT_H` = 72 (listed 3 more days at the same
price, then sold at the mid minus tax). Out-of-sample on Dec 4-19 (choose on the first 7 days, judge the next 7), items
10-250m: 45 picked, predicted +0.20%, realized +0.23% per attempt, 76% positive (was 18 picked, realized -0.05%).

**Creation tab:** `static/recipes.json` holds GE item sets (combine / split, free at the GE clerk) and crafts (boots,
spirit shields, godswords + dismantling, Masori (f), Torva repair + Bandosian components, zenyte jewellery chains,
blowpipe, serpentine, toxic staff, DHL, DFS, Venator bow, Zaryte crossbow) with requirements from the OSRS Wiki.
`python debug_item.py recipes` (debug workflow) checks every name against the mapping. Priced live in the browser:
patient (buy at insta-sell, sell at insta-buy minus tax per item) and instant; qty <= buy limit and 10% of the
slowest leg's daily trades. Not replay-tested yet: these are live margins, not a predicted result.

**Standing dip bids (Spikes & dumps, Dec 27):** the event detector only counts 'clean' moves >= the item's threshold
(10% for Ancient brew(4): 2 dumps in 15 days, bid 2,359) while the item's hourly lows were 10-25% under its base on most
days. `dip_grid`: a buy offer g% under the 48h base standing 24h (g 2-20%), selling at base -2..+1%, replayed with every
hour of the last ~10 days as a start (RP_TOL fills, 25% of the volume at/below the bid, max one buy limit, RP_EXT_H
holding); best pessimistic setup per item. Ancient brew(4): bid -6% (2,648), fills 71% of days, sold within 24h 95%.
Out-of-sample (Dec 4-19, 303 items): fill 71% predicted / 70% real, gp/day real = 0.33x predicted (shown x 0.33), 88% of
items positive. Dec 27: base = 6h median instead of 48h (Antidote++(4): bid 7,940 = -15% under a 9,294 low) and the
pick must sell within 24h >= 50% of the time: OOS real gp/day per item 268k -> 516k, real/predicted 0.61 (shown x 0.6), 92%
positive, fill 73/73%, sold within 24h 89%.

**Buy side follows the price (Dec 27):** a 30h check of the top 10 per view showed Flips bids that never filled
(Inquisitor's great helm -4.3% under the low, 0 of 235 5-minute lows reached it; Horn of Bran -2.2% after a +5% step).
Buys used the 24h level (lagging a rise) and pushed lower for a downward trend. Now level x (6h median / level), no
downward drift on buys (falling: just under the live low), recent floor for all items. Replay Dec 4-19: buys reached
52/44/50% (risen) and 44/37/31% (falling) -> 79/71/71 and 72/67/70; overall 85/81/77 vs promised 90/70/60. Full-flip replay (buy, then sell or hold, then
mid minus tax): 373 items Dec 4-19 fill 72/67/60% -> 88/83/79%, result per try +1.56/+1.89/+2.22% -> +1.64/+2.02/+2.38%;
but the current top 24 items over Dec 12-27: fill 86/85/77% -> 95/95/89%, result per try +0.10/+0.20/+0.42% ->
+0.05/+0.11/+0.03% (the deep patient Hold bids on sliding items earned their keep). So Fast/Day use the new buys and
Hold keeps the old patient ones (`B_HOLD_OLD`). Sells: following a rise fully (A_UP 1.0) or lowering less after a dip
(A_DN 0.75) helped on one data set and hurt on the other: unchanged.

**Per-item fill tolerance (Dec 27):** the replay's single 0.6% 'real trades go beyond the hourly average' let a
Twisted bow bid 0.5% under the low fill every hour (0.6% of 1.39b = 8m) while no trade came near it for 12h. Now per
item from its 5-minute data (1 - kL / kH - 1, 0.1-1.5%): Twisted bow / Scythe 0.1-0.16% -> no qualifying setup any
more, Obligator +0.67% -> +0.15% at the low; mid-priced items stay ~0.4-0.55% (the 61 real fills: median 0.55%).

**Overnight cycle (Spikes & dumps, Dec 27):** `dip_grid` with one start a day at 23:00 Amsterdam, buy window 9h,
sell window 15h (the next day's peak). OOS Dec 4-19 (choose on 5 nights, judge the next 9): 98 items, real 350k per night
per item, 89% positive, fill 73% predicted / 67% real, sold 85%, real/pred 0.56 (shown x 0.56).

**Range now (Best plan, Dec 27):** `range_grid` - when the last 24h went sideways (< 0.5%/day), bid at the 25%
quantile of its hourly insta-sell prices and sell at the 75% quantile of insta-buy prices; replayed per item over its
sideways stretches of the last ~10 days. All items Dec 4-19: fill 84%, sold within 24h 70%, 78% of tries in profit,
+0.21% per try for 10-250m and 250m+. Offered in Best plan next to the replay grid (the better expected per item).
Bow of Faerdhinen Dec 27 (69.62m / 71.6m): Flips Fast had the same prices, but its own last 10 days (slide 77m -> 70m)
gave -1.15% per try (Fast) and -3.6% (range): no setup qualified, though tonight's band worked.

**Range 24h levels = what you'd read off the chart (Dec 28):** bid = the lowest price the hourly insta-sells reached in
>= 4 separate stretches of the last 24h, sell = the highest the insta-buys reached >= 4 times (was the 25/75% bands).
All items Dec 4-19, sideways 24h, 10m+: +0.35% per try, fill 74%, 61% in profit (25/75%: +0.16%, fill 87%, 81%).

**Dips & spikes: Lines (Dec 28):** `lines_grid` - over the last 3 days (sideways, < 1%/day): buy line = lowest price the
insta-sells reached in >= 4 separate stretches, sell line = highest the insta-buys reached >= 4 times; buy stands 24h,
sell 48h, +RP_EXT_H listed. OOS Dec 4-19 (qualify on days 1-6, judge days 7-10): 106 items, real +1.94% per try
(predicted 3.84% -> shown x 0.5), 72% positive, fill 75% -> 50% (shown x 0.67); 10m+ items +0.88%, 73% positive.
W48/k3 +0.74%, W96/k4 +1.05% (fewer items). Default view of the tab: lines + standing + overnight; Recurring tab hidden.

**Prediction log:** every hourly scan appends the Best plan's top 10 (Balanced and Safe: buy, sell, qty, predicted
fill / sold / expected / safe result, score) to `plan_log.jsonl` on the `plan-log` branch (`plan_log.py`). Actions ->
"OSFS check plan log" (`eval_log.py`) judges every pick whose 36h are over against what really happened (fill within
12h, sell within 24h, else the mid price) and prints predicted vs real per mode, per round of 8 and per day; the
detail goes to `plan_check.csv` on the same branch.

**Unknown buy limits:** when the Wiki has no buy limit for an item, every view assumes **8** (shown as "8?").

## ★ Best plan (the combined overview, opens first)

One list instead of five. Every Flip mode and Lowball offer that made money in the backtest is scored the same
way: **expected profit for ONE offer** = qty (≤ one buy limit and your budget per slot) × the backtested average
result per attempt (no-fills and stuck sells included). Per item only its best option counts; the best ones fill
your free GE slots, highest first, within your gp.

- **Session**: *Day* (you check every few hours: Fast, Day and Ladder flips) or *Night* (8-12h untouched:
  Day/overnight flips and Lowball offers).
- **Free GE slots**: empty = 8 minus your listed positions (held ones don't count). **Total gp**: empty = slots ×
  budget per slot.
- Every buy must fill **within 12 hours** from the current price (Fill ≤12h); its chance scales the score.
- "Put these up now" + "Next best" for when a slot frees up. Active flips stay on their own tab.

## Active flips: realistic sell

Sell = the live insta-buy, but never above the last hour's average insta-buy (one high trade on a thin item made
Tonalztics show a 2.9m margin while that hour's average spread was negative), minus ~2h of slide for falling items.
The trend cell also says "flat 18h" when a falling item has stopped falling for now (the day-vs-day number still
contains the drop).

## Positions: Hold and "stop asking"

**Sold?** bar on listed positions (open card and folded row): GE notifications aren't reliable, so it estimates
from the market. It counts how many units players bought at or above your price since you listed (5-minute data
for the last day, hourly before that, plus the live trade). Your share of those is your volume share (Settings,
default 50%), because other sellers at that price fill too. From that it gives the chance that everything left
is sold (Poisson). At 80% or more it says "probably sold, check the GE". It's an estimate: the GE doesn't say
which trades were yours.

- **⏸ Hold**: take a position off the GE to free the slot and relist later. It shows "holding", never needs
  attention, and listing it again at any price ends the hold.
- **Keep, stop asking** (in the relist advice): you keep it listed at this price on purpose, so it isn't flagged ⏰
  any more (🔕 on the folded card, "flag again" to undo). Listing at another price is a new decision and flags normally.

## Chart view buttons

On an item page the chart has buttons right above it: 6h · 24h · 30h (5-minute data) · 3d · 7d · 15d (hourly) ·
30d · 90d (6-hourly) · 1y (daily) · All (GE guide history).

## Per offer (one buy limit)

Fills/day counts every 4h buy-limit window, which is not how an overnight/day flip works. **Per offer** = what ONE
buy-limit offer gives: qty = min(buy limit, what the market fills in the offer's time (1 day; Hold 2.5 days),
budget) × profit/ea, with (qty/limit) next to it. 30 fills/day on a limit of 8 counts as 8; 5 fills/day on a limit
of 8 counts as 5. **Exp/offer** = the same × the backtest. Flips → "Rank by" (default Per offer) picks each item's
best mode and the sort by Exp/offer; "Per day" goes back to Exp/day.

## Recent floor for buys

Without a clear trend the drift is 0, so a market that stepped up overnight kept getting yesterday's dip as its buy
(Masori body: a 54.8m bid while every low for 13 hours was 55.3m+). Every buy (Fast, Day, Hold, ladder, backtest)
is now at least the lowest real insta-sell (hours with >= 2 trades) of the last H hours, H = how long the offer
should take to fill: Fast ~12h, Day ~14h, Hold ~2 days. Not for falling items: those always bid under the live low.
If that leaves no margin, the mode is hidden instead of showing a bid that won't fill.

## Spikes & dumps: what counts

A move must be at least **4 gp** (a 1 gp tick on a 2-5 gp item is 20-50% and means nothing) and at least the
item's own threshold: ~4× its normal hourly deviation from the 48h median, between 4% and 10%. A calm, very liquid
item (Astral rune, ~1% normal swing) counts its 5-9% dumps; jumpy items keep 10%. Troll trades are ignored: an hour
needs >= 2 trades and a move within x3 / x0.33. The price must be back near its 48h base within 12h.

Consecutive hours are **one** move (no more 6 "events" for one slow 30-hour wave). Each move gets a type:

| Type | What it is | How you catch it |
|---|---|---|
| **Dump** | fast drop (≤ 3h) on a volume burst: ≥ 1.5× the normal hourly insta-sells | bid into it while it happens, sell back at base |
| **Lowball** | slow dip at normal volume: a few sales well below the usual range | leave a standing low bid and wait |
| **Spike** | fast rise (≤ 3h) on a volume burst: ≥ 1.5× the normal hourly insta-buys | sell stock bought at base into it |
| **Highball** | slow peak at normal volume: a few buyers paying well over the range | leave a standing high listing |

**Qty per event** = your volume share of that hour (min 1), capped by **one** buy limit (a move is over long before
four 4h windows pass) and your budget. Before, Occult necklace (limit 8) showed qty 32. Same rules in the
long-term log (each logged move stores surge 1/0 and how long it lasted), the Recurring view and the item page.

## Header search

The search box in the header jumps to an item's chart and empties itself, so you can type the next item straight
away. Charts open on 5-minute data (~30h) by default.

## Filters

- **Volume (trades/24h)** on Flips, Active flips, Spikes & dumps and Recurring: *Low* (< 1,000, e.g. Inquisitor's
  mace, BGS), *Medium* (1,000–100,000, e.g. Wilderness crabs teleport), *High* (100,000+, e.g. teleport
  tablets, sharks). Boundaries in Settings.
- Flips also: **Min profit/ea**, **Buy status** (*at low now* = bid right away / *needs a dip* = lowball),
  **Items I hold** (tagged "holding" from your open Positions, or hidden) and **Risk**.
- Filter values are remembered per tab in this browser; **Reset filters** puts the defaults back.

## Positions layout

Item icons from the Wiki. Open positions are folded to one line (icon · name · qty × buy · listed price · profit
at Quick now · ⏰ when it needs attention); tap a line to open the full card, ▾ to fold it again, "Expand all /
Collapse all" for everything (remembered per device). The tiles above the list jump straight to a position.
"+ Add position" opens the add form (open by default when nothing is open). The header has a "My positions"
button with the open count and how many need attention.

## Several buys of the same item (Positions)

Adding an item you already hold asks whether to **combine** it with the open position (OK) or keep it separate
(Cancel). Combined = total quantity at the **weighted average buy** of the units still held; the separate buys are
listed as lots. Sales recorded earlier keep their own buy price, so realised profit never changes. Positions you
added separately for the same item get a **Combine** button.

## Relist reminders (Positions)

"List at this" / a custom price remembers *when* you listed. After **Settings → suggest a lower sell after** (default
4 h ≈ two checks) without a sale, the position turns orange and shows *"Listed 5h ago, not sold — lower to X?"*: the
next lower suggestion (Hold → Day → Quick), above break-even where possible, with profit and ⏱ estimate, and
**Relist at X** / **Keep** (ask again later). If buyers already pay your price it says so instead. Sort
"Needs attention first" puts these at the top.

## Positions and sync between devices

Positions are stored in your browser (localStorage), separately per browser/device. To use the same
positions on your phone and laptop:

1. Open the pre-filled token page (also linked under OSFS → Settings):
   <https://github.com/settings/personal-access-tokens/new?name=OSFS%20positions%20sync&description=Lets%20the%20OSFS%20site%20sync%20positions%20to%20a%20secret%20gist&expires_in=366&gists=write>
   — name, 1-year expiry and **Gists: Read and write** are already set. Click *Generate token* and copy it.
2. On the first device: OSFS → Settings → paste the token, leave Gist ID empty → *Save & sync now*.
   A secret gist `osfs-positions.json` is created and its ID is filled in.
3. On the other device: paste the same token **and** that Gist ID → *Save & sync now*.

It syncs after every change, when you open the Positions tab and when you switch back to it. If both
devices changed the same position, the latest change wins. Use *Export JSON* now and then as a backup.

## The long-term event log

Each scan detects short dumps/spikes (≥ 6 % by default) in the hourly data of every scanned item and
stores them in `data/events.json` (server) or `data/events.json` on the website (GitHub Pages).
The hourly data only goes back ~15 days, so the log is what makes months of history possible: it keeps
growing as long as the scans run. To get started faster, every item also gets a backfill from the 6 h
data (~90 days, ~400 items per scan, refreshed daily).

- Laptop/server: the log lives in `data/events.json`. Don't delete it.
- GitHub Pages: each hourly run continues from the `events.json` on the live site; once a week the log
  is also committed to the repo as `history/events.json` (backup). If the site is ever lost, the next run
  continues from that backup. The last 15 days (hourly) and 90 days (6 h) can always be rebuilt from the API.

## Chart.js

Chart.js 4.4.1 (MIT licence) is bundled in `static/chart.umd.min.js`, so the page works without a CDN.
If that file is missing, the page falls back to cdnjs.

## Test without internet

```bash
OSRS_MOCK=1 uvicorn app:app --port 8080
```

## Run it 24/7 without your PC: Oracle Cloud Always Free + Tailscale

Your laptop can stay off; the app runs on a free Oracle Cloud VM and only your own devices can reach it
(through Tailscale; no public port is opened).

1. **Oracle account** – sign up at <https://www.oracle.com/cloud/free/> (card is only for verification).
   Pick a home region close to you (e.g. Amsterdam or Frankfurt); you can't change it later.
2. **Create the VM** – Compute → Instances → Create instance:
   - Image: **Canonical Ubuntu 24.04**
   - Shape: **Ampere → VM.Standard.A1.Flex, 1 OCPU, 6 GB** (Always Free). If it says "out of capacity",
     try another availability domain or use **VM.Standard.E2.1.Micro** (1 GB; the script adds swap —
     set `POOL_SIZE=500` in `config.env` on such a small VM).
   - SSH keys: **Generate a key pair for me** → **download the private key** (e.g. to `C:\Keys\oracle.key`).
   - Create, then copy the **Public IP address** from the instance page.
3. **Tailscale auth key** – <https://login.tailscale.com/admin/settings/keys> → *Generate auth key*
   (one-off, not ephemeral). Also install Tailscale on your phone and sign in with the same account.
4. **Deploy from this folder** (Windows PowerShell):
   ```powershell
   cd C:\Tools\osrs-flipper
   powershell -ExecutionPolicy Bypass -File .\deploy-oracle.ps1 -Ip <PUBLIC_IP> -KeyPath C:\Keys\oracle.key -TailscaleAuthKey tskey-auth-XXXX
   ```
5. Open **http://osfs:8080** on your phone (Tailscale on). Add it to your home screen.
6. Stop the laptop copy: `.\install-autostart.ps1 -Remove`

**Updating later:** change files here, then run the same command without `-TailscaleAuthKey`.
**On the server:** logs `sudo journalctl -u osfs -f`, restart `sudo systemctl restart osfs`,
settings `/opt/osfs/config.env` (overwritten by the next deploy — edit `config.env` here instead).

## Free hosting without a server or credit card: GitHub Pages + GitHub Actions

The same page also works as a static website. GitHub Actions runs the scan every hour and publishes
the result on GitHub Pages; live data (Active flips, prices, charts) is fetched by your browser
straight from the Wiki API. Free, no card, works on your phone anywhere.

1. Create a free account on <https://github.com> and a **new public repository**, e.g. `osfs`
   (GitHub Pages is only free for public repos; the site contains market data only, nothing personal).
2. Upload this folder's contents to the repo **except** `.venv` and `data`
   (on the repo page: *Add file → Upload files*, drag the files and folders in, *Commit changes*).
   Then add the workflow: *Add file → Create new file*, name it **`.github/workflows/osfs.yml`**
   (typing the `/` creates the folders), paste the contents of `deploy\github-actions-osfs.yml`, *Commit changes*.
3. Repo **Settings → Pages → Source: GitHub Actions**.
4. Repo **Settings → Secrets and variables → Actions → Variables**: add `OSRS_USER_AGENT`
   (e.g. `osfs personal - contact: your-discord#0000`). Optional: `POOL_SIZE` (0 = all eligible items).
5. **Actions** tab → enable workflows if asked → *OSFS scan + deploy* → **Run workflow**.
   After ~5–10 minutes the site is live at `https://<your-github-name>.github.io/osfs/`.

Notes: the scan runs hourly (GitHub may start it a few minutes late). The "Rescan now" button is hidden in
this mode; use *Actions → Run workflow* instead. A weekly keep-alive commit stops GitHub from pausing the
schedule; the same weekly job also backs up the event log to `history/events.json`. To update the site,
upload changed files again (or push with git).
