"""Single WebSocket market data engine feeding all strategy workers."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from typing import Any, Callable, Optional

from dhanhq import DhanContext
from dhanhq.marketfeed import MarketFeed

from .config import INDICES, IndexSpec
from .models import SessionBar

log = logging.getLogger(__name__)

# Exchange segment codes for MarketFeed tuples
_SEG_MAP = {
    "IDX_I": MarketFeed.IDX,
    "NSE_FNO": MarketFeed.NSE_FNO,
    "BSE_FNO": MarketFeed.BSE_FNO,
    "NSE_EQ": MarketFeed.NSE,
    "BSE_EQ": MarketFeed.BSE,
}


class SharedMarketData:
    """Centralized tick store consumed by all strategy workers.

    spot_data[index_name] = latest spot price
    option_data[index_name][security_id] = SessionBar
    """

    def __init__(self, dhan_context: DhanContext) -> None:
        self.dhan_context = dhan_context
        self._feed: Optional[MarketFeed] = None
        self.spot_data: dict[str, float] = {}
        self.option_data: dict[str, dict[int, SessionBar]] = defaultdict(dict)
        self._subscribed_instruments: list[tuple[int, int, int]] = []
        self._tick_callbacks: list[Callable[[dict[str, Any]], None]] = []
        self._running = False

    def register_callback(self, cb: Callable[[dict[str, Any]], None]) -> None:
        self._tick_callbacks.append(cb)

    def build_spot_subscriptions(self) -> list[tuple[int, int, int]]:
        """Build subscription tuples for all index spot prices."""
        subs = []
        for spec in INDICES.values():
            if not spec.enabled:
                continue
            seg = _SEG_MAP.get(spec.spot_exchange_segment)
            if seg is not None:
                subs.append((seg, spec.spot_security_id, MarketFeed.Quote))
        return subs

    def add_option_subscriptions(self, instruments: list[tuple[int, int, int]]) -> None:
        """Add option instruments to subscription list (called after delta selection)."""
        self._subscribed_instruments.extend(instruments)

    async def start(self) -> None:
        """Connect WebSocket and begin receiving ticks."""
        spots = self.build_spot_subscriptions()
        all_instruments = spots + self._subscribed_instruments
        if not all_instruments:
            log.warning("No instruments to subscribe")
            return

        self._feed = MarketFeed(
            self.dhan_context,
            instruments=all_instruments,
            version="v2",
        )
        self._running = True
        log.info("Connecting WebSocket with %d instruments", len(all_instruments))
        await self._feed.connect()
        asyncio.get_event_loop().create_task(self._recv_loop())

    async def _recv_loop(self) -> None:
        """Receive ticks and dispatch to callbacks."""
        while self._running:
            try:
                data = await self._feed.get_instrument_data()
                if data:
                    self._process_tick(data)
            except Exception:
                log.exception("Tick recv error, reconnecting in 1s")
                await asyncio.sleep(1)
                try:
                    await self._feed.connect()
                except Exception:
                    log.exception("Reconnect failed")

    def _process_tick(self, data: dict[str, Any]) -> None:
        """Route tick to spot_data or option_data and fire callbacks."""
        sec_id = data.get("security_id") or data.get("SecurityId")
        ltp = data.get("LTP") or data.get("ltp", 0)
        volume = data.get("volume") or data.get("Volume", 0)
        if sec_id is None or not ltp:
            return

        now_minute = int(time.time()) // 60

        # Check if this is a spot index tick
        for name, spec in INDICES.items():
            if sec_id == spec.spot_security_id:
                self.spot_data[name] = float(ltp)
                break

        # Check if this is an option tick
        for idx_name, contracts in self.option_data.items():
            if sec_id in contracts:
                bar = contracts[sec_id]
                bar.update(float(ltp), int(volume), now_minute)
                break

        for cb in self._tick_callbacks:
            try:
                cb(data)
            except Exception:
                log.exception("Tick callback error")

    async def subscribe_new(self, instruments: list[tuple[int, int, int]]) -> None:
        """Subscribe additional instruments on the live connection."""
        if not instruments:
            return
        self._subscribed_instruments.extend(instruments)
        if self._feed and self._feed.ws:
            try:
                old_instruments = self._feed.instruments
                self._feed.instruments = instruments
                await self._feed.subscribe_instruments()
                self._feed.instruments = old_instruments + instruments
            except Exception:
                log.exception("Failed to subscribe new instruments")

    async def stop(self) -> None:
        self._running = False
        if self._feed:
            try:
                await self._feed.disconnect()
            except Exception:
                pass
