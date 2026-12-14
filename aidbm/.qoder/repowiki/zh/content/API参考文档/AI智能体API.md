# AI智能体API

<cite>
**本文引用的文件**   
- [api/ai_agent.py](file://api/ai_agent.py)
- [core/ai_agent/agent.py](file://core/ai_agent/agent.py)
- [core/ai_agent/session.py](file://core/ai_agent/session.py)
- [core/ai_agent/tools.py](file://core/ai_agent/tools.py)
- [core/ai_agent/executor.py](file://core/ai_agent/executor.py)
- [docs/ai-agent-design.md](file://docs/ai-agent-design.md)
- [docs/ai-agent-prd.md](file://docs/ai-agent-prd.md)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与可靠性](#性能与可靠性)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：API参考](#附录api参考)

## 简介
本文件为“AI智能体API”的完整参考文档，面向运维与开发者说明如何通过自然语言驱动备份管理平台。内容覆盖：
- 对话会话创建、消息发送与结果接收接口
- 工具注册、权限控制与操作确认机制
- 自然语言指令解析、意图识别与执行结果反馈
- 会话状态管理、上下文保持与历史记录查询
- AI模型配置、提示词模板与自定义工具扩展接口

该能力基于 ReAct（Reason → Act → Observe）循环，结合工具注册表与本地执行器，在 LLM 不可用或返回异常时提供降级策略，确保用户每次提问都能获得有意义的结果。

## 项目结构
AI智能体相关代码主要分布在以下模块：
- API层：REST路由与鉴权透传
- Agent核心：ReAct循环、消息编排、LLM调用封装
- 会话管理：会话CRUD、消息持久化、上下文构建
- 工具系统：工具定义、注册表、参数校验与执行
- 执行器：优先本地函数执行，回退内部HTTP调用
- 设计文档：产品需求与架构设计

```mermaid
graph TB
FE["前端界面"] --> API["REST路由<br/>api/ai_agent.py"]
API --> AGENT["AIAgent<br/>core/ai_agent/agent.py"]
AGENT --> SESSION["SessionManager<br/>core/ai_agent/session.py"]
AGENT --> EXECUTOR["ToolExecutor<br/>core/ai_agent/executor.py"]
EXECUTOR --> REGISTRY["ToolRegistry<br/>core/ai_agent/tools.py"]
AGENT --> LLM["外部大模型"]
```

**图表来源**
- [api/ai_agent.py:34-135](file://api/ai_agent.py#L34-L135)
- [core/ai_agent/agent.py:158-209](file://core/ai_agent/agent.py#L158-L209)
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)
- [core/ai_agent/executor.py:28-116](file://core/ai_agent/executor.py#L28-L116)
- [core/ai_agent/tools.py:39-95](file://core/ai_agent/tools.py#L39-L95)

**章节来源**
- [docs/ai-agent-design.md:79-99](file://docs/ai-agent-design.md#L79-L99)
- [docs/ai-agent-prd.md:17-53](file://docs/ai-agent-prd.md#L17-L53)

## 核心组件
- REST路由：暴露会话管理与聊天、确认执行端点，统一鉴权并透传前端认证头。
- AIAgent：实现 ReAct 循环、系统提示词构造、LLM调用重试、输出解析与兜底回答。
- SessionManager：会话与消息CRUD、历史加载、OpenAI格式上下文构建。
- ToolRegistry：工具注册、查找、导出OpenAI tools描述与Prompt描述段。
- ToolExecutor：参数校验、危险操作拦截、本地函数优先执行、内部HTTP回退。

关键职责边界清晰：API仅负责请求接入；Agent负责流程编排；Session负责上下文；Tools/Executor负责工具发现与执行。

**章节来源**
- [api/ai_agent.py:14-24](file://api/ai_agent.py#L14-L24)
- [core/ai_agent/agent.py:158-209](file://core/ai_agent/agent.py#L158-L209)
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)
- [core/ai_agent/tools.py:17-95](file://core/ai_agent/tools.py#L17-L95)
- [core/ai_agent/executor.py:28-116](file://core/ai_agent/executor.py#L28-L116)

## 架构总览
下图展示一次典型对话从前端到后端再到LLM与工具的完整时序。

```mermaid
sequenceDiagram
participant U as "用户"
participant FE as "前端"
participant API as "REST路由"
participant AG as "AIAgent"
participant SM as "SessionManager"
participant EX as "ToolExecutor"
participant TR as "ToolRegistry"
participant LLM as "外部LLM"
U->>FE : "最近备份有没有失败？"
FE->>API : POST /api/agent/chat {session_id, message}
API->>AG : chat(session_id, message, headers)
AG->>SM : add_user_message()
AG->>SM : build_messages_for_llm(system_prompt, history)
AG->>LLM : _call_model_with_messages(prompt)
LLM-->>AG : {"type" : "tool_call","tool" : "list_recent_records","args" : {...}}
AG->>TR : registry.get("list_recent_records")
TR-->>AG : Tool(无需确认)
AG->>EX : execute(tool_name, args, context)
EX->>EX : validate_args()
EX->>EX : executor(args, context) 本地函数优先
EX-->>AG : {ok : true, data : [...]}
AG->>SM : add_tool_message()
AG->>LLM : 再次调用综合回答
LLM-->>AG : {"type" : "answer","content" : "..."}
AG->>SM : add_assistant_message()
AG-->>API : {ok : true, type : "answer", content, tool_trace}
API-->>FE : JSON响应
FE-->>U : 渲染回答与工具卡片
```

**图表来源**
- [api/ai_agent.py:76-110](file://api/ai_agent.py#L76-L110)
- [core/ai_agent/agent.py:174-209](file://core/ai_agent/agent.py#L174-L209)
- [core/ai_agent/agent.py:288-514](file://core/ai_agent/agent.py#L288-L514)
- [core/ai_agent/session.py:216-278](file://core/ai_agent/session.py#L216-L278)
- [core/ai_agent/executor.py:40-116](file://core/ai_agent/executor.py#L40-L116)
- [core/ai_agent/tools.py:39-95](file://core/ai_agent/tools.py#L39-L95)

## 详细组件分析

### REST路由：会话与聊天
- 会话管理：
  - 创建会话：POST /api/agent/sessions
  - 列出会话：GET /api/agent/sessions
  - 删除会话：DELETE /api/agent/sessions/<id>
  - 查询历史：GET /api/agent/sessions/<id>/messages?limit=50
- 聊天与确认：
  - 发送消息：POST /api/agent/chat
  - 确认执行：POST /api/agent/confirm

鉴权与透传：
- 所有路由均受登录保护。
- 将 Cookie、Authorization、X-Session-Token 透传给内部逻辑，保证工具执行时的身份一致。

请求/响应约定：
- 聊天请求体包含 session_id 与 message。
- 聊天响应包含 ok、type（answer/confirm_required/error）、content、tool_trace、pending_confirm。
- 确认请求体包含 session_id、tool_call_id、approved。

**章节来源**
- [api/ai_agent.py:34-71](file://api/ai_agent.py#L34-L71)
- [api/ai_agent.py:76-135](file://api/ai_agent.py#L76-L135)

### AIAgent：ReAct循环与消息编排
职责：
- 保存用户消息、构造 system prompt、执行 ReAct 循环。
- 解析LLM输出（answer/tool_call/confirm_required）。
- 对需要确认的工具进行拦截，缓存 pending 确认请求。
- 对工具结果进行格式化，必要时让LLM生成最终回答。
- 当LLM不可用时，使用本地意图识别兜底，避免空响应。

关键行为：
- MAX_REACT_ROUNDS限制工具调用轮数，超过则强制输出。
- 对网络/超时错误进行有限次重试，带退避。
- 兼容多种LLM响应格式（标准message.content、流式delta拼接、列表响应体）。
- 输出被截断时追加提示，并提供不完整内容的兜底文案。

```mermaid
flowchart TD
Start(["进入chat"]) --> SaveUser["保存用户消息"]
SaveUser --> BuildPrompt["构造system prompt"]
BuildPrompt --> Loop{"ReAct循环未超限?"}
Loop --> |是| CallLLM["调用LLM"]
CallLLM --> Parse["解析输出"]
Parse --> TypeAnswer{"type==answer?"}
TypeAnswer --> |是| ReturnAnswer["返回answer"]
TypeAnswer --> |否| TypeTool{"type==tool_call?"}
TypeTool --> |是| CheckConfirm{"requires_confirm?"}
CheckConfirm --> |是| CachePending["缓存pending确认"]
CachePending --> ReturnConfirm["返回confirm_required"]
CheckConfirm --> |否| ExecTool["执行工具"]
ExecTool --> AddToolMsg["添加工具消息"]
AddToolMsg --> Loop
TypeTool --> |否| TypeConfirm{"type==confirm_required?"}
TypeConfirm --> |是| CachePending2["缓存pending确认"]
CachePending2 --> ReturnConfirm2["返回confirm_required"]
TypeConfirm --> |否| Fallback["原文兜底返回"]
Loop --> |否| ForceOutput["强制输出工具链路摘要"]
ForceOutput --> End(["结束"])
ReturnAnswer --> End
ReturnConfirm --> End
ReturnConfirm2 --> End
Fallback --> End
```

**图表来源**
- [core/ai_agent/agent.py:174-209](file://core/ai_agent/agent.py#L174-L209)
- [core/ai_agent/agent.py:288-514](file://core/ai_agent/agent.py#L288-L514)

**章节来源**
- [core/ai_agent/agent.py:32-67](file://core/ai_agent/agent.py#L32-L67)
- [core/ai_agent/agent.py:516-519](file://core/ai_agent/agent.py#L516-L519)
- [core/ai_agent/agent.py:521-618](file://core/ai_agent/agent.py#L521-L618)
- [core/ai_agent/agent.py:620-698](file://core/ai_agent/agent.py#L620-L698)

### SessionManager：会话状态与上下文
职责：
- 会话CRUD：创建、获取、列出、删除、更新。
- 消息写入：用户消息、助手消息、工具消息。
- 历史加载：按最大条数滑窗加载，解析JSON字段。
- 上下文构建：组装OpenAI格式的messages列表（system + 历史 + 当前用户消息）。

上下文窗口：
- 默认最多保留20条消息作为上下文。
- assistant消息若含tool_calls，会转换为OpenAI function calling格式以便后续扩展。
- tool消息可携带结构化tool_result，便于LLM理解工具返回。

**章节来源**
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)

### ToolRegistry与工具定义
职责：
- 维护工具集合，支持注册、查找、导出OpenAI tools描述。
- 生成供ReAct Prompt使用的工具描述文本，标注是否需确认与参数摘要。
- 内置7个MVP工具：run_backup_task、run_inspection、list_recent_records、list_alert_predictions、get_storage_usage、list_tasks、get_inspection_report。

工具属性：
- name、description、parameters（OpenAI JSON Schema）、requires_confirm、executor。
- 部分工具标记requires_confirm=true，触发二次确认流程。

```mermaid
classDiagram
class ToolRegistry {
+register(tool)
+get(name)
+list_all()
+to_openai_tools()
+tools_description_for_prompt()
}
class Tool {
+name
+description
+parameters
+requires_confirm
+executor
}
ToolRegistry --> Tool : "管理多个工具"
```

**图表来源**
- [core/ai_agent/tools.py:17-95](file://core/ai_agent/tools.py#L17-L95)

**章节来源**
- [core/ai_agent/tools.py:39-95](file://core/ai_agent/tools.py#L39-L95)
- [core/ai_agent/tools.py:385-538](file://core/ai_agent/tools.py#L385-L538)

### ToolExecutor：参数校验与执行
职责：
- 根据工具名查找Tool，校验必填参数。
- 对requires_confirm工具直接返回needs_confirm标记，不执行。
- 优先调用本地executor函数，失败时回退到内部HTTP调用。
- 透传Cookie、Authorization、X-Session-Token等鉴权头。
- 统一包装非dict响应，避免调用方崩溃。

执行路径：
- 本地函数执行：低延迟、无session问题。
- HTTP回退：兼容旧工具定义，支持GET/POST，自动处理path占位符。

**章节来源**
- [core/ai_agent/executor.py:28-116](file://core/ai_agent/executor.py#L28-L116)
- [core/ai_agent/executor.py:118-215](file://core/ai_agent/executor.py#L118-L215)

### 权限控制与操作确认
权限控制：
- REST路由通过login_required装饰器保护。
- 聊天接口透传前端鉴权头，确保工具执行时具备相同身份。

操作确认：
- 对于requires_confirm工具，Agent在ReAct循环中拦截并返回confirm_required。
- 前端弹窗确认后调用POST /api/agent/confirm。
- 后端校验pending确认是否存在且匹配，拒绝则记录助手消息，批准则直接执行工具并生成综合回答。

**章节来源**
- [api/ai_agent.py:34-135](file://api/ai_agent.py#L34-L135)
- [core/ai_agent/agent.py:210-286](file://core/ai_agent/agent.py#L210-L286)
- [core/ai_agent/agent.py:386-411](file://core/ai_agent/agent.py#L386-L411)

### 自然语言指令解析与意图识别
- 通过SYSTEM_PROMPT_TEMPLATE约束LLM输出为JSON结构，明确answer/tool_call/confirm_required三种类型。
- Few-shot示例引导LLM正确选择工具与是否需要确认。
- 当LLM不可用或返回空内容时，启用本地意图识别兜底，确保用户得到实质性信息。

**章节来源**
- [core/ai_agent/agent.py:73-155](file://core/ai_agent/agent.py#L73-L155)
- [core/ai_agent/agent.py:317-339](file://core/ai_agent/agent.py#L317-L339)

### 会话状态管理、上下文保持与历史记录查询
- 会话标题：首条消息后若标题为“新对话”，自动替换为消息前20字。
- 上下文滑窗：默认最多20条消息，避免token爆炸。
- 历史记录查询：支持limit参数，返回role/content/tool_calls/tool_name/tool_result。

**章节来源**
- [core/ai_agent/session.py:93-118](file://core/ai_agent/session.py#L93-L118)
- [core/ai_agent/session.py:177-214](file://core/ai_agent/session.py#L177-L214)
- [core/ai_agent/session.py:216-278](file://core/ai_agent/session.py#L216-L278)

### AI模型配置、提示词模板与自定义工具扩展
- 模型配置：复用AIPredictor.get_config().ai_model，支持enabled开关、max_tokens、timeout。
- 提示词模板：SYSTEM_PROMPT_TEMPLATE动态注入工具描述，约束输出格式与Few-shot示例。
- 自定义工具扩展：通过ToolRegistry.register新增Tool，定义parameters与executor即可。

**章节来源**
- [core/ai_agent/agent.py:521-618](file://core/ai_agent/agent.py#L521-L618)
- [core/ai_agent/agent.py:516-519](file://core/ai_agent/agent.py#L516-L519)
- [core/ai_agent/tools.py:39-95](file://core/ai_agent/tools.py#L39-L95)

## 依赖关系分析
```mermaid
graph LR
API["api/ai_agent.py"] --> AGENT["core/ai_agent/agent.py"]
AGENT --> SESSION["core/ai_agent/session.py"]
AGENT --> EXECUTOR["core/ai_agent/executor.py"]
EXECUTOR --> TOOLS["core/ai_agent/tools.py"]
```

- API层依赖Agent与SessionManager。
- Agent依赖SessionManager、ToolExecutor与ToolRegistry。
- Executor依赖ToolRegistry。
- Tools提供工具定义与注册表。

潜在耦合点：
- Agent对AIPredictor._call_model的直接调用，需保持接口兼容。
- Executor对内部HTTP调用的回退路径，需确保业务API可用。

**图表来源**
- [api/ai_agent.py:20-24](file://api/ai_agent.py#L20-L24)
- [core/ai_agent/agent.py:23-28](file://core/ai_agent/agent.py#L23-L28)
- [core/ai_agent/executor.py:18-20](file://core/ai_agent/executor.py#L18-L20)
- [core/ai_agent/tools.py:1-8](file://core/ai_agent/tools.py#L1-L8)

**章节来源**
- [docs/ai-agent-design.md:137-210](file://docs/ai-agent-design.md#L137-L210)

## 性能与可靠性
- LLM调用重试：对network/timeout错误进行有限次重试，带退避。
- 输出上限与超时：对话场景显式增大max_tokens与timeout，避免长结果被截断。
- 工具执行优化：优先本地函数执行，降低HTTP开销与认证问题。
- 防死循环：对已执行的查询类工具不再重复调用，避免LLM陷入循环。
- 截断提示：当LLM输出被截断时追加提示，并提供不完整内容的兜底文案。

建议：
- 监控LLM调用成功率与延迟，关注超时与网络错误比例。
- 对高频工具调用增加缓存或限流，避免后端压力过大。
- 定期评估ReAct轮数上限与上下文窗口大小，平衡准确性与成本。

[本节为通用指导，不直接分析具体文件]

## 故障排查指南
常见问题与定位：
- LLM未返回有效内容：检查AI模型是否启用，查看错误分类是否为AI_MODEL_DISABLED。
- 工具不存在：确认ToolRegistry是否注册对应工具，或LLM是否幻觉调用未知工具。
- 参数缺失：检查required字段是否传入，ToolExecutor会返回缺少必填参数的错误。
- 内部HTTP失败：检查base_url、业务API可用性、鉴权头透传是否正确。
- 确认请求过期：确认pending_confirm是否仍在内存缓存中，或被其他请求覆盖。

日志与调试：
- 使用core.db.get_logger记录各模块日志，便于追踪调用链。
- 对LLM响应体进行打印（注意敏感信息），确认choices/message/delta结构。

**章节来源**
- [core/ai_agent/agent.py:317-339](file://core/ai_agent/agent.py#L317-L339)
- [core/ai_agent/agent.py:360-370](file://core/ai_agent/agent.py#L360-L370)
- [core/ai_agent/executor.py:52-71](file://core/ai_agent/executor.py#L52-L71)
- [core/ai_agent/executor.py:98-116](file://core/ai_agent/executor.py#L98-L116)

## 结论
AI智能体API通过REST路由、ReAct循环、会话管理与工具系统，实现了从自然语言到工具执行的闭环。其设计强调可控性、可观测性与健壮性：
- 通过Prompt约束与Few-shot示例提升意图识别准确率。
- 通过本地执行优先与HTTP回退保障工具执行稳定性。
- 通过会话上下文与历史记录支持多轮对话与审计追溯。
- 通过操作确认机制防止危险操作误执行。

未来可扩展方向包括Function Calling双模、SSE流式输出、RAG知识库与主动建议等。

[本节为总结性内容，不直接分析具体文件]

## 附录：API参考

### 会话管理
- POST /api/agent/sessions
  - 请求体：{title?: string}
  - 响应：{ok: boolean, session: object}
- GET /api/agent/sessions
  - 响应：{ok: boolean, sessions: array}
- DELETE /api/agent/sessions/{session_id}
  - 响应：{ok: boolean}
- GET /api/agent/sessions/{session_id}/messages?limit=50
  - 响应：{ok: boolean, messages: array}

**章节来源**
- [api/ai_agent.py:34-71](file://api/ai_agent.py#L34-L71)

### 聊天与确认
- POST /api/agent/chat
  - 请求体：{session_id: string, message: string}
  - 响应：{ok: boolean, type: "answer"/"confirm_required"/"error", content: string, tool_trace: array, pending_confirm: object}
- POST /api/agent/confirm
  - 请求体：{session_id: string, tool_call_id: string, approved: boolean}
  - 响应：{ok: boolean, type: "answer"/"rejected", content: string}

**章节来源**
- [api/ai_agent.py:76-135](file://api/ai_agent.py#L76-L135)

### 工具清单（MVP）
- run_backup_task：立即运行指定备份任务（需确认）
- run_inspection：立即执行巡检（需确认）
- list_recent_records：查询最近的备份执行记录
- list_alert_predictions：查询AI预测告警列表
- get_storage_usage：查询本地存储空间用量
- list_tasks：列出所有备份任务
- get_inspection_report：获取最新巡检报告详情

**章节来源**
- [core/ai_agent/tools.py:385-538](file://core/ai_agent/tools.py#L385-L538)