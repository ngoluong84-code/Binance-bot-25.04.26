"""
exchange/client.py — CCXT Binance wrapper (sync + async)
Xử lý: kết nối, xác thực, load markets, rate limiting, error handling.
"""
import logging
import asyncio
from typing import Optional
import ccxt
import ccxt.async_support as ccxt_async

from src.config import Config

logger = logging.getLogger(__name__)


def _build_exchange_config(api_key: str, secret: str, testnet: bool) -> dict:
    """Build CCXT config chung cho sync và async."""
    return {
        "apiKey": api_key,
        "secret": secret,
        "enableRateLimit": Config.CCXT_RATE_LIMIT,
        "options": {
            "recvWindow": Config.CCXT_RECV_WINDOW,  # Windows timestamp drift fix
            "defaultType": "spot",
            "adjustForTimeDifference": True,
        },
        "urls": {
            "api": {
                "public": "https://testnet.binance.vision/api" if testnet else "https://api.binance.com/api",
                "private": "https://testnet.binance.vision/api" if testnet else "https://api.binance.com/api",
            }
        } if testnet else {},
    }


class BinanceClient:
    """Sync CCXT Binance wrapper — dùng cho scanner, REST queries."""

    def __init__(self):
        api_key, secret = Config.get_active_api_key()
        is_testnet = Config.BOT_MODE == "paper"
        cfg = _build_exchange_config(api_key, secret, is_testnet)
        self.exchange = ccxt.binance(cfg)
        self._markets_loaded = False
        self._testnet = is_testnet

    def connect(self) -> bool:
        """Kết nối và validate keys. Return True nếu OK."""
        try:
            logger.info(f"🔌 Kết nối Binance {'Testnet' if self._testnet else 'Mainnet'}...")
            self.exchange.load_markets()
            self._markets_loaded = True

            # Validate key bằng cách gọi account info
            balance = self.exchange.fetch_balance()
            usdt = balance.get("USDT", {}).get("free", 0)
            logger.info(f"✅ Binance connected — USDT available: ${usdt:,.2f}")
            return True

        except ccxt.AuthenticationError as e:
            logger.error(f"❌ Auth error — Kiểm tra lại API key: {e}")
            return False
        except ccxt.NetworkError as e:
            logger.error(f"❌ Network error: {e}")
            return False
        except Exception as e:
            logger.error(f"❌ Kết nối thất bại: {e}")
            return False

    def get_markets(self) -> dict:
        """Trả về tất cả markets đã load."""
        if not self._markets_loaded:
            self.exchange.load_markets()
            self._markets_loaded = True
        return self.exchange.markets

    def get_usdt_pairs(self) -> list[str]:
        """Lấy tất cả /USDT spot pairs đang active."""
        markets = self.get_markets()
        pairs = [
            symbol for symbol, info in markets.items()
            if (info.get("quote") == "USDT"
                and info.get("spot", False)
                and info.get("active", False)
                and "/" in symbol
                and ":" not in symbol)  # Loại futures
        ]
        logger.info(f"📋 Tìm thấy {len(pairs)} USDT spot pairs")
        return sorted(pairs)

    def fetch_ohlcv(self, symbol: str, timeframe: str = "1h", limit: int = 200) -> list:
        """Fetch OHLCV candles. Return list [[ts, o, h, l, c, v], ...]"""
        try:
            return self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except ccxt.BadSymbol:
            logger.warning(f"⚠️ Symbol không tồn tại: {symbol}")
            return []
        except Exception as e:
            logger.error(f"❌ fetch_ohlcv {symbol}: {e}")
            return []

    def fetch_ticker(self, symbol: str) -> Optional[dict]:
        """Fetch 24h ticker."""
        try:
            return self.exchange.fetch_ticker(symbol)
        except Exception as e:
            logger.error(f"❌ fetch_ticker {symbol}: {e}")
            return None

    def fetch_tickers(self, symbols: Optional[list] = None) -> dict:
        """Fetch tickers cho nhiều symbols."""
        try:
            return self.exchange.fetch_tickers(symbols)
        except Exception as e:
            logger.error(f"❌ fetch_tickers: {e}")
            return {}

    def get_symbol_info(self, symbol: str) -> Optional[dict]:
        """Lấy market info (LOT_SIZE, MIN_NOTIONAL, precision...)."""
        markets = self.get_markets()
        return markets.get(symbol)

    def validate_quantity(self, symbol: str, quantity: float) -> Optional[float]:
        """
        Validate và round quantity theo LOT_SIZE filter của Binance.
        Return rounded quantity hoặc None nếu dưới minimum.
        """
        info = self.get_symbol_info(symbol)
        if not info:
            return None

        precision = info.get("precision", {})
        amount_precision = precision.get("amount", 8)

        # Round to exchange precision
        rounded = round(quantity, amount_precision)

        # Check minimum amount
        limits = info.get("limits", {})
        min_amount = limits.get("amount", {}).get("min", 0)
        if rounded < min_amount:
            logger.warning(f"⚠️ {symbol}: quantity {rounded} < min {min_amount}")
            return None

        # Check minimum cost (MIN_NOTIONAL)
        min_cost = limits.get("cost", {}).get("min", 0)
        ticker = self.fetch_ticker(symbol)
        if ticker and min_cost:
            cost = rounded * ticker.get("last", 0)
            if cost < min_cost:
                logger.warning(f"⚠️ {symbol}: order value ${cost:.2f} < min ${min_cost}")
                return None

        return rounded

    def close(self):
        """Cleanup."""
        try:
            self.exchange.close()
        except Exception:
            pass


class AsyncBinanceClient:
    """Async CCXT Binance wrapper — dùng cho WebSocket, real-time operations."""

    def __init__(self):
        api_key, secret = Config.get_active_api_key()
        is_testnet = Config.BOT_MODE == "paper"
        cfg = _build_exchange_config(api_key, secret, is_testnet)
        self.exchange = ccxt_async.binance(cfg)
        self._testnet = is_testnet

    async def fetch_ohlcv(self, symbol: str, timeframe: str = "1h", limit: int = 200) -> list:
        """Async fetch OHLCV."""
        try:
            return await self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except Exception as e:
            logger.error(f"❌ async fetch_ohlcv {symbol}: {e}")
            return []

    async def fetch_balance(self) -> dict:
        """Async fetch balance."""
        try:
            return await self.exchange.fetch_balance()
        except Exception as e:
            logger.error(f"❌ async fetch_balance: {e}")
            return {}

    async def create_order(self, symbol: str, order_type: str, side: str,
                           amount: float, price: Optional[float] = None) -> Optional[dict]:
        """Async create order."""
        try:
            order = await self.exchange.create_order(
                symbol=symbol,
                type=order_type,
                side=side,
                amount=amount,
                price=price,
            )
            logger.info(f"✅ Order created: {side} {amount} {symbol} @ {price or 'market'}")
            return order
        except ccxt.InsufficientFunds as e:
            logger.error(f"❌ Insufficient funds: {e}")
            return None
        except Exception as e:
            logger.error(f"❌ create_order {symbol}: {e}")
            return None

    async def close(self):
        """Async cleanup."""
        await self.exchange.close()


# Singleton instances
_client: Optional[BinanceClient] = None
_async_client: Optional[AsyncBinanceClient] = None


def get_client() -> BinanceClient:
    """Get singleton sync client."""
    global _client
    if _client is None:
        _client = BinanceClient()
    return _client


def get_async_client() -> AsyncBinanceClient:
    """Get singleton async client."""
    global _async_client
    if _async_client is None:
        _async_client = AsyncBinanceClient()
    return _async_client
