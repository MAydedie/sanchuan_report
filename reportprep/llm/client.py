"""Async, OpenAI-compatible JSON chat with DeepSeek Flash."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx

from reportprep.config import Settings, load_settings


class DeepSeekError(RuntimeError):
    """An upstream failure safe to report without leaking request or response data."""

    http_status = 502

    def __init__(self, message: str, *, provider_status: int | None = None):
        super().__init__(message)
        self.provider_status = provider_status


class DeepSeekTimeout(DeepSeekError):
    http_status = 504


class DeepSeekClient:
    def __init__(self, settings: Settings | None = None, *, http_client: httpx.AsyncClient | None = None):
        self.settings = settings if settings is not None else load_settings()
        self._http = http_client

    async def generate_json(self, messages: Sequence[Mapping[str, str]]) -> dict[str, Any]:
        settings = self.settings
        key = settings.require_api_key()
        instruction = "只返回单个 JSON 对象，内容和字段以任务提供的结构为准。"
        prompt = [dict(message) for message in messages]
        if prompt and prompt[0].get("role") == "system":
            prompt[0]["content"] = prompt[0]["content"] + "\n" + instruction
        else:
            prompt.insert(0, {"role": "system", "content": instruction})
        body = {
            "model": settings.model,
            "messages": prompt,
            "response_format": {"type": "json_object"},
            "thinking": {"type": settings.thinking},
            "max_tokens": settings.max_tokens,
            "stream": False,
        }
        url = settings.base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {key}"}
        try:
            async with asyncio.timeout(settings.timeout_seconds):
                if self._http is None:
                    local = urlsplit(url).hostname in {"127.0.0.1", "localhost", "::1"}
                    async with httpx.AsyncClient(trust_env=not local) as http:
                        response = await http.post(
                            url, json=body, headers=headers, timeout=settings.timeout_seconds
                        )
                else:
                    response = await self._http.post(
                        url, json=body, headers=headers, timeout=settings.timeout_seconds
                    )
        except (TimeoutError, httpx.TimeoutException):
            raise DeepSeekTimeout("DeepSeek 请求超时。") from None
        except httpx.RequestError:
            raise DeepSeekError("DeepSeek 连接失败，请检查网络和模型服务地址。") from None
        if not response.is_success:
            raise DeepSeekError(f"DeepSeek 返回 HTTP {response.status_code}。", provider_status=response.status_code)
        try:
            choice = response.json()["choices"][0]
            if choice.get("finish_reason") == "length":
                raise DeepSeekError("DeepSeek 输出被截断，可提高 max_tokens 后重试。")
            if choice.get("finish_reason") != "stop":
                raise DeepSeekError("DeepSeek 未完成 JSON 输出。")
            content = choice["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise DeepSeekError("DeepSeek 返回空内容。")
            result = json.loads(content)
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            raise DeepSeekError("DeepSeek 响应未包含有效的 JSON 结果。") from None
        if not isinstance(result, dict):
            raise DeepSeekError("DeepSeek 输出需要是 JSON 对象。")
        return result
