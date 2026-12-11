import asyncio
import time


class RateLimiter:
    """Не чаще одного запроса в `pause` секунд, повторы тоже считаются."""

    def __init__(self, pause: float):
        self.pause = pause
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self):
        async with self._lock:
            delay = self._last + self.pause - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()