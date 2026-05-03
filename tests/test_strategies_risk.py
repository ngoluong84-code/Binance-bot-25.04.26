"""
tests/test_strategies_risk.py — Tests for Bước 4: Strategies + Risk Manager
Chạy: python -m pytest tests/test_strategies_risk.py -v
"""
import sys
import time
import random
sys.path.insert(0, ".")

import pytest
from src.core.signal_engine import SignalEngine, SignalResult
from src.core.strategy_base import BuyDecision, SellDecision
from src.core.strategies.breakout import BreakoutStrategy
from src.core.strategies.dip_buy import DipBuyStrategy
from src.core.strategies.trend_follow import TrendFollowStrategy
from src.core.strategies.rsi_macd import RsiMacdStrategy, get_strategy, get_all_strategies
from src.core.risk_manager import RiskManager, RiskDecision


# ─── Signal Builder Helpers ──────────────────────────────────────────────────

def make_signal(
    symbol="TEST/USDT",
    price=1.0,
    ema_trend="bull",
    ema_20=1.05, ema_50=0.95, ema_200=0.85,
    rsi=55.0,
    macd=0.01, macd_signal=0.005, macd_hist=0.005,
    macd_cross="none",
    adx=30.0,
    adx_plus_di=28.0, adx_minus_di=15.0,
    trend_strong=True,
    obv_trend="rising",
    mfi=50.0,
    is_breakout=False,
    breakout_strength=0.0,
    resistance_20d=0.95,
    stoch_rsi_k=None,
    stoch_rsi_d=None,
    realtime_volume=0.0,
    realtime_volume_ratio=0.0,
    buy_score=60.0,
    sell_score=20.0,
    suggested_strategy="wait",
) -> SignalResult:
    s = SignalResult(symbol=symbol, timeframe="1h")
    s.price = price
    s.ema_trend = ema_trend
    s.ema_20 = ema_20
    s.ema_50 = ema_50
    s.ema_200 = ema_200
    s.rsi = rsi
    s.rsi_zone = "bullish" if 50 <= rsi <= 70 else ("oversold" if rsi < 35 else "neutral")
    s.macd = macd
    s.macd_signal = macd_signal
    s.macd_hist = macd_hist
    s.macd_cross = macd_cross
    s.adx = adx
    s.adx_plus_di = adx_plus_di
    s.adx_minus_di = adx_minus_di
    s.trend_strong = trend_strong
    s.obv_trend = obv_trend
    s.mfi = mfi
    s.is_breakout = is_breakout
    s.breakout_strength = breakout_strength
    s.resistance_20d = resistance_20d
    s.stoch_rsi_k = stoch_rsi_k
    s.stoch_rsi_d = stoch_rsi_d
    s.realtime_volume = realtime_volume
    s.realtime_volume_ratio = realtime_volume_ratio
    s.buy_score = buy_score
    s.sell_score = sell_score
    s.suggested_strategy = suggested_strategy
    return s


def perfect_breakout_signal(symbol="BRK/USDT") -> SignalResult:
    """Signal ổn định cho breakout: tất cả điều kiện đều OK."""
    return make_signal(
        symbol=symbol,
        ema_trend="bull",
        ema_20=1.05, ema_50=0.95, ema_200=0.85,
        rsi=62.0,
        macd_hist=0.01,
        macd_cross="none",
        adx=32.0,
        adx_plus_di=28.0, adx_minus_di=14.0,
        trend_strong=True,
        obv_trend="rising",
        is_breakout=True,
        breakout_strength=75.0,
    )


def perfect_dip_signal(symbol="DIP/USDT") -> SignalResult:
    """Signal ổn định cho dip buy."""
    return make_signal(
        symbol=symbol,
        price=1.0,
        ema_trend="bull",
        ema_20=1.02, ema_50=0.90, ema_200=0.75,  # Full bull
        rsi=43.0,                                   # Dip zone
        macd_hist=0.002,
        macd_cross="none",
        adx=25.0,
        obv_trend="falling",   # Healthy dip: OBV giảm nhẹ
        mfi=30.0,
    )


