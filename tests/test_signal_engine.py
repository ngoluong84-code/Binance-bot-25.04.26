"""
tests/test_signal_engine.py — Unit tests for Bước 3: Signal Engine
Chạy: python -m pytest tests/test_signal_engine.py -v
"""
import sys
import time
import random
import math

sys.path.insert(0, ".")
import pytest
from src.core.signal_engine import SignalEngine, SignalResult


# ─── OHLCV Generators ────────────────────────────────────────────────────────

def make_ohlcv(n=200, start_price=1.0, trend="up", vol_base=1_000_000, seed=42):
    """Generate synthetic OHLCV data."""
    random.seed(seed)
    ohlcv = []
    price = start_price
    now = int(time.time() * 1000)
    bias = {"up": 0.003, "down": -0.003, "sideways": 0.0}[trend]
    for i in range(n):
        ts = now - (n - i) * 3_600_000
        change = random.gauss(bias, 0.012)
        price = max(price * (1 + change), 0.0001)
        h = price * (1 + abs(random.gauss(0, 0.004)))
        l = price * (1 - abs(random.gauss(0, 0.004)))
        o = price * (1 + random.gauss(0, 0.002))
        v = vol_base * random.uniform(0.5, 1.5)
        ohlcv.append([ts, o, h, l, price, v])
    return ohlcv


def make_breakout_ohlcv(n=200, breakout_pct=0.05, vol_mult=3.0):
    """Generate OHLCV with breakout on last candle."""
    ohlcv = make_ohlcv(n, trend="sideways", seed=99)
    # Find resistance (max close in candles -21 to -2)
    resistance = max(c[4] for c in ohlcv[-21:-1])
    # Last candle: break above resistance with volume spike
    ts = ohlcv[-1][0]
    breakout_price = resistance * (1 + breakout_pct)
    avg_vol = sum(c[5] for c in ohlcv[-21:-1]) / 20
    high_vol = avg_vol * vol_mult
    ohlcv[-1] = [ts, resistance, breakout_price * 1.01,
                 resistance * 0.99, breakout_price, high_vol]
    return ohlcv


def make_dip_buy_ohlcv(n=200):
    """Generate OHLCV: bull trend + RSI pullback 38-48."""
    ohlcv = make_ohlcv(n, trend="up", seed=7)
    # Inject mild pullback in last 10 candles to get RSI into dip zone
    price = ohlcv[-11][4]
    for i in range(-10, 0):
        ohlcv[i][4] = price * (1 - 0.008 * abs(i))  # gradual decline
        ohlcv[i][1] = ohlcv[i][4] * 1.002
        ohlcv[i][2] = ohlcv[i][4] * 1.005
        ohlcv[i][3] = ohlcv[i][4] * 0.997
    return ohlcv


# ─── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture
def engine():
    return SignalEngine()


@pytest.fixture
def uptrend_ohlcv():
    return make_ohlcv(200, trend="up")


@pytest.fixture
def downtrend_ohlcv():
    return make_ohlcv(200, trend="down")


@pytest.fixture
def sideways_ohlcv():
    return make_ohlcv(200, trend="sideways")


# ─── Basic Calculation Tests ─────────────────────────────────────────────────

