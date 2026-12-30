#!/usr/bin/env python3
"""Rebuild airports.json, the ICAO -> IATA airport table flightlog.py loads.

Usage: python3 update_airports.py [airports.csv]

Downloads the public-domain OurAirports list unless given a local copy. Only
needed when an airport gains or changes a code.
"""

import csv
import io
import json
import os
import sys
import urllib.request

URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"

if len(sys.argv) > 1:
    with open(sys.argv[1], encoding="utf-8") as f:
        text = f.read()
else:
    with urllib.request.urlopen(URL, timeout=60) as resp:
        text = resp.read().decode("utf-8")

codes = {}
for row in csv.DictReader(io.StringIO(text, newline="")):
    icao = row["icao_code"] or row["gps_code"]
    iata = row["iata_code"]
    if (row["type"] != "closed" and len(icao) == 4 and icao.isalpha()
            and len(iata) == 3 and iata.isalpha()):
        codes[icao.upper()] = iata.upper()

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "airports.json")
with open(path, "w") as f:
    json.dump(codes, f, indent=0, sort_keys=True)
    f.write("\n")
print("%d airports" % len(codes))
