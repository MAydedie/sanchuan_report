"""Move the v0.1 TOML secret into the per-user Windows credential store."""
import hmac
import os
import re
import tempfile
import tomllib
from pathlib import Path

from .credential_store import CredentialStoreError, load_credential, save_credential
from .settings import ROOT, ConfigurationError, Settings

OLD_NOTICE = "# 复制为 config/settings.toml 后填写密钥。DEEPSEEK_API_KEY 环境变量优先于这里的 api_key。"
NEW_NOTICE = "# 在终端运行 python -m reportprep.credentials set，可安全设置模型密钥。"


def migrate_config(path: Path | None = None, credential_path: Path | None = None) -> bool:
    target = Path(path or os.environ.get("REPORTPREP_CONFIG") or ROOT / "config" / "settings.toml")
    if not target.is_file():
        return False
    original = target.read_bytes()
    content = original.decode("utf-8-sig")
    try:
        parsed = tomllib.loads(content)
        key = parsed.get("deepseek", {}).pop("api_key", "")
    except (tomllib.TOMLDecodeError, AttributeError):
        raise ConfigurationError("旧配置不是有效的模型 TOML。") from None
    if not key:
        return False
    key = Settings(api_key=key).require_api_key()
    section = ""
    output = []
    for line in content.splitlines(keepends=True):
        header = re.match(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$", line)
        if header:
            section = header[1].strip()
        if section == "deepseek" and re.match(r"^\s*api_key\s*=", line):
            continue
        output.append(line.replace(OLD_NOTICE, NEW_NOTICE))
    cleaned = "".join(output)
    try:
        valid = tomllib.loads(cleaned) == parsed and key not in cleaned
    except tomllib.TOMLDecodeError:
        valid = False
    if not valid:
        raise ConfigurationError("旧配置中的密钥无法单独移除，原文件已保留。")

    previous = load_credential(credential_path)
    if previous and not hmac.compare_digest(previous, key):
        raise CredentialStoreError("已存在另一份 Windows 凭据。请选择要使用的密钥，原配置已保留。")
    if not previous:
        save_credential(key, credential_path)
    if not hmac.compare_digest(load_credential(credential_path), key):
        raise CredentialStoreError("加密凭据回读校验失败，原配置已保留。")

    # Only the cleaned configuration can reach the temporary file.
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        staged.write_bytes(cleaned.encode("utf-8"))
        if target.read_bytes() != original:
            raise ConfigurationError("配置在迁移期间被编辑，已保留新内容，请重新运行迁移。")
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    return True
