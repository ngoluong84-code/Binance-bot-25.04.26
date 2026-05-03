"""
config.py — Load .env, validate keys, feature flags, config range validation
Đọc trước mọi module khác. Raise error ngay nếu config sai.
"""
import os
import sys
import logging
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class ConfigError(Exception):
    pass


class Config:
    # ─── Exchange ────────────────────────────────────────────────
    BINANCE_API_KEY: str = os.getenv("BINANCE_API_KEY", "")
    BINANCE_SECRET_KEY: str = os.getenv("BINANCE_SECRET_KEY", "")
    BINANCE_TESTNET_API_KEY: str = os.getenv("BINANCE_TESTNET_API_KEY", "")
    BINANCE_TESTNET_SECRET_KEY: str = os.getenv("BINANCE_TESTNET_SECRET_KEY", "")

    # ─── Optional APIs ───────────────────────────────────────────
    COINGECKO_API_KEY: str = os.getenv("COINGECKO_API_KEY", "")
    LUNARCRUSH_API_KEY: str = os.getenv("LUNARCRUSH_API_KEY", "")

    # ─── Telegram ────────────────────────────────────────────────
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")

    # ─── Mode ────────────────────────────────────────────────────
    BOT_MODE: str = os.getenv("BOT_MODE", "paper").lower()  # "paper" | "live"
    PAPER_BALANCE_USDT: float = float(os.getenv("PAPER_BALANCE_USDT", "10000.0"))

    # ─── Server ──────────────────────────────────────────────────
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")

    # ─── Scanner ─────────────────────────────────────────────────
    SCANNER_INTERVAL_HOURS: int = 4
    WATCHLIST_SIZE: int = 25
    MIN_MARKET_CAP_USD: float = 50_000_000.0
    MIN_VOLUME_24H_USD: float = 1_000_000.0
    VOLUME_SURGE_THRESHOLD: float = 1.5   # 150% of 7d avg

    # ─── Market Regime ───────────────────────────────────────────
    BTC_DOMINANCE_RISK_OFF: float = 55.0  # > 55% → disable altcoin trading
    BTC_DOMINANCE_CAUTION: float = 52.0   # > 52% → reduce position sizes 50%
    ADX_MIN_TREND: int = 25               # ADX > 25 để trade breakout/trend

    # ─── Risk ────────────────────────────────────────────────────
    MAX_POSITION_PCT: float = 0.10        # 10% portfolio per coin
    MAX_DEPLOYED_PCT: float = 0.80        # 80% balance deployed max
    MAX_OPEN_POSITIONS: int = 8
    MAX_DAILY_LOSS_PCT: float = 0.08      # Circuit breaker 8%/day
    MAX_POSITIONS_PER_SECTOR: int = 3
    MAX_L1_POSITIONS: int = 2

    # ─── Exit ────────────────────────────────────────────────────
    TRAILING_SL_DEFAULT_PCT: float = 0.05  # -5% từ highest close
    PARTIAL_TP_TRIGGER_PCT: float = 0.15   # Trigger partial TP khi +15%
    PARTIAL_TP_SELL_SIZE_PCT: float = 0.40 # Bán 40% vị thế
    HARD_STOP_LOSS_PCT: float = 0.08       # Hard stop -8% từ entry
    TIME_EXIT_DAYS: int = 7
    MOMENTUM_EXIT_VOLUME_DROP: float = 0.50
    RE_ENTRY_COOLDOWN_HOURS: int = 2
    RE_ENTRY_MAX_PER_DAY: int = 2

    # ─── Data Validation ─────────────────────────────────────────
    MAX_PRICE_SPIKE_PCT: float = 0.15      # Lọc candle nếu price change > 15%

    # ─── Strategy ────────────────────────────────────────────────
    DEFAULT_STRATEGY: str = "breakout"    # breakout|dip_buy|trend_follow|rsi_macd
    SIGNAL_TIMEFRAME: str = "1h"
    TREND_TIMEFRAME: str = "4h"

    # ─── Health Check ────────────────────────────────────────────
    HEALTH_CHECK_INTERVAL_MINUTES: int = 5

    # ─── CCXT ────────────────────────────────────────────────────
    CCXT_RECV_WINDOW: int = 10000         # Windows timestamp drift fix
    CCXT_RATE_LIMIT: bool = True

    # ─── Blacklist ───────────────────────────────────────────────
    BLACKLIST_KEYWORDS: list = [
        "USDT", "USDC", "BUSD", "TUSD", "DAI", "FDUSD",
        "WBTC", "WETH", "BETH", "STETH",
        "UP", "DOWN", "BEAR", "BULL",
    ]
    BLACKLIST_EXACT: list = ["BTC", "ETH"]

    @classmethod
    def get_active_api_key(cls) -> tuple[str, str]:
        """Trả về (api_key, secret) theo mode."""
        if cls.BOT_MODE == "live":
            return cls.BINANCE_API_KEY, cls.BINANCE_SECRET_KEY
        return cls.BINANCE_TESTNET_API_KEY, cls.BINANCE_TESTNET_SECRET_KEY

    @classmethod
    def get_feature_flags(cls) -> dict:
        """Feature flags dựa theo key có sẵn."""
        api_key, secret = cls.get_active_api_key()
        return {
            "exchange_connected": bool(api_key and secret),
            "live_trading": cls.BOT_MODE == "live" and bool(cls.BINANCE_API_KEY),
            "paper_trading": cls.BOT_MODE == "paper",
            "premium_coingecko": bool(cls.COINGECKO_API_KEY),
            "lunarcrush": bool(cls.LUNARCRUSH_API_KEY),
            "telegram_alerts": bool(cls.TELEGRAM_BOT_TOKEN and cls.TELEGRAM_CHAT_ID),
        }

    @classmethod
    def validate(cls) -> None:
        """Validate config on startup. Raise ConfigError nếu sai."""
        errors = []

        # Mode validation
        if cls.BOT_MODE not in ("paper", "live"):
            errors.append(f"BOT_MODE phải là 'paper' hoặc 'live', nhận được: '{cls.BOT_MODE}'")

        # Key validation
        api_key, secret = cls.get_active_api_key()
        if not api_key or not secret:
            mode_label = "TESTNET" if cls.BOT_MODE == "paper" else "MAINNET"
            errors.append(
                f"Thiếu Binance {mode_label} API keys. "
                f"Điền vào .env: BINANCE_{'TESTNET_' if cls.BOT_MODE == 'paper' else ''}API_KEY"
            )

        # Range validation
        range_checks = [
            ("MAX_POSITION_PCT", cls.MAX_POSITION_PCT, 0.01, 0.25),
            ("MAX_DEPLOYED_PCT", cls.MAX_DEPLOYED_PCT, 0.10, 1.00),
            ("MAX_DAILY_LOSS_PCT", cls.MAX_DAILY_LOSS_PCT, 0.01, 0.30),
            ("TRAILING_SL_DEFAULT_PCT", cls.TRAILING_SL_DEFAULT_PCT, 0.01, 0.30),
            ("PAPER_BALANCE_USDT", cls.PAPER_BALANCE_USDT, 100.0, 10_000_000.0),
            ("WATCHLIST_SIZE", cls.WATCHLIST_SIZE, 5, 100),
            ("SCANNER_INTERVAL_HOURS", cls.SCANNER_INTERVAL_HOURS, 1, 24),
        ]
        for name, val, lo, hi in range_checks:
            if not (lo <= val <= hi):
                errors.append(f"{name}={val} ngoài khoảng hợp lệ [{lo}, {hi}]")

        # Live trading extra safety
        if cls.BOT_MODE == "live":
            if not cls.BINANCE_API_KEY or not cls.BINANCE_SECRET_KEY:
                errors.append("Live mode yêu cầu BINANCE_API_KEY và BINANCE_SECRET_KEY (mainnet)")

        if errors:
            msg = "\n".join(f"  ❌ {e}" for e in errors)
            raise ConfigError(f"\n\n[CONFIG ERROR] Phát hiện {len(errors)} lỗi cấu hình:\n{msg}\n")

        logger.info(
            f"✅ Config OK — Mode: {cls.BOT_MODE.upper()} | "
            f"Balance: ${cls.PAPER_BALANCE_USDT:,.0f} | "
            f"Strategy: {cls.DEFAULT_STRATEGY}"
        )
