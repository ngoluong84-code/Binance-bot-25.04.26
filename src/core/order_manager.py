"""
core/order_manager.py — PaperOrderManager + LiveOrderManager
Tách thành class riêng biệt kế thừa BaseOrderManager (D9 decision).
"""
import logging
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

from src.config import Config
from src.db.models import SessionLocal, Trade
from src.db import crud

logger = logging.getLogger(__name__)


class BaseOrderManager(ABC):
    """Abstract base class cho order management."""

    def __init__(self):
        self._balance_usdt: float = 0.0
        self._positions: dict[str, dict] = {}  # symbol → position info

    @abstractmethod
    def get_balance(self) -> float:
        pass

    @abstractmethod
    def place_buy(self, symbol: str, usdt_amount: float,
                  strategy: str, sector: str = "Other",
                  trailing_sl_pct: float = Config.TRAILING_SL_DEFAULT_PCT,
                  partial_tp_pct: float = Config.PARTIAL_TP_TRIGGER_PCT) -> Optional[Trade]:
        pass

    @abstractmethod
    def place_sell(self, trade: Trade, sell_pct: float, reason: str) -> Optional[dict]:
        pass

    def get_open_positions(self) -> dict:
        return self._positions.copy()

    def get_position(self, symbol: str) -> Optional[dict]:
        return self._positions.get(symbol)

    def has_position(self, symbol: str) -> bool:
        return symbol in self._positions


