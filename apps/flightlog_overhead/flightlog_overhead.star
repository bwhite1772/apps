load("http.star", "http")
load("images/5X.png", LOGO_5X = "file")
load("images/AA.png", LOGO_AA = "file")
load("images/AC.png", LOGO_AC = "file")
load("images/AF.png", LOGO_AF = "file")
load("images/AM.png", LOGO_AM = "file")
load("images/AS.png", LOGO_AS = "file")
load("images/B6.png", LOGO_B6 = "file")
load("images/BA.png", LOGO_BA = "file")
load("images/BR.png", LOGO_BR = "file")
load("images/CM.png", LOGO_CM = "file")
load("images/DL.png", LOGO_DL = "file")
load("images/EJA.png", LOGO_EJA = "file")
load("images/ET.png", LOGO_ET = "file")
load("images/EY.png", LOGO_EY = "file")
load("images/F9.png", LOGO_F9 = "file")
load("images/FX.png", LOGO_FX = "file")
load("images/G4.png", LOGO_G4 = "file")
load("images/IB.png", LOGO_IB = "file")
load("images/KE.png", LOGO_KE = "file")
load("images/KL.png", LOGO_KL = "file")
load("images/LA.png", LOGO_LA = "file")
load("images/LH.png", LOGO_LH = "file")
load("images/LXJ.png", LOGO_LXJ = "file")
load("images/QR.png", LOGO_QR = "file")
load("images/SK.png", LOGO_SK = "file")
load("images/SY.png", LOGO_SY = "file")
load("images/TK.png", LOGO_TK = "file")
load("images/UA.png", LOGO_UA = "file")
load("images/VS.png", LOGO_VS = "file")
load("images/WN.png", LOGO_WN = "file")
load("images/WS.png", LOGO_WS = "file")
load("images/XP.png", LOGO_XP = "file")
load("images/Y4.png", LOGO_Y4 = "file")
load("render.star", "render")
load("schema.star", "schema")

# Airline logos keyed by IATA code, or by callsign prefix for operators without
# one: 16x16 art stored at 32x32. To add one, put a
# PNG in images/ (and in flightlog_stats/images/), then load and list it here.
# Symbols work best; wide wordmarks are unreadable at this size.
# LATAM and Volaris each fly under several codes, and NetJets (1I) is not always
# reported with one.
LOCAL_LOGOS = {
    "1I": LOGO_EJA,
    "5X": LOGO_5X,
    "AA": LOGO_AA,
    "AC": LOGO_AC,
    "AF": LOGO_AF,
    "AM": LOGO_AM,
    "AS": LOGO_AS,
    "B6": LOGO_B6,
    "BA": LOGO_BA,
    "BR": LOGO_BR,
    "CM": LOGO_CM,
    "DL": LOGO_DL,
    "EJA": LOGO_EJA,
    "ET": LOGO_ET,
    "EY": LOGO_EY,
    "F9": LOGO_F9,
    "FX": LOGO_FX,
    "G4": LOGO_G4,
    "IB": LOGO_IB,
    "JJ": LOGO_LA,
    "KE": LOGO_KE,
    "KL": LOGO_KL,
    "LA": LOGO_LA,
    "LH": LOGO_LH,
    "LP": LOGO_LA,
    "LXJ": LOGO_LXJ,
    "N3": LOGO_Y4,
    "Q6": LOGO_Y4,
    "QR": LOGO_QR,
    "SK": LOGO_SK,
    "SY": LOGO_SY,
    "TK": LOGO_TK,
    "UA": LOGO_UA,
    "VS": LOGO_VS,
    "WN": LOGO_WN,
    "WS": LOGO_WS,
    "XP": LOGO_XP,
    "Y4": LOGO_Y4,
}

