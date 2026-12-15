"""Leakage-aware historical and live-report features for TransitMind."""
from __future__ import annotations

import numpy as np
import pandas as pd

LEVEL_SCORE = {"low": 0.0, "moderate": 1.0, "high": 2.0, "overcrowded": 3.0}


def add_time_features(frame: pd.DataFrame, timestamp_col: str = "observed_at") -> pd.DataFrame:
    """Add cyclical local-time features. Convert UTC to agency timezone before calling."""
    out = frame.copy()
    ts = pd.to_datetime(out[timestamp_col], utc=True)
    hour = ts.dt.hour + ts.dt.minute / 60
    dow = ts.dt.dayofweek
    out["hour_sin"] = np.sin(2 * np.pi * hour / 24)
    out["hour_cos"] = np.cos(2 * np.pi * hour / 24)
    out["dow_sin"] = np.sin(2 * np.pi * dow / 7)
    out["dow_cos"] = np.cos(2 * np.pi * dow / 7)
    out["is_weekend"] = (dow >= 5).astype("int8")
    out["is_morning_peak"] = ((hour >= 7) & (hour < 10)).astype("int8")
    out["is_evening_peak"] = ((hour >= 16) & (hour < 20)).astype("int8")
    return out


def add_rolling_history(history: pd.DataFrame, window: int = 18) -> pd.DataFrame:
    """Past-only rolling mean per route/stop; shift(1) prevents target leakage."""
    out = history.copy()
    out["observed_at"] = pd.to_datetime(out.observed_at, utc=True)
    out = out.sort_values(["route_id", "stop_id", "observed_at"])
    group = out.groupby(["route_id", "stop_id"], sort=False)
    for column in ("occupancy_ratio", "wait_time_min", "headway_min"):
        out[f"{column}_rolling_mean"] = group[column].transform(
            lambda values: values.shift(1).rolling(window=window, min_periods=3).mean())
    return add_time_features(out)


def summarize_live_reports(reports: pd.DataFrame, as_of: pd.Timestamp,
                           half_life_min: float = 20.0, max_age_min: float = 120.0) -> pd.DataFrame:
    """Return one fused summary per route-stop using age and agreement weights.

    Base trust is 1.0. The report's final weight is exponential time decay times
    base trust. Agreement discounts a report that is isolated from corroborating
    reports. Outliers are bounded by the natural 0..3 score range.
    """
    if reports.empty:
        return pd.DataFrame(columns=["route_id", "stop_id", "live_crowding_score", "live_report_count",
                                     "report_recency_min", "live_score_variance", "live_agreement"])
    data = reports.loc[reports.report_type == "crowding"].copy()
    if data.empty:
        return pd.DataFrame(columns=["route_id", "stop_id", "live_crowding_score", "live_report_count",
                                     "report_recency_min", "live_score_variance", "live_agreement"])
    data["reported_at"] = pd.to_datetime(data.reported_at, utc=True)
    now = pd.Timestamp(as_of)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    data["report_recency_min"] = (now - data.reported_at).dt.total_seconds() / 60
    data = data[(data.report_recency_min >= 0) & (data.report_recency_min <= max_age_min)].copy()
    if data.empty:
        return pd.DataFrame(columns=["route_id", "stop_id", "live_crowding_score", "live_report_count",
                                     "report_recency_min", "live_score_variance", "live_agreement"])
    data["score"] = data.crowding_level.map(LEVEL_SCORE)
    trust = data["trust_weight"] if "trust_weight" in data else pd.Series(1.0, index=data.index)
    data["trust"] = pd.to_numeric(trust, errors="coerce").fillna(1.0).clip(0, 1)
    data["weight"] = data.trust * np.exp(-np.log(2) * data.report_recency_min / half_life_min)
    # Calculate agreement relative to all recent reports at the same context.
    groups = []
    for (route, stop), part in data.groupby(["route_id", "stop_id"]):
        scores, weights = part.score.to_numpy(float), part.weight.to_numpy(float)
        center = np.average(scores, weights=weights) if weights.sum() else scores.mean()
        variance = np.average((scores - center) ** 2, weights=weights) if weights.sum() else 0.0
        # Confidence rises with corroboration but disagreement reduces the effective signal.
        agreement = float(np.exp(-variance / 1.5))
        groups.append({"route_id": route, "stop_id": stop,
                       "live_crowding_score": float(np.average(scores, weights=weights)) if weights.sum() else float(scores.mean()),
                       "live_report_count": len(part), "report_recency_min": float(part.report_recency_min.min()),
                       "live_score_variance": float(variance), "live_agreement": agreement,
                       "live_signal_strength": float(1 - np.exp(-weights.sum())) * agreement})
    return pd.DataFrame(groups)


