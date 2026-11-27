# 泛化对照的运行与复核

[实测总表、逐题失分与补充确认](results.md)

在项目根目录运行。单文本相同、租户相同，模式之外不传历史案例编号、评分标准或真实 SQL。运行前冻结的题和判分细则见 challenge.json 与 protocol.md。不要将本目录加入知识库、向量索引或提示词。

```powershell
.\.venv\Scripts\python.exe -m evaluation.generalization.collect --mode rules_only --url http://127.0.0.1:8791 --jobs 2 --stop-after-errors 2 --output evaluation/generalization/my-run/rules.json
.\.venv\Scripts\python.exe -m evaluation.generalization.collect --mode schema_only --url http://127.0.0.1:8791 --jobs 1 --stop-after-errors 2 --output evaluation/generalization/my-run/schema.json
```

首个命令收集 23 个输入，第二个仅收集 3 个已知诊断样本。相同输出路径不能重复使用。检查每个返回的 planning_mode 和 case_ids。采集时遇到上游问题，保留所有已发请求及技术失败，再区分错误、有效弃答与已给出可评分交接的案例。停止发送的行保留 not_sent_after_failures 标记。

关系与计算需按冻结细则对实际包逐条评定，可参照 run/ 中按预测指纹绑定的 reviews.json 同类文件。使用 `python -m evaluation.generalization.score --predictions <预测文件> --reviews <相应评定文件> --output <评分结果>` 重算。原始独立 3 例的 0/0.5/1 及额外项扣分使用项目既有评分器。语义审核由本次评测者完成，未做多人复核。

run/ 保存旧项基线和初版规则实测。旧项基线的 11+3+1 来自上轮冻结的同首问单路交接，新题来自原有服务的实时采集。run-final/ 保存迭代期间的第二轮，其中连续技术失效与已独立确认的模型服务计费错误同时出现；原始 API 汇总错误不能证明每条都出自 HTTP 402。run-restored/ 保存计费恢复后的重新采集。不同轮次的有据选择仍可能受模型独立采样影响。
