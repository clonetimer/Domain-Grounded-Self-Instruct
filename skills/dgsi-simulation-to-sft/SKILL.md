---
name: dgsi-simulation-to-sft
description: 构建、扩充、审核卫星与航天器故障诊断大模型微调候选数据集。用于把授权文献、在轨或试验日志、仿真记录、上游诊断与运行上下文整理为可追溯的事实卡和诊断任务，生成中文指令与证据约束答案，核查历史泄漏、来源覆盖、重复样本和评审结果。支持加热器、太阳阵和下传速率的单变量配对样本构建与留出评测。Use for spacecraft fault diagnosis SFT dataset construction, evidence-grounded instruction generation, coverage planning and candidate review.
---

# 卫星故障诊断微调候选数据集构建

版本 `0.3.0-dev.3`。面向接收上游检测结果的二次研判模型。用工程师在研判时能看到的证据构造问题，用结构化诊断报告作为候选答案。保留不确定性，也收集应当拒绝迁移、要求补证和无法定位的案例。

## 先按材料选择入口

| 已有材料 | 立即执行 | 应交付 |
|---|---|---|
| 文献、设计说明、试验报告或事件记录 | 按下方 INGEST 建立来源台账，提取可定位的事实，逐事件选任务 | L0 草稿、证据缺口、可构造的任务和受限材料清单 |
| 配对诊断样本或独立留出场景 | 读 [配对指南](references/PAIRED_APPLICATION.md)，运行 `paired-build` | 开发候选，或不含答案的留出题面 |
| 已冻结的配对批次与模型回包 | 运行 `paired-score`，仅留出批次可加 `--baseline` | 单题、整组、状态转换、差额评分与正文复核队列 |
| 已绑定来源的文献合成 L0/L1 | 读 [构建指南](references/SATELLITE_DATASET.md)，运行 `build` | 生成包、任务覆盖与补采计划 |
| 只有隔离的生成包 | 只读包内材料，逐条执行 [撰写指引](templates/SATELLITE_AUTHORING.md) | 符合回包格式的 `responses.jsonl` |
| 同批 L0/L1 和完整回包 | 运行 `build --responses` | 候选核对材料、索引、数据集说明 |
| 再有两份有效的辅助评阅 | 运行 `build --responses … --reviews …` | 逐案修订队列与双评通过的开发预览 |
| 已有模拟器运行目录或真实工程证据 | 按下方来源分流进行本地核验 | 独立的证据清单、缺口与审核状态 |

优先完成当前材料允许的步骤。没有实质材料且用户仅想验证工具时，运行指南中的四例演示。不得把演示结果计入用户的新批次。

## 配对应用与留出评测

- 在工具包根目录运行 `python scripts/run_dgsi_skill.py paired-build --output local_pairs/dev`。按组核对 12 组、29 条公开合成题。每组仅改变一个观测，检查判定应改变还是保持不变。与 L0/L1 报告分开统计。
- `SUPPORTED`、`NOT_SUPPORTED`、`UNRESOLVED` 只描述证据对当前命题的支持程度。缺少有效日照时无法判定太阳阵效率。下传计划差额与有效请求差额分开计算，不可计算的量写 `null`，保留真实零值。
- 新评测使用未曝光的独立场景和 `--holdout`，只给推理端 `questions/requests.jsonl`。冻结目录和评分明细由协调员保管。按 [评分约定](references/PAIRED_APPLICATION.md) 将模型回包和正文评阅分别绑定到题目及答案。不得用公开开发题成绩推断微调收益。

## INGEST · 从证据到任务

1. 确认材料的使用范围与脱敏状态。仅在授权范围内处理。用 [事件采集模板](templates/EPISODE_INTAKE_TEMPLATE.md) 和 [来源提取规则](references/SOURCE_INGESTION.md) 记录文件摘要、页码或行号、时间窗、原文依据和限制。区分来源事实、设计声明、假设和事后裁决。原始遥测留在上游处理。Raw telemetry remains with upstream ML.
2. 每个独立事件或有边界的设计主张建立一张 L0 事实卡。标出事件族与文献关系、构型、测点、故障源候选（fault-source component）、受影响对象、机理假设、反证、处置状态和缺证。一个事件衍生多个任务仍共享事件族。不同文献转述同一事故时，核对别名与原始出处。
3. 依据任务能检验的能力选择 [六类诊断任务](references/GENERATION_TASKS.md)。优先查找补采计划中独立来源不足的任务。对同一事件，只在判断目标确实不同的情况下增加任务。不得用改写措辞、重编号或伪造时间增加独立样本数。
4. 以 `analysis_cutoff` 为界，构造按时序排列的诊断日志、设备构型、运行模式、上游模型版本与分数含义。核对同一设备、路径、通道和时间窗。将事后结论、参考答案、评语和分组信息单独保存。缺信息时保留缺口，不能把未记录解释成正常或未发生。
5. 按 `resources/source_fact_card.schema.json`、`resources/diagnostic_case.schema.json`、`resources/l1_task_packet.schema.json`、`resources/l1_task_packet_collection.schema.json` 组织 L0/L1。L1 需有独立整理的参考目标和来源绑定。新生成答案不得由参考目标复制。材料不足时交付已提取事实与具体缺项，不填充虚构值以通过校验。

