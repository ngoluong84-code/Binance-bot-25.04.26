"""
tests/test_exit_manager.py — Tests for Bước 5: Exit Manager
Chạy: python -m pytest tests/test_exit_manager.py -v
"""
import sys
from datetime import datetime, timedelta
sys.path.insert(0, ".")

import pytest
from src.core.exit_manager import ExitManager, ExitDecision, ReentryDecision
from src.core.signal_engine import SignalResult
from src.config import Config


# ─── Helpers ─────────────────────────────────────────────────────────────────

def make_position(
    symbol="VET/USDT",
    entry_price=1.0,
    entry_time=None,
    trailing_sl=0.95,
    partial_tp=1.15,
    hard_stop=0.92,
    highest_price=1.0,
    partial_tp_done=False,
    strategy="breakout",
    quantity=100.0,
    sector="L1",
):
    return {
        "symbol": symbol,
        "entry_price": entry_price,
        "entry_time": entry_time or datetime.utcnow(),
        "trailing_sl": trailing_sl,
        "partial_tp": partial_tp,
        "hard_stop": hard_stop,
        "highest_price": highest_price,
        "partial_tp_done": partial_tp_done,
        "strategy": strategy,
        "quantity": quantity,
        "sector": sector,
    }


def make_signal(
    symbol="VET/USDT",
    price=1.0,
    rsi=55.0,
    macd_cross="none",
    macd_hist=0.005,
    ema_trend="bull",
    ema_20=1.05, ema_50=0.95,
    obv_trend="rising",
    realtime_volume_ratio=1.5,
    buy_score=60.0,
    sell_score=20.0,
    adx=28.0,
    trend_strong=True,
    suggested_strategy="breakout",
) -> SignalResult:
    s = SignalResult(symbol=symbol, timeframe="1h")
    s.price = price
    s.rsi = rsi
    s.macd_cross = macd_cross
    s.macd_hist = macd_hist
    s.ema_trend = ema_trend
    s.ema_20 = ema_20
    s.ema_50 = ema_50
    s.obv_trend = obv_trend
    s.realtime_volume_ratio = realtime_volume_ratio
    s.buy_score = buy_score
    s.sell_score = sell_score
    s.adx = adx
    s.trend_strong = trend_strong
    s.suggested_strategy = suggested_strategy
    return s


@pytest.fixture
def em():
    return ExitManager()


@pytest.fixture
def bullish_signal():
    return make_signal()


@pytest.fixture
def base_position():
    return make_position()


# ─── initialize_position Tests ───────────────────────────────────────────────

class TestInitializePosition:
    def test_levels_correct(self, em):
        levels = em.initialize_position("VET/USDT", entry_price=1.0)
        assert abs(levels["trailing_sl"] - (1.0 * (1 - Config.TRAILING_SL_DEFAULT_PCT))) < 1e-9
        assert abs(levels["partial_tp"]  - (1.0 * (1 + Config.PARTIAL_TP_TRIGGER_PCT))) < 1e-9
        assert abs(levels["hard_stop"]   - (1.0 * (1 - Config.HARD_STOP_LOSS_PCT))) < 1e-9
        assert levels["partial_tp_done"] is False

    def test_highest_price_tracked(self, em):
        em.initialize_position("VET/USDT", entry_price=2.5)
        assert em._highest_prices["VET/USDT"] == 2.5

    def test_tiny_price(self, em):
        levels = em.initialize_position("SHIB/USDT", entry_price=0.0000001)
        assert levels["trailing_sl"] > 0
        assert levels["partial_tp"] > levels["trailing_sl"]
        assert levels["hard_stop"] < levels["trailing_sl"]

    def test_levels_ordering(self, em):
        levels = em.initialize_position("X/USDT", entry_price=100.0)
        assert levels["hard_stop"] < levels["trailing_sl"]
        assert levels["trailing_sl"] < 100.0  # Below entry
        assert levels["partial_tp"] > 100.0   # Above entry


