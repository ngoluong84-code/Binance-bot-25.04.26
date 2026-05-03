"""
core/strategies/rsi_macd.py — RSI + MACD Sideways Fallback

Chỉ kích hoạt khi Market Regime = SIDEWAYS
(BTC Dominance ổn định, ADX thấp, không có trend rõ)

BUY: RSI(14) < 38 AND MACD bull cross AND MFI oversold (<35)
SELL: RSI > 65 OR Strategy-level SL (-3%) OR TP (+6%)

Position size: 3-5% (nhỏ hơn vì sideways ít dự đoán hơn)
Timeframe: 1h (tần suất cao hơn)
"""
import logging
from src.core.strategy_base import BaseStrategy, BuyDecision, SellDecision
from src.core.signal_engine import SignalResult
from src.config import Config

logger = logging.getLogger(__name__)


class RsiMacdStrategy(BaseStrategy):
    name = "rsi_macd"
    description = "RSI oversold + MACD bull cross trong sideways market"

    RSI_OVERSOLD    = 38   # RSI phải < threshold
    RSI_TAKE_PROFIT = 65   # RSI sell zone
    MFI_OVERSOLD    = 35   # MFI confirmation
    MAX_ADX         = 22   # Chỉ trade khi ADX thấp (sideways)
    POSITION_SIZE_PCT = 0.04  # 4% (nhỏ, conservative)

    def check_buy(self, symbol: str, signal: SignalResult,
                  watchlist_score: float = 0.0) -> BuyDecision:
        reasons_fail = []
        reasons_ok   = []

        # ── 0. Confirm sideways (ADX phải thấp) ───────────────────
        if signal.adx and signal.adx > self.MAX_ADX:
            return BuyDecision(
                should_buy=False,
                confidence=0.0,
                reason=f"ADX={signal.adx:.1f} > {self.MAX_ADX} — không phải sideways, dùng strategy khác",
                position_size_pct=0.0,
            )

        # ── 1. RSI < 38 (oversold trong sideways) ─────────────────
        if signal.rsi is None:
            reasons_fail.append("RSI không có")
        elif signal.rsi >= self.RSI_OVERSOLD:
            reasons_fail.append(f"RSI={signal.rsi:.1f} >= {self.RSI_OVERSOLD} (chưa oversold)")
        else:
            reasons_ok.append(f"RSI={signal.rsi:.1f} oversold ✓")

        # ── 2. MACD bull cross ────────────────────────────────────
        if signal.macd_cross != "bull_cross":
            # Fallback: MACD hist bắt đầu cải thiện (tăng từ âm sâu)
            if signal.macd_hist is not None and signal.macd_hist > -0.001 * signal.price:
                reasons_ok.append(f"MACD hist đang hồi phục ({signal.macd_hist:.4f})")
            else:
                reasons_fail.append(f"MACD cross={signal.macd_cross} (cần bull_cross)")
        else:
            reasons_ok.append("MACD bull cross ✓")

        # ── 3. MFI oversold confirmation ──────────────────────────
        if signal.mfi is None:
            reasons_fail.append("MFI không có")
        elif signal.mfi > self.MFI_OVERSOLD:
            reasons_fail.append(f"MFI={signal.mfi:.0f} > {self.MFI_OVERSOLD} (chưa oversold)")
        else:
            reasons_ok.append(f"MFI={signal.mfi:.0f} oversold ✓")

        # ── 4. Stochastic RSI confirmation ─────────────────────────
        if signal.stoch_rsi_k is not None and signal.stoch_rsi_k < 20:
            reasons_ok.append(f"StochRSI K={signal.stoch_rsi_k:.0f} oversold ✓")
        elif signal.stoch_rsi_k is not None:
            reasons_fail.append(f"StochRSI K={signal.stoch_rsi_k:.0f} (cần < 20)")

        # ── 5. Không có bear EMA trend mạnh ───────────────────────
        if signal.ema_trend == "bear":
            reasons_fail.append("EMA trend=bear (sideways strategy tránh downtrend rõ)")
        else:
            reasons_ok.append(f"EMA={signal.ema_trend} OK")

        # ── Decision ─────────────────────────────────────────────
        rsi_ok = signal.rsi is not None and signal.rsi < self.RSI_OVERSOLD
        mfi_ok = signal.mfi is not None and signal.mfi < self.MFI_OVERSOLD
        macd_ok = signal.macd_cross == "bull_cross" or (
            signal.macd_hist is not None and signal.macd_hist > -0.001 * signal.price
        )
        not_strong_bear = signal.ema_trend != "bear"

        hard_ok = rsi_ok and mfi_ok and macd_ok and not_strong_bear

        if hard_ok:
            soft_ok = sum([
                signal.stoch_rsi_k is not None and signal.stoch_rsi_k < 20,
                signal.macd_cross == "bull_cross",  # Full cross = more confidence
                signal.obv_trend != "falling",
            ])
            confidence = 45 + soft_ok * 10
            confidence = min(confidence, 75)  # Cap thấp hơn do sideways ít dự đoán

            reason = f"RSI+MACD: {' | '.join(reasons_ok[:3])}"
            logger.info(f"  🔄 BUY {symbol} [{self.name}] conf={confidence:.0f}% — {reason}")

            return BuyDecision(
                should_buy=True,
                confidence=confidence,
                reason=reason,
                position_size_pct=self.POSITION_SIZE_PCT,
                notes=f"Sideways trade — size nhỏ. Warns: {', '.join(reasons_fail)}" if reasons_fail else "Sideways trade",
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
        RSI/MACD strategy: quick exits vì sideways range-bound.
        Target: RSI > 65 hoặc giá chạm upper range.
        """
        # ── RSI overbought trong sideways ─────────────────────────
        if signal.rsi and signal.rsi >= self.RSI_TAKE_PROFIT:
            return SellDecision(
                should_sell=True,
                sell_pct=1.0,
                reason=f"RSI={signal.rsi:.1f} đạt TP zone ({self.RSI_TAKE_PROFIT}) — sideways full exit",
                urgency="normal",
            )

        # ── MACD bear cross trong sideways ────────────────────────
        if signal.macd_cross == "bear_cross":
            return SellDecision(
                should_sell=True,
                sell_pct=1.0,
                reason="MACD bear cross — exit sideways position",
                urgency="normal",
            )

        # ── MFI overbought ────────────────────────────────────────
        if signal.mfi and signal.mfi > 80:
            return SellDecision(
                should_sell=True,
                sell_pct=0.7,
                reason=f"MFI={signal.mfi:.0f} overbought — partial exit",
                urgency="normal",
            )

        return SellDecision(should_sell=False, sell_pct=0.0,
                            reason="RSI/MACD còn trong profit zone")


# ── Strategy Registry ─────────────────────────────────────────────────────────

def get_strategy(name: str) -> BaseStrategy:
    """Factory: trả về strategy instance theo tên."""
    from src.core.strategies.breakout import BreakoutStrategy
    from src.core.strategies.dip_buy import DipBuyStrategy
    from src.core.strategies.trend_follow import TrendFollowStrategy

    registry = {
        "breakout":     BreakoutStrategy,
        "dip_buy":      DipBuyStrategy,
        "trend_follow": TrendFollowStrategy,
        "rsi_macd":     RsiMacdStrategy,
    }
    cls = registry.get(name)
    if not cls:
        raise ValueError(f"Unknown strategy: '{name}'. Valid: {list(registry.keys())}")
    return cls()


def get_all_strategies() -> list[BaseStrategy]:
    """Trả về tất cả strategies theo priority order."""
    from src.core.strategies.breakout import BreakoutStrategy
    from src.core.strategies.dip_buy import DipBuyStrategy
    from src.core.strategies.trend_follow import TrendFollowStrategy

    return [
        BreakoutStrategy(),    # Bull run primary
        DipBuyStrategy(),      # Dip in uptrend
        TrendFollowStrategy(), # EMA cross
        RsiMacdStrategy(),     # Sideways fallback
    ]
