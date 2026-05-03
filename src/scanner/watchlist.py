"""
scanner/watchlist.py — Dynamic Watchlist Manager
CRUD, blacklist, sector tags, auto-rotate logic.
"""
import logging
from datetime import datetime
from typing import Optional

from src.config import Config
from src.db.models import SessionLocal, WatchlistCoin
from src.db import crud

logger = logging.getLogger(__name__)


class WatchlistManager:
    """
    Quản lý watchlist động — top 25 coins từ scanner.
    Persists trong SQLite. In-memory cache cho fast access.
    """

    def __init__(self):
        self._cache: list[WatchlistCoin] = []
        self._cache_dirty = True
        self._load_cache()

    def _load_cache(self) -> None:
        """Load watchlist từ DB vào memory."""
        db = SessionLocal()
        try:
            self._cache = crud.get_active_watchlist(db)
            self._cache_dirty = False
            logger.debug(f"📋 Watchlist cache loaded: {len(self._cache)} coins")
        except Exception as e:
            logger.error(f"❌ Load watchlist cache: {e}")
        finally:
            db.close()

    def get_active(self) -> list[WatchlistCoin]:
        """Trả về active watchlist coins (từ cache)."""
        if self._cache_dirty:
            self._load_cache()
        return self._cache.copy()

    def get_symbols(self) -> list[str]:
        """Trả về list symbols (e.g. ['VET/USDT', 'LINK/USDT', ...])."""
        return [c.symbol for c in self.get_active()]

    def is_in_watchlist(self, symbol: str) -> bool:
        """Check nhanh từ cache."""
        return any(c.symbol == symbol for c in self._cache)

    def get_coin(self, symbol: str) -> Optional[WatchlistCoin]:
        """Get một coin cụ thể từ cache."""
        for c in self._cache:
            if c.symbol == symbol:
                return c
        return None

    def update_from_scanner(self, scored_coins: list) -> int:
        """
        Cập nhật watchlist với kết quả mới từ scanner.
        scored_coins: list CoinScore objects.
        Return: số coins trong watchlist mới.
        """
        if not scored_coins:
            logger.warning("⚠️ update_from_scanner: empty list")
            return 0

        coins_data = []
        for rank, cs in enumerate(scored_coins, 1):
            coins_data.append({
                "symbol": cs.symbol,
                "base_asset": cs.base_asset,
                "rank": rank,
                "momentum_score": cs.total_score,
                "sector": cs.sector,
                "price": cs.price,
                "market_cap": cs.market_cap,
                "volume_24h": cs.volume_24h,
                "price_change_24h": cs.price_change_24h,
                "price_change_7d": cs.price_change_7d,
                "volume_surge_pct": cs.volume_surge_pct,
                "rs_vs_btc": cs.rs_vs_btc,
                "status": "active",
            })

        db = SessionLocal()
        try:
            crud.update_watchlist(db, coins_data)
            self._cache_dirty = True
            self._load_cache()

            symbols_str = ", ".join(c.symbol.replace("/USDT", "") for c in self._cache[:5])
            logger.info(
                f"✅ Watchlist updated: {len(self._cache)} coins | "
                f"Top 5: {symbols_str}..."
            )
            return len(self._cache)
        except Exception as e:
            logger.error(f"❌ Update watchlist: {e}")
            return 0
        finally:
            db.close()

    def get_coins_by_sector(self) -> dict[str, list]:
        """Group watchlist coins theo sector."""
        result: dict[str, list] = {}
        for coin in self.get_active():
            sector = coin.sector or "Other"
            result.setdefault(sector, []).append(coin)
        return result

    def get_sector_counts(self) -> dict[str, int]:
        """Count coins per sector."""
        sector_groups = self.get_coins_by_sector()
        return {sector: len(coins) for sector, coins in sector_groups.items()}

    def log_watchlist_summary(self) -> None:
        """Log ra watchlist đẹp format."""
        coins = self.get_active()
        if not coins:
            logger.info("📋 Watchlist: EMPTY")
            return

        logger.info(f"{'='*60}")
        logger.info(f"📋 WATCHLIST — {len(coins)} coins")
        logger.info(f"{'='*60}")
        for c in coins:
            pct_24h = c.price_change_24h or 0
            pct_7d = c.price_change_7d or 0
            logger.info(
                f"  #{c.rank:2d} {c.symbol:<12} "
                f"Score:{c.momentum_score:5.1f} "
                f"[{c.sector or 'Other':<6}] "
                f"24h:{pct_24h:+6.1f}% "
                f"7d:{pct_7d:+6.1f}% "
                f"Vol surge:{c.volume_surge_pct or 0:+5.0f}%"
            )
        logger.info(f"{'='*60}")

        # Sector summary
        sector_counts = self.get_sector_counts()
        sector_str = " | ".join(f"{k}:{v}" for k, v in sorted(sector_counts.items()))
        logger.info(f"📊 Sectors: {sector_str}")


# Singleton
_watchlist_manager: Optional[WatchlistManager] = None

def get_watchlist_manager() -> WatchlistManager:
    global _watchlist_manager
    if _watchlist_manager is None:
        _watchlist_manager = WatchlistManager()
    return _watchlist_manager
