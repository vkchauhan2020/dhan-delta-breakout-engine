"""Order placement and management via Dhan API."""

from __future__ import annotations

import logging
from typing import Optional

from dhanhq import DhanContext, Order

from .config import INDICES
from .models import Trade, TradeStatus, Side

log = logging.getLogger(__name__)


class OrderManager:
    """Handles order placement and exit orders."""

    def __init__(self, dhan_context: DhanContext, dry_run: bool = True) -> None:
        self._order = Order(dhan_context)
        self._dry_run = dry_run

    def place_buy(self, trade: Trade) -> Optional[str]:
        """Place a buy order. Returns order_id or None."""
        spec = INDICES[trade.index]
        exchange_segment = spec.fno_exchange_segment

        if self._dry_run:
            log.info("[DRY RUN] BUY %s %s qty=%d @ %.2f",
                     trade.index, trade.symbol, trade.quantity, trade.entry_price)
            return "DRY_RUN_ORDER"

        try:
            resp = self._order.place_order(
                security_id=str(trade.security_id),
                exchange_segment=exchange_segment,
                transaction_type="BUY",
                quantity=trade.quantity,
                order_type="LIMIT",
                product_type="INTRA",
                price=trade.entry_price,
                validity="IOC",
                tag=f"DELTA_{trade.index}",
            )
            order_id = resp.get("data", {}).get("orderId") or resp.get("orderId")
            if order_id:
                log.info("BUY order placed: %s %s orderId=%s", trade.index, trade.symbol, order_id)
                return str(order_id)
            else:
                log.error("BUY order failed: %s", resp)
                return None
        except Exception:
            log.exception("Order placement error for %s", trade.symbol)
            return None

    def place_exit(self, trade: Trade, exit_price: float) -> Optional[str]:
        """Place a sell order to exit position."""
        spec = INDICES[trade.index]
        exchange_segment = spec.fno_exchange_segment

        if self._dry_run:
            log.info("[DRY RUN] SELL %s %s qty=%d @ %.2f",
                     trade.index, trade.symbol, trade.quantity, exit_price)
            return "DRY_RUN_EXIT"

        try:
            resp = self._order.place_order(
                security_id=str(trade.security_id),
                exchange_segment=exchange_segment,
                transaction_type="SELL",
                quantity=trade.quantity,
                order_type="MARKET",
                product_type="INTRA",
                price=0,
                tag=f"DELTA_{trade.index}_EXIT",
            )
            order_id = resp.get("data", {}).get("orderId") or resp.get("orderId")
            if order_id:
                log.info("SELL order placed: %s %s orderId=%s", trade.index, trade.symbol, order_id)
                return str(order_id)
            else:
                log.error("SELL order failed: %s", resp)
                return None
        except Exception:
            log.exception("Exit order error for %s", trade.symbol)
            return None
