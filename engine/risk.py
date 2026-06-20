"""Daily risk limits and position sizing."""

from __future__ import annotations

import logging
import math
from collections import defaultdict

from .config import (
    INDICES,
    MAX_DAILY_LOSS,
    MAX_TOTAL_OPEN_TRADES,
    MAX_TRADES_PER_INDEX,
    RISK_PER_TRADE,
)
from .models import Trade, TradeStatus

log = logging.getLogger(__name__)


class RiskManager:
    """Enforces daily risk limits and computes position sizes."""

    def __init__(self) -> None:
        self.trades: list[Trade] = []
        self._trade_count: dict[str, int] = defaultdict(int)
        self._disabled = False

    @property
    def realized_pnl(self) -> float:
        return sum(t.pnl for t in self.trades if t.status == TradeStatus.EXIT)

    @property
    def open_trades(self) -> list[Trade]:
        return [t for t in self.trades if t.status == TradeStatus.BUY]

    @property
    def open_count(self) -> int:
        return len(self.open_trades)

    def can_enter(self, index_name: str) -> tuple[bool, str]:
        """Check if a new entry is allowed."""
        if self._disabled:
            return False, "Trading disabled (daily loss limit)"

        if self._trade_count[index_name] >= MAX_TRADES_PER_INDEX:
            return False, f"Max trades ({MAX_TRADES_PER_INDEX}) reached for {index_name}"

        if self.open_count >= MAX_TOTAL_OPEN_TRADES:
            return False, f"Max open trades ({MAX_TOTAL_OPEN_TRADES}) reached"

        # Check if there's an active trade on this index
        for t in self.open_trades:
            if t.index == index_name:
                return False, f"Active trade exists for {index_name}"

        if self.realized_pnl <= -MAX_DAILY_LOSS:
            self._disabled = True
            return False, f"Daily loss limit (₹{MAX_DAILY_LOSS}) breached"

        return True, ""

    def compute_quantity(self, entry_price: float, stop_loss: float, index_name: str) -> int:
        """Compute lot-aligned quantity based on risk per trade."""
        risk_per_unit = entry_price - stop_loss
        if risk_per_unit <= 0:
            return 0
        raw_qty = RISK_PER_TRADE / risk_per_unit
        lot_size = INDICES[index_name].lot_size
        lots = max(1, math.floor(raw_qty / lot_size))
        return lots * lot_size

    def register_trade(self, trade: Trade) -> None:
        self.trades.append(trade)
        self._trade_count[trade.index] += 1
        log.info("Trade registered: %s %s qty=%d @ %.2f SL=%.2f",
                 trade.index, trade.symbol, trade.quantity, trade.entry_price, trade.stop_loss)

    def close_trade(self, trade: Trade, exit_price: float, reason: str) -> None:
        trade.exit_price = exit_price
        trade.pnl = (exit_price - trade.entry_price) * trade.quantity
        trade.status = TradeStatus.EXIT
        trade.reason = reason
        log.info("Trade closed: %s %s PnL=%.2f reason=%s",
                 trade.index, trade.symbol, trade.pnl, reason)

        if self.realized_pnl <= -MAX_DAILY_LOSS:
            self._disabled = True
            log.warning("Daily loss limit breached. Disabling new entries.")

    def check_daily_loss(self) -> bool:
        """Return True if daily loss limit breached."""
        return self.realized_pnl <= -MAX_DAILY_LOSS
