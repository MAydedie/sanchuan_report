# 赤峰三例留验

整案模板关闭后的四维分数、逐例失分和 DDL 对照见[无模板泛化实测](generalization/results.md)。

## 同首问的澄清消融

从同一批首问采集一次澄清对话。模拟用户只回答上游实际提出的问题，其答复和新增假设随对话保存。`--paired-sample` 在服务端独立运行一次单文本原问，然后将这份原问计划同时用于无澄清基线和双通道仲裁。相同输入只采样一次，便于判断改写实际改变了什么。已有的真实澄清对话可以用 `--frozen-dialogues` 重放。

```powershell
.\.venv\Scripts\python.exe -m evaluation.dual_run --requests evaluation/runs/20261125-dual-final/requests.json --out-dir evaluation/runs/new-paired --paired-sample
.\.venv\Scripts\python.exe -m evaluation.score_paired --run evaluation/runs/new-paired
```

训练评分对照来源文件指纹与第 3 节，逐项核对库、源表、关系和计算。留验的关系和计算需要按冻结细则复核，将每组复核写入该组的 `reviews.json` 后重新执行评分。19 号单列检验缺数据源的处理。完整数字与本次运行范围见 [双通道评估报告](runs/20261125-dual-final/评估报告.md)。

## 11 个建库案例和 3 个留验案例的配对评分

从项目根目录运行。评分只读磁盘，收集预测时应使用同版预处理器、相同首问和租户。保存两臂实际被选中的交接包，模拟用户只能看到对话。两臂共用一次原文计划时，还应在实验记录中注明。

```powershell
.\.venv\Scripts\python.exe -m evaluation.score_paired --run evaluation/runs/20261125-dual-v2
.\.venv\Scripts\python.exe -m evaluation.score_paired --run evaluation/runs/20261125-dual-final --shared-original
```

实验目录包括 `requests.json` 与 `without/predictions.json`、`with/predictions.json`。在两臂各自的 `reviews.json` 中按预测指纹保存三个留验案例所需的人工判分。输出 `paired-scores.json` 逐例列出四维得分和差值，各臂的 `training-scores.json`、`holdout-scores.json` 给出命中、漏项和分母。19 号缺来源负例单列。实验保留无计划或待澄清的记录，计入留验宏均值。一次对话、一次模型抽样只能描述本次差值。

建库评分器先查验 `training_oracle.json` 中每份原文件的 SHA-256，再从原报表第 1.1 节读取首问，从第 3 节审核过的行段重新解析 SQL。04 号包含主查询、明细聚合和人员查询三段，05 号排除明确未使用的一段，17 号的一段 SQL 包含明细与合计分支。库、表均按限定名核对。关系核对业务边、作用域别名和各个 JOIN 条件。计算核对可见的筛选、分组、参数守卫、运算类型、关键投影和业务动作。17 号还核对依赖顺序、九列去重、手续费、空集和合计行。分数采用 `200 × 命中项数 ÷ (参考项数 + 预测项数)`，因此漏报和误报都会扣分。普通业务步骤用操作名和事先审核的语义词组定位，换用同义表达时需要人工复核。分数覆盖的范围以报告里的 `scope` 为准。全量列顺序、所有排序、嵌套集合表达式完整等价性及执行所得数据行没有纳入该分数。

## 自动模拟用户并评价四个维度

启动本机需求澄清服务和 ReportPrep，从项目根目录运行以下命令。每次采集指定一个新的输出目录。

```powershell
.\.venv\Scripts\python.exe -m evaluation.simulate --out-dir evaluation/runs/new-run --jobs 3
.\.venv\Scripts\python.exe -m evaluation.judge --predictions evaluation/runs/new-run/predictions.json --output evaluation/runs/new-run/score.json
```

模拟用户只会看到本例首问和已发生的对话。澄清服务生成追问，模拟用户答复，直到获得最终改写或达到上限。`--max-questions` 默认 4；`--requests` 接受自定义问句文件。最终改写和首问共同提交给 ReportPrep。`dialogues.json` 记录了模拟用户新增的假设、交接输入与每例停止的阶段。如果 ReportPrep 再次要求澄清，该例标为未交付。

库名和候选表按结果集 F1 自动计分。关系和计算依据 `score_rubric.json` 与原报表第 3 节逐项复核。运行 `evaluation.judge` 时加入 `--reviews` 和逐项复核文件可得到完整成绩。在复核前这两项显示 `pending`。报告中保留每项证据、必需项、误报和分母。`evaluation.replay_check` 可另外检查建库正例的原表集合及已记录步骤的复现情况。

## 单文本接口核对

从项目根目录运行，保持本机 API 运行并已配置模型 Key。

```powershell
.\.venv\Scripts\python.exe evaluation\run.py --save-predictions evaluation\runs\predictions.json --output evaluation\runs\review.json
```

默认访问 `http://127.0.0.1:8791/v1/preprocess`。请求体只包含 `requests.json` 中的需求原文和租户。编号仅供本地对齐，参考答案在完成三条预测采集后载入。参考来自《赤峰-19报表_V1.0》对应文件第 3 节，文件名和行号记录在 `reference.json`。将本目录排除在经验库、提示词和检索目录之外。

已有独立 API 响应时可以离线重判。

```powershell
.\.venv\Scripts\python.exe evaluation\run.py --predictions evaluation\runs\predictions.json --output evaluation\runs\review.json
```

预测文件使用对象形式，键为 `10`、`12`、`18`，每个值为该需求的完整 API 响应。缺少预测可以留空或使用 `null`。缺 Key、模型不可用、协议无效均单列为无可用预测。接口返回的 `needs_clarification` / `needs_source` 是有效响应，这三例均为正例，因此其机器项不通过。

**机器项**检查结果库集合完全一致、限定库中的必要结果表全部进入候选、响应达到待匹配状态。12 号此问未指定原表口径、换表类型，18 号原 SQL 的表册没有参与展示，相关表另记为历史引用。报告列出额外候选，供图谱消歧和人工查看。

**人工项**核对粒度、角色、连接键、日期筛选、分支、计费与空值口径。核对材料含预测和参考。三例最终通过数留给评审者，机器项通过仅表示库表范围满足本轮条件。退出码 0 表示本批机器项全通过，1 表示有有效预测但机器项未全通过，2 表示输入错误或缺少可判定预测。
