#!/usr/bin/env bash
set -e

echo "Concall Pipeline — Starting..."

if [ ! -f .env ]; then
  echo "ERROR: .env file not found."
  echo "Copy .env.example to .env and add your GEMINI_API_KEY."
  echo ""
  echo "  cp .env.example .env"
  exit 1
fi

if [ ! -d venv ]; then
  echo "Creating virtual environment..."
  python3 -m venv venv
  echo "Installing dependencies..."
  venv/bin/pip install -r requirements.txt --quiet
fi

echo "Starting pipeline on http://localhost:8000"
echo "Press Ctrl+C to stop."
echo ""
venv/bin/python -m pipeline.main
