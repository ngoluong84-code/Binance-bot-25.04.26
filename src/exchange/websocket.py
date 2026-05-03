"""
exchange/websocket.py — Multi-symbol WebSocket Manager
Stream OHLCV (kline) + aggTrade real-time cho N coins đồng thời.
Auto-reconnect với exponential backoff.
"""
import asyncio
import json
import logging
import time
from collections import defaultdict
from typing import Callable, Optional
import websockets

logger = logging.getLogger(__name__)

# Binance WebSocket base URLs
WS_BASE = "wss://testnet.binance.vision/stream"
WS_BASE_LIVE = "wss://stream.binance.com:9443/stream"


class CandleData:
    """Container cho real-time candle data."""
    __slots__ = [
        "symbol", "timeframe", "open_time", "open", "high", "low", "close",
        "volume", "close_time", "is_closed", "trade_count",
        "realtime_volume",  # từ aggTrade accumulation
    ]

    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)
        self.realtime_volume = 0.0  # accumulated từ aggTrade

    def to_dict(self) -> dict:
        return {s: getattr(self, s, None) for s in self.__slots__}


class WebSocketManager:
    """
    Quản lý nhiều WebSocket streams cho Binance.
    Mỗi symbol có: 1 kline stream + 1 aggTrade stream.
    """

    def __init__(self, testnet: bool = True, timeframe: str = "1h"):
        self._testnet = testnet
        self._timeframe = timeframe
        self._ws_base = WS_BASE if testnet else WS_BASE_LIVE

        # Data stores
        self._candles: dict[str, CandleData] = {}
        self._realtime_volumes: dict[str, float] = defaultdict(float)  # symbol → volume trong candle hiện tại

        # Callbacks
        self._candle_callbacks: list[Callable] = []
        self._trade_callbacks: list[Callable] = []

        # State
        self._subscribed_symbols: set[str] = set()
        self._running = False
        self._ws_connections: list = []
        self._reconnect_delays = [1, 2, 4, 8, 16, 30]  # exponential backoff

    def on_candle(self, callback: Callable) -> None:
        """Register callback khi có candle mới/update."""
        self._candle_callbacks.append(callback)

    def on_trade(self, callback: Callable) -> None:
        """Register callback khi có aggTrade mới."""
        self._trade_callbacks.append(callback)

    def subscribe(self, symbols: list[str]) -> None:
        """Thêm symbols vào danh sách subscribe."""
        for s in symbols:
            self._subscribed_symbols.add(s.lower().replace("/", ""))
        logger.info(f"📡 Subscribed to {len(self._subscribed_symbols)} symbols")

    def unsubscribe(self, symbols: list[str]) -> None:
        """Remove symbols."""
        for s in symbols:
            self._subscribed_symbols.discard(s.lower().replace("/", ""))

    def get_candle(self, symbol: str) -> Optional[CandleData]:
        """Lấy candle hiện tại cho symbol."""
        key = symbol.lower().replace("/", "")
        return self._candles.get(key)

    def get_realtime_volume(self, symbol: str) -> float:
        """Lấy volume đã accumulate trong candle đang chạy (từ aggTrade)."""
        key = symbol.lower().replace("/", "")
        return self._realtime_volumes.get(key, 0.0)

    def _build_stream_names(self, symbols: list[str]) -> list[str]:
        """Build Binance stream name list."""
        streams = []
        tf = self._timeframe
        for sym in symbols:
            base = sym.lower()
            streams.append(f"{base}@kline_{tf}")   # OHLCV candle
            streams.append(f"{base}@aggTrade")      # Aggregated trades
        return streams

    def _handle_kline(self, symbol: str, data: dict) -> None:
        """Xử lý kline (OHLCV) message."""
        k = data.get("k", {})
        candle = CandleData(
            symbol=symbol.upper(),
            timeframe=k.get("i"),
            open_time=k.get("t"),
            open=float(k.get("o", 0)),
            high=float(k.get("h", 0)),
            low=float(k.get("l", 0)),
            close=float(k.get("c", 0)),
            volume=float(k.get("v", 0)),
            close_time=k.get("T"),
            is_closed=k.get("x", False),
            trade_count=k.get("n", 0),
        )
        # Gắn realtime volume từ aggTrade
        candle.realtime_volume = self._realtime_volumes.get(symbol, 0.0)

        self._candles[symbol] = candle

        # Reset aggTrade volume khi candle đóng
        if candle.is_closed:
            self._realtime_volumes[symbol] = 0.0

        # Fire callbacks
        for cb in self._candle_callbacks:
            try:
                cb(candle)
            except Exception as e:
                logger.error(f"❌ Candle callback error: {e}")

    def _handle_agg_trade(self, symbol: str, data: dict) -> None:
        """Xử lý aggTrade — accumulate volume real-time."""
        qty = float(data.get("q", 0))  # quantity
        self._realtime_volumes[symbol] = self._realtime_volumes.get(symbol, 0.0) + qty

        trade_info = {
            "symbol": symbol.upper(),
            "price": float(data.get("p", 0)),
            "qty": qty,
            "is_buyer_maker": data.get("m", False),
            "time": data.get("T"),
        }

        for cb in self._trade_callbacks:
            try:
                cb(trade_info)
            except Exception as e:
                logger.error(f"❌ Trade callback error: {e}")

    def _process_message(self, raw: str) -> None:
        """Parse và route WebSocket message."""
        try:
            msg = json.loads(raw)
            stream = msg.get("stream", "")
            data = msg.get("data", {})
            event = data.get("e", "")

            # Extract symbol từ stream name
            symbol = stream.split("@")[0] if "@" in stream else ""

            if event == "kline":
                self._handle_kline(symbol, data)
            elif event == "aggTrade":
                self._handle_agg_trade(symbol, data)

        except json.JSONDecodeError:
            logger.warning(f"⚠️ Invalid JSON from WebSocket")
        except Exception as e:
            logger.error(f"❌ Process message error: {e}")

    async def _connect_chunk(self, symbols: list[str], chunk_id: int) -> None:
        """Connect một batch symbols (Binance giới hạn 100 streams/connection)."""
        stream_names = self._build_stream_names(symbols)
        streams_param = "/".join(stream_names)
        url = f"{self._ws_base}?streams={streams_param}"

        delay_idx = 0
        while self._running:
            try:
                logger.info(f"🔗 WS chunk {chunk_id}: connecting {len(symbols)} symbols...")
                async with websockets.connect(
                    url,
                    ping_interval=20,
                    ping_timeout=10,
                    close_timeout=5,
                ) as ws:
                    logger.info(f"✅ WS chunk {chunk_id}: connected")
                    delay_idx = 0  # Reset backoff on success

                    while self._running:
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=30)
                            self._process_message(msg)
                        except asyncio.TimeoutError:
                            # Ping để giữ connection
                            await ws.ping()
                        except websockets.ConnectionClosed:
                            logger.warning(f"⚠️ WS chunk {chunk_id}: connection closed")
                            break

            except Exception as e:
                if not self._running:
                    break
                delay = self._reconnect_delays[min(delay_idx, len(self._reconnect_delays) - 1)]
                logger.warning(f"⚠️ WS chunk {chunk_id}: {e} — reconnect trong {delay}s")
                await asyncio.sleep(delay)
                delay_idx += 1

    async def start(self) -> None:
        """Start tất cả WebSocket connections."""
        if not self._subscribed_symbols:
            logger.warning("⚠️ Không có symbol nào để subscribe")
            return

        self._running = True
        symbols = list(self._subscribed_symbols)

        # Binance limit: 100 streams per connection → mỗi symbol cần 2 streams
        # → max 50 symbols per connection
        CHUNK_SIZE = 45
        chunks = [symbols[i:i+CHUNK_SIZE] for i in range(0, len(symbols), CHUNK_SIZE)]

        tasks = [
            self._connect_chunk(chunk, idx)
            for idx, chunk in enumerate(chunks)
        ]

        logger.info(f"🚀 Starting {len(tasks)} WebSocket connection(s) for {len(symbols)} symbols")
        await asyncio.gather(*tasks)

    def stop(self) -> None:
        """Stop all connections."""
        self._running = False
        logger.info("🛑 WebSocket manager stopped")

    def get_status(self) -> dict:
        """Status summary cho health check."""
        return {
            "running": self._running,
            "subscribed_symbols": len(self._subscribed_symbols),
            "active_candles": len(self._candles),
            "last_update": max(
                (c.open_time for c in self._candles.values() if c.open_time),
                default=None
            ),
        }


# Singleton
_ws_manager: Optional[WebSocketManager] = None


def get_ws_manager(testnet: bool = True, timeframe: str = "1h") -> WebSocketManager:
    global _ws_manager
    if _ws_manager is None:
        _ws_manager = WebSocketManager(testnet=testnet, timeframe=timeframe)
    return _ws_manager
