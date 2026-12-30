#!/usr/bin/env python3
"""flightlog - a local ADS-B logger and route-enrichment sidecar.

Polls a free community ADS-B feed for aircraft near home, logs every sighting to
SQLite, groups them into passes (one airframe crossing the local airspace), and
resolves each pass to an origin/destination pair.

It exists because raw ADS-B does not broadcast a route. The free callsign->route
databases are static schedule snapshots, and recycled flight numbers make them
badly stale: measured near ATL, only ~2 of 13 lookups named a route that was
physically possible for the aircraft observed. Logging over time fixes that,
because an aircraft's own vertical profile tells us which end of its route we
are sitting under, and that is ground truth no external database can contradict.

Standard library only, so it runs under any python3.9+ with no install step.

Endpoints:
    GET /overhead  - nearest airborne aircraft right now, route-enriched
    GET /top       - top routes, airlines and types overhead in recent hours
    GET /stats     - counts and leaderboards over the logged history
    GET /health    - poller liveness

Configuration is entirely by environment variable; see CONFIG below.
"""

import json
import math
import os
import re
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

HOME_LAT = float(os.environ.get("FLIGHTLOG_LAT", "33.733695"))
HOME_LON = float(os.environ.get("FLIGHTLOG_LON", "-84.342482"))
RADIUS_NM = int(os.environ.get("FLIGHTLOG_RADIUS_NM", "27"))

# The display only cares about aircraft that came genuinely overhead, but we
# keep polling the wide ring above and narrow it here instead of asking the feed
# for a small radius. Resolving a route costs an HTTP round trip, and an
# airliner crosses a 2-mile ring in about a minute - far too little time to look
# one up on arrival. Seeing it 20 miles out means the route is already cached by
# the time it is overhead. One feed request either way.
STATUTE_MI_PER_NM = 1.15078
DISPLAY_MI = float(os.environ.get("FLIGHTLOG_DISPLAY_MI", "2"))
DISPLAY_WINDOW_SEC = int(os.environ.get("FLIGHTLOG_DISPLAY_WINDOW_SEC", "60"))

# How far ahead to announce an aircraft that is still approaching. Together with
# the look-back window this roughly triples how long a given flight is available
# to the display, which matters because the app only gets the screen for a few
# seconds out of every rotation through the other apps.
INBOUND_LEAD_SEC = int(os.environ.get("FLIGHTLOG_INBOUND_LEAD_SEC", "90"))

# Routes are looked up this many times further ahead than aircraft are
# announced, so the answer is cached before anyone sees the flight rather than
# arriving while it is already on screen.
LOOKUP_LEAD_FACTOR = 3
PORT = int(os.environ.get("FLIGHTLOG_PORT", "8470"))

