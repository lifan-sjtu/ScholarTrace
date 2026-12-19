"""带重试与指数退避的 HTTP 客户端。

约束（TASK.md §8/§10）：
- 外部请求必须可重试、可计数（每次尝试都回调 on_request，用于扣检索预算）；
- 限流（429）与 5xx 视为可重试，其余状态码直接失败，避免把 404 当网络抖动重试。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from .errors import ProviderError

DEFAULT_HEADERS = {
    "User-Agent": "scholartrace/0.1 (academic-impact-analysis; mailto:contact@example.com)",
    "Accept": "application/json",
}

# 429 限流与网关/服务端临时错误可以重试；4xx 其余错误不重试。
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class HttpClient:
    def __init__(
        self,
        *,
        base_url: str = "",
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff: float = 1.5,
        headers: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        on_request: Callable[[], None] | None = None,
    ) -> None:
        self.max_retries = max_retries
        self.backoff = backoff
        self._sleep = sleep
        self._on_request = on_request
        self._client = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers={**DEFAULT_HEADERS, **(headers or {})},
            transport=transport,
            follow_redirects=True,
        )

    # ---- 生命周期 -------------------------------------------------------

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ---- 请求 -----------------------------------------------------------

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        last_error: str | None = None
        last_status: int | None = None
        for attempt in range(self.max_retries + 1):
            if self._on_request is not None:
                self._on_request()
            try:
                response = self._client.get(path, params=params)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                last_status = response.status_code
                if response.status_code == 200:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise ProviderError(
                            f"响应不是合法 JSON：{response.text[:120]!r}",
                            status=response.status_code,
                            url=str(response.url),
                        ) from exc
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                if response.status_code == 429 and "Insufficient budget" in response.text:
                    raise ProviderError("HTTP 429: provider budget exhausted", status=429)
                if response.status_code not in RETRYABLE_STATUS:
                    raise ProviderError(last_error, status=response.status_code, url=str(response.url))
            if attempt < self.max_retries:
                self._sleep(self.backoff * (2**attempt))
        raise ProviderError(
            f"请求失败（重试 {self.max_retries} 次后仍失败）：{last_error}",
            status=last_status,
        )