# The ADS-B feeds report the ICAO callsign (e.g. "FFT1234"), so the airline
# code parsed from it is a 3-letter ICAO code rather than the 2-letter IATA
# code our logos/remote lookup are keyed by. adsbdb resolves this for us on
# the route lookup, so this map is only a fallback for when it has no record.
ICAO_TO_IATA = {
    "AAL": "AA",
    "AAY": "G4",
    "ACA": "AC",
    "AFR": "AF",
    "AMX": "AM",
    "ASA": "AS",
    "BAW": "BA",
    "CMP": "CM",
    "DAL": "DL",
    "DLH": "LH",
    "ETD": "EY",
    "ETH": "ET",
    "EVA": "BR",
    "FDX": "FX",
    "FFT": "F9",
    "IBE": "IB",
    "JBU": "B6",
    "KAL": "KE",
    "LAN": "LA",
    "LPE": "LP",
    "QTR": "QR",
    "SAS": "SK",
    "SCX": "SY",
    "SWA": "WN",
    "TAM": "JJ",
    "THY": "TK",
    "UAL": "UA",
    "UPS": "5X",
    "VIR": "VS",
    "VOC": "Q6",
    "VOI": "Y4",
    "VOS": "N3",
    "VXP": "XP",
    "WJA": "WS",
}

# Free, keyless ADS-B position feeds. Both are community-run aggregators that
# serve the same JSON schema, differing only in the top-level array key, so the
# fallback costs us nothing but a second URL.
ADSB_FEEDS = [
    ("https://api.adsb.lol/v2/lat/%s/lon/%s/dist/%s", "ac"),
    ("https://opendata.adsb.fi/api/v2/lat/%s/lon/%s/dist/%s", "aircraft"),
]

# Free, keyless callsign -> route/airline database. Raw ADS-B does not carry
# origin/destination, so this is what replaces FR24's route data.
ADSBDB_BASE = "https://api.adsbdb.com/v0/callsign"
LOGO_BASE = "https://pics.avs.io/32/32"

# Optional flightlog sidecar (services/flightlog in this repo). When
# configured it answers everything in one request, and its routes are corrected
# against the aircraft's observed vertical profile rather than trusting a
# schedule database that recycled flight numbers have made stale.
SIDECAR_TTL = 15

# Several flights share CYCLE_FRAMES * FRAME_DELAY_MS ms of screen time equally.
FRAME_DELAY_MS = 100
CYCLE_FRAMES = 120

# The bottom line rotates through facts about the flight, then its altitude.
# A lone flight shows them all, at Pixlet's default 50ms a frame. When several
# share the screen, each shows only as many as can stay up long enough to read.
LINE_FRAMES = 40
MIN_CYCLE_LINE_FRAMES = 15

# A 2-mile, 60-second window realistically holds one or two aircraft, but the
# radius is configurable and a loose one can return a dozen. Cap the cycle so it
# fits inside an app's dwell time - anything past that would never be seen, and
# the flights are ordered closest-first so the cap drops the least interesting.
MAX_FLIGHTS = 4

DEFAULT_DISPLAY_MI = "2"
DEFAULT_WINDOW_SEC = "60"
DEFAULT_INBOUND_SEC = "90"

# These feeds are donated community infrastructure, so poll politely. A
# callsign's route is static for the day, so cache it far longer.
POSITION_TTL = 30
ROUTE_TTL = 86400

# Skip aircraft on the ground or still on the takeoff roll. At a hub like ATL
# roughly half of everything in range is taxiing and is not "overhead".
MIN_ALT_FT = 500

KM_PER_NM = 1.852
STATUTE_MI_PER_NM = 1.15078

def get_schema():
    return schema.Schema(
        version = "1",
        fields = [
            schema.Text(
                id = "lat",
                name = "Latitude",
                desc = "Your location latitude (e.g. 41.8781)",
                icon = "mapPin",
                default = "",
            ),
            schema.Text(
                id = "lon",
                name = "Longitude",
                desc = "Your location longitude (e.g. -87.6298)",
                icon = "mapPin",
                default = "",
            ),
            schema.Text(
                id = "radius",
                name = "Search Radius (km)",
                desc = "How far to look for aircraft overhead (default: 50)",
                icon = "plane",
                default = "50",
            ),
            schema.Text(
                id = "sidecar_url",
                name = "Flightlog URL (optional)",
                desc = "e.g. http://flightlog-bwhite1772.internal:8470 - gives corrected routes and recent-pass history. Leave blank to query the public feeds directly.",
                icon = "database",
                default = "",
            ),
            schema.Text(
                id = "display_mi",
                name = "Overhead radius (miles)",
                desc = "Only show aircraft that came this close (default: 2)",
                icon = "crosshairs",
                default = DEFAULT_DISPLAY_MI,
            ),
            schema.Text(
                id = "window_sec",
                name = "Look-back window (seconds)",
                desc = "Show anything that passed within the radius this recently (default: 60)",
                icon = "clock",
                default = DEFAULT_WINDOW_SEC,
            ),
            schema.Text(
                id = "inbound_sec",
                name = "Inbound window (seconds)",
                desc = "Also show aircraft due overhead within this many seconds; 0 turns this off (default: 90). Needs the Flightlog URL.",
                icon = "planeArrival",
                default = DEFAULT_INBOUND_SEC,
            ),
        ],
    )

