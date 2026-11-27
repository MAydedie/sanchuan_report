"""wkb 报表需求理解赋能（极窄化预填，默认关）。

本包是 wkb 工具对 ReportPrep 的赋能交付：把「决策下沉代码、LLM 只做转换」
落到 rule_engine.prepare_one 的 intent+planner 两次模型调用上——
确定性条件全部满足时以纯代码合成计划，否则行为与原版逐位一致。

- 判据与来源：wkb/rules/报表需求理解/判据.json（源自已签收的报表线终审核对单）
- 开关：环境变量 WKB_REPORT_PREFILL，缺省 off；off 时本包零介入
- 红线：intent 拆词永不单独窄化（开放语义）；未命中一律走原模型路径
"""
