# ReportPrep

赤峰报表需求预处理服务。调用方将用户的首轮原问和上游澄清结果一起提交。口径明确后，ReportPrep 输出交给全库知识图谱的逐请求匹配计划。图谱可按库、表、列和连接条件查找真实节点，SQL 生成组件可以沿用同一份计划中的粒度、计算顺序和展示口径。

## 本机启动

本机项目已包含独立 Python 环境，直接在 PowerShell 运行。

~~~powershell
Set-Location 'D:\三川\我的项目\ReportPrep'
.\.venv\Scripts\python.exe -m reportprep
~~~

打开 [本机接口文档](http://127.0.0.1:8791/docs)。`POST /v1/retrieve` 可直接试用。默认模型为 `deepseek-flash`。[DeepSeek 模型文档](https://api-docs.deepseek.com/quick_start/pricing/)

**复制给其他人运行。** 收件人在 Windows 上解压项目，安装 [uv](https://docs.astral.sh/uv/getting-started/installation/) 后双击 `start.cmd`。首次启动会提示在本机终端输入自己的 DeepSeek Key，输入时屏幕隐藏字符。模型调用计入该 Key 所属账户。在新的电脑或 Windows 用户下请重新设置。若要只使用本地检索，可以运行上面的 Python 启动命令。

**凭据管理。** `config/settings.toml` 保存模型和地址。当前用户的密文另存于 `%LOCALAPPDATA%\ReportPrep\deepseek.dpapi`。新设或轮换时运行 `.\.venv\Scripts\python.exe -m reportprep.credentials set`，查询状态使用 `status`。旧版 TOML 的明文可用 `migrate` 迁移，回读校验成功后移除旧值。服务端显式设置的 `DEEPSEEK_API_KEY` 环境变量优先。Windows 凭据仅用于官方 DeepSeek HTTPS 地址。

Windows DPAPI 保护磁盘上的凭据，持有该 Windows 用户运行权限的程序有能力解密。若业务要求所有人共用同一提供方 Key，应将模型调用放在持有人控制的服务端。[Microsoft DPAPI 说明](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)

如需在另一个环境安装，从项目根目录运行 `uv sync --locked --extra extraction`。仅部署在线 API 时可用 `uv sync --locked` 并携带 `data` 目录和本地配置示例。

## 接口和示例

| 入口 | 读入 | 返回 |
| --- | --- | --- |
| `GET /health` | 无 | 服务版本和存活状态 |
| `POST /v1/retrieve` | 首轮原问、上游澄清结果，可选报表名 | 澄清完成后召回案例、公司规则、物理库表候选及命中原文 |
| `POST /v1/preprocess` | 同上，可选已知参数和运算输入 | 经过本地证据和 JSON Schema 校验的匹配计划 |
| `POST /v1/generate-sql` | 与 preprocess 相同的请求 | 选定主计划直接进入本机第一代图谱 SQL 生成器，返回 SQL、澄清问题或缺少的来源依据 |
| `POST /v1/preprocess/compare` | 首问和可选澄清 | 共用一次原问预测，对照原问与双通道交接结果 |

### 直接生成 SQL

在接口文档中选择 `POST /v1/generate-sql`，可使用下文相同的请求示例。ReportPrep 将选中通道的主计划以 UTF-8 JSON 和 gzip 通过标准输入传给 SQL 生成器。步骤依赖、适用条件、参数、空值、展示、候选来源、出处和待核项随主计划传递。保存的完整 0.1 计划也能在生成器目录用 `sql.cmd ask --reportprep "计划.json" --json` 读取。

服务使用本机 `三川/sql生成器/database-sql-backend-source-20261124/database-sql-backend-source` 和生成器当前默认数据集。其他部署可在启动 ReportPrep 前设置 `REPORTPREP_SQL_HOME` 与 `REPORTPREP_SQL_DATASET`。上游预处理与下游生成共用 ReportPrep 的 DeepSeek 配置。通用图谱检索使用智谱 `embedding-3` 的独立凭据。

03、17 号的审定原问可以直接附带原报表声明的筛选参数。生成器将显示列、去重字段、固定条件和合计方式与本地案例证据核对，返回 `generationMode=reviewed_report`。响应的 `parameters` 列出绑定项，`unavailableParameters` 指出当前库表缺少字段的筛选项。17 号的 `hm`、`kh` 传入非空值时会返回具体缺少的原字段。通用规则路径可通过 `planning_mode=rules_only` 单独试验。

`ready` 表示通过静态校验并返回 SQL，`needs_clarification` 返回业务追问，`insufficient_evidence` 返回图谱证据缺口。可在 `requestId` 对照上游请求。生成器只产出 SQL。

### 新需求与历史复现

在请求里设置 `planning_mode` 即可切换。同一选项作用于原问和澄清两路。默认使用 `auto`，也可通过进程环境变量 `REPORTPREP_PLANNING_MODE` 更改服务默认值。

| 模式 | 在线使用的业务依据 | 适用情况 |
| --- | --- | --- |
| `auto` | 完整审定需求、明确要求按具名原版复现的请求，以及已核实的缺数据源报表可走历史流程。其他需求走独立规则组合。 | 日常使用 |
| `rules_only` | DDL 表列与键、11 个建库正例提炼的独立规则、当前需求。彻底关闭整案检索及模板回放。 | 检查换说法、换口径或未见过的新业务 |
| `schema_only` | 当前需求、DDL 表列与键、模型通用语言能力 | 检查没有公司案例经验时能做到什么程度 |
| `templates` | 历史案例检索、复现或已有组合流程 | 按原版行为复测 |

例如，提交 `{"planning_mode":"rules_only","text":"按周汇总已完成的仓库调拨笔数，按调出仓库分组。"}`。在返回的 `match_trace` 查看实际模式和本次采用的规则 ID，案例列表在无模板模式始终为空。`POST /v1/retrieve` 提供本地候选，正式预处理还会让模型把需求拆为业务概念，分别查找实体、角色和计算依据。

例如，用户要求“列出补卡流水和经手人姓名”时，可在 `graph_hints.role_lookups` 查看对应流水、人员库实体、姓名字段及依据。即使模型只选中了流水，服务也会保留经过本地证据核对的目标候选。若只有组织字段的注释，`key_pairs` 可以为空，水厂所属层级和匹配键交给图谱确认。历史记录中的批量查询、脚本映射等关系会保留两端操作列及关系用途。

用户更改日期、分组或空值口径时，`semantics.requested_scope` 保存能在原问定位的约束，`semantics.steps` 列出通过校验的候选运算。已发现冲突的步骤和依赖它的后续运算进入 `semantics.pending_steps`，每项附上业务原话与原因。调用方可以把待核项与可用的库表候选一起交接给图谱。

独立规则从 11 个正例编制，共 25 条表与业务对象映射、38 条关系和 35 条运算，各自保留适用条件和来源行号。表候选携带它承担的业务角色和命中的需求原话，供规划器选择。只有单据名称且缺少指标或行含义时，规则模式会先追问。10、12、18 保留作诊断，19 是无数据源对照。部署无模板模式只需数据目录内的 `schema_catalog.json`、`schema_keys.json`、`portable_rules.json` 和 `contracts/match-request.schema.json`。纯 DDL 模式还可省略规则文件。凭据与运行环境仍沿用本机启动配置。

逐笔手续费预览可使用 `known_values.detail_count`，也可使用原问里明确的实际去重笔数。需要同时有适用的单价和合计步骤，笔数或单价互相冲突时跳过数值预览。模型异常时可查看 `match_trace.diagnostics` 的阶段、HTTP 状态或结构错误。具备本地证据时可交接初步候选，其余情况保留原问供重试。

更新审核过的独立规则后运行 `python -m reportprep.extraction.portable_rules`。重建全库键目录时使用与表目录相同的两份 DDL，运行 `python -m reportprep.storage.schema_keys <DDL1> <DDL2> --output data/schema_keys.json`。部署时将同一快照的表目录和键目录一起发布。

多人签字、同名实体分组、全组金额为空时求均值等情形的实际表现，见[业务角色与计算口径配对评估](evaluation/generalization/role-scope/final-results.md)。

完整主键、唯一键、外键与关系角色分别记录。模型提出却没有结构或历史依据的连接只保留业务意图，供图谱继续核定。`ready_for_match` 表示可以进入图谱匹配，`semantics.partial` 和 `open_items` 标出当前缺项。模型 HTTP 故障由 `match_trace.diagnostics` 记录，当本地证据足够时会返回部分计划。

`initial_request` 取第一条用户消息。每次提交它时，服务都会独立分析首问。`clarification_result` 接收上游本轮响应，有可用改写时另建一份计划。单独传 `text` 即可走单文本入口。

| 上游 `answer_type` | ReportPrep 的处理 | 输出中的 `request.text` |
| --- | --- | --- |
| `rewritten_question` | 并行分析首问和改写。已有真人答复时优先采用有证据的澄清计划。完整命中审定首问且没有真人追加条件时可沿用原版 | 选中通道的原文 |
| `clarification_question` | 保留追问，独立分析首问。同一对话有上次有效改写时也分析该版 | 选中通道的原文 |
| 超时、非法 JSON、不可读内容 | 标记本轮异常，使用上次有效改写或首问继续 | 选中通道的原文 |

`channel_trace.selected` 表示主计划来自哪一路，`channels` 保留两路状态及备选计划。相同文本只处理一次。`open_items` 保留待核事项。有真实用户新答复，但当前可用计划尚未覆盖这些答复时，主计划标为待确认。完整复现支持 11 个已审定的完整历史需求，只容许有限的排版差异；改数字、筛选、粒度或只给标题都会走常规检索。

下面的连接示例在每一轮沿用同一个 `ClarificationSession`。跨进程恢复时从该对话保存的检查点恢复首问与最近有效改写。

~~~python
import asyncio
import httpx
from reportprep.integrations.clarification import ClarificationSession

async def main():
    first = "把欠费户拉出来，带户号、户名和余额。"
    session = ClarificationSession(first)
    messages = [{"role": "user", "content": first}]
    async with httpx.AsyncClient(trust_env=False, timeout=150) as client:
        await session.ask(client, "http://127.0.0.1:8000/v1/question-understanding", messages)
        plan = await session.preprocess(client, "http://127.0.0.1:8791/v1/preprocess")
    print(plan["channel_trace"], plan["open_items"])

asyncio.run(main())
~~~

也可以把下列 JSON 粘贴到接口文档的 `POST /v1/preprocess → Try it out`。`detail_count` 表示调用方已经确认的、按原报表九个展示列整行去重后的记录数。尚未知晓时省略 `known_values`。

~~~json
{
  "initial_request": "给我看看赤峰的补卡明细和合计。",
  "clarification_result": {
    "answer_type": "rewritten_question",
    "content": "按赤峰补卡报表原口径，列出每次补卡的户号、户名、地址、旧卡号、用水类别、手续费、补卡时间、操作员和备注，并给出合计。"
  },
  "tenant": "851315",
  "planning_mode": "templates",
  "known_values": {"detail_count": 2}
}
~~~

原版 17 号被选中时，`request.result_databases` 包含 `db_yzl2_tenant_851315` 和 `db_user_center`。操作员经补卡流水的创建人关联到人员库。`graph_hints` 给出五张表和四条连接。`semantics` 保留固定筛选、可选条件、明细去重、合计和输出列位置。按该案例每行 30 元，示例给出 60 元。明细数为 0 时笔数为 0，手续费合计遵循原 SQL 的 `SUM` 语义，返回 `null`。已知数缺省时保留符号表达式。

`status=ready_for_match` 表示可以交给图谱核定。`needs_clarification` 会列出仍待澄清的问题。`needs_source` 表示缺取数依据，例如 19 号空壳报表。每个候选使用请求内的引用标识，最终图谱节点 ID 由下游返回。表的 `selector` 使用第四代的 `X.TableAnchor` 属性，表内列名与表成对传递，普通连接使用 `X.JoinSpecification`，带转换或分支的关系可携带表达式提示。第四代服务中的 `/api/upload` 是整套架构与图数据的批量入口，逐请求交接格式见 `data/contracts/match-request.schema.json`。第一版把结果返回调用方，由调用方传给图谱匹配组件。

## 模块与经验库

| 路径 | 职责 |
| --- | --- |
| `config/`、`reportprep/config/` | 用户可编辑的 TOML、配置读取和校验 |
| `reportprep/models/`、`reportprep/api/` | 输入输出模型、HTTP 路由 |
| `reportprep/llm/` | DeepSeek JSON 客户端、超时与错误处理 |
| `reportprep/extraction/` | 提取原文词项、对齐出处、解析第 3 节 MySQL 和报表模板条件 |
| `reportprep/storage/` | 将 DDL 中的全限定库表名、字段名和注释编成可检索目录 |
| `reportprep/services/` | 检索公司经验、组装模型候选、验证模型选择、生成匹配和运算计划 |
| `data/` | 公司规则、案例卡、来源文档、抽取证据、物理表结构及交接协议 |
| `evaluation/`、`tests/` | 独立留验输入与评分工具、关键路径自动检查 |

经验库使用版本化 JSON。`data/knowledge.json` 记录“出现什么需求 → 员工选哪些库表 → 用什么关系、粒度和计算 → 哪些条件限制复用 → 原文行号”。其中 11 个正例提供 8 条带出处的规则，19 号单独记录数据集缺失。`data/extraction_evidence.json` 保存工具提取的证据。SQL 的筛选、连接和数值常量由案例提供，LangExtract 的模型输出只接纳可以在原文定位的词项。在线模型从候选中选择案例、规则和操作，服务按本地证据组装交接结果。新需求可组合操作，并将原文明确要求的动作附在步骤中。

`data/schema_catalog.json` 来自本机赤峰两份 DDL 快照的 650 个表结构，覆盖赤峰业务库和人员组织库。它给模型提供经验案例之外的物理名称和字段注释。目录命中是一条待图谱核定的库表线索，表之间的业务关系另有证据来源。在线模型请求包含已澄清需求、入选案例与候选表结构，预处理过程中无需连接业务库。

后续出现多租户、多人维护、频繁发布或本地扫描延迟时，可把案例、规则、来源和表目录迁入 PostgreSQL。为 `(租户, 库名, 表名)` 和规则版本建索引，计算步骤和限制条件保留 JSONB，按版本发布并保留行号与文档指纹。API 和图谱交接协议可继续沿用。

当前证据包中，文档第 2.2 节提供了 42 个员工处理步骤和 4 条业务备注，原文词项共 286 处，第 3 节共有 14 段 SQL。对于新的跨库组合需求，模型可将“业务流水对应的操作员”这样的需求原话与两端候选表一同交给图谱。返回结果标明待匹配，保留原文位置，连接字段由图谱核定。

17 号的五张表已通过 Navicat 的“三川备份（本机导入）”连接查询本地表元数据核对。业务库中有 `tb_card_record`、`tb_arc_client_info`、`tb_arc_client_price`、`tb_alg_fee_price`，人员库中有 `tb_sys_user`。

## 重建证据与留验

~~~powershell
.\.venv\Scripts\python.exe -m reportprep.extraction
.\.venv\Scripts\python.exe -m reportprep.extraction --case 17 --with-text
~~~

第一条在本地用公司词表和 LangExtract 对齐原文，并用 SQLGlot 解析建库案例第 3 节，更新全量证据。第二条通过已配置的 DeepSeek Flash 执行 LangExtract 模型抽取，单独输出 `data/extraction_17.json`，可用 `--output` 指定试验产物。只有完整构建才会写回默认全量证据。数据源为 `data/sources/`，通过 `--source-dir` 可选择同布局的原始 Markdown 目录。[LangExtract](https://github.com/google/langextract) · [SQLGlot](https://github.com/tobymao/sqlglot)

`python -m reportprep.storage.schema_catalog <DDL文件1> <DDL文件2> --output data/schema_catalog.json` 可从带全限定库表头注释的同类导出文件更新物理目录。线上流程按下一次请求读取新的经验与目录版本。

11 个建库正例为 02、03、04、05、06、08、11、14、15、16、17。10、12、18 保留作诊断，均未写入模板。评分器先收集预测再读取参考答案。库表按全限定名核对，关系、粒度、计算和空值语义按冻结细则核查。[无模板泛化实测与失分明细](evaluation/generalization/results.md) · [留验命令与判分说明](evaluation/README.md)

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
~~~

