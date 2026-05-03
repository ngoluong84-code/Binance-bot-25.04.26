@echo off
title Binance Bot v0.2.1 — Launcher
color 0A
cls

echo.
echo  ╔══════════════════════════════════════════════════════╗
echo  ║          BINANCE BOT v0.2.1                          ║
echo  ║          Bull Run Altcoin Rotation Bot               ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

REM ── Check Python ─────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python not found!
    echo  Tai ve Python 3.11+ tai: https://python.org/downloads/
    echo  Nho chon "Add Python to PATH" khi cai dat.
    pause
    exit /b 1
)

for /f "tokens=2" %%V in ('python --version 2^>^&1') do set PYVER=%%V
echo  [OK] Python %PYVER% found

REM ── Check .env ────────────────────────────────────────────────
if not exist ".env" (
    echo.
    echo  [SETUP] Chua co file .env — tao tu .env.example...
    if exist ".env.example" (
        copy .env.example .env >nul
        echo  [ACTION] Vui long mo file .env va dien API keys cua ban!
        echo.
        echo  Can dien:
        echo    BINANCE_TESTNET_API_KEY  ^(lay tai testnet.binance.vision^)
        echo    BINANCE_TESTNET_SECRET_KEY
        echo.
        notepad .env
        echo  [INFO] Sau khi save .env, chay lai launcher nay.
        pause
        exit /b 0
    ) else (
        echo  [ERROR] Khong tim thay .env.example!
        pause
        exit /b 1
    )
)

echo  [OK] .env file found

REM ── Virtual Environment ───────────────────────────────────────
if not exist "venv\" (
    echo.
    echo  [SETUP] Tao virtual environment lan dau...
    python -m venv venv
    if errorlevel 1 (
        echo  [ERROR] Khong the tao venv!
        pause
        exit /b 1
    )
    echo  [OK] Virtual environment created
)

REM ── Activate venv ────────────────────────────────────────────
call venv\Scripts\activate.bat 2>nul
if errorlevel 1 (
    echo  [ERROR] Khong the activate venv!
    pause
    exit /b 1
)
echo  [OK] Virtual environment activated

REM ── Install / Update dependencies ────────────────────────────
echo.
echo  [SETUP] Kiem tra va cap nhat packages...
pip install -r requirements.txt -q --disable-pip-version-check
if errorlevel 1 (
    echo  [ERROR] Cai dat packages that bai!
    echo  Thu chay thu cong: pip install -r requirements.txt
    pause
    exit /b 1
)
echo  [OK] All packages installed

REM ── Create required directories ───────────────────────────────
if not exist "data\logs\" mkdir data\logs
if not exist "data\scanner_cache\" mkdir data\scanner_cache
echo  [OK] Data directories ready

REM ── Check port available ─────────────────────────────────────
netstat -ano | findstr ":8000 " >nul 2>&1
if not errorlevel 1 (
    echo.
    echo  [WARN] Port 8000 dang duoc su dung boi tien trinh khac!
    echo  Bot van se thu chay, neu loi hay dong ung dung dang dung port 8000.
)

REM ── Start Bot ────────────────────────────────────────────────
echo.
echo  ╔══════════════════════════════════════════════════════╗
echo  ║  Starting Binance Bot...                             ║
echo  ║  Dashboard: http://localhost:8000                    ║
echo  ║  Press CTRL+C to stop bot                           ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

REM Open browser after 3 seconds (non-blocking)
start /b cmd /c "timeout /t 3 /nobreak >nul && start http://localhost:8000"

REM Start bot
python -m src.main

echo.
echo  [INFO] Bot stopped.
pause
