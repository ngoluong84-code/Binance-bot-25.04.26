"""
main.py — Entry point
Khởi động: FastAPI + APScheduler + DB init + Bot loop
"""
import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

# Setup logging trước khi import khác
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.handlers.RotatingFileHandler(
            "data/logs/bot.log",
            maxBytes=10 * 1024 * 1024,  # 10MB
            backupCount=5,
            encoding="utf-8",
        ),
    ],
)

import logging.handlers
logger = logging.getLogger(__name__)

# Scheduler global
scheduler = AsyncIOScheduler()


def setup_scheduler(app_state: dict) -> None:
    """Đăng ký tất cả scheduled jobs."""
    from src.config import Config

    # Health check mỗi 5 phút
    scheduler.add_job(
        run_health_check,
        trigger=IntervalTrigger(minutes=Config.HEALTH_CHECK_INTERVAL_MINUTES),
        id="health_check",
        name="Health Check",
        replace_existing=True,
    )

    # Coin Scanner mỗi 4h
    scheduler.add_job(
        run_coin_scanner,
        trigger=IntervalTrigger(hours=Config.SCANNER_INTERVAL_HOURS),
        id="coin_scanner",
        name="Coin Scanner",
        replace_existing=True,
    )

    # Daily PnL summary lúc 20:00
    scheduler.add_job(
        send_daily_summary,
        trigger="cron",
        hour=20,
        minute=0,
        id="daily_summary",
        name="Daily PnL Summary",
        replace_existing=True,
    )

    logger.info("⏰ Scheduler jobs registered")


async def run_health_check() -> None:
    """Job: health check."""
    try:
        from src.monitoring.health_check import get_health_checker
        checker = get_health_checker()
        checker.run_all_checks()
    except Exception as e:
        logger.error(f"❌ Health check job error: {e}")


async def run_coin_scanner() -> None:
    """Job: coin scanner."""
    try:
        logger.info("🔍 Running scheduled coin scan...")
        # Will be implemented in Bước 2
        from src.scanner.coin_scanner import get_scanner
        scanner = get_scanner()
        await scanner.run_async()
    except ImportError:
        logger.info("📌 Coin scanner not yet implemented (Bước 2)")
    except Exception as e:
        logger.error(f"❌ Coin scanner job error: {e}")


async def send_daily_summary() -> None:
    """Job: daily PnL summary."""
    try:
        from src.notifications.notifier import get_notifier
        from src.db.models import SessionLocal
        from src.db import crud
        import datetime

        db = SessionLocal()
        try:
            pnl = crud.get_daily_pnl(db)
            notifier = get_notifier()
            notifier.send_daily_summary(
                date_str=datetime.date.today().strftime("%Y-%m-%d"),
                pnl_usdt=pnl,
                pnl_pct=0,  # TODO: tính % sau khi có portfolio manager
                trades=0,
                balance=0,
            )
        finally:
            db.close()
    except Exception as e:
        logger.error(f"❌ Daily summary job error: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup và shutdown lifecycle."""
    # ── STARTUP ──
    logger.info("=" * 60)
    logger.info("🚀 Binance Bot v0.2.1 Starting...")
    logger.info("=" * 60)

    # 1. Validate config
    from src.config import Config, ConfigError
    try:
        Config.validate()
    except ConfigError as e:
        logger.error(str(e))
        # Không crash hoàn toàn — cho phép xem dashboard ngay cả khi thiếu key
        logger.warning("⚠️ Bot sẽ chạy ở degraded mode (thiếu API keys)")

    # 2. Init DB
    from src.db.models import init_db
    init_db()
    logger.info("✅ Database initialized")

    # 3. Setup scheduler
    setup_scheduler({})
    scheduler.start()
    logger.info("✅ Scheduler started")

    # 4. Initial health check
    try:
        from src.monitoring.health_check import get_health_checker
        checker = get_health_checker()
        checker.run_all_checks()
    except Exception as e:
        logger.warning(f"⚠️ Initial health check: {e}")

    # 5. Log feature flags
    flags = Config.get_feature_flags()
    logger.info(f"🚩 Feature flags: {flags}")
    logger.info(f"📊 Mode: {Config.BOT_MODE.upper()} | Balance: ${Config.PAPER_BALANCE_USDT:,.0f}")
    logger.info(f"🌐 Dashboard: http://localhost:{Config.PORT}")
    logger.info("=" * 60)

    # 6. Initial coin scan (background, không block startup)
    async def _initial_scan():
        await asyncio.sleep(5)  # Đợi server sẵn sàng
        try:
            from src.scanner.coin_scanner import get_scanner
            logger.info("🔍 Running initial coin scan...")
            scanner = get_scanner()
            await scanner.run_async()
        except Exception as e:
            logger.warning(f"⚠️ Initial scan failed: {e}")

    asyncio.create_task(_initial_scan())

    yield

    # ── SHUTDOWN ──
    logger.info("🛑 Shutting down...")
    scheduler.shutdown(wait=False)
    logger.info("✅ Shutdown complete")


def create_app() -> FastAPI:
    """Factory: tạo FastAPI app với tất cả routes."""
    app = FastAPI(
        title="Binance Bot",
        description="Bull Run Altcoin Rotation Bot",
        version="0.2.1",
        lifespan=lifespan,
    )

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # API Routes
    from src.api.routes.dashboard import router as dashboard_router
    from src.api.routes.scanner import router as scanner_router
    from src.api.routes.bot import router as bot_router

    app.include_router(dashboard_router)
    app.include_router(scanner_router)
    app.include_router(bot_router)

    # Serve static UI files
    ui_path = os.path.join(os.path.dirname(__file__), "ui")
    if os.path.exists(ui_path):
        app.mount("/static", StaticFiles(directory=ui_path), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_ui():
        index_path = os.path.join(ui_path, "index.html")
        if os.path.exists(index_path):
            return FileResponse(index_path)
        return {"message": "Binance Bot API running. UI not yet built."}

    return app


app = create_app()


if __name__ == "__main__":
    from src.config import Config

    # Ensure log directory exists
    os.makedirs("data/logs", exist_ok=True)

    uvicorn.run(
        "src.main:app",
        host=Config.HOST,
        port=Config.PORT,
        log_level=Config.LOG_LEVEL.lower(),
        reload=False,
    )
