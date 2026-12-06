"""Solar board monitor backend.  Run from this folder:  uvicorn main:app --reload"""
import csv
import io
import math
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from health import classify_image, diagnose

BASE = Path(__file__).parent
DB_PATH = BASE / "solar.db"
UPLOADS = BASE / "uploads"
FRONTEND = BASE.parent / "frontend"
OFFLINE_AFTER_SEC = int(os.getenv("OFFLINE_AFTER_SEC", "60"))
UPLOADS.mkdir(exist_ok=True)

app = FastAPI(title="Solar Board Monitor")


# ---------- database ----------
# On Render, set DATABASE_URL to the PostgreSQL address. On your Mac (no DATABASE_URL) it uses a SQLite file.
DATABASE_URL = os.getenv("DATABASE_URL", "")
USE_PG = DATABASE_URL.startswith("postgres")
if USE_PG:
    import psycopg
    from psycopg.rows import dict_row


class PgConn:
    """Lets the same code run on PostgreSQL: converts ? placeholders to %s."""

    def __init__(self, con):
        self.con = con

    def execute(self, sql, params=()):
        return self.con.execute(sql.replace("?", "%s"), params)


@contextmanager
def db():
    if USE_PG:
        with psycopg.connect(DATABASE_URL, row_factory=dict_row) as con:  # commits and closes at the end
            yield PgConn(con)
    else:
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()


ID = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY"
SCHEMA = [
    f"""CREATE TABLE IF NOT EXISTS boards(
        id {ID}, name TEXT UNIQUE NOT NULL,
        panel_type TEXT DEFAULT 'mono', rated_power DOUBLE PRECISION DEFAULT 100, location TEXT DEFAULT '')""",
    f"""CREATE TABLE IF NOT EXISTS readings(
        id {ID}, board_id INTEGER NOT NULL, ts TEXT NOT NULL,
        voltage DOUBLE PRECISION, current DOUBLE PRECISION, power DOUBLE PRECISION,
        temperature DOUBLE PRECISION, irradiance DOUBLE PRECISION, efficiency DOUBLE PRECISION)""",
    "CREATE INDEX IF NOT EXISTS idx_readings ON readings(board_id, ts)",
    f"""CREATE TABLE IF NOT EXISTS images(
        id {ID}, board_id INTEGER NOT NULL, ts TEXT NOT NULL,
        file TEXT NOT NULL, label TEXT, confidence DOUBLE PRECISION)""",
    f"""CREATE TABLE IF NOT EXISTS alerts(
        id {ID}, board_id INTEGER NOT NULL, ts TEXT NOT NULL,
        type TEXT NOT NULL, message TEXT NOT NULL, resolved INTEGER DEFAULT 0)""",
]
with db() as con:
    for statement in SCHEMA:
        con.execute(statement)


# ---------- helpers ----------
def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def get_board(con, name):
    b = con.execute("SELECT * FROM boards WHERE name=?", (name,)).fetchone()
    if not b:
        raise HTTPException(404, f"Board '{name}' not found.")
    return b


def efficiency_of(power, rated, irradiance):
    """% of expected output. Uses irradiance (W/m2) when the board sends it, else the rated power."""
    if irradiance is not None:
        if irradiance < 50:
            return None
        return round(power / (rated * irradiance / 1000) * 100, 1)
    return round(power / rated * 100, 1) if rated else None


def is_daytime(ts):
    return 8 <= datetime.fromisoformat(ts).hour < 16


def status_of(ts):
    if not ts:
        return "no data"
    age = (datetime.now() - datetime.fromisoformat(ts)).total_seconds()
    return "online" if age <= OFFLINE_AFTER_SEC else "offline"


def latest_reading(con, board_id):
    return con.execute("SELECT * FROM readings WHERE board_id=? ORDER BY ts DESC LIMIT 1", (board_id,)).fetchone()


def latest_label(con, board_id):
    r = con.execute("SELECT label FROM images WHERE board_id=? ORDER BY ts DESC LIMIT 1", (board_id,)).fetchone()
    return r["label"] if r else None


