# flightlog

An ADS-B logger and route-enrichment sidecar for the **Overhead Live** Tronbyt
app (`apps/flightlog_overhead/` in this repo).

The two are a pair: the app renders what this service resolves. Change the JSON
contract in one and the other needs the matching change, which is why they live
in the same repository.

## Why this exists

Raw ADS-B broadcasts position, callsign, altitude and speed — but **not** the
flight's origin and destination. That route data was the only thing the
Flightradar24 API was really selling, and FR24 bills 8 credits *per returned
flight*. Polling a 27nm ring around ATL, which routinely holds 50 aircraft,
burns roughly 691,000 credits/day — the $9/month plan lasts about an hour.

The free callsign→route databases are static schedule snapshots, and recycled
flight numbers make them stale. Measured against observed vertical profiles near
ATL, adsbdb gets the route right about 75% of the time; the misses are
confident-sounding nonsense like a 757 descending through 2,800ft over Atlanta
labelled JFK→PBI.

Logging over time fixes the part that matters. An aircraft's own vertical
profile tells you which end of its route you are sitting under: a sustained
descent inside the local ring means it landed *here*, whatever a schedule
database claims. flightlog uses that to correct the near end of every route, and
caches the far end so each callsign is looked up once rather than every render.

## What it does

- Polls a free, keyless ADS-B feed ([adsb.fi](https://adsb.fi/), falling back to adsb.lol)
- Logs every airborne sighting to SQLite
- Groups sightings into **passes** — one airframe crossing the local airspace
- Infers each pass's phase (`arriving` / `departing` / `overflight` / `local`)
  by comparing altitude against distance across the pass — closing while
  descending means it landed here
- Resolves routes, preferring OpenSky's *observed* flights over adsbdb's
  *scheduled* ones, then overrides the local end with what it actually watched
- Serves it all over a tiny JSON API

## Where to run it

The Tronbyt server for this project runs on Fly.io
(`tronbyt-bwhite1772.fly.dev`), and **Fly cannot reach a service on a home
LAN**. Running flightlog on the Mac therefore only works for local `pixlet`
development, not for the live display.

For the display, deploy it as a second Fly app in the same organization. Both
then sit on Fly's private 6PN network, so the server reaches it at
`http://flightlog-bwhite1772.internal:8470` and nothing is exposed to the internet — note
`fly.toml` deliberately declares no `[[services]]` and allocates no public IP.

### Deploy to Fly

```sh
cd services/flightlog
fly auth login
fly apps create flightlog-bwhite1772
fly volumes create flightlog_data --size 1 --region atl
fly deploy
```

Confirm it is up (6PN is not reachable from a laptop, so check the logs):

```sh
fly logs -a flightlog-bwhite1772
```

Because 6PN is IPv6-only, the service binds `::` dual-stack. An IPv4-only
listener would be invisible at `flightlog-bwhite1772.internal`.

`auto_stop_machines` is off on purpose. This is a poller, not a request-driven
service — scaling to zero would stop it logging, which is the entire point. One
`shared-cpu-1x`/256mb machine running continuously is a small but nonzero
monthly cost.

### Running it locally (development)

Standard library only — no `pip install`, any Python 3.9+:

```sh
cd services/flightlog
python3 flightlog.py
```

A `launchd` plist (`com.bwhite.flightlog.plist`) is included for keeping a local
copy alive on macOS, which is useful for `pixlet render` against a real sidecar.

Configure entirely by environment variable:

| Variable | Default | Meaning |
|---|---|---|
| `FLIGHTLOG_LAT` / `FLIGHTLOG_LON` | `33.733695` / `-84.342482` | Home position |
| `FLIGHTLOG_RADIUS_NM` | `27` | Ring polled and logged (~50km) |
| `FLIGHTLOG_DISPLAY_MI` | `2` | Default "overhead" radius for `/recent`, statute miles |
| `FLIGHTLOG_DISPLAY_WINDOW_SEC` | `60` | Default look-back window for `/recent` |
| `FLIGHTLOG_PORT` | `8470` | HTTP listen port |
| `FLIGHTLOG_BIND` | `::` | Listen address; dual-stack by default |
| `FLIGHTLOG_DB` | `./flightlog.db` | SQLite path |
| `FLIGHTLOG_POLL_SEC` | `30` | Feed poll interval |
| `FLIGHTLOG_HOME_ICAO` / `_IATA` | `KATL` / `ATL` | Airport used for route correction |
| `FLIGHTLOG_TZ` | `America/New_York` | Time zone whose midnight starts "today" for facts |
| `FLIGHTLOG_RETAIN_DAYS` | `30` | Sighting retention window |
| `OPENSKY_CLIENT_ID` / `_SECRET` | unset | Optional; enables observed routes |
| `FLIGHTLOG_HOME_MAINLINE_ICAO` / `_IATA` | `DAL` / `DL` | Mainline that owns the home airport, for ambiguous regionals |
| `OPENSKY_DAILY_MAX` | `2000` | Hard cap on lookups/day before degrading to adsbdb |

### OpenSky credentials (optional but recommended)

Without them flightlog still works — it falls back to adsbdb plus local
correction. With them, routes come from what aircraft were *observed* doing.

1. Register at <https://opensky-network.org/>
2. [Account page](https://opensky-network.org/my-opensky/account) → create an API client
3. The secret is **not** shown in the browser; it downloads as a JSON file with
   `clientId` and `clientSecret` keys. Save it before closing the tab.
4. Set them as secrets (not `[env]` in `fly.toml`, which is committed):

```sh
fly secrets set OPENSKY_CLIENT_ID=your-client-id \
  OPENSKY_CLIENT_SECRET=your-client-secret -a flightlog-bwhite1772
```

Free registered tier is 4,000 credits/day. Since this project exists because an
API quota got burned through, usage is bounded three ways: lookups are only made
for aircraft that come within `DISPLAY_MI * 1.5` (the wide ring is logged, not
shown), results are cached by callsign, and `OPENSKY_DAILY_MAX` (default 2,000)
hard-stops lookups for the day and degrades to adsbdb rather than failing.
`/health` reports `opensky_lookups_today` so the real rate is observable.

Two quirks worth knowing, both handled in `OpenSky.route_for`:

- **The query window may not span more than two UTC days.** A longer range
  returns `400 "You can only query across 2 partitions (days)"`, and an `end`
  timestamp in the future counts against it. The lookback is therefore 23h.
- **Departure airports are inferred from where coverage begins**, so a field
  with thin low-altitude reception yields a nearby FAA identifier (`3GE7`)
  instead of the real ICAO code. Since an aircraft departs from wherever it last
  landed, the previous leg's arrival airport is used instead when that happens.
  This is what turns a reported `3GE7 > KATL` into the correct `BQK > ATL`.

### Regional operators and mainline branding

Regional carriers fly under their own callsign but sell the seat as the mainline
brand: `EDV4937` is Endeavor metal, but the passenger booked Delta 4937. adsbdb
only ever reports the *operating* carrier (`9E`, `OO`, `RW`), so `/overhead` and
`/recent` map the wholly-owned regionals back to their mainline:

| Operator | Shown as | Logo |
|---|---|---|
| EDV Endeavor Air | `DL…` | DL |
| ENY Envoy Air | `AA…` | AA |
| JIA PSA Airlines | `AA…` | AA |
| PDT Piedmont Airlines | `AA…` | AA |
| QXE Horizon Air | `AS…` | AS |

Those five are wholly owned, so they have exactly one possible answer.

SkyWest (`SKW`), Republic (`RPA`), Mesa (`ASH`) and GoJet (`GJS`) fly for several
mainlines at once — SkyWest alone flies for Delta, United, American and Alaska —
so the callsign cannot say which brand sold the seat. They are resolved a
different way: **only when we watched the aircraft arrive at or depart from the
home airport**, in which case it is mapped to `FLIGHTLOG_HOME_MAINLINE_ICAO`
(default `DAL`). A hub is dominated by its own carrier, and a regional serving it
is nearly always feeding that carrier.

Overflights are never mapped, because they belong to somebody else's hub. This
log shows why the distinction matters:

```
SKW3961  ATW >ATL  arriving    -> DL3961    (Delta Connection)
SKW4107  MSP >ATL  arriving    -> DL4107    (MSP is a Delta hub)
SKW5009  DFW >BRO  overflight  -> OO5009    (American Eagle, just passing)
```

This is a heuristic and will be wrong for a competitor's regional flight routed
through the hub — `RPA` is the shakiest, since Republic flies for American and
United into ATL as well. Drop any operator from `AMBIGUOUS_REGIONALS` to leave it
unmapped.

The stored history keeps the truth. `callsign` and `airline` in the API are the
rebranded values; `icao_callsign` is the rebranded callsign in
ICAO form, and `operator_callsign` and `operator_airline` carry what actually
flew, and the `passes` table records only the latter. The mapping is therefore a
presentation layer that can change without rewriting the log.

### IATA codes

Flights and airports are shown with IATA codes (`DL4937`, `LIR`). The flight
number comes from FR24's answer when there is one. Otherwise it is the airline's
IATA code plus the callsign's digits, which is usually right, but some airlines
use callsigns that differ from the flight number (`BAW22K`). Private aircraft and
airlines with no IATA code keep their callsign.

Airports are translated with `airports.json`, built from OurAirports by
`update_airports.py`. Airports with no IATA code keep their ICAO or local code.
Older rows holding ICAO codes are converted at startup. None of this makes any
extra API calls.

### Keeping it up

The Starlark app **cannot** catch a refused connection (`http.get` raises and
Starlark has no exception handling), so if flightlog is down while the app is
pointed at it, the app errors and Tronbyt holds the previous frame.

On Fly this is handled by the machine restart policy plus
`min_machines_running = 1`. Locally, use the included `launchd` plist, which
sets `KeepAlive`. If flightlog will be down for a while, clear the app's
**Flightlog URL** field and it falls back to querying the public feeds directly.

## API

```sh
curl localhost:8470/health
curl "localhost:8470/recent?within_mi=2&since_sec=60"
curl localhost:8470/overhead
curl "localhost:8470/top?within_mi=2&since_hours=6&limit=4"
curl localhost:8470/stats
```

`/recent` is what the display uses: every aircraft that came within `within_mi`
during the last `since_sec`, closest first, then any due to arrive within
`lead_sec` (default 90, 0 for none). It keys on **closest approach inside
the window**, not current position — an aircraft that passed directly overhead
40 seconds ago is exactly what this is for, even though it is now miles away.

### Why the polled ring is much wider than the display ring

The feed is polled at 27nm but the display asks for 2 miles. That is deliberate.
Resolving a route costs an HTTP round trip, and measured from this log an
airliner crosses a 2-mile ring in about **58 seconds** — far too little time to
look one up on arrival. Seeing it 20 miles out means the route is already
resolved and cached by the time it is overhead. It is one feed request either
way, so the wide ring is free, and it is what populates the history.

For the same reason `FLIGHTLOG_POLL_SEC` defaults to 15: at 30s a ~58s crossing
yields only one or two samples and a fast aircraft can slip through entirely.

`/overhead` returns the nearest airborne aircraft, route-corrected:

```json
{
  "callsign": "AA2578", "icao_callsign": "AAL2578", "type": "B738", "reg": "N301NW",
  "origin": "ATL", "destination": "SAN", "airline": "AA",
  "route_source": "adsbdb+observed", "confidence": 0.95,
  "phase": "departing", "alt_ft": 7200, "gs_kt": 292,
  "vert_rate": 2624, "dst_nm": 3.383, "age_sec": 17
}
```

`route_source` tells you how much to trust it:

| Value | Meaning |
|---|---|
| `opensky` | Observed flight history — both ends trustworthy |
| `opensky+adsbdb` | Route observed; airline code filled in from adsbdb |
| `adsbdb` | Scheduled route only — the far end may be stale |
| `…+observed` | Local end corrected from the aircraft's own track |

The distinction matters. Local correction can only fix the end you can watch; a
route reading `adsbdb` alone has an unverified far end. A real example: adsbdb
reported `EDV4686` as `LGA>CHS` when the aircraft had in fact flown `BQK>ATL`.
Observing the descent corrects the destination to ATL, but nothing visible from
Atlanta can refute an origin 230 miles away — only OpenSky fixes that half.

### Facts

Each flight in `/recent` carries short `facts` for the display's bottom line,
which rotates through them. They are listed most interesting first, because a
display with several flights to show only has time for the first one or two:

1. `1st B789 logged` / `1st B789 in 5d` - a type never logged overhead, or not
   for at least 3 days
2. `2nd visit today` - the same airframe back again
3. `100th DL today` - every 25th flight by one airline
4. `4th from DFW` and `7th UA today` - today's counts for the origin and the
   airline, lower first
5. `12th B738 today` - today's count for the type

Only passes inside the request's `within_mi` count, and "today" starts at
midnight in `FLIGHTLOG_TZ`. Airlines are counted under the brand shown on the
display, so Endeavor counts as Delta. Inbound flights are numbered as if they
will arrive. Facts read only the local log and cost no FR24 credits.

`/top` is what the Overhead Stats app uses: the top routes, airlines and
aircraft types among passes that came within `within_mi` during the last
`since_hours` (default 6).

`/stats` exposes the history the log accumulates — passes today/week/total,
distinct airframes, closest approach, top types and airlines, and one-off
aircraft seen exactly once. That is the raw material for further display apps.

## Connecting the app

Set **Flightlog URL** in the `overhead_flights` app config. The app renders
inside the Tronbyt server, so the URL must be reachable *from there*:

- Server on Fly, flightlog on Fly (same org) → `http://flightlog-bwhite1772.internal:8470`
- Both local, no container → `http://localhost:8470`
- Local `pixlet render` against a local sidecar → `http://localhost:8470`

A LAN address such as `192.168.x.x` works only if the server is also on that
LAN. It will never work from Fly.

Leave it blank and the app queries the public feeds directly, with no route
correction — a good way to confirm the display works before adding the sidecar.

## Schema notes

`sightings` is the bulky table and is pruned to `FLIGHTLOG_RETAIN_DAYS`.
`passes`, `routes` and `aircraft` are small and kept indefinitely — `passes` is
the history worth keeping, roughly one row per aircraft per crossing.
