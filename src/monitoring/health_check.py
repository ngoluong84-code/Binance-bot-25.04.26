"""
monitoring/health_check.py — Health check system
Kiểm tra API, WebSocket, DB, disk mỗi 5 phút.
Alert Telegram nếu có component fail.
"""
import logging
import os
import shutil
import time
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)


class HealthStatus:
    """Container cho health check result."""
    def __init__(self):
        self.timestamp = datetime.utcnow()
        self.overall = "healthy"
        self.components: dict[str, dict] = {}

    def set_component(self, name: str, status: str, message: str = "", latency_ms: float = 0):
        self.components[name] = {
            "status": status,      # healthy | degraded | failed
            "message": message,
            "latency_ms": latency_ms,
            "checked_at": datetime.utcnow().isoformat(),
        }
        # Overall = worst component status
        priority = {"healthy": 0, "degraded": 1, "failed": 2}
        if priority.get(status, 0) > priority.get(self.overall, 0):
            self.overall = status

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp.isoformat(),
            "overall": self.overall,
            "components": self.components,
        }


class HealthChecker:
    """Kiểm tra sức khỏe toàn bộ hệ thống."""

    def __init__(self):
        self._last_status: Optional[HealthStatus] = None
        self._failure_counts: dict[str, int] = {}
        self._alert_threshold = 2  # Alert sau N lần fail liên tiếp

    def check_exchange_api(self) -> tuple[str, str, float]:
        """Ping Binance API."""
        try:
            from src.exchange.client import get_client
            start = time.monotonic()
            client = get_client()
            client.exchange.fetch_time()
            latency = (time.monotonic() - start) * 1000
            return "healthy", f"Latency: {latency:.0f}ms", latency
        except Exception as e:
            return "failed", str(e)[:100], 0

    def check_websocket(self) -> tuple[str, str, float]:
        """Check nếu WebSocket manager đang chạy."""
        try:
            from src.exchange.websocket import get_ws_manager
            ws = get_ws_manager()
            status_info = ws.get_status()
            if status_info["running"]:
                return "healthy", f"{status_info['subscribed_symbols']} symbols", 0
            else:
                return "degraded", "WebSocket not running", 0
        except Exception as e:
            return "failed", str(e)[:100], 0

    def check_database(self) -> tuple[str, str, float]:
        """Kiểm tra DB có writable không."""
        try:
            from src.db.models import SessionLocal, ExecutionLog
            start = time.monotonic()
            db = SessionLocal()
            try:
                # Write test
                db.execute(
                    ExecutionLog.__table__.insert().values(
                        component="health_check",
                        action="db_write_test",
                        result="ok",
                    )
                )
                db.commit()
                latency = (time.monotonic() - start) * 1000
                return "healthy", f"Write latency: {latency:.0f}ms", latency
            finally:
                db.close()
        except Exception as e:
            return "failed", str(e)[:100], 0

    def check_disk_space(self, min_gb: float = 1.0) -> tuple[str, str, float]:
        """Kiểm tra disk space."""
        try:
            usage = shutil.disk_usage(".")
            free_gb = usage.free / (1024 ** 3)
            total_gb = usage.total / (1024 ** 3)
            used_pct = (usage.used / usage.total) * 100

            if free_gb < min_gb:
                return "failed", f"Only {free_gb:.1f}GB free!", 0
            elif used_pct > 90:
                return "degraded", f"Disk {used_pct:.0f}% used, {free_gb:.1f}GB free", 0
            else:
                return "healthy", f"{free_gb:.1f}GB free ({used_pct:.0f}% used)", 0
        except Exception as e:
            return "failed", str(e)[:100], 0

    def run_all_checks(self) -> HealthStatus:
        """Chạy tất cả checks và return HealthStatus."""
        status = HealthStatus()

        checks = [
            ("exchange_api", self.check_exchange_api),
            ("database", self.check_database),
            ("disk_space", self.check_disk_space),
            ("websocket", self.check_websocket),
        ]

        for name, check_fn in checks:
            try:
                result = check_fn()
                if len(result) == 3:
                    component_status, message, latency = result
                else:
                    component_status, message = result
                    latency = 0

                status.set_component(name, component_status, message, latency)

                # Track failure counts
                if component_status == "failed":
                    self._failure_counts[name] = self._failure_counts.get(name, 0) + 1
                else:
                    self._failure_counts[name] = 0

            except Exception as e:
                status.set_component(name, "failed", str(e)[:100])
                self._failure_counts[name] = self._failure_counts.get(name, 0) + 1

        self._last_status = status

        # Log summary
        emoji = {"healthy": "✅", "degraded": "⚠️", "failed": "❌"}
        logger.info(
            f"{emoji.get(status.overall, '?')} Health Check [{status.overall.upper()}] — "
            + " | ".join(
                f"{name}: {info['status']}"
                for name, info in status.components.items()
            )
        )

        # Send alerts for repeated failures
        self._send_alerts_if_needed(status)

        return status

    def _send_alerts_if_needed(self, status: HealthStatus) -> None:
        """Gửi Telegram alert nếu component fail nhiều lần."""
        try:
            from src.notifications.notifier import get_notifier
            notifier = get_notifier()

            for name, count in self._failure_counts.items():
                if count == self._alert_threshold:
                    component_info = status.components.get(name, {})
                    notifier.send_health_alert(
                        component=name,
                        status=component_info.get("status", "failed"),
                        message=component_info.get("message", "Unknown error"),
                    )
        except Exception as e:
            logger.error(f"❌ Health alert error: {e}")

    def get_last_status(self) -> Optional[dict]:
        if self._last_status:
            return self._last_status.to_dict()
        return None


# Singleton
_health_checker: Optional[HealthChecker] = None

def get_health_checker() -> HealthChecker:
    global _health_checker
    if _health_checker is None:
        _health_checker = HealthChecker()
    return _health_checker