def raise_alert(con, board_id, ts, kind, message):
    open_alert = con.execute(
        "SELECT 1 FROM alerts WHERE board_id=? AND type=? AND resolved=0", (board_id, kind)).fetchone()
    if not open_alert:
        con.execute("INSERT INTO alerts(board_id, ts, type, message) VALUES(?,?,?,?)", (board_id, ts, kind, message))


# ---------- models ----------
class BoardIn(BaseModel):
    name: str
    panel_type: str = "mono"
    rated_power: float = 100
    location: str = ""


class ReadingIn(BaseModel):
    board_name: str
    voltage: float
    current: float
    temperature: Optional[float] = None
    irradiance: Optional[float] = None
    timestamp: Optional[str] = None


# ---------- boards ----------
@app.post("/api/boards")
def add_board(b: BoardIn):
    name = b.name.strip()
    if not name:
        raise HTTPException(400, "Board name is required.")
    with db() as con:
        con.execute(
            """INSERT INTO boards(name, panel_type, rated_power, location) VALUES(?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET panel_type=excluded.panel_type,
               rated_power=excluded.rated_power, location=excluded.location""",
            (name, b.panel_type, b.rated_power, b.location))
    return {"ok": True, "name": name}


@app.get("/api/boards")
def list_boards():
    out = []
    with db() as con:
        for b in con.execute("SELECT * FROM boards ORDER BY name"):
            r = latest_reading(con, b["id"])
            out.append({**dict(b), "status": status_of(r["ts"] if r else None),
                        "latest": dict(r) if r else None, "health_label": latest_label(con, b["id"])})
    return out


@app.get("/api/boards/{name}/latest")
def latest(name: str):
    with db() as con:
        b = get_board(con, name)
        r = latest_reading(con, b["id"])
        status = status_of(r["ts"] if r else None)
        if status == "online":
            d = diagnose(r["efficiency"], latest_label(con, b["id"]), is_daytime(r["ts"]))
        elif status == "offline":
            d = {"status": "offline", "message": "No data received recently. Check the board's power and Wi-Fi."}
        else:
            d = {"status": "unknown", "message": "No readings yet. Start the simulator or connect the board."}
        return {"board": dict(b), "status": status, "reading": dict(r) if r else None, "diagnosis": d}


# ---------- readings ----------
@app.post("/api/readings")
def add_reading(r: ReadingIn):
    ts = r.timestamp or now_iso()
    power = round(r.voltage * r.current, 3)
    with db() as con:
        b = con.execute("SELECT * FROM boards WHERE name=?", (r.board_name,)).fetchone()
        if not b:  # boards register themselves on first reading
            con.execute("INSERT INTO boards(name) VALUES(?)", (r.board_name,))
            b = con.execute("SELECT * FROM boards WHERE name=?", (r.board_name,)).fetchone()
        eff = efficiency_of(power, b["rated_power"], r.irradiance)
        con.execute(
            """INSERT INTO readings(board_id, ts, voltage, current, power, temperature, irradiance, efficiency)
               VALUES(?,?,?,?,?,?,?,?)""",
            (b["id"], ts, r.voltage, r.current, power, r.temperature, r.irradiance, eff))
        day = is_daytime(ts)
        if day and r.current < 0.05:
            raise_alert(con, b["id"], ts, "no_current", "No current during daytime.")
        if r.temperature is not None and r.temperature > 75:
            raise_alert(con, b["id"], ts, "overheat", f"Panel temperature is {r.temperature:.0f} C.")
        if day and eff is not None and r.current >= 0.05 and eff < 50:
            raise_alert(con, b["id"], ts, "low_efficiency", f"Efficiency dropped to {eff:.0f}%.")
    return {"ok": True, "power": power, "efficiency": eff}


