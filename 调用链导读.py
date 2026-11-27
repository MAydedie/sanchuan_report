"""ReportPrep 调用链导读 · 对应 2026-11-26 本机源码

按下面各节顺序读，或运行本文件打印可定位到行号的源码路径。运行只输出索引。
真正的服务入口在 reportprep/__main__.py。main 启动监听，随后由一次 HTTP 请求触发业务处理。

跟 17 号补卡时可以只读其中一条线：
  已审定原问 + auto       → ① → ② → ③A → ④，得到历史口径的匹配计划。
  同一句话 + rules_only  → ① → ② → ③B → ④，看到表、关联和运算如何重新选择。
  调用 /v1/generate-sql  → 上述任一路径生成主计划后，继续读 ⑤。
"""

import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
SQL_HOME = Path(os.environ.get("REPORTPREP_SQL_HOME") or
                PROJECT.parents[1] / "sql生成器/database-sql-backend-source-20261124/database-sql-backend-source")


def section(title, base, entries):
    print(f"\n{title}")
    for filename, line, description in entries:
        print(f"  {base / filename}:{line}\n    {description}")


def main():
    section("① 启动服务，等待请求", PROJECT, [
        ("start.cmd", 37, "双击启动脚本时，准备环境并检查凭据后执行 python -m reportprep。直接用 Python 启动可从下一行看起。"),
        ("reportprep/__main__.py", 8, "main() → uvicorn.run 加载 reportprep.api.app:app，默认监听 127.0.0.1:8791。到这里还没有报表输入。"),
        ("reportprep/api/app.py", 79, "收到 POST /v1/preprocess 时，FastAPI 校验请求并解析 Depends(get_processor)，然后进入 preprocess()。"),
        ("reportprep/api/app.py", 31, "get_processor() 检查数据文件版本，调用 _processor_for() 创建或复用 Preprocessor 和 DeepSeekClient。"),
        ("reportprep/config/settings.py", 72, "load_settings() 读模型配置。创建客户端与真正向模型发请求发生在不同位置。"),
    ])
    section("② 输入变成一条或两条待处理需求", PROJECT, [
        ("reportprep/models/contracts.py", 46, "PreprocessRequest 定义 text、initial_request、clarification_result、parameters、known_values 等输入。"),
        ("reportprep/models/contracts.py", 130, "recover_clarification() 检查澄清文本。effective_rewrite 先取本轮有效改写，再取上一份有效改写。"),
        ("reportprep/services/preprocessor.py", 212, "prepare() 是业务总入口。仅传 text 时直接 _prepare_one()；传 initial_request 则进入 compare_channels()。"),
        ("reportprep/services/preprocessor.py", 218, "compare_channels() 独立构造原问请求；有效改写与原问不同时并发跑两次，相同则复用一次，没有改写就跑原问。"),
        ("reportprep/services/preprocessor.py", 356, "_prepare_one() 对每个通道调用 _mode() 选路，所以同一份双通道返回可以包含两种不同的计划来源。"),
        ("reportprep/services/preprocessor.py", 131, "_mode() 尊重显式 planning_mode。auto 检查审定原问、允许的原报表筛选参数、明确复现指令和已知空壳案例，其余走 rules_only。"),
    ])
    section("③A 已知报表复现 · 17 号默认原问从这里走", PROJECT, [
        ("reportprep/services/preprocessor.py", 372, "_prepare_template() 优先查完整原问，命中并通过范围检查后调用 replay()。其他模板请求还可能走候选检索、模型选择或缺来源处理。"),
        ("reportprep/services/catalog.py", 51, "Catalog.exact_case() 查原问索引。案例信息来自 data/knowledge.json，解析证据来自 data/extraction_evidence.json。"),
        ("reportprep/services/plans.py", 267, "PlanBuilder.replay() 有独立模板就载入，否则由 _replay_card() 从案例卡逐项恢复表、关联、运算，再附上 SQL 结构证据。"),
        ("data/templates/17.json", 379, "17 号完整模板保存了手续费 30 元及适用范围。审定原问主计划可以直接取得该值。"),
        ("reportprep/services/preprocessor.py", 579, "_finish() 调用 builder.finish()，校验 JSON Schema 并构造 MatchRequest，回到 _prepare_one()。"),
    ])
    section("③B 独立规则推理 · rules_only 或一般新需求从这里走", PROJECT, [
        ("reportprep/services/rule_engine.py", 320, "RuleEngine.prepare_one() 建立空计划，case_ids 为空。通常先请模型提取有原文支持的业务概念并挑候选目录编号。"),
        ("reportprep/llm/client.py", 35, "DeepSeekClient.generate_json() 是意图提取、后续计划选择共用的模型 HTTP 调用入口。"),
        ("reportprep/services/rule_retrieval.py", 129, "candidates() 汇合需求原文、概念、目录搜索和命中规则，构成这一轮允许选择的表与字段。"),
        ("reportprep/storage/schema_catalog.py", 78, "SchemaCatalog.search() 从 data/schema_catalog.json 的库、表、字段说明中找物理候选。"),
        ("reportprep/services/rule_library.py", 28, "RuleLibrary.search() 用触发条件与排除条件筛 data/portable_rules.json。显式 schema_only 会使用同一引擎并跳过公司规则。"),
        ("reportprep/services/rule_engine.py", 520, "_edges() 把适用的公司关联与目录键线索整理成候选边；结构线索见 relationship_evidence.py 的 structural_join_hints()。"),
        ("reportprep/services/rule_engine.py", 413, "再次调用模型，在本轮候选中选表、关联与运算；解析为 Choice，校验失败时可有限重试。"),
        ("reportprep/services/rule_engine.py", 581, "_materialize() 将 Choice 转为 graph_hints、semantics、evidence；结合角色、字段与键复核关系，保留待核问题。"),
        ("reportprep/services/calculation_scope.py", 384, "check_calculation_scope() 在组装步骤时核对日期、统计粒度和空值等条件，防止误用历史计算。"),
        ("reportprep/services/rule_engine.py", 467, "模型失败时可进入 _local_handoff()，根据现有证据给部分计划，或返回 needs_clarification。"),
        ("reportprep/services/calculation_preview.py", 143, "回到 _prepare_one() 后，apply_verified_preview() 在输入有足够数值依据时做初算，随后按 JSON Schema 校验计划。"),
    ])
    section("④ 选主通道，返回预处理 JSON", PROJECT, [
        ("reportprep/services/preprocessor.py", 248, "_combine_channels() 仅在双通道路径执行。结合改写是否可用、原问是否精确命中、真实追加答复等选主计划。"),
        ("reportprep/services/preprocessor.py", 319, "channel_trace 记录选择理由；顶层保存主计划，channels 用引用指回主计划或保留另一通道的结果。"),
        ("reportprep/models/contracts.py", 203, "MatchRequest 是返回类型。request 看原文及库名，graph_hints 看候选表和边，semantics 看粒度和步骤，open_items 看缺口。"),
        ("reportprep/api/app.py", 79, "preprocess() 把 processor.prepare() 的结果作为 HTTP JSON 响应返回。ready_for_match 表示可交给后续匹配。"),
        ("outputs/17-补卡测试/20261125-160342/auto-output.json", 929, "已有样例：17 号主计划命中 reviewed_full_request，选原问。"),
        ("outputs/17-补卡测试/20261125-160342/rules_only-output.json", 405, "同一案例的另一份历史返回：case_ids 为空，列出使用的独立规则，选澄清通道。"),
    ])
    section("⑤ 可选终点 · 从同一输入继续生成 SQL", PROJECT, [
        ("reportprep/api/app.py", 84, "POST /v1/generate-sql → generate_report_sql() 直接复用 processor.prepare(request)，随后在线程中调用 generate_sql()。"),
        ("reportprep/integrations/sql_generator.py", 19, "encode_plan() 取顶层主计划和参数，排除 channels 中的备选副本，把 UTF-8 JSON 压成 gzip。"),
        ("reportprep/integrations/sql_generator.py", 36, "generate_sql() 启动 Node 子进程，将主计划由标准输入交给 bin/sql.cjs ask --reportprep - --json。"),
    ])
    section("⑤ 续 · 跨入本机第一代图谱 SQL 生成器", SQL_HOME, [
        ("bin/sql.cjs", 31, "readReportPrep() 读取并解压计划；ask 分支在第 229 行取出 request.text 并检查执行条件。"),
        ("bin/reviewed-report.cjs", 16, "reviewedContext() 识别满足全部审定条件的 03、17 号 MySQL 计划。命中后走 generateReviewed()，否则检查是否须先澄清或补证据。"),
        ("bin/reviewed-report.cjs", 197, "审定分支 generateReviewed() 请模型绑定展示列，compileReviewed() 按原报表证据编译，validateDraft() 复核；结果标记 reviewed_report。"),
        ("src/database-sql/service.ts", 114, "通用分支 DatabaseSql.ask() 读取已导入的第一代数据集，复用经校验的字段绑定或调用 groundQuestion()。CLI 实际载入 dist 下编译后的 JavaScript。"),
        ("src/database-sql/retrieval.ts", 59, "groundQuestion() 为当前问题定位字段、值与关系并记录证据，证据充分才进入 SQL 生成。"),
        ("src/database-sql/sql.ts", 30, "generateSql() 让模型形成查询计划，调用 compilePlan() 编译，再独立审阅 SQL 和语义。"),
        ("src/database-sql/query-plan.ts", 61, "compilePlan() 将查询计划编译为 SQL 与参数。"),
        ("bin/sql.cjs", 278, "CLI 把结果写到标准输出。Python 适配器检查退出码、状态与 executed=false 后，API 返回 JSON。ready 有 SQL，其他业务状态给追问或缺项。"),
    ])
    section("对照 17 号已保存的一次 SQL 生成结果", PROJECT, [
        ("outputs/SQL结果对照/20261125-174806/17-final-plan.json", 1, "这次 SQL 测试使用的计划。"),
        ("outputs/SQL结果对照/20261125-174806/17-final-normal.json", 22, "返回状态是 ready，第 95 行是 executed=false。"),
        ("outputs/SQL结果对照/20261125-174806/17-generated.sql", 1, "该次测试留存的 SQL 正文。普通 HTTP 调用直接返回 JSON。"),
    ])
    section("旁路 · 需要跟需求澄清或离线建库时再打开", PROJECT, [
        ("evaluation/simulate.py", 120, "collect_dialogue() 是评测调用方的一种用法，负责与上游问答服务往返；它可以让 AI 模拟用户答复。"),
        ("reportprep/integrations/clarification.py", 114, "ClarificationSession.ask() 调独立澄清服务；payload() 打包首问、澄清结果与答复，送入上面的 HTTP 入口。"),
        ("reportprep/extraction/__main__.py", 99, "另一个 main：手动运行 python -m reportprep.extraction 才进入案例建库，build_evidence() 读取案例文字和第 3 节 SQL。"),
        ("reportprep/extraction/text_evidence.py", 119, "extract_mentions() 用 LangExtract 把词项定位回案例原文；建库命令的 --with-text 可启用模型提取。"),
        ("reportprep/extraction/sql_evidence.py", 123, "read_blocks() 用 SQLGlot 解析历史 SQL。文本与 SQL 结构证据默认写入 data/extraction_evidence.json。"),
        ("reportprep/extraction/portable_rules.py", 531, "compile_rules() 是独立的规则构建步骤，组合人工规则、案例、提取证据和目录，产出在线检索使用的 data/portable_rules.json。"),
    ])


if __name__ == "__main__":
    main()
