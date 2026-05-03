"""
core/exit_manager.py — Exit Manager (v0.2.1 đầy đủ)

Quản lý tất cả exit triggers cho open positions:

1. Trailing Stop Loss    — -5% từ highest close sau entry
2. Partial Take Profit   — bán 40% khi +15%
3. Hard Stop Loss        — -8% từ entry (bảo vệ tuyệt đối)
4. Time-based Exit       — đóng sau 7 ngày không di chuyển
5. Momentum Exit ★       — exit sớm khi volume sụp + RSI divergence + rơi khỏi top 25
6. Re-entry Logic ★      — cooldown 2h sau SL, max 2 re-entry/coin/ngày

Pipeline mỗi price tick:
  check_exits(position, current_price, signal) →
    ExitDecision(should_exit, sell_pct, reason, urgency)

Re-entry pipeline:
  record_exit(symbol, reason) → cooldown
  can_reenter(symbol) → bool
  check_reentry(symbol, signal, watchlist_score) → ReentryDecision
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from src.config import Config

logger = logging.getLogger(__name__)


# ─── Data Classes ─────────────────────────────────────────────────────────────

@dataclass
class ExitDecision:
    """Kết quả kiểm tra exit condition cho một position."""
    should_exit: bool
    sell_pct: float         # 1.0 = full close | 0.4 = partial TP
    reason: str             # Lý do exit rõ ràng
    urgency: str = "normal" # "normal" | "urgent" | "critical"
    exit_type: str = ""     # "trailing_sl" | "partial_tp" | "hard_stop" | "time_exit" | "momentum_exit" | "strategy_sell"

    def to_dict(self) -> dict:
        return {
            "should_exit": self.should_exit,
            "sell_pct": self.sell_pct,
            "reason": self.reason,
            "urgency": self.urgency,
            "exit_type": self.exit_type,
        }


@dataclass
class ReentryDecision:
    """Kết quả kiểm tra re-entry sau khi position bị đóng."""
    can_reenter: bool
    reason: str
    suggested_strategy: str = ""
    confidence: float = 0.0


@dataclass
class CooldownRecord:
    """Track cooldown cho một symbol sau khi exit."""
    symbol: str
    exit_time: datetime
    exit_reason: str
    reentry_count_today: int = 0
    last_reentry_date: Optional[datetime] = None


# ─── Exit Manager ─────────────────────────────────────────────────────────────

class ExitManager:
    """
    Quản lý tất cả exit conditions và re-entry logic.

    Được gọi mỗi price tick (hoặc mỗi candle close) cho mỗi open position.
    """

    def __init__(self):
        # Re-entry tracking: symbol → CooldownRecord
        self._cooldowns: dict[str, CooldownRecord] = {}

        # Track highest price per position (ngoài DB, trong memory cho speed)
        self._highest_prices: dict[str, float] = {}

        # Track partial TP done per position
        self._partial_tp_done: set[str] = set()

        # Track watchlist miss count per symbol (cho Momentum Exit)
        self._watchlist_miss_count: dict[str, int] = {}

    # ─── Main Exit Check ─────────────────────────────────────────────────────

    def check_exits(
        self,
        position: dict,
        current_price: float,
        signal=None,           # SignalResult | None
        in_watchlist: bool = True,
        watchlist_miss_streak: int = 0,
    ) -> ExitDecision:
        """
        Kiểm tra tất cả exit conditions theo priority order.

        Args:
            position: dict từ OrderManager._positions[symbol]
            current_price: giá hiện tại (real-time)
            signal: SignalResult từ signal engine (optional)
            in_watchlist: coin còn trong watchlist không
            watchlist_miss_streak: số lần liên tiếp rơi khỏi top 25

        Returns ExitDecision — first triggered condition wins.
        """
        symbol = position.get("symbol", "?")
        entry_price = position.get("entry_price", 0)
        trailing_sl = position.get("trailing_sl", 0)
        partial_tp = position.get("partial_tp", 0)
        hard_stop = position.get("hard_stop", 0)
        entry_time = position.get("entry_time")
        partial_tp_done = position.get("partial_tp_done", False) or (symbol in self._partial_tp_done)

        if entry_price <= 0 or current_price <= 0:
            return ExitDecision(should_exit=False, sell_pct=0.0,
                                reason="Invalid price data")

        # Update highest price tracking
        highest = self._update_highest(symbol, current_price, entry_price)

        # Tính PnL%
        pnl_pct = (current_price - entry_price) / entry_price

        # ── Priority 1: Hard Stop Loss (-8% từ entry) ─────────────
        # Check này trước tiên — tuyệt đối, không exception nào
        if hard_stop > 0 and current_price <= hard_stop:
            loss_pct = (hard_stop - entry_price) / entry_price * 100
            logger.warning(
                f"🛑 HARD STOP {symbol}: ${current_price:.6f} <= "
                f"hard_stop=${hard_stop:.6f} (loss={pnl_pct*100:.2f}%)"
            )
            return ExitDecision(
                should_exit=True,
                sell_pct=1.0,
                reason=f"Hard stop -8% từ entry ${entry_price:.6f} → ${current_price:.6f} ({pnl_pct*100:.2f}%)",
                urgency="critical",
                exit_type="hard_stop",
            )

        # ── Priority 2: Trailing Stop Loss ───────────────────────
        # Trailing SL tự động cập nhật theo highest price
        current_trailing_sl = self._calc_trailing_sl(highest, Config.TRAILING_SL_DEFAULT_PCT)

        # Update position's trailing SL nếu cần
        if current_trailing_sl > trailing_sl:
            position["trailing_sl"] = current_trailing_sl
            trailing_sl = current_trailing_sl

        if trailing_sl > 0 and current_price <= trailing_sl:
            logger.warning(
                f"📉 TRAILING SL {symbol}: ${current_price:.6f} <= "
                f"sl=${trailing_sl:.6f} (highest was ${highest:.6f})"
            )
            return ExitDecision(
                should_exit=True,
                sell_pct=1.0,
                reason=(
                    f"Trailing SL hit: ${current_price:.6f} <= ${trailing_sl:.6f} "
                    f"(-{Config.TRAILING_SL_DEFAULT_PCT*100:.0f}% từ high ${highest:.6f})"
                ),
                urgency="urgent",
                exit_type="trailing_sl",
            )

        # ── Priority 3: Partial Take Profit (+15%) ────────────────
        if (not partial_tp_done and
                partial_tp > 0 and
                current_price >= partial_tp):
            self._partial_tp_done.add(symbol)
            position["partial_tp_done"] = True
            logger.info(
                f"💰 PARTIAL TP {symbol}: ${current_price:.6f} >= "
                f"tp=${partial_tp:.6f} (+{pnl_pct*100:.2f}%) → sell {Config.PARTIAL_TP_SELL_SIZE_PCT*100:.0f}%"
            )
            return ExitDecision(
                should_exit=True,
                sell_pct=Config.PARTIAL_TP_SELL_SIZE_PCT,
                reason=(
                    f"Partial TP +{pnl_pct*100:.1f}%: sell {Config.PARTIAL_TP_SELL_SIZE_PCT*100:.0f}% "
                    f"@ ${current_price:.6f}"
                ),
                urgency="normal",
                exit_type="partial_tp",
            )

        # ── Priority 4: Momentum Exit ★ ───────────────────────────
        # Detect sớm khi trend đang chết, trước khi trailing SL trigger
        momentum_exit = self._check_momentum_exit(
            symbol=symbol,
            signal=signal,
            in_watchlist=in_watchlist,
            watchlist_miss_streak=watchlist_miss_streak,
            pnl_pct=pnl_pct,
        )
        if momentum_exit.should_exit:
            return momentum_exit

        # ── Priority 5: Time-based Exit (7 ngày) ──────────────────
        if entry_time:
            time_exit = self._check_time_exit(symbol, entry_time, current_price, entry_price)
            if time_exit.should_exit:
                return time_exit

        # ── Strategy-level sell signals ───────────────────────────
        if signal:
            strategy_exit = self._check_strategy_signals(symbol, signal, position, pnl_pct)
            if strategy_exit.should_exit:
                return strategy_exit

        return ExitDecision(should_exit=False, sell_pct=0.0,
                            reason=f"Hold: ${current_price:.6f} | PnL: {pnl_pct*100:+.2f}%")

    # ─── Individual Exit Checks ───────────────────────────────────────────────

    def _check_momentum_exit(
        self,
        symbol: str,
        signal,
        in_watchlist: bool,
        watchlist_miss_streak: int,
        pnl_pct: float,
    ) -> ExitDecision:
        """
        Momentum Exit triggers (★ v0.2.1 Gap 2 fix):
        1. Volume collapse: realtime_volume_ratio < 50% avg
        2. RSI bearish divergence (giá vẫn cao nhưng RSI giảm)
        3. Coin rơi khỏi top 25 watchlist 2 lần liên tiếp
        """
        if signal is None:
            return ExitDecision(should_exit=False, sell_pct=0.0, reason="No signal")

        triggers = []

        # Trigger 1: Volume collapse
        if (signal.realtime_volume_ratio > 0 and
                signal.realtime_volume_ratio < Config.MOMENTUM_EXIT_VOLUME_DROP):
            triggers.append(
                f"Volume sụp {signal.realtime_volume_ratio*100:.0f}% vs avg "
                f"(< {Config.MOMENTUM_EXIT_VOLUME_DROP*100:.0f}%)"
            )

        # Trigger 2: RSI bearish divergence
        # Giá > entry (profitable) nhưng RSI đang giảm và overbought
        if signal.rsi and signal.rsi > 72 and signal.macd_cross == "bear_cross":
            triggers.append(f"RSI={signal.rsi:.0f} overbought + MACD bear cross (divergence)")
        elif signal.rsi and signal.rsi > 78:
            triggers.append(f"RSI={signal.rsi:.0f} extreme overbought")

        # Trigger 3: Watchlist miss streak >= 2
        if not in_watchlist:
            miss_count = self._watchlist_miss_count.get(symbol, 0) + 1
            self._watchlist_miss_count[symbol] = miss_count
            if miss_count >= 2:
                triggers.append(f"Rơi khỏi top 25 watchlist {miss_count} lần liên tiếp")
        else:
            # Reset miss count nếu vào lại watchlist
            self._watchlist_miss_count[symbol] = 0

        # Cần ít nhất 2 triggers để exit (tránh false positive)
        if len(triggers) >= 2:
            logger.warning(
                f"⚡ MOMENTUM EXIT {symbol}: {' | '.join(triggers)}"
            )
            return ExitDecision(
                should_exit=True,
                sell_pct=1.0,
                reason=f"Momentum Exit: {' | '.join(triggers[:2])}",
                urgency="urgent",
                exit_type="momentum_exit",
            )

        # 1 trigger = cảnh báo nhưng chưa exit
        if triggers:
            logger.debug(f"⚠️ {symbol}: Momentum warning ({triggers[0]}), chưa đủ điều kiện exit")

        return ExitDecision(should_exit=False, sell_pct=0.0,
                            reason=f"Momentum OK (triggers: {len(triggers)}/2)")

    def _check_time_exit(
        self, symbol: str, entry_time: datetime,
        current_price: float, entry_price: float
    ) -> ExitDecision:
        """
        Time-based exit: đóng sau TIME_EXIT_DAYS ngày nếu giá không di chuyển đáng kể.
        "Không di chuyển" = PnL < 5% sau 7 ngày.
        """
        now = datetime.utcnow()
        holding_days = (now - entry_time).total_seconds() / 86400

        if holding_days >= Config.TIME_EXIT_DAYS:
            pnl_pct = (current_price - entry_price) / entry_price

            # Nếu đang có lời tốt (>10%), cho phép hold thêm
            if pnl_pct > 0.10:
                logger.debug(
                    f"⏰ {symbol}: {holding_days:.1f}d nhưng PnL={pnl_pct*100:.1f}% > 10% → tiếp tục hold"
                )
                return ExitDecision(should_exit=False, sell_pct=0.0,
                                    reason=f"Time: {holding_days:.1f}d but PnL={pnl_pct*100:.1f}% > 10%, hold")

            logger.info(
                f"⏰ TIME EXIT {symbol}: {holding_days:.1f} ngày >= {Config.TIME_EXIT_DAYS}d "
                f"| PnL={pnl_pct*100:.2f}%"
            )
            return ExitDecision(
                should_exit=True,
                sell_pct=1.0,
                reason=(
                    f"Time exit: {holding_days:.1f} ngày (max {Config.TIME_EXIT_DAYS}d) "
                    f"| PnL={pnl_pct*100:.2f}%"
                ),
                urgency="normal",
                exit_type="time_exit",
            )

        return ExitDecision(should_exit=False, sell_pct=0.0,
                            reason=f"Time: {holding_days:.1f}/{Config.TIME_EXIT_DAYS}d")

    def _check_strategy_signals(
        self, symbol: str, signal, position: dict, pnl_pct: float
    ) -> ExitDecision:
        """
        Check strategy-level sell signals từ signal engine.
        Chạy sau tất cả price-based exits.
        """
        strategy_name = position.get("strategy", "breakout")

        try:
            from src.core.strategies.rsi_macd import get_strategy
            strategy = get_strategy(strategy_name)
            sell_decision = strategy.check_sell(symbol, signal, position)

            if sell_decision.should_sell:
                return ExitDecision(
                    should_exit=True,
                    sell_pct=sell_decision.sell_pct,
                    reason=f"Strategy [{strategy_name}]: {sell_decision.reason}",
                    urgency=sell_decision.urgency,
                    exit_type="strategy_sell",
                )
        except Exception as e:
            logger.debug(f"Strategy sell check error {symbol}: {e}")

        return ExitDecision(should_exit=False, sell_pct=0.0, reason="Strategy: hold")

    # ─── Trailing SL Calculation ──────────────────────────────────────────────

    def _calc_trailing_sl(self, highest_price: float, pct: float) -> float:
        """Trailing SL = highest_price * (1 - pct)."""
        return highest_price * (1 - pct)

    def _update_highest(self, symbol: str, current_price: float, entry_price: float) -> float:
        """Update và return highest price seen since entry."""
        current_high = self._highest_prices.get(symbol, entry_price)
        if current_price > current_high:
            self._highest_prices[symbol] = current_price
            return current_price
        return current_high

    def get_current_trailing_sl(self, symbol: str, entry_price: float,
                                 pct: float = None) -> float:
        """Get trailing SL hiện tại cho symbol."""
        pct = pct or Config.TRAILING_SL_DEFAULT_PCT
        highest = self._highest_prices.get(symbol, entry_price)
        return self._calc_trailing_sl(highest, pct)

    # ─── Re-entry Logic ★ ─────────────────────────────────────────────────────

    def record_exit(self, symbol: str, exit_reason: str) -> None:
        """
        Ghi nhận exit event, bắt đầu cooldown period.
        Gọi khi position được đóng.
        """
        now = datetime.utcnow()
        existing = self._cooldowns.get(symbol)

        if existing:
            # Tăng reentry count nếu cùng ngày
            today = now.date()
            if existing.last_reentry_date and existing.last_reentry_date.date() == today:
                existing.reentry_count_today += 1
            else:
                existing.reentry_count_today = 0
            existing.exit_time = now
            existing.exit_reason = exit_reason
        else:
            self._cooldowns[symbol] = CooldownRecord(
                symbol=symbol,
                exit_time=now,
                exit_reason=exit_reason,
                reentry_count_today=0,
            )

        # Clean highest price tracking khi close
        self._highest_prices.pop(symbol, None)
        self._partial_tp_done.discard(symbol)
        self._watchlist_miss_count.pop(symbol, None)

        logger.info(
            f"📝 Exit recorded: {symbol} | reason={exit_reason} | "
            f"cooldown={Config.RE_ENTRY_COOLDOWN_HOURS}h"
        )

    def can_reenter(self, symbol: str) -> tuple[bool, str]:
        """
        Check nếu symbol đủ điều kiện re-entry.
        Return: (can_reenter, reason)
        """
        record = self._cooldowns.get(symbol)
        if not record:
            return True, "Chưa có exit record — OK"

        now = datetime.utcnow()

        # Cooldown period check
        cooldown_end = record.exit_time + timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS)
        if now < cooldown_end:
            remaining = (cooldown_end - now).total_seconds() / 60
            return False, f"Cooldown: còn {remaining:.0f} phút (sau {record.exit_reason})"

        # Daily re-entry limit
        today = now.date()
        if (record.last_reentry_date and
                record.last_reentry_date.date() == today and
                record.reentry_count_today >= Config.RE_ENTRY_MAX_PER_DAY):
            return False, (
                f"Đã re-entry {record.reentry_count_today}x hôm nay "
                f"(max {Config.RE_ENTRY_MAX_PER_DAY}/ngày)"
            )

        return True, "Cooldown xong, re-entry OK"

    def check_reentry(
        self,
        symbol: str,
        signal,              # SignalResult
        watchlist_score: float = 0.0,
        in_watchlist: bool = True,
    ) -> ReentryDecision:
        """
        Đánh giá có nên re-entry sau khi đã exit không.

        Điều kiện re-entry (theo claude.md):
        1. Cooldown xong (2h)
        2. Coin vẫn trong top 25 watchlist
        3. Momentum score tăng so với lần exit
        4. Signal engine vẫn bullish

        Return: ReentryDecision
        """
        # Gate 1: Cooldown
        ok, reason = self.can_reenter(symbol)
        if not ok:
            return ReentryDecision(can_reenter=False, reason=reason)

        # Gate 2: Phải vẫn trong watchlist
        if not in_watchlist:
            return ReentryDecision(
                can_reenter=False,
                reason=f"{symbol} đã rơi khỏi watchlist — không re-entry",
            )

        # Gate 3: Momentum score đủ mạnh
        if watchlist_score < 40:
            return ReentryDecision(
                can_reenter=False,
                reason=f"Momentum score={watchlist_score:.0f} quá thấp (< 40) để re-entry",
            )

        # Gate 4: Signal engine còn bullish
        if signal is None:
            return ReentryDecision(
                can_reenter=False,
                reason="Không có signal để đánh giá",
            )

        buy_score = signal.buy_score
        if buy_score < 45:
            return ReentryDecision(
                can_reenter=False,
                reason=f"Buy score={buy_score:.0f} chưa đủ mạnh (< 45) để re-entry",
            )

        # Tất cả conditions OK
        strategy = signal.suggested_strategy if signal.suggested_strategy != "wait" else "breakout"
        confidence = min(buy_score * 0.8, 75)  # Cap confidence ở 75% cho re-entry

        # Update reentry tracking
        record = self._cooldowns.get(symbol)
        if record:
            record.last_reentry_date = datetime.utcnow()
            record.reentry_count_today = record.reentry_count_today + 1

        logger.info(
            f"🔄 RE-ENTRY {symbol}: score={watchlist_score:.0f} | "
            f"buy_score={buy_score:.0f} | strategy={strategy}"
        )

        return ReentryDecision(
            can_reenter=True,
            reason=f"Re-entry OK: score={watchlist_score:.0f} buy={buy_score:.0f}",
            suggested_strategy=strategy,
            confidence=confidence,
        )

    # ─── Position Management Helpers ──────────────────────────────────────────

    def initialize_position(self, symbol: str, entry_price: float) -> dict:
        """
        Setup exit levels khi mở position mới.
        Return: dict với tất cả exit levels.
        """
        trailing_sl = self._calc_trailing_sl(entry_price, Config.TRAILING_SL_DEFAULT_PCT)
        partial_tp = entry_price * (1 + Config.PARTIAL_TP_TRIGGER_PCT)
        hard_stop = entry_price * (1 - Config.HARD_STOP_LOSS_PCT)

        self._highest_prices[symbol] = entry_price

        levels = {
            "trailing_sl": trailing_sl,
            "partial_tp": partial_tp,
            "hard_stop": hard_stop,
            "highest_price": entry_price,
            "partial_tp_done": False,
        }

        logger.info(
            f"📐 Exit levels set for {symbol} @ ${entry_price:.6f}:\n"
            f"   Hard Stop:   ${hard_stop:.6f} (-{Config.HARD_STOP_LOSS_PCT*100:.0f}%)\n"
            f"   Trailing SL: ${trailing_sl:.6f} (-{Config.TRAILING_SL_DEFAULT_PCT*100:.0f}% from high)\n"
            f"   Partial TP:  ${partial_tp:.6f} (+{Config.PARTIAL_TP_TRIGGER_PCT*100:.0f}%)\n"
            f"   Time Exit:   {Config.TIME_EXIT_DAYS} ngày"
        )

        return levels

    def get_position_summary(self, symbol: str, position: dict,
                              current_price: float) -> dict:
        """Summary của position cho dashboard."""
        entry_price = position.get("entry_price", 0)
        highest = self._highest_prices.get(symbol, entry_price)
        pnl_pct = (current_price - entry_price) / entry_price if entry_price > 0 else 0
        current_trailing_sl = self._calc_trailing_sl(highest, Config.TRAILING_SL_DEFAULT_PCT)

        return {
            "symbol": symbol,
            "entry_price": entry_price,
            "current_price": current_price,
            "highest_price": highest,
            "pnl_pct": round(pnl_pct * 100, 2),
            "pnl_usdt": round((current_price - entry_price) * position.get("quantity", 0), 2),
            "trailing_sl": round(current_trailing_sl, 8),
            "trailing_sl_distance_pct": round((current_price - current_trailing_sl) / current_price * 100, 2),
            "partial_tp": position.get("partial_tp", 0),
            "partial_tp_done": position.get("partial_tp_done", False),
            "hard_stop": position.get("hard_stop", 0),
        }

    def get_cooldown_status(self) -> dict:
        """Trả về cooldown status cho tất cả symbols."""
        now = datetime.utcnow()
        result = {}
        for sym, rec in self._cooldowns.items():
            cooldown_end = rec.exit_time + timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS)
            in_cooldown = now < cooldown_end
            result[sym] = {
                "in_cooldown": in_cooldown,
                "exit_time": rec.exit_time.isoformat(),
                "exit_reason": rec.exit_reason,
                "cooldown_ends": cooldown_end.isoformat(),
                "reentry_count_today": rec.reentry_count_today,
                "remaining_minutes": max(0, (cooldown_end - now).total_seconds() / 60),
            }
        return result

    def clear_symbol(self, symbol: str) -> None:
        """Xóa tất cả tracking cho một symbol (dùng khi position closed clean)."""
        self._cooldowns.pop(symbol, None)
        self._highest_prices.pop(symbol, None)
        self._partial_tp_done.discard(symbol)
        self._watchlist_miss_count.pop(symbol, None)


# ─── Singleton ───────────────────────────────────────────────────────────────

_exit_manager: Optional[ExitManager] = None

def get_exit_manager() -> ExitManager:
    global _exit_manager
    if _exit_manager is None:
        _exit_manager = ExitManager()
    return _exit_manager