# Default to dual-stack. Fly.io's private 6PN network is IPv6-only, so binding
# IPv4 alone makes the service unreachable at <app>.internal; "::" with
# IPV6_V6ONLY off serves both families and still works on a laptop.
BIND = os.environ.get("FLIGHTLOG_BIND", "::")
DB_PATH = os.environ.get("FLIGHTLOG_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "flightlog.db"))
# Traffic inside the display ring crosses a 2-mile ring in about 58 seconds, so
# a faster poll does catch more samples per pass - but these are donated
# community feeds and 15s sustained got us rate limited. 30s still yields one or
# two samples per crossing, and since the display looks back over a window
# rather than at an instant, that is enough for a pass to be rendered.
POLL_SEC = int(os.environ.get("FLIGHTLOG_POLL_SEC", "30"))

# When a feed rate limits us, stop asking it for a while instead of hammering
# it every poll and making the problem worse.
FEED_BACKOFF_SEC = 900

# The airport we sit under. Used to correct stale route data: if we watched an
# aircraft descend into our airspace, we know where it landed regardless of what
# a schedule database claims.
HOME_ICAO = os.environ.get("FLIGHTLOG_HOME_ICAO", "KATL").upper()
HOME_IATA = os.environ.get("FLIGHTLOG_HOME_IATA", "ATL").upper()

# Decides when "today" starts for the facts shown alongside a flight. The host
# runs in UTC, which would reset the counts in the middle of the evening.
HOME_TZ = ZoneInfo(os.environ.get("FLIGHTLOG_TZ", "America/New_York"))

# An aircraft type is worth announcing again after this many days without one.
RARE_TYPE_DAYS = 3

# Every this many flights by one airline in a day is worth announcing.
AIRLINE_MILESTONE = 25

# Flightradar24, when a token is configured, is the authoritative route source.
# The free databases are kept as fallbacks so an exhausted budget or an outage
# degrades the display rather than blanking it.
#
# The old version of this app queried FR24 directly from the Tronbyt app on
# every render, with a bounding box returning up to 50 aircraft at 8 credits
# each, whether or not anything was overhead. Here the app never talks to FR24
# at all: positions come from the free feeds, and FR24 is asked exactly one
# question - "what is this one callsign's route" - and only for aircraft that
# actually reach the display ring. flight-summary/light costs 1 credit, versus
# 8 for a flight-positions/full record.
FR24_TOKEN = os.environ.get("FR24_TOKEN", "")
FR24_BASE = "https://fr24api.flightradar24.com/api"
# One credit each. 900 x 31 days = 27,900, inside the Explorer plan's 30,000.
FR24_DAILY_MAX = int(os.environ.get("FR24_DAILY_MAX", "900"))

# Explorer allows 10 queries a minute; stay one under it.
FR24_PER_MINUTE = int(os.environ.get("FR24_PER_MINUTE", "9"))

# How far back to look for the flight. Long enough to cover a transatlantic leg
# still in the air, short enough that yesterday's use of the same flight number
# is not also returned - every extra record returned is another credit.
FR24_WINDOW_HOURS = 14

OPENSKY_ID = os.environ.get("OPENSKY_CLIENT_ID", "")
OPENSKY_SECRET = os.environ.get("OPENSKY_CLIENT_SECRET", "")

# The free tier allows 4,000 credits/day and this whole project exists because
# an API quota got burned through, so cap lookups well short of it and degrade
# to adsbdb rather than start failing. Only aircraft that actually reach the
# display ring are worth a lookup; the wide ring is logged, not shown.
OPENSKY_DAILY_MAX = int(os.environ.get("OPENSKY_DAILY_MAX", "2000"))
OPENSKY_LOOKUP_MARGIN = 1.5

# Aircraft below this are on the ground or still on the roll. At a hub roughly
# half of everything in range is taxiing and is not "overhead".
MIN_ALT_FT = 500

# A gap longer than this means the airframe left and came back: a new pass.
PASS_GAP_SEC = 1800

# Sightings are the bulky table; keep a rolling window.
RETAIN_SIGHTING_DAYS = int(os.environ.get("FLIGHTLOG_RETAIN_DAYS", "30"))

# Tried in order. adsb.fi allows 1 request/second; adsb.lol reportedly allows only
# 500 a day without a key, which 30s polling uses up in about four hours.
ADSB_FEEDS = [
    ("https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{nm}", "ac"),
    ("https://api.adsb.lol/v2/lat/{lat}/lon/{lon}/dist/{nm}", "ac"),
]
ADSBDB_BASE = "https://api.adsbdb.com/v0"
OPENSKY_TOKEN_URL = "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
OPENSKY_API = "https://opensky-network.org/api"

USER_AGENT = "flightlog/1.0 (personal pixel display; stdlib urllib)"

# Every airport with both codes, from OurAirports. update_airports.py rebuilds it.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "airports.json")) as _f:
    ICAO_IATA_AIRPORTS = json.load(_f)

# Airline codes for flights whose route source did not supply one. Airlines
# missing here use the code the source gave, or keep their ICAO callsign.
ICAO_IATA_AIRLINES = {
    "AAL": "AA", "AAR": "OZ", "AAY": "G4", "ABX": "GB", "ACA": "AC", "AEA": "UX",
    "AFR": "AF", "AIC": "AI", "AMX": "AM", "ANA": "NH", "ANZ": "NZ", "ARG": "AR",
    "ASA": "AS", "ASH": "YV", "ATN": "8C", "AUA": "OS", "AVA": "AV", "AWI": "ZW",
    "AZU": "AD", "BAW": "BA", "BCS": "QY", "BEL": "SN", "BHS": "UP", "BOX": "3S",
    "BWA": "BW", "CAL": "CI", "CAO": "CA", "CAY": "KX", "CCA": "CA", "CES": "MU",
    "CFG": "DE", "CKK": "CK", "CKS": "K4", "CLX": "CV", "CMP": "CM", "CPA": "CX",
    "CSN": "CZ", "DAL": "DL", "DHK": "D0", "DLH": "LH", "EDV": "9E", "EIN": "EI",
    "ELY": "LY", "ENY": "MQ", "ETD": "EY", "ETH": "ET", "EVA": "BR", "FDX": "FX",
    "FFT": "F9", "FIN": "AY", "FLE": "F8", "GEC": "LH", "GJS": "G7", "GLO": "G3",
    "GTI": "5Y", "HAL": "HA", "IBE": "IB", "ICE": "FI", "ITY": "AZ", "JAL": "JL",
    "JBU": "B6", "JIA": "OH", "JZA": "QK", "KAL": "KE", "KAP": "9K", "KLM": "KL",
    "LAN": "LA", "LOT": "LO", "LPE": "LP", "LRC": "LR", "MSR": "MS", "MXY": "MX",
    "NCA": "KZ", "NKS": "NK", "PAC": "PO", "PDT": "PT", "POE": "PD", "QFA": "QF",
    "QTR": "QR", "QXE": "QX", "RAM": "AT", "RJA": "RJ", "ROU": "RV", "RPA": "YX",
    "SAA": "SA", "SAS": "SK", "SCX": "SY", "SIA": "SQ", "SKW": "OO", "SLI": "5D",
    "SVA": "SV", "SWA": "WN", "SWR": "LX", "TAI": "TA", "TAM": "JJ", "TAP": "TP",
    "THY": "TK", "TSC": "TS", "UAE": "EK", "UAL": "UA", "UCA": "C5", "UPS": "5X",
    "VIR": "VS", "VIV": "VB", "VOC": "Q6", "VOI": "Y4", "VOS": "N3", "VXP": "XP",
    "WJA": "WS",
}

# An IATA flight number: two-character airline code, then up to four digits.
IATA_FLIGHT = re.compile(r"(?=[A-Z0-9]*[A-Z])[A-Z0-9]{2}[0-9]{1,4}[A-Z]?")


# Regional operators fly under their own callsign but sell the seat as the
# mainline brand: EDV4937 is Endeavor metal, but the passenger booked Delta
# 4937. Mapping it back gives a recognisable flight number and, just as
# usefully, the mainline's logo instead of a regional one nobody recognises.
#
# Only wholly-owned regionals are listed, because only they have one possible
# answer. SkyWest (SKW), Republic (RPA), Mesa (ASH) and GoJet (GJS) fly for
# several mainlines at once - SkyWest alone flies for Delta, United, American
# and Alaska - and nothing in the callsign says which. Flight-number ranges are
# sometimes used to guess, but they are carrier-assigned blocks that get
# reshuffled, so those operators are deliberately left as themselves.
#
# The mapping assumes the regional's flight number matches the mainline's,
# which holds for these carriers but is a convention rather than a guarantee.
REGIONAL_TO_MAINLINE = {
    "EDV": ("DAL", "DL"),  # Endeavor Air      -> Delta Connection
    "ENY": ("AAL", "AA"),  # Envoy Air         -> American Eagle
    "JIA": ("AAL", "AA"),  # PSA Airlines      -> American Eagle
    "PDT": ("AAL", "AA"),  # Piedmont Airlines -> American Eagle
    "QXE": ("ASA", "AS"),  # Horizon Air       -> Alaska Horizon
}

# Regionals that fly for several mainlines at once, so the callsign alone does
# not say which brand a given flight was sold under. They can still be resolved
# when the flight is one of ours: a hub is dominated by its own carrier, and a
# regional serving it is almost always feeding that carrier. Observed in this
# log at ATL - SKW3961 ATW>ATL and SKW4107 MSP>ATL are both Delta Connection,
# while SKW5009 DFW>BRO is American Eagle merely passing overhead.
#
# So the mapping is applied only to aircraft we watched arrive or depart, never
# to overflights, which belong to somebody else's hub.
AMBIGUOUS_REGIONALS = ("SKW", "RPA", "ASH", "GJS")

# The mainline that owns the home airport. Wrong for a flight a competitor runs
# through the hub, which is the price of resolving the common case.
HOME_MAINLINE_ICAO = os.environ.get("FLIGHTLOG_HOME_MAINLINE_ICAO", "DAL").upper()
HOME_MAINLINE_IATA = os.environ.get("FLIGHTLOG_HOME_MAINLINE_IATA", "DL").upper()

SERVES_HOME = ("arriving", "departing")


def mainline_identity(callsign, airline_iata, phase=None):
    """Map a regional callsign to its mainline branding.

    Returns (display_callsign, display_airline_iata). Both fall back to the
    originals when the operator is not a regional, or is one whose mainline
    cannot be determined for this particular flight.
    """
    callsign = (callsign or "").strip().upper()
    prefix, number = callsign[:3], callsign[3:]
    if not number:
        return (callsign, airline_iata)

    mapped = REGIONAL_TO_MAINLINE.get(prefix)
    if not mapped and prefix in AMBIGUOUS_REGIONALS and phase in SERVES_HOME:
        mapped = (HOME_MAINLINE_ICAO, HOME_MAINLINE_IATA)
    if not mapped:
        return (callsign, airline_iata)

    mainline_icao, mainline_iata = mapped
    return (mainline_icao + number, mainline_iata)


def is_icao_airport(code):
    """True for a real 4-letter ICAO code, false for FAA identifiers like 3GE7."""
    return len(code or "") == 4 and code.isalpha()


def icao_to_iata_airport(icao):
    """Translate a 4-letter ICAO airport code to a 3-letter IATA code."""
    if not icao:
        return ""
    icao = icao.upper()
    if len(icao) != 4:
        return icao
    if icao in ICAO_IATA_AIRPORTS:
        return ICAO_IATA_AIRPORTS[icao]
    # Small fields without an IATA code: drop the prefix to get the local one.
    # K = contiguous US, C = Canada, P = Alaska/Pacific.
    if icao[0] in ("K", "C") or (icao[0] == "P" and icao[1] == "A"):
        return icao[1:]
    return icao


# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS sightings (
    id         INTEGER PRIMARY KEY,
    hex        TEXT    NOT NULL,
    pass_id    INTEGER NOT NULL,
    callsign   TEXT,
    alt_baro   INTEGER,
    gs         REAL,
    track      REAL,
    baro_rate  INTEGER,
    lat        REAL,
    lon        REAL,
    dst        REAL,
    seen_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sight_pass ON sightings(pass_id);
CREATE INDEX IF NOT EXISTS idx_sight_time ON sightings(seen_at);

CREATE TABLE IF NOT EXISTS passes (
    id          INTEGER PRIMARY KEY,
    hex         TEXT    NOT NULL,
    callsign    TEXT,
    reg         TEXT,
    type        TEXT,
    first_seen  INTEGER NOT NULL,
    last_seen   INTEGER NOT NULL,
    min_dst     REAL,
    min_alt     INTEGER,
    max_alt     INTEGER,
    phase       TEXT,
    origin      TEXT,
    destination TEXT,
    airline     TEXT,
    route_src   TEXT,
    confidence  REAL
);
CREATE INDEX IF NOT EXISTS idx_pass_hex  ON passes(hex, last_seen);
CREATE INDEX IF NOT EXISTS idx_pass_seen ON passes(last_seen);
CREATE INDEX IF NOT EXISTS idx_pass_type ON passes(type, last_seen);

-- Route lookups are expensive and rate-limited, so they are cached by callsign
-- and reused across every future pass that shares it.
CREATE TABLE IF NOT EXISTS routes (
    callsign    TEXT PRIMARY KEY,
    origin      TEXT,
    destination TEXT,
    airline     TEXT,
    source      TEXT,
    updated_at  INTEGER,
    -- When OpenSky was last asked about this callsign, successfully or not.
    -- Without it, any aircraft OpenSky has no record for is re-queried on
    -- every single poll for as long as it stays in range, which exhausts the
    -- daily quota in hours.
    opensky_tried_at INTEGER,
    -- painted_as from FR24: the mainline a regional's flight was sold as.
    brand_icao  TEXT,
    -- The IATA flight number FR24 reported, e.g. DL4937.
    flight_iata TEXT
);

CREATE TABLE IF NOT EXISTS aircraft (
    hex          TEXT PRIMARY KEY,
    reg          TEXT,
    icao_type    TEXT,
    manufacturer TEXT,
    owner        TEXT,
    updated_at   INTEGER
);
"""


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db():
    conn = connect()
    with conn:
        conn.executescript(SCHEMA)
        # Added after the first deployments; older databases lack the column.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(routes)")}
        if "opensky_tried_at" not in cols:
            conn.execute("ALTER TABLE routes ADD COLUMN opensky_tried_at INTEGER")
        if "brand_icao" not in cols:
            conn.execute("ALTER TABLE routes ADD COLUMN brand_icao TEXT")
        if "flight_iata" not in cols:
            conn.execute("ALTER TABLE routes ADD COLUMN flight_iata TEXT")
        # Rows logged before the airport table was complete hold ICAO codes.
        for table in ("passes", "routes"):
            for col in ("origin", "destination"):
                for (code,) in conn.execute(
                        "SELECT DISTINCT %s FROM %s WHERE length(%s)=4"
                        % (col, table, col)).fetchall():
                    iata = icao_to_iata_airport(code)
                    if iata != code:
                        conn.execute("UPDATE %s SET %s=? WHERE %s=?"
                                     % (table, col, col), (iata, code))
    conn.close()


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------


def http_json(url, timeout=20, headers=None, data=None):
    """GET/POST returning parsed JSON, or None on any failure.

    Never raises: the poller must survive a feed going down.
    """
    req = urllib.request.Request(url, data=data)
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Accept", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as exc:
        log("http failed %s: %s" % (url.split("?")[0], exc))
        return None


def log(msg):
    print("[flightlog %s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


# --------------------------------------------------------------------------
# OpenSky (optional) - observed routes rather than scheduled ones
# --------------------------------------------------------------------------


class OpenSky:
    """Thin OAuth2 client. Inert unless credentials are configured."""

    def __init__(self):
        self._token = None
        self._expires = 0
        self._lock = threading.Lock()
        self._day = None
        self._used = 0
        self._blocked_until = 0

    @property
    def enabled(self):
        return bool(OPENSKY_ID and OPENSKY_SECRET)

    def budget(self):
        """Lookups used today and the cap, rolling over at UTC midnight."""
        today = time.strftime("%Y-%m-%d", time.gmtime())
        if today != self._day:
            self._day, self._used = today, 0
        return self._used, OPENSKY_DAILY_MAX

    def _bearer(self):
        with self._lock:
            if self._token and time.time() < self._expires - 60:
                return self._token
            body = urllib.parse.urlencode({
                "grant_type": "client_credentials",
                "client_id": OPENSKY_ID,
                "client_secret": OPENSKY_SECRET,
            }).encode()
            data = http_json(
                OPENSKY_TOKEN_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data=body,
            )
            if not data or "access_token" not in data:
                log("opensky auth failed")
                return None
            self._token = data["access_token"]
            self._expires = time.time() + int(data.get("expires_in", 1800))
            return self._token

    def route_for(self, hex_code, around_ts):
        """Observed (departure, arrival) ICAO pair for an airframe, or None."""
        if not self.enabled:
            return None
        if time.time() < self._blocked_until:
            return None
        used, cap = self.budget()
        if used >= cap:
            return None
        token = self._bearer()
        if not token:
            return None
        self._used += 1
        # OpenSky partitions this endpoint by UTC day and rejects any range
        # touching more than two of them ("your query will naturally spill into
        # the 3rd day"), so the window has to stay inside 24h. An end in the
        # future counts against that too. A day is ample: we only need the leg
        # the aircraft is currently flying.
        end = int(around_ts)
        begin = end - 23 * 3600
        url = "%s/flights/aircraft?icao24=%s&begin=%d&end=%d" % (
            OPENSKY_API, hex_code.lower(), begin, end)

        # Requested directly rather than through http_json so a 429 can be seen
        # and respected. Swallowing it means every caller silently retries,
        # which is how the daily quota gets burned in the first place.
        req = urllib.request.Request(url)
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Authorization", "Bearer %s" % token)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                flights = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                retry_after = exc.headers.get("X-Rate-Limit-Retry-After-Seconds")
                wait = int(retry_after) if (retry_after or "").isdigit() else 3600
                self._blocked_until = time.time() + wait
                log("opensky rate limited, pausing lookups for %.1fh" % (wait / 3600.0))
            else:
                log("opensky lookup failed: HTTP %d" % exc.code)
            return None
        except (urllib.error.URLError, ValueError, OSError) as exc:
            log("opensky lookup failed: %s" % exc)
            return None

        if not flights:
            return None

        # Pick the flight whose window sits closest to when we saw it, but
        # prefer one with both endpoints known: the leg still in progress has a
        # null arrival, while the same leg completed moments later carries the
        # airport we actually want.
        best, best_key = None, None
        for f in flights:
            first = f.get("firstSeen") or 0
            last = f.get("lastSeen") or 0
            if first <= around_ts <= last:
                gap = 0
            else:
                gap = min(abs(around_ts - first), abs(around_ts - last))
            complete = 0 if (f.get("estDepartureAirport") and
                             f.get("estArrivalAirport")) else 1
            key = (gap > 1800, complete, gap)
            if best_key is None or key < best_key:
                best, best_key = f, key
        if not best:
            return None

        dep = best.get("estDepartureAirport") or ""
        arr = best.get("estArrivalAirport") or ""

        # OpenSky infers airports from where coverage starts and stops, so a
        # field with thin low-altitude reception yields a nearby FAA identifier
        # (e.g. "3GE7") instead of the real ICAO code. An aircraft departs from
        # wherever it last landed, so the previous leg's arrival is the better
        # answer when this one is not a proper ICAO code.
        if not is_icao_airport(dep):
            first_seen = best.get("firstSeen") or 0
            prior = [f for f in flights
                     if (f.get("lastSeen") or 0) <= first_seen
                     and is_icao_airport(f.get("estArrivalAirport") or "")]
            if prior:
                prior.sort(key=lambda f: f.get("lastSeen") or 0, reverse=True)
                dep = prior[0]["estArrivalAirport"]

        return (dep, arr)


OPENSKY = OpenSky()


# --------------------------------------------------------------------------
# Feed polling
# --------------------------------------------------------------------------


FEED_BLOCKED_UNTIL = {}


def fetch_positions():
    now = time.time()
    for url_tmpl, key in ADSB_FEEDS:
        if now < FEED_BLOCKED_UNTIL.get(url_tmpl, 0):
            continue
        url = url_tmpl.format(lat=HOME_LAT, lon=HOME_LON, nm=RADIUS_NM)
        req = urllib.request.Request(url)
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data.get(key) or []
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                FEED_BLOCKED_UNTIL[url_tmpl] = now + FEED_BACKOFF_SEC
                log("feed rate limited, backing off %dm: %s"
                    % (FEED_BACKOFF_SEC // 60, url.split("/lat/")[0]))
            else:
                log("feed failed HTTP %d: %s" % (exc.code, url.split("/lat/")[0]))
        except (urllib.error.URLError, ValueError, OSError) as exc:
            log("feed failed: %s" % exc)
    return []


def airborne(ac):
    alt = ac.get("alt_baro")
    if alt is None or alt == "ground" or not isinstance(alt, (int, float)):
        return False
    return alt >= MIN_ALT_FT


def record_poll(conn, aircraft, now):
    """Insert sightings and attach each to an open or new pass."""
    seen = 0
    for ac in aircraft:
        if not airborne(ac):
            continue
        hex_code = (ac.get("hex") or "").strip().lower()
        if not hex_code:
            continue
        callsign = (ac.get("flight") or "").strip()
        alt = int(ac.get("alt_baro") or 0)
        dst = ac.get("dst")
        dst = float(dst) if dst is not None else None

        row = conn.execute(
            "SELECT id, last_seen, min_dst, min_alt, max_alt FROM passes "
            "WHERE hex=? ORDER BY last_seen DESC LIMIT 1", (hex_code,)
        ).fetchone()

        if row and (now - row["last_seen"]) <= PASS_GAP_SEC:
            pass_id = row["id"]
            conn.execute(
                "UPDATE passes SET last_seen=?, "
                "min_dst=MIN(COALESCE(min_dst,9999), COALESCE(?,9999)), "
                "min_alt=MIN(COALESCE(min_alt,99999), ?), "
                "max_alt=MAX(COALESCE(max_alt,0), ?), "
                "callsign=COALESCE(NULLIF(?,''), callsign), "
                "reg=COALESCE(NULLIF(reg,''), ?), "
                "type=COALESCE(NULLIF(type,''), ?) "
                "WHERE id=?",
                (now, dst, alt, alt, callsign, ac.get("r") or "",
                 ac.get("t") or "", pass_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO passes (hex, callsign, reg, type, first_seen, last_seen,"
                " min_dst, min_alt, max_alt) VALUES (?,?,?,?,?,?,?,?,?)",
                (hex_code, callsign, ac.get("r") or "", ac.get("t") or "",
                 now, now, dst, alt, alt),
            )
            pass_id = cur.lastrowid

        conn.execute(
            "INSERT INTO sightings (hex, pass_id, callsign, alt_baro, gs, track,"
            " baro_rate, lat, lon, dst, seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (hex_code, pass_id, callsign, alt, ac.get("gs"), ac.get("track"),
             ac.get("baro_rate") or ac.get("geom_rate"), ac.get("lat"),
             ac.get("lon"), dst, now),
        )
        seen += 1
    return seen


def infer_phase(conn, pass_id):
    """Classify a pass from its own track through the ring.

    This is the part no external database can get wrong for us: an aircraft
    that got steadily closer while losing altitude landed here.

    Deliberately not based on average vertical rate. Arrivals routinely cruise
    level across most of the ring and only begin descending in the last mile or
    two, which averages out to roughly level and reads as no information at all.
    Comparing the endpoints of the pass keeps that signal intact.
    """
    rows = conn.execute(
        "SELECT alt_baro, baro_rate, dst FROM sightings"
        " WHERE pass_id=? AND dst IS NOT NULL ORDER BY seen_at", (pass_id,)
    ).fetchall()
    if not rows:
        return "unknown"

    alts = [r["alt_baro"] for r in rows if r["alt_baro"] is not None]
    if not alts:
        return "unknown"
    min_alt = min(alts)
    min_dst = min(r["dst"] for r in rows)

    # Too high to be our traffic, regardless of trend.
    if min_alt > 15000:
        return "overflight"

    if len(rows) >= 2:
        d_alt = rows[-1]["alt_baro"] - rows[0]["alt_baro"]
        d_dst = rows[-1]["dst"] - rows[0]["dst"]
        # Closing on us while descending, or pulling away while climbing. The
        # altitude threshold is loose because the descent may only have started
        # in the final samples.
        if d_dst < -1.0 and d_alt < -400:
            return "arriving"
        if d_dst > 1.0 and d_alt > 400:
            return "departing"

    # Short pass, or no clear trend: fall back to the instantaneous rate, which
    # still catches an aircraft first seen mid-climb or mid-descent.
    rates = [r["baro_rate"] for r in rows if r["baro_rate"] is not None]
    if rates:
        rate = sum(rates) / len(rates)
        if rate < -400:
            return "arriving"
        if rate > 400:
            return "departing"

    if min_dst > RADIUS_NM:
        return "overflight"
    return "local"


# --------------------------------------------------------------------------
# Route resolution
# --------------------------------------------------------------------------


class FR24:
    """Paid route lookups, metered and capped."""

    def __init__(self):
        self._day = None
        self._used = 0
        self._blocked_until = 0
        self._busy_until = 0
        self._recent = []
        self.credits_remaining = None

    @property
    def enabled(self):
        return bool(FR24_TOKEN)

    def budget(self):
        today = time.strftime("%Y-%m-%d", time.gmtime())
        if today != self._day:
            self._day, self._used = today, 0
        return self._used, FR24_DAILY_MAX

    def busy(self):
        """True when a lookup should simply wait for a later poll."""
        now = time.time()
        used, cap = self.budget()
        if not self.enabled or used >= cap or now < self._blocked_until:
            return False  # not coming back soon, so use the free sources
        self._recent = [t for t in self._recent if now - t < 60]
        return now < self._busy_until or len(self._recent) >= FR24_PER_MINUTE

    def route_for(self, callsign):
        """Returns a route dict for callsign, or None.

        Unlike the free sources this reports who the flight was *sold* as:
        painted_as is the mainline brand and flight is its marketing number, so
        a SkyWest-operated Delta Connection service resolves to DAL/DL3961
        without any guessing about which mainline a regional is feeding.
        """
        if not self.enabled or not callsign:
            return None
        if time.time() < self._blocked_until:
            return None
        used, cap = self.budget()
        if used >= cap:
            return None

        now = time.time()
        frm = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                            time.gmtime(now - FR24_WINDOW_HOURS * 3600))
        to = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        url = ("%s/flight-summary/light?callsigns=%s"
               "&flight_datetime_from=%s&flight_datetime_to=%s"
               "&sort=desc&limit=1"  # every leg returned is billed
               % (FR24_BASE, urllib.parse.quote(callsign), frm, to))

        req = urllib.request.Request(url)
        req.add_header("Authorization", "Bearer %s" % FR24_TOKEN)
        req.add_header("Accept-Version", "v1")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", USER_AGENT)

        self._used += 1
        self._recent.append(now)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                remaining = resp.headers.get("x-fr24-credits-remaining")
                if remaining and remaining.isdigit():
                    self.credits_remaining = int(remaining)
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                # A bad or lapsed token will not fix itself; stop asking rather
                # than spending the rest of the day generating failures.
                self._blocked_until = time.time() + 6 * 3600
                log("fr24 auth failed (HTTP %d), pausing 6h" % exc.code)
            elif exc.code == 429:
                retry_after = exc.headers.get("Retry-After") or ""
                wait = max(int(retry_after) if retry_after.isdigit() else 0, 60)
                self._busy_until = time.time() + wait
                log("fr24 rate limited, pausing %ds" % wait)
            else:
                log("fr24 lookup failed: HTTP %d" % exc.code)
            return None
        except (urllib.error.URLError, ValueError, OSError) as exc:
            log("fr24 lookup failed: %s" % exc)
            return None

        records = payload.get("data") or []
        if not records:
            return None

        # Prefer the leg still in the air; a wide window can also return the
        # same flight number's earlier completed leg.
        airborne = [r for r in records if not r.get("flight_ended")]
        best = (airborne or records)[0]

        marketing = (best.get("flight") or "").strip().upper()
        if not IATA_FLIGHT.fullmatch(marketing):
            marketing = ""
        return {
            "origin": icao_to_iata_airport(best.get("orig_icao") or ""),
            # dest_icao_actual reflects a diversion; prefer it when present.
            "destination": icao_to_iata_airport(
                best.get("dest_icao_actual") or best.get("dest_icao") or ""),
            "brand_icao": (best.get("painted_as") or "").upper(),
            "airline_iata": marketing[:2],
            "flight_iata": marketing,
            "type": best.get("type") or "",
        }


FR24 = FR24()


def adsbdb_route(callsign):
    data = http_json("%s/callsign/%s" % (ADSBDB_BASE, urllib.parse.quote(callsign)))
    if not data:
        return None
    fr = (data.get("response") or {}).get("flightroute")
    if not fr:
        return None
    return (
        (fr.get("origin") or {}).get("iata_code") or "",
        (fr.get("destination") or {}).get("iata_code") or "",
        (fr.get("airline") or {}).get("iata") or "",
    )


def cache_aircraft(conn, hex_code):
    """Store airframe details once; they never change."""
    row = conn.execute("SELECT hex FROM aircraft WHERE hex=?", (hex_code,)).fetchone()
    if row:
        return
    data = http_json("%s/aircraft/%s" % (ADSBDB_BASE, hex_code))
    ac = (data or {}).get("response", {}).get("aircraft") if data else None
    if not ac:
        # Plenty of GA airframes are simply absent from adsbdb. Record the miss
        # so we stop asking on every single poll for the rest of time.
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO aircraft (hex, reg, icao_type,"
                " manufacturer, owner, updated_at) VALUES (?,'','','','',?)",
                (hex_code, int(time.time())),
            )
        return
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO aircraft (hex, reg, icao_type, manufacturer,"
            " owner, updated_at) VALUES (?,?,?,?,?,?)",
            (hex_code, ac.get("registration") or "", ac.get("icao_type") or "",
             ac.get("manufacturer") or "", ac.get("registered_owner") or "",
             int(time.time())),
        )


def resolve_route(conn, pass_row):
    """Determine origin/destination for a pass, best source first.

    Order matters: OpenSky reports what an airframe actually did, adsbdb reports
    what its flight number was scheduled to do months ago. Whichever we get, the
    locally observed phase overrides the end of the route we sit under.
    """
    pass_id = pass_row["id"]
    callsign = (pass_row["callsign"] or "").strip()
    phase = infer_phase(conn, pass_id)

    origin = dest = airline = ""
    source = "none"

    # Only aircraft that come near enough to be shown justify a metered lookup;
    # everything else in the wide ring gets the free database. The margin buys
    # lead time, and because the display looks back over a window rather than at
    # an instant, resolving a poll or two after the aircraft arrives is still in
    # time for it to be rendered.
    display_nm = DISPLAY_MI / STATUTE_MI_PER_NM
    lookup_nm = display_nm * OPENSKY_LOOKUP_MARGIN
    min_dst = pass_row["min_dst"]
    worth_lookup = min_dst is not None and min_dst <= lookup_nm

    # An aircraft announced as inbound is on screen, so it needs a route even
    # though it is still miles away - at jet speeds a 90-second warning means
    # six to eight miles out, far outside the ring gate.
    #
    # The lookup window is deliberately wider than the announcement window. If
    # both fired at the same moment the flight would reach the screen and the
    # lookup would only then start, so it would render "???" until the answer
    # came back - which is exactly what happened at first. Starting earlier
    # gives the route time to be cached before anyone sees the aircraft.
    if not worth_lookup:
        eta = eta_to_ring(conn, pass_id, display_nm)
        worth_lookup = eta is not None and eta <= INBOUND_LEAD_SEC * LOOKUP_LEAD_FACTOR

    previous = None
    cached = conn.execute(
        "SELECT * FROM routes WHERE callsign=?", (callsign,)
    ).fetchone() if callsign else None

    if cached:
        # A miss is cached so an unknown callsign is not re-queried every poll,
        # but retried eventually in case the upstream database learns it later.
        stale_miss = (cached["source"] == "none" and
                      int(time.time()) - (cached["updated_at"] or 0) > 6 * 3600)
        # Ask once per pass. The next time a callsign turns up it is a different
        # flight, perhaps on another leg, so an earlier answer does not count,
        # whichever source it came from. Asking no more than once is what keeps
        # an aircraft from spending a credit on every poll while in range.
        first_seen = pass_row["first_seen"]
        asked = ((cached["opensky_tried_at"] or 0) >= first_seen or
                 ((cached["source"] or "").startswith("fr24") and
                  (cached["updated_at"] or 0) >= first_seen))
        ask_again = worth_lookup and not asked
        # Keep FR24's last answer in hand in case it cannot be reached.
        if ask_again and (cached["source"] or "").startswith("fr24"):
            previous = cached
        if stale_miss or ask_again:
            cached = None

    if cached:
        origin, dest, airline = cached["origin"], cached["destination"], cached["airline"]
        source = cached["source"]
    else:
        # Wait for a free slot rather than settling for a worse source.
        if worth_lookup and FR24.busy():
            return "", "", ""

        tried_at = int(time.time()) if worth_lookup else None
        osky = None
        brand = flight_iata = ""

        # Paid, authoritative, and one credit - try it first and skip the free
        # sources entirely when it answers.
        fr = FR24.route_for(callsign) if worth_lookup else None
        if worth_lookup and not fr and FR24.busy():
            return "", "", ""  # just rate limited; try this one again shortly
        if fr and (fr["origin"] or fr["destination"]):
            origin = fr["origin"]
            dest = fr["destination"]
            airline = fr["airline_iata"]
            brand = fr["brand_icao"]
            flight_iata = fr["flight_iata"]
            source = "fr24"
            if fr["type"]:
                with conn:
                    conn.execute("UPDATE passes SET type=? WHERE id=? AND"
                                 " COALESCE(type,'')=''", (fr["type"], pass_id))
        elif previous:
            origin, dest = previous["origin"], previous["destination"]
            airline, brand = previous["airline"], previous["brand_icao"] or ""
            flight_iata = previous["flight_iata"] or ""
            source = previous["source"]

        if source == "none" and worth_lookup:
            osky = OPENSKY.route_for(pass_row["hex"], pass_row["last_seen"])
        if osky and (osky[0] or osky[1]):
            origin = icao_to_iata_airport(osky[0])
            dest = icao_to_iata_airport(osky[1])
            source = "opensky"
        if (not origin or not dest) and callsign:
            fallback = adsbdb_route(callsign)
            if fallback:
                origin = origin or fallback[0]
                dest = dest or fallback[1]
                airline = fallback[2]
                source = "opensky+adsbdb" if source == "opensky" else "adsbdb"
        if callsign:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO routes (callsign, origin, destination,"
                    " airline, source, updated_at, opensky_tried_at, brand_icao,"
                    " flight_iata) VALUES (?,?,?,?,?,?,?,?,?)",
                    (callsign, origin, dest, airline, source, int(time.time()),
                     tried_at, brand, flight_iata),
                )

    # Local observation wins over any database for the end we witnessed.
    #
    # If correcting one end would make both ends identical, the cached route was
    # describing the opposite leg of a turnaround - the aircraft flew out to the
    # airport we are now watching it return from. We know the end we saw; the
    # far end is genuinely unknown, so blank it rather than claim ATL>ATL.
    #
    # Not applied to FR24, which knows the actual route including diversions.
    # The correction exists to patch unreliable data; against an authoritative
    # source it would overwrite a correct answer with an assumption.
    if source.startswith("fr24"):
        with conn:
            conn.execute(
                "UPDATE passes SET phase=?, origin=?, destination=?, airline=?,"
                " route_src=?, confidence=? WHERE id=?",
                (phase, origin, dest, airline, source, 1.0, pass_id),
            )
        return origin, dest, airline

    confidence = 0.9 if source.startswith("opensky") else 0.4
    if phase == "arriving" and dest != HOME_IATA:
        dest = HOME_IATA
        origin = "" if origin == HOME_IATA else origin
        source += "+observed"
        confidence = 0.95
    elif phase == "departing" and origin != HOME_IATA:
        origin = HOME_IATA
        dest = "" if dest == HOME_IATA else dest
        source += "+observed"
        confidence = 0.95

    with conn:
        conn.execute(
            "UPDATE passes SET phase=?, origin=?, destination=?, airline=?,"
            " route_src=?, confidence=? WHERE id=?",
            (phase, origin, dest, airline, source, confidence, pass_id),
        )
    return origin, dest, airline


# --------------------------------------------------------------------------
# Poller
# --------------------------------------------------------------------------

STATE = {"last_poll": 0, "last_count": 0, "errors": 0}


def prune(conn):
    cutoff = int(time.time()) - RETAIN_SIGHTING_DAYS * 86400
    with conn:
        conn.execute("DELETE FROM sightings WHERE seen_at < ?", (cutoff,))


def poll_once(conn):
    now = int(time.time())
    aircraft = fetch_positions()
    if not aircraft:
        STATE["errors"] += 1
        return
    with conn:
        count = record_poll(conn, aircraft, now)
    STATE["last_poll"] = now
    STATE["last_count"] = count

    # Enrich the nearest few active passes. This re-runs every poll rather than
    # only on first sight, because the phase is what corrects the route and it
    # is not knowable early: an arrival looks level until it starts down. The
    # external lookup is cached by callsign, so repeating this costs nothing but
    # a re-read of the aircraft's own track.
    # A wider candidate set than the display needs, because an aircraft still
    # inbound is far down a list ordered by distance yet is about to be on
    # screen. resolve_route applies the real gate, so widening this costs
    # nothing but a few local queries.
    rows = conn.execute(
        "SELECT * FROM passes WHERE last_seen >= ?"
        " ORDER BY min_dst ASC LIMIT 40", (now - POLL_SEC * 2,)
    ).fetchall()
    for row in rows:
        resolve_route(conn, row)
        cache_aircraft(conn, row["hex"])


def poller():
    conn = connect()
    last_prune = 0
    while True:
        try:
            poll_once(conn)
            if time.time() - last_prune > 3600:
                prune(conn)
                last_prune = time.time()
        except Exception as exc:  # keep the thread alive no matter what
            STATE["errors"] += 1
            log("poll error: %r" % exc)
        time.sleep(POLL_SEC)


# --------------------------------------------------------------------------
# HTTP API
# --------------------------------------------------------------------------


def route_was_attempted(row):
    """Whether we have already tried to resolve this pass's route.

    Distinguishes "no route yet" from "no route exists". A general aviation
    flight with no filed plan genuinely has no route and should display as
    unknown, but an airliner whose lookup is still in flight should not be put
    on screen as "???" only to correct itself a few seconds later.
    """
    return bool(row["route_src"])


def display_identity(raw_callsign, raw_airline, phase, brand_icao):
    """The (ICAO callsign, IATA airline) of the brand a flight is shown as.

    FR24 reports the brand a flight was sold under, so when we have it there is
    nothing to infer. The heuristic mapping only covers the gap when the route
    came from a free source.
    """
    if brand_icao and raw_callsign[3:]:
        return brand_icao + raw_callsign[3:], raw_airline
    return mainline_identity(raw_callsign, raw_airline, phase)


def iata_identity(callsign, airline_iata, flight_iata=""):
    """The (flight number, airline) to display, in IATA form where one exists.

    Takes the branded callsign. FR24's flight number is preferred, since some
    airlines fly under a callsign whose digits differ from it. Private aircraft
    and airlines with no IATA code keep their callsign.
    """
    prefix = airline_key(callsign)
    if not prefix:
        return callsign, airline_iata
    code = ICAO_IATA_AIRLINES.get(prefix) or airline_iata
    if not code:
        return callsign, ""
    if flight_iata.startswith(code):
        return flight_iata, code
    return code + callsign[3:], code


def describe_pass(conn, row, now, closest_nm=None):
    """Shape one pass plus its most recent sighting for the API."""
    latest = conn.execute(
        "SELECT alt_baro, gs, track, dst, baro_rate, seen_at FROM sightings"
        " WHERE pass_id=? ORDER BY seen_at DESC LIMIT 1", (row["id"],)
    ).fetchone()
    if not latest:
        return None

    dst_nm = closest_nm if closest_nm is not None else latest["dst"]

    # The stored callsign and airline stay as flown - the history should record
    # that Endeavor operated this, not Delta. Only the display fields are
    # rebranded, so the mapping can change later without rewriting the log.
    raw_callsign = (row["callsign"] or "").strip()
    raw_airline = row["airline"] or ""

    brand = conn.execute(
        "SELECT brand_icao, flight_iata FROM routes WHERE callsign=?", (raw_callsign,)
    ).fetchone() if raw_callsign else None
    brand_icao = (brand["brand_icao"] if brand else None) or ""

    icao_callsign, brand_airline = display_identity(
        raw_callsign, raw_airline, row["phase"], brand_icao)
    display_callsign, display_airline = iata_identity(
        icao_callsign, brand_airline, (brand["flight_iata"] if brand else None) or "")

    return {
        "callsign": display_callsign,
        "icao_callsign": icao_callsign,
        "operator_callsign": raw_callsign,
        "operator_airline": raw_airline,
        "hex": row["hex"],
        "reg": row["reg"] or "",
        "type": row["type"] or "",
        "manufacturer": row["manufacturer"] if "manufacturer" in row.keys() else "",
        "owner": row["owner"] if "owner" in row.keys() else "",
        "origin": row["origin"] or "",
        "destination": row["destination"] or "",
        "airline": display_airline,
        "route_source": row["route_src"] or "none",
        "confidence": row["confidence"] or 0.0,
        "phase": row["phase"] or "unknown",
        "alt_ft": latest["alt_baro"],
        "gs_kt": int(latest["gs"]) if latest["gs"] is not None else 0,
        "track": latest["track"],
        "vert_rate": latest["baro_rate"],
        "dst_nm": dst_nm,
        "closest_mi": round((closest_nm if closest_nm is not None else latest["dst"] or 0)
                            * STATUTE_MI_PER_NM, 2),
        "age_sec": now - row["last_seen"],
    }


def current_overhead(conn):
    now = int(time.time())
    row = conn.execute(
        "SELECT p.*, a.manufacturer, a.owner FROM passes p"
        " LEFT JOIN aircraft a ON a.hex = p.hex"
        " WHERE p.last_seen >= ? ORDER BY p.min_dst ASC LIMIT 1",
        (now - POLL_SEC * 3,),
    ).fetchone()
    if not row:
        return None
    return describe_pass(conn, row, now)


def closest_approach_nm(previous, latest):
    """How near home a straight-line course will pass, or None if unknown."""
    points = []
    for s in (previous, latest):
        if s["lat"] is None or s["lon"] is None:
            return None
        points.append(((s["lon"] - HOME_LON) * 60 * math.cos(math.radians(HOME_LAT)),
                       (s["lat"] - HOME_LAT) * 60))
    (x0, y0), (x1, y1) = points
    dx, dy = x1 - x0, y1 - y0
    moved = math.hypot(dx, dy)
    if moved == 0:
        return None
    return abs(x1 * dy - y1 * dx) / moved


def eta_to_ring(conn, pass_id, ring_nm):
    """Seconds until this aircraft reaches ring_nm, or None if it will not.

    Being closer than last time is not enough. Much of the traffic into ATL is
    closing on the house without ever coming overhead, and each of those would
    cost a lookup. One that turns towards us later is caught by the ring gate.

    Derived from consecutive sightings rather than ground speed, since what
    matters is how fast the gap is shrinking - an aircraft crossing at a tangent
    is fast but never arrives.
    """
    recent = conn.execute(
        "SELECT dst, lat, lon, seen_at FROM sightings WHERE pass_id=?"
        " AND dst IS NOT NULL ORDER BY seen_at DESC LIMIT 2", (pass_id,)
    ).fetchall()
    if len(recent) < 2:
        return None

    latest, previous = recent[0], recent[1]
    elapsed = latest["seen_at"] - previous["seen_at"]
    if elapsed <= 0:
        return None

    closing = (previous["dst"] - latest["dst"]) / elapsed
    if closing <= 0:
        return None

    gap = latest["dst"] - ring_nm
    if gap <= 0:
        return 0
    nearest = closest_approach_nm(previous, latest)
    if nearest is not None and nearest > ring_nm * OPENSKY_LOOKUP_MARGIN:
        return None
    return gap / closing


def inbound_passes(conn, within_nm, lead_sec, now, exclude_ids):
    """Aircraft closing on the ring that will be inside it shortly.

    A 2-mile ring is crossed in about a minute and sampled once or twice, so an
    aircraft is only "currently overhead" for a moment. Looking back alone means
    the display almost always names something that has already gone past. Adding
    the next minute of arrivals lets it name the aircraft while it is still on
    its way in, which is what someone glancing up actually wants.

    Closing speed comes from consecutive sightings rather than ground speed,
    since what matters is how fast the gap is shrinking, not how fast the
    aircraft is flying - a jet crossing at a tangent is not approaching at all.
    """
    rows = conn.execute(
        "SELECT p.*, a.manufacturer, a.owner FROM passes p"
        " LEFT JOIN aircraft a ON a.hex = p.hex"
        " WHERE p.last_seen >= ?", (now - POLL_SEC * 2,)
    ).fetchall()

    flights = []
    for row in rows:
        if row["id"] in exclude_ids:
            continue
        if not route_was_attempted(row):
            continue
        eta = eta_to_ring(conn, row["id"], within_nm)
        if not eta or eta > lead_sec:
            continue

        item = describe_pass(conn, row, now)
        if item:
            item["inbound"] = True
            item["eta_sec"] = int(eta)
            flights.append((row["id"], item))
    return flights


# --------------------------------------------------------------------------
# Facts - "4th from DFW", "1st B789 logged"
# --------------------------------------------------------------------------


def ordinal(n):
    if 10 <= n % 100 <= 20:
        return "%dth" % n
    return "%d%s" % (n, {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def airline_key(callsign):
    """The ICAO airline prefix of a callsign, or "" for private aircraft.

    Counted on this rather than the IATA code, which is blank whenever no route
    source knew the flight.
    """
    prefix = (callsign or "")[:3]
    if len(prefix) == 3 and prefix.isalpha() and callsign[3:4].isdigit():
        return prefix
    return ""


def overhead_today(conn, within_nm, now):
    """Today's passes that came inside the ring, in the order they entered it.

    Ordered by when each entered the ring rather than when it was first seen
    27nm out, so a flight's number does not change when a slower one that was
    picked up earlier arrives after it.
    """
    midnight = int(datetime.fromtimestamp(now, HOME_TZ).replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp())
    rows = conn.execute(
        "SELECT p.id, p.hex, p.callsign, p.airline, p.phase, p.type, p.origin,"
        " r.brand_icao, (SELECT MIN(s.seen_at) FROM sightings s"
        "   WHERE s.pass_id = p.id AND s.dst <= ?) AS entered"
        " FROM passes p LEFT JOIN routes r ON r.callsign = p.callsign"
        " WHERE p.last_seen >= ? AND p.min_dst <= ?",
        (within_nm, midnight, within_nm),
    ).fetchall()

    entries = []
    for row in rows:
        if row["entered"] is None or row["entered"] < midnight:
            continue
        callsign, _ = display_identity(
            (row["callsign"] or "").strip(), row["airline"] or "",
            row["phase"], row["brand_icao"] or "")
        entries.append({
            "id": row["id"],
            "hex": row["hex"],
            "type": row["type"] or "",
            "origin": row["origin"] or "",
            "airline": airline_key(callsign),
            "entered": row["entered"],
        })
    entries.sort(key=lambda e: (e["entered"], e["id"]))
    return entries


def days_since_type(conn, icao_type, within_nm, today_ids, now):
    """Calendar days since this type was last overhead, or None if never."""
    rows = conn.execute(
        "SELECT id, last_seen FROM passes WHERE type=? AND min_dst <= ?"
        " ORDER BY last_seen DESC", (icao_type, within_nm))
    for row in rows:
        if row["id"] not in today_ids:
            today = datetime.fromtimestamp(now, HOME_TZ).date()
            return (today - datetime.fromtimestamp(row["last_seen"], HOME_TZ).date()).days
    return None


def pick_facts(conn, entry, earlier, flight, within_nm, today_ids, now):
    """Everything worth saying about one flight, most interesting first.

    Each is kept to 16 characters or so, which is what fits across a 64px
    display.
    """
    def nth(key):
        return 1 + sum(1 for e in earlier if e[key] == entry[key])

    ranked = []  # (rank, text), lowest rank shown first

    # Whichever of origin and airline is scarcer today says more: "2nd UA today"
    # beats "5th from DEN", and "4th from DFW" beats "97th DL today".
    if entry["origin"] and entry["origin"] != HOME_IATA:
        n = nth("origin")
        ranked.append(((3, n), "%s from %s" % (ordinal(n), entry["origin"])))
    if entry["airline"]:
        n = nth("airline")
        rank = (2, 0) if n % AIRLINE_MILESTONE == 0 else (3, n)
        ranked.append((rank, "%s %s today" % (
            ordinal(n), flight["airline"] or entry["airline"])))

    if entry["type"]:
        n = nth("type")
        rank, text = (4, 0), "%s %s today" % (ordinal(n), entry["type"])
        if n == 1:
            days = days_since_type(conn, entry["type"], within_nm, today_ids, now)
            if days is None:
                rank, text = (0, 0), "1st %s logged" % entry["type"]
            elif days >= RARE_TYPE_DAYS:
                rank, text = (0, 0), "1st %s in %dd" % (entry["type"], days)
        ranked.append((rank, text))

    visit = nth("hex")
    if visit > 1:
        ranked.append(((1, 0), "%s visit today" % ordinal(visit)))

    ranked.sort(key=lambda r: r[0])
    return [text for _, text in ranked]


def add_facts(conn, rows_and_flights, within_nm, now):
    """Attach "facts" to each flight. Counts only passes inside within_nm.

    Inbound flights have not entered the ring yet, so they are numbered as if
    they will, in the order they are due.
    """
    if not rows_and_flights:
        return
    entries = overhead_today(conn, within_nm, now)
    today_ids = {e["id"] for e in entries}
    position = {e["id"]: i for i, e in enumerate(entries)}

    for pass_id, flight in rows_and_flights:
        if pass_id not in position:
            position[pass_id] = len(entries)
            entries.append({
                "id": pass_id,
                "hex": flight["hex"],
                "type": flight["type"],
                "origin": flight["origin"],
                "airline": airline_key(flight["icao_callsign"]),
            })
        i = position[pass_id]
        flight["facts"] = pick_facts(
            conn, entries[i], entries[:i], flight, within_nm, today_ids, now)
        # For displays that predate the carousel.
        flight["fact"] = flight["facts"][0] if flight["facts"] else ""


def recent_overhead(conn, within_mi, window_sec, lead_sec=INBOUND_LEAD_SEC):
    """Every aircraft that came within within_mi during the last window_sec.

    Keyed on closest approach inside the window rather than current position: an
    aircraft that passed directly overhead 40 seconds ago is exactly what this
    is meant to surface, even though it is now several miles away.
    """
    now = int(time.time())
    cutoff = now - window_sec
    within_nm = within_mi / STATUTE_MI_PER_NM

    rows = conn.execute(
        "SELECT p.*, a.manufacturer, a.owner, MIN(s.dst) AS closest"
        " FROM sightings s"
        " JOIN passes p ON p.id = s.pass_id"
        " LEFT JOIN aircraft a ON a.hex = p.hex"
        " WHERE s.seen_at >= ? AND s.dst <= ?"
        " GROUP BY p.id ORDER BY closest ASC",
        (cutoff, within_nm),
    ).fetchall()

    flights = []
    seen_ids = set()
    for row in rows:
        if not route_was_attempted(row):
            continue
        item = describe_pass(conn, row, now, closest_nm=row["closest"])
        if item:
            item["inbound"] = False
            item["eta_sec"] = 0
            flights.append((row["id"], item))
            seen_ids.add(row["id"])

    # Aircraft on their way in, so the display can name one before it arrives
    # rather than only after it has gone.
    flights.extend(inbound_passes(conn, within_nm, lead_sec, now, seen_ids))

    # Those already overhead first, then the soonest to arrive.
    flights.sort(key=lambda pair: (
        pair[1]["inbound"], pair[1]["eta_sec"] or 0, pair[1]["dst_nm"] or 0))
    add_facts(conn, flights, within_nm, now)
    flights = [item for _, item in flights]

    return {
        "flights": flights,
        "count": len(flights),
        "within_mi": within_mi,
        "window_sec": window_sec,
    }


def top_overhead(conn, within_mi, since_hours, limit):
    """Leaderboards over passes within within_mi in the last since_hours.

    Unlike /stats this leaves out the wide ring, so it matches what the display
    has actually shown. Ties are broken by name to keep the order steady.
    """
    within_nm = within_mi / STATUTE_MI_PER_NM
    cutoff = int(time.time() - since_hours * 3600)

    # A route with an unknown end is not a route worth ranking.
    routes = conn.execute(
        "SELECT origin, destination, COUNT(*) AS count FROM passes"
        " WHERE last_seen >= ? AND min_dst <= ? AND origin != '' AND destination != ''"
        " GROUP BY origin, destination"
        " ORDER BY count DESC, origin, destination LIMIT ?", (cutoff, within_nm, limit)
    ).fetchall()
    types = conn.execute(
        "SELECT type, COUNT(*) AS count FROM passes"
        " WHERE last_seen >= ? AND min_dst <= ? AND type != ''"
        " GROUP BY type ORDER BY count DESC, type LIMIT ?", (cutoff, within_nm, limit)
    ).fetchall()

    # Counted under the brand shown on the display, so Endeavor adds to Delta.
    airlines = {}
    iata_codes = {}
    for row in conn.execute(
            "SELECT p.callsign, p.airline, p.phase, r.brand_icao, COUNT(*) AS count"
            " FROM passes p LEFT JOIN routes r ON r.callsign = p.callsign"
            " WHERE p.last_seen >= ? AND p.min_dst <= ?"
            " GROUP BY 1, 2, 3, 4", (cutoff, within_nm)):
        callsign, iata = display_identity(
            (row["callsign"] or "").strip(), row["airline"] or "",
            row["phase"], row["brand_icao"] or "")
        key = airline_key(callsign)
        if key:
            airlines[key] = airlines.get(key, 0) + row["count"]
            if iata:
                seen = iata_codes.setdefault(key, {})
                seen[iata] = seen.get(iata, 0) + row["count"]
    ranked = sorted(airlines.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]

    return {
        "routes": [dict(r) for r in routes],
        # The IATA code is what logos are filed under. For airlines not in the
        # table, sources can disagree, so take the one reported most often.
        "airlines": [{
            "icao": k,
            "iata": ICAO_IATA_AIRLINES.get(k) or (
                max(iata_codes[k], key=iata_codes[k].get) if k in iata_codes else ""),
            "count": n,
        } for k, n in ranked],
        "types": [dict(r) for r in types],
        "within_mi": within_mi,
        "since_hours": since_hours,
    }


def stats(conn):
    now = int(time.time())
    day = now - 86400
    week = now - 7 * 86400

    def scalar(sql, args=()):
        r = conn.execute(sql, args).fetchone()
        return r[0] if r else 0

    top_types = conn.execute(
        "SELECT type, COUNT(*) n FROM passes WHERE last_seen>=? AND type!=''"
        " GROUP BY type ORDER BY n DESC LIMIT 5", (week,)
    ).fetchall()
    top_airlines = conn.execute(
        "SELECT airline, COUNT(*) n FROM passes WHERE last_seen>=? AND airline!=''"
        " GROUP BY airline ORDER BY n DESC LIMIT 5", (week,)
    ).fetchall()
    rare = conn.execute(
        "SELECT type, COUNT(*) n FROM passes WHERE type!='' GROUP BY type"
        " HAVING n=1 ORDER BY MAX(last_seen) DESC LIMIT 5"
    ).fetchall()

    return {
        "passes_today": scalar("SELECT COUNT(*) FROM passes WHERE last_seen>=?", (day,)),
        "passes_week": scalar("SELECT COUNT(*) FROM passes WHERE last_seen>=?", (week,)),
        "passes_total": scalar("SELECT COUNT(*) FROM passes"),
        "distinct_airframes": scalar("SELECT COUNT(DISTINCT hex) FROM passes"),
        "sightings_total": scalar("SELECT COUNT(*) FROM sightings"),
        "closest_today_nm": scalar(
            "SELECT MIN(min_dst) FROM passes WHERE last_seen>=?", (day,)),
        "top_types_week": [dict(r) for r in top_types],
        "top_airlines_week": [dict(r) for r in top_airlines],
        "one_offs": [dict(r) for r in rare],
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, payload, code=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        conn = connect()
        try:
            if path == "/overhead":
                data = current_overhead(conn)
                self._send(data or {"empty": True})
            elif path == "/recent":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                within = float(q.get("within_mi", [DISPLAY_MI])[0])
                window = int(q.get("since_sec", [DISPLAY_WINDOW_SEC])[0])
                lead = int(q.get("lead_sec", [INBOUND_LEAD_SEC])[0])
                self._send(recent_overhead(conn, within, window, lead))
            elif path == "/top":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                within = float(q.get("within_mi", [DISPLAY_MI])[0])
                hours = float(q.get("since_hours", [6])[0])
                limit = int(q.get("limit", [4])[0])
                self._send(top_overhead(conn, within, hours, limit))
            elif path == "/stats":
                self._send(stats(conn))
            elif path in ("/health", "/"):
                self._send({
                    "ok": STATE["last_poll"] > 0 and (time.time() - STATE["last_poll"]) < POLL_SEC * 4,
                    "last_poll_age_sec": int(time.time() - STATE["last_poll"]) if STATE["last_poll"] else None,
                    "tracked_last_poll": STATE["last_count"],
                    "errors": STATE["errors"],
                    "fr24": FR24.enabled,
                    "fr24_lookups_today": FR24.budget()[0],
                    "fr24_daily_cap": FR24.budget()[1],
                    "fr24_credits_remaining": FR24.credits_remaining,
                    "opensky": OPENSKY.enabled,
                    "opensky_lookups_today": OPENSKY.budget()[0],
                    "opensky_daily_cap": OPENSKY.budget()[1],
                    "opensky_rate_limited_for_sec": max(
                        0, int(OPENSKY._blocked_until - time.time())),
                    "home": {"lat": HOME_LAT, "lon": HOME_LON, "radius_nm": RADIUS_NM,
                             "iata": HOME_IATA},
                })
            else:
                self._send({"error": "not found"}, 404)
        finally:
            conn.close()

    def log_message(self, fmt, *args):  # quiet; the poller does the talking
        pass


class Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6 if ":" in BIND else socket.AF_INET
    daemon_threads = True

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        ThreadingHTTPServer.server_bind(self)


def main():
    init_db()
    log("db=%s home=%.4f,%.4f r=%dnm poll=%ds opensky=%s"
        % (DB_PATH, HOME_LAT, HOME_LON, RADIUS_NM, POLL_SEC, OPENSKY.enabled))
    threading.Thread(target=poller, daemon=True).start()
    server = Server((BIND, PORT), Handler)
    log("listening on [%s]:%d" % (BIND, PORT))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("shutting down")


if __name__ == "__main__":
    main()