### 按来源分流

- 已授权的文献合成情景标明 `LITERATURE_DERIVED_SYNTHETIC`。只有此类未正式划分的 L0/L1 可进入 `build`。合成工况、日志、机器结果与原文事实分列。
- 真实记录走 `REAL_CASE_CANDIDATE` 独立审核。设计假设走 `DESIGN_DERIVED_HYPOTHETICAL` 和 `schemas/design_derived_batch.schema.json`。知识材料标注 `KNOWLEDGE_SOURCE_NOT_EVENT`，验证夹具标注 `SYNTHETIC_TEST_ONLY`。
- 仿真运行按 [运行凭据](references/SIMULATION_RUN_RECEIPT.md) 和 [真值隔离](references/SIMULATION_TRUTH_SEPARATION.md) 核验，保留 `SIMULATION_CASE_CANDIDATE` 标识。Fault injection records document configured faults. 分别核查注入是否执行、物理效应、可见征兆与上游响应。真值只进受限附件。`schemas/simulation_run_receipt.schema.json` provides local run-evidence intake only. A receipt is not an L1 task packet. The formal L1 simulation task representation remains unimplemented.
- 若为图片、扫描件或系统图，按需查阅 [提取适配](references/DOCUMENT_INGESTION_ADAPTERS.md)、[OCR](references/OCR_CANDIDATES.md) 和 [关系标注](references/DIAGRAM_ANNOTATION.md)。空间邻近无法证明物理连接。

## 生成、隔离与回收

- 在完整工具包根目录运行 `python scripts/run_dgsi_skill.py build --help`。命令只做本地计算。由独立生成方基于 `generator/` 撰写回包。已经看过参考答案或协调员材料的会话不得冒充独立生成方。不得将整个构建目录交给生成方或评阅方。
- 默认 `baseline`，可按 [指令设计](references/INSTRUCTION_REFINEMENT.md) 选择 `evolve`、`select` 或 `evolve-select`。生成与回收使用同一策略，保留指令选择记录在模型消息以外。冻结留出集不参与策略选择、提示调整、重试或停止决策。
- 在授权的独立生成会话中，逐案返回机器结果解释、现象分析、故障源与受影响对象、证据评价、不确定性和处置状态。排序分不得解读为故障概率。仅在可见证据直接支持时确认根因。建议、已执行动作和恢复验证分开陈述。只交付结论及简明证据依据。
- 历史材料需核对可用时间、核验时间、出处、构型适用性与原结论状态。被隔离的历史不得引用。可见但不适用的案例用于说明迁移边界。不得将历史结论当作当前故障的直接证据。

## AUDIT · 核查并交付

1. 先核对 `status.json`、`dataset_card.md` 和协调员索引。分别报告请求数、回包数、不同可见输入组数、事件族、来源簇、评阅状态及训练准入数。按分系统与任务交叉检查空白。区分无历史、历史受阻、可见但适用性待核、已声明硬件兼容四种情况。
2. 逐条执行 [质量核查](references/QUALITY_AUDIT.md)，查实引用是否支持结论、反证是否可比、处置是否属于当前事件。检查自动提示后仍要复核没有提示的行。结构校验无法证明物理机理成立。
3. 只提供 `reviewer/` 给独立评阅方。经授权的双份 GPT 辅助评阅按 [回收约定](references/CANDIDATE_INTAKE.md) 执行。不得代填分数或虚构身份。Human review is mandatory for human expert approval and formal real-Gold admission. 任何来源、指令或报告变化均需重新核查绑定。
4. 交付中文数据集说明、补采清单、对应阶段的候选文件、审核缺口和校验清单。把协调员资料、评阅材料和真值分开保管。仅按用户授权分享脱敏内容。候选、开发预览和正式 SFT 分开计数，禁止将开发文件改名为训练集。`resources/diagnostic_sft.schema.json` 仅说明正式结构。当前工具不授予训练、正式划分、Gold 或导出许可。

## P5-C2 integrated production workflow

The toolkit and the candidate dataset are co-equal deliverables. 既有实验按 [综合流程](references/P5C2_INTEGRATED_DATASET_PRODUCTION.md)、[独立盲评](references/BLIND_EXPERT_REVIEW.md) 和 [操作指南](references/OPERATOR_QUICKSTART.md) 执行。来源权利、内容裁决和正式准入分别核查。历史版本复现见 [冻结演示](references/CLOSEOUT_QUICKSTART.md)，不得改写既有评分或将其挪用于新报告。