@app.get("/api/boards/{name}/readings")
def readings(name: str, hours: float = 24, limit: int = 1500):
    since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    with db() as con:
        b = get_board(con, name)
        rows = [dict(x) for x in con.execute(
            "SELECT ts, voltage, current, power, temperature, irradiance, efficiency "
            "FROM readings WHERE board_id=? AND ts>=? ORDER BY ts", (b["id"], since))]
    if len(rows) > limit:
        rows = rows[::math.ceil(len(rows) / limit)]
    return rows


@app.get("/api/boards/{name}/summary")
def summary(name: str):
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    with db() as con:
        b = get_board(con, name)
        rows = con.execute(
            "SELECT ts, power, efficiency FROM readings WHERE board_id=? AND ts>=? ORDER BY ts",
            (b["id"], midnight)).fetchall()
    energy = 0.0
    for a, c in zip(rows, rows[1:]):
        dt = (datetime.fromisoformat(c["ts"]) - datetime.fromisoformat(a["ts"])).total_seconds()
        if 0 < dt <= 600:  # ignore gaps when the board was offline
            energy += (a["power"] + c["power"]) / 2 * dt / 3600
    effs = [r["efficiency"] for r in rows if r["efficiency"] is not None]
    return {"energy_wh_today": round(energy, 1),
            "peak_power_today": max((r["power"] for r in rows), default=0),
            "avg_efficiency_today": round(sum(effs) / len(effs), 1) if effs else None,
            "readings_today": len(rows)}


@app.get("/api/boards/{name}/export.csv")
def export_csv(name: str, hours: float = 24):
    rows = readings(name, hours=hours, limit=10**9)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["timestamp", "voltage_V", "current_A", "power_W", "temperature_C", "irradiance_Wm2", "efficiency_pct"])
    for r in rows:
        w.writerow([r["ts"], r["voltage"], r["current"], r["power"], r["temperature"], r["irradiance"], r["efficiency"]])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


# ---------- camera images ----------
@app.post("/api/boards/{name}/images")
async def upload_image(name: str, file: UploadFile = File(...), label: str = Form("")):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise HTTPException(400, "Upload a JPG, PNG or WEBP image.")
    fname = f"{uuid.uuid4().hex}{ext}"
    (UPLOADS / fname).write_bytes(await file.read())
    lab, conf = (label, 1.0) if label else classify_image(UPLOADS / fname)
    with db() as con:
        b = get_board(con, name)
        con.execute("INSERT INTO images(board_id, ts, file, label, confidence) VALUES(?,?,?,?,?)",
                    (b["id"], now_iso(), fname, lab, conf))
        if lab == "damaged":
            raise_alert(con, b["id"], now_iso(), "damaged", "Camera image shows physical damage.")
        elif lab in ("dusty", "bird_droppings"):
            raise_alert(con, b["id"], now_iso(), "dirty", "Camera image shows dirt on the panel.")
    return {"ok": True, "label": lab, "confidence": conf}


@app.get("/api/boards/{name}/images")
def list_images(name: str, limit: int = 12):
    with db() as con:
        b = get_board(con, name)
        return [{**dict(x), "url": f"/uploads/{x['file']}"} for x in con.execute(
            "SELECT * FROM images WHERE board_id=? ORDER BY ts DESC LIMIT ?", (b["id"], limit))]


# ---------- alerts ----------
@app.get("/api/alerts")
def list_alerts(board: Optional[str] = None, resolved: Optional[bool] = None):
    q = "SELECT a.*, b.name AS board_name FROM alerts a JOIN boards b ON b.id=a.board_id WHERE 1=1"
    args = []
    if board:
        q += " AND b.name=?"
        args.append(board)
    if resolved is not None:
        q += " AND a.resolved=?"
        args.append(int(resolved))
    with db() as con:
        return [dict(x) for x in con.execute(q + " ORDER BY a.ts DESC LIMIT 100", args)]


@app.post("/api/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: int):
    with db() as con:
        con.execute("UPDATE alerts SET resolved=1 WHERE id=?", (alert_id,))
    return {"ok": True}


# ---------- static files (must stay last) ----------
app.mount("/uploads", StaticFiles(directory=UPLOADS), name="uploads")
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