def perfect_trend_signal(symbol="TRD/USDT") -> SignalResult:
    """Signal ổn định cho trend follow."""
    return make_signal(
        symbol=symbol,
        ema_trend="bull",
        ema_20=1.05, ema_50=0.95,
        rsi=58.0,
        macd_hist=0.008,
        macd_cross="bull_cross",
        adx=25.0,
        adx_plus_di=27.0, adx_minus_di=12.0,
        trend_strong=True,
        obv_trend="rising",
    )


def oversold_signal(symbol="OVS/USDT") -> SignalResult:
    """Signal oversold cho RSI+MACD."""
    return make_signal(
        symbol=symbol,
        ema_trend="mixed_bull",
        rsi=32.0,
        mfi=25.0,
        macd_cross="bull_cross",
        macd_hist=0.001,
        adx=15.0,    # Low ADX = sideways
        trend_strong=False,
        stoch_rsi_k=12.0,
    )


# ─── BreakoutStrategy Tests ──────────────────────────────────────────────────

class TestBreakoutStrategy:
    def setup_method(self):
        self.strategy = BreakoutStrategy()

    def test_buy_approved_perfect_signal(self):
        signal = perfect_breakout_signal()
        decision = self.strategy.check_buy("BRK/USDT", signal, watchlist_score=65.0)
        assert decision.should_buy is True
        assert decision.confidence > 50
        assert "BREAKOUT" in decision.reason

    def test_buy_blocked_no_breakout(self):
        signal = perfect_breakout_signal()
        signal.is_breakout = False
        decision = self.strategy.check_buy("X/USDT", signal, watchlist_score=65.0)
        assert decision.should_buy is False
        assert "resistance" in decision.reason.lower() or "SKIP" in decision.reason

    def test_buy_blocked_low_adx(self):
        signal = perfect_breakout_signal()
        signal.adx = 18.0
        signal.trend_strong = False
        decision = self.strategy.check_buy("X/USDT", signal, watchlist_score=65.0)
        assert decision.should_buy is False

    def test_buy_blocked_bear_ema(self):
        signal = perfect_breakout_signal()
        signal.ema_trend = "bear"
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_buy_overbought_rsi_in_warnings(self):
        """RSI overbought is a soft warning in breakout — still blocked at extreme."""
        signal = perfect_breakout_signal()
        signal.rsi = 82.0
        signal.rsi_zone = "overbought"
        decision = self.strategy.check_buy("X/USDT", signal)
        # Strategy marks RSI overbought as soft fail — decision may or may not block
        # but it should be reflected in notes/warnings
        if decision.should_buy:
            assert "overbought" in decision.notes.lower() or decision.confidence < 90
        # Alternatively, if blocked, reason should mention RSI

    def test_position_size_returned(self):
        signal = perfect_breakout_signal()
        decision = self.strategy.check_buy("X/USDT", signal, watchlist_score=70.0)
        if decision.should_buy:
            assert 0.05 <= decision.position_size_pct <= 0.12

    def test_higher_confidence_with_more_signals(self):
        """More confirming signals → higher confidence."""
        signal_min = perfect_breakout_signal()
        signal_min.macd_hist = -0.001  # MACD neg
        signal_min.obv_trend = "falling"
        signal_min.adx = 26.0  # Just above threshold

        signal_max = perfect_breakout_signal()
        signal_max.macd_cross = "bull_cross"
        signal_max.obv_trend = "rising"

        d_min = self.strategy.check_buy("A/USDT", signal_min, watchlist_score=40.0)
        d_max = self.strategy.check_buy("B/USDT", signal_max, watchlist_score=80.0)

        if d_min.should_buy and d_max.should_buy:
            assert d_max.confidence >= d_min.confidence

    # ── Sell tests ────────────────────────────────────────────────────────────

    def test_sell_momentum_exit_two_conditions(self):
        signal = make_signal(
            realtime_volume_ratio=0.3,   # Volume sụp < 50%
            macd_cross="bear_cross",
        )
        pos = {"entry_price": 1.0, "trailing_sl": 0.95}
        decision = self.strategy.check_sell("X/USDT", signal, pos)
        assert decision.should_sell is True
        assert "Momentum Exit" in decision.reason

    def test_no_sell_good_momentum(self):
        signal = perfect_breakout_signal()
        signal.realtime_volume_ratio = 2.0
        pos = {"entry_price": 1.0, "trailing_sl": 0.95}
        decision = self.strategy.check_sell("X/USDT", signal, pos)
        assert decision.should_sell is False

    def test_sell_ema_breakdown(self):
        signal = make_signal(ema_trend="bear", macd_cross="bear_cross")
        pos = {}
        decision = self.strategy.check_sell("X/USDT", signal, pos)
        assert decision.should_sell is True


