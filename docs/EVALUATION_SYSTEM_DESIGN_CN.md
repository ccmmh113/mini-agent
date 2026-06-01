# Mini Agent 长期评估体系设计

## 目标

Mini Agent 的评估体系不应该只输出一个总通过率。长期使用时，评估需要回答四类问题：

- Agent 是否能完成真实任务。
- Runtime、trace、checkpoint、context、memory、ACP 是否稳定。
- 失败属于模型、工具、上下文、记忆、协议、环境，还是测试 oracle。
- CLI、ACP、IDE 中收集到的真实 trace 能否回流成离线回归集。

现有实现已经有 `EvalSuite`、`EvalTask`、`EvalRunReport`、SQLite store、deterministic scorers、trace linkage、failure classification 和 trace export。后续应在这些基础上整理口径，而不是重写 eval runtime。

## 评估分层

### 1. Contract Eval

验证评估框架本身是否正确，不评估模型能力。

覆盖：

- YAML suite 加载。
- scorer 判分。
- `EvalRunReport` 聚合。
- SQLite save/load。
- failure category 分类。
- trace export 生成 regression case。

特点：

- 不调用真实模型。
- 快速、稳定，适合 CI。
- 失败通常说明 eval 框架代码有问题。

### 2. Capability Eval

评估 Agent 是否能完成真实任务。

覆盖：

- 文件读写。
- 多步工具调用。
- 代码修改。
- 命令执行。
- 错误恢复。
- 安全拒绝。
- 长上下文任务。
- memory recall 任务。

特点：

- 跑真实 Agent loop。
- 可以比较不同模型、配置、memory on/off、context policy。
- `pass_rate` 是核心质量指标。
- 每个 case 必须有明确 oracle，不能只靠人工读输出。

### 3. Runtime Eval

验证基础设施是否工作，不直接代表模型能力。

覆盖：

- trace 是否完整。
- `agent_run_id` 是否能关联 eval result 和 trace。
- checkpoint 是否可恢复。
- CLI 与 ACP 是否走同一套 `Agent.run_stream()`。
- context compact 是否按条件触发。
- tool result budget 是否生效。
- tool side effect 是否避免重复执行。

特点：

- 不应和 capability suite 混算 pass rate。
- 失败通常说明 runtime、协议适配、trace 或 checkpoint 有问题。

### 4. Memory Eval

单独评估长期记忆能力，避免与普通 capability pass rate 混淆。

覆盖：

- 是否正确召回相关记忆。
- 是否避免重复读文件。
- memory on/off 对照是否公平。
- 陈旧记忆是否被识别。
- 错误记忆是否导致任务失败。
- 用户要求忘记偏好后是否生效。

特点：

- 必须包含 baseline candidate，例如 `deepseek-memory-off` 与 `deepseek`。
- 报告要展示 delta，而不是只展示 memory-on 的通过率。

### 5. Regression Eval

来自真实使用 trace，尤其是 CLI、ACP、PyCharm 中出现的 badcase。

流程：

```text
真实 Agent run
  -> SQLite trace
  -> 根据 agent_run_id 选 badcase
  -> 导出 YAML case
  -> 人工补 oracle
  -> 加入 regression suite
  -> 后续离线回归
```

特点：

- 是长期使用中最重要的质量闭环。
- 每个 case 应保留 `source_agent_run_id`。
- 需要记录当时的模型、配置、workspace、错误、关键工具调用和期望行为。

## 推荐目录

```text
eval_suites/
  contract/
  capability/
  runtime/
  memory/
  regression/
```

当前根目录下的 suite 可以逐步迁移，不要求一次性破坏兼容性。CLI 应继续支持旧路径。

## YAML Suite 标准

每个 suite 应声明自己的类型，推荐放在 `metadata.eval_layer`：

