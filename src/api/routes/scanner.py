"""
api/routes/scanner.py — Scanner and watchlist API routes.
GET /api/scanner/top, /api/watchlist
"""
from datetime import datetime
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from src.db.models import get_db
from src.db import crud

router = APIRouter(prefix="/api", tags=["scanner"])


@router.get("/watchlist")
async def get_watchlist(db: Session = Depends(get_db)):
    """Trả về active watchlist coins."""
    coins = crud.get_active_watchlist(db)
    return {
        "coins": [c.to_dict() for c in coins],
        "count": len(coins),
        "timestamp": datetime.utcnow().isoformat(),
    }


@router.get("/scanner/latest")
async def get_latest_scan(db: Session = Depends(get_db)):
    """Kết quả scanner lần chạy gần nhất."""
    result = crud.get_latest_scan(db)
    if not result:
        return {"message": "Chưa có scan nào. Bot đang khởi động..."}
    return {
        "scan_time": result.scan_time.isoformat() if result.scan_time else None,
        "coins_scanned": result.coins_scanned,
        "coins_selected": result.coins_selected,
        "btc_dominance": result.btc_dominance,
        "market_regime": result.market_regime,
        "top_coins": result.top_coins,
        "notes": result.notes,
    }


@router.post("/scanner/run")
async def trigger_scan():
    """Trigger manual scanner run (dùng khi debug)."""
    try:
        from src.scanner.coin_scanner import get_scanner
        scanner = get_scanner()
        result = await scanner.run_async()
        return {"status": "ok", "message": f"Scanner chạy xong: {result} coins"}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/scanner/status")
async def scanner_status():
    """Scanner status + regime info."""
    try:
        from src.scanner.coin_scanner import get_scanner
        from src.scanner.market_regime import get_regime_detector
        scanner = get_scanner()
        regime = get_regime_detector().get_last()
        return {
            "scanner": scanner.get_status(),
            "regime": regime.to_dict() if regime else None,
        }
    except Exception as e:
        return {"error": str(e)}


@router.get("/scanner/regime")
async def get_market_regime():
    """Lấy market regime hiện tại (có thể fetch mới nếu cần)."""
    try:
        from src.scanner.market_regime import get_regime_detector
        detector = get_regime_detector()
        # Trả cached nếu có, không thì fetch mới
        last = detector.get_last()
        if last:
            return last.to_dict()
        # Fetch fresh
        regime = detector.detect()
        return regime.to_dict()
    except Exception as e:
        return {"error": str(e), "regime": "unknown"}


@router.get("/watchlist/sectors")
async def get_watchlist_sectors():
    """Watchlist phân nhóm theo sector."""
    try:
        from src.scanner.watchlist import get_watchlist_manager
        mgr = get_watchlist_manager()
        sector_counts = mgr.get_sector_counts()
        sector_coins = {
            sector: [c.to_dict() for c in coins]
            for sector, coins in mgr.get_coins_by_sector().items()
        }
        return {
            "sector_counts": sector_counts,
            "sector_coins": sector_coins,
            "timestamp": datetime.utcnow().isoformat(),
        }
    except Exception as e:
        return {"error": str(e)}