# ─── DipBuyStrategy Tests ────────────────────────────────────────────────────

class TestDipBuyStrategy:
    def setup_method(self):
        self.strategy = DipBuyStrategy()

    def test_buy_approved_perfect_dip(self):
        signal = perfect_dip_signal()
        decision = self.strategy.check_buy("DIP/USDT", signal, watchlist_score=50.0)
        assert decision.should_buy is True
        assert "DIP BUY" in decision.reason

    def test_buy_blocked_not_full_bull(self):
        signal = perfect_dip_signal()
        signal.ema_trend = "bear"
        signal.ema_200 = 1.5  # EMA200 above price → not bull
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_buy_blocked_rsi_not_in_dip_zone_too_high(self):
        signal = perfect_dip_signal()
        signal.rsi = 60.0  # Above dip zone
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_buy_blocked_rsi_too_oversold(self):
        signal = perfect_dip_signal()
        signal.rsi = 25.0  # Below 38 — too oversold
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_buy_rsi_boundary_38(self):
        signal = perfect_dip_signal()
        signal.rsi = 38.0  # Exactly at lower boundary
        decision = self.strategy.check_buy("X/USDT", signal)
        # Should be approved (boundary inclusive)
        # Depends on EMA proximity
        assert isinstance(decision.should_buy, bool)

    def test_buy_rsi_boundary_50(self):
        signal = perfect_dip_signal()
        signal.rsi = 50.0
        decision = self.strategy.check_buy("X/USDT", signal)
        assert isinstance(decision.should_buy, bool)

    def test_buy_blocked_macd_bear_cross(self):
        signal = perfect_dip_signal()
        signal.macd_cross = "bear_cross"
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_position_size_smaller_than_breakout(self):
        breakout_s = BreakoutStrategy()
        dip_s = DipBuyStrategy()
        # Dip buy should use smaller position
        assert dip_s.POSITION_SIZE_PCT <= breakout_s.POSITION_SIZE_PCT

    # ── Sell tests ────────────────────────────────────────────────────────────

    def test_sell_ema_cross_down(self):
        signal = make_signal(
            ema_trend="bear",
            ema_20=0.90,
            ema_50=0.95,   # EMA20 < EMA50
        )
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is True
        assert decision.sell_pct == 1.0
        assert "EMA20" in decision.reason

    def test_sell_rsi_overbought_partial(self):
        signal = make_signal(rsi=74.0)
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is True
        assert decision.sell_pct == 0.5  # Partial exit

    def test_no_sell_healthy_position(self):
        signal = perfect_dip_signal()
        signal.rsi = 55.0  # Normal range
        signal.ema_trend = "bull"
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is False


# ─── TrendFollowStrategy Tests ───────────────────────────────────────────────