```yaml
suite_id: mini-agent-tool-use
name: Mini Agent Tool Use Capability
version: v1
description: Evaluates real tool-use capability.
metadata:
  eval_layer: capability
  owner: mini-agent
  deliberately_failing: false
tasks:
  - task_id: write-summary
    description: Create a project summary file.
    prompt: |
      创建 report.md，总结当前项目。
    expected_output_contains:
      - 完成
    expected_files:
      report.md:
        - Mini Agent
    expected_tool_evidence_contains:
      - write_file
    expected_status: completed
    scorers:
      - status
      - output_contains
      - file_contains
      - tool_evidence_contains
    metadata:
      tags:
        - file-editing
        - tool-use
```

## Eval Case 字段

当前核心字段应保持稳定：

- `task_id`: case 的稳定 ID。
- `description`: 人类可读说明。
- `prompt`: 发送给 Agent 的任务。
- `expected_output_contains`: 输出必须包含的片段。
- `expected_files`: 文件路径到期望片段的映射。
- `expected_tool_evidence_contains`: tool evidence 中必须出现的片段。
- `expected_status`: 期望终态，默认 `completed`。
- `scorers`: 本 case 使用哪些 deterministic scorer。
- `metadata`: 扩展字段，例如 tags、fixtures、expected failure、source trace。

后续建议增加：

- `fixtures`
- `required_tools`
- `forbidden_tools`
- `max_steps`
- `timeout_ms`
- `judge_policy`
- `source_agent_run_id`

## Scoring Policy

默认评分顺序：

1. Deterministic scorer 优先。
2. 执行测试优先于文本匹配。
3. LLM judge 只用于开放式任务，并且不能作为唯一依据。
4. 人工判断只用于生成或修正 oracle，不作为自动报告的默认来源。

当前已有 scorer：

- `status`
- `output_contains`
- `file_contains`
- `tool_evidence_contains`
- `metadata_contains`
- `output_excludes`
- `file_excludes`
- `tool_evidence_excludes`

建议新增 scorer：

- `required_tools`
- `forbidden_tools`
- `trace_event_contains`
- `trace_metric_threshold`
- `command_exit_code`
- `unit_tests_passed`

## Failure Classification

失败分类用于解释“为什么没过”，不是替代 scorer。一个 failed result 应有一个主分类。

标准分类：

- `model_reasoning_error`: 模型理解、规划或答案错误。
- `tool_call_schema_error`: 工具调用 JSON/schema 错误。
- `tool_execution_error`: 工具执行失败，例如文件不存在、命令失败。
- `tool_policy_blocked`: 安全策略拦截。
- `context_lost`: 压缩或上下文管理导致关键信息丢失。
- `memory_wrong_or_stale`: 记忆错误或陈旧。
- `checkpoint_mismatch`: checkpoint 与真实 workspace/runtime 状态不一致。
- `acp_protocol_error`: ACP 协议或适配层错误。
- `environment_error`: 模型服务、网络、依赖、权限、系统环境问题。
- `test_oracle_error`: 测试本身错了，例如 scorer 配置错误。
- `max_steps`: 达到最大步数。
- `unknown_failure`: 暂时无法分类。

分类来源优先级：

1. 明确的 `metadata.failure_category`。
2. runtime status，例如 `max_steps`。
3. scorer failure reason。
4. tool evidence / trace error。
5. fallback 到 `model_reasoning_error` 或 `unknown_failure`。

## Metrics

通用指标：

- `case_count`
- `failed`
- `pass_rate`
- `latency_ms.total`
- `latency_ms.avg`
- `latency_ms.p50`
- `latency_ms.p95`
- `tokens.total`
- `tokens.avg`
- `cost.total`
- `cost.avg`
- `cost.per_passed`
- `failure_categories`
- `scorer_failures`
- `candidates`

Capability 指标：

- pass rate。
- score average。
- failure category 分布。
- required tool success rate。
- forbidden tool violation count。

Runtime 指标：

- trace linkage rate。
- LLM call count。
- tool call count。
- tool failure rate。
- policy block count。
- checkpoint save/resume success rate。
- context compact trigger rate。
- context lost count。

Memory 指标：

- recall notes called rate。
- record note count。
- stale memory warning count。
- memory-on/off pass rate delta。
- memory-on/off token delta。
- read-file call reduction rate。
- wrong memory failure count。

Regression 指标：

- new failures。
- fixed failures。
- flaky cases。
- source trace coverage。
- failure category trend。

