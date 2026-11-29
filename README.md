# Solar Board Monitor

A web dashboard that tracks the current, voltage, power and efficiency of solar panel boards, and checks panel health from a camera image. Each board is identified by its unique name (for example `Panel-A1`).

**Flow:** board and sensors, then `POST /api/readings`, then SQLite database, then live dashboard.

## Run it (macOS / zsh)

```bash
cd solar-monitor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cd backend
uvicorn main:app --reload
```

Open http://127.0.0.1:8000 for the dashboard and http://127.0.0.1:8000/docs for the interactive API docs.

In a second terminal, start fake data (activate the same virtual environment first):

```bash
cd solar-monitor
python simulator.py --backfill 24
```

## Features

- Board list with online/offline status and live power
- Board page: current, voltage, power, efficiency, temperature, energy today, peak power
- History chart (1 hour, 24 hours, 7 days) and CSV download
- Camera health: upload an image, see its label and history
- Combined diagnosis: efficiency plus camera label (for example "Output is low and the camera sees dirt. Clean the panel.")
- Alerts: no current in daytime, overheating, low efficiency, dirty or damaged panel

## Retrieving the data

| Endpoint | What it returns |
|---|---|
| `GET /api/boards` | All boards with status and latest reading |
| `GET /api/boards/{name}/latest` | Latest reading, status and diagnosis |
| `GET /api/boards/{name}/readings?hours=24` | Readings for charts |
| `GET /api/boards/{name}/summary` | Energy today, peak power, average efficiency |
| `GET /api/boards/{name}/export.csv?hours=24` | CSV download |
| `GET /api/boards/{name}/images` | Camera images with health labels |
| `GET /api/alerts?board=Panel-A1&resolved=false` | Open alerts |

Example: `curl http://127.0.0.1:8000/api/boards/Panel-A1/latest`

## Data format for the hardware side

The board (or the teammate building it) sends this every 5 to 30 seconds:

```
POST /api/readings
{ "board_name": "Panel-A1", "voltage": 18.4, "current": 2.1,
  "temperature": 41.5, "irradiance": 820 }
```

`temperature` (C) and `irradiance` (W/m2) are optional. `timestamp` is optional too, and the server uses its own time when it is missing. Power and efficiency are calculated on the server. Without irradiance, efficiency is power divided by the rated power. A board that sends a reading for a new name is registered automatically.

Camera image:

```
POST /api/boards/Panel-A1/images     (multipart form, field "file")
```

## Camera health model

`backend/health.py` has a `classify_image` stub that returns `unknown`. Train a classifier (clean, dusty, bird_droppings, shaded, damaged) and plug it in there. Until then, choose a label by hand in the upload form to test the whole flow.

## Next steps

- Login with admin and viewer roles
- Compare several boards on one chart
- Anomaly detection and power forecasting
- Deploy to Render or Railway with PostgreSQL