def fetch_recent_from_sidecar(base_url, within_mi, window_sec, inbound_sec):
    if base_url.endswith("/"):
        base_url = base_url[:-1]

    url = "%s/recent?within_mi=%s&since_sec=%s&lead_sec=%s" % (base_url, within_mi, window_sec, inbound_sec)
    rep = http.get(url, ttl_seconds = SIDECAR_TTL)
    if rep.status_code != 200:
        print("flightlog unreachable: HTTP %d" % rep.status_code)
        return []

    return (rep.json() or {}).get("flights") or []

def render_flight_list(flights):
    """One flight renders as-is; several cycle, a few seconds each."""
    flights = flights[:MAX_FLIGHTS]

    if len(flights) == 1:
        f = flights[0]
        return render.Root(child = flight_widget(
            flight_num = f.get("callsign") or f.get("reg") or "???",
            orig = f.get("origin") or "???",
            dest = f.get("destination") or "???",
            aircraft_type = f.get("type") or "???",
            alt_ft = int(f.get("alt_ft") or 0),
            gspeed = int(f.get("gs_kt") or 0),
            iata = f.get("airline") or "",
            inbound = f.get("inbound") or False,
            facts = f.get("facts") or [],
        ))

    flight_frames = CYCLE_FRAMES // len(flights)
    max_facts = flight_frames // MIN_CYCLE_LINE_FRAMES - 1

    frames = []
    for f in flights:
        args = dict(
            flight_num = f.get("callsign") or f.get("reg") or "???",
            orig = f.get("origin") or "???",
            dest = f.get("destination") or "???",
            aircraft_type = f.get("type") or "???",
            alt_ft = int(f.get("alt_ft") or 0),
            gspeed = int(f.get("gs_kt") or 0),
            iata = f.get("airline") or "",
            scroll = False,
            inbound = f.get("inbound") or False,
        )
        facts = (f.get("facts") or [])[:max_facts]
        widgets = [flight_widget(bottom_fact = fact, **args) for fact in facts]
        widgets.append(flight_widget(**args))

        # Animation advances one child per frame, so holding a flight on screen
        # means repeating it for as many frames as the dwell is worth.
        for i in range(flight_frames):
            frames.append(widgets[i * len(widgets) // flight_frames])

    return render.Root(
        delay = FRAME_DELAY_MS,
        child = render.Animation(children = frames),
    )

def fetch_positions(lat_str, lon_str, radius_nm):
    for url_fmt, key in ADSB_FEEDS:
        url = url_fmt % (lat_str, lon_str, radius_nm)
        rep = http.get(url, ttl_seconds = POSITION_TTL)
        if rep.status_code == 200:
            return (rep.json().get(key) or [], None)
        print("adsb feed %s failed: HTTP %d" % (url, rep.status_code))
    return ([], "no feed")

def fetch_route(callsign):
    # Returns (origin, dest, airline, flight number), all IATA; any may be "" if adsbdb
    # has no record for this callsign (common for GA and repositioning flights).
    if not callsign:
        return ("", "", "", "")

    rep = http.get("%s/%s" % (ADSBDB_BASE, callsign), ttl_seconds = ROUTE_TTL)
    if rep.status_code != 200:
        return ("", "", "", "")

    route = (rep.json().get("response") or {}).get("flightroute")
    if not route:
        return ("", "", "", "")

    origin = (route.get("origin") or {}).get("iata_code") or ""
    dest = (route.get("destination") or {}).get("iata_code") or ""
    airline = (route.get("airline") or {}).get("iata") or ""
    return (origin, dest, airline, route.get("callsign_iata") or "")

def fmt_alt(alt_ft):
    if alt_ft >= 1000:
        k = alt_ft // 1000
        r = (alt_ft % 1000) // 100
        if r > 0:
            return "%d,%d00ft" % (k, r)
        return "%d,000ft" % k
    return "%dft" % alt_ft

def icao_from_callsign(callsign):
    code = ""
    for c in callsign.elems():
        if c >= "0" and c <= "9":
            break
        code = code + c
    return code

def resolve_iata(flight_field, callsign_field):
    # IATA flight designators are always a 2-character airline code (which
    # may include a digit, e.g. "F9", "B6") followed by the flight number,
    # so the airline code is just the first 2 characters - unlike ICAO
    # callsigns (3 letters + digits), which need the ICAO_TO_IATA map.
    if flight_field and len(flight_field) >= 2:
        return flight_field[0:2]
    if callsign_field:
        icao = icao_from_callsign(callsign_field)
        return ICAO_TO_IATA.get(icao, icao)
    return ""

def iata_flight(callsign):
    """DAL1234 -> DL1234, for airlines in ICAO_TO_IATA; others are unchanged."""
    icao = icao_from_callsign(callsign)
    return ICAO_TO_IATA.get(icao, icao) + callsign[len(icao):]

def fetch_logo(iata_code):
    if not iata_code:
        return None
    if iata_code in LOCAL_LOGOS:
        return LOCAL_LOGOS[iata_code].readall()
    rep = http.get("%s/%s.png" % (LOGO_BASE, iata_code), ttl_seconds = 86400)
    if rep.status_code != 200:
        return None
    return rep.body()

def main(config):
    sidecar_url = (config.get("sidecar_url") or "").strip()
    display_mi = (config.get("display_mi") or DEFAULT_DISPLAY_MI).strip()
    window_sec = (config.get("window_sec") or DEFAULT_WINDOW_SEC).strip()
    inbound_sec = (config.get("inbound_sec") or DEFAULT_INBOUND_SEC).strip()

    if sidecar_url:
        flights = fetch_recent_from_sidecar(sidecar_url, display_mi, window_sec, inbound_sec)
        print("flightlog: %d flight(s) within %s mi in the last %s s" %
              (len(flights), display_mi, window_sec))
        if flights:
            return render_flight_list(flights)

        # Nothing came overhead in the window. That is the normal case for a
        # tight radius, not an error, so skip the render rather than falling
        # back to the wide-area feed and showing a distant aircraft instead.
        #
        # Note this cannot catch a refused connection: http.get raises on dial
        # failure and Starlark has no exception handling, so a sidecar that is
        # down surfaces as an app error and Tronbyt holds the previous frame.
        # Run it supervised, or clear this field to go back to direct feeds.
        return []

    lat_str = (config.get("lat") or "").strip()
    lon_str = (config.get("lon") or "").strip()
    radius_str = (config.get("radius") or "50").strip()

    if not lat_str or not lon_str:
        return error_screen("setup needed")

    # The feeds take a radius in nautical miles; the config stays in km so an
    # existing saved setting keeps meaning the same distance it always did.
    radius_km = float(radius_str) if radius_str else 50.0
    radius_nm = int(radius_km / KM_PER_NM + 0.5)
    if radius_nm < 1:
        radius_nm = 1

    flights, err = fetch_positions(lat_str, lon_str, str(radius_nm))
    if err:
        return error_screen(err)

    # Both feeds already return dst (great-circle nm from the query point), so
    # we no longer approximate distance from raw lat/lon degrees - that old
    # euclidean math understated east/west distance at this latitude.
    #
    # Without the sidecar there is no history to look back over, so "recently
    # overhead" collapses to "overhead right now" within the same radius.
    overhead_nm = float(display_mi) / STATUTE_MI_PER_NM

    best = None
    for f in flights:
        alt = f.get("alt_baro")
        if alt == None or alt == "ground":
            continue
        if alt < MIN_ALT_FT:
            continue
        dst = f.get("dst")
        if dst == None or dst > overhead_nm:
            continue
        if best == None or dst < best.get("dst"):
            best = f

    print("adsb ok: %d in range, nearest airborne %s" % (
        len(flights),
        (best.get("flight") or "").strip() if best else "none",
    ))

    if not best:
        return []

    callsign_field = (best.get("flight") or "").strip()
    aircraft_type = best.get("t") or "???"
    alt_ft = int(best.get("alt_baro") or 0)
    gspeed = int(best.get("gs") or 0)

    orig_iata, dest_iata, airline_iata, flight_iata = fetch_route(callsign_field)
    orig = orig_iata or "???"
    dest = dest_iata or "???"

    # adsbdb gives us the airline's IATA code directly, which covers every
    # carrier rather than just the handful in ICAO_TO_IATA.
    iata = airline_iata or resolve_iata("", callsign_field)
    flight_num = flight_iata or iata_flight(callsign_field) or best.get("r") or "???"

    return render_flight(
        flight_num = flight_num,
        orig = orig,
        dest = dest,
        aircraft_type = aircraft_type,
        alt_ft = alt_ft,
        gspeed = gspeed,
        iata = iata,
    )

def render_flight(flight_num, orig, dest, aircraft_type, alt_ft, gspeed, iata):
    return render.Root(
        child = flight_widget(flight_num, orig, dest, aircraft_type, alt_ft, gspeed, iata),
    )

def flight_widget(flight_num, orig, dest, aircraft_type, alt_ft, gspeed, iata, scroll = True, inbound = False, facts = [], bottom_fact = ""):
    if not iata:
        iata = resolve_iata("", flight_num)
    logo_bytes = fetch_logo(iata)

    route = "%s>%s" % (orig, dest)
    alt_label = fmt_alt(alt_ft)
    speed_label = "%dkts" % gspeed

    if logo_bytes:
        logo_widget = render.Image(src = logo_bytes, width = 16, height = 16)
    else:
        logo_widget = render.Box(width = 16, height = 16)

    alt_line = render.Text(content = alt_label, color = "#00FF88", font = "tb-8")
    if bottom_fact:
        # The caller is already animating, so it picks which line to show.
        bottom = fact_line(bottom_fact)
    elif facts:
        bottom = render.Animation(
            children = [
                line
                for line in [fact_line(fact) for fact in facts] + [alt_line]
                for _ in range(LINE_FRAMES)
            ],
        )
    else:
        bottom = alt_line

    # Marquees are animations in their own right, and nesting those inside the
    # Animation used to cycle flights misbehaves, so the multi-flight path asks
    # for plain text. At 36px these strings almost never need to scroll anyway.
    def line(text, color):
        label = render.Text(content = text, color = color, font = "tb-8")
        if not scroll:
            return render.Box(width = 36, height = 8, child = label)
        return render.Marquee(width = 36, child = label)

    return render.Column(
        children = [
            render.Row(
                children = [
                    render.Box(width = 6, height = 16),
                    logo_widget,
                    render.Box(width = 6, height = 16),
                    render.Column(
                        children = [
                            # Amber rather than white when the aircraft has not
                            # arrived yet, so the display is not claiming
                            # something is overhead while it is still inbound.
                            line(flight_num, "#FFAA00" if inbound else "#FFFFFF"),
                            line(route, "#00CCFF"),
                        ],
                    ),
                ],
            ),
            render.Row(
                expanded = True,
                main_align = "space_between",
                children = [
                    render.Text(content = aircraft_type, color = "#6699FF", font = "tb-8"),
                    render.Text(content = speed_label, color = "#FF8844", font = "tb-8"),
                ],
            ),
            bottom,
        ],
    )

def fact_line(fact):
    # Same height as the altitude text it alternates with. The narrow font fits
    # 16 characters across the display, where tb-8 manages about 12.
    return render.Box(
        height = 8,
        child = render.Text(content = fact, color = "#FFDD55", font = "tom-thumb"),
    )

def no_flights_screen():
    return render.Root(
        child = render.Box(
            child = render.Column(
                main_align = "center",
                cross_align = "center",
                children = [
                    render.Text(content = "no flights", color = "#555555", font = "tb-8"),
                    render.Text(content = "overhead", color = "#555555", font = "tb-8"),
                ],
            ),
        ),
    )

def error_screen(msg):
    return render.Root(
        child = render.Column(
            children = [
                render.Text(content = "overhead", color = "#FFFFFF", font = "tb-8"),
                render.Text(content = "flights", color = "#FFFFFF", font = "tb-8"),
                render.Text(content = msg, color = "#FF4444", font = "tb-8"),
            ],
        ),
    )
