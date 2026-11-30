# Tow Hot Spots Chi — Chicago Parking & Towing Risk Checker
COMP 150 Final Project · Alexa Segoviano & Jesse Talwar

## Run it (one command on Mac/Linux)
```bash
bash run_all.sh
```
Or step by step:
```bash
pip install -r requirements.txt
python data_pipeline.py --check   # confirms live column names match what the code expects
python data_pipeline.py           # pulls live data into tow_hotspots.db (+ CSV backups in data/cache)
python train_model.py             # trains + evaluates the risk model -> model.joblib, model_metrics.json
streamlit run app.py
```
Offline/demo fallback: `python data_pipeline.py --offline` rebuilds the DB from `data/cache/*.csv`.

## Data (City of Chicago Data Portal, SODA)
| Dataset | ID |
|---|---|
| Towed Vehicles | `ygr5-vcbg` |
| Relocated Vehicles | `5k2z-suxx` |
| Street Sweeping Schedule - 2026 | `u5ai-3efk` |
| Street Sweeping Zones - 2026 (ward/section polygons) | `2r7q-emq3` |

Geocoding: US Census Geocoder, with Nominatim (OSM) fallback. Address -> lat/lon -> ward/section via polygon lookup.

## Deploy (in this order)
1. Push to GitHub. 2. **Render**: New > Blueprint > pick the repo (uses `render.yaml`); set env vars for the channels you want. Copy the service URL.
3. **Streamlit Community Cloud**: New app > `app.py`; Secrets: `API_URL="https://<your-render-url>"`.
4. GitHub repo secrets: `API_URL`, `CRON_SECRET` (copy from Render), optional `SODA_APP_TOKEN`. Run the workflow once via *Actions > Run workflow*.
5. Free Render storage is ephemeral: a restart wipes alert subscriptions. Use a paid disk (see `render.yaml`) or accept that for the demo.

Local: `uvicorn api:app --reload` and `API_URL=http://localhost:8000 streamlit run app.py`. Interactive API docs at `/docs`.

## Extra credit features
See `EXTRA_CREDIT.md` for the full checklist. Also: FastAPI back end (`api.py`), alerts by email/SMS/Discord/Slack/Telegram + RSS (`notify.py`), opt-in subscriptions + feedback, `PRIVACY.md`.

- **Live data:** `data_pipeline.py`, daily GitHub Actions cron (`.github/workflows/refresh_data.yml`), in-app Refresh button + timestamp.
- **Database:** SQLite `tow_hotspots.db`, 5 tables + indexes, parameterized queries.
- **Predictive models:** `train_model.py` — (1) binary classifier and (2) Poisson count regressor, both gradient boosting on 10 features, evaluated on a time-based holdout against naive baselines. Metrics are shown in-app (*Model & data*) and saved to `model_metrics.json`.

## Design notes to mention in the presentation
- The Towed Vehicles dataset has **no tow-origin location** (only the impound lot), so street-level hotspots, maps, and the ML target use **Relocated Vehicles**. Towed Vehicles powers the plate lookup + impound info.
- The portal only keeps ~90 days; the pipeline **upserts**, so history (and model data) grows with every daily run.
- Model predicts P(≥1 recorded relocation in a ~550 m cell on a date), not the chance *your* car is towed.
- `data/impound_hours.csv` (columns `address,hours`) overrides "Call to confirm hours" — fill from chicago.gov.

## Slide outline (75-pt presentation)
1. Problem + users · 2. Data sources · 3. Demo: parking check · 4. Demo: find my tow · 5. Model + honest metrics · 6. Pipeline/DB architecture · 7. Limitations + next steps

## Screenshots
_Add after deploying:_ home, activity results (map + charts), find-my-tow, alerts, model & data.
# tow-hot-spots-chi
# tow-hot-spots-chi
