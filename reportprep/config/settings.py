"""Local TOML configuration with optional environment overrides."""

from __future__ import annotations

import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .credential_store import CredentialStoreError, load_credential

ROOT = Path(__file__).resolve().parents[2]


class ConfigurationError(ValueError):
    """A local setting is missing or invalid. Messages never include secret values."""


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)
    model: str = "deepseek-flash"
    base_url: str = "https://api.deepseek.com"
    thinking: str = "disabled"
    timeout_seconds: float = 120.0
    max_tokens: int = 8192

    def __post_init__(self) -> None:
        if not isinstance(self.api_key, str):
            raise ConfigurationError("api_key 需要是字符串。")
        if not isinstance(self.model, str) or not self.model.strip():
            raise ConfigurationError("model 需要是非空字符串。")
        if not isinstance(self.base_url, str):
            raise ConfigurationError("base_url 需要是 HTTPS 地址。")
        try:
            url = urlsplit(self.base_url)
            _ = url.port
        except ValueError:
            raise ConfigurationError("base_url 不是有效地址。") from None
        local_http = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname
            or not (url.scheme == "https" or local_http)
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
        ):
            raise ConfigurationError("base_url 需要使用 HTTPS 或本机回环 HTTP 地址。")
        if self.thinking not in ("enabled", "disabled"):
            raise ConfigurationError("thinking 需要填写 enabled 或 disabled。")
        if (
            type(self.timeout_seconds) not in (float, int)
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ConfigurationError("timeout_seconds 需要大于零且为有限数字。")
        if type(self.max_tokens) is not int or self.max_tokens <= 0:
            raise ConfigurationError("max_tokens 需要是正整数。")

    def require_api_key(self) -> str:
        key = self.api_key.strip()
        if not key:
            raise ConfigurationError("请在服务端运行 python -m reportprep.credentials set 设置模型凭据。")
        if not key.isascii() or any(char.isspace() or not char.isprintable() for char in key):
            raise ConfigurationError("DeepSeek API Key 含有无效字符，请检查本地配置。")
        return key


def load_settings(path: str | Path | None = None) -> Settings:
    configured_path = path or os.environ.get("REPORTPREP_CONFIG")
    config_path = Path(configured_path) if configured_path else ROOT / "config" / "settings.toml"
    data = {}
    if configured_path or config_path.is_file():
        try:
            with config_path.open("rb") as file:
                data = tomllib.load(file).get("deepseek", {})
        except (OSError, UnicodeError, tomllib.TOMLDecodeError):
            raise ConfigurationError("无法读取模型配置文件，请检查路径与 TOML 格式。") from None
    if not isinstance(data, dict):
        raise ConfigurationError("配置文件需要包含 [deepseek] 表。")
    if data.pop("api_key", ""):
        raise ConfigurationError("检测到旧版明文配置，请在服务端运行 python -m reportprep.credentials migrate。")
    for setting in ("model", "base_url"):
        value = os.environ.get(f"DEEPSEEK_{setting.upper()}")
        if value:
            data[setting] = value
    try:
        settings = Settings(**data)
    except TypeError:
        raise ConfigurationError("[deepseek] 含有不支持的配置项。") from None
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key:
        endpoint = urlsplit(settings.base_url)
        if endpoint.scheme == "https" and endpoint.hostname == "api.deepseek.com" and endpoint.port in (None, 443):
            try:
                key = load_credential()
            except CredentialStoreError as exc:
                raise ConfigurationError(str(exc)) from None
    return Settings(**data, api_key=key)
