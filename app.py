"""Dependency-free local TransitMind demo. Run: python app.py"""
from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DB = ROOT / "transitmind.sqlite3"
LEVELS = ["Low", "Moderate", "High", "Overcrowded"]
SCORE = {name.lower(): i for i, name in enumerate(LEVELS)}
ROUTES = [
    ("R1", "Central Connector", "10 min", 60),
    ("R2", "Riverside Express", "15 min", 48),
    ("R3", "University Loop", "8 min", 40),
]
STOPS = [(f"S{i:02d}", n) for i, n in enumerate(["Depot", "Market Square", "Central Station", "City Hospital", "University Gate", "Riverside Park", "East Terminal"], 1)]
ROUTE_STOPS = {"R1": ["S01", "S02", "S03", "S04", "S05", "S06"], "R2": ["S02", "S03", "S04", "S05", "S06", "S07"], "R3": ["S01", "S03", "S04", "S05", "S07"]}


def db_connect():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db_connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS live_reports (
            report_id INTEGER PRIMARY KEY AUTOINCREMENT, route_id TEXT NOT NULL, stop_id TEXT NOT NULL,
            reported_at TEXT NOT NULL, report_type TEXT NOT NULL, crowding_level TEXT, delay_min REAL,
            reporter_token TEXT NOT NULL, trust_weight REAL NOT NULL DEFAULT 1.0
        );
        CREATE TABLE IF NOT EXISTS predictions (
            prediction_id INTEGER PRIMARY KEY AUTOINCREMENT, route_id TEXT NOT NULL, stop_id TEXT NOT NULL,
            predicted_for TEXT NOT NULL, created_at TEXT NOT NULL, crowding_level TEXT NOT NULL,
            occupancy_ratio REAL NOT NULL, wait_time_min REAL NOT NULL, confidence REAL NOT NULL,
            live_report_count INTEGER NOT NULL
        );
        """)


def context(route_id: str, stop_id: str):
    route = next((r for r in ROUTES if r[0] == route_id), None)
    stop = next((s for s in STOPS if s[0] == stop_id), None)
    if not route or not stop or stop_id not in ROUTE_STOPS.get(route_id, []):
        return None
    return route, stop


def prediction(route_id: str, stop_id: str):
    found = context(route_id, stop_id)
    if not found:
        return None
    route, stop = found
    now = datetime.now(timezone.utc)
    # Lightweight contextual prior: commute peaks + route/stop demand profile.
    service_time = now.astimezone(ZoneInfo("Asia/Kolkata"))
    hour = service_time.hour + service_time.minute / 60
    morning = math.exp(-((hour - 8) / 2.1) ** 2)
    evening = math.exp(-((hour - 17.5) / 2.6) ** 2)
    commute = (0.52 + 0.45 * morning + 0.40 * evening) if service_time.weekday() < 5 else 0.55
    route_factor = {"R1": 1.0, "R2": .78, "R3": 1.12}[route_id]
    stop_factor = 1 + (int(stop_id[1:]) % 4) * .09
    prior = min(1.25, .25 * commute * route_factor * stop_factor)
    with db_connect() as db:
        cutoff = datetime.fromtimestamp(now.timestamp() - 120 * 60, tz=timezone.utc).isoformat()
        rows = db.execute("SELECT * FROM live_reports WHERE route_id=? AND stop_id=? AND reported_at>=? ORDER BY reported_at DESC",
                          (route_id, stop_id, cutoff)).fetchall()
    weighted_scores, weight_sum, recencies, delay_weighted = [], 0.0, [], []
    for report in rows:
        age = max(0.0, (now.timestamp() - datetime.fromisoformat(report["reported_at"]).timestamp()) / 60)
        weight = report["trust_weight"] * math.exp(-math.log(2) * age / 20)
        recencies.append(age)
        if report["report_type"] == "crowding":
            weighted_scores.append((SCORE[report["crowding_level"]], weight))
            weight_sum += weight
        elif report["report_type"] == "delay":
            delay_weighted.append((report["delay_min"], weight))
    if weighted_scores:
        live = sum(s * w for s, w in weighted_scores) / max(1e-9, sum(w for _, w in weighted_scores))
        variance = sum(w * (s-live) ** 2 for s, w in weighted_scores) / max(1e-9, sum(w for _, w in weighted_scores))
        # Reports influence prior more as independent signal accumulates; disagreement cuts weight.
        signal = (1 - math.exp(-weight_sum)) * math.exp(-variance / 1.5)
        occupancy = max(.05, min(1.5, prior + (live / 3 - prior) * signal))
    else:
        signal, occupancy = 0.0, prior
    crowd_idx = 0 if occupancy < .45 else 1 if occupancy < .75 else 2 if occupancy < 1 else 3
    base_headway = float(route[2].split()[0])
    delay = sum(value * weight for value, weight in delay_weighted) / max(1e-9, sum(w for _, w in delay_weighted)) if delay_weighted else 0.0
    # Expected random-arrival wait plus recent delay, capped for a useful display.
    wait = min(60.0, base_headway / 2 + max(0, delay) * min(1.0, sum(w for _, w in delay_weighted)))
    confidence = min(.94, .48 + .32 * signal + .04 * min(3, len(rows)))
    result = {"route_id": route_id, "route_name": route[1], "stop_id": stop_id, "stop_name": stop[1],
              "crowding_level": LEVELS[crowd_idx], "occupancy_pct": round(occupancy * 100),
              "wait_time_min": round(wait, 1), "arrival_window": f"{max(1, round(wait)-2)}–{round(wait)+3} min",
              "confidence": round(confidence, 2), "report_count": len(rows),
              "report_recency_min": round(min(recencies), 1) if recencies else None,
              "updated_at": now.isoformat(), "prior_occupancy_pct": round(prior * 100)}
    with db_connect() as db:
        db.execute("INSERT INTO predictions(route_id,stop_id,predicted_for,created_at,crowding_level,occupancy_ratio,wait_time_min,confidence,live_report_count) VALUES(?,?,?,?,?,?,?,?,?)",
                   (route_id, stop_id, now.isoformat(), now.isoformat(), result["crowding_level"], occupancy, wait, confidence, len(rows)))
    return result


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, value, content_type="application/json; charset=utf-8"):
        body = value if isinstance(value, bytes) else (json.dumps(value).encode() if content_type.startswith("application/json") else value.encode())
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204); self.send_header("Access-Control-Allow-Origin", "*"); self.send_header("Access-Control-Allow-Headers", "Content-Type"); self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS"); self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path == "/api/routes":
            self.respond(200, [{"route_id": r[0], "name": r[1], "headway_min": int(r[2].split()[0]), "capacity": r[3],
                                "stops": [{"stop_id": sid, "name": dict(STOPS)[sid]} for sid in ROUTE_STOPS[r[0]]]} for r in ROUTES]); return
        if parsed.path == "/api/predict":
            route_id, stop_id = query.get("route_id", [""])[0], query.get("stop_id", [""])[0]
            result = prediction(route_id, stop_id)
            self.respond(200 if result else 400, result or {"error": "Choose a stop on this route."}); return
        if parsed.path == "/api/analytics/hotspots":
            hotspots = []
            for route in ROUTES:
                for stop in ROUTE_STOPS[route[0]]:
                    p = prediction(route[0], stop)
                    if p: hotspots.append(p)
            hotspots.sort(key=lambda x: (x["occupancy_pct"], x["wait_time_min"]), reverse=True)
            self.respond(200, {"hotspots": hotspots[:8], "updated_at": datetime.now(timezone.utc).isoformat()}); return
        if parsed.path == "/api/health":
            self.respond(200, {"status": "ok", "storage": "sqlite", "mode": "local demo"}); return
        if parsed.path == "/" or parsed.path == "/index.html":
            file, mime = WEB / "index.html", "text/html; charset=utf-8"
        elif parsed.path.startswith("/assets/"):
            file = WEB / parsed.path.lstrip("/")
            mime = "text/css; charset=utf-8" if file.suffix == ".css" else "text/javascript; charset=utf-8"
        else:
            self.respond(404, {"error": "Not found"}); return
        try:
            self.respond(200, file.read_bytes(), mime)
        except OSError:
            self.respond(404, {"error": "Website files not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/api/reports":
            self.respond(404, {"error": "Not found"}); return
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            route_id, stop_id = payload.get("route_id", ""), payload.get("stop_id", "")
            if not context(route_id, stop_id): raise ValueError("Choose a stop on this route.")
            report_type = payload.get("report_type")
            if report_type == "crowding":
                level = str(payload.get("crowding_level", "")).lower()
                if level not in SCORE: raise ValueError("Select a crowding level.")
                delay = None
            elif report_type == "delay":
                level = None
                delay = float(payload.get("delay_min", 0))
                if not 0 <= delay <= 180: raise ValueError("Delay must be between 0 and 180 minutes.")
            else: raise ValueError("Report type must be crowding or delay.")
            now = datetime.now(timezone.utc)
            token = self.client_address[0]
            with db_connect() as db:
                recent = db.execute("SELECT COUNT(*) FROM live_reports WHERE reporter_token=? AND reported_at>=?", (token, now.timestamp()-60)).fetchone()[0]
                if recent >= 5: raise ValueError("Please wait a moment before sending another report.")
                db.execute("INSERT INTO live_reports(route_id,stop_id,reported_at,report_type,crowding_level,delay_min,reporter_token,trust_weight) VALUES(?,?,?,?,?,?,?,?)",
                           (route_id, stop_id, now.isoformat(), report_type, level, delay, token, 1.0))
            self.respond(201, {"ok": True, "prediction": prediction(route_id, stop_id)})
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.respond(400, {"error": str(exc)})

    def log_message(self, fmt, *args):
        print(f"{self.log_date_time_string()} {fmt % args}")


if __name__ == "__main__":
    init_db()
    server = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    print("TransitMind is running at http://127.0.0.1:8000 (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped TransitMind.")
