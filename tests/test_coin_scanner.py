"""
tests/test_coin_scanner.py — Unit tests for Bước 2: Coin Scanner
Chạy: python -m pytest tests/test_coin_scanner.py -v
"""
import sys
import time
sys.path.insert(0, ".")

import pytest
from src.scanner.momentum_ranker import MomentumRanker, get_sector, CoinScore
from src.scanner.volume_analyzer import (
    calc_volume_surge, calc_volume_score, is_volume_surge, VolumeAnalyzer
)
from src.scanner.data_validator import (
    validate_ohlcv, validate_coin_market_data, validate_watchlist_batch
)


# ── Fixtures ────────────────────────────────────────────────────────────────

def make_coin(symbol="vet", market_cap=500e6, volume=20e6,
              ch24=3.5, ch7d=12.0, ath_change=-15.0, price=0.01):
    return {
        "symbol": symbol,
        "current_price": price,
        "market_cap": market_cap,
        "total_volume": volume,
        "price_change_percentage_24h": ch24,
        "price_change_percentage_7d_in_currency": ch7d,
        "ath_change_percentage": ath_change,
    }

def make_ohlcv(n=30, base_price=0.01, start_ts=None):
    now = start_ts or int(time.time() * 1000)
    result = []
    price = base_price
    for i in range(n):
        ts = now - (n - i) * 3_600_000
        price *= 1.001
        result.append([ts, price, price*1.01, price*0.99, price, 1_000_000.0])
    return result


# ── Sector Tests ─────────────────────────────────────────────────────────────

class TestSectorMapping:
    def test_l1_chains(self):
        assert get_sector("SOL") == "L1"
        assert get_sector("AVAX") == "L1"
        assert get_sector("VET") == "L1"
        assert get_sector("TON") == "L1"

    def test_defi(self):
        assert get_sector("LINK") == "DeFi"
        assert get_sector("UNI") == "DeFi"
        assert get_sector("AAVE") == "DeFi"

    def test_ai(self):
        assert get_sector("FET") == "AI"
        assert get_sector("RNDR") == "AI"
        assert get_sector("TAO") == "AI"

    def test_gaming(self):
        assert get_sector("AXS") == "Gaming"
        assert get_sector("SAND") == "Gaming"

    def test_infra(self):
        assert get_sector("FIL") == "Infra"
        assert get_sector("OP") == "Infra"
        assert get_sector("ARB") == "Infra"

    def test_unknown(self):
        assert get_sector("UNKNOWNCOIN") == "Other"
        assert get_sector("XYZ123") == "Other"


# ── Volume Tests ─────────────────────────────────────────────────────────────

class TestVolumeAnalyzer:
    def test_surge_calculation(self):
        # Volume 2x average = 100% surge
        surge = calc_volume_surge(2_000_000, 1_000_000)
        assert surge == 100.0

    def test_no_surge(self):
        surge = calc_volume_surge(800_000, 1_000_000)
        assert surge == -20.0

    def test_zero_avg(self):
        assert calc_volume_surge(1_000_000, 0) == 0.0

    def test_score_capped(self):
        # Max score = 30
        score = calc_volume_score(200.0, max_score=30.0)
        assert score == 30.0

    def test_score_proportional(self):
        # 10% surge = 2 points
        score = calc_volume_score(10.0, max_score=30.0)
        assert score == 2.0

    def test_is_surge(self):
        assert is_volume_surge(50.0) is True
        assert is_volume_surge(49.9) is False
        assert is_volume_surge(200.0) is True

    def test_analyze_from_ohlcv(self):
        analyzer = VolumeAnalyzer()
        ohlcv = make_ohlcv(30)
        # Inject volume spike on last candle
        ohlcv[-1][5] = ohlcv[-2][5] * 5  # 5x volume surge
        result = analyzer.analyze_from_ohlcv("TEST/USDT", ohlcv)
        assert result["volume_surge_pct"] > 0
        assert result["volume_score"] >= 0


# ── DataValidator Tests ───────────────────────────────────────────────────────

class TestDataValidator:
    def test_clean_ohlcv(self):
        ohlcv = make_ohlcv(30)
        cleaned = validate_ohlcv("CLEAN/USDT", ohlcv, min_candles=20)
        assert len(cleaned) == 30

    def test_nan_filtered(self):
        ohlcv = make_ohlcv(25)
        ohlcv[10] = [ohlcv[10][0], float("nan"), 1.0, 0.9, float("nan"), 1000]
        cleaned = validate_ohlcv("NAN/USDT", ohlcv, min_candles=10)
        assert len(cleaned) == 24  # 1 removed

    def test_spike_filtered(self):
        ohlcv = make_ohlcv(25)
        # 50% spike
        ohlcv[15][4] = ohlcv[14][4] * 1.6
        cleaned = validate_ohlcv("SPIKE/USDT", ohlcv, min_candles=10)
        assert len(cleaned) < 25

    def test_too_few_candles(self):
        ohlcv = make_ohlcv(5)
        with pytest.raises(Exception):
            validate_ohlcv("FEW/USDT", ohlcv, min_candles=20)

    def test_valid_coin(self):
        coin = {"current_price": 0.5, "market_cap": 1e8, "total_volume": 5e6}
        valid, reason = validate_coin_market_data(coin)
        assert valid is True
        assert reason == ""

    def test_zero_price_invalid(self):
        coin = {"current_price": 0, "market_cap": 1e8, "total_volume": 5e6}
        valid, reason = validate_coin_market_data(coin)
        assert valid is False
        assert "price" in reason

    def test_negative_price_invalid(self):
        coin = {"current_price": -1.0, "market_cap": 1e8, "total_volume": 5e6}
        valid, reason = validate_coin_market_data(coin)
        assert valid is False

    def test_batch_filter(self):
        coins = [
            {"current_price": 1.0, "market_cap": 1e8, "total_volume": 5e6},  # valid
            {"current_price": 0, "market_cap": 1e8, "total_volume": 5e6},    # invalid
            {"current_price": 2.0, "market_cap": 2e8, "total_volume": 8e6},  # valid
        ]
        valid = validate_watchlist_batch(coins)
        assert len(valid) == 2


