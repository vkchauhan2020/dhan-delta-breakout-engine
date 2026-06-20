"""Discord webhook notifications for trade events."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import aiohttp

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))

WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")


class DiscordNotifier:
    """Fire-and-forget Discord embeds via channel webhook."""

    def __init__(self, webhook_url: str = "") -> None:
        self._url = webhook_url or WEBHOOK_URL
        self._session: Optional[aiohttp.ClientSession] = None

    @property
    def enabled(self) -> bool:
        return bool(self._url)

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            resolver = aiohttp.resolver.ThreadedResolver()
            connector = aiohttp.TCPConnector(resolver=resolver)
            self._session = aiohttp.ClientSession(connector=connector)
        return self._session

    async def _send(self, payload: dict[str, Any]) -> None:
        if not self.enabled:
            log.debug("Discord webhook not configured — skipping")
            return
        try:
            session = await self._ensure_session()
            async with session.post(self._url, json=payload) as resp:
                if resp.status not in (200, 204):
                    body = await resp.text()
                    log.error("Discord webhook %d: %s", resp.status, body[:200])
        except Exception:
            log.exception("Discord send failed")

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    # ── Notification Methods ───────────────────────────────────────

    async def engine_started(self, indices: list[str], dry_run: bool) -> None:
        now = datetime.now(IST).strftime("%d-%b-%Y %H:%M:%S")
        embed = {
            "title": "🚀 Engine Started",
            "color": 0x2ECC71,
            "fields": [
                {"name": "Indices", "value": ", ".join(indices), "inline": True},
                {"name": "Mode", "value": "DRY RUN" if dry_run else "🔴 LIVE", "inline": True},
                {"name": "Time (IST)", "value": now, "inline": True},
            ],
        }
        await self._send({"embeds": [embed]})

    async def trade_entry(
        self,
        index: str,
        symbol: str,
        entry_price: float,
        stop_loss: float,
        quantity: int,
        delta: float,
        spot_price: float,
        risk: float,
    ) -> None:
        embed = {
            "title": f"📈 BUY — {index}",
            "color": 0x3498DB,
            "fields": [
                {"name": "Symbol", "value": symbol, "inline": True},
                {"name": "Entry", "value": f"₹{entry_price:.2f}", "inline": True},
                {"name": "Stop Loss", "value": f"₹{stop_loss:.2f}", "inline": True},
                {"name": "Quantity", "value": str(quantity), "inline": True},
                {"name": "Delta", "value": f"{delta:.4f}", "inline": True},
                {"name": "Spot", "value": f"{spot_price:.2f}", "inline": True},
                {"name": "Risk", "value": f"₹{risk:.2f}", "inline": True},
            ],
            "timestamp": datetime.now(IST).isoformat(),
        }
        await self._send({"embeds": [embed]})

    async def trade_exit(
        self,
        index: str,
        symbol: str,
        entry_price: float,
        exit_price: float,
        quantity: int,
        pnl: float,
        reason: str,
    ) -> None:
        color = 0x2ECC71 if pnl >= 0 else 0xE74C3C
        emoji = "✅" if pnl >= 0 else "❌"
        embed = {
            "title": f"{emoji} EXIT — {index}",
            "color": color,
            "fields": [
                {"name": "Symbol", "value": symbol, "inline": True},
                {"name": "Entry", "value": f"₹{entry_price:.2f}", "inline": True},
                {"name": "Exit", "value": f"₹{exit_price:.2f}", "inline": True},
                {"name": "Quantity", "value": str(quantity), "inline": True},
                {"name": "PnL", "value": f"₹{pnl:.2f}", "inline": True},
                {"name": "Reason", "value": reason, "inline": True},
            ],
            "timestamp": datetime.now(IST).isoformat(),
        }
        await self._send({"embeds": [embed]})

    async def daily_summary(
        self,
        trades: list[dict[str, Any]],
        total_pnl: float,
    ) -> None:
        if not trades:
            lines = ["No trades today."]
        else:
            lines = []
            for t in trades:
                emoji = "🟢" if t["pnl"] >= 0 else "🔴"
                lines.append(
                    f"{emoji} **{t['index']}** {t['symbol']}  "
                    f"₹{t['entry']:.2f}→₹{t['exit']:.2f}  "
                    f"PnL ₹{t['pnl']:.2f}  ({t['reason']})"
                )

        color = 0x2ECC71 if total_pnl >= 0 else 0xE74C3C
        embed = {
            "title": "📊 End of Day Summary",
            "color": color,
            "description": "\n".join(lines),
            "fields": [
                {"name": "Total PnL", "value": f"₹{total_pnl:.2f}", "inline": True},
                {"name": "Total Trades", "value": str(len(trades)), "inline": True},
            ],
            "timestamp": datetime.now(IST).isoformat(),
        }
        await self._send({"embeds": [embed]})
