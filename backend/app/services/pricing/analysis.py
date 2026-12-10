import statistics
from dataclasses import dataclass

from app.services.zzap.parser import Offer

API_PAGE_LIMIT = 100


@dataclass
class MarketStats:
    n_offers: int
    n_sellers: int
    market_min: float | None
    market_median: float | None
    min_days: int | None
    cheapest_seller: str
    truncated: bool  # ровно 100 предложений: данные могут быть неполными


def analyze(offers: list[Offer], excluded: set[str]) -> MarketStats:
    valid = [
        o for o in offers
        if o.price and o.seller.strip().lower() not in excluded
    ]
    if not valid:
        return MarketStats(0, 0, None, None, None, "", False)
    prices = [o.price for o in valid]
    cheapest = min(valid, key=lambda o: o.price)
    days = [o.days for o in valid if o.days is not None]
    return MarketStats(
        n_offers=len(valid),
        n_sellers=len({o.seller for o in valid}),
        market_min=min(prices),
        market_median=statistics.median(prices),
        min_days=min(days) if days else None,
        cheapest_seller=cheapest.seller,
        truncated=len(offers) >= API_PAGE_LIMIT,
    )
