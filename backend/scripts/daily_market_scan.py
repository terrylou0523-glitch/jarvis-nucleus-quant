#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import get_connection, init_db
from app.market_scanner import ensure_daily_scan_executed, run_full_market_scan


def main() -> None:
    parser = argparse.ArgumentParser(description="Quant Dual-Engine J.A.R.V.I.S. Daily Market Scanner CLI")
    parser.add_argument("--force", action="store_true", help="Force scan even if today's quota is already met")
    parser.add_argument("--offline", action="store_true", help="Run scoring scan over SQLite cache without live network calls")
    parser.add_argument("--batch-limit", type=int, default=65, help="Max US market leaders to batch refresh")
    args = parser.parse_args()

    init_db()
    live = not args.offline
    with get_connection() as conn:
        if args.force:
            res = run_full_market_scan(
                conn,
                trigger_type="CLI_FORCED_SWEEP",
                scope="US_FULL_MARKET",
                batch_limit=args.batch_limit,
                live_network=live,
            )
        else:
            res = ensure_daily_scan_executed(conn, live_network=live)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
