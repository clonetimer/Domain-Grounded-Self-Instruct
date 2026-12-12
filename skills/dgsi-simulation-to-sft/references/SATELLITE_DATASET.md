# 构建卫星故障诊断微调候选批次

在完整仓库或便携工具包根目录运行。使用 Python 3.11 或以上版本。各阶段使用新的本地目录，禁止覆盖上一批。以下命令适用于 PowerShell 和 Bash，程序不调用外部模型。

## 1. 准备问题与补采清单

```bash
python -m pip install -r requirements-validation.txt
python scripts/run_dgsi_skill.py build --collection evaluation/closeout_20261119/fixtures/l1_collection.json --source-facts evaluation/closeout_20261119/fixtures/l0_source_facts.json --output .local/questions
```

随包四例只用于检验流程。处理新批次时，分别替换 `--collection` 与 `--source-facts` 为同一批合规 L1 任务集合与 L0 事实卡文件。仅接收未分配正式集合的文献衍生合成任务。未经审核的任意新指令、真实记录、仿真运行凭据和原始遥测不能直接代入。不要删字段、更换来源标识或把原始材料改标为合成来规避检查。

用 [事件采集模板](../templates/EPISODE_INTAKE_TEMPLATE.md) 逐个登记拟补入的事件。该表含受限内容，仅协调员保存，不能直接作为模型输入。

先读 `dataset_card.md`，再看 `coordinator/acquisition_plan.json`。按来源簇缺口从高到低补采。默认每类至少 2 簇，用于发现留出一个来源后可能失去的能力，可用 `--min-clusters 3` 调整。该数值仅用于采集规划，不决定评审或准入。补采应当另查原始来源，核实新增材料是否通过共享论文、历史编号或事件族与已有来源重新连通。合并材料后重跑全批，不能跨批直接拼接簇号。

| 发现 | 具体处理 |
|---|---|
| 历史复用题存在，却没有可见历史 | 保留拒绝迁移题。另找有可核验时间、历史结论及构型边界的材料。不得把论文发表时间直接当作案例核验时间。 |
| 核查建议只来自一个簇 | 从其他事件族收集候选解释、可对照的日志及工况限制，要求说明下一条证据能排除什么。 |
| 交接摘要集中于单一分系统 | 补采其他分系统的截止时点、已做检查、未知项和复核任务。未提供责任人和时限时留作未知。 |

构型中的分系统可多选。统计表只显示预设分系统代号，未知值归入 OTHER。簇号 C 和证据组号 E 仅在当前批次内有效。相同 `input` 逐字段比较，忽略外层案例号和指令，保留数组顺序、内部 ID 与正文。相同证据可以承载不同诊断任务，同任务重复输入或相同输入分属不同来源簇会阻断整批。语义相近和改写过的重复材料需要另行核查。

## 2. 生成候选并回收

只将 `.local/questions/generator/` 提供给授权生成方。请其遵循 `authoring.md`、读取 `generation_requests.jsonl`，按 `response.schema.json` 逐条返回结果。保存为 `.local/responses.jsonl`。选择非默认策略时，生成和回收命令都要附相同 `--recipe`，另按 `authoring_recipe.json` 返回 `method_record`。

```bash
python scripts/run_dgsi_skill.py build --collection evaluation/closeout_20261119/fixtures/l1_collection.json --source-facts evaluation/closeout_20261119/fixtures/l0_source_facts.json --responses .local/responses.jsonl --output .local/candidates
```

在完整仓库中，可跳过新生成，直接核对既有 21 条合成草稿。便携包不含这批外部样本。

```bash
python scripts/run_dgsi_skill.py build --collection examples/l1_literature_synthetic_task_packets_c2_coverage_candidate_2026-11-18_r1.json --source-facts examples/l0_public_literature_fact_cards_c2_content_corrected_2026-11-18.json --responses evaluation/diagnostic_intake_dev/responses.jsonl --output .local/rev1_build
```

回包检查失败时，按返回的行号或请求序号修正原始材料，再从匹配的 L0/L1 重建。不得手改哈希或从旧参考目标抄写。查看 [回包字段与错误含义](CANDIDATE_INTAKE.md)。其中 `prepare` 和 `intake` 为独立命令，文件层级与 `build` 不同。使用 `build` 时以下表为准。

## 3. 评阅与复查

将新构建的 `reviewer/` 提供给两个隔离的辅助评阅会话。按本批 `review_contract.json` 的十维、每维 0–2 分规则评阅，不能混用历史人工评审表。仅在用户授权并取得真实回执后，将两份 JSONL 合并，给回收命令再加 `--reviews .local/reviews.jsonl`，更换输出目录。评阅标识必须不同。只有两者均接受、各项分数均非零且没有关键失败时，才生成该条三消息开发预览。原始评阅意见妥善保存在受限目录中。

| 输出 | 使用者与用途 |
|---|---|
| `reviewer/review_inputs.jsonl`、`review_contract.json` | 评阅方核对原可见输入、实际指令及新生成的目标，按十维规则反馈。 |
| `coordinator/candidate_index.jsonl` | 协调员按 request_id 对应请求，按 trial_id 关联评阅。查看来源簇、证据组、历史状态、回包指纹和复核提示。 |
| `coordinator/source_packet_manifest.json`、`bindings.json` | 核对原始 L1 任务与来源绑定。原任务的指纹不代表新答案已获专家批准。 |
| `coordinator/gpt_review_report.json`、`reviewed_preview_messages.jsonl` | 仅双评后出现。检查分歧和需修订行。预览中的 split 为空，禁止用于训练。 |
| `coordinator/batch_manifest.json` | 记录工具版本、策略、规划目标和除清单自身以外的输出文件 SHA-256，方便归档与核对。 |

复核提示分别检查被隔离历史的引用、硬件迁移限制、上游正常或质量异常的解释范围、确诊证据、当前事件的实际动作、冲突证据与评阅分歧。没有提示不等于判定正确。双评通过也不证明授权、专家身份、知识正确性或实际微调收益。
