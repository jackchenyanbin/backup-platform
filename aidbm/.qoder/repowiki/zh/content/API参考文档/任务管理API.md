# 任务管理API

<cite>
**本文引用的文件**   
- [api/tasks.py](file://api/tasks.py)
- [core/scheduler.py](file://core/scheduler.py)
- [core/models.py](file://core/models.py)
- [app.py](file://app.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细接口参考](#详细接口参考)
6. [依赖关系分析](#依赖关系分析)
7. [性能与并发控制](#性能与并发控制)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介
本文件为“备份任务管理”REST API 的完整参考文档，覆盖任务的创建、查询、更新、删除、立即执行、批量导入与模板下载等能力。同时说明：
- 请求参数校验规则
- 响应格式定义
- HTTP 状态码与业务错误码
- 任务生命周期状态转换
- 并发控制机制（全局并发上限、带宽令牌桶、避峰窗口）
- 调度配置（cron/间隔/混合全量+增量）
- 执行结果回调（通知、邮件、日志、校验和补算、自动校验、三级存储复制）

注意：当前代码库未提供显式的“暂停/恢复/取消”任务端点；任务启用/禁用通过 `enabled` 字段控制，调度器按该字段决定是否注册定时任务。

## 项目结构
与任务管理API直接相关的代码主要分布在以下位置：
- `api/tasks.py`：Flask Blueprint 暴露的任务相关 REST 端点
- `core/scheduler.py`：调度与执行核心（APScheduler、并发控制、带宽限速、避峰、通知、校验、复制）
- `core/models.py`：数据访问层（任务CRUD、记录、策略绑定、展示派生字段）
- `app.py`：应用入口、蓝图注册、页面路由与安全头

```mermaid
graph TB
Client["客户端"] --> Flask["Flask 应用<br/>app.py"]
Flask --> TasksAPI["任务API蓝图<br/>api/tasks.py"]
TasksAPI --> Models["数据访问层<br/>core/models.py"]
TasksAPI --> Scheduler["调度与执行核心<br/>core/scheduler.py"]
Scheduler --> Engines["引擎层<br/>core.engines.*"]
Scheduler --> Storage["存储层<br/>core.storage"]
Scheduler --> Notifier["通知层<br/>core.notifier / email_template"]
```

**图表来源**
- [app.py:77-77](file://app.py#L77-L77)
- [api/tasks.py:10-10](file://api/tasks.py#L10-L10)
- [core/scheduler.py:1-10](file://core/scheduler.py#L1-L10)
- [core/models.py:1-7](file://core/models.py#L1-L7)

**章节来源**
- [app.py:49-77](file://app.py#L49-L77)
- [api/tasks.py:1-11](file://api/tasks.py#L1-L11)

## 核心组件
- 任务API蓝图：统一挂载 `/api/tasks/*` 路径，所有端点均要求登录认证。
- 调度器：基于 APScheduler 的后台调度，支持 cron、interval、混合全量+增量调度。
- 模型层：任务字段白名单、加密敏感字段、策略绑定、展示派生字段。
- 执行流程：立即执行或调度触发 → 前置检查 → 引擎备份 → 结果落库 → 自动校验 → 通知 → 远程存储与保留策略。

**章节来源**
- [api/tasks.py:71-176](file://api/tasks.py#L71-L176)
- [core/scheduler.py:224-417](file://core/scheduler.py#L224-L417)
- [core/models.py:15-64](file://core/models.py#L15-L64)

## 架构总览
下图展示了“立即执行备份”的关键调用链：API → 调度器 → 引擎 → 存储/通知/校验。

```mermaid
sequenceDiagram
participant C as "客户端"
participant A as "Flask API<br/>api/tasks.py"
participant S as "调度器<br/>core/scheduler.py"
participant M as "模型层<br/>core/models.py"
participant E as "引擎层<br/>core.engines"
participant ST as "存储层<br/>core.storage"
participant N as "通知层<br/>notifier/email_template"
C->>A : POST /api/tasks/{id}/run
A->>S : run_task_now(task_id, backup_type)
S->>M : get_task(task_id, include_secret=True)
alt db_type=file
S-->>A : {"accepted" : true, "task_id", "status" : "running"}
Note over S : 后台线程异步执行
else 其他类型
S->>E : engine.backup(backup_type)
E-->>S : BackupResult
S->>M : create_record(...)
S->>ST : upload_to_remote()
S->>N : notify(success/failure)
S-->>A : record
end
A-->>C : JSON 响应
```

**图表来源**
- [api/tasks.py:165-176](file://api/tasks.py#L165-L176)
- [core/scheduler.py:224-246](file://core/scheduler.py#L224-L246)
- [core/scheduler.py:258-417](file://core/scheduler.py#L258-L417)
- [core/models.py:481-489](file://core/models.py#L481-L489)

## 详细接口参考

### 通用约定
- 鉴权：所有端点均需登录（由蓝图钩子与装饰器保证）。
- 请求体：JSON，除非明确为文件上传。
- 响应：JSON，包含业务字段；错误时返回 `{error: string}` 或 `{ok: bool}`。
- 状态码：
  - 200：成功
  - 201：创建成功
  - 202：已接受（异步任务提交）
  - 400：参数校验失败
  - 404：资源不存在
  - 500：服务器内部错误

#### 获取任务对应数据库实例的库列表
- 方法：GET
- 路径：`/api/tasks/{task_id}/list-databases`
- 用途：用于备份范围多选 UI（MySQL/MariaDB/PostgreSQL/Kingbase/Oracle/达梦等）
- 参数：
  - path 参数：`task_id`（整数）
- 行为：
  - 优先使用原有连接方式（SSH/本机客户端）拉取库列表；为空或异常时回退 JDBC 通道
  - 过滤系统库/模板库
- 响应：
  - 成功：`{databases: string[], type: "schemas"|"databases", via_jdbc: boolean}`
  - 失败：`{error: string, databases: []}`，HTTP 500
- 错误码：
  - 404：任务不存在
  - 500：拉取失败（含原有连接失败与JDBC兜底失败）

**章节来源**
- [api/tasks.py:71-98](file://api/tasks.py#L71-L98)

#### 列出任务
- 方法：GET
- 路径：`/api/tasks`
- 查询参数：
  - `db_type`：按数据库类型过滤
  - `db_type_exclude`：排除某数据库类型
- 响应：任务列表数组（不含密码明文）
- 备注：列表会附加策略信息（policy/policy_name），并计算展示派生字段（biz_label、backup_type_display 等）

**章节来源**
- [api/tasks.py:101-108](file://api/tasks.py#L101-L108)
- [core/models.py:141-168](file://core/models.py#L141-L168)

#### 创建任务
- 方法：POST
- 路径：`/api/tasks`
- 请求体字段（部分关键字段）：
  - `name`：必填
  - `db_type`：必填，且必须在支持的数据库类型集合中
  - `biz_system`：新建时必填，长度不超过 64 字符
  - `host/port/username/password/db_name`：连接信息
  - `backup_type`：默认 full
  - `backup_mode`：默认 logical
  - `schedule_type`：none/cron/interval
  - `cron_expr`：cron 表达式
  - `interval_minutes`：间隔分钟数
  - `enabled`：是否启用（1/0）
  - `retention_days`：保留天数
  - `extra_options`：扩展选项（如 file 类型的 source/target 配置）
  - `policy_id`：保护策略ID（可选）
- 响应：
  - 成功：`{id: int, ok: true}`，HTTP 201
  - 失败：`{error: string}`，HTTP 400（不支持的 db_type、name 为空、biz_system 校验失败）
- 副作用：创建成功后重载调度器（reload_scheduler）

**章节来源**
- [api/tasks.py:111-125](file://api/tasks.py#L111-L125)
- [core/models.py:31-64](file://core/models.py#L31-L64)

#### 获取任务详情
- 方法：GET
- 路径：`/api/tasks/{task_id}`
- 响应：任务对象（不含密码明文）
- 错误码：
  - 404：任务不存在

**章节来源**
- [api/tasks.py:128-134](file://api/tasks.py#L128-L134)
- [core/models.py:132-138](file://core/models.py#L132-L138)

#### 更新任务
- 方法：PUT
- 路径：`/api/tasks/{task_id}`
- 请求体：部分更新（仅白名单字段生效）
- 校验：
  - 若存在 `biz_system` 字段但为空/空白，返回 400
  - 长度限制与新建一致（≤64）
- 响应：
  - 成功：`{ok: true}`
  - 失败：`{error: string}`，HTTP 400/404
- 副作用：更新成功后重载调度器

**章节来源**
- [api/tasks.py:137-154](file://api/tasks.py#L137-L154)
- [core/models.py:67-95](file://core/models.py#L67-L95)

#### 删除任务
- 方法：DELETE
- 路径：`/api/tasks/{task_id}`
- 响应：`{ok: true}`
- 副作用：级联删除备份记录与恢复记录后删除任务，并重载调度器

**章节来源**
- [api/tasks.py:157-162](file://api/tasks.py#L157-L162)
- [core/models.py:98-108](file://core/models.py#L98-L108)

#### 立即执行任务
- 方法：POST
- 路径：`/api/tasks/{task_id}/run`
- 请求体：
  - `backup_type`：可选，覆盖任务默认备份类型
- 行为：
  - 文件类型任务（db_type=file）：异步执行，立即返回 202 + `{"accepted": true, "task_id", "status":"running"}`
  - 其他类型：同步执行，返回完整备份记录
- 错误码：
  - 404：任务不存在

**章节来源**
- [api/tasks.py:165-176](file://api/tasks.py#L165-L176)
- [core/scheduler.py:224-246](file://core/scheduler.py#L224-L246)

#### 下载任务模板
- 方法：GET
- 路径：`/api/tasks/template`
- 查询参数：
  - `type`：`db` 或 `file`，默认 `db`
- 响应：CSV 文件（UTF-8 BOM），包含示例行与列头（name、biz_system、db_type、host、port、username、password、db_name、backup_type、backup_mode、schedule_type、cron_expr、interval_minutes、enabled、retention_days、extra_options、备注说明）

**章节来源**
- [api/tasks.py:179-208](file://api/tasks.py#L179-L208)

#### 批量导入任务
- 方法：POST
- 路径：`/api/tasks/import`
- 请求体：multipart/form-data，字段 `file`（CSV，UTF-8 BOM）
- 处理逻辑：
  - 跳过示例行（name 以“示例-”开头）
  - 跳过缺失 name 或 db_type 的行
  - 不支持的 db_type 记入 errors
  - 其他字段缺省值按默认处理（如 backup_type=full、backup_mode=logical、schedule_type=none）
- 响应：
  - `{created: int, skipped: int, errors: string[]}`

**章节来源**
- [api/tasks.py:211-259](file://api/tasks.py#L211-L259)

### 任务生命周期与状态
- 初始状态：新建任务时 `last_status="never"`
- 执行中：调度或手动触发时置为 `running`
- 成功：引擎返回 success 时置为 `success`
- 失败：引擎异常或 preflight 失败时置为 `failed`
- 未执行：从未运行过的任务显示 `never`
- 暂停/恢复：当前无独立暂停/恢复端点；通过 `enabled` 控制是否参与调度（true/false）

```mermaid
stateDiagram-v2
[*] --> Never : "新建任务"
Never --> Running : "立即执行/调度触发"
Running --> Success : "备份成功"
Running --> Failed : "备份失败"
Success --> Running : "再次执行"
Failed --> Running : "再次执行"
```

**图表来源**
- [core/models.py:31-37](file://core/models.py#L31-L37)
- [core/scheduler.py:281-288](file://core/scheduler.py#L281-L288)
- [core/scheduler.py:308-317](file://core/scheduler.py#L308-L317)

**章节来源**
- [core/models.py:31-37](file://core/models.py#L31-L37)
- [core/scheduler.py:281-317](file://core/scheduler.py#L281-L317)

### 调度配置与优先级
- 调度类型：
  - cron：标准 cron 表达式
  - interval：按分钟间隔
  - mixed_backup：混合全量+增量（分别注册 full/incremental 两个 job）
- 星期选择：用户侧 0=周一...6=周日，转换为 APScheduler day_of_week
- 优先级与避峰：
  - protection_level：core/important/general
  - peak_hours：形如 `09:00-18:00` 的避峰窗口，一般任务在峰期降速传输
- 并发控制：
  - max_concurrent_backups：全局并发上限（默认 2）
  - bandwidth_cap_mbps：带宽限速（令牌桶，单位 Mbps）

**章节来源**
- [core/scheduler.py:25-140](file://core/scheduler.py#L25-L140)
- [core/scheduler.py:507-548](file://core/scheduler.py#L507-L548)
- [core/scheduler.py:910-954](file://core/scheduler.py#L910-L954)

### 执行结果回调机制
- 通知：成功/失败均调用 notifier.Notifier 发送通知
- 邮件：渲染 HTML 卡片样式邮件（失败时回退纯文本）
- 校验和补算：对未落 checksum 的产物进行 sha256 补算
- 自动校验：文件存在、可读、类型特定探测（MySQL/PG 头部检测）
- 存储复制：成功后上传到远程存储，应用保留策略，并异步复制到 L2/L3

**章节来源**
- [core/scheduler.py:317-417](file://core/scheduler.py#L317-L417)
- [core/scheduler.py:551-623](file://core/scheduler.py#L551-L623)

## 依赖关系分析
- API 层依赖：
  - auth.login_required：登录鉴权
  - core.models：任务CRUD、记录、策略
  - core.scheduler：调度与执行
  - core.engines：数据库引擎抽象
- 调度器依赖：
  - apscheduler：BackgroundScheduler、CronTrigger、IntervalTrigger
  - core.storage：远程存储上传与保留策略
  - core.notifier/email_template：通知与邮件
  - core.restore_extras：CDC 基线捕获（MySQL/PG）
  - core.tier_replication：三级存储复制

```mermaid
graph LR
TasksAPI["api/tasks.py"] --> Models["core/models.py"]
TasksAPI --> Scheduler["core/scheduler.py"]
Scheduler --> Engines["core.engines.*"]
Scheduler --> Storage["core.storage"]
Scheduler --> Notifier["core.notifier"]
Scheduler --> Email["core.email_template"]
Scheduler --> RestoreExtras["core.restore_extras"]
Scheduler --> TierReplication["core.tier_replication"]
```

**图表来源**
- [api/tasks.py:7-10](file://api/tasks.py#L7-L10)
- [core/scheduler.py:16-19](file://core/scheduler.py#L16-L19)

**章节来源**
- [api/tasks.py:7-10](file://api/tasks.py#L7-L10)
- [core/scheduler.py:16-19](file://core/scheduler.py#L16-L19)

## 性能与并发控制
- 全局并发上限：通过信号量限制同时执行的备份数量，默认 2，可配置
- 带宽令牌桶：按字节消耗令牌，不足时 sleep 模拟节流，最大单次睡眠 5s
- 避峰窗口：在高峰时段对一般任务降速，核心/重要任务不受影响
- 文件任务异步：db_type=file 立即返回 202，后台线程执行，避免阻塞请求
- 调度器重载：创建/更新/删除任务后 reload_scheduler，确保新调度生效

```mermaid
flowchart TD
Start(["进入备份执行"]) --> Acquire["获取全局并发许可"]
Acquire --> Precheck["引擎前置检查"]
Precheck --> |失败| Fail["标记失败并记录"]
Precheck --> |通过| EngineRun["执行引擎备份"]
EngineRun --> Result{"执行成功?"}
Result --> |否| Fail
Result --> |是| Checksum["校验和补算"]
Checksum --> Verify["自动校验"]
Verify --> Upload["上传远程存储"]
Upload --> Retention["应用保留策略"]
Retention --> Notify["发送通知/邮件"]
Notify --> End(["结束"])
Fail --> End
```

**图表来源**
- [core/scheduler.py:258-417](file://core/scheduler.py#L258-L417)

**章节来源**
- [core/scheduler.py:25-140](file://core/scheduler.py#L25-L140)
- [core/scheduler.py:258-417](file://core/scheduler.py#L258-L417)

## 故障排查指南
- 404 任务不存在：
  - 检查 task_id 是否正确
  - 确认任务未被删除
- 400 参数校验失败：
  - db_type 不在支持列表中
  - name 为空
  - biz_system 为空或超过 64 字符
- 500 拉取库列表失败：
  - 原有连接方式失败且 JDBC 兜底也失败
  - 检查数据库连接配置与网络连通性
- 文件任务异步执行：
  - 立即返回 202，需轮询 `/api/tasks/{id}` 获取最新状态
- 调度不生效：
  - 检查 enabled 字段
  - 检查 schedule_type 与 cron_expr/interval_minutes 配置
  - 确认调度器已启动（SCHEDULER_ENABLED=true）

**章节来源**
- [api/tasks.py:111-176](file://api/tasks.py#L111-L176)
- [core/scheduler.py:1070-1147](file://core/scheduler.py#L1070-L1147)

## 结论
本任务管理API提供了完整的备份任务生命周期管理能力，涵盖创建、查询、更新、删除、立即执行、批量导入与模板下载。系统内置了强大的调度与执行框架，支持多种调度模式、并发控制、带宽限速、避峰策略，以及丰富的执行结果回调机制。对于需要暂停/恢复的场景，可通过 `enabled` 字段控制任务是否参与调度。未来如需更细粒度的任务控制（如暂停/恢复/取消），可在现有架构基础上扩展相应端点与状态机。