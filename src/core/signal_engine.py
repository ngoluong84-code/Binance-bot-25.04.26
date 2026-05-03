"""
core/signal_engine.py — Signal Engine
Tính tất cả indicators cho coins trong watchlist.

Indicators (theo claude.md Bước 3):
  - EMA 20, 50, 200   — market structure
  - RSI(14)           — momentum
  - Stochastic RSI    — momentum refinement
  - MACD(12,26,9)     — trend confirmation
  - ADX(14)           — trend strength (gate: > 25 mới trade breakout)
  - OBV               — volume confirmation
  - MFI               — Money Flow Index
  - Breakout Detector — giá phá resistance 20d + volume spike
  - aggTrade volume   — real-time volume trong candle đang chạy

Output: SignalResult dataclass per symbol per timeframe
"""
import logging
from dataclasses import dataclass, field
from typing import Optional
from datetime import datetime

import pandas as pd
import numpy as np
import pandas_ta as ta

from src.config import Config

logger = logging.getLogger(__name__)


# ─── Signal Result ───────────────────────────────────────────────────────────

@dataclass
class SignalResult:
    """Tất cả indicators và tín hiệu cho một symbol tại một thời điểm."""
    symbol: str
    timeframe: str
    timestamp: datetime = field(default_factory=datetime.utcnow)
    price: float = 0.0
    candles_used: int = 0

    # ── EMA ──────────────────────────────────────────────────────
    ema_20: Optional[float] = None
    ema_50: Optional[float] = None
    ema_200: Optional[float] = None
    ema_trend: str = "unknown"   # "bull" | "bear" | "mixed" | "unknown"

    # ── RSI ──────────────────────────────────────────────────────
    rsi: Optional[float] = None
    rsi_zone: str = "neutral"    # "oversold" | "bullish" | "neutral" | "overbought"
    stoch_rsi_k: Optional[float] = None
    stoch_rsi_d: Optional[float] = None

    # ── MACD ─────────────────────────────────────────────────────
    macd: Optional[float] = None
    macd_signal: Optional[float] = None
    macd_hist: Optional[float] = None
    macd_cross: str = "none"     # "bull_cross" | "bear_cross" | "none"

    # ── ADX ──────────────────────────────────────────────────────
    adx: Optional[float] = None
    adx_plus_di: Optional[float] = None
    adx_minus_di: Optional[float] = None
    trend_strong: bool = False   # ADX > Config.ADX_MIN_TREND

    # ── OBV / MFI ────────────────────────────────────────────────
    obv: Optional[float] = None
    obv_trend: str = "neutral"   # "rising" | "falling" | "neutral"
    mfi: Optional[float] = None

    # ── Breakout ─────────────────────────────────────────────────
    resistance_20d: Optional[float] = None   # Highest close trong 20d
    is_breakout: bool = False                # Giá phá resistance + volume spike
    breakout_strength: float = 0.0          # 0–100

    # ── Real-time volume (aggTrade) ───────────────────────────────
    realtime_volume: float = 0.0
    realtime_volume_ratio: float = 0.0  # vs avg volume per candle

    # ── Composite ────────────────────────────────────────────────
    buy_score: float = 0.0    # 0–100 tổng hợp bullish signals
    sell_score: float = 0.0   # 0–100 tổng hợp bearish signals
    suggested_strategy: str = "wait"  # "breakout" | "dip_buy" | "trend_follow" | "wait"

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "timestamp": self.timestamp.isoformat(),
            "price": self.price,
            "ema": {"20": self.ema_20, "50": self.ema_50, "200": self.ema_200, "trend": self.ema_trend},
            "rsi": self.rsi,
            "rsi_zone": self.rsi_zone,
            "stoch_rsi": {"k": self.stoch_rsi_k, "d": self.stoch_rsi_d},
            "macd": {"macd": self.macd, "signal": self.macd_signal, "hist": self.macd_hist, "cross": self.macd_cross},
            "adx": {"adx": self.adx, "plus_di": self.adx_plus_di, "minus_di": self.adx_minus_di, "trend_strong": self.trend_strong},
            "obv_trend": self.obv_trend,
            "mfi": self.mfi,
            "breakout": {"resistance_20d": self.resistance_20d, "is_breakout": self.is_breakout, "strength": self.breakout_strength},
            "realtime_volume_ratio": self.realtime_volume_ratio,
            "buy_score": round(self.buy_score, 1),
            "sell_score": round(self.sell_score, 1),
            "suggested_strategy": self.suggested_strategy,
        }


