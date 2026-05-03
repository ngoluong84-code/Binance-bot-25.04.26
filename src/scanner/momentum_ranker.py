"""
scanner/momentum_ranker.py — Momentum Scorer & Ranker
Implement đầy đủ scoring system 0-100 từ claude.md:
  - Price change 24h/7d
  - Volume surge
  - Higher High 30d
  - RSI 50-70
  - Relative Strength vs BTC (★ v0.2.1)

Cũng assign Sector Tags: L1/DeFi/AI/Gaming/Infra/Other
"""
import logging
from dataclasses import dataclass, field
from typing import Optional

from src.config import Config
from src.scanner.volume_analyzer import calc_volume_surge, calc_volume_score

logger = logging.getLogger(__name__)


# ── Sector Classification ─────────────────────────────────────────────────────

SECTOR_MAP: dict[str, str] = {
    # L1 — Layer 1 blockchains
    "SOL": "L1", "AVAX": "L1", "ADA": "L1", "DOT": "L1", "ATOM": "L1",
    "NEAR": "L1", "APT": "L1", "SUI": "L1", "SEI": "L1", "INJ": "L1",
    "ALGO": "L1", "FTM": "L1", "ONE": "L1", "VET": "L1", "HBAR": "L1",
    "EOS": "L1", "XTZ": "L1", "EGLD": "L1", "FLOW": "L1", "KAVA": "L1",
    "ICP": "L1", "TON": "L1", "TIA": "L1", "CELESTIA": "L1",

    # DeFi — Decentralized Finance
    "UNI": "DeFi", "AAVE": "DeFi", "LINK": "DeFi", "MKR": "DeFi",
    "COMP": "DeFi", "SNX": "DeFi", "CRV": "DeFi", "LDO": "DeFi",
    "GMX": "DeFi", "DYDX": "DeFi", "1INCH": "DeFi", "BAL": "DeFi",
    "SUSHI": "DeFi", "YFI": "DeFi", "CAKE": "DeFi", "JOE": "DeFi",
    "PENDLE": "DeFi", "RUNE": "DeFi", "OSMO": "DeFi",

    # AI — Artificial Intelligence
    "FET": "AI", "AGIX": "AI", "OCEAN": "AI", "RNDR": "AI", "AKT": "AI",
    "TAO": "AI", "WLD": "AI", "GRT": "AI", "NMR": "AI", "ALT": "AI",
    "AIOZ": "AI",

    # Gaming & Metaverse
    "AXS": "Gaming", "SAND": "Gaming", "MANA": "Gaming", "ENJ": "Gaming",
    "IMX": "Gaming", "GALA": "Gaming", "ILV": "Gaming", "YGG": "Gaming",
    "MAGIC": "Gaming", "BEAM": "Gaming", "RON": "Gaming",

    # Infra — Infrastructure, Storage, Oracle
    "FIL": "Infra", "AR": "Infra", "STORJ": "Infra", "API3": "Infra",
    "STX": "Infra", "MINA": "Infra", "ZK": "Infra", "OP": "Infra",
    "ARB": "Infra", "MATIC": "Infra", "LRC": "Infra", "STRK": "Infra",

    # Privacy
    "XMR": "Infra", "ZEC": "Infra", "DASH": "Infra",
}


def get_sector(symbol: str) -> str:
    """Map symbol → sector. Default 'Other'."""
    base = symbol.replace("/USDT", "").replace("USDT", "").upper()
    return SECTOR_MAP.get(base, "Other")


# ── Scoring ───────────────────────────────────────────────────────────────────

