"""CLI entry point for the Multi-Index Delta Breakout Engine."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from dotenv import load_dotenv

load_dotenv()


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-Index Delta Breakout Trading Engine")
    parser.add_argument("--client-id", default=os.environ.get("DHAN_CLIENT_ID", ""),
                        help="Dhan client ID (or DHAN_CLIENT_ID env)")
    parser.add_argument("--access-token", default=os.environ.get("DHAN_ACCESS_TOKEN", ""),
                        help="Dhan access token (or DHAN_ACCESS_TOKEN env)")
    parser.add_argument("--live", action="store_true",
                        help="Enable live trading (default: dry run)")
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    if not args.client_id or not args.access_token:
        print("Error: --client-id and --access-token required (or set DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN)")
        sys.exit(1)

    from .engine import TradingEngine

    engine = TradingEngine(
        client_id=args.client_id,
        access_token=args.access_token,
        dry_run=not args.live,
    )

    try:
        asyncio.run(engine.start())
    except KeyboardInterrupt:
        print("\nShutdown requested.")


if __name__ == "__main__":
    main()
