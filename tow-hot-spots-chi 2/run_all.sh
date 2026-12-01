#!/usr/bin/env bash
# One command: set up, test, pull live data, train models, launch the app.   Usage: bash run_all.sh
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt -r requirements-dev.txt
python -W ignore -m pytest -q
python -W ignore data_pipeline.py
python -W ignore train_model.py
streamlit run app.py
