@echo off
echo Concall Pipeline — Starting...
echo.

REM Check for .env
if not exist .env (
    echo ERROR: .env file not found.
    echo Copy .env.example to .env and add your GEMINI_API_KEY.
    echo.
    echo   copy .env.example .env
    pause
    exit /b 1
)

REM Check for venv or install deps
if not exist venv (
    echo Creating virtual environment...
    python -m venv venv
    echo Installing dependencies...
    venv\Scripts\pip install -r requirements.txt --quiet
)

echo Starting pipeline on http://localhost:8000
echo Press Ctrl+C to stop.
echo.
venv\Scripts\python -m pipeline.main
