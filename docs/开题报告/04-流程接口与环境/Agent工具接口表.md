# Agent 工具接口表

面向问答检索的四个工具使用 JSON 参数和结构化返回值。工具以只读方式访问已发布的知识库。后端从当前问答会话注入 `request_id`、`release_id`、`as_of`、已知事实和剩余预算。所有结果都在同一发布版本和条款有效期内解析。 [数据结构与字段表](../03-图谱模式与文献/民航合规图谱数据结构与字段表.md) · [入库与问答流程](./民航合规知识入库与问答流程图.md)

## 四个工具

| 工具 | 请求参数 | 主要返回字段 | 调用与校验 |
| --- | --- | --- | --- |
| `lookup_entities` 定位实体 | `mentions: string[]`，可选 `entity_types: string[]`、`limit_per_mention: int` | 每个词对应 `mention`、`match_status`、`candidates[]`。候选含 `entity_id`、`label`、`entity_type`、`match_method`、`seed_clause_version_ids[]`。 | 按原名、别名和语义匹配查找主体、条款或要求。遇到实体歧义时保留候选，向上层返回 `ambiguous`。起点条款须满足权限、版本和有效期过滤。 |
| `search_clauses` 语义召回 | `query: string`，可选 `document_ids: string[]`、`top_k: int` | `hits[]` 包含 `clause_version_id`、`chunk_id`、`snippet`、`article_no`、`document_title`、`score`、`source_locator`。 | 在同版 Chroma 索引内检索，按条款版本归并分块。纯向量组与图谱增强组共享该接口。召回片段可作为路径起点，原文由 `get_clauses` 读取。 |
| `find_clause_paths` 查图谱路径 | `start_clause_version_id: string`，可选 `relation_types: enum[]`、`max_hops: int`、`max_paths: int` | `paths[]` 包含 `hops`、有序 `steps[]`。每一步含 `step_no`、`from_clause_version_id`、`relation_type`、`to_clause_version_id`、`assertion_id` 和 `evidence_ids[]`。 | 仅从本轮已找到的候选条款出发。后端逐边校验关系白名单及版本，禁止同路径重复条款，并控制耗时和候选路径数。连续扩展同一条路径时，以原起点累计跳数。 |
| `get_clauses` 读取原文 | `clause_version_ids: string[]`、`evidence_ids: string[]`，至少提供一类 ID | `clauses[]` 包含条款版本 ID、条款全文、位置、版本和有效期。 `evidence[]` 包含证据 ID、原文摘录、条内款项及原文位置。不可用项返回 `unresolved_ids[]`。 | 从 SQLite 读取。批量处理引用 ID，仅返回当前范围内匹配的条款和证据。可用 `evidence_ids` 精确回查路径证据，用 `clause_version_ids` 取得上下文。 |

统一结果含 `status`、`release_id`、`elapsed_ms`。状态包括 `ok`、`partial`、`empty`、`ambiguous`、`invalid_args`、`timeout` 和 `unavailable`。存在空结果、冲突或证据缺失时，后端保留原始状态供问答分支和日志使用。

## 查询边界

| 项目 | 设计 |
| --- | --- |
| 关系类型 | 允许 `REFERS_TO`、`REFINES_PROCEDURE`、`SPECIFIES_DEADLINE`。采用后端定义的只读参数化查询模板。 |
| 调用预算 | 首版建议默认深度 2 跳，可选 1–3 跳，单次最多返回 10 条候选路径。图查询超时、搜索总耗时和工具调用轮数由后端配置，按样例验证结果调整。 |
| 原文核验 | 后端检查每跳证据能定位到获准使用的条款版本，再核对适用条件的成立、不成立与未知状态。正式生成使用统一的证据数量上限。 |
| 多轮或失败 | 缺少关键条件时结构化返回待补充字段。图查询超时、图谱为空、实体歧义或模型错误均有明确状态，可用于答复降级及实验统计。 |

## Q04 调用示例

1. 先检索已确认的外来物损伤事件相关条款，再根据实体定位结果选择 `FOD-01@2025-5:A76` 为起点。
2. 调用 `find_clause_paths`，指定深度为 2，关系类型为 `REFINES_PROCEDURE` 和 `SPECIFIES_DEADLINE`。候选路径依次为第 76 条 → 第 28 条 → 第 14 条。
3. 批量调用 `get_clauses` 读取逐跳证据与第 17 条补充依据。后端核对题干中的「已确认、符合报告标准、境内、紧急」四个条件，再组织报告对象、表单和时限。 [Q04 原文标注](../02-问答样例与需求/民航合规问答样例.md#q04-境内紧急事件的确认表与报告时限)