@dataclass
class CoinScore:
    """Kết quả scoring cho một coin."""
    symbol: str
    base_asset: str
    total_score: float = 0.0
    sector: str = "Other"

    # Score breakdown
    score_price_24h: float = 0.0   # max 25
    score_price_7d: float = 0.0    # max 15
    score_volume: float = 0.0      # max 30
    score_higher_high: float = 0.0 # max 10
    score_rsi: float = 0.0         # max 10
    score_rs_btc: float = 0.0      # max 10

    # Raw metrics
    price: float = 0.0
    price_change_24h: float = 0.0
    price_change_7d: float = 0.0
    market_cap: float = 0.0
    volume_24h: float = 0.0
    volume_surge_pct: float = 0.0
    rs_vs_btc: float = 0.0
    rsi_14: Optional[float] = None
    has_higher_high: bool = False

    # Metadata
    passes_filter: bool = True
    filter_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "base_asset": self.base_asset,
            "score": round(self.total_score, 1),
            "sector": self.sector,
            "price": self.price,
            "price_change_24h": round(self.price_change_24h, 2),
            "price_change_7d": round(self.price_change_7d, 2),
            "market_cap": self.market_cap,
            "volume_24h": self.volume_24h,
            "volume_surge_pct": round(self.volume_surge_pct, 1),
            "rs_vs_btc": round(self.rs_vs_btc, 2),
            "rsi_14": round(self.rsi_14, 1) if self.rsi_14 else None,
            "has_higher_high": self.has_higher_high,
            "score_breakdown": {
                "price_24h": round(self.score_price_24h, 1),
                "price_7d": round(self.score_price_7d, 1),
                "volume": round(self.score_volume, 1),
                "higher_high": self.score_higher_high,
                "rsi": self.score_rsi,
                "rs_vs_btc": self.score_rs_btc,
            },
        }


