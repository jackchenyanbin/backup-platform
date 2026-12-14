# API接口文档

<cite>
**本文引用的文件**   
- [api/ai_agent.py](file://api/ai_agent.py)
- [core/ai_agent/agent.py](file://core/ai_agent/agent.py)
- [core/ai_agent/session.py](file://core/ai_agent/session.py)
- [core/ai_agent/tools.py](file://core/ai_agent/tools.py)
- [auth.py](file://auth.py)
- [api/__init__.py](file://api/__init__.py)
- [config.py](file://config.py)
- [core/ai_alert.py](file://core/ai_alert.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细接口说明](#详细接口说明)
6. [依赖关系分析](#依赖关系分析)
7. [性能与限流](#性能与限流)
8. [安全与认证授权](#安全与认证授权)
9. [客户端集成指南](#客户端集成指南)
10. [常见问题排查](#常见问题排查)
11. [结论](#结论)

## 简介
本文件为 AI 智能体 RESTful API 的完整接口文档，重点覆盖以下端点：
- POST /api/agent/chat：聊天对话
- POST /api/agent/confirm：确认执行危险操作

同时说明会话管理、认证授权机制、请求头要求、数据结构定义、错误码约定、版本兼容性、限流策略、安全防护措施，以及客户端集成与常见问题解决方案。

## 项目结构
AI 智能体相关代码主要分布在以下模块：
- api/ai_agent.py：REST 路由层，暴露 /api/agent/* 端点
- core/ai_agent/agent.py：AIAgent 核心，实现 ReAct 循环、工具调用、确认拦截、LLM 重试与降级
- core/ai_agent/session.py：SessionManager，负责会话与消息的 CRUD 及 LLM 上下文构建
- core/ai_agent/tools.py：ToolRegistry 与默认工具集（备份任务、巡检、记录查询、存储用量、告警预测等）
- auth.py：登录鉴权装饰器
- api/__init__.py：API 蓝图聚合与安全钩子（CSRF、全局未登录兜底）
- config.py：全局配置（Web 端口、会话超时、暴力破解防护等）
- core/ai_alert.py：AIPredictor，提供模型调用能力（被 AIAgent 复用）

```mermaid
graph TB
Client["客户端"] --> API["Flask API 路由<br/>api/ai_agent.py"]
API --> Auth["登录鉴权<br/>auth.py"]
API --> Agent["AIAgent 核心<br/>core/ai_agent/agent.py"]
Agent --> Session["会话管理<br/>core/ai_agent/session.py"]
Agent --> Tools["工具注册表与执行器<br/>core/ai_agent/tools.py"]
Agent --> Predictor["AI 预测/模型调用<br/>core/ai_alert.py"]
API --> GlobalSecurity["API 全局安全钩子<br/>api/__init__.py"]
```

**图表来源**
- [api/ai_agent.py:1-136](file://api/ai_agent.py#L1-L136)
- [auth.py:1-16](file://auth.py#L1-L16)
- [core/ai_agent/agent.py:158-210](file://core/ai_agent/agent.py#L158-L210)
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)
- [core/ai_agent/tools.py:39-96](file://core/ai_agent/tools.py#L39-L96)
- [core/ai_alert.py:230-305](file://core/ai_alert.py#L230-L305)
- [api/__init__.py:14-31](file://api/__init__.py#L14-L31)

**章节来源**
- [api/ai_agent.py:1-136](file://api/ai_agent.py#L1-L136)
- [core/ai_agent/agent.py:158-210](file://core/ai_agent/agent.py#L158-L210)
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)
- [core/ai_agent/tools.py:39-96](file://core/ai_agent/tools.py#L39-L96)
- [auth.py:1-16](file://auth.py#L1-L16)
- [api/__init__.py:14-31](file://api/__init__.py#L14-L31)
- [config.py:29-68](file://config.py#L29-L68)

## 核心组件
- AIAgent：处理用户消息的核心流程，包括加载会话历史、构造 ReAct system prompt、调用 LLM、解析输出、工具执行或确认拦截、保存消息到 session。
- SessionManager：封装会话和消息的 CRUD，提供创建/列出/获取/删除会话、添加用户/助手/工具消息、加载会话历史构建 LLM 输入上下文。
- ToolRegistry + 默认工具：注册并导出工具列表，包含备份任务执行、巡检、最近记录查询、存储用量查询、AI 预测告警查询、任务列表、巡检报告详情等。
- AIPredictor：外部模型调用封装，支持 OpenAI 兼容端点、超时与 token 上限控制、错误分类与降级。

**章节来源**
- [core/ai_agent/agent.py:158-210](file://core/ai_agent/agent.py#L158-L210)
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)
- [core/ai_agent/tools.py:39-96](file://core/ai_agent/tools.py#L39-L96)
- [core/ai_alert.py:230-305](file://core/ai_alert.py#L230-L305)

## 架构总览
AI 智能体 API 的整体交互流程如下：
- 客户端通过 Flask API 路由发送请求
- 路由层校验登录状态并透传必要请求头
- AIAgent 进行 ReAct 循环，必要时执化工具或触发确认拦截
- SessionManager 持久化消息与会话
- AIPredictor 负责与外部大模型服务通信

```mermaid
sequenceDiagram
participant C as "客户端"
participant R as "API 路由<br/>api/ai_agent.py"
participant A as "AIAgent<br/>core/ai_agent/agent.py"
participant S as "SessionManager<br/>core/ai_agent/session.py"
participant T as "工具执行器<br/>core/ai_agent/tools.py"
participant M as "模型调用<br/>core/ai_alert.py"
C->>R : POST /api/agent/chat {session_id, message}
R->>R : 校验登录、透传 Cookie/Authorization/X-Session-Token
R->>A : chat(session_id, user_message, request_headers)
A->>S : add_user_message()
A->>A : _react_loop()
A->>M : _call_model_with_messages()
M-->>A : LLM 返回 answer/tool_call/confirm_required
alt 需要确认
A-->>R : {ok : true, type : "confirm_required", pending_confirm}
R-->>C : 返回确认请求
C->>R : POST /api/agent/confirm {session_id, tool_call_id, approved}
R->>A : confirm_execute()
A->>T : execute(tool_name, args)
T-->>A : 工具结果
A->>M : 综合回答
A-->>R : {ok : true, type : "answer"}
R-->>C : 最终回答
else 直接回答
A-->>R : {ok : true, type : "answer"}
R-->>C : 最终回答
end
```

**图表来源**
- [api/ai_agent.py:76-135](file://api/ai_agent.py#L76-L135)
- [core/ai_agent/agent.py:174-210](file://core/ai_agent/agent.py#L174-L210)
- [core/ai_agent/session.py:93-175](file://core/ai_agent/session.py#L93-L175)
- [core/ai_alert.py:429-581](file://core/ai_alert.py#L429-L581)

## 详细接口说明

### 通用规范
- 基础路径：/api/agent
- 认证要求：所有 /api/agent/* 端点均要求已登录；未登录返回 401
- 请求格式：application/json
- 响应格式：JSON，统一包含 ok 字段表示成功与否，部分接口包含 type、content、tool_trace、pending_confirm 等字段

#### 公共响应字段
- ok：布尔值，表示本次请求是否成功
- error：字符串，失败时的错误信息
- type：枚举值，常见取值包括 answer、confirm_required、rejected、error
- content：面向用户的文本内容
- tool_calls：工具调用列表（可选）
- tool_trace：工具执行链路（可选）
- pending_confirm：待确认的执行请求（可选）

#### 公共请求头
- Cookie：用于维持登录态
- Authorization：可透传到内部 API（由路由层透传）
- X-Session-Token：可透传到内部 API（由路由层透传）
- Origin/Referer：写操作需同源校验（CSRF 防护），跨站请求将被拒绝

**章节来源**
- [api/ai_agent.py:14-24](file://api/ai_agent.py#L14-L24)
- [api/ai_agent.py:76-135](file://api/ai_agent.py#L76-L135)
- [api/__init__.py:14-31](file://api/__init__.py#L14-L31)
- [auth.py:7-15](file://auth.py#L7-L15)

### POST /api/agent/chat（聊天对话）
- 方法：POST
- 路径：/api/agent/chat
- 认证：必须已登录
- 请求体字段：
  - session_id：字符串，必填，会话 ID
  - message：字符串，必填，用户消息
- 响应体字段：
  - ok：布尔值
  - type：answer | confirm_required | error
  - content：字符串，回答内容或错误提示
  - tool_calls：数组，工具调用列表（可选）
  - tool_trace：数组，工具执行链路（可选）
  - pending_confirm：对象，待确认的执行请求（可选）
    - tool_call_id：字符串，确认请求唯一 ID
    - tool_name：字符串，工具名称
    - args：对象，工具参数
    - reason：字符串，需要确认的原因

#### 成功场景
- 纯问答：type=answer，content 为用户可读的回答
- 工具调用：type=answer，tool_trace 包含工具执行链路
- 需要确认：type=confirm_required，pending_confirm 包含 tool_call_id、tool_name、args、reason

#### 错误场景
- 缺少 session_id 或 message：返回 ok=false，error 提示缺失字段
- 会话不存在：返回 ok=false，error 提示“会话不存在”
- LLM 不可用或未配置：返回 ok=false，type=error，content 包含明确提示

#### 请求示例
```json
{
  "session_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "message": "列出所有备份任务"
}
```

#### 响应示例（成功-纯问答）
```json
{
  "ok": true,
  "type": "answer",
  "content": "当前共有 3 个备份任务：...",
  "tool_trace": []
}
```

#### 响应示例（需要确认）
```json
{
  "ok": true,
  "type": "confirm_required",
  "content": "即将执行备份任务 5，该操作会对数据库产生实际影响，请确认是否继续？",
  "pending_confirm": {
    "tool_call_id": "uuid-here",
    "tool_name": "run_backup_task",
    "args": {"task_id": "5"},
    "reason": "即将执行备份任务 5，该操作会对数据库产生实际影响，请确认是否继续？"
  },
  "tool_trace": []
}
```

#### 响应示例（错误）
```json
{
  "ok": false,
  "error": "缺少 session_id"
}
```

**章节来源**
- [api/ai_agent.py:76-110](file://api/ai_agent.py#L76-L110)
- [core/ai_agent/agent.py:174-210](file://core/ai_agent/agent.py#L174-L210)
- [core/ai_agent/agent.py:288-514](file://core/ai_agent/agent.py#L288-L514)

### POST /api/agent/confirm（确认执行）
- 方法：POST
- 路径：/api/agent/confirm
- 认证：必须已登录
- 请求体字段：
  - session_id：字符串，必填，会话 ID
  - tool_call_id：字符串，必填，确认请求唯一 ID
  - approved：布尔值，必填，是否批准执行
- 响应体字段：
  - ok：布尔值
  - type：answer | rejected | error
  - content：字符串，执行结果或拒绝提示
  - tool_trace：数组，工具执行链路（可选）

#### 成功场景
- 批准执行：type=answer，content 为综合回答，tool_trace 包含工具执行链路
- 拒绝执行：type=rejected，content 为“用户拒绝了该操作，已取消执行。”

#### 错误场景
- 缺少 session_id 或 tool_call_id：返回 ok=false，error 提示缺失字段
- 确认请求不存在或已过期：返回 ok=false，error 提示“确认请求不存在或已过期”
- 执行异常：返回 ok=false，type=error，content 包含错误信息

#### 请求示例
```json
{
  "session_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "tool_call_id": "uuid-here",
  "approved": true
}
```

#### 响应示例（批准执行）
```json
{
  "ok": true,
  "type": "answer",
  "content": "备份任务执行结果：success。",
  "tool_trace": [
    {
      "name": "run_backup_task",
      "args": {"task_id": "5"},
      "result": {"ok": true, "message": "任务 #5 执行结果: success", "data": {...}}
    }
  ]
}
```

#### 响应示例（拒绝执行）
```json
{
  "ok": true,
  "type": "rejected",
  "content": "用户拒绝了该操作，已取消执行。"
}
```

#### 响应示例（错误）
```json
{
  "ok": false,
  "error": "确认请求不存在或已过期"
}
```

**章节来源**
- [api/ai_agent.py:115-135](file://api/ai_agent.py#L115-L135)
- [core/ai_agent/agent.py:210-287](file://core/ai_agent/agent.py#L210-L287)

### 会话管理接口（补充）
- POST /api/agent/sessions：创建新会话，返回 session 对象
- GET /api/agent/sessions：列出所有会话
- DELETE /api/agent/sessions/{id}：删除会话及其消息
- GET /api/agent/sessions/{id}/messages：列出会话消息，支持 limit 参数

**章节来源**
- [api/ai_agent.py:34-71](file://api/ai_agent.py#L34-L71)

## 依赖关系分析
- API 路由依赖 auth.login_required 进行登录校验
- AIAgent 依赖 SessionManager 进行消息与会话管理
- AIAgent 依赖 ToolExecutor 与 ToolRegistry 进行工具执行
- AIAgent 依赖 AIPredictor 进行 LLM 调用
- API 全局安全钩子对写操作进行 CSRF 校验

```mermaid
classDiagram
class AIAgent {
+chat(session_id, user_message, request_headers) Dict
+confirm_execute(session_id, tool_call_id, approved) Dict
-_react_loop(session_id, system_prompt, context, user_message) Dict
-_build_system_prompt() String
-_call_model_with_messages(messages, max_retries) Dict
}
class SessionManager {
+create(title) String
+get_session(session_id) Dict
+list_sessions() List
+delete_session(session_id) Bool
+add_user_message(session_id, content) Dict
+add_assistant_message(session_id, content, tool_calls) Dict
+add_tool_message(session_id, tool_name, tool_result, content) Dict
+get_history(session_id, max_messages) List
+build_messages_for_llm(session_id, system_prompt, new_user_msg, max_messages) List
}
class ToolRegistry {
+register(tool) void
+get(name) Tool
+list_all() List
+to_openai_tools() List
+tools_description_for_prompt() String
}
class AIPredictor {
+get_config() Dict
+save_config(data) Dict
+_call_model(prompt, cfg, max_tokens, timeout) Dict
}
AIAgent --> SessionManager : "使用"
AIAgent --> ToolRegistry : "使用"
AIAgent --> AIPredictor : "调用模型"
```

**图表来源**
- [core/ai_agent/agent.py:158-210](file://core/ai_agent/agent.py#L158-L210)
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)
- [core/ai_agent/tools.py:39-96](file://core/ai_agent/tools.py#L39-L96)
- [core/ai_alert.py:230-305](file://core/ai_alert.py#L230-L305)

**章节来源**
- [core/ai_agent/agent.py:158-210](file://core/ai_agent/agent.py#L158-L210)
- [core/ai_agent/session.py:24-287](file://core/ai_agent/session.py#L24-L287)
- [core/ai_agent/tools.py:39-96](file://core/ai_agent/tools.py#L39-L96)
- [core/ai_alert.py:230-305](file://core/ai_alert.py#L230-L305)

## 性能与限流
- LLM 调用重试：网络层/超时错误最多重试一次，退避基数 1.5 秒
- 对话场景超时：显式设置为 60 秒，避免上游抖动导致整轮失败
- 对话场景 token 上限：显式设置为 4096，避免长列表被截断
- ReAct 轮数上限：最多 3 轮工具调用后强制输出
- 并发控制：备份任务通过全局并发控制器限制同时执行的备份数量（非 AI 智能体直接限流）

**章节来源**
- [core/ai_agent/agent.py:32-58](file://core/ai_agent/agent.py#L32-L58)
- [core/ai_agent/agent.py:573-618](file://core/ai_agent/agent.py#L573-L618)
- [core/ai_agent/agent.py:288-310](file://core/ai_agent/agent.py#L288-L310)
- [core/scheduler.py:25-43](file://core/scheduler.py#L25-L43)

## 安全与认证授权
- 登录鉴权：所有 /api/agent/* 端点要求已登录，未登录返回 401
- CSRF 防护：写操作校验 Origin/Referer 同源，跨站请求返回 403
- 全局未登录兜底：即使个别路由遗漏 @login_required，也不会匿名可访问
- 会话超时：默认 28800 秒（8 小时），可通过环境变量 SESSION_TIMEOUT 调整
- 暴力破解防护：连续失败次数上限与锁定时间可通过 LOGIN_MAX_FAILS 与 LOGIN_LOCK_MINUTES 调整

**章节来源**
- [auth.py:7-15](file://auth.py#L7-L15)
- [api/__init__.py:14-31](file://api/__init__.py#L14-L31)
- [config.py:60-68](file://config.py#L60-L68)

## 客户端集成指南
- 步骤一：登录系统，获取有效 Cookie
- 步骤二：调用 POST /api/agent/sessions 创建会话，获取 session_id
- 步骤三：调用 POST /api/agent/chat 发送消息，根据返回的 type 判断是否需要确认
- 步骤四：若返回 type=confirm_required，调用 POST /api/agent/confirm 提交确认
- 步骤五：根据最终返回的 type=answer 或 type=rejected 展示结果

#### 最佳实践
- 始终携带 Cookie 以维持登录态
- 在需要时透传 Authorization 与 X-Session-Token 给内部 API
- 对 LLM 不可用的情况做友好降级提示
- 对确认请求设置超时与幂等保护

**章节来源**
- [api/ai_agent.py:34-135](file://api/ai_agent.py#L34-L135)
- [core/ai_agent/agent.py:174-210](file://core/ai_agent/agent.py#L174-L210)

## 常见问题排查
- 问题：返回“未登录”
  - 原因：Cookie 无效或未携带
  - 解决：确保登录后再调用 API，并携带 Cookie
- 问题：返回“CSRF 校验失败”
  - 原因：Origin/Referer 跨站
  - 解决：确保同源请求或移除 Origin/Referer
- 问题：LLM 返回空内容
  - 原因：模型未配置或不可达
  - 解决：检查 AI 模型配置，启用并配置大模型服务
- 问题：确认请求不存在或已过期
  - 原因：tool_call_id 不匹配或会话已清理
  - 解决：确保使用正确的 session_id 与 tool_call_id

**章节来源**
- [auth.py:7-15](file://auth.py#L7-L15)
- [api/__init__.py:14-31](file://api/__init__.py#L14-L31)
- [core/ai_agent/agent.py:317-339](file://core/ai_agent/agent.py#L317-L339)

## 结论
AI 智能体 API 提供了完整的聊天对话与确认执行能力，支持会话管理、工具调用、LLM 重试与降级、CSRF 防护与登录鉴权。客户端应遵循认证要求、会话管理与确认流程，结合错误处理与性能优化建议，实现稳定可靠的集成。