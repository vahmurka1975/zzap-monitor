import asyncio

import httpx

from app.core.config import settings
from .limiter import RateLimiter
from .parser import Offer, ZzapError, decode_body, parse_response


def build_request(article: str, brand: str) -> dict:
    return {
        "method": "GET",
        "url": "https://b52-api.zzap.pro/api/client/v1/search/light",
        "params": {
            "partnumber": article,
            "class_man": brand,
            "code_region": settings.zzap_region,
            "type_request": settings.zzap_type_request,
        },
        "headers": {
            "zzap-api-key": settings.zzap_api_key,
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) zzap-monitor/1.0",
        },
    }


class ZzapClient:
    def __init__(self):
        self._limiter = RateLimiter(settings.request_pause)
        self._http = httpx.AsyncClient(timeout=30)

    async def search(self, article: str, brand: str) -> tuple[str, list[Offer]]:
        """Возвращает исходный текст ответа и список предложений."""
        for _ in range(settings.max_retries):
            await self._limiter.wait()
            resp = await self._http.request(**build_request(article, brand))
            print("ZZap URL:", resp.request.url)
            raw = resp.text
            if resp.status_code == 429:
                await asyncio.sleep(settings.retry_429_wait)
                continue
            try:
                data = decode_body(raw)
            except ValueError:
                raise ZzapError(resp.status_code, f"ответ не JSON: {raw[:200]}", raw)
            try:
                return raw, parse_response(data, raw)
            except ZzapError as e:
                if e.code != 429:
                    raise
                await asyncio.sleep(settings.retry_429_wait)
        raise ZzapError(429, "лимит не снялся после повторов")

    async def aclose(self):
        await self._http.aclose()