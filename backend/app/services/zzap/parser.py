import re
from dataclasses import dataclass


class ZzapError(Exception):
    def __init__(self, code, message):
        super().__init__(f"ZZap {code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Offer:
    price: float | None
    seller: str
    days: int | None
    brand: str
    article: str


def normalize_article(s) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", str(s or "").lower()).lstrip("0")


def parse_price(s) -> float | None:
    if isinstance(s, (int, float)):
        return float(s)
    t = re.sub(r"[^\d,.]", "", str(s or "")).replace(",", ".")
    return float(t) if t else None


def parse_days(s) -> int | None:
    m = re.search(r"\d+", str(s or ""))
    return int(m.group()) if m else None


def parse_response(data) -> list[Offer]:
    if not isinstance(data, dict):
        raise ZzapError(None, "ответ не является объектом")
    if data.get("success") is False:
        err = (data.get("errors") or {}).get("error", data)
        raise ZzapError(data.get("code"), err)
    rows = (data.get("result") or {}).get("data") or []
    return [
        Offer(
            price=parse_price(o.get("price")),
            seller=o.get("class_user", ""),
            days=parse_days(o.get("descr_qty")),
            brand=o.get("class_man", ""),
            article=o.get("partnumber", o.get("article", "")),
        )
        for o in rows
    ]
