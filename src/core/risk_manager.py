"""
core/risk_manager.py — Risk Manager (v0.2.1 đầy đủ)

Chức năng:
  1. Position sizing: Kelly-like 5-10% per coin
  2. Max deployed: 80% portfolio, 20% cash reserve
  3. Max open positions: 8
  4. Daily loss circuit breaker: 8%
  5. Correlation Check ★ — không mở >3 positions cùng sector
  6. Sector Exposure Limit ★ — max 2 L1 altcoin cùng lúc
  7. BTC Dominance position multiplier
  8. Confidence-based size adjustment
"""
import logging
from dataclasses import dataclass
from datetime import date
from typing import Optional

from src.config import Config

logger = logging.getLogger(__name__)


@dataclass
class RiskDecision:
    """Kết quả đánh giá risk cho một potential trade."""
    approved: bool
    position_size_usdt: float   # Số USDT được phép dùng
    position_size_pct: float    # % portfolio
    block_reason: str           # Nếu blocked, lý do
    warnings: list[str]         # Cảnh báo không block nhưng cần chú ý
    adjusted_from: float = 0.0  # Size trước khi adjust

    def to_dict(self) -> dict:
        return {
            "approved": self.approved,
            "position_size_usdt": round(self.position_size_usdt, 2),
            "position_size_pct": round(self.position_size_pct * 100, 2),
            "block_reason": self.block_reason,
            "warnings": self.warnings,
        }


