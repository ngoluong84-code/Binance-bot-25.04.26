"""
api/routes/dashboard.py — Dashboard API routes.
GET /api/status, /api/portfolio, /api/trades, /api/health
"""
from datetime import datetime
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from src.db.models import get_db
from src.db import crud
from src.api.sse import get_sse_response
from src.config import Config

router = APIRouter(prefix="/api", tags=["dashboard"])


@router.get("/stream")
async def sse_stream(request: Request):
    """SSE endpoint cho real-time updates."""
    return get_sse_response(request)


@router.get("/status")
async def get_status():
    """Bot status tổng quan."""
    from src.monitoring.health_check import get_health_checker
    health = get_health_checker().get_last_status()
    flags = Config.get_feature_flags()

    return {
        "mode": Config.BOT_MODE,
        "version": "0.2.1",
        "timestamp": datetime.utcnow().isoformat(),
        "feature_flags": flags,
        "config": {
            "max_position_pct": Config.MAX_POSITION_PCT,
            "max_deployed_pct": Config.MAX_DEPLOYED_PCT,
            "trailing_sl_pct": Config.TRAILING_SL_DEFAULT_PCT,
            "default_strategy": Config.DEFAULT_STRATEGY,
            "watchlist_size": Config.WATCHLIST_SIZE,
        },
        "health": health,
    }


@router.get("/portfolio")
async def get_portfolio(db: Session = Depends(get_db)):
    """Portfolio summary + open positions."""
    open_trades = crud.get_open_trades(db)
    daily_pnl = crud.get_daily_pnl(db)

    return {
        "open_trades": [t.to_dict() for t in open_trades],
        "open_count": len(open_trades),
        "daily_pnl_usdt": daily_pnl,
        "timestamp": datetime.utcnow().isoformat(),
    }


@router.get("/trades")
async def get_trades(limit: int = 50, db: Session = Depends(get_db)):
    """Trade history."""
    trades = crud.get_trade_history(db, limit=limit)
    return {
        "trades": [t.to_dict() for t in trades],
        "count": len(trades),
    }


@router.get("/health")
async def get_health():
    """Health check status."""
    from src.monitoring.health_check import get_health_checker
    checker = get_health_checker()
    result = checker.run_all_checks()
    return result.to_dict()


@router.get("/config")
async def get_config():
    """Trả về current config (non-sensitive)."""
    return {
        "mode": Config.BOT_MODE,
        "scanner_interval_hours": Config.SCANNER_INTERVAL_HOURS,
        "watchlist_size": Config.WATCHLIST_SIZE,
        "max_position_pct": Config.MAX_POSITION_PCT,
        "max_deployed_pct": Config.MAX_DEPLOYED_PCT,
        "trailing_sl_pct": Config.TRAILING_SL_DEFAULT_PCT,
        "partial_tp_trigger_pct": Config.PARTIAL_TP_TRIGGER_PCT,
        "hard_stop_pct": Config.HARD_STOP_LOSS_PCT,
        "time_exit_days": Config.TIME_EXIT_DAYS,
        "default_strategy": Config.DEFAULT_STRATEGY,
        "btc_dominance_risk_off": Config.BTC_DOMINANCE_RISK_OFF,
        "btc_dominance_caution": Config.BTC_DOMINANCE_CAUTION,
        "paper_balance": Config.PAPER_BALANCE_USDT,
        "feature_flags": Config.get_feature_flags(),
    }
