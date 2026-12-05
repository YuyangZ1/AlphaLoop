"""
Alpaca client setup.

Wraps the boilerplate of reading credentials from .env and constructing
the trading + market data clients. The trading client is always pointed
at the paper-trading endpoint — this module deliberately does not
support live trading.
"""

from __future__ import annotations

import os
from pathlib import Path

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def _load_keys() -> tuple[str, str]:
    load_dotenv(ROOT / ".env")
    key = os.getenv("ALPACA_API_KEY")
    secret = os.getenv("ALPACA_SECRET")
    base_url = os.getenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")
    if not key or not secret:
        raise RuntimeError(
            "ALPACA_API_KEY / ALPACA_SECRET not found in .env. "
            "Copy .env.example to .env and fill in your paper-trading keys."
        )
    if "paper" not in base_url:
        raise RuntimeError(
            f"Refusing to start: ALPACA_BASE_URL is {base_url!r}, which is "
            "not a paper-trading endpoint. This module is intended for paper "
            "trading only."
        )
    return key, secret


def get_trading_client() -> TradingClient:
    """Return a paper-trading TradingClient."""
    key, secret = _load_keys()
    return TradingClient(api_key=key, secret_key=secret, paper=True)


def get_data_client() -> StockHistoricalDataClient:
    """Return the market-data client (used for fresh quotes when sizing)."""
    key, secret = _load_keys()
    return StockHistoricalDataClient(api_key=key, secret_key=secret)
