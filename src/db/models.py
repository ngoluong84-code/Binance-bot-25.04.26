"""
db/models.py — SQLAlchemy models
Tables: Trade, Signal, WatchlistCoin, ScanResult, Portfolio, ExecutionLog
"""
import json
from datetime import datetime
from sqlalchemy import (
    create_engine, Column, Integer, Float, String,
    Boolean, DateTime, Text, JSON, Index, event
)
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

DATABASE_URL = "sqlite:///data/binance_bot.db"


class Base(DeclarativeBase):
    pass


class Trade(Base):
    """Mỗi trade open/close."""
    __tablename__ = "trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(20), nullable=False, index=True)
    side = Column(String(4), nullable=False)          # BUY | SELL
    strategy = Column(String(30), nullable=False)
    mode = Column(String(10), nullable=False)          # paper | live

    # Entry
    entry_price = Column(Float, nullable=False)
    entry_quantity = Column(Float, nullable=False)
    entry_value_usdt = Column(Float, nullable=False)
    entry_time = Column(DateTime, default=datetime.utcnow)

    # Exit
    exit_price = Column(Float, nullable=True)
    exit_quantity = Column(Float, nullable=True)
    exit_value_usdt = Column(Float, nullable=True)
    exit_time = Column(DateTime, nullable=True)
    exit_reason = Column(String(50), nullable=True)   # trailing_sl|partial_tp|hard_stop|time_exit|momentum_exit|manual

    # PnL
    pnl_usdt = Column(Float, nullable=True)
    pnl_pct = Column(Float, nullable=True)

    # Risk levels
    trailing_sl_price = Column(Float, nullable=True)
    partial_tp_price = Column(Float, nullable=True)
    hard_stop_price = Column(Float, nullable=True)
    highest_price = Column(Float, nullable=True)      # Để tính trailing SL

    # State
    status = Column(String(10), default="open")       # open | closed | cancelled
    sector = Column(String(20), nullable=True)
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        Index("idx_trades_symbol_status", "symbol", "status"),
        Index("idx_trades_entry_time", "entry_time"),
    )

    def to_dict(self) -> dict:
        return {c.name: getattr(self, c.name) for c in self.__table__.columns}


class Signal(Base):
    """Signals được tính từ Signal Engine."""
    __tablename__ = "signals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(20), nullable=False, index=True)
    timeframe = Column(String(5), nullable=False)
    strategy = Column(String(30), nullable=False)
    direction = Column(String(4), nullable=False)      # BUY | SELL | WAIT
    strength = Column(Float, nullable=True)            # 0–100 confidence
    price = Column(Float, nullable=False)
    indicators = Column(JSON, nullable=True)           # {rsi: 45, macd: 0.2, adx: 30, ...}
    acted_on = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index("idx_signals_symbol_time", "symbol", "created_at"),
    )


class WatchlistCoin(Base):
    """Dynamic watchlist — top 25 coins từ scanner."""
    __tablename__ = "watchlist"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(20), nullable=False, unique=True)
    base_asset = Column(String(15), nullable=False)
    rank = Column(Integer, nullable=False)
    momentum_score = Column(Float, nullable=False)
    sector = Column(String(20), nullable=True)         # L1|DeFi|AI|Gaming|Infra|Other

    # Snapshot khi được thêm vào watchlist
    price = Column(Float, nullable=True)
    market_cap = Column(Float, nullable=True)
    volume_24h = Column(Float, nullable=True)
    price_change_24h = Column(Float, nullable=True)
    price_change_7d = Column(Float, nullable=True)
    volume_surge_pct = Column(Float, nullable=True)
    rs_vs_btc = Column(Float, nullable=True)           # Relative Strength vs BTC

    # Status
    status = Column(String(10), default="active")      # active | removed
    added_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self) -> dict:
        return {c.name: getattr(self, c.name) for c in self.__table__.columns}


class ScanResult(Base):
    """Lịch sử kết quả scanner mỗi lần chạy."""
    __tablename__ = "scan_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    scan_time = Column(DateTime, default=datetime.utcnow)
    coins_scanned = Column(Integer, nullable=False)
    coins_selected = Column(Integer, nullable=False)
    btc_dominance = Column(Float, nullable=True)
    market_regime = Column(String(20), nullable=True)  # bull|bear|sideways|caution
    top_coins = Column(JSON, nullable=True)            # [{symbol, score, ...}, ...]
    notes = Column(Text, nullable=True)


class Portfolio(Base):
    """Portfolio state snapshot."""
    __tablename__ = "portfolio"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    mode = Column(String(10), nullable=False)
    total_balance_usdt = Column(Float, nullable=False)
    deployed_usdt = Column(Float, nullable=False)
    cash_usdt = Column(Float, nullable=False)
    open_positions = Column(Integer, nullable=False)
    daily_pnl_usdt = Column(Float, nullable=True)
    daily_pnl_pct = Column(Float, nullable=True)
    total_pnl_usdt = Column(Float, nullable=True)
    positions_json = Column(JSON, nullable=True)       # snapshot positions

    __table_args__ = (
        Index("idx_portfolio_timestamp", "timestamp"),
    )


class ExecutionLog(Base):
    """Log từng bước decision — dùng để debug và backtest."""
    __tablename__ = "execution_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    component = Column(String(30), nullable=False)     # scanner|signal|strategy|risk|exit|order
    action = Column(String(50), nullable=False)
    symbol = Column(String(20), nullable=True)
    details = Column(JSON, nullable=True)
    result = Column(String(20), nullable=True)         # ok|skip|error|blocked
    reason = Column(Text, nullable=True)

    __table_args__ = (
        Index("idx_execlog_timestamp", "timestamp"),
        Index("idx_execlog_symbol", "symbol"),
    )


# ─── Database Setup ───────────────────────────────────────────────────────────

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False,
)

# Enable WAL mode for better concurrent access
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA cache_size=10000")
    cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db() -> None:
    """Tạo tất cả tables nếu chưa có."""
    import os
    os.makedirs("data", exist_ok=True)
    Base.metadata.create_all(bind=engine)


def get_db():
    """FastAPI dependency — yield DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
