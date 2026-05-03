"""
db/crud.py — CRUD operations for all models.
"""
import logging
from datetime import datetime, date
from typing import Optional
from sqlalchemy.orm import Session
from sqlalchemy import desc, and_, func

from src.db.models import (
    Trade, Signal, WatchlistCoin, ScanResult,
    Portfolio, ExecutionLog
)

logger = logging.getLogger(__name__)


# ─── Trade CRUD ──────────────────────────────────────────────────────────────

def create_trade(db: Session, **kwargs) -> Trade:
    trade = Trade(**kwargs)
    db.add(trade)
    db.commit()
    db.refresh(trade)
    logger.info(f"📝 Trade created: {trade.side} {trade.symbol} @ {trade.entry_price:.6f}")
    return trade


def get_open_trades(db: Session) -> list[Trade]:
    return db.query(Trade).filter(Trade.status == "open").all()


def get_open_trade_by_symbol(db: Session, symbol: str) -> Optional[Trade]:
    return db.query(Trade).filter(
        and_(Trade.symbol == symbol, Trade.status == "open")
    ).first()


def close_trade(db: Session, trade_id: int, exit_price: float,
                exit_quantity: float, exit_reason: str) -> Optional[Trade]:
    trade = db.query(Trade).filter(Trade.id == trade_id).first()
    if not trade:
        return None

    exit_value = exit_price * exit_quantity
    entry_value = trade.entry_price * exit_quantity
    pnl_usdt = exit_value - entry_value
    pnl_pct = pnl_usdt / entry_value if entry_value > 0 else 0

    trade.exit_price = exit_price
    trade.exit_quantity = exit_quantity
    trade.exit_value_usdt = exit_value
    trade.exit_time = datetime.utcnow()
    trade.exit_reason = exit_reason
    trade.pnl_usdt = pnl_usdt
    trade.pnl_pct = pnl_pct
    trade.status = "closed"

    db.commit()
    db.refresh(trade)
    logger.info(f"💰 Trade closed: {trade.symbol} PnL={pnl_usdt:+.2f} USDT ({pnl_pct*100:+.2f}%)")
    return trade


def update_trade_highest_price(db: Session, trade_id: int,
                                highest_price: float, trailing_sl: float) -> None:
    trade = db.query(Trade).filter(Trade.id == trade_id).first()
    if trade:
        trade.highest_price = highest_price
        trade.trailing_sl_price = trailing_sl
        db.commit()


def get_daily_pnl(db: Session, day: Optional[date] = None) -> float:
    """Tổng PnL của ngày hôm nay."""
    if day is None:
        day = date.today()
    result = db.query(func.sum(Trade.pnl_usdt)).filter(
        and_(
            Trade.status == "closed",
            func.date(Trade.exit_time) == day,
        )
    ).scalar()
    return result or 0.0


def get_trade_history(db: Session, limit: int = 50) -> list[Trade]:
    return db.query(Trade).filter(
        Trade.status == "closed"
    ).order_by(desc(Trade.exit_time)).limit(limit).all()


# ─── Signal CRUD ─────────────────────────────────────────────────────────────

def create_signal(db: Session, **kwargs) -> Signal:
    signal = Signal(**kwargs)
    db.add(signal)
    db.commit()
    return signal


def get_latest_signal(db: Session, symbol: str) -> Optional[Signal]:
    return db.query(Signal).filter(
        Signal.symbol == symbol
    ).order_by(desc(Signal.created_at)).first()


# ─── Watchlist CRUD ──────────────────────────────────────────────────────────

def get_active_watchlist(db: Session) -> list[WatchlistCoin]:
    return db.query(WatchlistCoin).filter(
        WatchlistCoin.status == "active"
    ).order_by(WatchlistCoin.rank).all()


def update_watchlist(db: Session, coins: list[dict]) -> None:
    """Replace toàn bộ watchlist với list mới."""
    # Mark all existing as removed
    db.query(WatchlistCoin).update({"status": "removed"})

    # Insert new coins
    for coin_data in coins:
        existing = db.query(WatchlistCoin).filter(
            WatchlistCoin.symbol == coin_data["symbol"]
        ).first()

        if existing:
            for k, v in coin_data.items():
                setattr(existing, k, v)
            existing.status = "active"
            existing.updated_at = datetime.utcnow()
        else:
            coin = WatchlistCoin(**coin_data)
            db.add(coin)

    db.commit()
    logger.info(f"📋 Watchlist updated: {len(coins)} coins")


def is_in_watchlist(db: Session, symbol: str) -> bool:
    return db.query(WatchlistCoin).filter(
        and_(WatchlistCoin.symbol == symbol, WatchlistCoin.status == "active")
    ).count() > 0


# ─── ScanResult CRUD ─────────────────────────────────────────────────────────

def save_scan_result(db: Session, **kwargs) -> ScanResult:
    result = ScanResult(**kwargs)
    db.add(result)
    db.commit()
    return result


def get_latest_scan(db: Session) -> Optional[ScanResult]:
    return db.query(ScanResult).order_by(desc(ScanResult.scan_time)).first()


# ─── Portfolio CRUD ──────────────────────────────────────────────────────────

def save_portfolio_snapshot(db: Session, **kwargs) -> Portfolio:
    snap = Portfolio(**kwargs)
    db.add(snap)
    db.commit()
    return snap


def get_portfolio_history(db: Session, limit: int = 100) -> list[Portfolio]:
    return db.query(Portfolio).order_by(desc(Portfolio.timestamp)).limit(limit).all()


# ─── ExecutionLog CRUD ───────────────────────────────────────────────────────

def log_execution(db: Session, component: str, action: str,
                  symbol: Optional[str] = None, details: Optional[dict] = None,
                  result: str = "ok", reason: Optional[str] = None) -> None:
    """Log một decision step."""
    log = ExecutionLog(
        component=component,
        action=action,
        symbol=symbol,
        details=details,
        result=result,
        reason=reason,
    )
    db.add(log)
    db.commit()


def get_execution_logs(db: Session, symbol: Optional[str] = None,
                       limit: int = 100) -> list[ExecutionLog]:
    q = db.query(ExecutionLog)
    if symbol:
        q = q.filter(ExecutionLog.symbol == symbol)
    return q.order_by(desc(ExecutionLog.timestamp)).limit(limit).all()
