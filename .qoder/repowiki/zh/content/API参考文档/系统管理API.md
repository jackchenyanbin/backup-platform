# 系统管理API

<cite>
**本文引用的文件**   
- [README.md](file://README.md)
- [app.py](file://app.py)
- [config.py](file://config.py)
- [auth.py](file://auth.py)
- [api/system.py](file://api/system.py)
- [api/hosts.py](file://api/hosts.py)
- [core/ssh_hosts.py](file://core/ssh_hosts.py)
- [api/tasks.py](file://api/tasks.py)
- [core/models.py](file://core/models.py)
- [core/scheduler.py](file://core/scheduler.py)
- [core/engines/base.py](file://core/engines/base.py)
- [api/sync.py](file://api/sync.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与容量规划](#性能与容量规划)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本参考文档聚焦“系统管理API”，覆盖以下能力：
- 主机管理（SSH 主机纳管、连接测试）
- 用户认证与会话安全
- 系统配置与健康检查（仪表盘、调度器状态、日志、通知配置、存储池加密）
- 备份任务与批量操作（创建、更新、删除、立即执行、模板下载、CSV 批量导入）
- SSH 连接管理与远程命令执行（通过 paramiko 连通性探测与远端命令执行）
- 服务管理与配置分发（调度器启停/重载、通知渠道配置、KMS 密钥托管）
- 监控数据采集与告警（仪表盘健康评分、超长/超频统计入口、通知渠道）
- 系统性能指标、资源使用统计与容量规划（全局重删、存储层级、合成全量、并发控制）

该文档以代码为依据，提供接口契约、数据流、错误处理与可视化图示，帮助运维与开发者快速集成。

## 项目结构
系统基于 Flask 构建，REST API 通过蓝图注册到主应用；鉴权由装饰器统一拦截；核心业务逻辑位于 core 包；各功能域在 api 包下按职责拆分。

```mermaid
graph TB
A["Flask 应用<br/>app.py"] --> B["API 蓝图集合<br/>api/*"]
A --> C["鉴权装饰器<br/>auth.py"]
B --> D["系统/仪表盘/通知/KMS<br/>api/system.py"]
B --> E["SSH 主机管理<br/>api/hosts.py"]
B --> F["备份任务与批量操作<br/>api/tasks.py"]
B --> G["数据同步 API<br/>api/sync.py"]
D --> H["模型与元数据<br/>core/models.py"]
E --> I["SSH 主机服务<br/>core/ssh_hosts.py"]
F --> J["调度与执行<br/>core/scheduler.py"]
J --> K["引擎抽象层<br/>core/engines/base.py"]
```

**图表来源**
- [app.py:49-77](file://app.py#L49-L77)
- [api/system.py:10-14](file://api/system.py#L10-L14)
- [api/hosts.py:5-7](file://api/hosts.py#L5-L7)
- [api/tasks.py:7-10](file://api/tasks.py#L7-L10)
- [api/sync.py:9-19](file://api/sync.py#L9-L19)
- [core/models.py:1-14](file://core/models.py#L1-L14)
- [core/ssh_hosts.py:1-8](file://core/ssh_hosts.py#L1-L8)
- [core/scheduler.py:1-10](file://core/scheduler.py#L1-L10)
- [core/engines/base.py:120-138](file://core/engines/base.py#L120-L138)

**章节来源**
- [README.md:136-212](file://README.md#L136-L212)
- [app.py:49-77](file://app.py#L49-L77)

## 核心组件
- 用户认证与会话
  - 登录页面与 JSON 登录、会话 Cookie 安全策略、暴力破解防护（IP 级锁定）。
- 系统配置与健康检查
  - 仪表盘聚合指标、调度器状态查询与重载、日志查询与清理、通知渠道配置与测试、存储池加密密钥（本地/KMS）配置与自检。
- SSH 主机管理
  - 主机增删改查、凭据加密存储、连接测试（paramiko）、结果持久化。
- 备份任务与批量操作
  - 任务 CRUD、立即执行（支持异步文件任务）、模板下载、CSV 批量导入、数据库列表拉取（优先原生客户端，失败回退 JDBC）。
- 调度与执行
  - APScheduler 后台调度、并发控制、保护策略解析、通知触发、实时备份集成。
- 引擎抽象
  - 统一备份/恢复/合成全量/列出备份集等接口契约，跨主机恢复、远程优先回退策略。

**章节来源**
- [app.py:49-114](file://app.py#L49-L114)
- [config.py:34-67](file://config.py#L34-L67)
- [auth.py:7-15](file://auth.py#L7-L15)
- [api/system.py:17-511](file://api/system.py#L17-L511)
- [api/hosts.py:10-61](file://api/hosts.py#L10-L61)
- [core/ssh_hosts.py:17-181](file://core/ssh_hosts.py#L17-L181)
- [api/tasks.py:71-259](file://api/tasks.py#L71-L259)
- [core/scheduler.py:224-417](file://core/scheduler.py#L224-L417)
- [core/engines/base.py:120-138](file://core/engines/base.py#L120-L138)

## 架构总览
系统管理API的整体调用链如下：前端或外部系统通过 HTTP 访问 Flask 路由，经鉴权后进入对应 API 模块，再调用 core 层的模型、调度器与引擎，最终落盘或触发通知。

```mermaid
sequenceDiagram
participant Client as "客户端"
participant App as "Flask 应用<br/>app.py"
participant Auth as "鉴权<br/>auth.py"
participant SysAPI as "系统API<br/>api/system.py"
participant HostAPI as "主机API<br/>api/hosts.py"
participant TaskAPI as "任务API<br/>api/tasks.py"
participant CoreModels as "模型层<br/>core/models.py"
participant Scheduler as "调度器<br/>core/scheduler.py"
participant Engine as "引擎抽象<br/>core/engines/base.py"
Client->>App : HTTP 请求
App->>Auth : 校验会话/登录
Auth-->>App : 通过或未登录
App->>SysAPI : GET /api/dashboard, /api/logs, /api/notify-config...
App->>HostAPI : GET/POST/PUT/DELETE /api/hosts, /test
App->>TaskAPI : GET/POST/PUT/DELETE /api/tasks, /run
SysAPI->>CoreModels : 读取系统配置/日志/指标
TaskAPI->>Scheduler : run_task_now(task_id)
Scheduler->>Engine : backup/restore/synthesize_full
Engine-->>Scheduler : BackupResult
Scheduler-->>TaskAPI : 记录与状态
TaskAPI-->>Client : JSON 响应
```

**图表来源**
- [app.py:49-77](file://app.py#L49-L77)
- [auth.py:7-15](file://auth.py#L7-L15)
- [api/system.py:17-511](file://api/system.py#L17-L511)
- [api/hosts.py:10-61](file://api/hosts.py#L10-L61)
- [api/tasks.py:101-176](file://api/tasks.py#L101-L176)
- [core/models.py:1-14](file://core/models.py#L1-L14)
- [core/scheduler.py:224-417](file://core/scheduler.py#L224-L417)
- [core/engines/base.py:120-138](file://core/engines/base.py#L120-L138)

## 详细组件分析

### 用户认证与会话安全
- 登录接口
  - GET/POST /login：支持表单与 JSON；JSON 返回 {ok} 或 {error}。
  - 暴力破解防护：连续失败达到阈值后锁定 IP 指定分钟数。
  - 常量时间比较防止时序侧信道。
- 会话安全
  - HttpOnly、SameSite=Lax、可选 Secure；会话超时可配置。
- 鉴权装饰器
  - @login_required：未登录时 API 返回 401，页面跳转登录页。

```mermaid
flowchart TD
Start(["登录请求"]) --> CheckLocked["检查IP是否被锁定"]
CheckLocked --> |是| ReturnLock["返回锁定提示(429)"]
CheckLocked --> |否| Compare["常量时间比较用户名/密码"]
Compare --> |成功| SetSession["设置会话并返回成功"]
Compare --> |失败| IncFail["累计失败次数"]
IncFail --> ReturnErr["返回认证失败(401)"]
```

**图表来源**
- [app.py:79-109](file://app.py#L79-L109)
- [auth.py:7-15](file://auth.py#L7-L15)
- [config.py:65-67](file://config.py#L65-L67)

**章节来源**
- [app.py:49-114](file://app.py#L49-L114)
- [auth.py:7-15](file://auth.py#L7-L15)
- [config.py:34-67](file://config.py#L34-L67)

### 系统配置与健康检查
- 元信息与仪表盘
  - GET /api/meta：返回支持的数据库类型、显示名、默认端口、演示模式、调度开关。
  - GET /api/dashboard：汇总任务数、记录数、状态分布、总量、最近记录、健康评分、压缩率、加密任务数。
- 调度器
  - GET /api/scheduler：查询调度器状态。
  - POST /api/scheduler/reload：重载调度器。
- 日志
  - GET /api/logs：分页、级别、来源过滤。
  - POST /api/logs/clear：清空日志。
- 通知配置
  - GET/POST /api/notify-config：获取/保存通知配置（不回显密码），兼容新旧格式。
  - POST /api/notify-config/test：发送测试邮件，验证 SMTP 连通性。
- 存储池加密（KMS）
  - GET/POST /api/pool-crypto：获取/保存本地密钥库或 KMS 配置，保存后自动自检。
  - POST /api/pool-crypto/test：测试 KMS 连通性。

```mermaid
classDiagram
class SystemAPI {
+meta()
+dashboard()
+sched_status()
+sched_reload()
+logs()
+clear_logs()
+get_notify_config()
+save_notify_config()
+test_notify_config()
+get_pool_crypto()
+save_pool_crypto()
+test_pool_crypto()
}
class Models {
+list_tasks()
+list_records()
+list_logs()
+list_log_sources()
+clear_logs()
+get_system_config()
+set_system_config()
}
SystemAPI --> Models : "读取/写入系统配置与日志"
```

**图表来源**
- [api/system.py:17-511](file://api/system.py#L17-L511)
- [core/models.py:141-168](file://core/models.py#L141-L168)
- [core/models.py:540-570](file://core/models.py#L540-L570)

**章节来源**
- [api/system.py:17-511](file://api/system.py#L17-L511)
- [core/models.py:141-168](file://core/models.py#L141-L168)
- [core/models.py:540-570](file://core/models.py#L540-L570)

### SSH 主机管理（主机纳管与连接测试）
- 接口
  - GET /api/hosts：列出主机（不返回明文密码）。
  - POST /api/hosts：创建主机（必填 name、hostname）。
  - GET /api/hosts/<id>：获取主机详情。
  - PUT /api/hosts/<id>：更新主机。
  - DELETE /api/hosts/<id>：删除主机。
  - POST /api/hosts/<id>/test：测试连接（paramiko），返回 ok/message/banner/os_type。
- 实现要点
  - 凭据加密存储（XOR+base64），host_key 唯一标识 user@hostname:port。
  - test_connection 独立连接，执行 uname/id/echo 命令验证连通性，并持久化 last_status/last_check_at。

```mermaid
sequenceDiagram
participant Client as "客户端"
participant HostAPI as "主机API<br/>api/hosts.py"
participant SSHService as "SSH服务<br/>core/ssh_hosts.py"
participant DB as "SQLite"
participant Paramiko as "paramiko"
Client->>HostAPI : POST /api/hosts/<id>/test
HostAPI->>SSHService : test_connection(host_id)
SSHService->>DB : get_host(include_secret=True)
SSHService->>Paramiko : 建立SSH连接并执行命令
Paramiko-->>SSHService : 输出与退出码
SSHService->>DB : 更新last_status/last_check_at
SSHService-->>HostAPI : {ok,message,banner,...}
HostAPI-->>Client : JSON 响应
```

**图表来源**
- [api/hosts.py:56-61](file://api/hosts.py#L56-L61)
- [core/ssh_hosts.py:115-181](file://core/ssh_hosts.py#L115-L181)

**章节来源**
- [api/hosts.py:10-61](file://api/hosts.py#L10-L61)
- [core/ssh_hosts.py:17-181](file://core/ssh_hosts.py#L17-L181)

### 备份任务与批量操作
- 接口
  - GET /api/tasks：列出任务（支持 db_type 过滤）。
  - POST /api/tasks：创建任务（校验 db_type/name/biz_system）。
  - GET /api/tasks/<id>：获取任务详情。
  - PUT /api/tasks/<id>：更新任务（编辑时 biz_system 存在才校验）。
  - DELETE /api/tasks/<id>：删除任务。
  - POST /api/tasks/<id>/run：立即执行（文件任务异步返回 202）。
  - GET /api/tasks/template：下载 CSV 模板。
  - POST /api/tasks/import：批量导入 CSV。
  - GET /api/tasks/<id>/list-databases：拉取目标实例的库列表（优先原生客户端，失败回退 JDBC）。
- 实现要点
  - 业务系统字段长度限制与必填校验。
  - 批量导入跳过示例行与不支持类型，记录错误行号。
  - 任务变更自动 reload_scheduler。

```mermaid
flowchart TD
Start(["批量导入CSV"]) --> ReadFile["读取UTF-8-SIG编码内容"]
ReadFile --> ParseRows["逐行解析为字典"]
ParseRows --> Validate["校验name/db_type/业务系统"]
Validate --> |通过| CreateTask["创建任务(白名单字段)"]
Validate --> |失败| RecordError["记录错误信息"]
CreateTask --> Reload["reload_scheduler()"]
RecordError --> End(["返回created/skipped/errors"])
Reload --> End
```

**图表来源**
- [api/tasks.py:211-259](file://api/tasks.py#L211-L259)
- [core/models.py:31-64](file://core/models.py#L31-L64)

**章节来源**
- [api/tasks.py:71-259](file://api/tasks.py#L71-L259)
- [core/models.py:31-64](file://core/models.py#L31-L64)

### 调度与执行（服务管理与配置分发）
- 单次执行
  - run_task_now：立即执行一次备份；文件任务异步执行返回 accepted。
  - _execute_backup_core：解析保护策略、并行度、执行引擎、生成记录、通知。
- 调度器生命周期
  - start_scheduler/reload_scheduler/stop_scheduler：APScheduler 后台调度。
  - _register_rt_backup：集成实时备份（RT）守护进程与周期任务。
- 并发控制
  - _ConcurrencyController：从 system_config 读取最大并发数，动态重建信号量。

```mermaid
sequenceDiagram
participant TaskAPI as "任务API"
participant Scheduler as "调度器"
participant Policy as "保护策略"
participant Engine as "引擎"
participant Notifier as "通知"
TaskAPI->>Scheduler : run_task_now(task_id, backup_type)
Scheduler->>Policy : resolve(task)
Policy-->>Scheduler : parallel/backup_strategy
Scheduler->>Engine : backup/restore/synthesize_full
Engine-->>Scheduler : BackupResult
Scheduler->>Notifier : notify(success/failure)
Scheduler-->>TaskAPI : 返回记录或accepted
```

**图表来源**
- [core/scheduler.py:224-417](file://core/scheduler.py#L224-L417)
- [core/scheduler.py:1047-1078](file://core/scheduler.py#L1047-L1078)
- [core/engines/base.py:120-138](file://core/engines/base.py#L120-L138)

**章节来源**
- [core/scheduler.py:224-417](file://core/scheduler.py#L224-L417)
- [core/scheduler.py:1047-1078](file://core/scheduler.py#L1047-L1078)
- [core/engines/base.py:120-138](file://core/engines/base.py#L120-L138)

### 数据同步（Reader/Writer 风格）
- 接口
  - GET/POST /api/sync-tasks：列出/创建同步任务。
  - 其他同步相关接口（列/表枚举、连接测试、校验、Flink 配置生成）由 core.sync.engine 暴露，API 层封装。
- 实现要点
  - 同步任务字段包含源/目标连接、映射、增量列、批大小、WHERE 条件、Flink 配置等。
  - 创建任务后 reload_scheduler，以便定时同步生效。

```mermaid
classDiagram
class SyncAPI {
+list_tasks()
+create_task()
}
class SyncEngine {
+generate_flink_config()
+list_sync_columns()
+list_sync_tables()
+run_sync_task()
+test_sync_connection()
+validate_sync_task()
+verify_sync_task()
}
SyncAPI --> SyncEngine : "调用执行与校验"
```

**图表来源**
- [api/sync.py:9-19](file://api/sync.py#L9-L19)
- [api/sync.py:24-46](file://api/sync.py#L24-L46)

**章节来源**
- [api/sync.py:1-48](file://api/sync.py#L1-L48)
- [core/models.py:617-758](file://core/models.py#L617-L758)

## 依赖关系分析
- 应用层依赖
  - app.py 注册蓝图 api_bp，并在 after_request 注入安全头。
  - auth.py 提供 @login_required 装饰器，统一拦截未登录请求。
- API 层依赖
  - api/system.py 依赖 models、scheduler、db、config。
  - api/hosts.py 依赖 ssh_hosts。
  - api/tasks.py 依赖 models、scheduler、engines.supported_types/get_engine。
  - api/sync.py 依赖 models、scheduler、core.sync.engine。
- 核心层依赖
  - core/models.py 封装所有元数据读写（任务、记录、策略、同步、巡检等）。
  - core/scheduler.py 协调引擎执行、通知、日志与 RT 集成。
  - core/engines/base.py 定义统一引擎契约与跨主机恢复。

```mermaid
graph LR
App["app.py"] --> API_System["api/system.py"]
App --> API_Hosts["api/hosts.py"]
App --> API_Tasks["api/tasks.py"]
App --> API_Sync["api/sync.py"]
API_System --> Models["core/models.py"]
API_System --> Scheduler["core/scheduler.py"]
API_Hosts --> SSH["core/ssh_hosts.py"]
API_Tasks --> Scheduler
API_Tasks --> Engines["core/engines/base.py"]
API_Sync --> Models
API_Sync --> SyncEng["core.sync.engine"]
```

**图表来源**
- [app.py:49-77](file://app.py#L49-L77)
- [api/system.py:10-14](file://api/system.py#L10-L14)
- [api/hosts.py:5-7](file://api/hosts.py#L5-L7)
- [api/tasks.py:7-10](file://api/tasks.py#L7-L10)
- [api/sync.py:9-19](file://api/sync.py#L9-L19)
- [core/models.py:1-14](file://core/models.py#L1-L14)
- [core/scheduler.py:1-10](file://core/scheduler.py#L1-L10)
- [core/engines/base.py:120-138](file://core/engines/base.py#L120-L138)

**章节来源**
- [app.py:49-77](file://app.py#L49-L77)
- [api/system.py:10-14](file://api/system.py#L10-L14)
- [api/hosts.py:5-7](file://api/hosts.py#L5-L7)
- [api/tasks.py:7-10](file://api/tasks.py#L7-L10)
- [api/sync.py:9-19](file://api/sync.py#L9-L19)

## 性能与容量规划
- 并发控制
  - 调度器通过 _ConcurrencyController 限制同时执行的备份数量，上限来自 system_config.max_concurrent_backups（默认保守值）。
- 存储层级与生命周期
  - L1 MinIO（热数据）、L2 S3（冷数据归档）、L3 本地导出（离线转移）；生命周期按龄/容量下沉与到期清理。
- 副本优化与重删
  - 永久增量链 + 自动合成全量；合成时统计 dedup_saved_bytes；全局重删 sha256 索引与节省空间统计。
- 容量规划建议
  - 根据备份体积增长趋势与保留策略（天数/份数）估算 L1/L2 容量；结合重删比与压缩率评估实际占用。
  - 关注超长/超频备份 KPI，调整并行度与带宽限制。

**章节来源**
- [core/scheduler.py:25-44](file://core/scheduler.py#L25-L44)
- [README.md:32-38](file://README.md#L32-L38)
- [README.md:77-88](file://README.md#L77-L88)
- [README.md:95-98](file://README.md#L95-L98)

## 故障排查指南
- 登录失败
  - 检查 IP 是否被锁定（LOGIN_MAX_FAILS/LOGIN_LOCK_MINUTES），确认用户名/密码与 SECRET_KEY。
- 通知配置无效
  - 使用 /api/notify-config/test 验证 SMTP；注意授权码、TLS/SSL 端口差异。
- SSH 主机连接失败
  - 检查 host_key 是否正确（user@hostname:port），确认 paramiko 已安装；查看 last_status/last_check_at。
- 任务执行异常
  - 查看 /api/logs 过滤 ERROR；检查保护策略与并行度；确认客户端工具已安装（插件市场）。
- 存储池加密问题
  - 使用 /api/pool-crypto/test 测试 KMS；确认环境变量 BACKUP_POOL_KEY 或系统设置中的密钥有效。

**章节来源**
- [app.py:79-109](file://app.py#L79-L109)
- [config.py:65-67](file://config.py#L65-L67)
- [api/system.py:284-381](file://api/system.py#L284-L381)
- [core/ssh_hosts.py:115-181](file://core/ssh_hosts.py#L115-L181)
- [api/system.py:484-511](file://api/system.py#L484-L511)

## 结论
本系统管理API围绕“主机管理、认证鉴权、系统配置与健康检查、备份任务与批量操作、调度与执行、数据同步”构建了完整的运维闭环。通过统一的引擎抽象、严格的鉴权与安全头、可扩展的通知与KMS机制，以及并发控制与存储层级优化，平台在生产环境具备高可用与可观测性。建议在生产部署中：
- 修改默认口令与 SECRET_KEY，启用 HTTPS 与反向代理。
- 合理配置并发与保留策略，结合重删与压缩降低存储成本。
- 使用通知与巡检机制保障稳定性，定期演练恢复流程。