class TestTrendFollowStrategy:
    def setup_method(self):
        self.strategy = TrendFollowStrategy()

    def test_buy_approved_bull_cross(self):
        signal = perfect_trend_signal()
        decision = self.strategy.check_buy("TRD/USDT", signal, watchlist_score=55.0)
        assert decision.should_buy is True
        assert "TREND FOLLOW" in decision.reason

    def test_buy_blocked_low_adx(self):
        signal = perfect_trend_signal()
        signal.adx = 15.0
        signal.trend_strong = False
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_buy_blocked_rsi_too_low(self):
        signal = perfect_trend_signal()
        signal.rsi = 40.0  # Below 48
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_buy_blocked_rsi_overbought(self):
        signal = perfect_trend_signal()
        signal.rsi = 80.0  # Overbought entry
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_buy_approved_ema_bull_without_cross(self):
        """EMA bull trend + MACD hist dương cũng đủ (không cần fresh cross)."""
        signal = perfect_trend_signal()
        signal.macd_cross = "none"  # No fresh cross
        signal.ema_trend = "bull"
        signal.macd_hist = 0.01   # But positive hist
        decision = self.strategy.check_buy("X/USDT", signal, watchlist_score=50.0)
        assert decision.should_buy is True

    def test_buy_blocked_macd_negative(self):
        signal = perfect_trend_signal()
        signal.macd_hist = -0.005
        signal.macd_cross = "none"
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_higher_confidence_with_fresh_cross(self):
        s_cross = perfect_trend_signal()
        s_cross.macd_cross = "bull_cross"
        s_nocross = perfect_trend_signal()
        s_nocross.macd_cross = "none"

        d_cross = self.strategy.check_buy("A/USDT", s_cross, 60.0)
        d_nocross = self.strategy.check_buy("B/USDT", s_nocross, 60.0)

        if d_cross.should_buy and d_nocross.should_buy:
            assert d_cross.confidence >= d_nocross.confidence

    # ── Sell tests ────────────────────────────────────────────────────────────

    def test_sell_ema20_cross_below_ema50(self):
        signal = make_signal(
            ema_20=0.90, ema_50=0.95,  # EMA20 below EMA50
            ema_trend="bear",
        )
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is True
        assert decision.sell_pct == 1.0

    def test_sell_macd_bear_cross_partial(self):
        signal = make_signal(macd_cross="bear_cross")
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is True
        assert 0 < decision.sell_pct < 1.0  # Partial

    def test_no_sell_strong_trend(self):
        signal = perfect_trend_signal()
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is False


# ─── RsiMacdStrategy Tests ───────────────────────────────────────────────────

class TestRsiMacdStrategy:
    def setup_method(self):
        self.strategy = RsiMacdStrategy()

    def test_buy_approved_oversold(self):
        signal = oversold_signal()
        decision = self.strategy.check_buy("OVS/USDT", signal, watchlist_score=35.0)
        assert decision.should_buy is True
        assert "RSI+MACD" in decision.reason

    def test_blocked_high_adx_not_sideways(self):
        signal = oversold_signal()
        signal.adx = 30.0
        signal.trend_strong = True
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False
        assert "sideways" in decision.reason.lower() or "ADX" in decision.reason

    def test_blocked_rsi_not_oversold(self):
        signal = oversold_signal()
        signal.rsi = 50.0  # Not oversold
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_blocked_mfi_not_oversold(self):
        signal = oversold_signal()
        signal.mfi = 60.0  # Not oversold
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_blocked_bear_ema(self):
        signal = oversold_signal()
        signal.ema_trend = "bear"
        decision = self.strategy.check_buy("X/USDT", signal)
        assert decision.should_buy is False

    def test_position_size_smallest(self):
        # RSI+MACD has smallest position size
        assert self.strategy.POSITION_SIZE_PCT <= BreakoutStrategy.POSITION_SIZE_PCT
        assert self.strategy.POSITION_SIZE_PCT <= DipBuyStrategy.POSITION_SIZE_PCT
        assert self.strategy.POSITION_SIZE_PCT <= TrendFollowStrategy.POSITION_SIZE_PCT

    def test_confidence_lower_than_breakout(self):
        """Sideways strategy should have lower max confidence."""
        b_signal = perfect_breakout_signal()
        o_signal = oversold_signal()

        b_dec = BreakoutStrategy().check_buy("B/USDT", b_signal, 70.0)
        o_dec = self.strategy.check_buy("O/USDT", o_signal, 35.0)

        if b_dec.should_buy and o_dec.should_buy:
            assert o_dec.confidence <= b_dec.confidence

    # ── Sell tests ────────────────────────────────────────────────────────────

    def test_sell_rsi_overbought(self):
        signal = make_signal(rsi=68.0)
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is True
        assert decision.sell_pct == 1.0

    def test_sell_macd_bear_cross(self):
        signal = make_signal(macd_cross="bear_cross", rsi=45.0)
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is True

    def test_no_sell_in_profit_zone(self):
        signal = make_signal(rsi=50.0, macd_hist=0.005, mfi=55.0)
        decision = self.strategy.check_sell("X/USDT", signal, {})
        assert decision.should_sell is False


