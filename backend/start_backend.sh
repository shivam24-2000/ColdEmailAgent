#!/bin/bash
set -e

# Change directory to backend root
cd "$(dirname "$0")"

# Ensure virtual environment exists
if [ ! -f "./venv/bin/activate" ]; then
    echo "Virtual environment not found in backend/venv."
    echo "Creating virtual environment and installing requirements..."
    python3 -m venv venv
    ./venv/bin/pip install -r requirements.txt
fi

echo "=================================================="
echo " Starting ColdEmailAgent FastAPI Backend"
echo " URL: http://127.0.0.1:8000"
echo " Docs: http://127.0.0.1:8000/docs"
echo "=================================================="

# Run uvicorn directly with logs streaming to your terminal
exec ./venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