class MomentumRanker:
    """
    Scoring engine theo spec claude.md v0.2.1:

    Bước 1 — Universe Filter: market_cap, volume, blacklist
    Bước 2 — Score 0-100: price + volume + higher_high + RSI + RS_vs_BTC
    Bước 3 — Top 25 với sector tags
    """

    def __init__(self):
        self._blacklist_keywords = Config.BLACKLIST_KEYWORDS
        self._blacklist_exact = Config.BLACKLIST_EXACT

    # ── Step 1: Filter ────────────────────────────────────────────────────────

    def passes_universe_filter(self, coin: dict) -> tuple[bool, str]:
        """
        Universe filter — loại ngay nếu không đạt.
        Return: (passes, reason_if_fail)
        """
        symbol = coin.get("symbol", "").upper()
        market_cap = coin.get("market_cap", 0) or 0
        volume = coin.get("total_volume", 0) or 0

        # Market cap filter
        if market_cap < Config.MIN_MARKET_CAP_USD:
            return False, f"market_cap ${market_cap/1e6:.1f}M < ${Config.MIN_MARKET_CAP_USD/1e6:.0f}M"

        # Volume filter
        if volume < Config.MIN_VOLUME_24H_USD:
            return False, f"volume ${volume/1e6:.2f}M < ${Config.MIN_VOLUME_24H_USD/1e6:.0f}M"

        # Blacklist exact match
        if symbol in self._blacklist_exact:
            return False, f"blacklist exact: {symbol}"

        # Blacklist keywords
        for kw in self._blacklist_keywords:
            if kw.upper() in symbol:
                return False, f"blacklist keyword: {kw}"

        return True, ""

    # ── Step 2: Score ─────────────────────────────────────────────────────────

    def score_coin(self, coin: dict, btc_change_7d: float = 0.0) -> CoinScore:
        """
        Tính momentum score cho một coin.

        coin: CoinGecko market data dict
        btc_change_7d: BTC 7d change % để tính RS
        """
        symbol = coin.get("symbol", "").upper()
        # CoinGecko dùng lowercase symbol, Binance dùng uppercase
        binance_symbol = f"{symbol}/USDT"
        base = symbol

        score = CoinScore(
            symbol=binance_symbol,
            base_asset=base,
            sector=get_sector(symbol),
            price=coin.get("current_price", 0) or 0,
            price_change_24h=coin.get("price_change_percentage_24h", 0) or 0,
            price_change_7d=coin.get("price_change_percentage_7d_in_currency", 0) or 0,
            market_cap=coin.get("market_cap", 0) or 0,
            volume_24h=coin.get("total_volume", 0) or 0,
        )

        # ── Score 1: Price change 24h (+5đ per 1%, max 25đ) ──────────────
        ch24 = score.price_change_24h
        if ch24 > 0:
            score.score_price_24h = min(ch24 * 5.0, 25.0)

        # ── Score 2: Price change 7d (+3đ per 1%, max 15đ) ───────────────
        ch7d = score.price_change_7d
        if ch7d > 0:
            score.score_price_7d = min(ch7d * 3.0, 15.0)

        # ── Score 3: Volume surge (+2đ per 10%, max 30đ) ──────────────────
        vol_24h = score.volume_24h
        # Estimate 7d avg volume (sẽ được refine bằng OHLCV sau)
        vol_7d_avg = vol_24h / max(
            1 + (score.price_change_7d / 100),
            0.1
        )
        vol_7d_avg = vol_24h * 0.8  # Conservative estimate
        surge_pct = calc_volume_surge(vol_24h, vol_7d_avg)
        score.volume_surge_pct = surge_pct
        score.score_volume = calc_volume_score(surge_pct, max_score=30.0)

        # ── Score 4: Higher High 30d (+10đ) ───────────────────────────────
        # Estimate từ ATH change: nếu giá gần ATH → likely higher high
        ath_change = coin.get("ath_change_percentage", -100) or -100
        if ath_change > -20:  # Trong 20% từ ATH → likely making higher high
            score.has_higher_high = True
            score.score_higher_high = 10.0

        # ── Score 5: RSI 50-70 zone (+10đ) ────────────────────────────────
        # RSI sẽ được tính sau khi fetch OHLCV trong Signal Engine.
        # Ở đây estimate từ price action:
        # 24h > 0 và 7d > 0 và không quá overbought → approximate RSI 50-65
        if ch24 > 0 and ch7d > 0 and ch24 < 15:
            score.rsi_14 = 55.0  # Estimated
            score.score_rsi = 10.0
        elif ch24 > 0 and ch24 >= 15:
            score.rsi_14 = 72.0  # Potentially overbought
            score.score_rsi = 0.0
        elif ch24 < -5:
            score.rsi_14 = 38.0  # Oversold
            score.score_rsi = 0.0

        # ── Score 6: Relative Strength vs BTC (+10đ, ★ v0.2.1) ───────────
        rs = ch7d - btc_change_7d  # coin 7d - BTC 7d
        score.rs_vs_btc = rs
        if rs > 5:
            score.score_rs_btc = 10.0   # Coin rõ ràng mạnh hơn BTC
        elif rs > 0:
            score.score_rs_btc = 5.0    # Outperform nhẹ
        else:
            score.score_rs_btc = 0.0    # Underperform BTC

        # ── Total Score ───────────────────────────────────────────────────
        score.total_score = (
            score.score_price_24h
            + score.score_price_7d
            + score.score_volume
            + score.score_higher_high
            + score.score_rsi
            + score.score_rs_btc
        )
        # Clamp 0-100
        score.total_score = max(0.0, min(100.0, score.total_score))

        return score

    # ── Step 3: Rank & Select Top N ──────────────────────────────────────────

    def rank_coins(
        self,
        coins: list[dict],
        btc_change_7d: float = 0.0,
        top_n: int = None,
    ) -> list[CoinScore]:
        """
        Filter + Score + Rank toàn bộ danh sách coins.
        Return: sorted list CoinScore (cao → thấp), limited to top_n.
        """
        top_n = top_n or Config.WATCHLIST_SIZE
        scored: list[CoinScore] = []
        filtered_count = 0

        for coin in coins:
            # Step 1: Filter
            passes, reason = self.passes_universe_filter(coin)
            if not passes:
                filtered_count += 1
                continue

            # Step 2: Score
            try:
                cs = self.score_coin(coin, btc_change_7d=btc_change_7d)
                scored.append(cs)
            except Exception as e:
                symbol = coin.get("symbol", "?").upper()
                logger.warning(f"⚠️ Score error {symbol}: {e}")

        # Step 3: Sort & Take Top N
        scored.sort(key=lambda x: x.total_score, reverse=True)
        top = scored[:top_n]

        # Assign ranks
        for i, cs in enumerate(top):
            pass  # rank = i+1, set in coin_scanner

        logger.info(
            f"📊 Ranking: {len(coins)} coins → "
            f"filtered {filtered_count} → "
            f"scored {len(scored)} → "
            f"top {len(top)} selected"
        )

        return top