# ─── Hard Stop Loss Tests ────────────────────────────────────────────────────

class TestHardStopLoss:
    def test_hard_stop_triggered(self, em):
        pos = make_position(entry_price=1.0, hard_stop=0.92, trailing_sl=0.91,
                            partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.91)
        assert result.should_exit
        assert result.exit_type == "hard_stop"
        assert result.sell_pct == 1.0
        assert result.urgency == "critical"

    def test_hard_stop_exactly_at_level(self, em):
        pos = make_position(entry_price=1.0, hard_stop=0.92, trailing_sl=0.91,
                            partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.92)
        assert result.should_exit
        assert result.exit_type == "hard_stop"

    def test_hard_stop_not_triggered_above(self, em):
        pos = make_position(entry_price=1.0, hard_stop=0.92, trailing_sl=0.93,
                            partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.94)
        assert result.exit_type != "hard_stop"

    def test_hard_stop_priority_over_trailing(self, em):
        """Hard stop phải được check TRƯỚC trailing SL."""
        # Both would trigger at this price
        pos = make_position(entry_price=1.0, hard_stop=0.92, trailing_sl=0.94,
                            partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.90)
        assert result.exit_type == "hard_stop"  # Hard stop wins


# ─── Trailing Stop Loss Tests ─────────────────────────────────────────────────

class TestTrailingStopLoss:
    def test_trailing_sl_triggered(self, em):
        pos = make_position(entry_price=1.0, trailing_sl=0.95, hard_stop=0.80,
                            partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.94)
        assert result.should_exit
        assert result.exit_type == "trailing_sl"
        assert result.urgency == "urgent"

    def test_trailing_sl_not_triggered_above(self, em):
        pos = make_position(entry_price=1.0, trailing_sl=0.95, hard_stop=0.80,
                            partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.97)
        assert not result.should_exit

    def test_trailing_sl_moves_up_with_price(self, em):
        """Khi giá tăng, trailing SL phải tăng theo."""
        pos = make_position(symbol="X/USDT", entry_price=1.0, trailing_sl=0.95, hard_stop=0.80,
                            partial_tp=2.0, partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)

        # Price rises to 1.20
        em.check_exits(pos, current_price=1.20)
        expected_new_sl = 1.20 * (1 - Config.TRAILING_SL_DEFAULT_PCT)
        assert abs(pos["trailing_sl"] - expected_new_sl) < 1e-8
        assert em._highest_prices["X/USDT"] == 1.20

    def test_trailing_sl_does_not_go_down(self, em):
        """Trailing SL không bao giờ giảm xuống."""
        pos = make_position(entry_price=1.0, trailing_sl=0.95, hard_stop=0.80,
                            partial_tp=2.0, partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)

        # Price rises
        em.check_exits(pos, current_price=1.30)
        sl_after_rise = pos["trailing_sl"]

        # Price drops (but not below SL)
        em.check_exits(pos, current_price=1.20)
        # SL should not have decreased
        assert pos["trailing_sl"] >= sl_after_rise - 1e-9

    def test_trailing_sl_trigger_after_rise(self, em):
        """Classic case: price rises then drops below trailing SL."""
        pos = make_position(entry_price=1.0, trailing_sl=0.95, hard_stop=0.80,
                            partial_tp=2.0, partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)

        # Rise
        em.check_exits(pos, current_price=1.20)  # SL moves to 1.14
        # Fall below new SL
        result = em.check_exits(pos, current_price=1.10)  # 1.10 < 1.14
        assert result.should_exit
        assert result.exit_type == "trailing_sl"


# ─── Partial Take Profit Tests ────────────────────────────────────────────────

