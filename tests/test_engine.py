"""Unit tests for core engine logic — no broker credentials needed."""

from __future__ import annotations

import pytest

from engine.config import INDICES, RISK_PER_TRADE, MAX_TRADES_PER_INDEX, MAX_DAILY_LOSS
from engine.models import (
    BreakoutSignal,
    OptionContract,
    SessionBar,
    Side,
    Trade,
    TradeStatus,
)
from engine.risk import RiskManager


# ── Risk Manager ───────────────────────────────────────────────────


class TestRiskManager:
    def test_can_enter_initially(self):
        rm = RiskManager()
        ok, reason = rm.can_enter("BANKNIFTY")
        assert ok
        assert reason == ""

    def test_blocks_after_max_trades_per_index(self):
        rm = RiskManager()
        for i in range(MAX_TRADES_PER_INDEX):
            t = Trade(
                index="NIFTY", symbol=f"S{i}", security_id=i,
                side=Side.CALL, entry_price=100, stop_loss=90,
                quantity=25, delta=0.45,
            )
            rm.register_trade(t)
            rm.close_trade(t, 105, "test")
        ok, reason = rm.can_enter("NIFTY")
        assert not ok
        assert "Max trades" in reason

    def test_blocks_on_active_trade_same_index(self):
        rm = RiskManager()
        t = Trade(
            index="BANKNIFTY", symbol="BN", security_id=1,
            side=Side.CALL, entry_price=100, stop_loss=90,
            quantity=15, delta=0.5,
        )
        rm.register_trade(t)
        ok, reason = rm.can_enter("BANKNIFTY")
        assert not ok
        assert "Active trade" in reason

    def test_allows_different_index(self):
        rm = RiskManager()
        t = Trade(
            index="BANKNIFTY", symbol="BN", security_id=1,
            side=Side.CALL, entry_price=100, stop_loss=90,
            quantity=15, delta=0.5,
        )
        rm.register_trade(t)
        ok, _ = rm.can_enter("NIFTY")
        assert ok

    def test_daily_loss_limit(self):
        rm = RiskManager()
        t = Trade(
            index="BANKNIFTY", symbol="BN", security_id=1,
            side=Side.CALL, entry_price=100, stop_loss=90,
            quantity=150, delta=0.5,
        )
        rm.register_trade(t)
        # Close with massive loss
        rm.close_trade(t, 0, "stop loss")  # PnL = (0 - 100) * 150 = -15000
        assert rm.check_daily_loss()
        ok, reason = rm.can_enter("NIFTY")
        assert not ok
        assert "loss limit" in reason.lower() or "disabled" in reason.lower()

    def test_compute_quantity_rounds_to_lots(self):
        rm = RiskManager()
        # BANKNIFTY lot = 15, risk_per_trade = 5000
        # entry=200, sl=180 → risk/unit = 20 → raw_qty = 250 → 250/15 = 16.67 → 16 lots → 240
        qty = rm.compute_quantity(200, 180, "BANKNIFTY")
        assert qty % INDICES["BANKNIFTY"].lot_size == 0
        assert qty == 16 * 15  # 240

    def test_compute_quantity_minimum_one_lot(self):
        rm = RiskManager()
        # Very high risk per unit → less than 1 lot → clamped to 1
        qty = rm.compute_quantity(5000, 1, "NIFTY")
        assert qty == INDICES["NIFTY"].lot_size  # 25


# ── Session Bar ────────────────────────────────────────────────────


class TestSessionBar:
    def test_tracks_high_low(self):
        bar = SessionBar()
        bar.update(100, 10, 1)
        bar.update(110, 20, 1)
        bar.update(95, 15, 1)
        assert bar.high == 110
        assert bar.low == 95

    def test_minute_volume_rollover(self):
        bar = SessionBar()
        bar.update(100, 50, 1)
        bar.update(101, 30, 1)  # same minute
        assert bar.current_minute_volume == 80
        assert bar.prev_minute_volume == 0

        bar.update(102, 40, 2)  # new minute
        assert bar.prev_minute_volume == 80
        assert bar.current_minute_volume == 40


# ── Breakout Signal Ranking ────────────────────────────────────────


class TestBreakoutSignal:
    def _make_signal(self, delta: float, vol_exp: float, spread_pct: float) -> BreakoutSignal:
        contract = OptionContract(
            security_id=1, symbol="X", strike=50000,
            side=Side.CALL, delta=delta, ltp=100, bid=100 - spread_pct, ask=100 + spread_pct,
        )
        return BreakoutSignal(
            index="BANKNIFTY", contract=contract,
            session_bar=SessionBar(), spot_price=50000,
            delta_accuracy=abs(delta - 0.50),
            volume_expansion=vol_exp,
            spot_momentum=1.0, spread=2 * spread_pct,
        )

    def test_higher_delta_accuracy_wins(self):
        s1 = self._make_signal(delta=0.48, vol_exp=2, spread_pct=0.5)
        s2 = self._make_signal(delta=0.30, vol_exp=2, spread_pct=0.5)
        s1.compute_score()
        s2.compute_score()
        assert s1.score > s2.score  # 0.48 closer to target 0.50

    def test_higher_volume_expansion_wins(self):
        s1 = self._make_signal(delta=0.45, vol_exp=5, spread_pct=0.5)
        s2 = self._make_signal(delta=0.45, vol_exp=1, spread_pct=0.5)
        s1.compute_score()
        s2.compute_score()
        assert s1.score > s2.score


# ── Config Sanity ──────────────────────────────────────────────────


def test_all_indices_have_lot_sizes():
    for name, spec in INDICES.items():
        assert spec.lot_size > 0, f"{name} missing lot_size"
        assert spec.spot_security_id > 0


def test_risk_params():
    assert RISK_PER_TRADE == 5000
    assert MAX_DAILY_LOSS == 15000

# ── Enabled/Disabled Indices ───────────────────────────────────────


def test_disabled_indices():
    from engine.config import INDICES
    enabled = [n for n, s in INDICES.items() if s.enabled]
    disabled = [n for n, s in INDICES.items() if not s.enabled]
    assert "BANKNIFTY" in enabled
    assert "SENSEX" in disabled
    assert "BANKEX" in disabled


def test_strike_intervals_set():
    for name, spec in INDICES.items():
        assert spec.strike_interval > 0, f"{name} missing strike_interval"


# ── ATM Strike Calculation ─────────────────────────────────────────


def test_compute_atm():
    from engine.delta_selector import DeltaSelector
    assert DeltaSelector._compute_atm(50123, 100) == 50100
    assert DeltaSelector._compute_atm(50150, 100) == 50200
    assert DeltaSelector._compute_atm(24375, 50) == 24400
    assert DeltaSelector._compute_atm(24349, 50) == 24350


def test_strike_range_config():
    from engine.config import STRIKE_RANGE
    assert STRIKE_RANGE == 7
