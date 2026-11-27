"""Read and persist user-scoped Windows DPAPI credentials outside the source tree."""

from __future__ import annotations

import ctypes
import hmac
import os
from ctypes import wintypes
from pathlib import Path
from tempfile import NamedTemporaryFile


class CredentialStoreError(RuntimeError):
    """A credential could not be read, verified, protected or persisted."""


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def default_credential_path() -> Path:
    folder = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not folder or not Path(folder).is_absolute():
        raise CredentialStoreError("当前环境缺少 Windows 用户的本地应用数据目录。")
    return Path(folder) / "ReportPrep" / "deepseek.dpapi"


def _transform(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise CredentialStoreError("DPAPI 凭据需要 Windows 用户环境。")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    transform = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    blob_ptr = ctypes.POINTER(_DataBlob)
    transform.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p, ctypes.c_void_p,
                          wintypes.DWORD, blob_ptr]
    transform.restype = wintypes.BOOL
    local_free = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p

    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = _DataBlob(len(data), buffer)
    output = _DataBlob()
    try:
        # Forbid interactive UI. Omitting LOCAL_MACHINE binds the credential to the Windows user.
        ui_forbidden = 0x01
        if not transform(ctypes.byref(source), None, None, None, None, ui_forbidden, ctypes.byref(output)):
            raise CredentialStoreError("Windows 无法保护或解开该凭据，请检查当前账户和凭据文件。")
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            local_free(output.data)


def _valid_key(value: str) -> bool:
    return bool(value) and value.isascii() and value.isprintable() and not any(ch.isspace() for ch in value)


def load_credential(path: Path | None = None) -> str:
    """Return an empty string for an absent credential and fail closed for damaged data."""
    if path is None and os.name != "nt":
        return ""
    target = path if path is not None else default_credential_path()
    try:
        encoded = target.read_text(encoding="ascii")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError):
        raise CredentialStoreError("本地模型凭据读取失败。") from None
    try:
        encrypted = bytes.fromhex(encoded)
        if not encrypted:
            raise CredentialStoreError("本地模型凭据文件内容为空。")
        key = _transform(encrypted, protect=False).decode("utf-16-le")
    except (OSError, ValueError):
        raise CredentialStoreError("本地模型凭据内容无效。") from None
    if not _valid_key(key):
        raise CredentialStoreError("本地模型凭据格式无效。")
    return key


def save_credential(key: str, path: Path | None = None) -> Path:
    """Protect the key, verify the staged ciphertext and atomically publish it."""
    if not isinstance(key, str) or not _valid_key(key):
        raise CredentialStoreError("模型密钥必须是无空白的可打印 ASCII 字符串。")
    target = path if path is not None else default_credential_path()
    staging: Path | None = None
    try:
        encrypted = _transform(key.encode("utf-16-le"), protect=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="wb", dir=target.parent, delete=False) as out:
            staging = Path(out.name)
            out.write(encrypted.hex().encode("ascii"))
            out.flush()
            os.fsync(out.fileno())
        if not hmac.compare_digest(key, load_credential(staging)):
            raise CredentialStoreError("新凭据回读校验失败。")
        os.replace(staging, target)
        staging = None
    except OSError:
        raise CredentialStoreError("写入 Windows 加密凭据失败。") from None
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)
    return target