# ─── Indicator Calculator ────────────────────────────────────────────────────

class SignalEngine:
    """
    Tính indicators cho tất cả coins trong watchlist.
    Dùng pandas-ta — pure Python, không cần compile C.

    Cần ít nhất 200 candles để tính EMA 200 chính xác.
    """

    MIN_CANDLES = 50    # Minimum để tính được tất cả indicators
    IDEAL_CANDLES = 200 # Để EMA 200 converge

    def __init__(self):
        self._cache: dict[str, SignalResult] = {}  # symbol → last result

    # ── Core Calculator ──────────────────────────────────────────────────────

    def calculate(
        self,
        symbol: str,
        ohlcv: list,
        timeframe: str = "1h",
        realtime_volume: float = 0.0,
    ) -> Optional[SignalResult]:
        """
        Tính tất cả indicators từ OHLCV data.

        ohlcv: list [[timestamp, open, high, low, close, volume], ...]
               ít nhất MIN_CANDLES rows.
        realtime_volume: accumulated từ aggTrade stream cho candle hiện tại.

        Return: SignalResult hoặc None nếu data không đủ.
        """
        if not ohlcv or len(ohlcv) < self.MIN_CANDLES:
            logger.warning(f"⚠️ {symbol}: không đủ candles ({len(ohlcv) if ohlcv else 0} < {self.MIN_CANDLES})")
            return None

        try:
            # Build DataFrame
            df = self._build_df(ohlcv)

            # Tính indicators
            result = SignalResult(symbol=symbol, timeframe=timeframe)
            result.price = float(df["close"].iloc[-1])
            result.candles_used = len(df)

            self._calc_ema(df, result)
            self._calc_rsi(df, result)
            self._calc_macd(df, result)
            self._calc_adx(df, result)
            self._calc_obv_mfi(df, result)
            self._calc_breakout(df, result)
            self._calc_realtime_volume(df, result, realtime_volume)
            self._calc_composite_score(result)
            self._suggest_strategy(result)

            self._cache[symbol] = result
            return result

        except Exception as e:
            logger.error(f"❌ Signal calc {symbol}: {e}", exc_info=True)
            return None

    def _build_df(self, ohlcv: list) -> pd.DataFrame:
        """Convert OHLCV list → DataFrame với đúng dtypes."""
        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df.dropna(subset=["open", "high", "low", "close", "volume"], inplace=True)
        df.sort_values("timestamp", inplace=True)
        df.reset_index(drop=True, inplace=True)
        return df

    # ── EMA ─────────────────────────────────────────────────────────────────

    def _calc_ema(self, df: pd.DataFrame, result: SignalResult) -> None:
        """EMA 20, 50, 200 + trend classification."""
        close = df["close"]

        for period in [20, 50, 200]:
            if len(df) >= period:
                ema = ta.ema(close, length=period)
                val = float(ema.iloc[-1]) if ema is not None and not ema.empty else None
                setattr(result, f"ema_{period}", val)

        e20, e50, e200 = result.ema_20, result.ema_50, result.ema_200
        price = result.price

        if all(v is not None for v in [e20, e50, e200]):
            if price > e20 > e50 > e200:
                result.ema_trend = "bull"      # Full bull structure
            elif price < e20 < e50 < e200:
                result.ema_trend = "bear"      # Full bear structure
            elif e20 > e50:
                result.ema_trend = "mixed_bull"  # Short-term bullish
            else:
                result.ema_trend = "mixed_bear"
        elif e20 is not None and e50 is not None:
            result.ema_trend = "bull" if e20 > e50 else "bear"

    # ── RSI ─────────────────────────────────────────────────────────────────

    def _calc_rsi(self, df: pd.DataFrame, result: SignalResult) -> None:
        """RSI(14) + Stochastic RSI."""
        close = df["close"]

        # RSI
        rsi_series = ta.rsi(close, length=14)
        if rsi_series is not None and not rsi_series.empty:
            result.rsi = float(rsi_series.iloc[-1])

            # Zone classification
            rsi = result.rsi
            if rsi < 35:
                result.rsi_zone = "oversold"
            elif rsi > 70:
                result.rsi_zone = "overbought"
            elif 50 <= rsi <= 70:
                result.rsi_zone = "bullish"
            elif 35 <= rsi < 50:
                result.rsi_zone = "neutral_low"
            else:
                result.rsi_zone = "neutral"

        # Stochastic RSI
        if len(df) >= 30:
            stoch = ta.stochrsi(close, length=14, rsi_length=14, k=3, d=3)
            if stoch is not None and not stoch.empty:
                k_col = [c for c in stoch.columns if "STOCHRSIk" in c]
                d_col = [c for c in stoch.columns if "STOCHRSId" in c]
                if k_col:
                    result.stoch_rsi_k = float(stoch[k_col[0]].iloc[-1])
                if d_col:
                    result.stoch_rsi_d = float(stoch[d_col[0]].iloc[-1])

    # ── MACD ────────────────────────────────────────────────────────────────

    def _calc_macd(self, df: pd.DataFrame, result: SignalResult) -> None:
        """MACD(12,26,9) + cross detection."""
        if len(df) < 35:
            return

        close = df["close"]
        macd_df = ta.macd(close, fast=12, slow=26, signal=9)
        if macd_df is None or macd_df.empty:
            return

        macd_col    = [c for c in macd_df.columns if c.startswith("MACD_")     and "MACDs_" not in c and "MACDh_" not in c]
        signal_col  = [c for c in macd_df.columns if "MACDs_" in c]
        hist_col    = [c for c in macd_df.columns if "MACDh_" in c]

        if macd_col:   result.macd        = float(macd_df[macd_col[0]].iloc[-1])
        if signal_col: result.macd_signal = float(macd_df[signal_col[0]].iloc[-1])
        if hist_col:   result.macd_hist   = float(macd_df[hist_col[0]].iloc[-1])

        # Cross detection (last 3 candles)
        if hist_col and len(macd_df) >= 3:
            hist = macd_df[hist_col[0]].dropna()
            if len(hist) >= 3:
                prev2 = float(hist.iloc[-3])
                prev1 = float(hist.iloc[-2])
                curr  = float(hist.iloc[-1])
                if prev2 < 0 and prev1 < 0 and curr > 0:
                    result.macd_cross = "bull_cross"
                elif prev2 > 0 and prev1 > 0 and curr < 0:
                    result.macd_cross = "bear_cross"

    # ── ADX ─────────────────────────────────────────────────────────────────

    def _calc_adx(self, df: pd.DataFrame, result: SignalResult) -> None:
        """ADX(14) + +DI / -DI."""
        if len(df) < 20:
            return

        adx_df = ta.adx(df["high"], df["low"], df["close"], length=14)
        if adx_df is None or adx_df.empty:
            return

        adx_col    = [c for c in adx_df.columns if c.startswith("ADX_")]
        dmp_col    = [c for c in adx_df.columns if "DMP_" in c]  # +DI
        dmn_col    = [c for c in adx_df.columns if "DMN_" in c]  # -DI

        if adx_col:
            result.adx = float(adx_df[adx_col[0]].iloc[-1])
            result.trend_strong = result.adx > Config.ADX_MIN_TREND

        if dmp_col: result.adx_plus_di  = float(adx_df[dmp_col[0]].iloc[-1])
        if dmn_col: result.adx_minus_di = float(adx_df[dmn_col[0]].iloc[-1])

    # ── OBV + MFI ───────────────────────────────────────────────────────────

    def _calc_obv_mfi(self, df: pd.DataFrame, result: SignalResult) -> None:
        """OBV trend + MFI."""
        # OBV
        obv_series = ta.obv(df["close"], df["volume"])
        if obv_series is not None and len(obv_series.dropna()) >= 5:
            recent = obv_series.dropna().iloc[-10:]
            result.obv = float(recent.iloc[-1])
            # OBV trend: compare current vs 5-candle SMA of OBV
            if len(recent) >= 5:
                obv_avg = float(recent.iloc[-5:].mean())
                if result.obv > obv_avg * 1.02:
                    result.obv_trend = "rising"
                elif result.obv < obv_avg * 0.98:
                    result.obv_trend = "falling"
                else:
                    result.obv_trend = "neutral"

        # MFI (Money Flow Index) — cần high, low, close, volume
        if len(df) >= 14:
            mfi_series = ta.mfi(df["high"], df["low"], df["close"], df["volume"], length=14)
            if mfi_series is not None and not mfi_series.empty:
                result.mfi = float(mfi_series.dropna().iloc[-1])

    # ── Breakout Detector ────────────────────────────────────────────────────

    def _calc_breakout(self, df: pd.DataFrame, result: SignalResult) -> None:
        """
        Breakout detection:
        - Resistance = highest close trong 20 candles (không kể candle hiện tại)
        - Breakout = close hiện tại > resistance
        - Confirmation = volume hiện tại > 2x average volume 20 candles
        - Extra confirm = ADX > 25 (nếu có)
        """
        if len(df) < 22:
            return

        closes = df["close"]
        volumes = df["volume"]

        # Resistance: highest close trong 20 candles trước
        lookback = closes.iloc[-21:-1]  # 20 candles, không kể candle hiện tại
        if lookback.empty:
            return

        resistance = float(lookback.max())
        result.resistance_20d = resistance
        current_close = float(closes.iloc[-1])
        current_vol = float(volumes.iloc[-1])

        # Volume average (20 candles trước)
        vol_avg = float(volumes.iloc[-21:-1].mean())

        # Breakout conditions
        price_breaks = current_close > resistance
        volume_spike = (current_vol > vol_avg * 2.0) if vol_avg > 0 else False

        if price_breaks and volume_spike:
            result.is_breakout = True
            # Strength: combination of price breakout % + volume multiple
            breakout_pct = (current_close - resistance) / resistance * 100
            vol_multiple = current_vol / vol_avg if vol_avg > 0 else 1
            adx_bonus = 20 if result.trend_strong else 0
            result.breakout_strength = min(
                breakout_pct * 10 + (vol_multiple - 2) * 15 + adx_bonus,
                100.0
            )
        elif price_breaks:
            # Weak breakout (no volume confirmation)
            result.is_breakout = False
            result.breakout_strength = 20.0  # Partial signal

    # ── Real-time Volume (aggTrade) ──────────────────────────────────────────

    def _calc_realtime_volume(
        self, df: pd.DataFrame, result: SignalResult, realtime_volume: float
    ) -> None:
        """
        So sánh realtime volume (từ aggTrade) vs avg volume per candle.
        Cho phép detect breakout volume trước khi candle đóng.
        """
        if realtime_volume <= 0:
            return

        result.realtime_volume = realtime_volume

        # Avg volume per candle (20 candles gần nhất)
        avg_vol = float(df["volume"].iloc[-20:].mean())
        if avg_vol > 0:
            result.realtime_volume_ratio = realtime_volume / avg_vol

    # ── Composite Buy/Sell Score ─────────────────────────────────────────────

    def _calc_composite_score(self, result: SignalResult) -> None:
        """
        Tổng hợp tất cả signals thành buy_score (0–100) và sell_score (0–100).
        Mỗi signal đóng góp một trọng số.
        """
        buy_pts = 0.0
        sell_pts = 0.0
        max_pts = 0.0

        # ── EMA Structure (trọng số: 25) ─────────────────────────
        max_pts += 25
        if result.ema_trend == "bull":
            buy_pts += 25
        elif result.ema_trend == "mixed_bull":
            buy_pts += 12
        elif result.ema_trend == "bear":
            sell_pts += 25
        elif result.ema_trend == "mixed_bear":
            sell_pts += 12

        # ── RSI Zone (trọng số: 20) ───────────────────────────────
        max_pts += 20
        if result.rsi is not None:
            if result.rsi_zone == "bullish":       # 50-70: ideal buy zone
                buy_pts += 20
            elif result.rsi_zone == "oversold":    # < 35: dip buy opportunity
                buy_pts += 15
            elif result.rsi_zone == "overbought":  # > 70: caution
                sell_pts += 15
            elif result.rsi_zone == "neutral_low":
                buy_pts += 5

        # ── MACD (trọng số: 15) ───────────────────────────────────
        max_pts += 15
        if result.macd is not None and result.macd_signal is not None:
            if result.macd_cross == "bull_cross":
                buy_pts += 15
            elif result.macd_cross == "bear_cross":
                sell_pts += 15
            elif result.macd_hist is not None:
                if result.macd_hist > 0 and result.macd > 0:
                    buy_pts += 8
                elif result.macd_hist < 0 and result.macd < 0:
                    sell_pts += 8

        # ── ADX (trọng số: 10 — trend strength gate) ─────────────
        max_pts += 10
        if result.adx is not None:
            if result.trend_strong:   # ADX > 25
                # ADX mạnh → amplify primary trend signal
                if result.adx_plus_di and result.adx_minus_di:
                    if result.adx_plus_di > result.adx_minus_di:
                        buy_pts += 10
                    else:
                        sell_pts += 10
            else:
                # ADX yếu → sideways, reduce conviction
                buy_pts  *= 0.7
                sell_pts *= 0.7

        # ── OBV (trọng số: 10) ────────────────────────────────────
        max_pts += 10
        if result.obv_trend == "rising":
            buy_pts += 10
        elif result.obv_trend == "falling":
            sell_pts += 10

        # ── MFI (trọng số: 10) ────────────────────────────────────
        max_pts += 10
        if result.mfi is not None:
            if result.mfi < 20:      # Oversold
                buy_pts += 10
            elif result.mfi > 80:    # Overbought
                sell_pts += 10
            elif 40 <= result.mfi <= 60:
                buy_pts += 5  # Neutral bullish

        # ── Breakout (trọng số: 10) ───────────────────────────────
        max_pts += 10
        if result.is_breakout:
            buy_pts += 10
        elif result.breakout_strength > 0:
            buy_pts += result.breakout_strength / 100 * 5  # Partial

        # Normalize to 0-100
        if max_pts > 0:
            result.buy_score  = min(buy_pts  / max_pts * 100, 100.0)
            result.sell_score = min(sell_pts / max_pts * 100, 100.0)
        else:
            result.buy_score = result.sell_score = 0.0

    # ── Strategy Suggestion ──────────────────────────────────────────────────

    def _suggest_strategy(self, result: SignalResult) -> None:
        """
        Suggest chiến lược phù hợp nhất dựa trên indicators.
        Không phải tín hiệu buy/sell — chỉ là gợi ý strategy nào nên dùng.
        """
        e20, e50, e200 = result.ema_20, result.ema_50, result.ema_200
        rsi = result.rsi or 50

        # Breakout: giá phá resistance + volume spike + ADX mạnh
        if result.is_breakout and result.trend_strong:
            result.suggested_strategy = "breakout"
            return

        # Dip buy: full bull EMA structure + RSI pullback 38-48
        if (result.ema_trend == "bull" and
                e20 and e50 and e200 and
                e20 > e50 > e200 and
                38 <= rsi <= 48):
            result.suggested_strategy = "dip_buy"
            return

        # Trend follow: EMA 20 cắt EMA 50 lên + MACD dương + ADX tăng
        if (result.macd_cross == "bull_cross" and
                result.macd_hist is not None and result.macd_hist > 0 and
                result.ema_trend in ("bull", "mixed_bull")):
            result.suggested_strategy = "trend_follow"
            return

        # RSI+MACD: sideways fallback (ADX yếu)
        if not result.trend_strong and rsi < 40 and result.macd_cross == "bull_cross":
            result.suggested_strategy = "rsi_macd"
            return

        # Default
        result.suggested_strategy = "wait"

    # ── Batch Processing ─────────────────────────────────────────────────────

    def calculate_batch(
        self,
        symbols: list[str],
        timeframe: str = "1h",
    ) -> dict[str, SignalResult]:
        """
        Tính signals cho nhiều symbols.
        Fetch OHLCV từ Binance exchange client.
        Return: dict {symbol: SignalResult}
        """
        from src.exchange.client import get_client
        from src.scanner.data_validator import validate_ohlcv
        from src.exchange.websocket import get_ws_manager

        client = get_client()
        ws = get_ws_manager()
        results: dict[str, SignalResult] = {}

        for symbol in symbols:
            try:
                # Fetch OHLCV
                ohlcv = client.fetch_ohlcv(symbol, timeframe=timeframe, limit=self.IDEAL_CANDLES)
                if not ohlcv:
                    continue

                # Validate
                try:
                    ohlcv = validate_ohlcv(symbol, ohlcv, min_candles=self.MIN_CANDLES)
                except Exception as e:
                    logger.warning(f"⚠️ {symbol} validation: {e}")
                    continue

                # Get real-time volume từ aggTrade
                rt_vol = ws.get_realtime_volume(symbol)

                # Calculate
                signal = self.calculate(symbol, ohlcv, timeframe=timeframe, realtime_volume=rt_vol)
                if signal:
                    results[symbol] = signal
                    self._log_signal_summary(signal)

            except Exception as e:
                logger.error(f"❌ Batch calc {symbol}: {e}")

        logger.info(f"✅ Signal Engine: {len(results)}/{len(symbols)} symbols calculated")
        return results

    def _log_signal_summary(self, s: SignalResult) -> None:
        """Log một dòng summary cho signal."""
        breakout_flag = "🚀" if s.is_breakout else ""
        logger.debug(
            f"  📈 {s.symbol:<14} "
            f"RSI:{s.rsi or 0:5.1f} "
            f"ADX:{s.adx or 0:5.1f} "
            f"EMA:{s.ema_trend:<10} "
            f"Buy:{s.buy_score:5.1f} "
            f"Sell:{s.sell_score:5.1f} "
            f"→ {s.suggested_strategy} {breakout_flag}"
        )

    # ── Cache Access ─────────────────────────────────────────────────────────

    def get_cached(self, symbol: str) -> Optional[SignalResult]:
        return self._cache.get(symbol)

    def get_all_cached(self) -> dict[str, SignalResult]:
        return self._cache.copy()

    def clear_cache(self) -> None:
        self._cache.clear()


# ─── Singleton ───────────────────────────────────────────────────────────────

_signal_engine: Optional[SignalEngine] = None

def get_signal_engine() -> SignalEngine:
    global _signal_engine
    if _signal_engine is None:
        _signal_engine = SignalEngine()
    return _signal_engine
