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
load("time.star", "time")

# Leaderboards from the flightlog sidecar (services/flightlog in this repo),
# the companion to the flightlog_overhead app.

# The sidecar logs new positions about this often, so asking sooner gains nothing.
STATS_TTL = 30

ROWS = 4
ROW_WIDTH = 64
ROW_HEIGHT = 6

# Each screen opens with a plane towing the title in while the bars grow, then
# holds still so it can be read.
FRAME_MS = 50
INTRO_FRAMES = 32
CHAR_WIDTH = 4
TOW_ROPE = 3

# "#" is painted in the screen's color, "o" in white.
PLANE = [
    "#.........",
    "##........",
    "ooooooooo.",
    ".ooooooooo",
    "...###....",
    "..##......",
]

DEFAULT_DISPLAY_MI = "2"
DEFAULT_HOURS = "6"
DEFAULT_HOLD_SEC = "5"
DEFAULT_SHOW_EVERY = "0"

# Tronbyt skips an app that draws nothing, so showing it every so often means
# drawing only in the first few minutes of each period. This has to outlast one
# trip around the rotation, or the app may never get its turn.
SHOW_FOR_MIN = 2

# The same logos the flightlog_overhead app uses, keyed by IATA code, or by
# callsign prefix for operators without one. Any other airline's is fetched.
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
LOGO_BASE = "https://pics.avs.io/32/32"
LOGO_TTL = 86400
LOGO_SIZE = 16

# Shown instead of the raw type code. Anything missing falls back to the code.
AIRCRAFT = {
    "A20N": "A320neo",
    "A21N": "A321neo",
    "A319": "A319",
    "A320": "A320",
    "A321": "A321",
    "A333": "A330-300",
    "A339": "A330-900",
    "A359": "A350-900",
    "B38M": "737 MAX 8",
    "B39M": "737 MAX 9",
    "B712": "717-200",
    "B737": "737-700",
    "B738": "737-800",
    "B739": "737-900",
    "B752": "757-200",
    "B753": "757-300",
    "B763": "767-300",
    "B764": "767-400",
    "B77W": "777-300ER",
    "B788": "787-8",
    "B789": "787-9",
    "B78X": "787-10",
    "BCS1": "A220-100",
    "BCS3": "A220-300",
    "CRJ7": "CRJ-700",
    "CRJ9": "CRJ-900",
    "E170": "E170",
    "E75L": "E175",
    "E75S": "E175",
}

def main(config):
    sidecar_url = (config.get("sidecar_url") or "").strip().rstrip("/")
    display_mi = (config.get("display_mi") or DEFAULT_DISPLAY_MI).strip()
    hours = config.get("hours") or DEFAULT_HOURS
    hold_frames = int(config.get("hold_sec") or DEFAULT_HOLD_SEC) * 1000 // FRAME_MS
    if not sidecar_url:
        return message_screen("Set the", "Flightlog URL")

    show_every = int(config.get("show_every") or DEFAULT_SHOW_EVERY)
    if show_every and time.now().unix // 60 % show_every >= SHOW_FOR_MIN:
        return []

    url = "%s/top?within_mi=%s&since_hours=%s&limit=%d" % (sidecar_url, display_mi, hours, ROWS)
    rep = http.get(url, ttl_seconds = STATS_TTL)
    if rep.status_code != 200:
        print("flightlog unreachable: HTTP %d" % rep.status_code)
        return []
    data = rep.json()

    routes = [
        ("%s>%s" % (r["origin"], r["destination"]), int(r["count"]))
        for r in data["routes"]
    ]
    types = [
        (AIRCRAFT.get(t["type"], t["type"]), int(t["count"]))
        for t in data["types"]
    ]

    frames = []
    if routes:
        frames += screen("TOP ROUTES %sH" % hours, "#00CCFF", bar_rows(routes, "#003A4D"), hold_frames)
    if data["airlines"]:
        frames += screen("TOP AIRLINES %sH" % hours, "#FFAA00", logo_columns(data["airlines"]), hold_frames)
    if types:
        frames += screen("TOP AIRCRAFT %sH" % hours, "#00FF88", bar_rows(types, "#004D29"), hold_frames)
    if not frames:
        return []

    return render.Root(
        delay = FRAME_MS,
        show_full_animation = True,
        child = render.Animation(children = frames),
    )

def screen(title, color, bodies, hold_frames):
    """The frames for one screen, given what goes below the title in each."""
    title_width = len(title) * CHAR_WIDTH
    title_x = (ROW_WIDTH - title_width) // 2
    banner = render.Box(
        width = title_width,
        height = 8,
        child = render.Text(content = title, color = color, font = "tom-thumb"),
    )
    plane = render.Row(
        cross_align = "center",
        children = [
            render.Box(width = TOW_ROPE, height = 1, color = "#666666"),
            pixels(PLANE, [color] * len(PLANE)),
        ],
    )

    # The plane crosses from off the left edge to off the right, letting go of
    # the title once it is centered.
    plane_length = TOW_ROPE + len(PLANE[0])
    frames = []
    for i in range(INTRO_FRAMES + 1):
        plane_x = (ROW_WIDTH + plane_length) * i // INTRO_FRAMES - plane_length
        frames.append(render.Column(
            children = [
                render.Stack(
                    children = [
                        render.Box(width = ROW_WIDTH, height = 8),
                        render.Padding(
                            pad = (min(plane_x - title_width, title_x), 0, 0, 0),
                            child = banner,
                        ),
                        render.Padding(pad = (plane_x, 1, 0, 0), child = plane),
                    ],
                ),
                bodies[i],
            ],
        ))
    return frames + [frames[-1]] * hold_frames

