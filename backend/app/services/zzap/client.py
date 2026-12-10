import asyncio

import httpx

from app.core.config import settings
from .limiter import RateLimiter
from .parser import Offer, ZzapError, parse_response


def build_request(article: str, brand: str) -> dict:
    """Скопируйте сюда из рабочего скрипта: url, параметры, заголовки, метод.

    Верните kwargs для httpx.AsyncClient.request, например:
    {"method": "POST", "url": "...", "json": {...}}
    """
    raise NotImplementedError


class ZzapClient:
    def __init__(self):
        self._limiter = RateLimiter(settings.request_pause)
        self._http = httpx.AsyncClient(timeout=30)

    async def search(self, article: str, brand: str) -> list[Offer]:
        for attempt in range(settings.max_retries):
            await self._limiter.wait()
            resp = await self._http.request(**build_request(article, brand))
            try:
                data = resp.json()
            except ValueError:
                raise ZzapError(resp.status_code, "ответ не JSON")
            try:
                return parse_response(data)
            except ZzapError as e:
                if e.code != 429:
                    raise
                await asyncio.sleep(settings.retry_429_wait)
        raise ZzapError(429, "лимит не снялся после повторов")

    async def aclose(self):
        await self._http.aclose()
