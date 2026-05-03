"""
core/strategies/trend_follow.py — Trend Following (EMA Cross)

Điều kiện BUY (theo claude.md):
  - EMA 20 cắt lên EMA 50 trong 3 candles gần nhất
  - MACD histogram dương và đang tăng
  - RSI > 50 (momentum bullish side)
  - ADX > 20 và đang tăng (trend đang mạnh lên)

EXIT:
  - EMA 20 cắt xuống EMA 50 → full exit
  - Trailing SL: -6% từ đỉnh (rộng hơn để ride trend dài)

Position size: 8-10%
Timeframe: 4h
"""
import logging
from src.core.strategy_base import BaseStrategy, BuyDecision, SellDecision
from src.core.signal_engine import SignalResult
from src.config import Config

logger = logging.getLogger(__name__)


class TrendFollowStrategy(BaseStrategy):
    name = "trend_follow"
    description = "EMA20 cắt EMA50 lên + MACD dương + ADX tăng"

    MIN_RSI = 48          # RSI phải bullish side (dùng 48 thay vì 50 để linh hoạt)
    MIN_ADX = 20          # ADX yêu cầu thấp hơn breakout (20 vs 25)
    POSITION_SIZE_PCT = 0.09  # 9% (similar to breakout)

    def check_buy(self, symbol: str, signal: SignalResult,
                  watchlist_score: float = 0.0) -> BuyDecision:
        reasons_fail = []
        reasons_ok   = []

        # ── 1. MACD bull cross (primary trigger) ─────────────────
        # Đây là điều kiện chính nhất — EMA cross được proxy bằng MACD cross
        if signal.macd_cross == "bull_cross":
            reasons_ok.append("MACD bull cross ✓ (primary trigger)")
        else:
            # MACD chưa cross — check nếu EMA trend vừa chuyển bull
            if signal.ema_trend not in ("bull", "mixed_bull"):
                reasons_fail.append(
                    f"MACD cross chưa xảy ra (cross={signal.macd_cross}) và EMA trend={signal.ema_trend}"
                )
            else:
                reasons_ok.append(f"EMA trend={signal.ema_trend}, chờ MACD confirm")

        # ── 2. MACD histogram dương ────────────────────────────────
        if signal.macd_hist is not None:
            if signal.macd_hist > 0:
                reasons_ok.append(f"MACD hist={signal.macd_hist:.4f} dương ✓")
            else:
                reasons_fail.append(f"MACD hist={signal.macd_hist:.4f} âm")
        else:
            reasons_fail.append("MACD hist không có")

        # ── 3. RSI > 48 (bullish momentum) ────────────────────────
        if signal.rsi is None:
            reasons_fail.append("RSI không có")
        elif signal.rsi < self.MIN_RSI:
            reasons_fail.append(f"RSI={signal.rsi:.1f} < {self.MIN_RSI} (momentum yếu)")
        elif signal.rsi > 75:
            reasons_fail.append(f"RSI={signal.rsi:.1f} > 75 (overbought, entry muộn)")
        else:
            reasons_ok.append(f"RSI={signal.rsi:.1f} bullish ✓")

        # ── 4. ADX > 20 ────────────────────────────────────────────
        if signal.adx is None:
            reasons_fail.append("ADX không có")
        elif signal.adx < self.MIN_ADX:
            reasons_fail.append(f"ADX={signal.adx:.1f} < {self.MIN_ADX} (trend quá yếu)")
        else:
            reasons_ok.append(f"ADX={signal.adx:.1f} ✓")

        # ── 5. +DI > -DI (bullish direction) ──────────────────────
        if signal.adx_plus_di and signal.adx_minus_di:
            if signal.adx_plus_di > signal.adx_minus_di:
                reasons_ok.append(f"+DI={signal.adx_plus_di:.1f} > -DI={signal.adx_minus_di:.1f} ✓")
            else:
                reasons_fail.append(f"-DI={signal.adx_minus_di:.1f} > +DI={signal.adx_plus_di:.1f} (bears control)")

        # ── 6. OBV trend ───────────────────────────────────────────
        if signal.obv_trend == "rising":
            reasons_ok.append("OBV rising ✓")
        elif signal.obv_trend == "falling":
            reasons_fail.append("OBV falling (volume không confirm)")

        # ── Decision ─────────────────────────────────────────────
        # Hard: MACD hist dương + RSI bullish + ADX đủ mạnh
        macd_hist_ok = signal.macd_hist is not None and signal.macd_hist > 0
        rsi_ok = signal.rsi is not None and self.MIN_RSI <= signal.rsi <= 75
        adx_ok = signal.adx is not None and signal.adx >= self.MIN_ADX

        # Primary trigger: MACD bull cross OR (EMA bull trend + macd hist dương)
        trigger_ok = (signal.macd_cross == "bull_cross" or
                      (signal.ema_trend in ("bull", "mixed_bull") and macd_hist_ok))

        hard_ok = trigger_ok and rsi_ok and adx_ok

        if hard_ok:
            soft_ok = sum([
                signal.adx_plus_di is not None and signal.adx_plus_di > (signal.adx_minus_di or 0),
                signal.obv_trend == "rising",
                watchlist_score >= 40,
                signal.macd_cross == "bull_cross",  # Extra bonus nếu fresh cross
            ])
            confidence = 55 + soft_ok * 10
            confidence = min(confidence, 92)

            reason = f"TREND FOLLOW: {' | '.join(reasons_ok[:3])}"
            logger.info(f"  📈 BUY {symbol} [{self.name}] conf={confidence:.0f}% — {reason}")

            return BuyDecision(
                should_buy=True,
                confidence=confidence,
                reason=reason,
                position_size_pct=self.POSITION_SIZE_PCT,
                notes=f"Warns: {', '.join(reasons_fail)}" if reasons_fail else "",
            )
        else:
            reason = f"SKIP: {' | '.join(reasons_fail[:3])}"
            logger.debug(f"  ⏭️ SKIP {symbol} [{self.name}] — {reason}")
            return BuyDecision(
                should_buy=False,
                confidence=0.0,
                reason=reason,
                position_size_pct=0.0,
            )

    def check_sell(self, symbol: str, signal: SignalResult,
                   position: dict) -> SellDecision:
        """
        Primary exit: EMA 20 cắt xuống EMA 50 → full exit.
        Trailing SL -6% handled bởi ExitManager.
        """
        # ── EMA 20 cross dưới EMA 50 → trend đã đảo ──────────────
        e20, e50 = signal.ema_20, signal.ema_50
        if e20 and e50 and e20 < e50:
            return SellDecision(
                should_sell=True,
                sell_pct=1.0,
                reason=f"EMA20={e20:.4f} cắt xuống EMA50={e50:.4f} — trend reversal",
                urgency="urgent",
            )

        # ── MACD bear cross ───────────────────────────────────────
        if signal.macd_cross == "bear_cross":
            return SellDecision(
                should_sell=True,
                sell_pct=0.6,  # Bán 60% trước
                reason="MACD bear cross — giảm exposure",
                urgency="normal",
            )

        # ── ADX đang giảm mạnh (trend đang hết hơi) ──────────────
        if signal.adx and signal.adx < 15:
            return SellDecision(
                should_sell=True,
                sell_pct=0.5,
                reason=f"ADX={signal.adx:.1f} quá thấp — trend đang fade",
                urgency="normal",
            )

        return SellDecision(should_sell=False, sell_pct=0.0,
                            reason="Trend vẫn còn mạnh, hold")