class PaperOrderManager(BaseOrderManager):
    """
    Giả lập orders với $10k fake USDT.
    Không kết nối Binance thật — simulate execution tức thì at market price.
    """

    def __init__(self, initial_balance: float = Config.PAPER_BALANCE_USDT):
        super().__init__()
        self._balance_usdt = initial_balance
        self._initial_balance = initial_balance
        logger.info(f"📄 PaperOrderManager initialized — Balance: ${initial_balance:,.2f} USDT")

    def get_balance(self) -> float:
        return self._balance_usdt

    def place_buy(self, symbol: str, usdt_amount: float, price: float,
                  strategy: str, sector: str = "Other",
                  trailing_sl_pct: float = Config.TRAILING_SL_DEFAULT_PCT,
                  partial_tp_pct: float = Config.PARTIAL_TP_TRIGGER_PCT) -> Optional[Trade]:
        """Simulate mua lệnh market."""
        if self.has_position(symbol):
            logger.warning(f"⚠️ Paper: đã có position {symbol}, bỏ qua")
            return None

        if usdt_amount > self._balance_usdt:
            logger.warning(f"⚠️ Paper: không đủ balance ({self._balance_usdt:.2f} < {usdt_amount:.2f})")
            return None

        if price <= 0:
            logger.error(f"❌ Paper: invalid price {price}")
            return None

        quantity = usdt_amount / price
        entry_value = usdt_amount

        # Tính risk levels
        trailing_sl_price = price * (1 - trailing_sl_pct)
        partial_tp_price = price * (1 + partial_tp_pct)
        hard_stop_price = price * (1 - Config.HARD_STOP_LOSS_PCT)

        # Deduct balance
        self._balance_usdt -= entry_value

        # Save to DB
        db = SessionLocal()
        try:
            trade = crud.create_trade(
                db,
                symbol=symbol,
                side="BUY",
                strategy=strategy,
                mode="paper",
                entry_price=price,
                entry_quantity=quantity,
                entry_value_usdt=entry_value,
                trailing_sl_price=trailing_sl_price,
                partial_tp_price=partial_tp_price,
                hard_stop_price=hard_stop_price,
                highest_price=price,
                sector=sector,
                status="open",
            )

            # Track in memory
            self._positions[symbol] = {
                "trade_id": trade.id,
                "symbol": symbol,
                "entry_price": price,
                "quantity": quantity,
                "value_usdt": entry_value,
                "trailing_sl": trailing_sl_price,
                "partial_tp": partial_tp_price,
                "hard_stop": hard_stop_price,
                "highest_price": price,
                "strategy": strategy,
                "sector": sector,
                "entry_time": datetime.utcnow(),
                "partial_tp_done": False,
            }

            logger.info(
                f"✅ PAPER BUY {symbol}: "
                f"${entry_value:.2f} @ ${price:.6f} | "
                f"SL: ${trailing_sl_price:.6f} | TP: ${partial_tp_price:.6f}"
            )
            return trade

        finally:
            db.close()

    def place_sell(self, symbol: str, sell_pct: float, current_price: float,
                   reason: str) -> Optional[dict]:
        """
        Simulate jual.
        sell_pct: 1.0 = full close, 0.4 = partial TP 40%.
        """
        if not self.has_position(symbol):
            logger.warning(f"⚠️ Paper sell: không có position {symbol}")
            return None

        pos = self._positions[symbol]
        sell_quantity = pos["quantity"] * sell_pct
        sell_value = sell_quantity * current_price
        cost_basis = sell_quantity * pos["entry_price"]
        pnl = sell_value - cost_basis
        pnl_pct = pnl / cost_basis if cost_basis > 0 else 0

        # Return balance
        self._balance_usdt += sell_value

        db = SessionLocal()
        try:
            if sell_pct >= 1.0:
                # Full close
                crud.close_trade(
                    db, pos["trade_id"],
                    exit_price=current_price,
                    exit_quantity=sell_quantity,
                    exit_reason=reason,
                )
                del self._positions[symbol]
                logger.info(
                    f"{'🟢' if pnl > 0 else '🔴'} PAPER SELL {symbol} (FULL): "
                    f"PnL={pnl:+.2f} USDT ({pnl_pct*100:+.2f}%) — {reason}"
                )
            else:
                # Partial sell
                pos["quantity"] -= sell_quantity
                pos["value_usdt"] -= sell_value
                if sell_pct >= Config.PARTIAL_TP_SELL_SIZE_PCT:
                    pos["partial_tp_done"] = True
                logger.info(
                    f"🟡 PAPER SELL {symbol} (PARTIAL {sell_pct*100:.0f}%): "
                    f"${sell_value:.2f} @ ${current_price:.6f} | PnL={pnl:+.2f}"
                )

        finally:
            db.close()

        return {
            "symbol": symbol,
            "quantity": sell_quantity,
            "price": current_price,
            "value": sell_value,
            "pnl": pnl,
            "pnl_pct": pnl_pct,
            "reason": reason,
        }

    def update_position_high(self, symbol: str, current_price: float) -> Optional[float]:
        """
        Cập nhật highest_price và trailing SL.
        Return trailing SL price mới, hoặc None nếu không có position.
        """
        if not self.has_position(symbol):
            return None

        pos = self._positions[symbol]
        if current_price > pos["highest_price"]:
            pos["highest_price"] = current_price
            new_sl = current_price * (1 - Config.TRAILING_SL_DEFAULT_PCT)
            pos["trailing_sl"] = new_sl

            # Update DB
            db = SessionLocal()
            try:
                crud.update_trade_highest_price(db, pos["trade_id"], current_price, new_sl)
            finally:
                db.close()

            return new_sl
        return pos["trailing_sl"]

    def get_portfolio_summary(self, current_prices: dict[str, float]) -> dict:
        """Tính portfolio summary với giá hiện tại."""
        position_values = {}
        total_pnl = 0.0

        for symbol, pos in self._positions.items():
            price = current_prices.get(symbol, pos["entry_price"])
            current_value = pos["quantity"] * price
            pnl = current_value - pos["value_usdt"]
            position_values[symbol] = {
                "current_value": current_value,
                "pnl_usdt": pnl,
                "pnl_pct": pnl / pos["value_usdt"] * 100 if pos["value_usdt"] > 0 else 0,
                **pos,
            }
            total_pnl += pnl

        deployed = sum(pos["quantity"] * current_prices.get(sym, pos["entry_price"])
                       for sym, pos in self._positions.items())
        total_balance = self._balance_usdt + deployed

        return {
            "mode": "paper",
            "total_balance": total_balance,
            "cash": self._balance_usdt,
            "deployed": deployed,
            "deployed_pct": deployed / total_balance * 100 if total_balance > 0 else 0,
            "open_positions": len(self._positions),
            "total_pnl": total_pnl,
            "total_pnl_pct": (total_balance - self._initial_balance) / self._initial_balance * 100,
            "positions": position_values,
        }


