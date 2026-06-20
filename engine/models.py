"""Core data structures for market data, trades, and session state."""

from __future__ import annotations

import time as _time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


class TradeStatus(Enum):
    WAITING = auto()
    BUY = auto()
    EXIT = auto()


class Side(Enum):
    CALL = "CE"
    PUT = "PE"


@dataclass(slots=True)
class OptionContract:
    """A selected option contract with Greeks."""
    security_id: int
    symbol: str
    strike: float
    side: Side
    delta: float
    ltp: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    volume: int = 0
    oi: int = 0


@dataclass(slots=True)
class MinuteCandle:
    """One-minute OHLCV bar built from ticks."""
    timestamp: float
    open: float
    high: float
    low: float
    close: float
    volume: int

    def update(self, price: float, vol: int) -> None:
        if price > self.high:
            self.high = price
        if price < self.low:
            self.low = price
        self.close = price
        self.volume += vol


@dataclass(slots=True)
class SessionBar:
    """Tracks session high/low for an option premium."""
    high: float = 0.0
    low: float = float("inf")
    prev_minute_volume: int = 0
    current_minute_volume: int = 0
    last_minute_ts: int = 0  # minute boundary epoch

    def update(self, price: float, volume: int, now_minute: int) -> None:
        if price > self.high:
            self.high = price
        if price < self.low:
            self.low = price
        if now_minute != self.last_minute_ts:
            self.prev_minute_volume = self.current_minute_volume
            self.current_minute_volume = volume
            self.last_minute_ts = now_minute
        else:
            self.current_minute_volume += volume


@dataclass(slots=True)
class Trade:
    """An active or closed trade."""
    index: str
    symbol: str
    security_id: int
    side: Side
    entry_price: float
    stop_loss: float
    quantity: int
    delta: float
    status: TradeStatus = TradeStatus.BUY
    pnl: float = 0.0
    exit_price: float = 0.0
    entry_time: float = field(default_factory=_time.time)
    exit_time: float = 0.0
    reason: str = ""


@dataclass(slots=True)
class BreakoutSignal:
    """Candidate signal ranked for execution."""
    index: str
    contract: OptionContract
    session_bar: SessionBar
    spot_price: float
    delta_accuracy: float   # abs(delta - TARGET)
    volume_expansion: float # current_vol / prev_vol
    spot_momentum: float    # spot price change %
    spread: float           # ask - bid
    score: float = 0.0

    def compute_score(self) -> float:
        """Higher = better. Rank by delta accuracy (inverted), volume, momentum, spread (inverted)."""
        self.score = (
            (1.0 - self.delta_accuracy) * 40
            + min(self.volume_expansion, 10.0) * 3
            + min(abs(self.spot_momentum), 5.0) * 2
            + max(0, 1.0 - self.spread / max(self.contract.ltp, 0.01)) * 15
        )
        return self.score
