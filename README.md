# Dhan Delta Breakout Engine

Automated options trading engine for Indian indices (BANKNIFTY, NIFTY, FINNIFTY, SENSEX, BANKEX) using delta-based strike selection and opening-range breakout strategy via [Dhan](https://dhan.co) broker API.

## How It Works

1. **Market Open (09:15–09:30)** — Captures the opening range (high/low) for each enabled index using a shared WebSocket feed.
2. **Delta Selection** — Selects option contracts (CE/PE) closest to a target delta (default 0.50) using Dhan's option chain API with Black-Scholes greeks.
3. **Breakout Entry** — When the index breaks above/below the opening range, enters the corresponding option trade.
4. **Risk Management** — Per-trade risk limit, max trades per index, max open trades, and daily loss cap with automatic force-exit at 15:20 IST.
5. **Discord Alerts** — Sends trade entry, exit, and daily P&L summaries to a Discord webhook.

## Setup

```bash
# Clone
git clone https://github.com/vkchauhan2020/dhan-delta-breakout-engine.git
cd dhan-delta-breakout-engine

# Install dependencies
pip install -r requirements.txt

# Configure
cp example.env .env
# Edit .env with your Dhan credentials and Discord webhook URL
```

## Usage

```bash
# Dry run (no real orders)
python -m engine --client-id YOUR_ID --access-token YOUR_TOKEN

# Live trading
python -m engine --live

# Using environment variables (from .env)
python -m engine --live
```

### CLI Options

| Flag              | Description                          | Default |
|-------------------|--------------------------------------|---------|
| `--client-id`     | Dhan client ID (or `DHAN_CLIENT_ID`) | —       |
| `--access-token`  | Dhan access token (or `DHAN_ACCESS_TOKEN`) | — |
| `--live`          | Enable live order placement          | dry run |
| `--log-level`     | DEBUG, INFO, WARNING, ERROR          | INFO    |

## Configuration

Key parameters in `engine/config.py`:

| Parameter              | Default  | Description                        |
|------------------------|----------|------------------------------------|
| `ENTRY_WINDOW_START`   | 09:15:59 | Start capturing opening range      |
| `ENTRY_WINDOW_END`     | 09:30:00 | End of entry window                |
| `FORCE_EXIT_TIME`      | 15:20:00 | Force-close all positions          |
| `TARGET_DELTA`         | 0.50     | Preferred option delta             |
| `DELTA_MIN` / `MAX`    | 0.30–0.70| Acceptable delta range             |
| `RISK_PER_TRADE`       | ₹5,000   | Max risk per trade                 |
| `MAX_DAILY_LOSS`       | ₹15,000  | Daily loss circuit breaker         |
| `MAX_TOTAL_OPEN_TRADES`| 3        | Concurrent open positions          |

## Project Structure

```
engine/
├── __main__.py        # CLI entry point
├── engine.py          # Main orchestrator
├── worker.py          # Per-index breakout strategy
├── market_data.py     # Shared WebSocket market feed
├── delta_selector.py  # Delta-based option selection (Black-Scholes)
├── order_manager.py   # Dhan order placement
├── risk.py            # Risk limits and position sizing
├── discord.py         # Discord webhook notifications
├── config.py          # Index definitions and parameters
└── models.py          # Data models (Trade, SessionBar, etc.)
tests/
└── test_engine.py     # Unit tests
```

## Tests

```bash
pytest tests/ -v
```

## Disclaimer

This software is for educational purposes. Use at your own risk. The authors are not responsible for any financial losses incurred through the use of this software.