# ── MomentumRanker Tests ─────────────────────────────────────────────────────

class TestMomentumRanker:
    def setup_method(self):
        self.ranker = MomentumRanker()

    def test_universe_filter_market_cap(self):
        coin = make_coin(market_cap=10_000_000)  # $10M < $50M
        passes, reason = self.ranker.passes_universe_filter(coin)
        assert not passes
        assert "market_cap" in reason

    def test_universe_filter_volume(self):
        coin = make_coin(volume=500_000)  # $500k < $1M
        passes, reason = self.ranker.passes_universe_filter(coin)
        assert not passes
        assert "volume" in reason

    def test_blacklist_stablecoin(self):
        for sym in ["usdt", "usdc", "busd", "dai"]:
            coin = make_coin(symbol=sym, market_cap=50e9, volume=50e9)
            passes, reason = self.ranker.passes_universe_filter(coin)
            assert not passes, f"{sym} should be blacklisted"

    def test_blacklist_wrapped(self):
        for sym in ["wbtc", "weth", "steth"]:
            coin = make_coin(symbol=sym, market_cap=10e9, volume=5e9)
            passes, reason = self.ranker.passes_universe_filter(coin)
            assert not passes, f"{sym} should be blacklisted"

    def test_blacklist_leveraged(self):
        for sym in ["btcup", "ethbull", "bnbbear", "ethdown"]:
            coin = make_coin(symbol=sym, market_cap=1e8, volume=5e6)
            passes, reason = self.ranker.passes_universe_filter(coin)
            assert not passes

    def test_valid_coin_passes(self):
        coin = make_coin("vet", market_cap=500e6, volume=20e6)
        passes, reason = self.ranker.passes_universe_filter(coin)
        assert passes, f"VET should pass: {reason}"

    def test_score_positive_momentum(self):
        coin = make_coin("link", ch24=5.0, ch7d=15.0)
        score = self.ranker.score_coin(coin, btc_change_7d=2.0)
        assert score.total_score > 30  # Should have decent score
        assert score.score_price_24h == 25.0  # 5% × 5 = 25 (capped at 25)
        assert score.score_price_7d == 15.0  # 15% × 3 = 45, capped at 15

    def test_score_rs_vs_btc(self):
        # Coin 7d +10% khi BTC 7d +2% → RS = +8% → full score
        score = self.ranker.score_coin(make_coin(ch7d=10.0), btc_change_7d=2.0)
        assert score.score_rs_btc == 10.0
        assert score.rs_vs_btc == pytest.approx(8.0)

    def test_score_rs_vs_btc_weak(self):
        # Coin 7d +5% khi BTC 7d +8% → RS = -3% → no score
        score = self.ranker.score_coin(make_coin(ch7d=5.0), btc_change_7d=8.0)
        assert score.score_rs_btc == 0.0
        assert score.rs_vs_btc < 0

    def test_score_negative_momentum(self):
        coin = make_coin("bad", ch24=-5.0, ch7d=-11.0)
        score = self.ranker.score_coin(coin, btc_change_7d=2.0)
        assert score.score_price_24h == 0.0
        assert score.score_price_7d == 0.0
        assert score.rs_vs_btc < 0

    def test_score_capped_at_100(self):
        # Extreme positive coin
        coin = make_coin("moon", ch24=20.0, ch7d=40.0)
        score = self.ranker.score_coin(coin, btc_change_7d=0.0)
        assert score.total_score <= 100.0

    def test_score_min_zero(self):
        coin = make_coin("dump", ch24=-30.0, ch7d=-50.0)
        score = self.ranker.score_coin(coin, btc_change_7d=0.0)
        assert score.total_score >= 0.0

    def test_rank_coins_sorted(self):
        coins = [
            make_coin("low", ch24=1.0, ch7d=2.0),
            make_coin("high", ch24=10.0, ch7d=20.0),
            make_coin("mid", ch24=5.0, ch7d=10.0),
        ]
        ranked = self.ranker.rank_coins(coins, btc_change_7d=0.0, top_n=3)
        assert ranked[0].base_asset.upper() == "HIGH"
        assert ranked[1].base_asset.upper() == "MID"
        assert ranked[2].base_asset.upper() == "LOW"

    def test_rank_respects_top_n(self):
        coins = [make_coin(f"coin{i}", market_cap=500e6, volume=20e6, ch24=float(i))
                 for i in range(30)]
        ranked = self.ranker.rank_coins(coins, top_n=10)
        assert len(ranked) <= 10

    def test_vet_session_score(self):
        """Reproduce VET score từ live run 2026-04-26."""
        vet = make_coin("vet", market_cap=530e6, volume=19.9e6,
                       ch24=3.5, ch7d=12.0, ath_change=-15.0, price=0.00733)
        score = self.ranker.score_coin(vet, btc_change_7d=2.42)
        # Session showed ~72/100. Our estimate should be in range.
        print(f"\n  VET score: {score.total_score:.1f}/100")
        assert 50 <= score.total_score <= 85, f"VET score {score.total_score} out of expected range"
        assert score.sector == "L1"

    def test_to_dict(self):
        coin = make_coin("sol")
        score = self.ranker.score_coin(coin)
        d = score.to_dict()
        assert "symbol" in d
        assert "score" in d
        assert "score_breakdown" in d
        assert "sector" in d


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
