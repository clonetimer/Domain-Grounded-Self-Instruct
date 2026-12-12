# DGSI episode intake template

仅协调员使用。每个事件复制一份，缺失项明确标记。不得将本表、历史结论或受限附件整体交给生成方。

## 来源独立性与补采目标

- 任务类型与要检验的判断能力
- 原始文献编号、版本、页码或日志行号
- 事件族、同一事件的转述或别名、共享历史与知识来源
- 拟补足的分系统与任务组合
- 原始证据、设计声明、合成假设和事后结论的分别存放位置

## 任务专用材料

- 历史复用逐例记录案例编号、可用时间及出处、核验时间及出处、原结论状态、硬件版本和迁移限制
- 下一步核查记录可区分的解释、可取得的记录、工况限制和能改变当前判断的证据
- 交接摘要区分已执行动作、可见结果、未决问题和待核查事项。人员、时限及结果未给出时保留未知
- 冲突协调记录各观测的设备、通道、时间窗、参照基准和可比性
- 证据充分性分别记录确认异常、定位受影响对象和确认根因的支持与缺口
- 综合诊断记录上游结果、可核查证据、竞争解释与受影响对象

## Identity and rights
- Pseudonymous episode ID:
- Source track: REAL_CASE_CANDIDATE / SIMULATION_CASE_CANDIDATE / LITERATURE_DERIVED_SYNTHETIC / DESIGN_DERIVED_HYPOTHETICAL / SYNTHETIC_TEST_ONLY / KNOWLEDGE_SOURCE_NOT_EVENT
- Source owner:
- Permission basis for selected AI provider:
- Confidentiality class:
- De-identification performed:
- Source files and SHA-256:
- Simulator / platform / model version:

## System context
- Spacecraft/platform:
- Subsystem:
- Unit/component:
- Configuration/version:
- Mission phase:
- Operating mode:
- Environment:
- Analysis cutoff (timezone-aware):

## Upstream diagnosis (do not invent)
- Method/model/version:
- Run ID:
- Analysis window:
- Status:
- Findings/candidates:
- Score and score semantics:
- Supporting evidence IDs:
- Known limitations:
- If unavailable, write NOT_PROVIDED.

## Logs and tests
- Alarm/event/operator/engineering/maintenance/telecommand logs:
- Timestamp/timezone source:
- Test conditions and baseline:
- Test result:
- Data-quality limitations:
- Evidence artifact references:

## Model-visible evidence boundary
- What was available by analysis cutoff:
- What was not available:
- Historical Context actually supplied:
- Post-cutoff evidence excluded:
- Hidden truth excluded:

## Candidate diagnosis target (review-required)
- Observed phenomenon:
- ML result interpretation:
- Fault-source candidate:
- Affected components:
- Mechanism and evidence:
- Contradictory evidence:
- Certainty:
- Missing evidence:
- Recommended next checks:
- Disposal/action status:

## Hidden QA / adjudication sidecar (never attach to generator)
- Injection configured:
- Injection executed:
- Physical effect independently observed:
- Diagnostic effect observed:
- Upstream ML detected:
- Correctly localized:
- Post-run adjudication:
- Supporting QA references:
- Reviewer decision:

## Review status
- Automatic validation:
- Independent source audit:
- Domain reviewer:
- Decision: REJECTED / INCOMPLETE_EVIDENCE / REVIEW_REQUIRED / HUMAN_REVIEWED_CANDIDATE
- Corrections and reviewer notes:
