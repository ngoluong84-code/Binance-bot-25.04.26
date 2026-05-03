"""
scanner/data_validator.py — Data Validation Layer (Gap 1 fix)
Lọc: NaN/Inf, price spike >15%/candle, OHLCV chronological order,
CoinGecko response sanity.
"""
import logging
import math
from typing import Optional

from src.config import Config

logger = logging.getLogger(__name__)


class ValidationError(Exception):
    pass


def validate_ohlcv(symbol: str, ohlcv: list, min_candles: int = 20) -> list:
    """
    Validate và clean OHLCV data.
    Return cleaned list. Raise ValidationError nếu data quá xấu.

    ohlcv: [[timestamp, open, high, low, close, volume], ...]
    """
    if not ohlcv:
        raise ValidationError(f"{symbol}: OHLCV empty")

    if len(ohlcv) < min_candles:
        raise ValidationError(
            f"{symbol}: OHLCV chỉ có {len(ohlcv)} candles, cần ít nhất {min_candles}"
        )

    cleaned = []
    prev_ts = None
    spike_count = 0
    nan_count = 0

    for i, candle in enumerate(ohlcv):
        if len(candle) < 6:
            nan_count += 1
            continue

        ts, o, h, l, c, v = candle[0], candle[1], candle[2], candle[3], candle[4], candle[5]

        # ── NaN / Inf check ───────────────────────────────────
        values = [o, h, l, c, v]
        if any(val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val)))
               for val in values):
            nan_count += 1
            logger.debug(f"⚠️ {symbol}[{i}]: NaN/Inf detected, skipping candle")
            continue

        # ── Zero/negative price check ─────────────────────────
        if any(val <= 0 for val in [o, h, l, c]):
            nan_count += 1
            continue

        # ── OHLC sanity: high >= low, high >= open/close ──────
        if h < l or h < o or h < c or l > o or l > c:
            logger.debug(f"⚠️ {symbol}[{i}]: OHLC sanity fail (H={h} L={l} O={o} C={c})")
            nan_count += 1
            continue

        # ── Price spike filter ────────────────────────────────
        if cleaned:
            prev_close = cleaned[-1][4]
            if prev_close > 0:
                candle_change = abs(c - prev_close) / prev_close
                if candle_change > Config.MAX_PRICE_SPIKE_PCT:
                    spike_count += 1
                    logger.warning(
                        f"⚠️ {symbol}[{i}]: price spike {candle_change*100:.1f}% "
                        f"({prev_close:.6f} → {c:.6f}) — filtered"
                    )
                    continue

        # ── Chronological order check ─────────────────────────
        if prev_ts is not None and ts <= prev_ts:
            logger.debug(f"⚠️ {symbol}[{i}]: timestamp không tăng dần ({ts} <= {prev_ts})")
            continue

        prev_ts = ts
        cleaned.append([ts, o, h, l, c, v])

    # Final check: đủ data sau khi filter
    if len(cleaned) < min_candles // 2:
        raise ValidationError(
            f"{symbol}: Sau khi filter chỉ còn {len(cleaned)} candles "
            f"(NaN: {nan_count}, Spikes: {spike_count})"
        )

    if nan_count > 0 or spike_count > 0:
        logger.info(
            f"🧹 {symbol}: cleaned OHLCV — "
            f"NaN removed: {nan_count}, Spikes: {spike_count}, "
            f"Kept: {len(cleaned)}/{len(ohlcv)}"
        )

    return cleaned


def validate_coin_market_data(coin: dict) -> tuple[bool, str]:
    """
    Validate một coin từ CoinGecko market data.
    Return: (is_valid, reason_if_invalid)
    """
    symbol = coin.get("symbol", "?").upper()

    # Required fields
    required = ["current_price", "market_cap", "total_volume"]
    for field in required:
        val = coin.get(field)
        if val is None:
            return False, f"Missing field: {field}"
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return False, f"NaN/Inf in field: {field}"

    price = coin.get("current_price", 0)
    market_cap = coin.get("market_cap", 0)
    volume = coin.get("total_volume", 0)

    if price <= 0:
        return False, f"price={price} invalid"
    if market_cap <= 0:
        return False, f"market_cap={market_cap} invalid"
    if volume < 0:
        return False, f"volume={volume} invalid"

    # Price/market cap sanity
    circulating = coin.get("circulating_supply")
    if circulating and circulating > 0 and price > 0:
        implied_mcap = price * circulating
        ratio = implied_mcap / market_cap if market_cap > 0 else 0
        if ratio < 0.1 or ratio > 10:
            # Có thể data lỗi
            logger.debug(f"⚠️ {symbol}: market cap ratio suspicious ({ratio:.2f})")

    return True, ""


def validate_watchlist_batch(coins: list[dict]) -> list[dict]:
    """
    Filter danh sách coins, loại bỏ những coin có data lỗi.
    Return: list coins hợp lệ.
    """
    valid = []
    invalid_count = 0

    for coin in coins:
        is_valid, reason = validate_coin_market_data(coin)
        if is_valid:
            valid.append(coin)
        else:
            invalid_count += 1
            symbol = coin.get("symbol", "?").upper()
            logger.debug(f"🚫 {symbol}: invalid data — {reason}")

    if invalid_count > 0:
        logger.info(f"🧹 Data Validator: loại {invalid_count} coins có data lỗi, giữ {len(valid)}")

    return valid
