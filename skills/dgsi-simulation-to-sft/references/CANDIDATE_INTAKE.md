# 从可见证据构建卫星故障诊断候选

本流程只接收未正式划分的 `LITERATURE_DERIVED_SYNTHETIC` 集合。L0 是来源事实卡，L1 是经过来源绑定的任务包。每条任务让模型解释上游机器诊断，结合日志、构型、工况和可用历史形成二次研判。原始遥测仍由上游算法处理。

## 1. 检查任务覆盖

在项目或工具包根目录使用 Python 3.11 及以上版本。每次运行指定一个尚不存在的输出目录。建议使用本地受控目录，避免将日志、生成结果或审核身份提交至公开仓库。

```bash
python -m pip install -r requirements-validation.txt
python scripts/run_dgsi_skill.py coverage --collection evaluation/closeout_20261119/fixtures/l1_collection.json --source-facts evaluation/closeout_20261119/fixtures/l0_source_facts.json --output .local/coverage
```

查看 `source_coverage.json`。同一事件族、主文献、知识文献、历史来源及复用的历史编号会把任务连接起来，间接连接的任务也归入同一簇。这里保守统计 L1 原始上下文的潜在暴露，包含后续可能隔离的内容。簇号只在本批内有效。

- `uncovered_task_types` 给出整个集合缺少的任务。四例演示缺少下一步核查与交接摘要。
- `single_cluster_task_types` 给出只在一个来源簇内出现的任务。补采时应优先寻找独立来源。对同一事件多次改写不会增加来源覆盖。
- `clusters[].lost_task_types` 只统计假想留出该簇后才消失的任务。`missing_task_types_after_holdout` 还包括原先就缺少的任务。

该计算不会分配训练、验证或测试集。来源簇之间仍可能有无法从 ID 识别的关联，正式划分前还需核对别名、构型与来源。

## 2. 准备生成请求

```bash
python scripts/run_dgsi_skill.py prepare --collection evaluation/closeout_20261119/fixtures/l1_collection.json --source-facts evaluation/closeout_20261119/fixtures/l0_source_facts.json --output .local/prepare
```

只向生成方提供 `generation_requests.jsonl`、`response.schema.json` 及本次可选的 `authoring_recipe.json`。不要提供 L0/L1、原有答案、协调员文件、已有回包或评审记录。生成器由使用者选择，命令本身不发起模型调用。

按以下要求逐案生成，每个请求返回一行 UTF-8 JSON 对象。

1. 原样复制 `request_id`、`shared_input_sha256`。按所附 schema 写入对象 `formal_target`，不添加外层 messages、说明或 Markdown 围栏。默认使用原指令，不能自行换题。
2. 区分日志观测、上游推断、未附原件的证据编号与独立复测。排名分数不能作为百分比概率。分别写明故障源候选、受影响对象、可能反证、缺证及结论确定程度。
3. 结构化引用逐项填写完全匹配的可见 ID。历史仅用于 `historical_experience_relevance` 的迁移性分析。被阻断的历史不填入该数组，在不确定性说明中记录阻断的影响。历史复用任务对每个可用案例说明迁移限制。
4. 处置只计入针对当前事件且有相应记录的措施。已执行动作须引用当前日志。前序事件的处置保留在时间线。未记录时使用 `NOT_RECORDED` 和空数组。新的核查建议写入 `follow_up_actions`，说明优先级、证据需求及可能改变的判断。
5. 若使用 `--recipe evolve`、`select` 或 `evolve-select`，另按 [指令设计约定](INSTRUCTION_REFINEMENT.md) 返回 `method_record`。回收时使用相同选项。程序依据该记录计算有效指令，生成过程和评分不会写入三消息预览。

历史命中必须声明可信的可用、核验时间及非空来源引用，两个时间均不得晚于研判截止时点。未通过时间检查时只显示阻断原因，编号保存在协调员映射中。旧版含受阻编号的请求哈希会发生变化，须重新准备和生成，不得手工替换哈希沿用旧答案或评分。该检查无法认证时间声明的真实性。

## 3. 回收并检查

将生成方的完整回包保存为 `.local/responses.jsonl`，用生成时同一版本和顺序的 L0/L1 重新构造输入。

```bash
python scripts/run_dgsi_skill.py intake --collection evaluation/closeout_20261119/fixtures/l1_collection.json --source-facts evaluation/closeout_20261119/fixtures/l0_source_facts.json --responses .local/responses.jsonl --output .local/intake
```

回包可乱序。空行、重复键、非有限数值、缺行、重复或未知请求、输入哈希不一致、未登记的指令改写和不可解析的证据引用均会使整批校验失败。校验失败返回码为 2，不写出部分候选。错误中的 `RESPONSE_LINE_N` 指文件行号，`REQUEST_N` 指原任务顺序，均从 1 开始。

| 文件 | 使用方式 |
|---|---|
| `status.json` | 查看任务分布、处置判断分布、受阻历史条数及审核状态。 |
| `review_inputs.jsonl` | 供独立评阅。含原可见输入、实际指令和本次生成的报告，隐藏方法、内部评语和 L1 原答案。 |
| `review_contract.json` | 说明十个维度、关键失败代码及回填字段。 |
| `coordinator/bindings.json` | 仅协调员保存。绑定任务、来源、集合、请求、生成方法及候选指纹。 |

结构检查只能判断引用是否存在、类型是否合规。日志是否真的证明某项行动针对本事件、ML 候选是否得到独立支持、自由文本是否越过证据范围，都需要逐条审阅。输入哈希仅验证可见内容匹配，不能证明生成者确实只看过该内容。

## 4. 可选的双份 GPT 辅助评阅

两个隔离会话分别读取同一批 `review_inputs.jsonl` 和 `review_contract.json`，不读取彼此的评分。每个会话每案回一行，复制四个绑定字段，并填写 `reviewer_kind`、`reviewer_token`、`scores`、`critical_failures`、`recommendation`。合并两份原始 JSONL，在上一步命令中增加 `--reviews .local/reviews.jsonl`，同时更换输出目录。保留原始文件以便复核。

每个候选须有两个不同的非空 GPT 评阅标识。仅当两者均选 ACCEPT、无关键错误且每个维度都大于零，才进入 `reviewed_preview_messages.jsonl`。分歧保存在 `coordinator/gpt_review_report.json`。任何指令、目标或关联来源变化后，旧评阅不再适用。标识和指纹不能认证评阅身份或会话独立性。

预览始终标记 `preview_only=true`、`split=null`、`export_authorized=false`。来源授权、脱敏、领域专家裁决、独立留出和训练许可仍由外部流程决定。

## 5. 离线验证

在工具包根目录可运行以下测试。测试中的模拟评分仅用于验证软件分支。

```bash
python -m unittest discover -s tests -p "test_candidate_intake.py" -v
```

完整仓库另含 21 条面向六类任务的中文开发草稿。参见仓库 `evaluation/diagnostic_intake_dev/README.md`。独立工具包仅包含四例演示输入，未收录该外部候选集。
