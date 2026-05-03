"""
api/routes/bot.py — Bot control routes.
POST /api/bot/start, /api/bot/stop, /api/bot/status
"""
from datetime import datetime
from fastapi import APIRouter

router = APIRouter(prefix="/api/bot", tags=["bot"])

_bot_running = False
_start_time = None


@router.post("/start")
async def start_bot():
    global _bot_running, _start_time
    if _bot_running:
        return {"status": "already_running", "message": "Bot đang chạy rồi"}
    _bot_running = True
    _start_time = datetime.utcnow()
    return {"status": "started", "message": "Bot đã start", "time": _start_time.isoformat()}


@router.post("/stop")
async def stop_bot():
    global _bot_running
    _bot_running = False
    return {"status": "stopped", "message": "Bot đã dừng"}


@router.get("/status")
async def bot_status():
    uptime = None
    if _bot_running and _start_time:
        uptime = (datetime.utcnow() - _start_time).total_seconds()
    return {
        "running": _bot_running,
        "start_time": _start_time.isoformat() if _start_time else None,
        "uptime_seconds": uptime,
    }


def is_bot_running() -> bool:
    return _bot_running
