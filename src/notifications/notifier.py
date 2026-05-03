"""
notifications/notifier.py — Telegram/Apprise notifications
Trade alerts, health alerts, daily PnL summary.
"""
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class Notifier:
    """Wrapper quanh Apprise cho Telegram notifications."""

    def __init__(self):
        from src.config import Config
        self._enabled = bool(Config.TELEGRAM_BOT_TOKEN and Config.TELEGRAM_CHAT_ID)
        self._bot_token = Config.TELEGRAM_BOT_TOKEN
        self._chat_id = Config.TELEGRAM_CHAT_ID
        self._apprise = None

        if self._enabled:
            self._setup_apprise()
            logger.info("📱 Telegram notifications enabled")
        else:
            logger.info("📱 Telegram notifications disabled (no token/chat_id)")

    def _setup_apprise(self):
        try:
            import apprise
            self._apprise = apprise.Apprise()
            url = f"tgram://{self._bot_token}/{self._chat_id}"
            self._apprise.add(url)
        except ImportError:
            logger.warning("⚠️ apprise not installed — notifications disabled")
            self._enabled = False
        except Exception as e:
            logger.error(f"❌ Apprise setup failed: {e}")
            self._enabled = False

    def _send(self, title: str, body: str) -> bool:
        if not self._enabled or not self._apprise:
            return False
        try:
            import asyncio
            result = self._apprise.notify(title=title, body=body)
            return result
        except Exception as e:
            logger.error(f"❌ Notify failed: {e}")
            return False

    def send_trade_open(self, symbol: str, side: str, entry_price: float,
                        amount_usdt: float, strategy: str, trailing_sl: float,
                        partial_tp: float) -> None:
        emoji = "🟢" if side == "BUY" else "🔴"
        title = f"{emoji} Trade Open — {symbol}"
        body = (
            f"📊 *{symbol}* — {strategy.upper()}\n"
            f"Side: {side}\n"
            f"Entry: ${entry_price:.6f}\n"
            f"Amount: ${amount_usdt:.2f} USDT\n"
            f"Trailing SL: ${trailing_sl:.6f}\n"
            f"Partial TP: ${partial_tp:.6f}"
        )
        self._send(title, body)

    def send_trade_close(self, symbol: str, pnl_usdt: float, pnl_pct: float,
                         reason: str, entry_price: float, exit_price: float) -> None:
        emoji = "🟢" if pnl_usdt >= 0 else "🔴"
        title = f"{emoji} Trade Closed — {symbol}"
        body = (
            f"{'🟢' if pnl_usdt >= 0 else '🔴'} *{symbol}* Closed\n"
            f"Entry: ${entry_price:.6f} → Exit: ${exit_price:.6f}\n"
            f"PnL: {pnl_usdt:+.2f} USDT ({pnl_pct*100:+.2f}%)\n"
            f"Reason: {reason}"
        )
        self._send(title, body)

    def send_health_alert(self, component: str, status: str, message: str) -> None:
        emoji = {"healthy": "✅", "degraded": "⚠️", "failed": "❌"}.get(status, "❓")
        title = f"{emoji} Health Alert — {component}"
        body = f"Component: {component}\nStatus: {status}\nMessage: {message}"
        self._send(title, body)

    def send_daily_summary(self, date_str: str, pnl_usdt: float,
                           pnl_pct: float, trades: int, balance: float) -> None:
        emoji = "🟢" if pnl_usdt >= 0 else "🔴"
        title = f"📊 Daily Summary — {date_str}"
        body = (
            f"Date: {date_str}\n"
            f"PnL: {emoji} {pnl_usdt:+.2f} USDT ({pnl_pct*100:+.2f}%)\n"
            f"Trades closed: {trades}\n"
            f"Portfolio: ${balance:,.2f} USDT"
        )
        self._send(title, body)

    def send_circuit_breaker(self, daily_loss_pct: float, daily_loss_usdt: float) -> None:
        self._send(
            "🚨 Circuit Breaker Triggered",
            f"Daily loss: {daily_loss_pct*100:.2f}% (${daily_loss_usdt:.2f} USDT)\n"
            f"Bot paused for today. Resume tomorrow."
        )

    def send_scanner_update(self, coins_count: int, top_coins: list,
                             btc_dominance: float, regime: str) -> None:
        coins_str = "\n".join(
            f"{i+1}. {c['symbol']} — Score: {c['score']:.0f}"
            for i, c in enumerate(top_coins[:5])
        )
        self._send(
            f"🔍 Scanner Update — {regime.upper()}",
            f"BTC.D: {btc_dominance:.1f}% | Regime: {regime}\n"
            f"Top {len(top_coins)} coins selected:\n{coins_str}"
        )


# Singleton
_notifier: Optional[Notifier] = None

def get_notifier() -> Notifier:
    global _notifier
    if _notifier is None:
        _notifier = Notifier()
    return _notifier
