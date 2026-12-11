import json
import re
from dataclasses import dataclass


class ZzapError(Exception):
    def __init__(self, code, message, raw: str | None = None):
        super().__init__(f"ZZap {code}: {message}")
        self.code = code
        self.raw = raw


@dataclass(frozen=True)
class Offer:
    price: float | None
    seller: str
    days: int | None             # нижняя граница срока: "1-3 дня" -> 1
    brand: str
    article: str
    days_max: int | None = None  # верхняя граница срока: "1-3 дня" -> 3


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


def parse_days_max(s) -> int | None:
    nums = re.findall(r"\d+", str(s or ""))
    return int(nums[-1]) if nums else None


def decode_body(text: str):
    """JSON, в том числе завёрнутый в XML-тег <string>...</string>."""
    t = text.strip()
    if t.startswith("<"):
        m = re.search(r">\s*(\{.*\})\s*<", t, re.S)
        if m:
            t = m.group(1)
    return json.loads(t)


def parse_response(data, raw: str | None = None) -> list[Offer]:
    if not isinstance(data, dict):
        raise ZzapError(None, "ответ не является объектом", raw)
    if data.get("success") is False:
        err = (data.get("errors") or {}).get("error", data)
        raise ZzapError(data.get("code"), err, raw)
    rows = (data.get("result") or {}).get("data") or []
    return [
        Offer(
            price=parse_price(o.get("price")),
            seller=o.get("class_user", ""),
            days=parse_days(o.get("descr_qty")),
            brand=o.get("class_man", ""),
            article=o.get("partnumber", o.get("article", "")),
            days_max=parse_days_max(o.get("descr_qty")),
        )
        for o in rows
    ]