"""
scanner/market_regime.py — Market Regime Detector
Detect: Bull / Bear / Sideways + BTC Dominance Gate
Dùng CoinGecko global API để lấy BTC.D real-time.
"""
import logging
import time
from dataclasses import dataclass
from typing import Optional
import diskcache

from src.config import Config

logger = logging.getLogger(__name__)

# Cache BTC dominance 30 phút (không cần cập nhật quá thường)
_cache = diskcache.Cache("data/scanner_cache", size_limit=100 * 1024 * 1024)
BTCD_CACHE_KEY = "btc_dominance"
BTCD_CACHE_TTL = 1800  # 30 phút


@dataclass
class MarketRegime:
    """Kết quả phân tích market regime."""
    regime: str           # "bull" | "bear" | "sideways" | "caution" | "risk_off"
    btc_dominance: float  # BTC.D %
    btc_price: float
    btc_change_7d: float
    position_multiplier: float  # 1.0 = bình thường, 0.5 = caution, 0.0 = risk_off
    allow_new_positions: bool
    notes: str

    @property
    def is_tradeable(self) -> bool:
        return self.allow_new_positions and self.position_multiplier > 0

    def to_dict(self) -> dict:
        return {
            "regime": self.regime,
            "btc_dominance": self.btc_dominance,
            "btc_price": self.btc_price,
            "btc_change_7d": self.btc_change_7d,
            "position_multiplier": self.position_multiplier,
            "allow_new_positions": self.allow_new_positions,
            "notes": self.notes,
        }


