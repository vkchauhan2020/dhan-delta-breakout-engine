"""Main orchestrator: wires market data, selectors, workers, and risk together."""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from datetime import datetime, timezone, timedelta
from typing import Any
from .models import TradeStatus

from dhanhq import DhanContext

from .config import FORCE_EXIT_TIME, INDICES
from .delta_selector import DeltaSelector
from .discord import DiscordNotifier
from .market_data import SharedMarketData
from .order_manager import OrderManager
from .risk import RiskManager
from .worker import IST, StrategyWorker

log = logging.getLogger(__name__)


class TradingEngine:
    """Multi-index delta breakout engine.

    - Single WebSocket via SharedMarketData
    - Parallel strategy workers (one per index)
    - Event-driven: workers wake on ticks, not polling
    - Shared risk manager enforces daily limits
    """

    def __init__(self, client_id: str, access_token: str, dry_run: bool = True) -> None:
        self.ctx = DhanContext(client_id, access_token)
        self.md = SharedMarketData(self.ctx)
        self.ds = DeltaSelector(self.ctx)
        self.risk = RiskManager()
        self.om = OrderManager(self.ctx, dry_run=dry_run)
        self.discord = DiscordNotifier()
        self.workers: dict[str, StrategyWorker] = {}
        self._running = False

    def _create_workers(self) -> None:
        for name in INDICES:
            worker = StrategyWorker(
                index_name=name,
                market_data=self.md,
                delta_selector=self.ds,
                risk_manager=self.risk,
                order_manager=self.om,
                discord=self.discord,
            )
            self.workers[name] = worker

    def _on_tick(self, data: dict[str, Any]) -> None:
        """Route tick events to relevant workers."""
        sec_id = data.get("security_id") or data.get("SecurityId")
        if sec_id is None:
            return

        # Spot tick → wake that index's worker
        for name, spec in INDICES.items():
            if sec_id == spec.spot_security_id:
                w = self.workers.get(name)
                if w:
                    w.on_tick()
                return

        # Option tick → find which index owns it
        for name, contracts in self.md.option_data.items():
            if sec_id in contracts:
                w = self.workers.get(name)
                if w:
                    w.on_tick()
                return

    async def start(self) -> None:
        """Initialize and start the engine."""
        enabled = [n for n, s in INDICES.items() if s.enabled]
        log.info("═" * 60)
        log.info("  MULTI-INDEX DELTA BREAKOUT ENGINE")
        log.info("  Indices: %s", ", ".join(enabled))
        log.info("  Dry Run: %s", self.om._dry_run)
        log.info("═" * 60)

        await self.discord.engine_started(enabled, self.om._dry_run)

        self._create_workers()
        self.md.register_callback(self._on_tick)

        # Start market data WebSocket
        await self.md.start()

        # Start all workers in parallel
        self._running = True
        await asyncio.gather(*(w.start() for w in self.workers.values()))

        # Dashboard refresh loop
        asyncio.get_event_loop().create_task(self._dashboard_loop())

        # Wait until shutdown
        try:
            while self._running:
                await asyncio.sleep(1)
                now = datetime.now(IST).time()
                if now >= FORCE_EXIT_TIME:
                    # Give workers a moment to exit, then wind down
                    await asyncio.sleep(5)
                    if all(w._active_trade is None for w in self.workers.values()):
                        log.info("All positions flat after force exit time. Shutting down.")
                        break
        except asyncio.CancelledError:
            pass

        await self.stop()

    async def stop(self) -> None:
        self._running = False
        log.info("Shutting down workers...")
        await asyncio.gather(*(w.stop() for w in self.workers.values()))
        await self.md.stop()
        await self._send_summary()
        self._print_summary()
        await self.discord.close()

    async def _dashboard_loop(self) -> None:
        """Print status dashboard every 30 seconds."""
        while self._running:
            await asyncio.sleep(30)
            self._print_dashboard()

    def _print_dashboard(self) -> None:
        now = datetime.now(IST).strftime("%H:%M:%S")
        lines = [
            f"\n{'═' * 60}",
            f"  DASHBOARD  {now}  PnL: ₹{self.risk.realized_pnl:.2f}  Open: {self.risk.open_count}",
            f"{'═' * 60}",
        ]
        for w in self.workers.values():
            s = w.get_status()
            line = (
                f"  {s['index']:<12} {s['status']:<8} "
                f"Spot={s['spot_price']:>10.2f}  "
            )
            if s['status'] != 'WAITING':
                line += (
                    f"Sym={s['symbol']}  Entry={s['entry']:.2f}  "
                    f"SL={s['stop']:.2f}  Qty={s['quantity']}  "
                    f"Δ={s['delta']:.2f}  PnL=₹{s['pnl']:.2f}"
                )
            lines.append(line)
        lines.append(f"{'═' * 60}")
        print("\n".join(lines))

    def _print_summary(self) -> None:
        print(f"\n{'═' * 60}")
        print("  END OF DAY SUMMARY")
        print(f"{'═' * 60}")
        total_pnl = 0
        for t in self.risk.trades:
            total_pnl += t.pnl
            print(
                f"  {t.index:<12} {t.symbol:<25} "
                f"{'BUY' if t.status == TradeStatus.BUY else 'EXIT':<5} "
                f"Entry={t.entry_price:.2f}  Exit={t.exit_price:.2f}  "
                f"PnL=₹{t.pnl:.2f}  {t.reason}"
            )
        print(f"\n  Total PnL: ₹{total_pnl:.2f}")
        print(f"  Total Trades: {len(self.risk.trades)}")
        print(f"{'═' * 60}")

    async def _send_summary(self) -> None:
        trades = [
            {
                "index": t.index,
                "symbol": t.symbol,
                "entry": t.entry_price,
                "exit": t.exit_price,
                "pnl": t.pnl,
                "reason": t.reason,
            }
            for t in self.risk.trades
        ]
        total_pnl = sum(t.pnl for t in self.risk.trades)
        await self.discord.daily_summary(trades, total_pnl)

