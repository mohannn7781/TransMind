# TransitMind starter: Steps 1–2

This starter covers the data foundation only. It creates a small PostgreSQL schema, deterministic synthetic route/trip/report data, and leakage-aware feature transforms. Model training, serving, and the UI are intentionally the next modules.

## Architecture

```text
Historical schedules + observations ─┐
                                     ├─> Ingestion/validation ─> PostgreSQL
Crowdsourced reports ────────────────┘                              │
                                                                    v
                   Feature + trust weighting <─ recent reports/history
                                  │
                                  v
                   ML inference + live fusion (Step 3)
                                  │
                           FastAPI (Step 4)
                                  │
                        Commuter / operator UI
```

The generator writes CSVs to `data/`, keeping early development friction low. The schema is the persistence contract. Timestamps should be stored in UTC; convert them to the agency timezone before deriving calendar features so rush-hour flags follow local service time.

## Run the generator

Install `numpy` and `pandas`, then run:

```powershell
python -m pip install numpy pandas
python generate_data.py --days 120 --seed 7
```

Use `--now 2026-12-15T00:00:00Z` for a current anchored dataset. Without it, the generator uses a fixed date so identical arguments produce identical data. `schema.sql` can be applied to PostgreSQL with `psql -f schema.sql`.

## Feature choices and checks

- Cyclical hour/day encodings make midnight and week boundaries neighbors to a model. Peak flags retain easy-to-read commute indicators.
- Rolling means are grouped by route and stop and shifted by one row; the current target must never contribute to its own history features.
- Live reports decay exponentially (20-minute half-life by default), ignore reports older than 120 minutes or later than the prediction time, and use trust weights. Weighted disagreement lowers agreement and signal strength, while corroboration increases the available weight.
- `occupancy_ratio` is passenger count divided by vehicle capacity. Crowding classes use explicit thresholds: `<0.45` low, `<0.75` moderate, `<1.0` high, and `>=1.0` overcrowded. Capacity can be exceeded in the synthetic labels to model standing/overload conditions.

Quick inspection checks: verify the fixed seed yields identical CSVs; confirm weekend average demand is lower/flatter than weekday peaks; confirm rolling features are null for the first few rows in each route-stop series; and ensure a report timestamp after `as_of` never changes its summary. The next step can build time-split training on these outputs and test the live fusion shift.
