# 21 条卫星诊断中文候选报告

**合成开发样例，待独立评阅。** 本目录中的 `responses.jsonl` 是对既有 REV1 任务重新撰写的 21 条中文候选答案。每行有请求编号、可见输入哈希和结构化诊断报告。它们复用原有事件，没有增加独立事故、上游运行或真实飞行记录。未给这些回包配置任何专家签名、双评成绩、正式划分或训练许可。

可先打开[21 条中文候选核对册](DGSI-21-Review.md)，逐案对照可见日志、机器诊断结果、候选报告与后续核查建议。

## 构建微调候选数据集

先查看[数据集说明与补采顺序](DATASET_CARD.md)。对照 003 与 013、008 与 014 可发现，同一组输入分别承担两种任务。012 只验证在历史时间依据不足时拒绝迁移。原任务、回包和参考比较保持不变。

按[新版构建指南](../../skills/dgsi-simulation-to-sft/references/SATELLITE_DATASET.md)的 21 条复现命令运行 `build`，可在 `.local/rev1_build/` 下得到数据集说明、候选索引、评阅文件与校验清单。下列两个旧命令也可单独使用。

## 从完整仓库复现

在仓库根目录安装依赖。下列命令会分别写入两个新目录，全部离线执行。

```bash
python -m pip install -r requirements-validation.txt
python scripts/run_dgsi_skill.py coverage --collection examples/l1_literature_synthetic_task_packets_c2_coverage_candidate_2026-11-18_r1.json --source-facts examples/l0_public_literature_fact_cards_c2_content_corrected_2026-11-18.json --output .local/rev1_coverage
python scripts/run_dgsi_skill.py intake --collection examples/l1_literature_synthetic_task_packets_c2_coverage_candidate_2026-11-18_r1.json --source-facts examples/l0_public_literature_fact_cards_c2_content_corrected_2026-11-18.json --responses evaluation/diagnostic_intake_dev/responses.jsonl --output .local/rev1_intake
```

打开 `.local/rev1_intake/review_inputs.jsonl` 对照输入与本批答案。预期状态为 `PENDING_GPT_ADVISORY_REVIEW`，21 条已回收、3 条历史命中受阻、0 条已评阅预览、0 条正式 SFT。切勿向新生成会话提供本目录的答案。自有材料的准备、评分及校验方法见 [中文指南](../../skills/dgsi-simulation-to-sft/references/CANDIDATE_INTAKE.md)。

## 哪些任务需要补采

| 二次研判任务 | 任务数 | 涉及的来源簇数 |
|---|---:|---:|
| 综合诊断 | 11 | 6 |
| 历史案例复用 | 1 | 1 |
| 冲突协调 | 2 | 2 |
| 证据充分性 | 5 | 4 |
| 下一步核查 | 1 | 1 |
| 交接摘要 | 1 | 1 |

9 个事件族关联 7 份主文献。按原 L1 上下文连通关系得到 6 个来源簇。假想移除 C01 后，历史复用和下一步核查都没有剩余样本。移除 C02 后，交接摘要没有剩余样本。优先从其他独立来源为这三类任务补采，并为历史迁移补齐可信时间、硬件适用性及结论状态。该分组不构成正式留出。

## 内容与核查边界

候选按默认指令和隔离后的可见输入撰写，经 AI 辅助编辑和程序校验。没有重新评分或改写旧版 L0、L1 与冻结实验。下列口径是本批草稿采用的编辑判断，仍待专家复核。

- 002 区分功率指示的局部上升与相对基线的功率损失。时段和基准未知时，暂不把前者定为直接反证。
- 009 将针对早期疑似污染的动作保留在时间线。对随后出现的供给异常，记录为未见纠正处置。004、006、012、020 记录了各自当前事件的行动，已执行不代表恢复。
- 012 因缺少可信时间而拒绝迁移。016 区分监测通道、机器推断和独立地面载波观测。017 分别保留两个湿度条件下的试验结论。
- 019 将整机输出下降与器件失效机理分开。020 不凭短时指标回落签署恢复。021 在轮号和时间窗错配时，同时保留对故障与正常状态的判断。

以上回包用于开发、证据核对和评阅流程测试。无受控下游训练结果，不能由样本数量或程序通过率推断模型准确率。
