"""Fake board data. Stands in for the real hardware until it is ready.

  python simulator.py --backfill 24     # fill the last 24 hours, then keep sending live data
  python simulator.py                   # live data only (one reading every 5 s per board)
"""
import argparse
import json
import math
import random
import time
import urllib.request
from datetime import datetime, timedelta

API = "https://solar-monitor-ee6t.onrender.com/api"

# name -> (rated watts, output factor). Lower factor = dirtier or shaded panel.
BOARDS = {"Panel-A1": (100, 0.97), "Panel-A2": (100, 0.70), "Roof-East-02": (150, 0.88)}


def post(path, body):
    req = urllib.request.Request(API + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5).read()


def reading(name, when):
    rated, factor = BOARDS[name]
    h = when.hour + when.minute / 60
    sun = max(0.0, math.sin(math.pi * (h - 6) / 12)) if 6 <= h <= 18 else 0.0  # 0..1 day curve
    cloud = random.uniform(0.9, 1.0)
    irradiance = round(1000 * sun * cloud, 1)
    voltage = round(max(0.0, 18.2 - 3 * (1 - sun) + random.gauss(0, 0.1)) if sun > 0.02 else 0.0, 2)
    current = round(max(0.0, rated / 18.2 * sun * cloud * factor + random.gauss(0, 0.02)) if sun > 0.02 else 0.0, 3)
    temp = round(27 + 22 * sun + random.gauss(0, 0.6), 1)
    return {"board_name": name, "voltage": voltage, "current": current, "temperature": temp,
            "irradiance": irradiance, "timestamp": when.isoformat(timespec="seconds")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", type=float, default=0, help="hours of history to create first")
    ap.add_argument("--interval", type=float, default=5, help="seconds between live readings")
    a = ap.parse_args()

    for name, (rated, _) in BOARDS.items():
        post("/boards", {"name": name, "rated_power": rated, "panel_type": "mono", "location": "Rooftop"})

    if a.backfill:
        t, end = datetime.now() - timedelta(hours=a.backfill), datetime.now()
        count = 0
        while t < end:
            for name in BOARDS:
                post("/readings", reading(name, t))
                count += 1
            t += timedelta(minutes=5)
        print(f"Backfilled {count} readings.")

    print("Sending live readings. Press Ctrl+C to stop.")
    while True:
        for name in BOARDS:
            post("/readings", reading(name, datetime.now()))
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
