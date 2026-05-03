#!/bin/bash
echo "╔══════════════════════════════════════╗"
echo "║   Binance Bot v0.2.1 — Launcher      ║"
echo "╚══════════════════════════════════════╝"
echo

# Check Python
if ! command -v python3 &> /dev/null; then
    echo "[ERROR] Python3 not found!"
    exit 1
fi
echo "[OK] Python $(python3 --version)"

# Check .env
if [ ! -f ".env" ]; then
    echo "[SETUP] Copying .env.example → .env"
    cp .env.example .env
    echo "[ACTION] Edit .env with your API keys, then run again."
    exit 0
fi

# Virtualenv
if [ ! -d "venv" ]; then
    echo "[SETUP] Creating virtualenv..."
    python3 -m venv venv
fi
source venv/bin/activate
echo "[OK] Virtualenv activated"

# Install deps
pip install -r requirements.txt -q
echo "[OK] Packages installed"

# Create dirs
mkdir -p data/logs data/scanner_cache

# Open browser
(sleep 3 && open "http://localhost:8000" 2>/dev/null || xdg-open "http://localhost:8000" 2>/dev/null) &

# Start
echo "[START] Dashboard: http://localhost:8000"
python -m src.main
