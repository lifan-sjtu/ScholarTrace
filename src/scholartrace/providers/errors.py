"""数据源错误类型。"""

from __future__ import annotations


class ProviderError(RuntimeError):
    """外部数据源请求失败（网络、限流、非 200 响应、非法 JSON）。"""

    def __init__(self, message: str, *, status: int | None = None, url: str | None = None) -> None:
        self.status = status
        self.url = url
        detail = message if not url else f"{message}（{url}）"
        super().__init__(detail)
