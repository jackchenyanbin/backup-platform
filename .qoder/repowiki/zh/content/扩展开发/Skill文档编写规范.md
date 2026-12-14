# Skill文档编写规范

<cite>
**本文引用的文件**   
- [ai-agent-design.md](file://docs/ai-agent-design.md)
- [agent.py](file://core/ai_agent/agent.py)
- [executor.py](file://core/ai_agent/executor.py)
- [mysql-backup SKILL.md](file://skills/mysql-backup/SKILL.md)
- [postgresql-backup SKILL.md](file://skills/postgresql-backup/SKILL.md)
- [oracle-backup SKILL.md](file://skills/oracle-backup/SKILL.md)
- [kingbase-backup SKILL.md](file://skills/kingbase-backup/SKILL.md)
- [dameng-backup SKILL.md](file://skills/dameng-backup/SKILL.md)
- [mongodb-backup SKILL.md](file://skills/mongodb-backup/SKILL.md)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [Skill文档编写规范](#skill文档编写规范)
6. [AI智能体解析与执行流程](#ai智能体解析与执行流程)
7. [不同数据库类型的Skill模板与最佳实践](#不同数据库类型的skill模板与最佳实践)
8. [依赖关系分析](#依赖关系分析)
9. [性能与可靠性考虑](#性能与可靠性考虑)
10. [测试、调试与版本管理](#测试调试与版本管理)
11. [复杂业务场景下的Skill组合模式](#复杂业务场景下的skill组合模式)
12. [故障排查指南](#故障排查指南)
13. [结论](#结论)

## 引言
本规范面向“备份平台”的Skill文档编写，目标是统一SKILL.md的结构、语义和可执行性约定，使AI智能体能稳定解析并驱动备份、恢复、巡检等任务。文档同时说明现有AI Agent如何理解工具调用、参数校验、危险操作确认以及错误处理策略，并结合MySQL、PostgreSQL、Oracle、Kingbase、Dameng、MongoDB等数据库类型给出模板与最佳实践。

## 项目结构
仓库中与Skill文档和AI智能体相关的关键位置如下：
- skills目录：按数据库或能力维度组织SKILL.md，描述该能力的范围、引擎、API端点、插件依赖、使用示例与安全注意事项。
- core/ai_agent目录：实现AI智能体的ReAct循环、工具注册表、工具执行器与会话管理。
- docs/ai-agent-design.md：AI智能助手系统架构设计，包含ReAct Prompt、工具定义、时序图与实现任务清单。

```mermaid
graph TB
subgraph "技能文档"
S1["skills/mysql-backup/SKILL.md"]
S2["skills/postgresql-backup/SKILL.md"]
S3["skills/oracle-backup/SKILL.md"]
S4["skills/kingbase-backup/SKILL.md"]
S5["skills/dameng-backup/SKILL.md"]
S6["skills/mongodb-backup/SKILL.md"]
end
subgraph "AI智能体"
A1["core/ai_agent/agent.py"]
A2["core/ai_agent/executor.py"]
D1["docs/ai-agent-design.md"]
end
S1 --> A1
S2 --> A1
S3 --> A1
S4 --> A1
S5 --> A1
S6 --> A1
A1 --> A2
D1 --> A1
```

**图示来源**
- [agent.py:158-209](file://core/ai_agent/agent.py#L158-L209)
- [executor.py:28-116](file://core/ai_agent/executor.py#L28-L116)
- [ai-agent-design.md:10-39](file://docs/ai-agent-design.md#L10-L39)

**章节来源**
- [ai-agent-design.md:79-99](file://docs/ai-agent-design.md#L79-L99)

## 核心组件
- AI智能体（AIAgent）：负责会话上下文构建、ReAct循环、LLM调用编排、工具调用解析与结果综合回答。
- 工具执行器（ToolExecutor）：负责工具参数校验、本地函数优先执行、内部HTTP调用、危险操作拦截与结构化错误返回。
- Skill文档（SKILL.md）：以Markdown描述某类数据库或能力的可用API、插件依赖、安全约束、使用示例与边界条件，作为AI智能体理解与生成指令的重要参考。

**章节来源**
- [agent.py:158-209](file://core/ai_agent/agent.py#L158-L209)
- [executor.py:28-116](file://core/ai_agent/executor.py#L28-L116)

## 架构总览
AI智能体采用ReAct（Reason → Act → Observe）循环，结合OpenAI兼容协议的LLM调用，通过工具注册表与执行器驱动平台API。危险操作需要前端确认，后端二次校验后执行；工具执行失败时进行有限重试与降级输出。

```mermaid
sequenceDiagram
participant U as "用户"
participant FE as "前端"
participant API as "后端API"
participant AG as "AIAgent"
participant EX as "ToolExecutor"
participant BAPI as "业务API"
participant LLM as "外部LLM"
U->>FE : "输入自然语言请求"
FE->>API : "POST /api/agent/chat"
API->>AG : "process_message(session_id, message)"
AG->>LLM : "构造system prompt + 历史消息"
LLM-->>AG : "JSON : answer/tool_call/confirm_required"
alt "tool_call"
AG->>EX : "execute_tool(name, args)"
EX->>BAPI : "内部HTTP调用"
BAPI-->>EX : "结构化结果"
EX-->>AG : "tool_result"
AG->>LLM : "再次调用综合回答"
else "confirm_required"
AG-->>API : "返回确认请求"
API-->>FE : "弹出确认弹窗"
FE->>API : "POST /api/agent/confirm"
API->>AG : "confirm_execute(...)"
AG->>EX : "执行工具"
EX->>BAPI : "内部HTTP调用"
BAPI-->>EX : "结果"
EX-->>AG : "结果"
AG->>LLM : "综合回答"
else "answer"
AG-->>API : "直接返回答案"
end
API-->>FE : "JSON/SSE响应"
FE-->>U : "渲染回答或工具卡片"
```

**图示来源**
- [ai-agent-design.md:10-39](file://docs/ai-agent-design.md#L10-L39)
- [agent.py:174-209](file://core/ai_agent/agent.py#L174-L209)
- [executor.py:40-116](file://core/ai_agent/executor.py#L40-L116)

## Skill文档编写规范
### 目标与适用范围
- 每个SKILL.md应聚焦一个明确的数据库或能力域（如MySQL备份、PostgreSQL恢复）。
- 文档需明确“能力范围、引擎、支持项、API端点、插件依赖、使用示例、安全注意事项”，以便AI智能体准确理解与生成任务。

### 推荐章节结构
- 元数据头（YAML front matter）
  - name：技能名称（建议与目录名一致）
  - description：一句话描述能力范围与适用场景
- 概述
  - 简要说明该Skill的目标与适配的引擎（adapter_tier）
- 支持的能力
  - 表格列出逻辑备份、物理备份、增量、PITR、跨主机恢复等能力
- 备份类型与备份模式
  - BackupType：FULL、INCREMENTAL、DIFFERENTIAL等
  - BackupMode：LOGICAL、PHYSICAL等
- API端点
  - 列出平台API基础路径与方法、端点、说明
- 插件依赖
  - 列出所需插件名称与用途
- 使用示例
  - 给出常见任务的参数组合或步骤
- 安全注意事项
  - 密码注入方式、权限控制、敏感信息保护

### 字段与格式约定
- 所有API端点必须写明HTTP方法与路径，避免模糊描述。
- 插件依赖必须给出具体插件名，便于安装与验证。
- 安全注意事项必须明确密码传递方式与命令中禁止明文的原则。
- 使用示例应尽量贴近平台API的参数命名（db_type、backup_mode、backup_type等）。

**章节来源**
- [mysql-backup SKILL.md:1-78](file://skills/mysql-backup/SKILL.md#L1-L78)
- [postgresql-backup SKILL.md:1-70](file://skills/postgresql-backup/SKILL.md#L1-L70)
- [oracle-backup SKILL.md:1-73](file://skills/oracle-backup/SKILL.md#L1-L73)
- [kingbase-backup SKILL.md:1-71](file://skills/kingbase-backup/SKILL.md#L1-L71)
- [dameng-backup SKILL.md:1-67](file://skills/dameng-backup/SKILL.md#L1-L67)
- [mongodb-backup SKILL.md:1-72](file://skills/mongodb-backup/SKILL.md#L1-L72)

## AI智能体解析与执行流程
### ReAct循环与输出格式
- AIAgent在每次对话中构建system prompt，包含工具描述与Few-shot示例，要求LLM严格输出JSON结构：
  - type=answer：纯问答
  - type=tool_call：调用查询类工具
  - type=confirm_required：危险操作需确认
- 超过最大轮数（默认3轮）会强制输出兜底答案，避免无限循环。

```mermaid
flowchart TD
Start(["进入chat"]) --> BuildPrompt["构建system prompt<br/>包含工具描述与示例"]
BuildPrompt --> CallLLM["调用LLM"]
CallLLM --> Parse{"解析LLM输出"}
Parse --> |answer| ReturnAnswer["保存助手消息并返回"]
Parse --> |tool_call| CheckConfirm{"是否需要确认?"}
CheckConfirm --> |否| ExecTool["执行工具(本地优先/HTTP回退)"]
ExecTool --> SaveToolResult["保存工具结果到会话"]
SaveToolResult --> CallLLM2["再次调用LLM综合回答"]
CallLLM2 --> ReturnAnswer
CheckConfirm --> |是| PendingConfirm["缓存确认请求并返回confirm_required"]
Parse --> |confirm_required| PendingConfirm
Parse --> |解析失败| Fallback["将原文作为回答返回"]
```

**图示来源**
- [agent.py:73-155](file://core/ai_agent/agent.py#L73-L155)
- [agent.py:288-514](file://core/ai_agent/agent.py#L288-L514)

### 工具执行与参数校验
- ToolExecutor优先尝试本地Python函数执行，失败则回退到内部HTTP调用。
- 对requires_confirm=true的工具，先返回needs_confirm标记，由AIAgent提示用户确认。
- 参数校验检查required字段，清理多余字段并填充default值。

```mermaid
flowchart TD
Entry(["execute(tool_name, args, context)"]) --> Lookup["查找工具定义"]
Lookup --> Exists{"工具存在?"}
Exists --> |否| ErrNotRegistered["返回未注册错误"]
Exists --> |是| Dangerous{"requires_confirm?"}
Dangerous --> |是| ConfirmReturn["返回needs_confirm标记"]
Dangerous --> |否| Validate["参数校验(required/default)"]
Validate --> LocalExec{"有本地executor?"}
LocalExec --> |是| TryLocal["尝试本地函数执行"]
TryLocal --> LocalOK{"成功?"}
LocalOK --> |是| ReturnLocal["返回本地结果"]
LocalOK --> |否| HTTPFallback["回退到HTTP调用"]
LocalExec --> |否| HTTPFallback
HTTPFallback --> Method{"GET/POST"}
Method --> GET["发起GET请求(query string)"]
Method --> POST["发起POST请求(JSON body)"]
GET --> Resp["解析响应(列表包装为dict)"]
POST --> Resp
Resp --> Success["返回结构化结果"]
```

**图示来源**
- [executor.py:40-116](file://core/ai_agent/executor.py#L40-L116)
- [executor.py:118-177](file://core/ai_agent/executor.py#L118-L177)
- [executor.py:179-215](file://core/ai_agent/executor.py#L179-L215)

**章节来源**
- [agent.py:158-209](file://core/ai_agent/agent.py#L158-L209)
- [agent.py:288-514](file://core/ai_agent/agent.py#L288-L514)
- [executor.py:40-116](file://core/ai_agent/executor.py#L40-L116)

## 不同数据库类型的Skill模板与最佳实践
### MySQL
- 能力覆盖：逻辑备份（mysqldump）、物理全量/增量（xtrabackup）、binlog抽取、PITR恢复、跨主机恢复。
- 引擎：MySQLEngine（adapter_tier: peripheral_api）。
- 插件依赖：percona-xtrabackup-80、percona-xtrabackup-24、percona-toolkit。
- 最佳实践：
  - 逻辑备份使用--single-transaction保证一致性。
  - 物理备份根据MySQL版本选择对应xtrabackup插件。
  - PITR需先抽取binlog再重放至目标时间点。
  - 密码通过临时.cnf文件传递，避免命令行明文。

**章节来源**
- [mysql-backup SKILL.md:1-78](file://skills/mysql-backup/SKILL.md#L1-L78)

### PostgreSQL
- 能力覆盖：逻辑备份（pg_dump纯文本/自定义格式）、物理全量（pg_basebackup tar.gz）、恢复（pg_restore/psql）、跨主机恢复。
- 引擎：PostgreSQLEngine（adapter_tier: peripheral_api）。
- 插件依赖：pgbackrest（企业级备份工具，支持增量/PITR/WAL归档）。
- 最佳实践：
  - 逻辑备份适合迁移与轻量恢复。
  - 物理备份适合大规模数据快速复制。
  - 增量/PITR需配置WAL归档与流式复制。
  - 密码通过PGPASSWORD环境变量注入。

**章节来源**
- [postgresql-backup SKILL.md:1-70](file://skills/postgresql-backup/SKILL.md#L1-L70)

### Oracle
- 能力覆盖：逻辑备份（expdp/exp）、物理全量/增量（RMAN）、归档日志备份、PITR恢复、逻辑增量。
- 引擎：OracleEngine（adapter_tier: core_self）。
- 插件依赖：oracle-rman-client。
- 最佳实践：
  - expdp导出需确保DATA_PUMP_DIR可写。
  - RMAN PITR需归档日志完备。
  - 连接串含用户名/密码，遵循Oracle客户端惯例。

**章节来源**
- [oracle-backup SKILL.md:1-73](file://skills/oracle-backup/SKILL.md#L1-L73)

### Kingbase（人大金仓）
- 能力覆盖：逻辑备份（sys_dump）、物理全量（sys_basebackup）、恢复（sys_restore/ksql）、数据库列表查询。
- 引擎：KingbaseEngine（adapter_tier: core_self）。
- 插件依赖：kingbase-tools。
- 最佳实践：
  - 与PostgreSQL高度兼容，工具前缀sys_替代pg_，ksql替代psql。
  - 增量/PITR推荐使用WAL归档。
  - 密码通过PGPASSWORD环境变量注入。

**章节来源**
- [kingbase-backup SKILL.md:1-71](file://skills/kingbase-backup/SKILL.md#L1-L71)

### Dameng（达梦）
- 能力覆盖：逻辑备份（dexp SCHEMAS/OWNER/FULL）、物理全量（dmrman）、恢复（dimp schema映射）。
- 引擎：DamengEngine（adapter_tier: core_self）。
- 插件依赖：dmrman。
- 最佳实践：
  - dexp支持SCHEMAS/OWNER/FULL范围控制。
  - dimp支持目标schema映射。
  - 连接串含用户名/密码，遵循达梦官方惯例。

**章节来源**
- [dameng-backup SKILL.md:1-67](file://skills/dameng-backup/SKILL.md#L1-L67)

### MongoDB
- 能力覆盖：逻辑全量（mongodump gzip压缩）、认证、恢复（mongorestore整库/指定库）。
- 引擎：MongoEngine（adapter_tier: peripheral_api）。
- 插件依赖：mongodb-database-tools。
- 最佳实践：
  - 增量/PITR不原生支持oplog，建议定期全量dump配合oplog时间窗口。
  - 密码可通过--password或--uri连接串传入。

**章节来源**
- [mongodb-backup SKILL.md:1-72](file://skills/mongodb-backup/SKILL.md#L1-L72)

## 依赖关系分析
- Skill文档与AI智能体的耦合点在于“能力描述→工具定义→API端点”。
- AIAgent通过ToolRegistry获取工具描述，ToolExecutor根据工具定义执行本地函数或HTTP调用。
- 危险操作通过requires_confirm标记形成前后端确认闭环。

```mermaid
graph LR
SKILL["SKILL.md<br/>能力描述/API/插件"] --> REG["ToolRegistry<br/>工具描述"]
REG --> EXEC["ToolExecutor<br/>参数校验/执行"]
EXEC --> API["业务API<br/>/tasks,/restore,/records"]
AG["AIAgent<br/>ReAct循环"] --> REG
AG --> EXEC
```

**图示来源**
- [agent.py:516-519](file://core/ai_agent/agent.py#L516-L519)
- [executor.py:40-116](file://core/ai_agent/executor.py#L40-L116)

**章节来源**
- [ai-agent-design.md:137-223](file://docs/ai-agent-design.md#L137-L223)

## 性能与可靠性考虑
- LLM调用超时与网络抖动：Agent层设置AGENT_TIMEOUT_SEC=60秒，并支持有限重试（LLM_MAX_RETRIES=1），退避等待缓解上游抖动。
- 输出截断与降级：当LLM返回内容不完整时，追加提示并尝试从结构化噪声中恢复；若仍失败，基于工具链路格式化兜底回答。
- 工具执行稳定性：优先本地函数执行，失败回退HTTP调用；HTTP错误分类（timeout/network）便于上层重试策略。

**章节来源**
- [agent.py:32-67](file://core/ai_agent/agent.py#L32-L67)
- [agent.py:521-618](file://core/ai_agent/agent.py#L521-L618)
- [executor.py:98-116](file://core/ai_agent/executor.py#L98-L116)

## 测试、调试与版本管理
### 测试方法
- 单元测试：针对ToolExecutor的参数校验、HTTP调用封装、危险操作拦截进行用例覆盖。
- 集成测试：模拟AIAgent的ReAct循环，验证LLM输出解析、工具调用、确认流程与最终回答。
- 端到端测试：通过前端agent.js与后端API交互，验证聊天界面、确认弹窗与工具卡片渲染。

### 调试技巧
- 查看AI智能体日志：使用core.db.get_logger("ai_agent.agent")与core.db.get_logger("ai_agent.executor")定位异常。
- 观察LLM输出：在_extract_content_from_llm_result中打印原始response_body，判断是否被截断或格式异常。
- 工具执行链路：记录tool_trace，确认工具调用顺序与结果，便于定位业务API问题。

### 版本管理策略
- SKILL.md随能力演进迭代，保持name与目录一致，description反映最新能力范围。
- 工具定义与API端点变更需在SKILL.md同步更新，并在测试中覆盖新路径与参数。
- 危险操作确认机制保持稳定，新增工具如需确认，应在ToolRegistry与SKILL.md中明确标注。

[本节为通用指导，不直接分析具体文件]

## 复杂业务场景下的Skill组合模式
### 多库混合备份与恢复
- 场景：同一平台管理MySQL、PostgreSQL、Oracle等多库备份。
- 组合模式：
  - 通过SKILL.md分别描述各库能力，AIAgent根据用户意图选择对应工具。
  - 使用list_tasks与list_recent_records工具汇总各库状态，再由LLM综合回答。
- 注意事项：
  - 各库插件依赖独立，需分别安装与验证。
  - 跨库恢复需明确目标环境与兼容性。

### PITR与增量链合成
- 场景：MySQL物理增量+binlog PITR，PostgreSQL WAL归档+pgbackrest。
- 组合模式：
  - 先执行全量备份，再执行增量备份，最后抽取binlog或WAL日志。
  - 通过平台API创建任务并按顺序执行，AIAgent根据工具结果生成恢复脚本或指引。
- 注意事项：
  - 增量链完整性校验（prepare阶段）。
  - 归档日志连续性保障。

### 跨主机恢复与远程SFTP/SSH
- 场景：备份文件位于远端存储，需通过SFTP+SSH恢复到目标主机。
- 组合模式：
  - 使用平台API的restore端点，传入目标主机与路径。
  - AIAgent在执行前提示确认，避免误操作。
- 注意事项：
  - 权限与密钥配置。
  - 网络连通性与带宽评估。

[本节为概念性说明，不直接分析具体文件]

## 故障排查指南
### LLM调用失败
- 现象：chat返回空内容或错误类型error。
- 排查：
  - 检查AI模型是否启用（AI_MODEL_DISABLED）。
  - 查看LLM调用重试日志与超时分类（timeout/network）。
  - 确认外部LLM服务可用性与API Key配置。

**章节来源**
- [agent.py:317-339](file://core/ai_agent/agent.py#L317-L339)
- [agent.py:573-618](file://core/ai_agent/agent.py#L573-L618)

### 工具执行异常
- 现象：ToolExecutor返回ok=false，包含HTTP错误或网络错误。
- 排查：
  - 检查内部API地址与鉴权头透传。
  - 确认工具定义的api_path与method正确。
  - 查看HTTP错误码与响应体摘要。

**章节来源**
- [executor.py:98-116](file://core/ai_agent/executor.py#L98-L116)

### 危险操作未确认
- 现象：用户未确认但工具被执行。
- 排查：
  - 确认AIAgent是否正确返回confirm_required。
  - 检查前端确认弹窗与后端confirm接口调用。
  - 查看_pending_confirms缓存是否过期或被覆盖。

**章节来源**
- [agent.py:210-286](file://core/ai_agent/agent.py#L210-L286)
- [agent.py:386-411](file://core/ai_agent/agent.py#L386-L411)

## 结论
本规范明确了SKILL.md的结构化写法与AI智能体的解析执行机制，结合多数据库类型的模板与最佳实践，帮助团队统一Skill文档质量并提升自动化运维能力。通过ReAct循环、工具注册表与执行器的协作，平台可在保证安全的前提下，稳定驱动备份、恢复、巡检等复杂任务。建议在后续迭代中持续完善工具定义、增强LLM容错能力，并扩展更多数据库与云存储场景的Skill模板。