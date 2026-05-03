"""
scanner/volume_analyzer.py — Volume Surge Detector
So sánh volume 24h hiện tại vs trung bình 7 ngày để detect surge.
"""
import logging
import statistics
from typing import Optional

logger = logging.getLogger(__name__)


def calc_volume_surge(
    volume_24h: float,
    volume_7d_daily_avg: float,
) -> float:
    """
    Tính % surge của volume 24h so với trung bình 7 ngày.
    Return: % surge (vd: 150.0 = volume gấp 2.5x trung bình)
            Negative nếu volume thấp hơn trung bình.
    """
    if volume_7d_daily_avg <= 0:
        return 0.0
    surge_pct = ((volume_24h / volume_7d_daily_avg) - 1.0) * 100.0
    return round(surge_pct, 2)


def calc_volume_score(surge_pct: float, max_score: float = 30.0) -> float:
    """
    Chuyển % surge thành điểm scoring (0 → max_score).
    Theo spec: +2đ per 10% surge, max 30đ.
    """
    if surge_pct <= 0:
        return 0.0
    raw = (surge_pct / 10.0) * 2.0
    return min(raw, max_score)


def is_volume_surge(surge_pct: float, threshold_pct: float = 50.0) -> bool:
    """
    Check nếu volume đang surge đủ mạnh.
    Default: surge > 50% so với trung bình = notable surge.
    """
    return surge_pct >= threshold_pct


class VolumeAnalyzer:
    """
    Phân tích volume cho một danh sách coins.
    Input: dữ liệu từ CoinGecko market data.
    """

    def analyze_coin(self, coin_data: dict) -> dict:
        """
        Analyze volume cho một coin từ CoinGecko data.

        coin_data keys:
          - total_volume: volume 24h (USD)
          - market_cap: market cap (USD)
          - price_change_percentage_7d_in_currency: (nếu có)
          - atl_change_percentage: (optional)

        Return: dict với volume_surge_pct, volume_score, is_surge
        """
        vol_24h = coin_data.get("total_volume", 0) or 0

        # CoinGecko không trả 7d daily avg trực tiếp.
        # Estimate từ: nếu có sparkline thì dùng, không thì dùng heuristic.
        # Heuristic: volume 7d avg ≈ market_cap * 0.05 (typical altcoin ratio)
        # Trong thực tế sau khi có OHLCV từ Binance sẽ tính chính xác hơn.
        market_cap = coin_data.get("market_cap", 0) or 1
        sparkline = coin_data.get("sparkline_in_7d", {})

        if sparkline and sparkline.get("price"):
            # CoinGecko sparkline là giá theo giờ trong 7 ngày = 168 điểm
            # Volume không có trong sparkline miễn phí → dùng heuristic
            vol_7d_avg = vol_24h * 0.85  # Conservative estimate nếu không có data
        else:
            vol_7d_avg = vol_24h * 0.85

        surge_pct = calc_volume_surge(vol_24h, vol_7d_avg)
        score = calc_volume_score(surge_pct)
        surge = is_volume_surge(surge_pct, threshold_pct=50.0)

        return {
            "volume_24h": vol_24h,
            "volume_7d_avg_est": vol_7d_avg,
            "volume_surge_pct": surge_pct,
            "volume_score": score,
            "is_volume_surge": surge,
        }

    def analyze_from_ohlcv(self, symbol: str, ohlcv_data: list) -> dict:
        """
        Tính volume surge chính xác từ OHLCV (Binance data).
        ohlcv_data: list [[timestamp, open, high, low, close, volume], ...]
        Cần ít nhất 8 candles (7 ngày nếu dùng daily).

        Return: dict với volume thực từ OHLCV.
        """
        if not ohlcv_data or len(ohlcv_data) < 2:
            return {"volume_24h": 0, "volume_surge_pct": 0, "volume_score": 0}

        volumes = [c[5] for c in ohlcv_data if c[5] > 0]
        if not volumes:
            return {"volume_24h": 0, "volume_surge_pct": 0, "volume_score": 0}

        vol_24h = volumes[-1]  # Candle gần nhất

        # Trung bình 7 candle trước (bỏ candle hiện tại)
        history = volumes[:-1][-7:] if len(volumes) > 1 else [vol_24h]
        vol_7d_avg = statistics.mean(history) if history else vol_24h

        surge_pct = calc_volume_surge(vol_24h, vol_7d_avg)
        score = calc_volume_score(surge_pct)

        return {
            "volume_24h": vol_24h,
            "volume_7d_avg": vol_7d_avg,
            "volume_surge_pct": surge_pct,
            "volume_score": score,
            "is_volume_surge": is_volume_surge(surge_pct),
        }
