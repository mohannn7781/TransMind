"""Generate deterministic synthetic TransitMind history and noisy live reports.

Requires pandas and numpy. Example: python generate_data.py --days 120 --seed 7
Writes routes.csv, stops.csv, route_stops.csv, historical_trips.csv, and
live_reports.csv to --output-dir (default: data/).
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def build_network() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    routes = pd.DataFrame([
        {"route_id": "R1", "name": "Central Connector", "mode": "bus", "capacity": 60, "typical_headway_min": 10.0},
        {"route_id": "R2", "name": "Riverside Express", "mode": "bus", "capacity": 48, "typical_headway_min": 15.0},
        {"route_id": "R3", "name": "University Loop", "mode": "bus", "capacity": 40, "typical_headway_min": 8.0},
    ])
    stops = pd.DataFrame([{"stop_id": f"S{i:02d}", "name": name,
                           "latitude": 12.90 + i * .008, "longitude": 77.55 + i * .006}
                          for i, name in enumerate(["Depot", "Market", "Central", "Hospital", "University", "Park", "Terminal"], 1)])
    stop_ids = stops.stop_id.tolist()
    patterns = {"R1": stop_ids[:6], "R2": stop_ids[1:], "R3": [stop_ids[i] for i in [0, 2, 3, 4, 6]]}
    links = []
    for route_id, sequence in patterns.items():
        for n, stop_id in enumerate(sequence, 1):
            links.append({"route_id": route_id, "stop_id": stop_id, "stop_sequence": n,
                          "segment_distance_km": round(1.1 + .35 * ((n + len(route_id)) % 4), 2),
                          "typical_travel_min": round(3.5 + .6 * ((n * 2) % 4), 1)})
    return routes, stops, pd.DataFrame(links)


def demand_multiplier(hour: int, weekday: int) -> float:
    # Two broad commute peaks, with a smaller lunch bump; weekends are flatter.
    if weekday >= 5:
        return 0.62 + 0.16 * np.exp(-((hour - 13) / 4.0) ** 2)
    return (0.58 + 0.88 * np.exp(-((hour - 8) / 2.0) ** 2)
            + 0.78 * np.exp(-((hour - 17.5) / 2.4) ** 2)
            + 0.18 * np.exp(-((hour - 13) / 3.0) ** 2))


def generate(days: int, seed: int, now: str | None = None) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    routes, stops, route_stops = build_network()
    end = pd.Timestamp(now or "2026-01-01 00:00")
    end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
    start = end - pd.Timedelta(days=days)
    # Ten-minute observations provide sufficient within-day variation for baseline models.
    times = pd.date_range(start.ceil("10min"), end.floor("10min"), freq="10min", inclusive="left")
    route_by_id = routes.set_index("route_id")
    observations = []
    for link in route_stops.itertuples(index=False):
        route = route_by_id.loc[link.route_id]
        route_factor = {"R1": 1.00, "R2": 0.76, "R3": 1.16}[link.route_id]
        # Stop-specific attraction creates realistic demand variance within routes.
        stop_factor = 1.0 + (int(link.stop_id[1:]) % 4) * .11
        for ts in times:
            hour = ts.hour + ts.minute / 60
            weekend = ts.weekday() >= 5
            peak = demand_multiplier(ts.hour, ts.weekday())
            mean_occ = np.clip(.28 * route_factor * stop_factor * peak, .06, 1.42)
            occ = float(np.clip(rng.normal(mean_occ, .13 + .035 * peak), .03, 1.65))
            # Vehicle bunching produces short and long realized gaps around schedule.
            scheduled_headway = float(route.typical_headway_min)
            headway = max(2.0, rng.normal(scheduled_headway, scheduled_headway * (.13 if peak > 1.0 else .07)))
            traffic = max(0.0, rng.normal(.7 + .75 * (peak > 1.15), .65))
            dwell = max(.25, rng.normal(.55 + .9 * occ, .25))
            travel = max(1.0, float(link.typical_travel_min) * (1 + traffic / 12) + rng.normal(0, .7))
            wait = max(0.0, headway * rng.uniform(.35, .72) + traffic * .25)
            crowd = "low" if occ < .45 else "moderate" if occ < .75 else "high" if occ < 1.0 else "overcrowded"
            observations.append({"route_id": link.route_id, "stop_id": link.stop_id, "observed_at": ts,
                                "scheduled_at": ts + pd.Timedelta(minutes=scheduled_headway),
                                "actual_arrival_at": ts + pd.Timedelta(minutes=headway),
                                "headway_min": round(headway, 2), "travel_time_min": round(travel, 2),
                                "dwell_time_min": round(dwell, 2), "passenger_count": round(occ * route.capacity),
                                "capacity": int(route.capacity), "occupancy_ratio": round(occ, 4),
                                "crowding_level": crowd, "wait_time_min": round(wait, 2), "is_weekend": weekend})
    history = pd.DataFrame(observations)

    # Sample roughly one report per route-stop per 90 minutes. Some are stale,
    # exaggerated, contradictory, or duplicate-like; downstream features should dampen these.
    reports = []
    for link in route_stops.itertuples(index=False):
        subset = history[(history.route_id == link.route_id) & (history.stop_id == link.stop_id)].reset_index(drop=True)
        for idx in range(0, len(subset), 9):
            row = subset.iloc[idx]
            if rng.random() > .78:
                continue
            level = row.crowding_level
            # 15% noisy labels, with occasional two-level exaggeration.
            if rng.random() < .15:
                level = rng.choice(["low", "moderate", "high", "overcrowded"])
            reports.append({"route_id": link.route_id, "stop_id": link.stop_id,
                            "reported_at": row.observed_at + pd.Timedelta(minutes=int(rng.integers(0, 4))),
                            "report_type": "crowding", "crowding_level": level, "delay_min": np.nan,
                            "reporter_token": f"user-{rng.integers(1, 121):03d}"})
            if rng.random() < .18:
                reports.append({"route_id": link.route_id, "stop_id": link.stop_id,
                                "reported_at": row.observed_at + pd.Timedelta(minutes=int(rng.integers(0, 6))),
                                "report_type": "delay", "crowding_level": np.nan,
                                "delay_min": round(max(0, rng.normal(3.5 + row.headway_min * .12, 4.0)), 1),
                                "reporter_token": f"user-{rng.integers(1, 121):03d}"})
    live_reports = pd.DataFrame(reports)
    return {"routes": routes, "stops": stops, "route_stops": route_stops,
            "historical_trips": history, "live_reports": live_reports}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=120)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output-dir", type=Path, default=Path("data"))
    parser.add_argument("--now", help="End timestamp (ISO-8601); defaults to a fixed UTC anchor for reproducibility")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be at least 1")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in generate(args.days, args.seed, args.now).items():
        frame.to_csv(args.output_dir / f"{name}.csv", index=False)
        print(f"{name}: {len(frame):,} rows")


if __name__ == "__main__":
    main()
