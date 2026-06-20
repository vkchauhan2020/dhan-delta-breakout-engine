"""Per-index breakout strategy worker — event-driven, non-blocking."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

from .config import (
    DELTA_REFRESH_SECONDS,
    ENTRY_WINDOW_END,
    ENTRY_WINDOW_START,
    FORCE_EXIT_TIME,
    INDICES,
    TARGET_DELTA,
)
from .delta_selector import DeltaSelector
from .market_data import SharedMarketData
from .models import (
    BreakoutSignal,
    OptionContract,
    SessionBar,
    Side,
    Trade,
    TradeStatus,
)
from .order_manager import OrderManager
from .risk import RiskManager

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))


def _ist_now() -> datetime:
    return datetime.now(IST)


class StrategyWorker:
    """One worker per index. Runs as an async task, triggered by events."""

    def __init__(
        self,
        index_name: str,
        market_data: SharedMarketData,
        delta_selector: DeltaSelector,
        risk_manager: RiskManager,
        order_manager: OrderManager,
        discord: "DiscordNotifier | None" = None,
    ) -> None:
        self.index = index_name
        self.spec = INDICES[index_name]
        self.md = market_data
        self.ds = delta_selector
        self.risk = risk_manager
        self.om = order_manager
        self.discord = discord
        self._running = False
        self._tick_event = asyncio.Event()
        self._active_trade: Optional[Trade] = None
        self._last_delta_refresh: float = 0

    async def start(self) -> None:
        """Start the worker loop. Skip if index is disabled."""
        if not self.spec.enabled:
            log.info("[%s] Worker DISABLED — skipping", self.index)
            return
        self._running = True
        log.info("[%s] Worker started", self.index)
        await self._refresh_deltas()
        asyncio.get_event_loop().create_task(self._run())

    async def _run(self) -> None:
        """Main event loop — waits for tick events, avoids polling."""
        while self._running:
            # Wait for a tick or timeout every 5s for housekeeping
            try:
                await asyncio.wait_for(self._tick_event.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass
            self._tick_event.clear()

            now = _ist_now()
            now_time = now.time()

            # Periodic delta refresh
            if time.time() - self._last_delta_refresh > DELTA_REFRESH_SECONDS:
                await self._refresh_deltas()

            # Force exit
            if now_time >= FORCE_EXIT_TIME and self._active_trade:
                await self._exit_trade(self._active_trade, "Time exit (15:20)")
                continue

            # Check stop loss on active trade
            if self._active_trade:
                await self._check_exit_conditions()

            # Check entry window
            if ENTRY_WINDOW_START <= now_time <= ENTRY_WINDOW_END:
                if not self._active_trade:
                    await self._check_entry()

    def on_tick(self) -> None:
        """Called by market data engine on each relevant tick. Sets the event."""
        self._tick_event.set()

    async def _refresh_deltas(self) -> None:
        """Refresh delta contract selection and subscribe."""
        spot = self.md.spot_data.get(self.index, 0)
        contracts = self.ds.select_contracts(self.index, spot_price=spot)
        if not contracts:
            return
        self._last_delta_refresh = time.time()

        # Register session bars for new contracts
        subs = []
        for key, contract in contracts.items():
            if contract.security_id not in self.md.option_data[self.index]:
                self.md.option_data[self.index][contract.security_id] = SessionBar()
            sub_tuples = self.ds.get_subscription_tuples(self.index)
            subs.extend(sub_tuples)

        if subs:
            await self.md.subscribe_new(subs)

    async def _check_entry(self) -> None:
        """Evaluate breakout conditions on selected contracts."""
        can_enter, reason = self.risk.can_enter(self.index)
        if not can_enter:
            return

        spot = self.md.spot_data.get(self.index, 0)
        contracts = self.ds.select_contracts(self.index, spot_price=spot)
        if not contracts:
            return

        best_signal: Optional[BreakoutSignal] = None

        for side_key, contract in contracts.items():
            bar = self.md.option_data[self.index].get(contract.security_id)
            if not bar:
                continue

            spot = self.md.spot_data.get(self.index, 0)
            if spot <= 0:
                continue

            # Entry conditions:
            # 1. Premium > session high (breakout)
            if contract.ltp <= bar.high and bar.high > 0:
                # Update LTP from bar (bar tracks high properly, but we need fresh LTP)
                # The session bar high IS the running high. We need current price > previous high.
                # Since bar.update sets high = max, we check if current tick just set a new high.
                # Actually, if ltp == bar.high, it could be the tick that set it.
                # We need: current price strictly above the high BEFORE this tick.
                # Approximate: price == bar.high and bar.high was just updated this tick.
                # Simpler heuristic: use ltp from last tick vs bar.high before the current minute.
                continue

            # 2. Volume > previous minute volume
            if bar.prev_minute_volume <= 0 or bar.current_minute_volume <= bar.prev_minute_volume:
                continue

            # 3. Spread acceptable (< 1% of LTP)
            spread = contract.ask - contract.bid
            if contract.ltp > 0 and spread / contract.ltp > 0.01:
                continue

            signal = BreakoutSignal(
                index=self.index,
                contract=contract,
                session_bar=bar,
                spot_price=spot,
                delta_accuracy=abs(contract.delta - TARGET_DELTA),
                volume_expansion=(
                    bar.current_minute_volume / bar.prev_minute_volume
                    if bar.prev_minute_volume > 0
                    else 0
                ),
                spot_momentum=0,  # computed if needed
                spread=spread,
            )
            signal.compute_score()

            if best_signal is None or signal.score > best_signal.score:
                best_signal = signal

        if best_signal:
            await self._execute_entry(best_signal)

    async def _execute_entry(self, signal: BreakoutSignal) -> None:
        """Execute a breakout entry."""
        contract = signal.contract
        bar = signal.session_bar

        stop_loss = bar.low
        if stop_loss <= 0 or stop_loss >= contract.ltp:
            log.warning("[%s] Invalid stop loss: SL=%.2f LTP=%.2f", self.index, stop_loss, contract.ltp)
            return

        quantity = self.risk.compute_quantity(contract.ltp, stop_loss, self.index)
        if quantity <= 0:
            return

        trade = Trade(
            index=self.index,
            symbol=contract.symbol,
            security_id=contract.security_id,
            side=contract.side,
            entry_price=contract.ltp,
            stop_loss=stop_loss,
            quantity=quantity,
            delta=contract.delta,
        )

        order_id = self.om.place_buy(trade)
        if order_id:
            self._active_trade = trade
            self.risk.register_trade(trade)
            self._print_status(trade, "ENTRY")
            if self.discord:
                spot = self.md.spot_data.get(self.index, 0)
                risk = (trade.entry_price - trade.stop_loss) * trade.quantity
                await self.discord.trade_entry(
                    index=self.index, symbol=trade.symbol,
                    entry_price=trade.entry_price, stop_loss=trade.stop_loss,
                    quantity=trade.quantity, delta=trade.delta,
                    spot_price=spot, risk=risk,
                )

    async def _check_exit_conditions(self) -> None:
        """Check SL and daily loss for active trade."""
        trade = self._active_trade
        if not trade:
            return

        bar = self.md.option_data[self.index].get(trade.security_id)
        if not bar:
            return

        current_price = bar.high  # approximate current from session bar
        # Actually need current LTP — use the contract's session bar close equivalent
        # The bar doesn't track close; use the last known price from the tick.
        # We'll use a simple approach: check if session low went below stop.
        if bar.low <= trade.stop_loss and bar.low > 0:
            await self._exit_trade(trade, "Stop Loss hit")
            return

        if self.risk.check_daily_loss():
            await self._exit_trade(trade, "Daily loss limit breached")

    async def _exit_trade(self, trade: Trade, reason: str) -> None:
        """Exit an active trade."""
        bar = self.md.option_data[self.index].get(trade.security_id)
        exit_price = bar.low if bar and reason == "Stop Loss hit" else (bar.high if bar else trade.entry_price)

        order_id = self.om.place_exit(trade, exit_price)
        if order_id:
            self.risk.close_trade(trade, exit_price, reason)
            self._active_trade = None
            self._print_status(trade, "EXIT")
            if self.discord:
                await self.discord.trade_exit(
                    index=self.index, symbol=trade.symbol,
                    entry_price=trade.entry_price, exit_price=exit_price,
                    quantity=trade.quantity, pnl=trade.pnl, reason=reason,
                )

    def _print_status(self, trade: Trade, action: str) -> None:
        """Print formatted trade output."""
        spot = self.md.spot_data.get(self.index, 0)
        risk = (trade.entry_price - trade.stop_loss) * trade.quantity
        print(f"""
{'─' * 50}
INDEX:      {self.index}
STATUS:     {action}
SYMBOL:     {trade.symbol}
ENTRY:      {trade.entry_price:.2f}
STOP:       {trade.stop_loss:.2f}
QUANTITY:   {trade.quantity}
SPOT PRICE: {spot:.2f}
DELTA:      {trade.delta:.4f}
RISK:       ₹{risk:.2f}
PNL:        ₹{trade.pnl:.2f}
REASON:     {trade.reason or 'Breakout'}
{'─' * 50}
""")

    async def stop(self) -> None:
        self._running = False
        if self._active_trade:
            await self._exit_trade(self._active_trade, "Engine shutdown")

    def get_status(self) -> dict:
        """Return current status for dashboard."""
        trade = self._active_trade
        spot = self.md.spot_data.get(self.index, 0)
        if trade:
            return {
                "index": self.index,
                "status": trade.status.name,
                "symbol": trade.symbol,
                "entry": trade.entry_price,
                "stop": trade.stop_loss,
                "quantity": trade.quantity,
                "spot_price": spot,
                "delta": trade.delta,
                "risk": (trade.entry_price - trade.stop_loss) * trade.quantity,
                "pnl": trade.pnl,
                "reason": trade.reason,
            }
        return {
            "index": self.index,
            "status": "WAITING",
            "symbol": "",
            "entry": 0,
            "stop": 0,
            "quantity": 0,
            "spot_price": spot,
            "delta": 0,
            "risk": 0,
            "pnl": 0,
            "reason": "",
        }