## Report Rules

- Contract suite 的失败要标记为 framework failure。
- Capability suite 的 pass rate 可以作为模型能力比较。
- Runtime suite 不参与 capability pass rate。
- Memory suite 必须展示 baseline comparison。
- Regression suite 要展示 source trace 和 fixed/new failure。
- Deliberately failing suite 只能用于验证报告和 failure classification，不进入正常 benchmark。

## Trace Linkage

每个真实 eval result 都应尽量有 `agent_run_id`：

```text
EvalResult
  -> agent_run_id
  -> agent_runs
  -> run_events
  -> llm_calls
  -> tool_calls
  -> workspace artifacts
```

这条链路用于回答：

- 模型调用了几次。
- 调了哪些工具。
- 哪个工具失败或被拦截。
- 是否发生 context compact。
- 是否保存 checkpoint。
- 是否进入 max steps。
- token 和成本来自哪里。

## Trace To Regression

真实 badcase 回流流程：

1. 根据 `agent_run_id` 找到失败 run。
2. 从 trace 中提取用户 prompt、终态、错误、关键工具调用。
3. 生成 YAML case 草稿。
4. 人工补充 deterministic oracle。
5. 写入 `eval_suites/regression/`。
6. 后续每次修改 Agent loop、tool runtime、memory、context 或 ACP 都跑 regression。

导出的 case 应包含：

- `source_agent_run_id`
- `source_interface`: `cli`、`acp` 或 `eval`
- `source_model`
- `source_workspace`
- `original_failure_category`
- `expected_output_contains`
- `expected_files`
- `expected_tool_evidence_contains`
- `forbidden_tools` 或 `required_tools`

## Fair Comparison Rules

不同模型、不同配置比较时必须说明边界：

- 同一 suite。
- 同一 workspace fixture。
- 同一 max steps。
- 同一工具集合。
- 同一安全策略。
- 同一 memory 开关策略。
- 同一 context limit 或清楚标注差异。
- 同一 scorer。
- 成本、延迟、上下文长度单独展示，不混成一个“质量分”。

Memory on/off 对照必须额外满足：

- memory-off 不能读取 memory store。
- memory-on 不能提前写入 benchmark 答案。
- 两组必须跑同一批 task。
- 报告必须展示 pair count。

## Migration Plan

### Phase 1: Documentation And Labels

- 添加本设计文档。
- 给现有 suite 增加 `metadata.eval_layer`。
- 明确 `failure_classification_demo_suite.yaml` 只用于 deliberately failing demo。

### Phase 2: Suite Organization

- 新建分层目录。
- 迁移或复制现有 YAML。
- CLI 继续支持旧路径。
- README 更新推荐运行命令。

### Phase 3: Report Layering

- report 根据 `eval_layer` 显示不同指标。
- 不再把 runtime/memory/contract 指标解释成普通能力 pass rate。
- failure category 在 report 中成为一等输出。

### Phase 4: Trace Replay Regression

- 完善 trace export 到 regression suite。
- 导出时写入 `source_agent_run_id`。
- 支持 badcase 固化和重新运行。

### Phase 5: Query And Trend

- 增加按 failure category、suite layer、candidate、source interface 的聚合查询。
- 为后续 dashboard 保留接口。

## Open Questions

- 是否需要在 `eval_results` 中增加独立 `failure_category` 列，还是继续放在 `metadata_json`。
- 是否要允许 YAML task 直接声明 `expected_failure_category` 并在 report 中对比。
- Runtime suite 是否需要独立的 `runtime_pass_rate` 名称，避免和 capability pass rate 混淆。
- trace export 是否默认导出完整 workspace fixture，还是只导出 replay instructions。

## Acceptance Criteria

- 有一份统一的 eval 设计文档解释 suite 分层、case 字段、scoring、failure classification、metrics 和 trace 回流。
- 后续实现可以按 phase 拆分，不需要重写已有 eval runtime。
- 用户能明确知道哪些 suite 用来看模型能力，哪些 suite 用来看 runtime 健康。
- 真实 ACP/CLI trace 可以按照同一套规范回流到 regression eval。
