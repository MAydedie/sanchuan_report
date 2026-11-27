"""Manage ReportPrep's encrypted model credential without printing its value."""

from __future__ import annotations

import argparse
import getpass
import sys
import warnings

from reportprep.config import ConfigurationError
from reportprep.config.credential_store import CredentialStoreError, load_credential, save_credential


def main() -> int:
    parser = argparse.ArgumentParser(description="管理当前 Windows 账户的 ReportPrep 加密凭据")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("set", help="在终端中隐蔽输入并保存新的模型密钥")
    commands.add_parser("status", help="核对本地加密凭据是否存在且可读取")
    commands.add_parser("migrate", help="将旧配置中的明文密钥迁移到加密凭据")
    action = parser.parse_args().action
    try:
        if action == "status":
            print("本地加密凭据已配置且可读取。" if load_credential() else "尚未配置本地加密凭据。")
        elif action == "migrate":
            from reportprep.config.migration import migrate_config

            print("旧配置中的密钥已迁移。" if migrate_config() else "旧配置中没有待迁移的密钥。")
        else:
            if not sys.stdin.isatty():
                raise CredentialStoreError("请在交互终端中输入密钥。")
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                key = getpass.getpass("DeepSeek API Key（输入时隐藏）: ")
            save_credential(key.strip())
            print("已保存当前 Windows 账户的加密凭据。")
    except (ConfigurationError, CredentialStoreError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("已取消密钥输入。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