def bar_rows(rows, bar_color):
    """Labels and counts over bars that grow to their share of the leader."""
    labels = [
        render.Box(
            width = ROW_WIDTH,
            height = ROW_HEIGHT,
            child = render.Row(
                expanded = True,
                main_align = "space_between",
                children = [
                    render.Text(content = label, color = "#FFFFFF", font = "tom-thumb"),
                    render.Text(content = str(count), color = "#FFFFFF", font = "tom-thumb"),
                ],
            ),
        )
        for label, count in rows
    ]
    top = rows[0][1]
    return [
        render.Column(
            children = [
                render.Stack(
                    children = [
                        render.Box(
                            width = max(1, ROW_WIDTH * row[1] * i // (top * INTRO_FRAMES)),
                            height = ROW_HEIGHT - 1,
                            color = bar_color,
                        ),
                        label,
                    ],
                )
                for row, label in zip(rows, labels)
            ],
        )
        for i in range(INTRO_FRAMES + 1)
    ]

def logo_columns(airlines):
    """Logos side by side, busiest first, each over its count."""
    body = render.Row(
        expanded = True,
        main_align = "space_evenly",
        children = [
            render.Column(
                cross_align = "center",
                children = [
                    airline_logo(a),
                    render.Box(width = LOGO_SIZE, height = 2),
                    render.Text(content = str(int(a["count"])), color = "#FFFFFF", font = "tom-thumb"),
                ],
            )
            for a in airlines
        ],
    )
    return [body] * (INTRO_FRAMES + 1)

def airline_logo(airline):
    iata = airline["iata"]
    local = LOCAL_LOGOS.get(iata) or LOCAL_LOGOS.get(airline["icao"])
    if local:
        return render.Image(src = local.readall(), width = LOGO_SIZE, height = LOGO_SIZE)
    if iata:
        rep = http.get("%s/%s.png" % (LOGO_BASE, iata), ttl_seconds = LOGO_TTL)
        if rep.status_code == 200:
            return render.Image(src = rep.body(), width = LOGO_SIZE, height = LOGO_SIZE)
    return render.Box(
        width = LOGO_SIZE,
        height = LOGO_SIZE,
        child = render.Text(content = airline["icao"], color = "#FFAA00", font = "tom-thumb"),
    )

def pixels(art, row_colors):
    """Draws ASCII art, painting "#" in that row's color and "o" in white."""
    return render.Column(
        children = [
            render.Row(
                children = [
                    render.Box(width = 1, height = 1, color = {"#": color, "o": "#FFFFFF"}.get(c, "#0000"))
                    for c in line.elems()
                ],
            )
            for line, color in zip(art, row_colors)
        ],
    )

def message_screen(line1, line2):
    return render.Root(
        child = render.Box(
            child = render.Column(
                cross_align = "center",
                children = [
                    render.Text(content = line1, font = "tom-thumb"),
                    render.Text(content = line2, font = "tom-thumb"),
                ],
            ),
        ),
    )

def get_schema():
    return schema.Schema(
        version = "1",
        fields = [
            schema.Text(
                id = "sidecar_url",
                name = "Flightlog URL",
                desc = "Address of the flightlog sidecar, e.g. http://flightlog-bwhite1772.internal:8470",
                icon = "database",
                default = "",
            ),
            schema.Text(
                id = "display_mi",
                name = "Overhead radius (miles)",
                desc = "Only count aircraft that came this close (default: 2)",
                icon = "crosshairs",
                default = DEFAULT_DISPLAY_MI,
            ),
            schema.Dropdown(
                id = "hours",
                name = "Time window",
                desc = "How far back to count flights (default: 6 hours)",
                icon = "clock",
                default = DEFAULT_HOURS,
                options = [
                    schema.Option(display = "Last %s hours" % h, value = h)
                    for h in ["3", "6", "12", "24"]
                ],
            ),
            schema.Dropdown(
                id = "hold_sec",
                name = "Seconds per screen",
                desc = "How long each screen stays still to be read (default: 5)",
                icon = "stopwatch",
                default = DEFAULT_HOLD_SEC,
                options = [
                    schema.Option(display = "%s seconds" % n, value = n)
                    for n in ["3", "5", "7", "10"]
                ],
            ),
            schema.Dropdown(
                id = "show_every",
                name = "Show every",
                desc = "How often to appear, for about 2 minutes each time. Set the app's refresh interval to 0 to use this.",
                icon = "hourglass",
                default = DEFAULT_SHOW_EVERY,
                options = [
                    schema.Option(display = "Every rotation", value = "0"),
                    schema.Option(display = "15 minutes", value = "15"),
                    schema.Option(display = "30 minutes", value = "30"),
                    schema.Option(display = "60 minutes", value = "60"),
                ],
            ),
        ],
    )
