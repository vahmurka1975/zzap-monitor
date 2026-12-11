import pytest

from app.services.pricing.analysis import filter_by_days
from app.services.zzap.parser import (
    Offer, ZzapError, normalize_article, parse_days, parse_days_max,
    parse_price, parse_response,
)


def test_price():
    assert parse_price("1\u00a0447р.") == 1447.0
    assert parse_price("1 447р.") == 1447.0
    assert parse_price(None) is None


def test_days():
    assert parse_days("0-1 день") == 0
    assert parse_days("") is None


def test_days_max():
    assert parse_days_max("0-1 день") == 1
    assert parse_days_max("1-3 дня") == 3
    assert parse_days_max("") is None


def test_article_leading_zero():
    assert normalize_article("013440") == normalize_article("13440")


def test_error_raises():
    with pytest.raises(ZzapError) as e:
        parse_response({"success": False, "code": 429, "errors": {"error": "limit"}})
    assert e.value.code == 429


def test_offers():
    data = {"result": {"data": [
        {"price": "1 447р.", "class_user": "Автозап-24", "descr_qty": "0-1 день", "class_man": "REMSA"}
    ]}}
    o = parse_response(data)[0]
    assert (o.price, o.seller, o.days, o.days_max) == (1447.0, "Автозап-24", 0, 1)


def test_days_filter():
    offers = [
        Offer(100, "A", 0, "X", "1", days_max=1),
        Offer(90, "B", 1, "X", "1", days_max=3),
        Offer(80, "C", None, "X", "1", days_max=None),
    ]
    assert [o.seller for o in filter_by_days(offers, 1)] == ["A"]
    assert len(filter_by_days(offers, None)) == 3