class TestPartialTakeProfit:
    def test_partial_tp_triggered(self, em):
        pos = make_position(entry_price=1.0, partial_tp=1.15, hard_stop=0.80,
                            trailing_sl=0.90, partial_tp_done=False)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.16)
        assert result.should_exit
        assert result.exit_type == "partial_tp"
        assert result.sell_pct == Config.PARTIAL_TP_SELL_SIZE_PCT  # 0.40
        assert result.urgency == "normal"

    def test_partial_tp_correct_pct(self):
        """Phải bán đúng 40% theo config."""
        assert Config.PARTIAL_TP_SELL_SIZE_PCT == 0.40

    def test_partial_tp_not_triggered_below(self, em):
        pos = make_position(entry_price=1.0, partial_tp=1.15, hard_stop=0.80,
                            trailing_sl=0.90, partial_tp_done=False)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.10)
        assert result.exit_type != "partial_tp"

    def test_partial_tp_only_once(self, em):
        """Partial TP chỉ trigger một lần, sau đó không trigger lại."""
        pos = make_position(entry_price=1.0, partial_tp=1.15, hard_stop=0.80,
                            trailing_sl=0.90, partial_tp_done=False)
        em.initialize_position("X/USDT", 1.0)

        # First trigger
        result1 = em.check_exits(pos, current_price=1.20)
        assert result1.exit_type == "partial_tp"
        assert pos["partial_tp_done"] is True

        # Second check at same price — should NOT trigger again
        result2 = em.check_exits(pos, current_price=1.20)
        assert result2.exit_type != "partial_tp"

    def test_partial_tp_at_exactly_threshold(self, em):
        pos = make_position(entry_price=1.0, partial_tp=1.15, hard_stop=0.80,
                            trailing_sl=0.90, partial_tp_done=False)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.15)  # Exactly at threshold
        assert result.should_exit
        assert result.exit_type == "partial_tp"


# ─── Time Exit Tests ──────────────────────────────────────────────────────────

class TestTimeExit:
    def test_time_exit_triggered(self, em):
        old_time = datetime.utcnow() - timedelta(days=Config.TIME_EXIT_DAYS + 1)
        pos = make_position(entry_price=1.0, trailing_sl=0.90, hard_stop=0.80,
                            partial_tp=1.15, partial_tp_done=True, entry_time=old_time)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.02)  # Small gain
        assert result.should_exit
        assert result.exit_type == "time_exit"
        assert result.urgency == "normal"

    def test_time_exit_not_triggered_when_profitable(self, em):
        """Không exit nếu PnL > 10% mặc dù đã 7 ngày."""
        old_time = datetime.utcnow() - timedelta(days=Config.TIME_EXIT_DAYS + 1)
        pos = make_position(entry_price=1.0, trailing_sl=0.90, hard_stop=0.80,
                            partial_tp=1.15, partial_tp_done=True, entry_time=old_time)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.15)  # +15% → hold
        assert result.exit_type != "time_exit"

    def test_time_exit_not_triggered_early(self, em):
        pos = make_position(entry_price=1.0, trailing_sl=0.90, hard_stop=0.80,
                            partial_tp=1.15, partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.02)
        assert result.exit_type != "time_exit"

    def test_time_exit_exactly_at_days(self, em):
        old_time = datetime.utcnow() - timedelta(days=Config.TIME_EXIT_DAYS, hours=1)
        pos = make_position(entry_price=1.0, trailing_sl=0.90, hard_stop=0.80,
                            partial_tp=1.15, partial_tp_done=True, entry_time=old_time)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.01)
        assert result.should_exit
        assert result.exit_type == "time_exit"


# ─── Momentum Exit Tests ★ ────────────────────────────────────────────────────