class MarketRegimeDetector:
    """
    Phân tích market regime từ:
    1. BTC Dominance (CoinGecko /global)
    2. BTC price trend (7d change)
    3. Market cap trend
    """

    def __init__(self):
        self._last_regime: Optional[MarketRegime] = None
        self._btcd_history: list[float] = []  # Track BTC.D movement

    def _fetch_global_data(self) -> Optional[dict]:
        """Fetch CoinGecko global market data. Cache 30 phút."""
        # Try cache first
        cached = _cache.get(BTCD_CACHE_KEY)
        if cached:
            logger.debug("📦 BTC.D from cache")
            return cached

        try:
            from pycoingecko import CoinGeckoAPI
            cg = CoinGeckoAPI(api_key=Config.COINGECKO_API_KEY or None)
            data = cg.get_global()

            result = {
                "btc_dominance": data.get("market_cap_percentage", {}).get("btc", 50.0),
                "total_market_cap": data.get("total_market_cap", {}).get("usd", 0),
                "total_volume": data.get("total_volume", {}).get("usd", 0),
                "market_cap_change_24h": data.get("market_cap_change_percentage_24h_usd", 0),
            }

            # Cache 30 phút
            _cache.set(BTCD_CACHE_KEY, result, expire=BTCD_CACHE_TTL)
            logger.info(f"🌐 CoinGecko global: BTC.D={result['btc_dominance']:.1f}%")
            return result

        except Exception as e:
            logger.warning(f"⚠️ CoinGecko global fetch failed: {e} — dùng fallback")
            # Fallback: thử lấy từ cache cũ hơn
            cached_old = _cache.get(BTCD_CACHE_KEY + "_backup")
            if cached_old:
                return cached_old
            return None

    def _fetch_btc_price(self) -> tuple[float, float]:
        """Fetch BTC price + 7d change. Return (price, change_7d_pct)."""
        CACHE_KEY = "btc_price_7d"
        cached = _cache.get(CACHE_KEY)
        if cached:
            return cached["price"], cached["change_7d"]

        try:
            from pycoingecko import CoinGeckoAPI
            cg = CoinGeckoAPI(api_key=Config.COINGECKO_API_KEY or None)
            data = cg.get_price(
                ids="bitcoin",
                vs_currencies="usd",
                include_24hr_change=True,
                include_7d_change=True,
            )
            btc = data.get("bitcoin", {})
            price = btc.get("usd", 0)
            change_7d = btc.get("usd_7d_change", 0)

            _cache.set(CACHE_KEY, {"price": price, "change_7d": change_7d}, expire=1800)
            return price, change_7d

        except Exception as e:
            logger.warning(f"⚠️ BTC price fetch failed: {e}")
            return 0.0, 0.0

    def _classify_regime(self, btc_dominance: float, btc_change_7d: float,
                          market_cap_change_24h: float) -> tuple[str, float, bool, str]:
        """
        Classify regime và trả về:
        (regime_str, position_multiplier, allow_new_positions, notes)
        """
        notes_parts = []

        # ── BTC Dominance Gate ────────────────────────────────────────
        if btc_dominance > Config.BTC_DOMINANCE_RISK_OFF:
            # BTC.D > 55% → RISK OFF — altcoin trading disabled
            notes_parts.append(f"BTC.D {btc_dominance:.1f}% > {Config.BTC_DOMINANCE_RISK_OFF}% → Risk-Off")
            return "risk_off", 0.0, False, " | ".join(notes_parts)

        if btc_dominance > Config.BTC_DOMINANCE_CAUTION:
            # BTC.D > 52% → CAUTION — reduce size 50%
            notes_parts.append(f"BTC.D {btc_dominance:.1f}% > {Config.BTC_DOMINANCE_CAUTION}% → Caution")
            regime = "caution"
            multiplier = 0.5
        else:
            multiplier = 1.0
            regime = "neutral"

        # ── BTC Price Trend ──────────────────────────────────────────
        if btc_change_7d > 5:
            notes_parts.append(f"BTC 7d +{btc_change_7d:.1f}% (bullish)")
            if regime == "neutral":
                regime = "bull"
        elif btc_change_7d < -10:
            notes_parts.append(f"BTC 7d {btc_change_7d:.1f}% (bearish)")
            if regime == "neutral":
                regime = "bear"
            multiplier = min(multiplier, 0.5)
        else:
            notes_parts.append(f"BTC 7d {btc_change_7d:.1f}% (sideways)")
            if regime == "neutral":
                regime = "sideways"

        # ── Market Cap Trend ─────────────────────────────────────────
        if market_cap_change_24h < -5:
            notes_parts.append(f"Market cap -24h: {market_cap_change_24h:.1f}%")
            multiplier = min(multiplier, 0.5)

        allow = multiplier > 0
        return regime, multiplier, allow, " | ".join(notes_parts)

    def detect(self) -> MarketRegime:
        """Main entry: detect current market regime."""
        global_data = self._fetch_global_data()
        btc_price, btc_change_7d = self._fetch_btc_price()

        if global_data:
            btc_dominance = global_data["btc_dominance"]
            market_cap_change_24h = global_data.get("market_cap_change_24h", 0)
        else:
            # Fallback: assume caution nếu không lấy được data
            logger.warning("⚠️ Không có global data — assume Caution mode")
            btc_dominance = 53.0  # Safe default
            market_cap_change_24h = 0.0

        # Track BTC.D history để detect tăng nhanh
        self._btcd_history.append(btc_dominance)
        if len(self._btcd_history) > 10:
            self._btcd_history.pop(0)

        # Check BTC.D đang tăng nhanh (>0.5%/scan)
        if len(self._btcd_history) >= 2:
            btcd_change = self._btcd_history[-1] - self._btcd_history[-2]
            if btcd_change > 0.5:
                logger.warning(f"⚠️ BTC.D tăng nhanh: +{btcd_change:.2f}% — tăng cảnh báo")

        regime_str, multiplier, allow, notes = self._classify_regime(
            btc_dominance, btc_change_7d, market_cap_change_24h
        )

        result = MarketRegime(
            regime=regime_str,
            btc_dominance=btc_dominance,
            btc_price=btc_price,
            btc_change_7d=btc_change_7d,
            position_multiplier=multiplier,
            allow_new_positions=allow,
            notes=notes,
        )

        self._last_regime = result

        emoji = {"bull": "🟢", "bear": "🔴", "sideways": "🟡",
                 "caution": "⚠️", "risk_off": "🚨"}.get(regime_str, "❓")
        logger.info(
            f"{emoji} Market Regime: {regime_str.upper()} | "
            f"BTC.D: {btc_dominance:.1f}% | "
            f"BTC 7d: {btc_change_7d:+.1f}% | "
            f"Multiplier: ×{multiplier}"
        )

        return result

    def get_last(self) -> Optional[MarketRegime]:
        return self._last_regime


# Singleton
_regime_detector: Optional[MarketRegimeDetector] = None

def get_regime_detector() -> MarketRegimeDetector:
    global _regime_detector
    if _regime_detector is None:
        _regime_detector = MarketRegimeDetector()
    return _regime_detector