class RiskManager:
    """
    Kiểm tra và tính position size cho mỗi potential trade.
    Nhận vào: portfolio state + signal confidence + market regime.
    Trả về: RiskDecision (approved hoặc blocked + lý do).
    """

    def __init__(self):
        self._daily_loss_usdt: float = 0.0
        self._daily_loss_date: date = date.today()
        self._circuit_breaker_triggered: bool = False

    # ─── Main Entry ───────────────────────────────────────────────────────────

    def evaluate(
        self,
        symbol: str,
        sector: str,
        strategy_name: str,
        confidence: float,            # 0-100 từ strategy
        portfolio_balance: float,     # Total USDT balance (cash + deployed)
        cash_available: float,        # Chỉ phần cash chưa deployed
        open_positions: dict,         # {symbol: position_dict}
        regime_multiplier: float = 1.0,  # Từ MarketRegime (0.5 nếu caution)
        requested_pct: float = 0.0,   # Strategy yêu cầu % này (0 = auto)
    ) -> RiskDecision:
        """
        Evaluate risk cho một potential buy.

        Returns RiskDecision — approved=True nếu được phép trade.
        """
        warnings = []
        self._refresh_daily_tracking(portfolio_balance)

        # ── Gate 1: Circuit Breaker ────────────────────────────────
        if self._circuit_breaker_triggered:
            return RiskDecision(
                approved=False,
                position_size_usdt=0.0,
                position_size_pct=0.0,
                block_reason=f"🚨 Circuit breaker active: daily loss > {Config.MAX_DAILY_LOSS_PCT*100:.0f}%. Resume tomorrow.",
                warnings=[],
            )

        # ── Gate 2: Max open positions ────────────────────────────
        if len(open_positions) >= Config.MAX_OPEN_POSITIONS:
            return RiskDecision(
                approved=False,
                position_size_usdt=0.0,
                position_size_pct=0.0,
                block_reason=f"Max positions reached: {len(open_positions)}/{Config.MAX_OPEN_POSITIONS}",
                warnings=[],
            )

        # ── Gate 3: Already has position in this symbol ───────────
        if symbol in open_positions:
            return RiskDecision(
                approved=False,
                position_size_usdt=0.0,
                position_size_pct=0.0,
                block_reason=f"Already have position in {symbol}",
                warnings=[],
            )

        # ── Gate 4: Max deployed (80%) ────────────────────────────
        deployed = portfolio_balance - cash_available
        deployed_pct = deployed / portfolio_balance if portfolio_balance > 0 else 1.0
        if deployed_pct >= Config.MAX_DEPLOYED_PCT:
            return RiskDecision(
                approved=False,
                position_size_usdt=0.0,
                position_size_pct=0.0,
                block_reason=(
                    f"Portfolio {deployed_pct*100:.1f}% deployed >= "
                    f"{Config.MAX_DEPLOYED_PCT*100:.0f}% max. "
                    f"Cash reserve bắt buộc 20%."
                ),
                warnings=[],
            )

        # ── Gate 5: Correlation Check (Sector) ★ ─────────────────
        sector_block, sector_warn = self._check_sector_correlation(
            symbol, sector, open_positions
        )
        if sector_block:
            return RiskDecision(
                approved=False,
                position_size_usdt=0.0,
                position_size_pct=0.0,
                block_reason=sector_block,
                warnings=[],
            )
        if sector_warn:
            warnings.append(sector_warn)

        # ── Gate 6: L1 Altcoin limit ★ ────────────────────────────
        l1_block = self._check_l1_limit(sector, open_positions)
        if l1_block:
            return RiskDecision(
                approved=False,
                position_size_usdt=0.0,
                position_size_pct=0.0,
                block_reason=l1_block,
                warnings=[],
            )

        # ── Calculate Position Size ───────────────────────────────
        raw_size_usdt = self._calc_position_size(
            symbol=symbol,
            confidence=confidence,
            portfolio_balance=portfolio_balance,
            cash_available=cash_available,
            deployed_pct=deployed_pct,
            regime_multiplier=regime_multiplier,
            requested_pct=requested_pct,
        )

        adjusted_from = raw_size_usdt

        # ── Ensure enough cash ────────────────────────────────────
        max_allowed_usdt = cash_available * (1 - 0.05)  # Leave 5% buffer
        if raw_size_usdt > max_allowed_usdt:
            raw_size_usdt = max_allowed_usdt
            warnings.append(f"Size reduced to ${raw_size_usdt:.2f} (cash limit)")

        # ── Minimum trade check ($10 minimum) ─────────────────────
        if raw_size_usdt < 10:
            return RiskDecision(
                approved=False,
                position_size_usdt=0.0,
                position_size_pct=0.0,
                block_reason=f"Position size ${raw_size_usdt:.2f} < $10 minimum",
                warnings=warnings,
            )

        size_pct = raw_size_usdt / portfolio_balance if portfolio_balance > 0 else 0

        # ── Warnings ─────────────────────────────────────────────
        if regime_multiplier < 1.0:
            warnings.append(f"Caution mode: size reduced ×{regime_multiplier} (BTC.D elevated)")
        if len(open_positions) >= Config.MAX_OPEN_POSITIONS - 2:
            warnings.append(f"Approaching max positions ({len(open_positions)}/{Config.MAX_OPEN_POSITIONS})")
        if deployed_pct > 0.65:
            warnings.append(f"Portfolio {deployed_pct*100:.0f}% deployed — watch cash reserve")

        logger.info(
            f"✅ Risk APPROVED {symbol} [{strategy_name}]: "
            f"${raw_size_usdt:.2f} ({size_pct*100:.1f}%) | "
            f"conf={confidence:.0f}% | "
            f"regime×{regime_multiplier} | "
            f"warns={len(warnings)}"
        )

        return RiskDecision(
            approved=True,
            position_size_usdt=raw_size_usdt,
            position_size_pct=size_pct,
            block_reason="",
            warnings=warnings,
            adjusted_from=adjusted_from,
        )

    # ─── Position Sizing ──────────────────────────────────────────────────────

    def _calc_position_size(
        self,
        symbol: str,
        confidence: float,
        portfolio_balance: float,
        cash_available: float,
        deployed_pct: float,
        regime_multiplier: float,
        requested_pct: float,
    ) -> float:
        """
        Kelly-like position sizing:
        - Base: MAX_POSITION_PCT (10%) của portfolio
        - Scale theo confidence: 60% conf → 5%, 90%+ → 10%
        - Apply regime multiplier (0.5 trong caution)
        - Clamp với cash available và deployed limits
        """
        # Base size từ confidence (5-10%)
        min_pct = Config.MAX_POSITION_PCT * 0.5   # 5%
        max_pct = Config.MAX_POSITION_PCT          # 10%

        if requested_pct > 0:
            # Strategy đề xuất size cụ thể
            base_pct = min(requested_pct, max_pct)
        else:
            # Scale theo confidence: 50 → 5%, 100 → 10%
            conf_normalized = max(0, min(confidence, 100)) / 100
            base_pct = min_pct + (max_pct - min_pct) * conf_normalized

        # Apply caution multiplier
        adjusted_pct = base_pct * regime_multiplier

        # Reduce nếu gần max deployed (taper off khi gần 80%)
        headroom = Config.MAX_DEPLOYED_PCT - deployed_pct
        if headroom < adjusted_pct:
            adjusted_pct = headroom * 0.9  # Chừa buffer

        # Convert to USDT
        size_usdt = portfolio_balance * adjusted_pct

        # Hard cap
        size_usdt = min(size_usdt, portfolio_balance * max_pct)
        size_usdt = min(size_usdt, cash_available * 0.95)  # Không dùng hết cash

        logger.debug(
            f"  Size calc: conf={confidence:.0f}% → base={base_pct*100:.1f}% "
            f"× regime={regime_multiplier} → adj={adjusted_pct*100:.1f}% "
            f"= ${size_usdt:.2f}"
        )

        return max(size_usdt, 0.0)

    # ─── Correlation Checks ★ ─────────────────────────────────────────────────

    def _check_sector_correlation(
        self, symbol: str, sector: str, open_positions: dict
    ) -> tuple[Optional[str], Optional[str]]:
        """
        Gate 5: Không mở >MAX_POSITIONS_PER_SECTOR positions cùng sector.
        Return: (block_reason, warning) — None nếu OK.
        """
        if not sector or sector == "Other":
            return None, None

        same_sector = [
            sym for sym, pos in open_positions.items()
            if pos.get("sector") == sector
        ]
        count = len(same_sector)

        if count >= Config.MAX_POSITIONS_PER_SECTOR:
            return (
                f"Sector '{sector}' đã có {count}/{Config.MAX_POSITIONS_PER_SECTOR} positions "
                f"({', '.join(s.replace('/USDT','') for s in same_sector[:3])}). "
                f"Correlation risk quá cao.",
                None,
            )
        elif count == Config.MAX_POSITIONS_PER_SECTOR - 1:
            return (
                None,
                f"⚠️ Sector '{sector}' sắp đạt giới hạn ({count+1}/{Config.MAX_POSITIONS_PER_SECTOR})",
            )

        return None, None

    def _check_l1_limit(self, sector: str, open_positions: dict) -> Optional[str]:
        """
        Gate 6: Max 2 L1 altcoin positions cùng lúc.
        """
        if sector != "L1":
            return None

        l1_positions = [
            sym for sym, pos in open_positions.items()
            if pos.get("sector") == "L1"
        ]

        if len(l1_positions) >= Config.MAX_L1_POSITIONS:
            return (
                f"Đã có {len(l1_positions)} L1 positions "
                f"({', '.join(s.replace('/USDT','') for s in l1_positions)}). "
                f"Max {Config.MAX_L1_POSITIONS} L1 cùng lúc."
            )
        return None

    # ─── Circuit Breaker ─────────────────────────────────────────────────────

    def record_loss(self, loss_usdt: float, portfolio_balance: float) -> bool:
        """
        Record một loss. Return True nếu circuit breaker triggered.
        """
        self._refresh_daily_tracking(portfolio_balance)

        if loss_usdt > 0:
            return False  # profit, không tính

        self._daily_loss_usdt += abs(loss_usdt)
        loss_pct = self._daily_loss_usdt / portfolio_balance if portfolio_balance > 0 else 0

        if loss_pct >= Config.MAX_DAILY_LOSS_PCT and not self._circuit_breaker_triggered:
            self._circuit_breaker_triggered = True
            logger.warning(
                f"🚨 CIRCUIT BREAKER TRIGGERED: "
                f"Daily loss ${self._daily_loss_usdt:.2f} = {loss_pct*100:.1f}% "
                f">= {Config.MAX_DAILY_LOSS_PCT*100:.0f}% limit"
            )
            try:
                from src.notifications.notifier import get_notifier
                get_notifier().send_circuit_breaker(loss_pct, self._daily_loss_usdt)
            except Exception:
                pass
            return True

        logger.info(
            f"📉 Loss recorded: -${abs(loss_usdt):.2f} | "
            f"Daily total: -${self._daily_loss_usdt:.2f} ({loss_pct*100:.1f}%)"
        )
        return False

    def _refresh_daily_tracking(self, portfolio_balance: float) -> None:
        """Reset daily tracking nếu ngày mới."""
        today = date.today()
        if today != self._daily_loss_date:
            self._daily_loss_usdt = 0.0
            self._daily_loss_date = today
            self._circuit_breaker_triggered = False
            logger.info("🌅 New day: daily loss counter reset")

    def reset_circuit_breaker(self) -> None:
        """Manual reset (cho phép admin override)."""
        self._circuit_breaker_triggered = False
        self._daily_loss_usdt = 0.0
        logger.warning("⚠️ Circuit breaker manually reset")

    # ─── Portfolio Analysis ───────────────────────────────────────────────────

    def analyze_portfolio_exposure(self, open_positions: dict) -> dict:
        """
        Phân tích exposure của portfolio hiện tại.
        Useful cho dashboard và logging.
        """
        sector_exposure: dict[str, float] = {}
        sector_count: dict[str, int] = {}
        total_value = 0.0

        for sym, pos in open_positions.items():
            sector = pos.get("sector", "Other")
            value = pos.get("value_usdt", 0)
            total_value += value
            sector_exposure[sector] = sector_exposure.get(sector, 0) + value
            sector_count[sector] = sector_count.get(sector, 0) + 1

        # Convert to percentages
        sector_pct = {
            s: v / total_value * 100 if total_value > 0 else 0
            for s, v in sector_exposure.items()
        }

        return {
            "total_positions": len(open_positions),
            "total_deployed_usdt": total_value,
            "sector_exposure_usdt": sector_exposure,
            "sector_exposure_pct": sector_pct,
            "sector_count": sector_count,
            "l1_count": sector_count.get("L1", 0),
            "circuit_breaker_active": self._circuit_breaker_triggered,
            "daily_loss_usdt": self._daily_loss_usdt,
        }

    def get_status(self) -> dict:
        return {
            "circuit_breaker": self._circuit_breaker_triggered,
            "daily_loss_usdt": self._daily_loss_usdt,
            "daily_loss_date": self._daily_loss_date.isoformat(),
            "config": {
                "max_position_pct": Config.MAX_POSITION_PCT,
                "max_deployed_pct": Config.MAX_DEPLOYED_PCT,
                "max_open_positions": Config.MAX_OPEN_POSITIONS,
                "max_daily_loss_pct": Config.MAX_DAILY_LOSS_PCT,
                "max_per_sector": Config.MAX_POSITIONS_PER_SECTOR,
                "max_l1": Config.MAX_L1_POSITIONS,
            },
        }


# ─── Singleton ───────────────────────────────────────────────────────────────

_risk_manager: Optional[RiskManager] = None

def get_risk_manager() -> RiskManager:
    global _risk_manager
    if _risk_manager is None:
        _risk_manager = RiskManager()
    return _risk_manager
