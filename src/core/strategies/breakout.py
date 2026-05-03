"""
core/strategies/breakout.py — Breakout Buy Strategy (Bull Run Primary)

Điều kiện BUY (theo claude.md):
  - Coin trong watchlist (momentum score > 0)
  - ADX(14) > 25 (trend đủ mạnh, tránh sideways)
  - Giá close > resistance (highest close 20 ngày)
  - Volume candle hiện tại > 2x average volume 20 candles
  - EMA 20 > EMA 50 (uptrend market structure)

EXIT signals (check_sell):
  - Trailing SL hit (handled bởi ExitManager, strategy chỉ confirm)
  - Momentum Exit: volume sụp < 50% avg + RSI divergence

Position size: 8-10% (high conviction)
Timeframe: 4h trend context + 1h entry
"""
import logging
from src.core.strategy_base import BaseStrategy, BuyDecision, SellDecision
from src.core.signal_engine import SignalResult
from src.config import Config

logger = logging.getLogger(__name__)


class BreakoutStrategy(BaseStrategy):
    name = "breakout"
    description = "Mua khi giá phá resistance + volume spike + trend mạnh (ADX>25)"

    # Tunable params
    MIN_ADX = 25             # ADX phải > threshold
    MIN_WATCHLIST_SCORE = 40 # Momentum score từ scanner
    MIN_BUY_SCORE = 45       # Signal engine buy score threshold
    POSITION_SIZE_PCT = 0.09 # 9% portfolio (high conviction)
    MIN_MACD_CONFIRM = True  # MACD hist phải dương

    def check_buy(self, symbol: str, signal: SignalResult,
                  watchlist_score: float = 0.0) -> BuyDecision:
        """
        Check điều kiện breakout buy.
        Tất cả conditions phải đồng thời đúng.
        """
        reasons_fail = []
        reasons_ok   = []

        # ── 1. Breakout confirmed ──────────────────────────────────
        if not signal.is_breakout:
            reasons_fail.append("Chưa phá resistance 20d")
        else:
            reasons_ok.append(f"Breakout! strength={signal.breakout_strength:.0f}")

        # ── 2. ADX > 25 (trend strength gate) ────────────────────
        if signal.adx is None or signal.adx < self.MIN_ADX:
            adx_str = f"{signal.adx:.1f}" if signal.adx else "N/A"
            reasons_fail.append(f"ADX={adx_str} < {self.MIN_ADX} (trend yếu)")
        else:
            reasons_ok.append(f"ADX={signal.adx:.1f} ✓")

        # ── 3. EMA 20 > EMA 50 (uptrend structure) ───────────────
        if signal.ema_trend not in ("bull", "mixed_bull"):
            reasons_fail.append(f"EMA trend={signal.ema_trend} (cần bull/mixed_bull)")
        else:
            reasons_ok.append(f"EMA trend={signal.ema_trend} ✓")

        # ── 4. RSI không overbought ───────────────────────────────
        if signal.rsi and signal.rsi > 78:
            reasons_fail.append(f"RSI={signal.rsi:.1f} overbought (> 78)")
        elif signal.rsi:
            reasons_ok.append(f"RSI={signal.rsi:.1f} OK")

        # ── 5. MACD confirmation (optional nhưng tăng confidence) ─
        macd_ok = (signal.macd_hist is not None and signal.macd_hist > 0)
        if macd_ok:
            reasons_ok.append(f"MACD hist={signal.macd_hist:.4f} ✓")
        else:
            reasons_fail.append("MACD hist âm (không confirm)")

        # ── 6. OBV rising (volume confirmation) ──────────────────
        if signal.obv_trend == "rising":
            reasons_ok.append("OBV rising ✓")
        elif signal.obv_trend == "falling":
            reasons_fail.append("OBV falling (smart money không tham gia)")

        # ── 7. Watchlist score ────────────────────────────────────
        if watchlist_score < self.MIN_WATCHLIST_SCORE:
            reasons_fail.append(f"Watchlist score={watchlist_score:.0f} < {self.MIN_WATCHLIST_SCORE}")
        else:
            reasons_ok.append(f"Scanner score={watchlist_score:.0f} ✓")

        # ── Decision ─────────────────────────────────────────────
        # Hard requirements: breakout + ADX + EMA trend
        hard_conditions = [
            signal.is_breakout,
            signal.adx is not None and signal.adx >= self.MIN_ADX,
            signal.ema_trend in ("bull", "mixed_bull"),
        ]

        if all(hard_conditions):
            # Calculate confidence từ how many soft conditions pass
            soft_ok = sum([macd_ok, signal.obv_trend == "rising",
                           watchlist_score >= self.MIN_WATCHLIST_SCORE,
                           signal.rsi is None or signal.rsi <= 78])
            confidence = 60 + soft_ok * 10  # 60-100
            confidence = min(confidence, 95)

            reason = f"BREAKOUT: {' | '.join(reasons_ok[:4])}"
            logger.info(f"  🚀 BUY {symbol} [{self.name}] confidence={confidence:.0f}% — {reason}")

            return BuyDecision(
                should_buy=True,
                confidence=confidence,
                reason=reason,
                position_size_pct=self.POSITION_SIZE_PCT,
                notes=f"Soft fails: {', '.join(reasons_fail)}" if reasons_fail else "",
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
        Strategy-level sell signals (supplement ExitManager).
        ExitManager đã handle trailing SL / partial TP / time exit.
        Strategy chỉ detect momentum deterioration sớm hơn.
        """
        reasons = []

        # ── Momentum Exit: Volume sụp ─────────────────────────────
        if (signal.realtime_volume_ratio > 0 and
                signal.realtime_volume_ratio < Config.MOMENTUM_EXIT_VOLUME_DROP):
            reasons.append(f"Volume sụp: ratio={signal.realtime_volume_ratio:.2f}")

        # ── RSI bắt đầu giảm mạnh từ overbought ──────────────────
        if signal.rsi and signal.rsi > 75:
            reasons.append(f"RSI={signal.rsi:.1f} overbought → sắp đảo chiều")

        # ── MACD bear cross ───────────────────────────────────────
        if signal.macd_cross == "bear_cross":
            reasons.append("MACD bear cross")

        # ── EMA breakdown ────────────────────────────────────────
        if signal.ema_trend in ("bear", "mixed_bear"):
            reasons.append(f"EMA breakdown: {signal.ema_trend}")

        if len(reasons) >= 2:
            return SellDecision(
                should_sell=True,
                sell_pct=1.0,
                reason=f"Momentum Exit: {' | '.join(reasons[:2])}",
                urgency="urgent",
            )

        return SellDecision(should_sell=False, sell_pct=0.0,
                            reason="Breakout momentum còn tốt")
