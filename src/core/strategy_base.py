"""
core/strategy_base.py — Abstract Strategy Base Class
Tất cả strategies kế thừa class này.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional
from src.core.signal_engine import SignalResult


@dataclass
class BuyDecision:
    """Kết quả quyết định mua của strategy."""
    should_buy: bool
    confidence: float         # 0-100
    reason: str
    position_size_pct: float  # % portfolio (0 = dùng risk manager default)
    notes: str = ""


@dataclass
class SellDecision:
    """Kết quả quyết định bán của strategy."""
    should_sell: bool
    sell_pct: float           # 1.0 = full close | 0.4 = partial TP
    reason: str
    urgency: str = "normal"   # "normal" | "urgent" | "critical"


class BaseStrategy(ABC):
    """Abstract base cho tất cả trading strategies."""
    name: str = "base"
    description: str = ""

    @abstractmethod
    def check_buy(self, symbol: str, signal: SignalResult,
                  watchlist_score: float = 0.0) -> BuyDecision:
        pass

    @abstractmethod
    def check_sell(self, symbol: str, signal: SignalResult,
                   position: dict) -> SellDecision:
        pass

    def get_info(self) -> dict:
        return {"name": self.name, "description": self.description}
