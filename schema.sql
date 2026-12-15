-- TransitMind core schema (PostgreSQL 14+). Times are stored as timestamptz
-- in UTC; keep the agency timezone in application configuration.
CREATE TABLE routes (
    route_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'bus',
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    typical_headway_min NUMERIC(6,2) NOT NULL CHECK (typical_headway_min > 0),
    active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE stops (
    stop_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    latitude NUMERIC(9,6),
    longitude NUMERIC(9,6)
);

CREATE TABLE route_stops (
    route_id TEXT NOT NULL REFERENCES routes(route_id) ON DELETE CASCADE,
    stop_id TEXT NOT NULL REFERENCES stops(stop_id) ON DELETE CASCADE,
    stop_sequence INTEGER NOT NULL CHECK (stop_sequence > 0),
    segment_distance_km NUMERIC(7,3),
    typical_travel_min NUMERIC(7,2),
    PRIMARY KEY (route_id, stop_id),
    UNIQUE (route_id, stop_sequence)
);

CREATE TABLE historical_trips (
    observation_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    route_id TEXT NOT NULL REFERENCES routes(route_id),
    stop_id TEXT NOT NULL REFERENCES stops(stop_id),
    observed_at TIMESTAMPTZ NOT NULL,
    scheduled_at TIMESTAMPTZ,
    actual_arrival_at TIMESTAMPTZ,
    headway_min NUMERIC(7,2),
    travel_time_min NUMERIC(7,2),
    dwell_time_min NUMERIC(7,2),
    passenger_count INTEGER CHECK (passenger_count >= 0),
    capacity INTEGER CHECK (capacity > 0),
    occupancy_ratio NUMERIC(6,4) CHECK (occupancy_ratio >= 0),
    crowding_level TEXT CHECK (crowding_level IN ('low','moderate','high','overcrowded')),
    wait_time_min NUMERIC(7,2) CHECK (wait_time_min >= 0),
    is_weekend BOOLEAN NOT NULL,
    UNIQUE (route_id, stop_id, observed_at)
);
CREATE INDEX historical_trips_route_time_idx ON historical_trips(route_id, observed_at);
CREATE INDEX historical_trips_stop_time_idx ON historical_trips(stop_id, observed_at);

CREATE TABLE live_reports (
    report_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    route_id TEXT NOT NULL REFERENCES routes(route_id),
    stop_id TEXT NOT NULL REFERENCES stops(stop_id),
    reported_at TIMESTAMPTZ NOT NULL,
    report_type TEXT NOT NULL CHECK (report_type IN ('crowding','delay')),
    crowding_level TEXT CHECK (crowding_level IN ('low','moderate','high','overcrowded')),
    delay_min NUMERIC(7,2),
    reporter_token TEXT,
    trust_weight NUMERIC(5,4) NOT NULL DEFAULT 1.0 CHECK (trust_weight BETWEEN 0 AND 1),
    CHECK ((report_type = 'crowding' AND crowding_level IS NOT NULL) OR
           (report_type = 'delay' AND delay_min IS NOT NULL))
);
CREATE INDEX live_reports_context_time_idx ON live_reports(route_id, stop_id, reported_at DESC);

CREATE TABLE predictions (
    prediction_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    route_id TEXT NOT NULL REFERENCES routes(route_id),
    stop_id TEXT NOT NULL REFERENCES stops(stop_id),
    predicted_for TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    crowding_level TEXT NOT NULL CHECK (crowding_level IN ('low','moderate','high','overcrowded')),
    occupancy_ratio NUMERIC(6,4),
    wait_time_min NUMERIC(7,2),
    confidence NUMERIC(5,4) CHECK (confidence BETWEEN 0 AND 1),
    model_version TEXT NOT NULL,
    live_report_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX predictions_context_time_idx ON predictions(route_id, stop_id, predicted_for DESC);
