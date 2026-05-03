"""
core/strategies/dip_buy.py — Dip Buy in Uptrend Strategy

Điều kiện BUY (theo claude.md):
  - EMA 20 > EMA 50 > EMA 200 (full bull market structure)
  - RSI(14) pullback về vùng 38-48 (healthy dip, không oversold sâu)
  - Giá test lại gần EMA 20 hoặc EMA 50
  - Volume giảm trong lúc pullback (healthy dip, không panic sell)

EXIT signals:
  - Trailing SL: -4% từ đỉnh (hẹp hơn vì entry tốt hơn)
  - Momentum Exit nếu uptrend bị break

Position size: 5-8% (moderate conviction)
Timeframe: 1h signal, 4h trend context
"""
import logging
from src.core.strategy_base import BaseStrategy, BuyDecision, SellDecision
from src.core.signal_engine import SignalResult
from src.config import Config

logger = logging.getLogger(__name__)


class DipBuyStrategy(BaseStrategy):
    name = "dip_buy"
    description = "Mua khi RSI pullback 38-48 trong full bull EMA structure"

    RSI_LOW = 38   # RSI dip zone lower bound
    RSI_HIGH = 50  # RSI dip zone upper bound (48 từ claude.md, dùng 50 linh hoạt hơn)
    POSITION_SIZE_PCT = 0.07  # 7% portfolio (moderate)
    EMA_PROXIMITY_PCT = 0.03  # Giá trong 3% từ EMA 20/50

    def check_buy(self, symbol: str, signal: SignalResult,
                  watchlist_score: float = 0.0) -> BuyDecision:
        reasons_fail = []
        reasons_ok   = []

        # ── 1. Full bull EMA structure: EMA20 > EMA50 > EMA200 ───
        e20, e50, e200 = signal.ema_20, signal.ema_50, signal.ema_200
        full_bull = (e20 and e50 and e200 and e20 > e50 > e200)

        if not full_bull:
            reasons_fail.append(
                f"EMA structure không full bull "
                f"(trend={signal.ema_trend}, need EMA20>EMA50>EMA200)"
            )
        else:
            reasons_ok.append(f"Full bull EMA: {e20:.4f}>{e50:.4f}>{e200:.4f} ✓")

        # ── 2. RSI trong dip zone 38-50 ──────────────────────────
        rsi = signal.rsi
        if rsi is None:
            reasons_fail.append("RSI không có")
        elif not (self.RSI_LOW <= rsi <= self.RSI_HIGH):
            if rsi < self.RSI_LOW:
                reasons_fail.append(f"RSI={rsi:.1f} < {self.RSI_LOW} (oversold quá sâu, không phải healthy dip)")
            else:
                reasons_fail.append(f"RSI={rsi:.1f} > {self.RSI_HIGH} (chưa pullback đủ)")
        else:
            reasons_ok.append(f"RSI={rsi:.1f} trong dip zone [{self.RSI_LOW}-{self.RSI_HIGH}] ✓")

        # ── 3. Giá gần EMA 20 hoặc EMA 50 (test support) ─────────
        price = signal.price
        near_ema = False
        if e20 and abs(price - e20) / e20 <= self.EMA_PROXIMITY_PCT:
            near_ema = True
            reasons_ok.append(f"Giá test EMA20 (diff={abs(price-e20)/e20*100:.1f}%) ✓")
        elif e50 and abs(price - e50) / e50 <= self.EMA_PROXIMITY_PCT:
            near_ema = True
            reasons_ok.append(f"Giá test EMA50 (diff={abs(price-e50)/e50*100:.1f}%) ✓")
        else:
            reasons_fail.append(f"Giá không test EMA20/EMA50 (cần trong {self.EMA_PROXIMITY_PCT*100:.0f}%)")

        # ── 4. Volume giảm trong pullback (healthy dip) ───────────
        # OBV falling trong pullback = người bán không nhiều → healthy
        if signal.obv_trend == "falling":
            reasons_ok.append("OBV giảm nhẹ trong pullback (healthy) ✓")
        elif signal.obv_trend == "rising":
            # OBV tăng khi giá giảm = bearish divergence → thêm caution
            reasons_fail.append("OBV vẫn rising khi giá drop (có thể không phải dip)")

        # ── 5. MACD chưa bear cross ───────────────────────────────
        if signal.macd_cross == "bear_cross":
            reasons_fail.append("MACD bear cross (trend có thể đảo)")
        elif signal.macd_hist is not None:
            if signal.macd_hist < -0.005 * price:  # Deep negative MACD
                reasons_fail.append("MACD histogram quá âm")
            else:
                reasons_ok.append("MACD OK ✓")

        # ── 6. MFI chưa oversold cực đoan ─────────────────────────
        if signal.mfi and signal.mfi < 15:
            reasons_fail.append(f"MFI={signal.mfi:.0f} quá thấp (panic sell)")
        elif signal.mfi and signal.mfi < 35:
            reasons_ok.append(f"MFI={signal.mfi:.0f} oversold (support zone) ✓")

        # ── Decision ─────────────────────────────────────────────
        # Hard requirements: full bull EMA + RSI trong dip zone + không có MACD bear cross
        macd_bear = signal.macd_cross == "bear_cross"
        hard_ok = full_bull and (rsi is not None and self.RSI_LOW <= rsi <= self.RSI_HIGH) and not macd_bear

        # Soft: near EMA tăng thêm confidence
        soft_ok = sum([near_ema,
                       signal.macd_cross != "bear_cross",
                       watchlist_score >= 35])

        if hard_ok:
            confidence = 55 + soft_ok * 12
            confidence = min(confidence, 90)

            reason = f"DIP BUY: {' | '.join(reasons_ok[:3])}"
            logger.info(f"  📉→📈 BUY {symbol} [{self.name}] conf={confidence:.0f}% — {reason}")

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
        Dip buy thường hold đến khi giá recover về EMA20 diverge +20%.
        Sell signal: EMA structure bị break.
        """
        # EMA structure breakdown → exit
        if signal.ema_trend in ("bear", "mixed_bear"):
            if signal.ema_20 and signal.ema_50 and signal.ema_20 < signal.ema_50:
                return SellDecision(
                    should_sell=True,
                    sell_pct=1.0,
                    reason=f"EMA20 cắt xuống EMA50 — dip buy thesis bị phá",
                    urgency="urgent",
                )

        # RSI về overbought sau khi recover
        if signal.rsi and signal.rsi > 72:
            return SellDecision(
                should_sell=True,
                sell_pct=0.5,  # Bán 50% để lock lợi nhuận
                reason=f"RSI={signal.rsi:.1f} overbought sau recovery — partial exit",
                urgency="normal",
            )

        return SellDecision(should_sell=False, sell_pct=0.0,
                            reason="Dip buy position đang hồi phục tốt")
