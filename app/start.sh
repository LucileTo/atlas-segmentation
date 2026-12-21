#!/bin/sh
# Container entry point: verified weights first, then the app.
set -e
python /app/fetch_weights.py
exec streamlit run /app/app.py
