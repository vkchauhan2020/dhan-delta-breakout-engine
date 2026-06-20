"""Index definitions, lot sizes, timing, and risk parameters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time


# ── Index Definitions ──────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class IndexSpec:
    name: str
    spot_security_id: int
    spot_exchange_segment: str   # IDX_I for index quotes
    fno_exchange_segment: str    # NSE_FNO / BSE_FNO
    option_chain_segment: str    # for option chain API
    lot_size: int
    underlying_id: int           # underlying scrip id for option chain
    strike_interval: float = 100  # gap between strikes
    enabled: bool = True


INDICES: dict[str, IndexSpec] = {
    "BANKNIFTY": IndexSpec(
        name="BANKNIFTY",
        spot_security_id=25,
        spot_exchange_segment="IDX_I",
        fno_exchange_segment="NSE_FNO",
        option_chain_segment="NSE_FNO",
        lot_size=15,
        underlying_id=25,
        strike_interval=100,
        enabled=True,
    ),
    "NIFTY": IndexSpec(
        name="NIFTY",
        spot_security_id=13,
        spot_exchange_segment="IDX_I",
        fno_exchange_segment="NSE_FNO",
        option_chain_segment="NSE_FNO",
        lot_size=25,
        underlying_id=13,
        strike_interval=50,
        enabled=True,
    ),
    "FINNIFTY": IndexSpec(
        name="FINNIFTY",
        spot_security_id=27,
        spot_exchange_segment="IDX_I",
        fno_exchange_segment="NSE_FNO",
        option_chain_segment="NSE_FNO",
        lot_size=25,
        underlying_id=27,
        strike_interval=50,
        enabled=True,
    ),
    "SENSEX": IndexSpec(
        name="SENSEX",
        spot_security_id=1,
        spot_exchange_segment="IDX_I",
        fno_exchange_segment="BSE_FNO",
        option_chain_segment="BSE_FNO",
        lot_size=10,
        underlying_id=1,
        strike_interval=100,
        enabled=False,
    ),
    "BANKEX": IndexSpec(
        name="BANKEX",
        spot_security_id=12,
        spot_exchange_segment="IDX_I",
        fno_exchange_segment="BSE_FNO",
        option_chain_segment="BSE_FNO",
        lot_size=15,
        underlying_id=12,
        strike_interval=100,
        enabled=False,
    ),
}


# ── Timing ─────────────────────────────────────────────────────────

ENTRY_WINDOW_START = time(9, 15, 59)
ENTRY_WINDOW_END = time(9, 30, 0)
FORCE_EXIT_TIME = time(15, 20, 0)
DELTA_REFRESH_SECONDS = 60  # 1 minutes


# ── Delta Selection ────────────────────────────────────────────────

DELTA_MIN = 0.30
DELTA_MAX = 0.70
TARGET_DELTA = 0.50
STRIKE_RANGE = 7  # ±7 strikes around ATM for delta calculation


# ── Risk Parameters ───────────────────────────────────────────────

RISK_PER_TRADE = 5000.0
MAX_TRADES_PER_INDEX = 2
MAX_TOTAL_OPEN_TRADES = 3
MAX_DAILY_LOSS = 15000.0