class LiveOrderManager(BaseOrderManager):
    """
    Live trading với Binance thật.
    ⚠️ CHỈ dùng khi đã test paper trading kỹ lưỡng!
    """

    def __init__(self):
        super().__init__()
        from src.exchange.client import get_client
        self._client = get_client()
        self._sync_balance()
        logger.warning("⚠️ LIVE ORDER MANAGER — Real money mode!")

    def _sync_balance(self):
        """Sync balance từ Binance."""
        try:
            balance = self._client.exchange.fetch_balance()
            self._balance_usdt = balance.get("USDT", {}).get("free", 0.0)
            logger.info(f"💰 Live balance: ${self._balance_usdt:,.2f} USDT")
        except Exception as e:
            logger.error(f"❌ Không sync được balance: {e}")

    def get_balance(self) -> float:
        self._sync_balance()
        return self._balance_usdt

    def place_buy(self, symbol: str, usdt_amount: float, price: float,
                  strategy: str, sector: str = "Other",
                  trailing_sl_pct: float = Config.TRAILING_SL_DEFAULT_PCT,
                  partial_tp_pct: float = Config.PARTIAL_TP_TRIGGER_PCT) -> Optional[Trade]:
        """Đặt lệnh mua thật trên Binance."""
        if self.has_position(symbol):
            logger.warning(f"⚠️ Live: đã có position {symbol}")
            return None

        # Validate quantity
        quantity = self._client.validate_quantity(symbol, usdt_amount / price)
        if quantity is None:
            logger.error(f"❌ Live: quantity không hợp lệ cho {symbol}")
            return None

        try:
            order = self._client.exchange.create_order(
                symbol=symbol,
                type="market",
                side="buy",
                amount=quantity,
            )

            filled_price = float(order.get("average", price))
            filled_qty = float(order.get("filled", quantity))
            filled_value = filled_price * filled_qty

            # Update balance
            self._balance_usdt -= filled_value

            # Risk levels
            trailing_sl_price = filled_price * (1 - trailing_sl_pct)
            partial_tp_price = filled_price * (1 + partial_tp_pct)
            hard_stop_price = filled_price * (1 - Config.HARD_STOP_LOSS_PCT)

            db = SessionLocal()
            try:
                trade = crud.create_trade(
                    db,
                    symbol=symbol,
                    side="BUY",
                    strategy=strategy,
                    mode="live",
                    entry_price=filled_price,
                    entry_quantity=filled_qty,
                    entry_value_usdt=filled_value,
                    trailing_sl_price=trailing_sl_price,
                    partial_tp_price=partial_tp_price,
                    hard_stop_price=hard_stop_price,
                    highest_price=filled_price,
                    sector=sector,
                    status="open",
                    notes=f"Order ID: {order.get('id')}",
                )
                self._positions[symbol] = {
                    "trade_id": trade.id,
                    "symbol": symbol,
                    "entry_price": filled_price,
                    "quantity": filled_qty,
                    "value_usdt": filled_value,
                    "trailing_sl": trailing_sl_price,
                    "partial_tp": partial_tp_price,
                    "hard_stop": hard_stop_price,
                    "highest_price": filled_price,
                    "strategy": strategy,
                    "sector": sector,
                    "entry_time": datetime.utcnow(),
                    "partial_tp_done": False,
                    "order_id": order.get("id"),
                }
                logger.info(
                    f"✅ LIVE BUY {symbol}: {filled_qty:.6f} @ ${filled_price:.6f} "
                    f"= ${filled_value:.2f}"
                )
                return trade
            finally:
                db.close()

        except Exception as e:
            logger.error(f"❌ Live buy {symbol} failed: {e}")
            return None

    def place_sell(self, symbol: str, sell_pct: float, current_price: float,
                   reason: str) -> Optional[dict]:
        """Đặt lệnh bán thật."""
        if not self.has_position(symbol):
            return None

        pos = self._positions[symbol]
        sell_quantity = self._client.validate_quantity(symbol, pos["quantity"] * sell_pct)
        if sell_quantity is None:
            return None

        try:
            order = self._client.exchange.create_order(
                symbol=symbol,
                type="market",
                side="sell",
                amount=sell_quantity,
            )

            filled_price = float(order.get("average", current_price))
            filled_qty = float(order.get("filled", sell_quantity))
            filled_value = filled_price * filled_qty

            self._balance_usdt += filled_value

            pnl = filled_value - (filled_qty * pos["entry_price"])
            pnl_pct = pnl / (filled_qty * pos["entry_price"])

            db = SessionLocal()
            try:
                if sell_pct >= 1.0:
                    crud.close_trade(db, pos["trade_id"], filled_price, filled_qty, reason)
                    del self._positions[symbol]
            finally:
                db.close()

            logger.info(
                f"{'🟢' if pnl > 0 else '🔴'} LIVE SELL {symbol}: "
                f"PnL={pnl:+.2f} USDT ({pnl_pct*100:+.2f}%) — {reason}"
            )
            return {"symbol": symbol, "pnl": pnl, "pnl_pct": pnl_pct, "reason": reason}

        except Exception as e:
            logger.error(f"❌ Live sell {symbol} failed: {e}")
            return None


# Factory function
def get_order_manager(mode: Optional[str] = None) -> BaseOrderManager:
    mode = mode or Config.BOT_MODE
    if mode == "live":
        return LiveOrderManager()
    return PaperOrderManager()
