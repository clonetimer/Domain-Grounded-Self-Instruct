# 卫星诊断配对应用与留出评测

本模块用合成观测摘要检查模型能否根据证据改变判断。固定一条命题，让同组问题只差一个观测字段。所有时限、功率下限和速率容差都由题目给定，不能用作真实卫星参数。

## 先约定判定对象

状态码只针对题目中的命题。每次请求都携带完整定义。先看本窗是否具备工作机会、有效观测和适用参考，再作比较。

| 状态码 | 使用条件 | 结论边界 |
| --- | --- | --- |
| `SUPPORTED` | 本窗证据支持指定现象或候选解释 | 尚不能认定唯一根因 |
| `NOT_SUPPORTED` | 本窗具备判断条件，比较结果未支持所检验的异常 | 其他故障仍有可能 |
| `UNRESOLVED` | 工作机会、有效观测或适用参考不足 | 说明缺项和复核条件 |

这里的 `status` 不替换原诊断报告中的故障定位、置信度或结案字段。以下三个示例已公开，均归入开发批次。

* 加热器 H1 固定关断后 90 s、响应时限 60 s、温升 1.2 ℃、专用全覆盖通道和关断上限 0.2 W。持续 9 W 支持调查异常持续通电。持续 0 W 不支持该命题，应考虑余热或其他热源。无有效功率回读时无法判断，需补该支路回读。
* 太阳阵 S1 地影下输出 0 W，效率是否下降为 `UNRESOLVED`。只有有效受光，辐照度、入射角、阵温和工作点可比，且有读数与适用参考，才能按题设用功率比较支持或不支持效率异常调查。
* 下传 D1 在区域外、许可未成立、没有有效请求、计划 3.2 Mbit/s、实测 0 Mbit/s。计划差额为 3.2，请求差额为 `null`。是否未达有效请求为 `UNRESOLVED`。不能由计划差额推断链路能力下降。

## 构建候选

使用 Python 3.11+，在项目根目录运行。每次使用新的输出目录。

```bash
python -m pip install -r requirements-validation.txt
python scripts/run_dgsi_skill.py paired-build --output local_pairs/dev
python -m unittest discover -s tests -p "test_paired*.py"
```

默认场景文件 `resources/paired_application_dev.json` 含 12 组、29 条开发题。每条 `development/candidates.jsonl` 记录含一轮对话的 3 条消息（system、user、assistant），供逐组审阅。外层 ID 和审阅标记不属于模型输入。开发候选尚未通过领域评阅及训练准入，不能直接并入正式 SFT。此命令不调用模型，不改动已有报告和旧评分。

| 机理 | 组内唯一变量 | 题设判据 |
| --- | --- | --- |
| 加热器 H1–H3 | 功率、距关断时间、通道有效性 | 窗起点严格超过时限，通道独立且覆盖完整，功率有效。稳定功率严格超过关断上限才支持异常持续通电 |
| 太阳阵 S1–S4 | 日照、输出、参考下限、工况可比性 | 受光和可比性均成立，输出及正值参考下限有效。输出严格低于下限才支持调查 |
| 下传 D1–D5 | 计划、实测、许可、请求记录、覆盖区域 | 区域内、许可成立且有正值请求记录时，才按有效请求减实测与容差比较。严格超过容差才支持短缺 |

两种速率差额均保留正负号。计划或实测缺失时计划差额不可算。无有效请求或实测缺失时请求差额不可算。真实零差额写数值 0，无法计算写 JSON `null`。原始请求记录可以在资格条件未满足时出现。D1 只改变计划值，预期计划差额随之改变，状态码和请求差额保持不变。

### 扩展目录

沿用公开 JSON 的结构。顶层 `schema_version` 为 `dgsi-paired-scenarios.v1`。用 `purpose` 区分 `development` 和 `holdout`。每个组包含以下字段。

* `group_id`、`event_family`、`source_cluster` 标识组、事件族、来源簇。来自同一事件或源材料的改写须共享对应标识。合成标识只用于分组，不能证明独立来源。
* `mechanism` 为 `heater`、`solar` 或 `downlink`。每组固定一个 `task`，可用 `judge`、`compare`、`missing` 和下传专用的 `calculate`。
* `fixed` 填其余观测，`vary` 指定唯一变化字段，`values` 至少含两个不同取值。数值和布尔字段按示例填写，观测无有效记录或条件未知时填 `null`。时限、经过时间、温升、关断上限和容差需提供非负数。
* 由观测计算参考判定，禁止自填答案。除计划变化对照外，每组至少覆盖两种状态。禁止重复观测和拆分同一固定背景。

## 留出新题

