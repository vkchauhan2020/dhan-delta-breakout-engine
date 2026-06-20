"""Delta-based option contract selection using Dhan Option Chain API."""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from dhanhq import DhanContext, OptionChain

from .config import (
    DELTA_MAX,
    DELTA_MIN,
    DELTA_REFRESH_SECONDS,
    ENTRY_WINDOW_END,
    INDICES,
    STRIKE_RANGE,
    TARGET_DELTA,
    IndexSpec,
)
from .models import OptionContract, Side

log = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))



class DeltaSelector:
    """Selects option contracts closest to target delta for each index.

    Refreshes every DELTA_REFRESH_SECONDS. Avoids recalculating on every tick.
    """

    def __init__(self, dhan_context: DhanContext) -> None:
        self._oc = OptionChain(dhan_context)
        self._last_refresh: dict[str, float] = {}
        self._selected: dict[str, dict[str, OptionContract]] = {}  # index -> {CE: ..., PE: ...}
        self._expiry_cache: dict[str, str] = {}  # index -> nearest expiry

    def _get_nearest_expiry(self, spec: IndexSpec) -> Optional[str]:
        """Fetch and cache nearest expiry for an index."""
        cached = self._expiry_cache.get(spec.name)
        if cached:
            return cached
        try:
            resp = self._oc.expiry_list(spec.underlying_id, spec.option_chain_segment)
            if resp.get("status") != "success":
                log.error("Expiry list failed for %s: %s", spec.name, resp)
                return None
            dates = resp.get("data", [])
            if not dates:
                return None
            # Dates come as 'YYYY-MM-DD'; pick nearest future
            today = datetime.now().strftime("%Y-%m-%d")
            future = [d for d in dates if d >= today]
            if not future:
                return None
            nearest = min(future)
            self._expiry_cache[spec.name] = nearest
            return nearest
        except Exception:
            log.exception("Failed to get expiry for %s", spec.name)
            return None

    def select_contracts(self, index_name: str, spot_price: float = 0) -> Optional[dict[str, OptionContract]]:
        """Select CE and PE contracts closest to TARGET_DELTA.

        Only runs before ENTRY_WINDOW_END. Filters to ±STRIKE_RANGE strikes around ATM.
        Returns cached result if within refresh interval or past entry window.
        """
        # Stop refreshing after entry window closes
        now_time = datetime.now(IST).time()
        if now_time > ENTRY_WINDOW_END and index_name in self._selected:
            return self._selected[index_name]

        now = time.time()
        last = self._last_refresh.get(index_name, 0)
        if now - last < DELTA_REFRESH_SECONDS and index_name in self._selected:
            return self._selected[index_name]

        spec = INDICES[index_name]
        expiry = self._get_nearest_expiry(spec)
        if not expiry:
            log.warning("No expiry found for %s", index_name)
            return self._selected.get(index_name)

        try:
            resp = self._oc.option_chain(spec.underlying_id, spec.option_chain_segment, expiry)
        except Exception:
            log.exception("Option chain fetch failed for %s", index_name)
            return self._selected.get(index_name)

        if resp.get("status") != "success":
            log.error("Option chain error for %s: %s", index_name, resp)
            return self._selected.get(index_name)

        chain = resp.get("data", [])

        # ── Filter ±7 strikes around ATM ──
        spec = INDICES[index_name]
        atm_strike = self._compute_atm(spot_price, spec.strike_interval) if spot_price > 0 else 0
        if atm_strike > 0:
            lo = atm_strike - STRIKE_RANGE * spec.strike_interval
            hi = atm_strike + STRIKE_RANGE * spec.strike_interval
            chain = [
                s for s in chain
                if lo <= float(s.get("strike_price") or s.get("strikePrice") or s.get("StrikePrice", 0)) <= hi
            ]

        best_ce: Optional[OptionContract] = None
        best_pe: Optional[OptionContract] = None
        best_ce_dist = float("inf")
        best_pe_dist = float("inf")

        for strike_data in chain:
            # Each strike_data has CE and PE entries with Greeks
            for side_key, side_enum in [("ce", Side.CALL), ("pe", Side.PUT)]:
                entry = strike_data.get(side_key) or strike_data.get(side_key.upper())
                if not entry:
                    continue
                delta = abs(entry.get("delta", 0) or entry.get("Greeks", {}).get("delta", 0))
                if delta < DELTA_MIN or delta > DELTA_MAX:
                    continue

                sec_id = entry.get("security_id") or entry.get("securityId") or entry.get("SecurityId", 0)
                symbol = entry.get("symbol") or entry.get("tradingSymbol") or entry.get("Symbol", "")
                strike = float(entry.get("strike_price") or entry.get("strikePrice") or entry.get("StrikePrice", 0))
                ltp = float(entry.get("ltp") or entry.get("LTP", 0))
                bid = float(entry.get("best_bid") or entry.get("BestBid", 0))
                ask = float(entry.get("best_ask") or entry.get("BestAsk", 0))
                vol = int(entry.get("volume") or entry.get("Volume", 0))
                oi = int(entry.get("oi") or entry.get("OI", 0))

                contract = OptionContract(
                    security_id=int(sec_id),
                    symbol=str(symbol),
                    strike=strike,
                    side=side_enum,
                    delta=delta,
                    ltp=ltp,
                    bid=bid,
                    ask=ask,
                    volume=vol,
                    oi=oi,
                )
                dist = abs(delta - TARGET_DELTA)
                if side_enum == Side.CALL and dist < best_ce_dist:
                    best_ce = contract
                    best_ce_dist = dist
                elif side_enum == Side.PUT and dist < best_pe_dist:
                    best_pe = contract
                    best_pe_dist = dist

        result: dict[str, OptionContract] = {}
        if best_ce:
            result["CE"] = best_ce
        if best_pe:
            result["PE"] = best_pe

        if result:
            self._selected[index_name] = result
            self._last_refresh[index_name] = now
            log.info(
                "%s delta selection: CE=%s(Δ%.2f) PE=%s(Δ%.2f)",
                index_name,
                best_ce.symbol if best_ce else "-",
                best_ce.delta if best_ce else 0,
                best_pe.symbol if best_pe else "-",
                best_pe.delta if best_pe else 0,
            )
        else:
            log.warning("No contracts in delta range for %s", index_name)

        return result or self._selected.get(index_name)

    def get_subscription_tuples(self, index_name: str) -> list[tuple[int, int, int]]:
        """Return MarketFeed subscription tuples for selected contracts."""
        from .market_data import _SEG_MAP
        from dhanhq.marketfeed import MarketFeed as MF

        contracts = self._selected.get(index_name, {})
        spec = INDICES[index_name]
        seg = _SEG_MAP.get(spec.fno_exchange_segment)
        if seg is None:
            return []
        return [(seg, c.security_id, MF.Quote) for c in contracts.values()]

    def invalidate_expiry_cache(self) -> None:
        """Clear expiry cache (call at day start)."""
        self._expiry_cache.clear()

    @staticmethod
    def _compute_atm(spot: float, interval: float) -> float:
        """Round spot to nearest strike interval."""
        return round(spot / interval) * interval
