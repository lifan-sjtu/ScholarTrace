"""LLM 实现：OpenAI 兼容端点 + 离线脚本决策器。"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Sequence
from typing import Any

import httpx

from ..config import LLMSettings
from ..prompts import DECISION_SYSTEM_PROMPT, build_decision_user_prompt
from .base import LLMConfigError, LLMError


class RuleBasedLLM:
    supports_generation = False

    """确定性决策器：按给定脚本逐条返回，供单元测试与 --dry-run。

    脚本耗尽后返回 finish，保证循环一定终止。
    """

    def __init__(
        self,
        script: Sequence[dict[str, Any]] | None = None,
        *,
        fallback: dict[str, Any] | None = None,
    ) -> None:
        self._script = [dict(item) for item in (script or [])]
        self._fallback = dict(
            fallback
            or {
                "action": "finish",
                "target_id": None,
                "arguments": {"reason": "决策脚本耗尽"},
                "reason": "脚本耗尽，停止",
                "expected_result": "结束运行",
            }
        )

    def decide(self, context: dict[str, Any], actions: list[dict[str, Any]]) -> dict[str, Any]:
        if self._script:
            return dict(self._script.pop(0))
        return dict(self._fallback)

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        raise NotImplementedError("RuleBasedLLM 不支持自由生成，仅用于决策脚本")

    def complete_text(self, *, system: str, user: str) -> str:
        raise NotImplementedError("RuleBasedLLM 不支持自由生成，仅用于决策脚本")


def _parse_json_object(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        # 容忍 ```json ... ``` 包裹
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"模型输出不是合法 JSON：{content[:200]!r}") from exc
    if not isinstance(value, dict):
        raise LLMError(f"模型输出应为 JSON 对象，实际为 {type(value).__name__}")
    return value


class OpenAICompatibleClient:
    supports_generation = True

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 60.0,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        max_retries: int = 2,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.max_retries = max_retries
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _chat(self, messages: list[dict[str, str]], *, json_mode: bool = False) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if self.max_output_tokens is not None:
            payload["max_tokens"] = self.max_output_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        last_error: Exception | None = None
        attempts = max(self.max_retries, 5)
        for attempt in range(attempts + 1):
            try:
                response = httpx.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers,
                    json=payload,
                    timeout=self.timeout,
                )
                if response.status_code == 429:
                    # SJTU 网关限流：按响应剩余窗口等待后重试。
                    wait = _retry_after_seconds(response)
                    last_error = LLMError(
                        f"模型接口返回 HTTP 429（限流，等待 {wait:.0f}s 后重试）：{response.text[:200]}"
                    )
                    time.sleep(wait)
                    continue
                if response.status_code >= 500:
                    last_error = LLMError(
                        f"模型接口返回 HTTP {response.status_code}：{response.text[:200]}"
                    )
                    time.sleep(min(2 ** attempt, 30))
                    continue
                if response.status_code >= 400:
                    raise LLMError(
                        f"模型接口返回 HTTP {response.status_code}：{response.text[:300]}"
                    )
                body = response.json()
                return str(body["choices"][0]["message"]["content"])
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last_error = exc
                time.sleep(min(2 ** attempt, 30))
        raise LLMError(f"模型调用失败（已重试 {attempts} 次）：{last_error}") from last_error

    def decide(self, context: dict[str, Any], actions: list[dict[str, Any]]) -> dict[str, Any]:
        content = self._chat(
            [
                {"role": "system", "content": DECISION_SYSTEM_PROMPT},
                {"role": "user", "content": build_decision_user_prompt(context, actions)},
            ],
            json_mode=True,
        )
        return _parse_json_object(content)

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        content = self._chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            json_mode=True,
        )
        return _parse_json_object(content)

    def complete_text(self, *, system: str, user: str) -> str:
        return self._chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}]
        )


def _retry_after_seconds(response: httpx.Response) -> float:
    """429 时优先读 Retry-After，其次按 SJTU 网关每分钟 10 次的窗口等待。"""

    header = response.headers.get("Retry-After")
    if header:
        try:
            return max(1.0, float(header))
        except ValueError:
            pass
    return 20.0


def _load_dotenv_if_available() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - 依赖缺失时退化为纯环境变量
        return
    load_dotenv()


def from_env(*, settings: LLMSettings | None = None) -> OpenAICompatibleClient:
    """从环境变量（或配置中的非敏感项）构造客户端。"""

    _load_dotenv_if_available()
    model = (settings.model if settings and settings.model else os.environ.get("LLM_MODEL", "")).strip()
    base_url = (
        settings.base_url
        if settings and settings.base_url
        else os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")
    ).strip()
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    missing = [name for name, value in (("LLM_MODEL", model), ("LLM_API_KEY", api_key)) if not value]
    if missing:
        raise LLMConfigError(f"缺少模型配置：{', '.join(missing)}（参考 .env.example）")
    return OpenAICompatibleClient(
        model=model,
        api_key=api_key,
        base_url=base_url,
        temperature=settings.temperature if settings else 0.0,
        max_output_tokens=settings.max_output_tokens if settings else None,
    )