def build_training_features(history: pd.DataFrame, reports: pd.DataFrame | None = None) -> pd.DataFrame:
    """Create per-observation features using only reports already submitted."""
    features = add_rolling_history(history)
    if reports is None or reports.empty:
        features["live_crowding_score"] = np.nan
        features["live_report_count"] = 0
        features["report_recency_min"] = np.nan
        features["live_score_variance"] = np.nan
        features["live_agreement"] = 0.0
        features["live_signal_strength"] = 0.0
        return features
    # Process route-stop streams in time order. This preserves chronology and
    # avoids both future leakage and a costly full-table scan per observation.
    reports = reports.copy()
    reports["reported_at"] = pd.to_datetime(reports.reported_at, utc=True)
    features["observed_at"] = pd.to_datetime(features.observed_at, utc=True)
    crowd = reports.loc[reports.report_type == "crowding"].copy()
    crowd["score"] = crowd.crowding_level.map(LEVEL_SCORE)
    trust = crowd["trust_weight"] if "trust_weight" in crowd else pd.Series(1.0, index=crowd.index)
    crowd["trust"] = pd.to_numeric(trust, errors="coerce").fillna(1.0).clip(0, 1)
    rows = []
    for (route, stop), obs in features.groupby(["route_id", "stop_id"], sort=False):
        obs = obs.sort_values("observed_at")
        rep = crowd[(crowd.route_id == route) & (crowd.stop_id == stop)].sort_values("reported_at")
        if rep.empty:
            continue
        rep_rows = list(rep[["reported_at", "score", "trust"]].itertuples(index=False, name=None))
        active: list[tuple[pd.Timestamp, float, float]] = []
        pointer = 0
        for ts in obs.observed_at:
            while pointer < len(rep_rows) and rep_rows[pointer][0] <= ts:
                active.append(rep_rows[pointer])
                pointer += 1
            active = [item for item in active if (ts - item[0]).total_seconds() <= 120 * 60]
            if not active:
                continue
            ages = np.array([(ts - item[0]).total_seconds() / 60 for item in active])
            scores = np.array([item[1] for item in active], dtype=float)
            weights = np.array([item[2] for item in active]) * np.exp(-np.log(2) * ages / 20.0)
            center = float(np.average(scores, weights=weights)) if weights.sum() else float(scores.mean())
            variance = float(np.average((scores - center) ** 2, weights=weights)) if weights.sum() else 0.0
            agreement = float(np.exp(-variance / 1.5))
            rows.append({"route_id": route, "stop_id": stop, "observed_at": ts,
                         "live_crowding_score": center, "live_report_count": len(active),
                         "report_recency_min": float(ages.min()), "live_score_variance": variance,
                         "live_agreement": agreement,
                         "live_signal_strength": float(1 - np.exp(-weights.sum())) * agreement})
    if rows:
        features = features.merge(pd.DataFrame(rows), on=["route_id", "stop_id", "observed_at"], how="left")
    else:
        features["live_crowding_score"] = np.nan
        features["live_report_count"] = 0
        features["report_recency_min"] = np.nan
        features["live_score_variance"] = np.nan
        features["live_agreement"] = 0.0
        features["live_signal_strength"] = 0.0
    features["live_report_count"] = features.live_report_count.fillna(0).astype(int)
    features["live_signal_strength"] = features.live_signal_strength.fillna(0.0)
    features["live_agreement"] = features.live_agreement.fillna(0.0)
    return features
