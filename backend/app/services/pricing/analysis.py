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
    truncated: bool  # 100 предложений и больше: API мог отдать не всё
    market_avg_top3: float | None = None


def _seller_key(name: str | None) -> str:
    """Один и тот же ключ для исключений и подсчёта продавцов."""
    return " ".join((name or "").split()).casefold()


def filter_by_days(
    offers,
    max_days,
    *,
    include_in_stock_without_days=False,
):
    """
    По умолчанию фильтруем только по известному сроку.
    Для режима «в наличии или доставка до N дней» можно также
    принять подтверждённое наличие, если срок не указан.
    """
    if max_days is None:
        return list(offers)

    result = []
    for offer in offers:
        # Для диапазона 1–3 дня проверяем 3, а не 1.
        upper = offer.days_max
        if upper is None:
            upper = offer.days

        if upper is not None:
            if 0 <= upper <= max_days:
                result.append(offer)
        elif (
            include_in_stock_without_days
            and getattr(offer, "in_stock", None) is True
        ):
            result.append(offer)

    return result


def analyze(offers: list[Offer], excluded: set[str]) -> MarketStats:
    excluded_keys = {_seller_key(name) for name in excluded}
    excluded_keys.discard("")

    valid = []
    best_by_seller = {}

    for offer in offers:
        if offer.price is None or offer.price <= 0:
            continue

        seller = _seller_key(offer.seller)
        if seller in excluded_keys:
            continue

        valid.append(offer)

        # Строка без имени может иметь цену, но не позволяет
        # утверждать, что это отдельный продавец.
        if seller:
            previous = best_by_seller.get(seller)
            if previous is None or offer.price < previous:
                best_by_seller[seller] = offer.price

    # Это индикатор только для списка, переданного в analyze().
    truncated = len(offers) >= API_PAGE_LIMIT

    if not valid:
        return MarketStats(0, 0, None, None, None, "", truncated)

    prices = [offer.price for offer in valid]
    lowest_three = sorted(best_by_seller.values())[:3]
    days = [offer.days for offer in valid if offer.days is not None]
    cheapest = min(valid, key=lambda offer: offer.price)

    return MarketStats(
        n_offers=len(valid),
        n_sellers=len(best_by_seller),
        market_min=cheapest.price,
        market_median=statistics.median(prices),
        min_days=min(days) if days else None,
        cheapest_seller=cheapest.seller,
        truncated=truncated,
        market_avg_top3=(
            statistics.mean(lowest_three) if len(lowest_three) == 3 else None
        ),
    )
    
def filter_by_days(offers, max_days):
    if max_days is None:
        return list(offers)
    result = []
    for o in offers:
        d = o.days_max if o.days_max is not None else o.days
        if d is not None and d <= max_days:
            result.append(o)
    return result
    
def classify(own, market_min):
    """Сравнивает нашу цену с самой низкой ценой на рынке.
    Возвращает статус и потерю на одну штуку товара."""
    if market_min is None:
        return "нет предложений", None
    if own is None:
        return "нет цены в прайсе", None
    diff = (own - market_min) / market_min * 100
    if diff <= -10:
        status = "дешевле рынка"
    elif diff <= 10:
        status = "в рынке"
    else:
        status = f"дороже рынка на {diff:.0f}%"
    return status, max(0.0, own - market_min)