class TestMomentumExit:
    def test_single_trigger_no_exit(self, em):
        """1 trigger không đủ — cần ít nhất 2."""
        pos = make_position(partial_tp_done=True)
        em.initialize_position("VET/USDT", 1.0)
        signal = make_signal(realtime_volume_ratio=0.3)  # Volume sụp (1 trigger)
        result = em.check_exits(pos, current_price=1.05, signal=signal, in_watchlist=True)
        assert result.exit_type != "momentum_exit"

    def test_two_triggers_exit(self, em):
        """Volume sụp + RSI overbought + MACD bear cross = 2 triggers → exit."""
        pos = make_position(partial_tp_done=True)
        em.initialize_position("VET/USDT", 1.0)
        signal = make_signal(
            realtime_volume_ratio=0.3,   # Trigger 1: volume sụp
            rsi=77.0,                    # Trigger 2: RSI overbought
            macd_cross="bear_cross",     # + MACD bear cross
        )
        result = em.check_exits(pos, current_price=1.05, signal=signal, in_watchlist=True)
        assert result.should_exit
        assert result.exit_type == "momentum_exit"

    def test_watchlist_miss_streak_two(self, em):
        """Rơi khỏi top 25 hai lần liên tiếp = trigger."""
        pos = make_position(partial_tp_done=True)
        em.initialize_position("VET/USDT", 1.0)
        signal = make_signal(realtime_volume_ratio=0.3)  # Volume sụp (trigger 1)

        # First miss
        em.check_exits(pos, current_price=1.05, signal=signal, in_watchlist=False)
        assert em._watchlist_miss_count.get("VET/USDT", 0) == 1

        # Second miss — 2 triggers (watchlist + volume)
        result = em.check_exits(pos, current_price=1.05, signal=signal, in_watchlist=False)
        assert result.should_exit
        assert result.exit_type == "momentum_exit"
        assert "watchlist" in result.reason.lower() or "Rơi" in result.reason

    def test_watchlist_miss_resets_on_return(self, em):
        """Nếu coin quay lại watchlist, reset miss count."""
        pos = make_position(partial_tp_done=True)
        em.initialize_position("VET/USDT", 1.0)
        signal = make_signal()

        # Miss
        em.check_exits(pos, current_price=1.0, signal=signal, in_watchlist=False)
        assert em._watchlist_miss_count.get("VET/USDT", 0) == 1

        # Return to watchlist → reset
        em.check_exits(pos, current_price=1.0, signal=signal, in_watchlist=True)
        assert em._watchlist_miss_count.get("VET/USDT", 0) == 0

    def test_no_signal_no_momentum_exit(self, em):
        pos = make_position(partial_tp_done=True)
        em.initialize_position("VET/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.05, signal=None)
        assert result.exit_type != "momentum_exit"


# ─── Priority Order Tests ─────────────────────────────────────────────────────

class TestExitPriority:
    def test_hard_stop_beats_trailing(self, em):
        """Hard stop (priority 1) beats trailing SL (priority 2)."""
        pos = make_position(entry_price=1.0, hard_stop=0.92, trailing_sl=0.93,
                            partial_tp_done=True)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.91)
        assert result.exit_type == "hard_stop"

    def test_hard_stop_beats_partial_tp(self, em):
        """Hard stop beat tất cả kể cả partial TP."""
        pos = make_position(entry_price=1.0, hard_stop=0.92, trailing_sl=0.91,
                            partial_tp=0.85, partial_tp_done=False)  # TP below price
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.90)
        assert result.exit_type == "hard_stop"

    def test_trailing_beats_partial_tp(self, em):
        """Trailing SL (priority 2) beats partial TP (priority 3) khi giá drop."""
        pos = make_position(entry_price=1.0, hard_stop=0.70, trailing_sl=0.95,
                            partial_tp=1.15, partial_tp_done=False)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=0.94)  # Below trailing SL
        assert result.exit_type == "trailing_sl"

    def test_partial_tp_before_time_exit(self, em):
        """Partial TP trước time exit."""
        old_time = datetime.utcnow() - timedelta(days=Config.TIME_EXIT_DAYS + 1)
        pos = make_position(entry_price=1.0, hard_stop=0.80, trailing_sl=0.90,
                            partial_tp=1.15, partial_tp_done=False, entry_time=old_time)
        em.initialize_position("X/USDT", 1.0)
        result = em.check_exits(pos, current_price=1.20)  # Above TP
        assert result.exit_type == "partial_tp"


