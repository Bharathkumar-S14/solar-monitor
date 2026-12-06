"""Reads the data line from your ESP32 and sends it to the online dashboard.

Run it from the solar-monitor folder (virtual environment on):   python bridge.py
Your Mac must be on the same Wi-Fi as the ESP32. Stop it with Ctrl + C.
"""
import json
import time
import urllib.request
import uuid

BOARD_IP = "http://172.17.128.77"
DASHBOARD = "https://solar-monitor-ee6t.onrender.com/api"
BOARD_NAME = "Real-Panel-1"                                   # the name shown on the dashboard
INTERVAL = 10                                                 # seconds between readings

# Which number in the line is which, counting from 1.
# Line example: 28,140,81,993,0,0.46,0.021,0.01,0.1,LOW
# CHECK THESE against a multimeter before you trust the dashboard numbers.
VOLTAGE_COL = 6
CURRENT_COL = 7

SEND_PHOTO = True      # set to True to also send the camera photo
PHOTO_EVERY = 300       # seconds between photos


def get(url, timeout=20):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def post_json(path, body):
    req = urllib.request.Request(DASHBOARD + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=60).read()


def parse_line(text):
    """Return {'voltage':..., 'current':...} or None when the board has no data yet."""
    parts = [p.strip() for p in text.strip().split(",")]
    if len(parts) < max(VOLTAGE_COL, CURRENT_COL):
        return None
    return {"voltage": float(parts[VOLTAGE_COL - 1]), "current": float(parts[CURRENT_COL - 1])}


def send_photo():
    jpg = get(BOARD_IP + "/capture", timeout=30)
    boundary = uuid.uuid4().hex
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="capture.jpg"\r\n'
            f'Content-Type: image/jpeg\r\n\r\n').encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{DASHBOARD}/boards/{BOARD_NAME}/images", head + jpg + tail,
                                 {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    urllib.request.urlopen(req, timeout=60).read()


def main():
    last_photo = 0
    print(f"Reading {BOARD_IP}/data and sending to {DASHBOARD} as '{BOARD_NAME}'. Press Ctrl + C to stop.")
    while True:
        try:
            raw = get(BOARD_IP + "/data").decode(errors="ignore").strip()
            values = parse_line(raw)
            if values is None:
                print("Board says:", raw)
            else:
                post_json("/readings", {"board_name": BOARD_NAME, **values})
                print("Sent", values, "| line:", raw)
                if SEND_PHOTO and time.time() - last_photo > PHOTO_EVERY:
                    send_photo()
                    last_photo = time.time()
                    print("Photo sent")
        except Exception as e:  # keep running even if the Wi-Fi or website hiccups
            print("Problem:", e)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
