from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProviderFetchResult:
    ticker: str
    success: bool
    source: str
    message: str
    security: dict[str, Any] | None = None
    daily_bars: list[dict[str, Any]] = field(default_factory=list)
    financials_pit: list[dict[str, Any]] = field(default_factory=list)


class MarketDataProvider(ABC):
    name: str = "base"

    @abstractmethod
    def fetch_ticker(self, ticker: str) -> ProviderFetchResult:
        """Fetch security metadata, daily OHLCV bars, and PIT financials for a US ticker."""
        raise NotImplementedError