# ─── Cooldown & Re-entry Tests ★ ─────────────────────────────────────────────

class TestCooldownAndReentry:
    def test_cooldown_starts_after_exit(self, em):
        em.record_exit("VET/USDT", "trailing_sl")
        ok, reason = em.can_reenter("VET/USDT")
        assert not ok
        assert "Cooldown" in reason

    def test_cooldown_duration_correct(self, em):
        em.record_exit("VET/USDT", "hard_stop")
        record = em._cooldowns["VET/USDT"]
        cooldown_end = record.exit_time + timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS)
        remaining = (cooldown_end - datetime.utcnow()).total_seconds() / 3600
        assert abs(remaining - Config.RE_ENTRY_COOLDOWN_HOURS) < 0.1

    def test_can_reenter_after_cooldown(self, em):
        em.record_exit("VET/USDT", "time_exit")
        # Simulate cooldown expired
        em._cooldowns["VET/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        ok, reason = em.can_reenter("VET/USDT")
        assert ok

    def test_no_cooldown_first_time(self, em):
        ok, reason = em.can_reenter("NEWCOIN/USDT")
        assert ok

    def test_daily_limit_enforced(self, em):
        em.record_exit("LINK/USDT", "trailing_sl")
        # Simulate cooldown expired
        em._cooldowns["LINK/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        # Set daily count to max
        em._cooldowns["LINK/USDT"].reentry_count_today = Config.RE_ENTRY_MAX_PER_DAY
        em._cooldowns["LINK/USDT"].last_reentry_date = datetime.utcnow()
        ok, reason = em.can_reenter("LINK/USDT")
        assert not ok
        assert "re-entry" in reason.lower() or "ngày" in reason

    def test_reentry_decision_all_ok(self, em):
        em.record_exit("VET/USDT", "trailing_sl")
        em._cooldowns["VET/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        signal = make_signal(buy_score=65.0, suggested_strategy="breakout")
        decision = em.check_reentry("VET/USDT", signal, watchlist_score=60.0, in_watchlist=True)
        assert decision.can_reenter is True
        assert decision.suggested_strategy == "breakout"
        assert decision.confidence > 0

    def test_reentry_blocked_not_in_watchlist(self, em):
        em.record_exit("VET/USDT", "time_exit")
        em._cooldowns["VET/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        signal = make_signal(buy_score=70.0)
        decision = em.check_reentry("VET/USDT", signal, watchlist_score=55.0, in_watchlist=False)
        assert decision.can_reenter is False
        assert "watchlist" in decision.reason.lower()

    def test_reentry_blocked_low_score(self, em):
        em.record_exit("VET/USDT", "time_exit")
        em._cooldowns["VET/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        signal = make_signal(buy_score=70.0)
        decision = em.check_reentry("VET/USDT", signal, watchlist_score=30.0, in_watchlist=True)
        assert decision.can_reenter is False
        assert "score" in decision.reason.lower()

    def test_reentry_blocked_low_buy_score(self, em):
        em.record_exit("VET/USDT", "trailing_sl")
        em._cooldowns["VET/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        signal = make_signal(buy_score=35.0)  # Low buy score
        decision = em.check_reentry("VET/USDT", signal, watchlist_score=65.0, in_watchlist=True)
        assert decision.can_reenter is False

    def test_reentry_confidence_capped(self, em):
        em.record_exit("SOL/USDT", "partial_tp")
        em._cooldowns["SOL/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        signal = make_signal(buy_score=100.0)  # Max score
        decision = em.check_reentry("SOL/USDT", signal, watchlist_score=90.0, in_watchlist=True)
        if decision.can_reenter:
            assert decision.confidence <= 75  # Capped at 75% for re-entry

    def test_record_exit_clears_tracking(self, em):
        em._highest_prices["VET/USDT"] = 1.5
        em._partial_tp_done.add("VET/USDT")
        em._watchlist_miss_count["VET/USDT"] = 2
        em.record_exit("VET/USDT", "trailing_sl")
        assert "VET/USDT" not in em._highest_prices
        assert "VET/USDT" not in em._partial_tp_done
        assert "VET/USDT" not in em._watchlist_miss_count


# ─── Position Summary Tests ───────────────────────────────────────────────────

class TestPositionSummary:
    def test_summary_keys(self, em):
        pos = make_position(entry_price=1.0)
        em.initialize_position("VET/USDT", 1.0)
        summary = em.get_position_summary("VET/USDT", pos, current_price=1.05)
        for key in ["symbol", "entry_price", "current_price", "highest_price",
                    "pnl_pct", "pnl_usdt", "trailing_sl", "partial_tp", "hard_stop"]:
            assert key in summary, f"Missing key: {key}"

    def test_summary_pnl_correct(self, em):
        pos = make_position(entry_price=1.0, quantity=100.0)
        em.initialize_position("X/USDT", 1.0)
        summary = em.get_position_summary("X/USDT", pos, current_price=1.10)
        assert abs(summary["pnl_pct"] - 10.0) < 0.01
        assert abs(summary["pnl_usdt"] - 10.0) < 0.01

    def test_trailing_sl_distance(self, em):
        pos = make_position(entry_price=1.0)
        em.initialize_position("X/USDT", 1.0)
        summary = em.get_position_summary("X/USDT", pos, current_price=1.0)
        assert summary["trailing_sl_distance_pct"] > 0


# ─── Cooldown Status Tests ────────────────────────────────────────────────────

class TestCooldownStatus:
    def test_status_empty(self, em):
        status = em.get_cooldown_status()
        assert status == {}

    def test_status_with_cooldown(self, em):
        em.record_exit("VET/USDT", "hard_stop")
        status = em.get_cooldown_status()
        assert "VET/USDT" in status
        assert status["VET/USDT"]["in_cooldown"] is True
        assert status["VET/USDT"]["exit_reason"] == "hard_stop"
        assert "remaining_minutes" in status["VET/USDT"]

    def test_status_after_cooldown_expires(self, em):
        em.record_exit("SOL/USDT", "time_exit")
        em._cooldowns["SOL/USDT"].exit_time = (
            datetime.utcnow() - timedelta(hours=Config.RE_ENTRY_COOLDOWN_HOURS + 1)
        )
        status = em.get_cooldown_status()
        assert status["SOL/USDT"]["in_cooldown"] is False
        assert status["SOL/USDT"]["remaining_minutes"] == 0


# ─── ExitDecision dataclass tests ────────────────────────────────────────────

class TestExitDecision:
    def test_to_dict(self):
        d = ExitDecision(should_exit=True, sell_pct=1.0,
                         reason="test", urgency="urgent", exit_type="trailing_sl")
        result = d.to_dict()
        assert result["should_exit"] is True
        assert result["exit_type"] == "trailing_sl"
        assert result["sell_pct"] == 1.0

    def test_default_urgency(self):
        d = ExitDecision(should_exit=False, sell_pct=0.0, reason="hold")
        assert d.urgency == "normal"
        assert d.exit_type == ""


# ─── clear_symbol Test ────────────────────────────────────────────────────────

class TestClearSymbol:
    def test_clear_removes_all_tracking(self, em):
        em.initialize_position("VET/USDT", 1.0)
        em._partial_tp_done.add("VET/USDT")
        em._watchlist_miss_count["VET/USDT"] = 3
        em.record_exit("VET/USDT", "manual")

        em.clear_symbol("VET/USDT")
        assert "VET/USDT" not in em._cooldowns
        assert "VET/USDT" not in em._highest_prices
        assert "VET/USDT" not in em._partial_tp_done


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
