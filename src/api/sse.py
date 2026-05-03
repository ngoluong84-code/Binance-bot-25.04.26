"""
api/sse.py — Server-Sent Events: real-time price + trade alerts.
"""
import asyncio
import json
import logging
from typing import AsyncGenerator

from fastapi import Request
from fastapi.responses import StreamingResponse

logger = logging.getLogger(__name__)

# Global event queue — tất cả SSE clients nhận cùng events
_event_queue: asyncio.Queue = asyncio.Queue(maxsize=500)


async def event_generator(request: Request) -> AsyncGenerator[str, None]:
    """Yield SSE events cho client."""
    # Send initial heartbeat
    yield f"data: {json.dumps({'type': 'connected', 'message': 'SSE connected'})}\n\n"

    while True:
        # Check nếu client disconnect
        if await request.is_disconnected():
            break

        try:
            # Wait for event (timeout để send heartbeat)
            event = await asyncio.wait_for(_event_queue.get(), timeout=30.0)
            yield f"data: {json.dumps(event)}\n\n"
        except asyncio.TimeoutError:
            # Heartbeat để giữ connection
            yield f"data: {json.dumps({'type': 'heartbeat'})}\n\n"
        except Exception as e:
            logger.error(f"❌ SSE generator error: {e}")
            break


def get_sse_response(request: Request) -> StreamingResponse:
    """Return SSE streaming response."""
    return StreamingResponse(
        event_generator(request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


def broadcast(event_type: str, data: dict) -> None:
    """Gửi event tới tất cả SSE clients."""
    event = {"type": event_type, **data}
    try:
        _event_queue.put_nowait(event)
    except asyncio.QueueFull:
        # Drop oldest event nếu queue đầy
        try:
            _event_queue.get_nowait()
            _event_queue.put_nowait(event)
        except Exception:
            pass


# Convenience functions cho các loại event
def broadcast_price(symbol: str, price: float, change_pct: float) -> None:
    broadcast("price", {"symbol": symbol, "price": price, "change_pct": change_pct})


def broadcast_trade(action: str, symbol: str, data: dict) -> None:
    broadcast("trade", {"action": action, "symbol": symbol, **data})


def broadcast_scanner(data: dict) -> None:
    broadcast("scanner", data)


def broadcast_portfolio(data: dict) -> None:
    broadcast("portfolio", data)


def broadcast_alert(level: str, message: str) -> None:
    broadcast("alert", {"level": level, "message": message})
