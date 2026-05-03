"""
scanner/coin_scanner.py — Coin Scanner Orchestrator
Quét top 200 USDT pairs mỗi 4h.
Pipeline: Fetch → Validate → Filter → Score → Rank → Watchlist update.
"""
import asyncio
import logging
import time
from datetime import datetime
from typing import Optional
import diskcache

from src.config import Config

logger = logging.getLogger(__name__)

_cache = diskcache.Cache("data/scanner_cache", size_limit=200 * 1024 * 1024)
MARKETS_CACHE_KEY = "cg_markets_page_{page}"
MARKETS_CACHE_TTL = 3600  # 1 hour


class CoinScanner:
    def __init__(self):
        self._last_run: Optional[datetime] = None
        self._running = False
        self._ranker = None
        self._regime_detector = None
        self._watchlist_mgr = None

    def _lazy_init(self):
        """Lazy import để tránh circular imports."""
        if self._ranker is None:
            from src.scanner.momentum_ranker import MomentumRanker
            from src.scanner.market_regime import get_regime_detector
            from src.scanner.watchlist import get_watchlist_manager
            self._ranker = MomentumRanker()
            self._regime_detector = get_regime_detector()
            self._watchlist_mgr = get_watchlist_manager()

    def _fetch_cg_markets(self, page: int = 1, per_page: int = 100) -> list:
        cache_key = MARKETS_CACHE_KEY.format(page=page)
        cached = _cache.get(cache_key)
        if cached:
            logger.debug(f"📦 CoinGecko page {page} from cache")
            return cached
        try:
            from pycoingecko import CoinGeckoAPI
            cg = CoinGeckoAPI(api_key=Config.COINGECKO_API_KEY or None)
            logger.info(f"🌐 Fetching CoinGecko markets page {page}...")
            coins = cg.get_coins_markets(
                vs_currency="usd",
                order="market_cap_desc",
                per_page=per_page,
                page=page,
                sparkline=False,
                price_change_percentage="24h,7d",
            )
            _cache.set(cache_key, coins, expire=MARKETS_CACHE_TTL)
            logger.info(f"✅ CoinGecko page {page}: {len(coins)} coins")
            return coins
        except Exception as e:
            logger.error(f"❌ CoinGecko page {page}: {e}")
            return _cache.get(cache_key + "_stale") or []

    def _fetch_all_markets(self, target: int = 200) -> list:
        all_coins = []
        per_page = 100
        for page in range(1, (target // per_page) + 2):
            coins = self._fetch_cg_markets(page=page, per_page=per_page)
            if not coins:
                break
            all_coins.extend(coins)
            if len(all_coins) >= target:
                break
            time.sleep(2)
        logger.info(f"📊 Total: {len(all_coins)} coins fetched")
        return all_coins[:target]

    def _filter_binance_listed(self, coins: list) -> list:
        try:
            from src.exchange.client import get_client
            client = get_client()
            binance_pairs = set(client.get_usdt_pairs())
            filtered = [c for c in coins
                       if f"{c.get('symbol','').upper()}/USDT" in binance_pairs]
            logger.info(f"🔍 Binance filter: {len(coins)} → {len(filtered)} pairs")
            return filtered
        except Exception as e:
            logger.warning(f"⚠️ Binance filter error: {e} — using all coins")
            return coins

    def run(self) -> int:
        if self._running:
            logger.warning("⚠️ Scanner already running")
            return 0
        self._running = True
        t0 = time.monotonic()
        logger.info("=" * 60)
        logger.info(f"🔍 COIN SCANNER START — {datetime.utcnow():%Y-%m-%d %H:%M UTC}")
        logger.info("=" * 60)
        try:
            self._lazy_init()
            return self._run_pipeline()
        except Exception as e:
            logger.error(f"❌ Scanner error: {e}", exc_info=True)
            return 0
        finally:
            logger.info(f"⏱️ Scanner done in {time.monotonic()-t0:.1f}s")
            self._running = False
            self._last_run = datetime.utcnow()

    async def run_async(self) -> int:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.run)

    def _run_pipeline(self) -> int:
        from src.scanner.data_validator import validate_watchlist_batch
        from src.db.models import SessionLocal
        from src.db import crud

        # Step 1: Market Regime
        logger.info("📡 Step 1: Market regime...")
        regime = self._regime_detector.detect()

        if not regime.allow_new_positions:
            logger.warning(f"🚨 {regime.regime.upper()} — Scanner disabled (BTC.D={regime.btc_dominance:.1f}%)")
            db = SessionLocal()
            try:
                crud.save_scan_result(db, coins_scanned=0, coins_selected=0,
                    btc_dominance=regime.btc_dominance, market_regime=regime.regime,
                    top_coins=[], notes="Risk-Off: scanner disabled")
            finally:
                db.close()
            return 0

        # Step 2: Fetch
        logger.info("🌐 Step 2: Fetching market data...")
        all_coins = self._fetch_all_markets(200)
        if not all_coins:
            logger.error("❌ No market data")
            return 0

        # Step 3: Validate
        logger.info(f"🧹 Step 3: Validating {len(all_coins)} coins...")
        valid_coins = validate_watchlist_batch(all_coins)

        # Step 4: Filter Binance
        logger.info("🔍 Step 4: Binance filter...")
        binance_coins = self._filter_binance_listed(valid_coins)
        if len(binance_coins) < 10:
            binance_coins = valid_coins

        # Step 5: Score
        logger.info(f"📊 Step 5: Scoring {len(binance_coins)} coins...")
        top_coins = self._ranker.rank_coins(
            coins=binance_coins,
            btc_change_7d=regime.btc_change_7d,
            top_n=Config.WATCHLIST_SIZE,
        )
        if not top_coins:
            logger.error("❌ No coins passed scoring")
            return 0

        # Step 6: Update watchlist
        logger.info(f"📋 Step 6: Updating watchlist...")
        count = self._watchlist_mgr.update_from_scanner(top_coins)
        self._watchlist_mgr.log_watchlist_summary()

        # Log top 5
        logger.info(f"\n{'─'*55}")
        logger.info(f"🏆 TOP {min(5,len(top_coins))} | Regime:{regime.regime.upper()} BTC.D:{regime.btc_dominance:.1f}%")
        logger.info(f"{'─'*55}")
        for i, cs in enumerate(top_coins[:5], 1):
            logger.info(f"  {i}. {cs.symbol:<14} Score:{cs.total_score:5.1f} [{cs.sector:<6}] 24h:{cs.price_change_24h:+5.1f}% RS:{cs.rs_vs_btc:+5.1f}%")
        logger.info(f"{'─'*55}\n")

        # Step 7: Save scan result
        db = SessionLocal()
        try:
            crud.save_scan_result(db,
                coins_scanned=len(binance_coins),
                coins_selected=count,
                btc_dominance=regime.btc_dominance,
                market_regime=regime.regime,
                top_coins=[c.to_dict() for c in top_coins],
                notes=regime.notes,
            )
        finally:
            db.close()

        # Step 8: SSE broadcast
        try:
            from src.api.sse import broadcast_scanner
            broadcast_scanner({"coins_count": count, "btc_dominance": regime.btc_dominance,
                               "regime": regime.regime, "top_coins": [c.to_dict() for c in top_coins[:10]]})
        except Exception:
            pass

        # Step 9: Update WS subscriptions
        try:
            from src.exchange.websocket import get_ws_manager
            ws = get_ws_manager()
            ws.subscribe(self._watchlist_mgr.get_symbols())
        except Exception:
            pass

        if regime.position_multiplier < 1.0:
            logger.warning(f"⚠️ Caution Mode active: position size ×{regime.position_multiplier}")

        return count

    def get_status(self) -> dict:
        self._lazy_init()
        return {
            "last_run": self._last_run.isoformat() if self._last_run else None,
            "running": self._running,
            "watchlist_size": len(self._watchlist_mgr.get_active()) if self._watchlist_mgr else 0,
        }


_scanner: Optional[CoinScanner] = None

def get_scanner() -> CoinScanner:
    global _scanner
    if _scanner is None:
        _scanner = CoinScanner()
    return _scanner