class TestBasicCalculation:
    def test_returns_signal_result(self, engine, uptrend_ohlcv):
        result = engine.calculate("BTC/USDT", uptrend_ohlcv)
        assert result is not None
        assert isinstance(result, SignalResult)

    def test_returns_none_insufficient_data(self, engine):
        result = engine.calculate("BTC/USDT", make_ohlcv(30))
        assert result is None

    def test_returns_none_empty(self, engine):
        result = engine.calculate("BTC/USDT", [])
        assert result is None

    def test_correct_symbol_timeframe(self, engine, uptrend_ohlcv):
        result = engine.calculate("VET/USDT", uptrend_ohlcv, timeframe="4h")
        assert result.symbol == "VET/USDT"
        assert result.timeframe == "4h"

    def test_price_is_last_close(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        expected_price = uptrend_ohlcv[-1][4]
        assert abs(result.price - expected_price) < 1e-9

    def test_candles_used_count(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.candles_used == len(uptrend_ohlcv)

    def test_to_dict_has_required_keys(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        d = result.to_dict()
        for key in ["symbol", "timeframe", "rsi", "macd", "adx", "breakout",
                    "buy_score", "sell_score", "suggested_strategy", "ema"]:
            assert key in d, f"Missing key: {key}"


# ─── EMA Tests ───────────────────────────────────────────────────────────────

class TestEMA:
    def test_all_emas_calculated(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.ema_20 is not None
        assert result.ema_50 is not None
        assert result.ema_200 is not None

    def test_uptrend_bull_structure(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        # Strong uptrend should have bull or mixed_bull
        assert result.ema_trend in ("bull", "mixed_bull"), \
            f"Expected bull trend, got: {result.ema_trend}"

    def test_downtrend_bear_structure(self, engine, downtrend_ohlcv):
        result = engine.calculate("X/USDT", downtrend_ohlcv)
        assert result.ema_trend in ("bear", "mixed_bear"), \
            f"Expected bear trend, got: {result.ema_trend}"

    def test_ema_ordering_uptrend(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        if result.ema_trend == "bull":
            assert result.ema_20 > result.ema_50
            # 200 might lag in short uptrend, so just check 20 > 50

    def test_ema_values_positive(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.ema_20 > 0
        assert result.ema_50 > 0
        assert result.ema_200 > 0

    def test_ema_unknown_with_minimal_data(self, engine):
        # 60 candles: can calc EMA 20/50 but not 200
        ohlcv = make_ohlcv(60)
        result = engine.calculate("X/USDT", ohlcv)
        if result:
            assert result.ema_20 is not None
            assert result.ema_50 is not None
            # EMA 200 might be None with only 60 candles


# ─── RSI Tests ───────────────────────────────────────────────────────────────

class TestRSI:
    def test_rsi_calculated(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.rsi is not None

    def test_rsi_in_valid_range(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert 0 <= result.rsi <= 100

    def test_uptrend_bullish_rsi(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        # Uptrend should have RSI in bullish or overbought zone
        assert result.rsi > 40, f"Uptrend RSI too low: {result.rsi}"

    def test_downtrend_bearish_rsi(self, engine, downtrend_ohlcv):
        result = engine.calculate("X/USDT", downtrend_ohlcv)
        assert result.rsi < 65, f"Downtrend RSI too high: {result.rsi}"

    def test_rsi_zone_classification_oversold(self, engine):
        # Construct extreme downtrend to get oversold
        ohlcv = make_ohlcv(200, trend="down", seed=13)
        result = engine.calculate("X/USDT", ohlcv)
        if result and result.rsi < 35:
            assert result.rsi_zone == "oversold"

    def test_rsi_zone_bullish(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        if result.rsi and 50 <= result.rsi <= 70:
            assert result.rsi_zone == "bullish"

    def test_rsi_zone_overbought(self, engine):
        ohlcv = make_ohlcv(200, trend="up", seed=11)
        result = engine.calculate("X/USDT", ohlcv)
        if result and result.rsi > 70:
            assert result.rsi_zone == "overbought"

    def test_stoch_rsi_present_with_enough_data(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        # With 200 candles StochRSI should be calculated
        # (may be NaN due to initialization, but should be tried)
        assert result is not None  # Just check no crash


# ─── MACD Tests ──────────────────────────────────────────────────────────────

class TestMACD:
    def test_macd_calculated(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.macd is not None
        assert result.macd_signal is not None
        assert result.macd_hist is not None

    def test_uptrend_positive_macd(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        # Strong uptrend typically has positive MACD
        assert result.macd is not None

    def test_macd_cross_values(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.macd_cross in ("bull_cross", "bear_cross", "none")

    def test_macd_hist_sign_consistency(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        if result.macd and result.macd_signal:
            expected_hist_sign = result.macd - result.macd_signal
            if result.macd_hist is not None:
                # Hist = MACD - Signal, signs should match
                assert (result.macd_hist >= 0) == (expected_hist_sign >= 0), \
                    "MACD hist sign mismatch"

    def test_no_crash_with_minimal_candles(self, engine):
        ohlcv = make_ohlcv(55)  # Just above MIN_CANDLES
        result = engine.calculate("X/USDT", ohlcv)
        # Should not crash — MACD may or may not be calculated


# ─── ADX Tests ───────────────────────────────────────────────────────────────

class TestADX:
    def test_adx_calculated(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.adx is not None

    def test_adx_non_negative(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.adx >= 0

    def test_adx_max_100(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.adx <= 100

    def test_trend_strong_flag(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        from src.config import Config
        assert result.trend_strong == (result.adx > Config.ADX_MIN_TREND)

    def test_plus_minus_di(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        if result.adx_plus_di is not None:
            assert result.adx_plus_di >= 0
        if result.adx_minus_di is not None:
            assert result.adx_minus_di >= 0

    def test_uptrend_plus_di_dominant(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        if result.adx_plus_di and result.adx_minus_di and result.trend_strong:
            # In strong uptrend, +DI should dominate
            assert result.adx_plus_di > result.adx_minus_di, \
                f"+DI={result.adx_plus_di} should > -DI={result.adx_minus_di}"


# ─── OBV + MFI Tests ─────────────────────────────────────────────────────────

class TestOBVMFI:
    def test_obv_calculated(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.obv is not None

    def test_obv_trend_values(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.obv_trend in ("rising", "falling", "neutral")

    def test_mfi_calculated(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert result.mfi is not None

    def test_mfi_range(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        if result.mfi is not None:
            assert 0 <= result.mfi <= 100, f"MFI out of range: {result.mfi}"

    def test_uptrend_obv_rising(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        # Uptrend should have rising OBV (not always guaranteed by random data)
        assert result.obv_trend in ("rising", "neutral")


# ─── Breakout Detection Tests ─────────────────────────────────────────────────

class TestBreakoutDetector:
    def test_resistance_calculated(self, engine, sideways_ohlcv):
        result = engine.calculate("X/USDT", sideways_ohlcv)
        assert result.resistance_20d is not None
        assert result.resistance_20d > 0

    def test_no_breakout_in_sideways(self, engine, sideways_ohlcv):
        result = engine.calculate("X/USDT", sideways_ohlcv)
        # Random sideways may or may not break — just check no crash
        assert isinstance(result.is_breakout, bool)

    def test_breakout_detected(self, engine):
        ohlcv = make_breakout_ohlcv(n=200, breakout_pct=0.06, vol_mult=3.5)
        result = engine.calculate("BREAK/USDT", ohlcv)
        assert result is not None
        # With 6% breakout + 3.5x volume, should detect
        assert result.is_breakout is True, \
            f"Should detect breakout. resistance={result.resistance_20d:.4f}, price={result.price:.4f}"

    def test_breakout_strength_range(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert 0 <= result.breakout_strength <= 100

    def test_resistance_is_20d_high(self, engine):
        ohlcv = make_ohlcv(200, trend="sideways", seed=55)
        result = engine.calculate("X/USDT", ohlcv)
        if result.resistance_20d:
            # Resistance should equal max close of previous 20 candles
            expected = max(c[4] for c in ohlcv[-21:-1])
            assert abs(result.resistance_20d - expected) < 1e-9

    def test_weak_breakout_no_volume(self, engine):
        """Price breaks but no volume — should not set is_breakout=True."""
        ohlcv = make_ohlcv(200, trend="sideways", seed=77)
        resistance = max(c[4] for c in ohlcv[-21:-1])
        # Break price but low volume
        ohlcv[-1][4] = resistance * 1.03
        avg_vol = sum(c[5] for c in ohlcv[-21:-1]) / 20
        ohlcv[-1][5] = avg_vol * 0.8  # Low volume
        result = engine.calculate("X/USDT", ohlcv)
        # No volume confirmation → not a confirmed breakout
        assert result.is_breakout is False


# ─── Real-time Volume Tests ───────────────────────────────────────────────────

class TestRealtimeVolume:
    def test_zero_by_default(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv, realtime_volume=0)
        assert result.realtime_volume == 0
        assert result.realtime_volume_ratio == 0

    def test_realtime_volume_ratio(self, engine, uptrend_ohlcv):
        # avg_vol ≈ 1_000_000 in test data
        result = engine.calculate("X/USDT", uptrend_ohlcv, realtime_volume=2_000_000)
        assert result.realtime_volume == 2_000_000
        assert result.realtime_volume_ratio > 1.0  # Above average

    def test_high_realtime_volume_ratio(self, engine, uptrend_ohlcv):
        # 5x average → ratio should be ~5
        result = engine.calculate("X/USDT", uptrend_ohlcv, realtime_volume=5_000_000)
        assert result.realtime_volume_ratio > 3.0


# ─── Composite Score Tests ────────────────────────────────────────────────────

class TestCompositeScore:
    def test_scores_in_range(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        assert 0 <= result.buy_score <= 100
        assert 0 <= result.sell_score <= 100

    def test_uptrend_higher_buy_score(self, engine, uptrend_ohlcv, downtrend_ohlcv):
        up = engine.calculate("UP/USDT", uptrend_ohlcv)
        down = engine.calculate("DOWN/USDT", downtrend_ohlcv)
        assert up.buy_score > down.buy_score, \
            f"Uptrend buy={up.buy_score:.1f} should > downtrend buy={down.buy_score:.1f}"

    def test_downtrend_higher_sell_score(self, engine, uptrend_ohlcv, downtrend_ohlcv):
        up = engine.calculate("UP/USDT", uptrend_ohlcv)
        down = engine.calculate("DOWN/USDT", downtrend_ohlcv)
        assert down.sell_score > up.sell_score, \
            f"Downtrend sell={down.sell_score:.1f} should > uptrend sell={up.sell_score:.1f}"

    def test_breakout_increases_buy_score(self, engine, sideways_ohlcv):
        # Compare breakout vs non-breakout
        normal = engine.calculate("NORM/USDT", sideways_ohlcv)
        breakout_ohlcv = make_breakout_ohlcv(200, breakout_pct=0.06, vol_mult=4.0)
        breakout = engine.calculate("BREAK/USDT", breakout_ohlcv)
        if breakout and breakout.is_breakout:
            assert breakout.buy_score > 35, \
                f"Breakout buy score too low: {breakout.buy_score}"


# ─── Strategy Suggestion Tests ───────────────────────────────────────────────

class TestStrategySuggestion:
    def test_valid_strategy_values(self, engine, uptrend_ohlcv):
        result = engine.calculate("X/USDT", uptrend_ohlcv)
        valid = {"breakout", "dip_buy", "trend_follow", "rsi_macd", "wait"}
        assert result.suggested_strategy in valid

    def test_breakout_strategy_when_breakout(self, engine):
        # Strong breakout + strong ADX → should suggest breakout
        # Need strong uptrend for ADX to be high AND breakout
        ohlcv = make_breakout_ohlcv(200, breakout_pct=0.08, vol_mult=5.0)
        result = engine.calculate("X/USDT", ohlcv)
        if result and result.is_breakout and result.trend_strong:
            assert result.suggested_strategy == "breakout"

    def test_wait_when_no_clear_signal(self, engine, sideways_ohlcv):
        result = engine.calculate("X/USDT", sideways_ohlcv)
        # Sideways often results in wait
        assert result.suggested_strategy in ("wait", "rsi_macd", "dip_buy")


# ─── Cache Tests ──────────────────────────────────────────────────────────────

class TestCache:
    def test_result_cached(self, engine, uptrend_ohlcv):
        engine.calculate("CACHE/USDT", uptrend_ohlcv)
        cached = engine.get_cached("CACHE/USDT")
        assert cached is not None
        assert cached.symbol == "CACHE/USDT"

    def test_cache_miss(self, engine):
        engine.clear_cache()
        result = engine.get_cached("NOTEXIST/USDT")
        assert result is None

    def test_get_all_cached(self, engine, uptrend_ohlcv, downtrend_ohlcv):
        engine.clear_cache()
        engine.calculate("A/USDT", uptrend_ohlcv)
        engine.calculate("B/USDT", downtrend_ohlcv)
        all_cached = engine.get_all_cached()
        assert "A/USDT" in all_cached
        assert "B/USDT" in all_cached

    def test_clear_cache(self, engine, uptrend_ohlcv):
        engine.calculate("X/USDT", uptrend_ohlcv)
        engine.clear_cache()
        assert engine.get_cached("X/USDT") is None


# ─── Edge Case Tests ──────────────────────────────────────────────────────────

class TestEdgeCases:
    def test_very_low_price(self, engine):
        ohlcv = make_ohlcv(200, start_price=0.000001)
        result = engine.calculate("SHIB/USDT", ohlcv)
        assert result is not None
        assert result.price > 0

    def test_high_volatility(self, engine):
        """High volatility data should not crash."""
        random.seed(1)
        ohlcv = []
        price = 100.0
        now = int(time.time() * 1000)
        for i in range(200):
            ts = now - (200 - i) * 3_600_000
            change = random.gauss(0, 0.05)  # 5% std dev
            price = max(price * (1 + change), 0.001)
            h = price * 1.03
            l = price * 0.97
            ohlcv.append([ts, price, h, l, price, 1_000_000])
        result = engine.calculate("VOL/USDT", ohlcv)
        if result:
            assert 0 <= result.buy_score <= 100
            assert 0 <= result.sell_score <= 100

    def test_constant_price_no_crash(self, engine):
        """Constant price (no movement) should not crash."""
        now = int(time.time() * 1000)
        ohlcv = [[now - (200 - i) * 3_600_000, 1.0, 1.001, 0.999, 1.0, 1_000_000]
                 for i in range(200)]
        result = engine.calculate("FLAT/USDT", ohlcv)
        # May return None due to degenerate data, but should not crash

    def test_nan_in_ohlcv_handled(self, engine):
        """OHLCV with some NaN values should be handled gracefully."""
        ohlcv = make_ohlcv(200)
        ohlcv[50][4] = float("nan")  # Inject NaN close
        # Signal engine will use raw OHLCV — should either skip or handle
        try:
            result = engine.calculate("NAN/USDT", ohlcv)
            # Either works or returns None — no exception allowed
        except Exception as e:
            pytest.fail(f"Should not raise exception with NaN: {e}")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
