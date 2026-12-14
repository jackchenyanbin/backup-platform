# API参考文档

<cite>
**本文引用的文件**   
- [README.md](file://README.md)
- [app.py](file://app.py)
- [config.py](file://config.py)
- [auth.py](file://auth.py)
- [api/__init__.py](file://api/__init__.py)
- [api/tasks.py](file://api/tasks.py)
- [api/records.py](file://api/records.py)
- [api/storage.py](file://api/storage.py)
- [api/rt.py](file://api/rt.py)
- [api/ai_agent.py](file://api/ai_agent.py)
- [api/plugins.py](file://api/plugins.py)
- [api/system.py](file://api/system.py)
- [api/restore.py](file://api/restore.py)
- [api/policy.py](file://api/policy.py)
- [api/lifecycle.py](file://api/lifecycle.py)
- [api/sync.py](file://api/sync.py)
- [api/inspection.py](file://api/inspection.py)
- [api/deploy.py](file://api/deploy.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与速率限制](#性能与速率限制)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：API端点速查表](#附录api端点速查表)

## 简介
本参考文档面向使用“数据备份管理平台”RESTful API的开发者与集成方，覆盖任务管理、记录查询、存储配置、实时备份、AI智能体、插件管理等主要API组。文档包含HTTP方法、URL模式、请求/响应格式、认证与安全机制、错误码与状态码说明，并提供客户端集成建议与调试方法。

平台基于Flask构建，所有REST接口统一挂载在蓝图/api下，路径前缀为/api；除少数公开端点外，均要求登录会话鉴权并具备CSRF同源校验。

## 项目结构
- 应用入口与页面路由由主程序提供，REST API通过蓝图聚合注册。
- 全局安全钩子（鉴权、CSRF）在蓝图初始化时生效。
- 各业务模块以独立文件组织，便于扩展与维护。

```mermaid
graph TB
A["应用入口<br/>app.py"] --> B["蓝图聚合<br/>api/__init__.py"]
B --> C["任务管理<br/>api/tasks.py"]
B --> D["记录与下载<br/>api/records.py"]
B --> E["存储目标<br/>api/storage.py"]
B --> F["实时管控<br/>api/rt.py"]
B --> G["AI智能体<br/>api/ai_agent.py"]
B --> H["插件管理<br/>api/plugins.py"]
B --> I["系统与仪表盘<br/>api/system.py"]
B --> J["恢复执行<br/>api/restore.py"]
B --> K["保护策略<br/>api/policy.py"]
B --> L["生命周期<br/>api/lifecycle.py"]
B --> M["数据同步<br/>api/sync.py"]
B --> N["巡检<br/>api/inspection.py"]
B --> O["数据库部署<br/>api/deploy.py"]
```

图示来源
- [app.py:49-77](file://app.py#L49-L77)
- [api/__init__.py:8-53](file://api/__init__.py#L8-L53)

章节来源
- [app.py:49-77](file://app.py#L49-L77)
- [api/__init__.py:8-53](file://api/__init__.py#L8-L53)

## 核心组件
- 认证与会话：基于Flask session的口令鉴权，登录失败次数过多将锁定IP；API层对写操作进行Origin/Referer同源校验。
- 安全头：默认设置X-Content-Type-Options、X-Frame-Options、Referrer-Policy、X-XSS-Protection、CSP等。
- 下载安全：仅允许从BACKUP_ROOT内下载备份文件，防止路径穿越。
- 配置优先级：代码默认值 < 环境变量 < config.json；敏感项如SECRET_KEY优先从环境变量或持久化密钥文件加载。

章节来源
- [auth.py:7-15](file://auth.py#L7-L15)
- [app.py:62-75](file://app.py#L62-L75)
- [api/__init__.py:14-47](file://api/__init__.py#L14-L47)
- [config.py:34-59](file://config.py#L34-L59)

## 架构总览
下图展示一次典型API调用流程：浏览器/客户端发起请求，经Flask应用后进入蓝图安全门控，再分发到具体业务模块，最终返回JSON结果。

```mermaid
sequenceDiagram
participant Client as "客户端"
participant Flask as "Flask应用<br/>app.py"
participant Gate as "API安全门控<br/>api/__init__.py"
participant Handler as "业务处理器<br/>各api/*.py"
participant Core as "核心服务<br/>core/*"
Client->>Flask : HTTP /api/...
Flask->>Gate : before_request(鉴权+CSRF)
alt 未登录或跨站
Gate-->>Client : 401/403
else 通过
Gate->>Handler : 路由分发
Handler->>Core : 调用业务逻辑
Core-->>Handler : 结果/异常
Handler-->>Client : JSON响应
end
```

图示来源
- [app.py:49-77](file://app.py#L49-L77)
- [api/__init__.py:14-31](file://api/__init__.py#L14-L31)

## 详细组件分析

### 认证与安全
- 登录接口：POST /login（支持JSON或表单），失败计数达到阈值后按分钟级锁定IP；成功返回JSON或重定向。
- 登出接口：GET /logout，清除会话。
- API全局鉴权：除白名单路径外，所有/api/*需已登录；写操作校验Origin/Referer同源。
- 安全响应头：默认启用多项防护头与CSP。

章节来源
- [app.py:79-114](file://app.py#L79-L114)
- [auth.py:7-15](file://auth.py#L7-L15)
- [api/__init__.py:14-31](file://api/__init__.py#L14-L31)
- [app.py:62-75](file://app.py#L62-L75)

### 任务管理（Tasks）
- GET /api/tasks：列出任务，支持按db_type过滤与排除。
- POST /api/tasks：创建任务，校验db_type、name与biz_system长度。
- GET /api/tasks/{id}：获取任务详情。
- PUT /api/tasks/{id}：更新任务，部分更新语义，biz_system存在则非空校验。
- DELETE /api/tasks/{id}：删除任务。
- POST /api/tasks/{id}/run：立即执行任务，支持backup_type覆盖；文件备份可能异步返回202。
- GET /api/tasks/template：下载CSV模板用于批量导入。
- POST /api/tasks/import：批量导入CSV任务。
- GET /api/tasks/{id}/list-databases：拉取库列表，原有连接失败自动回退JDBC通道。

请求示例（创建任务）
- 方法：POST
- URL：/api/tasks
- 头部：Content-Type: application/json；Cookie: 有效会话
- 主体：{ name, db_type, host, port, username, password, db_name, backup_type, backup_mode, schedule_type, cron_expr, interval_minutes, enabled, retention_days, extra_options }
- 响应：{ id, ok: true }，状态码201

请求示例（立即执行）
- 方法：POST
- URL：/api/tasks/{task_id}/run
- 主体：{ backup_type }（可选）
- 响应：记录对象；若accepted=true则返回202

错误码
- 400：参数非法或不完整（如不支持的db_type、必填字段缺失）。
- 404：任务不存在。
- 500：内部错误（如拉库失败且无兜底结果）。

章节来源
- [api/tasks.py:71-98](file://api/tasks.py#L71-L98)
- [api/tasks.py:101-176](file://api/tasks.py#L101-L176)
- [api/tasks.py:179-259](file://api/tasks.py#L179-L259)

### 记录查询与下载（Records）
- GET /api/records：分页/过滤查询备份记录，返回size_human。
- GET /api/records/{id}：获取单条记录详情。
- GET /api/records/{id}/download：安全下载备份文件（仅BACKUP_ROOT内）。
- GET /api/records/export：导出备份记录报告（csv/docx/pdf）。
- GET /api/records/overrun-stats：超长/超频统计，含阈值配置读取与计算。
- GET/POST/PUT /api/settings/backup-quality-thresholds：备份质量阈值配置。

请求示例（导出报告）
- 方法：GET
- URL：/api/records/export?format=pdf
- 响应：二进制PDF文件流

请求示例（超长/超频统计）
- 方法：GET
- URL：/api/records/overrun-stats
- 响应：{ thresholds, long_running, frequency, totals }

错误码
- 400：下载路径不合法或文件不存在。
- 404：记录不存在。
- 500：内部错误。

章节来源
- [api/records.py:95-170](file://api/records.py#L95-L170)
- [api/records.py:173-345](file://api/records.py#L173-L345)

### 存储配置（Storage）
- GET /api/storage/types：支持的存储类型与依赖检查。
- GET /api/storage/targets：列出所有存储目标（脱敏）。
- GET /api/storage/targets/{id}：获取单个目标详情。
- POST /api/storage/targets：创建存储目标（加密secret_key）。
- PUT /api/storage/targets/{id}：更新存储目标。
- DELETE /api/storage/targets/{id}：删除存储目标。
- POST /api/storage/targets/{id}/test：测试连接，写入last_error/last_test_at。
- POST /api/storage/targets/{id}/default：设为该层级默认目标。
- GET /api/storage/enabled：按tier筛选启用的目标。
- GET /api/storage/stats：各级别统计与依赖。
- GET /api/storage/usage：本地磁盘用量概览。
- POST /api/storage/replicate/{record_id}：手动触发三级复制。
- GET /api/storage/replicate/{record_id}/status：复制状态查询。
- GET/POST /api/storage/replication-config：复制策略配置。

请求示例（创建目标）
- 方法：POST
- URL：/api/storage/targets
- 主体：{ name, type, tier, endpoint, access_key, secret_key, bucket, region, prefix, enabled, is_default, remark }
- 响应：{ id, ok: true }

请求示例（测试连接）
- 方法：POST
- URL：/api/storage/targets/{target_id}/test
- 主体：{ secret_key }（可选，临时覆盖）
- 响应：{ ok, message, ms }

错误码
- 400：缺少必填字段、不支持的类型、参数非法。
- 404：目标不存在。
- 500：内部错误。

章节来源
- [api/storage.py:55-211](file://api/storage.py#L55-L211)
- [api/storage.py:214-391](file://api/storage.py#L214-L391)

### 实时备份与管控（RT & CDC）
- GET /api/rt/status：守护总体状态与各worker健康。
- GET /api/rt/health：健康汇总卡片。
- GET /api/rt/tasks：实时任务列表（含健康快照）。
- GET /api/rt/capabilities：环境自检（watchdog/CDC客户端）。
- GET /api/rt/points：恢复点列表（时间轴选点）。
- GET /api/rt/timeline：时间轴聚合（分桶+缺口）。
- GET /api/rt/window：可恢复窗口。
- POST /api/rt/preview：恢复计划预览（dry_run）。
- POST /api/rt/recover：执行PITR恢复。
- POST /api/rt/tasks/{id}/trigger：立即捕获一次。
- POST /api/rt/tasks/{id}/restart：复位并重启worker。
- PUT /api/rt/tasks/{id}/config：更新实时保护配置（白名单字段）。
- POST /api/rt/control：start/stop/reconcile守护控制。

请求示例（执行恢复）
- 方法：POST
- URL：/api/rt/recover
- 主体：{ task_id, target_ts, target, dry_run, force }
- 响应：{ ok, plan/result/message }

错误码
- 400：参数非法或缺失。
- 404：任务不存在。
- 500：内部错误。

章节来源
- [api/rt.py:158-461](file://api/rt.py#L158-L461)

### AI智能体（Agent）
- POST /api/agent/sessions：创建会话。
- GET /api/agent/sessions：列出会话。
- DELETE /api/agent/sessions/{id}：删除会话。
- GET /api/agent/sessions/{id}/messages：列出消息。
- POST /api/agent/chat：发送消息（answer/confirm_required/error）。
- POST /api/agent/confirm：确认执行危险操作。

请求示例（聊天）
- 方法：POST
- URL：/api/agent/chat
- 主体：{ session_id, message }
- 响应：{ ok, type, content, tool_trace, pending_confirm }

错误码
- 400：缺少session_id或message。
- 404：会话不存在。

章节来源
- [api/ai_agent.py:34-136](file://api/ai_agent.py#L34-L136)

### 插件管理（Plugins）
- GET /api/plugins：列出插件与运行时状态（支持category、host_id）。
- GET /api/plugins/categories：分类聚合。
- GET /api/plugins/hosts：可用主机列表（本机+SSH）。
- GET /api/plugins/recommend：推荐待装插件（按db_types与OS）。
- GET /api/plugins/{pid}：插件详情。
- POST /api/plugins/{pid}/install：安装插件（异步）。
- POST /api/plugins/{pid}/uninstall：卸载插件。
- GET /api/plugins/{pid}/state：安装进度轮询。
- GET /api/plugins/{pid}/log：安装日志。
- POST /api/plugins/batch-install：批量安装（ids或db_types）。

请求示例（批量安装）
- 方法：POST
- URL：/api/plugins/batch-install
- 主体：{ ids: [...], host_id } 或 { db_types: ["mysql","redis"], host_id }
- 响应：{ ok, queued, failed, host_id }

错误码
- 400：未指定要安装的插件或参数非法。
- 404：插件不存在。

章节来源
- [api/plugins.py:55-278](file://api/plugins.py#L55-L278)

### 系统与仪表盘（System）
- GET /api/meta：元信息（db_types、display_names、端口、demo_mode、调度开关）。
- GET /api/dashboard：仪表盘KPI与健康评分。
- GET /api/scheduler：调度器状态。
- POST /api/scheduler/reload：重载调度器。
- GET /api/logs：系统日志查询。
- POST /api/logs/clear：清理日志。
- GET/POST /api/notify-config：通知配置（邮件渠道测试）。
- GET/POST /api/pool-crypto：存储池加密密钥配置与测试。

请求示例（测试通知）
- 方法：POST
- URL：/api/notify-config/test
- 响应：{ ok, message/error }

请求示例（保存KMS配置）
- 方法：POST
- URL：/api/pool-crypto
- 主体：{ mode, pool_key | kms_provider, kms_endpoint, kms_key_id, ... }
- 响应：{ ok, self_test, message }

错误码
- 400：字段缺失或无效。
- 404：资源不存在。
- 500：内部错误。

章节来源
- [api/system.py:17-511](file://api/system.py#L17-L511)

### 数据恢复（Restore）
- GET /api/restores：恢复记录列表。
- GET /api/records/enriched：带任务/主机信息的备份记录（供恢复页下拉）。
- POST /api/restores：创建恢复任务（异步执行）。

请求示例（创建恢复）
- 方法：POST
- URL：/api/restores
- 主体：{ record_id, target_host_id, target_host, target_db, target_port, operator, target_host_user, target_host_password }
- 响应：恢复执行结果；不存在记录返回404

错误码
- 400：record_id必填。
- 404：备份记录不存在。

章节来源
- [api/restore.py:10-71](file://api/restore.py#L10-L71)

### 保护策略（Policy）
- GET /api/policy：列出策略及绑定任务数。
- POST /api/policy：创建策略（level: core/important/general）。
- GET /api/policy/{id}：获取策略详情与绑定任务。
- PUT /api/policy/{id}：更新策略。
- DELETE /api/policy/{id}：删除策略（先解绑）。
- POST /api/policy/{id}/bind：批量绑定任务。
- DELETE /api/policy/{id}/bind：解绑任务（留空则全部解绑）。

错误码
- 400：参数非法（如level不在枚举中）。
- 404：策略不存在。

章节来源
- [api/policy.py:35-119](file://api/policy.py#L35-L119)

### 生命周期（Lifecycle）
- GET /api/lifecycle：状态概览（各级备份集计数/容量/配置）。
- POST /api/lifecycle/config：保存生命周期策略。
- POST /api/lifecycle/run：手动触发一次流转。

错误码
- 400：参数非法。
- 500：内部错误。

章节来源
- [api/lifecycle.py:22-45](file://api/lifecycle.py#L22-L45)

### 数据同步（Sync）
- GET /api/sync-tasks：列出同步任务。
- POST /api/sync-tasks：创建同步任务。
- GET /api/sync-tasks/{id}：获取任务。
- PUT /api/sync-tasks/{id}：更新任务。
- DELETE /api/sync-tasks/{id}：删除任务。
- POST /api/sync-tasks/{id}/run：立即执行（实时模式后台线程常驻）。
- POST /api/sync-tasks/{id}/stop：停止实时同步。
- POST /api/sync-tasks/{id}/test/source|target：测试源/目标连接。
- GET /api/sync-tasks/{id}/tables：列出源表。
- GET /api/sync-tasks/{id}/columns：列出列映射。
- GET /api/sync-tasks/{id}/records：同步记录。
- GET /api/sync-tasks/{id}/flink-config：生成Flink配置。
- POST /api/sync-tasks/{id}/validate：Schema兼容性校验。
- POST /api/sync-tasks/{id}/verify：迁移后数据校验。
- 兼容旧路径：/api/sync/tasks/* 与 /api/sync/records。

请求示例（运行同步）
- 方法：POST
- URL：/api/sync-tasks/{task_id}/run
- 响应：{ success, message }

错误码
- 400：参数非法或侧边标识错误。
- 404：任务不存在。
- 500：内部错误。

章节来源
- [api/sync.py:24-289](file://api/sync.py#L24-L289)

### 巡检（Inspection）
- POST /api/inspection/run：触发巡检（可指定task_id与triggered_by）。
- GET /api/inspection/records：巡检记录列表。
- GET/POST /api/inspection/schedule：读取/保存巡检调度配置（cron校验）。
- GET /api/inspection/records/export：导出巡检报告（csv/docx/pdf）。

错误码
- 400：启用时必须填写cron表达式或cron非法。
- 500：内部错误。

章节来源
- [api/inspection.py:12-127](file://api/inspection.py#L12-L127)

### 数据库部署（Deploy）
- POST /api/deploy/upload：上传安装包（限扩展名）。
- GET /api/deploy：列出部署记录。
- POST /api/deploy：创建部署任务。
- GET /api/deploy/{id}：获取部署详情。
- PUT /api/deploy/{id}：更新部署。
- DELETE /api/deploy/{id}：删除部署。
- POST /api/deploy/{id}/run：异步执行部署（返回202 accepted）。
- GET /api/deploy/{id}/log：查看部署日志。

请求示例（创建部署）
- 方法：POST
- URL：/api/deploy
- 主体：{ name, db_type, host_id/direct_host, direct_port, direct_user, config_json }
- 响应：{ id, ok: true }

错误码
- 400：必填字段缺失或文件类型不支持。
- 404：部署记录不存在。
- 409：正在执行中。
- 500：内部错误。

章节来源
- [api/deploy.py:19-133](file://api/deploy.py#L19-L133)

## 依赖关系分析
- app.py负责应用初始化、页面路由与安全头设置，并注册api蓝图。
- api/__init__.py定义全局安全门控（鉴权、CSRF）与公共工具safe_download_path，并导入各业务模块。
- 各api模块依赖auth.login_required装饰器与core业务层（models、scheduler、db等）。

```mermaid
graph LR
App["app.py"] --> BP["api/__init__.py"]
BP --> T["api/tasks.py"]
BP --> R["api/records.py"]
BP --> S["api/storage.py"]
BP --> RT["api/rt.py"]
BP --> AG["api/ai_agent.py"]
BP --> PL["api/plugins.py"]
BP --> SY["api/system.py"]
BP --> RS["api/restore.py"]
BP --> PO["api/policy.py"]
BP --> LC["api/lifecycle.py"]
BP --> SC["api/sync.py"]
BP --> IN["api/inspection.py"]
BP --> DP["api/deploy.py"]
```

图示来源
- [app.py:49-77](file://app.py#L49-L77)
- [api/__init__.py:50-53](file://api/__init__.py#L50-L53)

章节来源
- [app.py:49-77](file://app.py#L49-L77)
- [api/__init__.py:50-53](file://api/__init__.py#L50-L53)

## 性能与速率限制
- 登录暴力破解防护：连续失败达到阈值后锁定IP若干分钟（内存限流）。
- 最大请求体大小：20GB（适配安装包上传）。
- 会话安全：HttpOnly、SameSite=Lax、可选Secure；会话超时可配置。
- 备份质量监控：超长/超频阈值可配置，统计接口提供KPI。
- 实时守护：守护进程tick间隔、重试退避、配额告警等参数可配置。

章节来源
- [app.py:24-59](file://app.py#L24-L59)
- [config.py:65-67](file://config.py#L65-L67)
- [api/records.py:173-345](file://api/records.py#L173-L345)
- [config.py:141-182](file://config.py#L141-L182)

## 故障排查指南
- 登录失败：检查用户名/密码、是否被IP锁定；查看系统日志。
- 下载失败：确认备份路径在BACKUP_ROOT内；检查文件是否存在。
- 存储目标不可达：使用测试连接接口定位错误；检查凭据与网络。
- 实时守护未启动：检查能力探测与环境依赖；使用control接口start/reconcile。
- 通知未送达：使用测试通知接口验证SMTP连通性；检查授权码/TLS设置。
- 插件安装失败：查看安装日志与状态；确认目标主机OS与包管理器。

章节来源
- [api/records.py:119-129](file://api/records.py#L119-L129)
- [api/storage.py:185-211](file://api/storage.py#L185-L211)
- [api/rt.py:217-224](file://api/rt.py#L217-L224)
- [api/system.py:284-381](file://api/system.py#L284-L381)
- [api/plugins.py:229-278](file://api/plugins.py#L229-L278)

## 结论
本参考文档系统化梳理了平台的REST API族，涵盖任务、记录、存储、实时、AI、插件、系统、恢复、策略、生命周期、同步、巡检与部署等关键能力。通过统一的鉴权与CSRF机制、安全的下载与密钥管理、以及丰富的运维与监控接口，平台为生产环境的备份与容灾提供了稳定可靠的API支撑。

## 附录：API端点速查表
- 任务管理
  - GET /api/tasks
  - POST /api/tasks
  - GET /api/tasks/{id}
  - PUT /api/tasks/{id}
  - DELETE /api/tasks/{id}
  - POST /api/tasks/{id}/run
  - GET /api/tasks/template
  - POST /api/tasks/import
  - GET /api/tasks/{id}/list-databases
- 记录与下载
  - GET /api/records
  - GET /api/records/{id}
  - GET /api/records/{id}/download
  - GET /api/records/export
  - GET /api/records/overrun-stats
  - GET/POST/PUT /api/settings/backup-quality-thresholds
- 存储配置
  - GET /api/storage/types
  - GET /api/storage/targets
  - GET /api/storage/targets/{id}
  - POST /api/storage/targets
  - PUT /api/storage/targets/{id}
  - DELETE /api/storage/targets/{id}
  - POST /api/storage/targets/{id}/test
  - POST /api/storage/targets/{id}/default
  - GET /api/storage/enabled
  - GET /api/storage/stats
  - GET /api/storage/usage
  - POST /api/storage/replicate/{record_id}
  - GET /api/storage/replicate/{record_id}/status
  - GET/POST /api/storage/replication-config
- 实时管控
  - GET /api/rt/status
  - GET /api/rt/health
  - GET /api/rt/tasks
  - GET /api/rt/capabilities
  - GET /api/rt/points
  - GET /api/rt/timeline
  - GET /api/rt/window
  - POST /api/rt/preview
  - POST /api/rt/recover
  - POST /api/rt/tasks/{id}/trigger
  - POST /api/rt/tasks/{id}/restart
  - PUT /api/rt/tasks/{id}/config
  - POST /api/rt/control
- AI智能体
  - POST /api/agent/sessions
  - GET /api/agent/sessions
  - DELETE /api/agent/sessions/{id}
  - GET /api/agent/sessions/{id}/messages
  - POST /api/agent/chat
  - POST /api/agent/confirm
- 插件管理
  - GET /api/plugins
  - GET /api/plugins/categories
  - GET /api/plugins/hosts
  - GET /api/plugins/recommend
  - GET /api/plugins/{pid}
  - POST /api/plugins/{pid}/install
  - POST /api/plugins/{pid}/uninstall
  - GET /api/plugins/{pid}/state
  - GET /api/plugins/{pid}/log
  - POST /api/plugins/batch-install
- 系统与仪表盘
  - GET /api/meta
  - GET /api/dashboard
  - GET /api/scheduler
  - POST /api/scheduler/reload
  - GET /api/logs
  - POST /api/logs/clear
  - GET/POST /api/notify-config
  - GET/POST /api/pool-crypto
- 数据恢复
  - GET /api/restores
  - GET /api/records/enriched
  - POST /api/restores
- 保护策略
  - GET /api/policy
  - POST /api/policy
  - GET /api/policy/{id}
  - PUT /api/policy/{id}
  - DELETE /api/policy/{id}
  - POST /api/policy/{id}/bind
  - DELETE /api/policy/{id}/bind
- 生命周期
  - GET /api/lifecycle
  - POST /api/lifecycle/config
  - POST /api/lifecycle/run
- 数据同步
  - GET /api/sync-tasks
  - POST /api/sync-tasks
  - GET /api/sync-tasks/{id}
  - PUT /api/sync-tasks/{id}
  - DELETE /api/sync-tasks/{id}
  - POST /api/sync-tasks/{id}/run
  - POST /api/sync-tasks/{id}/stop
  - POST /api/sync-tasks/{id}/test/{side}
  - GET /api/sync-tasks/{id}/tables
  - GET /api/sync-tasks/{id}/columns
  - GET /api/sync-tasks/{id}/records
  - GET /api/sync-tasks/{id}/flink-config
  - POST /api/sync-tasks/{id}/validate
  - POST /api/sync-tasks/{id}/verify
  - 兼容路径：/api/sync/tasks/* 与 /api/sync/records
- 巡检
  - POST /api/inspection/run
  - GET /api/inspection/records
  - GET/POST /api/inspection/schedule
  - GET /api/inspection/records/export
- 数据库部署
  - POST /api/deploy/upload
  - GET /api/deploy
  - POST /api/deploy
  - GET /api/deploy/{id}
  - PUT /api/deploy/{id}
  - DELETE /api/deploy/{id}
  - POST /api/deploy/{id}/run
  - GET /api/deploy/{id}/log