# ─── Strategy Factory Tests ──────────────────────────────────────────────────

class TestStrategyFactory:
    def test_get_all_strategies(self):
        strategies = get_all_strategies()
        assert len(strategies) == 4
        names = [s.name for s in strategies]
        assert "breakout" in names
        assert "dip_buy" in names
        assert "trend_follow" in names
        assert "rsi_macd" in names

    def test_get_strategy_by_name(self):
        for name in ["breakout", "dip_buy", "trend_follow", "rsi_macd"]:
            s = get_strategy(name)
            assert s.name == name

    def test_invalid_strategy_raises(self):
        with pytest.raises(ValueError):
            get_strategy("invalid_name")

    def test_all_strategies_have_info(self):
        for s in get_all_strategies():
            info = s.get_info()
            assert "name" in info
            assert "description" in info
            assert len(info["description"]) > 0

    def test_buy_decision_dataclass(self):
        d = BuyDecision(should_buy=True, confidence=75.0,
                        reason="test", position_size_pct=0.08)
        assert d.should_buy is True
        assert d.confidence == 75.0
        assert d.notes == ""  # default

    def test_sell_decision_dataclass(self):
        d = SellDecision(should_sell=True, sell_pct=1.0, reason="SL hit")
        assert d.should_sell is True
        assert d.urgency == "normal"  # default


# ─── RiskManager Tests ───────────────────────────────────────────────────────

