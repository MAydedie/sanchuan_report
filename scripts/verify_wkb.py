"""wkb 报表需求理解赋能离线验收（不调模型、不改业务数据）。

断言：
1. 判据表存在、来源为已签收核对单、P1 启用、P2 红线在案；
2. 开关缺省 off；
3. 核对单四条均已签收（判定+签字+日期非空）；
4. wkb 单测全绿（缺省关/开启命中/未命中回退）。

用法：python scripts/verify_wkb.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wkb.prefill import 启用, 载入判据  # noqa: E402

结果: list[tuple[str, bool, str]] = []


def 检查(名称, 条件, 说明=""):
    结果.append((名称, bool(条件), 说明))


def main() -> int:
    spec = 载入判据()
    检查("判据表可读", spec is not None, "wkb/rules/报表需求理解/判据.json")
    if spec:
        规则 = {r["id"]: r for r in spec["规则"]}
        检查("P1 已启用", 规则.get("P1", {}).get("状态") == "启用")
        检查("P2 红线在案", 规则.get("P2", {}).get("状态") == "红线")
        检查("来源为已签收核对单", "终审核对单" in spec.get("来源", ""))

    os.environ.pop("WKB_REPORT_PREFILL", None)
    检查("开关缺省 off", not 启用())

    闸 = ROOT / "人工闸" / "报表线-终审核对单.json"
    try:
        单 = json.loads(闸.read_text(encoding="utf-8"))
        条目 = 单["条目"]
        检查("核对单条目数=4", len(条目) == 4)
        检查(
            "四条均已签收",
            all(e["人工闸"]["判定"] and e["人工闸"]["签字"] and e["人工闸"]["日期"] for e in 条目),
        )
    except (OSError, ValueError, KeyError) as exc:
        检查("核对单可读", False, str(exc))

    探针 = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_wkb_prefill", "-v"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    检查("wkb 单测全绿", 探针.returncode == 0, (探针.stderr or 探针.stdout).strip().splitlines()[-1] if 探针.stderr or 探针.stdout else "")

    宽 = max(len(n) for n, _, _ in 结果)
    for 名称, ok, 说明 in 结果:
        print(f"{'PASS' if ok else 'FAIL'}  {名称:<{宽}}  {说明}")
    失败 = [n for n, ok, _ in 结果 if not ok]
    print(f"\n{len(结果) - len(失败)}/{len(结果)} 通过")
    return 1 if 失败 else 0


if __name__ == "__main__":
    raise SystemExit(main())