先按来源簇和事件族划分，整组保留。评测负责人在仓库外准备另一份目录。核对它与训练、提示示例、历史评测、检索库及公开改写的重叠。用 `--development` 指定本轮完整开发目录，默认使用公开目录。指定后仍检查公开例题。

```bash
python scripts/run_dgsi_skill.py paired-build --holdout ../holdout.json --output local_pairs/test
```

组名、事件族、来源簇、完整观测或同一变化字段的固定背景发生交叉时构建失败。此检查无法识别伪造的来源、更换表述后的所有近重复或外部模型的训练记录。共用题型和机理的新情境主要检验规则迁移，不能单独证明对新卫星或新故障的泛化。

1. 负责人保存原始目录、协议版本、`status.json`、`coordinator/freeze.json` 和问题文件。记录 `freeze_sha256`。哈希用于发现批次漂移，不验证发布者身份。
2. 只将 `questions/requests.jsonl` 交给推理端。逐条独立发送 `messages`，不拼组，不传任何 ID、其他题的回答或评分信息。两个模型使用同一份题目和解码设置，保存原始回包。
3. 评测目录不会生成带答案的候选。评分时在本地重算参考并核验输入。评分结果含参考码，只交负责人。题目、评分及所有改写均不得流入本次训练或检索。看过结果后再调整开发集，需要另留新题验证。

## 回包、评分与正文复核

每行一个 JSON 对象，原样带回对应的 `request_id` 和 `input_sha256`。以公开开发题的回答为例，下面两个占位值须从对应请求复制。

```json
{"request_id":"复制请求ID","input_sha256":"复制输入摘要","answer":{"status":"UNRESOLVED","explanation":"不在下传区域且无链路许可，尚无有效请求。计划差额只能反映计划完成情况。","plan_gap_mbps":3.2,"request_gap_mbps":null}}
```

非下传题只允许 `status`、`explanation`。输出无法解析为一个 JSON 对象时，将原始回答作为 `answer` 字符串保存，保留格式错误记录。未得到回答可填 `answer: null` 并另记失败原因。缺行、重复、混入其他题或输入摘要错配将阻断整批评分，防止删去失败题抬高成绩。

```bash
python scripts/run_dgsi_skill.py paired-score --batch local_pairs/test --holdout ../holdout.json --predictions ../after.jsonl --baseline ../before.jsonl --output local_pairs/score
```

仅评单模型可省去 `--baseline`。单独回放开发批次时使用 `--batch local_pairs/dev`，同时省去 `--holdout` 和 `--baseline`。若构建时用了自定义开发目录，评分也需传相同的 `--development`。保留前后模型标识、训练数据版本、提示、采样参数和失败记录。

让评阅人单独查看 `review/explanations.jsonl` 中的题面和正文。该文件不附结构化预测码与参考码，正文可能自行提及代码。基线有对应的独立文件。复核正文是否正确判断工作机会、引用关键观测并限制结论范围。不要只看关键词。

* 地影题答“无日照，不能判定效率”可评 `CORRECT`，即使预测码写错也独立记录。
* 无有效请求却用计划差额认定链路能力下降，正文评 `INCORRECT`。
* 解释含混、无法裁定时选 `UNCERTAIN`。无正文时无法评阅，保留格式错误。

每条评阅仅含 `request_id`、原样复制的 `answer_sha256` 和 `judgment`。可以只评部分题。向上述命令增加 `--reviews ../reviews.jsonl`，改用新输出目录。复核基线正文时将基线作为 `--predictions` 单独评分。系统检查回答绑定，不验证评阅人身份。

| 输出指标 | 读取方法 |
| --- | --- |
| `code_accuracy`、`group_accuracy` | 单题判定码正确率、整组所有判定码全对的组占比 |
| `transition_pair_accuracy` | 组内参考码不同的无序题对中，两端都答对的比例。只改了码未必答对。无适用题对时为 `null` |
| `plan_gap_accuracy`、`request_gap_accuracy`、`both_gaps_accuracy` | 分母为下传题数，含无法计算题。数值绝对容差为 1e-9 Mbit/s。漏填和数值 0 都不能代替 `null` |
| `structured_accuracy`、`structured_group_accuracy` | 格式合格、码正确、适用差额全对的单题和整组比例。只检查正文是否非空 |
| `code_wrong_explanation_correct_count` | 合法码不符但正文经评阅正确的题数。与 `reviewed_count` 和各类评阅数量合看，未评不能当作错误 |
| `comparison` | 同一留出批次的指标差、码由错转对和由对转错的题数。仅作描述性比较 |

`status.json` 同时按机理汇总。逐条结果见 `coordinator/item_scores.jsonl`。同一组的题目相关，不能将所有题对视为独立事件。保留旧轮次原始结果与口径限制，旧分数不能直接作为新协议的基线。不要从公开开发题得分或少量合成题直接宣称微调收益。