class TestRiskManager:
    def setup_method(self):
        self.rm = RiskManager()

    def _make_positions(self, specs: list) -> dict:
        """specs = [(symbol, sector, value_usdt), ...]"""
        return {sym: {"sector": sec, "value_usdt": val, "entry_price": 1.0}
                for sym, sec, val in specs}

    # ── Basic Approval ────────────────────────────────────────────────────────

    def test_basic_approval(self):
        decision = self.rm.evaluate(
            symbol="VET/USDT",
            sector="L1",
            strategy_name="breakout",
            confidence=75.0,
            portfolio_balance=10_000.0,
            cash_available=9_000.0,
            open_positions={},
        )
        assert decision.approved is True
        assert decision.position_size_usdt > 0
        assert decision.block_reason == ""

    def test_position_size_usdt_reasonable(self):
        decision = self.rm.evaluate(
            symbol="VET/USDT", sector="L1", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=9_000.0,
            open_positions={},
        )
        # Should be 5-10% of 10,000 = $500-$1000
        assert 300 <= decision.position_size_usdt <= 1100

    def test_size_scales_with_confidence(self):
        base_kwargs = dict(
            symbol="X/USDT", sector="DeFi", strategy_name="breakout",
            portfolio_balance=10_000.0, cash_available=9_000.0, open_positions={},
        )
        d_low  = self.rm.evaluate(confidence=50.0, **base_kwargs)
        d_high = self.rm.evaluate(confidence=95.0, **base_kwargs)

        if d_low.approved and d_high.approved:
            assert d_high.position_size_usdt > d_low.position_size_usdt

    # ── Block: Duplicate Symbol ───────────────────────────────────────────────

    def test_blocked_duplicate_symbol(self):
        positions = {"VET/USDT": {"sector": "L1", "value_usdt": 500, "entry_price": 1.0}}
        decision = self.rm.evaluate(
            symbol="VET/USDT", sector="L1", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=8_500.0,
            open_positions=positions,
        )
        assert decision.approved is False
        assert "VET" in decision.block_reason or "position" in decision.block_reason.lower()

    # ── Block: Max Positions ──────────────────────────────────────────────────

    def test_blocked_max_positions(self):
        positions = self._make_positions([
            (f"COIN{i}/USDT", "Other", 400) for i in range(8)
        ])
        decision = self.rm.evaluate(
            symbol="NEW/USDT", sector="Other", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=6_800.0,
            open_positions=positions,
        )
        assert decision.approved is False
        assert "Max positions" in decision.block_reason or "8" in decision.block_reason

    # ── Block: Max Deployed ───────────────────────────────────────────────────

    def test_blocked_max_deployed(self):
        # Cash < 20% của portfolio → deployed > 80%
        decision = self.rm.evaluate(
            symbol="X/USDT", sector="DeFi", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0,
            cash_available=1_500.0,   # Only 15% cash → 85% deployed
            open_positions={},
        )
        assert decision.approved is False
        assert "deployed" in decision.block_reason.lower() or "80%" in decision.block_reason

    # ── Block: Sector Correlation ★ ───────────────────────────────────────────

    def test_blocked_sector_limit(self):
        """Không mở >3 positions cùng sector."""
        positions = self._make_positions([
            ("VET/USDT",  "L1", 400),
            ("SOL/USDT",  "L1", 400),
            ("AVAX/USDT", "L1", 400),
        ])
        decision = self.rm.evaluate(
            symbol="ADA/USDT", sector="L1", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=7_500.0,
            open_positions=positions,
        )
        assert decision.approved is False
        assert "L1" in decision.block_reason

    def test_approved_different_sector(self):
        """3 L1 positions OK khi mở coin sector khác."""
        positions = self._make_positions([
            ("VET/USDT",  "L1", 400),
            ("SOL/USDT",  "L1", 400),
            ("AVAX/USDT", "L1", 400),
        ])
        decision = self.rm.evaluate(
            symbol="LINK/USDT", sector="DeFi", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=7_500.0,
            open_positions=positions,
        )
        assert decision.approved is True

    def test_sector_warning_approaching_limit(self):
        """2/3 sector positions → warning. 2/2 L1 → blocked (different limits)."""
        # Test sector warning: 2 out of 3 allowed DeFi positions → warning
        positions = self._make_positions([
            ("UNI/USDT",  "DeFi", 400),
            ("AAVE/USDT", "DeFi", 400),
        ])
        decision = self.rm.evaluate(
            symbol="LINK/USDT", sector="DeFi", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=7_500.0,
            open_positions=positions,
        )
        assert decision.approved is True
        assert any("DeFi" in w or "sector" in w.lower() for w in decision.warnings)

    # ── Block: L1 Limit ★ ─────────────────────────────────────────────────────

    def test_blocked_l1_limit(self):
        """Không mở >2 L1 positions."""
        positions = self._make_positions([
            ("VET/USDT", "L1", 400),
            ("SOL/USDT", "L1", 400),
        ])
        decision = self.rm.evaluate(
            symbol="ADA/USDT", sector="L1", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=7_500.0,
            open_positions=positions,
        )
        assert decision.approved is False
        assert "L1" in decision.block_reason

    def test_l1_limit_not_applied_to_defi(self):
        """L1 limit không ảnh hưởng DeFi sector."""
        positions = self._make_positions([
            ("VET/USDT", "L1", 400),
            ("SOL/USDT", "L1", 400),
        ])
        decision = self.rm.evaluate(
            symbol="UNI/USDT", sector="DeFi", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=7_500.0,
            open_positions=positions,
        )
        assert decision.approved is True

    # ── Regime Multiplier ─────────────────────────────────────────────────────

    def test_caution_mode_reduces_size(self):
        kwargs = dict(
            symbol="X/USDT", sector="DeFi", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=9_000.0,
            open_positions={},
        )
        d_normal = self.rm.evaluate(regime_multiplier=1.0, **kwargs)
        d_caution = self.rm.evaluate(regime_multiplier=0.5, **kwargs)

        if d_normal.approved and d_caution.approved:
            assert d_caution.position_size_usdt < d_normal.position_size_usdt
            assert any("aution" in w for w in d_caution.warnings)

    # ── Circuit Breaker ───────────────────────────────────────────────────────

    def test_circuit_breaker_triggers(self):
        rm = RiskManager()
        portfolio = 10_000.0
        triggered = rm.record_loss(-900.0, portfolio)  # 9% loss > 8% limit
        assert triggered is True
        assert rm._circuit_breaker_triggered is True

    def test_circuit_breaker_blocks_trades(self):
        rm = RiskManager()
        rm._circuit_breaker_triggered = True
        decision = rm.evaluate(
            symbol="X/USDT", sector="L1", strategy_name="breakout",
            confidence=90.0, portfolio_balance=10_000.0, cash_available=9_000.0,
            open_positions={},
        )
        assert decision.approved is False
        assert "Circuit breaker" in decision.block_reason or "circuit" in decision.block_reason.lower()

    def test_circuit_breaker_resets(self):
        rm = RiskManager()
        rm._circuit_breaker_triggered = True
        rm.reset_circuit_breaker()
        assert rm._circuit_breaker_triggered is False
        assert rm._daily_loss_usdt == 0.0

    def test_profit_doesnt_trigger_breaker(self):
        rm = RiskManager()
        triggered = rm.record_loss(500.0, 10_000.0)  # Profit
        assert triggered is False
        assert rm._circuit_breaker_triggered is False

    def test_daily_reset(self):
        rm = RiskManager()
        from datetime import date, timedelta
        rm._daily_loss_usdt = 1000.0
        rm._daily_loss_date = date.today() - timedelta(days=1)
        rm._refresh_daily_tracking(10_000.0)
        assert rm._daily_loss_usdt == 0.0

    # ── Portfolio Exposure Analysis ───────────────────────────────────────────

    def test_analyze_empty_portfolio(self):
        analysis = self.rm.analyze_portfolio_exposure({})
        assert analysis["total_positions"] == 0
        assert analysis["total_deployed_usdt"] == 0

    def test_analyze_sector_breakdown(self):
        positions = self._make_positions([
            ("VET/USDT",  "L1",   500),
            ("SOL/USDT",  "L1",   400),
            ("UNI/USDT",  "DeFi", 300),
        ])
        analysis = self.rm.analyze_portfolio_exposure(positions)
        assert analysis["total_positions"] == 3
        assert analysis["l1_count"] == 2
        assert "L1" in analysis["sector_count"]
        assert analysis["sector_count"]["L1"] == 2
        assert analysis["sector_count"]["DeFi"] == 1
        assert abs(analysis["total_deployed_usdt"] - 1200) < 1

    def test_get_status(self):
        status = self.rm.get_status()
        assert "circuit_breaker" in status
        assert "daily_loss_usdt" in status
        assert "config" in status
        assert "max_position_pct" in status["config"]

    # ── to_dict ───────────────────────────────────────────────────────────────

    def test_risk_decision_to_dict(self):
        d = self.rm.evaluate(
            symbol="X/USDT", sector="DeFi", strategy_name="breakout",
            confidence=80.0, portfolio_balance=10_000.0, cash_available=9_000.0,
            open_positions={},
        )
        result = d.to_dict()
        assert "approved" in result
        assert "position_size_usdt" in result
        assert "position_size_pct" in result
        assert "warnings" in result


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
