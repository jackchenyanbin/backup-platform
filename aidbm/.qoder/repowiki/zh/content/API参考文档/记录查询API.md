# 记录查询API

<cite>
**本文引用的文件**   
- [api/records.py](file://api/records.py)
- [core/models.py](file://core/models.py)
- [api/__init__.py](file://api/__init__.py)
- [app.py](file://app.py)
- [templates/records.html](file://templates/records.html)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与定位](#项目结构与定位)
3. [核心组件总览](#核心组件总览)
4. [架构概览](#架构概览)
5. [接口规范与行为说明](#接口规范与行为说明)
6. [详细组件分析](#详细组件分析)
7. [依赖关系分析](#依赖关系分析)
8. [性能与容量特性](#性能与容量特性)
9. [故障排查指南](#故障排查指南)
10. [结论](#结论)

## 引言
本文面向“备份记录查询”相关 API，覆盖以下能力：
- 备份记录的列表查询、详情获取、导出。
- 基于任务、保护策略和关键字的筛选过滤。
- 超长备份与超频备份的质量统计接口。
- 备份质量阈值配置接口。
- 备份文件下载接口的安全约束与限制。
- 当前实现中未提供的能力（如分页、时间范围、状态/类型精确过滤、流式传输、断点续传）也明确说明，并给出扩展建议。

该文档既适合前端集成者快速对接，也适合后端维护者理解数据流向与边界条件。

## 项目结构与定位
记录查询功能由三层组成：
- Web 页面路由：`/records` 返回记录页面模板。
- REST API：以 `/api/records*` 开头的接口，统一受登录态与 CSRF 校验保护。
- 数据访问层：`core.models.list_records` 等函数负责 SQL 拼装、关联任务表、补充展示字段。

```mermaid
graph TB
Browser["浏览器"] --> AppRoute["Flask 页面路由<br/>/records"]
Browser --> ApiBlueprint["Flask API 蓝图<br/>/api/*"]
ApiBlueprint --> RecordsApi["记录 API<br/>api/records.py"]
RecordsApi --> Models["数据访问层<br/>core/models.py"]
Models --> DB["SQLite 数据库"]
RecordsApi --> Storage["本地备份存储<br/>BACKUP_ROOT"]
```

**图表来源**
- [app.py:127-130](file://app.py#L127-L130)
- [api/__init__.py:8-30](file://api/__init__.py#L8-L30)
- [api/records.py:95-129](file://api/records.py#L95-L129)
- [core/models.py:540-570](file://core/models.py#L540-L570)

**章节来源**
- [app.py:127-130](file://app.py#L127-L130)
- [api/__init__.py:8-30](file://api/__init__.py#L8-L30)

## 核心组件总览
| 组件 | 职责 | 关键路径或函数 |
|---|---|---|
| Flask 应用入口 | 注册蓝图、提供页面路由、全局安全响应头 | `app.py:create_app` |
| API 蓝图与安全钩子 | 统一鉴权、CSRF 同源校验、白名单控制 | `api/__init__.py:api_bp` |
| 记录 API | 列表、详情、下载、导出、质量统计、阈值配置 | `api/records.py` |
| 数据模型层 | 备份记录 CRUD、列表查询、业务标签与显示名派生 | `core/models.py` |
| 记录页面模板 | 前端交互、搜索、任务过滤、导出按钮、日志弹窗 | `templates/records.html` |

**章节来源**
- [app.py:49-77](file://app.py#L49-L77)
- [api/__init__.py:8-47](file://api/__init__.py#L8-L47)
- [api/records.py:95-345](file://api/records.py#L95-L345)
- [core/models.py:480-570](file://core/models.py#L480-L570)
- [templates/records.html:1-187](file://templates/records.html#L1-L187)

## 架构概览
记录查询的整体调用链如下：

```mermaid
sequenceDiagram
participant Client as "客户端"
participant Flask as "Flask 应用"
participant Blueprint as "API 蓝图安全钩子"
participant Records as "记录 API"
participant Models as "数据模型层"
participant DB as "数据库"
participant FS as "文件系统"
Client->>Flask : GET /api/records
Flask->>Blueprint : before_request(鉴权/CSRF)
Blueprint-->>Flask : 通过或拒绝
Flask->>Records : list_records()
Records->>Models : list_records(task_id, keyword, policy_id, limit=500)
Models->>DB : SELECT backup_records + LEFT JOIN backup_tasks
DB-->>Models : 记录行集合
Models-->>Records : 带展示字段的记录列表
Records-->>Client : JSON 数组
Client->>Flask : GET /api/records/<id>/download
Flask->>Blueprint : before_request
Blueprint-->>Flask : 通过或拒绝
Flask->>Records : download_record(id)
Records->>FS : safe_download_path(校验路径)
FS-->>Records : 安全路径或 None
Records-->>Client : 附件文件或错误
```

**图表来源**
- [api/__init__.py:14-47](file://api/__init__.py#L14-L47)
- [api/records.py:95-129](file://api/records.py#L95-L129)
- [core/models.py:540-570](file://core/models.py#L540-L570)

## 接口规范与行为说明

### 通用约定
- 所有 `/api/records*` 接口均要求已登录；匿名请求返回未登录错误。
- 写操作会进行 CSRF 同源校验；无 Origin/Referer 且已登录的请求放行。
- 公开白名单仅包含 `/api/meta` 与 `/api/health`，记录查询接口不在白名单内。

**章节来源**
- [api/__init__.py:10-30](file://api/__init__.py#L10-L30)

### 列表查询接口
- **路径与方法**：`GET /api/records`
- **认证要求**：必须登录。
- **查询参数**：
  - `task_id`：整数，按任务过滤。
  - `policy_id`：整数，按保护策略过滤。
  - `keyword`：字符串，模糊匹配任务名、主机、业务系统。
  - `limit`：内部固定为 500，不暴露给前端。
- **返回格式**：JSON 数组，每项包含备份记录字段及派生展示字段，例如：
  - 基础字段：`id`、`task_id`、`db_type`、`backup_type`、`started_at`、`finished_at`、`duration_sec`、`status`、`size_bytes`、`backup_path`、`checksum`、`is_simulated`、`message`。
  - 派生字段：`host_ip`、`biz_label`、`task_name`、`db_type_display`、`backup_type_display`、`size_human`。
- **排序规则**：按记录 ID 降序。
- **分页支持**：当前实现不支持分页参数；`limit` 固定为 500。
- **时间范围过滤**：当前实现不支持开始/结束时间参数。
- **状态与备份类型过滤**：当前实现不支持按 `status` 或 `backup_type` 精确过滤。
- **关键字搜索语义**：匹配任务名、主机、业务系统三者的任一字段。

```mermaid
flowchart TD
Start(["进入 list_records"]) --> ParseParams["解析 task_id / keyword / policy_id"]
ParseParams --> BuildSQL["拼接 WHERE 条件"]
BuildSQL --> QueryDB["执行 LEFT JOIN 查询"]
QueryDB --> Enrich["补充 host_ip / biz_label / task_name / 显示名 / size_human"]
Enrich --> ReturnArray["返回 JSON 数组"]
```

**图表来源**
- [api/records.py:95-104](file://api/records.py#L95-L104)
- [core/models.py:540-570](file://core/models.py#L540-L570)

**章节来源**
- [api/records.py:95-104](file://api/records.py#L95-L104)
- [core/models.py:540-570](file://core/models.py#L540-L570)

### 详情获取接口
- **路径与方法**：`GET /api/records/<record_id>`
- **认证要求**：必须登录。
- **行为**：
  - 不存在时返回 404。
  - 存在时返回单条记录对象，并补充 `size_human`、`db_type_display`、`backup_type_display`。
- **适用场景**：查看某次备份的完整信息、失败原因、文件大小、校验和、备份路径等。

**章节来源**
- [api/records.py:107-116](file://api/records.py#L107-L116)
- [core/models.py:492-493](file://core/models.py#L492-L493)

### 备份文件下载接口
- **路径与方法**：`GET /api/records/<record_id>/download`
- **认证要求**：必须登录。
- **行为**：
  - 记录不存在或无备份路径时返回 404。
  - 使用安全路径校验，仅允许下载 `BACKUP_ROOT` 下的真实文件。
  - 非法路径或文件不存在时返回 400。
  - 合法路径下以附件形式返回文件。
- **重要限制**：
  - 当前实现使用同步下载，不支持 Range 头、分块下载、断点续传。
  - 大文件下载会占用服务器 I/O 与带宽，需结合反向代理与存储后端优化。

```mermaid
flowchart TD
DStart(["进入 download_record"]) --> LoadRecord["加载记录"]
LoadRecord --> HasPath{"有 backup_path ?"}
HasPath --> |否| NotFound["返回 404"]
HasPath --> |是| SafeCheck["safe_download_path 校验"]
SafeCheck --> Valid{"路径合法且文件存在 ?"}
Valid --> |否| BadPath["返回 400"]
Valid --> |是| SendFile["send_file 附件下载"]
SendFile --> DEnd(["完成"])
```

**图表来源**
- [api/records.py:119-129](file://api/records.py#L119-L129)
- [api/__init__.py:33-47](file://api/__init__.py#L33-L47)

**章节来源**
- [api/records.py:119-129](file://api/records.py#L119-L129)
- [api/__init__.py:33-47](file://api/__init__.py#L33-L47)

### 记录导出接口
- **路径与方法**：`GET /api/records/export`
- **查询参数**：
  - `format`：`csv`、`docx`、`pdf`，默认 `csv`。
- **行为**：
  - 最多导出 5000 条记录。
  - 汇总包含记录总数、成功/失败/仿真数量、累计备份体积、导出范围。
  - 返回对应 MIME 类型的附件。
- **字段顺序**：ID、任务ID、业务系统、类型、备份方式、开始时间、完成时间、耗时、状态、大小、路径、校验和、备注。

**章节来源**
- [api/records.py:132-170](file://api/records.py#L132-L170)

### 超长与超频统计接口
- **路径与方法**：`GET /api/records/overrun-stats`
- **用途**：运维运营分析中的“超长备份 + 超频备份”统计。
- **返回结构**：
  - `thresholds`：当前质量阈值配置。
  - `long_running`：超长备份列表，含原因、预期耗时、实际耗时、大小等。
  - `frequency`：超频任务列表，含窗口起止时间、记录 ID 集合。
  - `totals`：总记录数、超长数量、超频任务数量。
- **判定规则**：
  - 固定时长规则：耗时大于等于配置的分钟阈值。
  - 速度规则：实际耗时超过“预期耗时 × (1 + 容忍度)”。
  - 组合规则：满足任一即视为超长。
- **超频判定**：同一任务在指定时间窗口内出现次数达到阈值。

```mermaid
flowchart TD
SStart(["进入 overrun_stats"]) --> LoadThresholds["读取质量阈值"]
LoadThresholds --> LoadRecords["加载最近 5000 条记录"]
LoadRecords --> LongCheck["计算每条记录的预期耗时与是否超长"]
LongCheck --> FreqScan["按任务滑动窗口统计超频"]
FreqScan --> SortLong["超长结果按耗时降序取前 50"]
SortLong --> SortFreq["超频结果按次数降序取前 50"]
SortFreq --> ReturnStats["返回 thresholds / long_running / frequency / totals"]
```

**图表来源**
- [api/records.py:173-300](file://api/records.py#L173-L300)

**章节来源**
- [api/records.py:173-300](file://api/records.py#L173-L300)

### 备份质量阈值配置接口
- **读取配置**：`GET /api/settings/backup-quality-thresholds`
- **保存配置**：`POST /api/settings/backup-quality-thresholds` 或 `PUT /api/settings/backup-quality-thresholds`
- **可配置项**：
  - `long_minutes`：固定超长阈值（分钟）。
  - `expected_speed_gb_per_hour`：预期备份吞吐（GB/h）。
  - `speed_tolerance_pct`：速度容差百分比。
  - `freq_window_minutes`：超频时间窗口（分钟）。
  - `freq_threshold`：窗口内触发次数阈值。
  - `long_rule`：`fixed`、`speed`、`both`。
- **校验规则**：
  - 数值范围限制与类型转换。
  - 未知字段会被忽略，缺失字段回退默认值。
- **返回**：合并后的阈值配置。

**章节来源**
- [api/records.py:27-84](file://api/records.py#L27-L84)
- [api/records.py:306-333](file://api/records.py#L306-L333)

## 详细组件分析

### 列表查询的数据模型
`list_records` 将备份记录与任务表关联，补充业务标签、IP、显示名等字段，便于前端直接渲染。

```mermaid
classDiagram
class BackupRecord {
+int id
+int task_id
+string db_type
+string backup_type
+string started_at
+string finished_at
+float duration_sec
+string status
+int size_bytes
+string backup_path
+string checksum
+bool is_simulated
+string message
}
class BackupTask {
+int id
+string name
+string host
+string biz_system
+int policy_id
}
class RecordListResponse {
+BackupRecord record
+string host_ip
+string biz_label
+string task_name
+string db_type_display
+string backup_type_display
+string size_human
}
BackupRecord --> BackupTask : "LEFT JOIN"
RecordListResponse --> BackupRecord : "包含"
```

**图表来源**
- [core/models.py:480-570](file://core/models.py#L480-L570)

**章节来源**
- [core/models.py:480-570](file://core/models.py#L480-L570)

### 详情页展示增强
详情接口在返回记录后，补充人类可读大小、数据库类型显示名、备份类型显示名，提升前端展示一致性。

**章节来源**
- [api/records.py:107-116](file://api/records.py#L107-L116)
- [core/models.py:512-517](file://core/models.py#L512-L517)

### 下载安全机制
下载接口通过 `safe_download_path` 确保：
- 路径必须是绝对路径。
- 最终 realpath 必须在 `BACKUP_ROOT` 下。
- 目标必须是文件而非目录。
- 文件必须存在。

这防止了路径穿越与任意文件读取风险。

**章节来源**
- [api/__init__.py:33-47](file://api/__init__.py#L33-L47)
- [api/records.py:119-129](file://api/records.py#L119-L129)

### 导出报表逻辑
导出接口构建表头与表格数据，并生成 CSV/Word/PDF 附件。汇总信息包括报告类型、记录总数、各状态计数、累计备份体积、导出范围。

**章节来源**
- [api/records.py:132-170](file://api/records.py#L132-L170)

### 超长与超频算法
- 超长判定：
  - 固定规则：`duration_sec >= long_minutes * 60`。
  - 速度规则：`duration_sec > expected_sec * (1 + tolerance)`。
  - 组合规则：任一命中即超长。
- 超频判定：
  - 按任务分组，按开始时间排序。
  - 滑动窗口扫描，窗口内记录数达到阈值即标记。
  - 每组只保留一次超频结果，避免重复。

**章节来源**
- [api/records.py:173-300](file://api/records.py#L173-L300)

## 依赖关系分析

```mermaid
graph LR
RecordsPy["api/records.py"] --> ModelsPy["core/models.py"]
RecordsPy --> ApiInit["api/__init__.py"]
RecordsPy --> DbModule["core.db"]
RecordsPy --> ReportsModule["core.reports"]
AppPy["app.py"] --> ApiBlueprint["api/__init__.py"]
Templates["templates/records.html"] --> RecordsPy
```

**图表来源**
- [api/records.py:1-10](file://api/records.py#L1-L10)
- [api/__init__.py:50-53](file://api/__init__.py#L50-L53)
- [app.py:77-77](file://app.py#L77-L77)

**章节来源**
- [api/records.py:1-10](file://api/records.py#L1-L10)
- [api/__init__.py:50-53](file://api/__init__.py#L50-L53)
- [app.py:77-77](file://app.py#L77-L77)

## 性能与容量特性
- 列表查询默认限制 500 条，避免一次性返回过多数据。
- 导出与统计接口默认限制 5000 条，用于报表与运营分析。
- 列表查询使用 LEFT JOIN 任务表，并在 Python 层补充展示字段，减少前端二次请求。
- 下载接口为同步下载，不适合超大文件的实时流式传输。
- 超长与超频统计会在内存中对记录进行排序与滑动窗口计算，数据量大时需关注 CPU 与内存占用。

[本节为通用性能讨论，不直接分析具体代码片段]

## 故障排查指南
- 401 未登录：检查会话是否有效，确认 API 蓝图全局鉴权钩子未被绕过。
- 403 CSRF 失败：检查请求头 Origin/Referer 是否与当前 host 一致；本机脚本若无 Origin/Referer 但已登录则放行。
- 404 记录不存在：确认 record_id 正确，或备份尚未落库。
- 400 下载路径非法：确认备份路径位于 `BACKUP_ROOT` 下，且文件存在。
- 导出为空或字段异常：检查记录是否存在、`backup_path` 是否为空、`checksum` 是否为空。
- 超长/超频统计异常：检查质量阈值配置是否正确，时间戳格式是否可解析。

**章节来源**
- [api/__init__.py:14-30](file://api/__init__.py#L14-L30)
- [api/records.py:107-129](file://api/records.py#L107-L129)
- [api/records.py:132-170](file://api/records.py#L132-L170)
- [api/records.py:173-300](file://api/records.py#L173-L300)

## 结论
当前记录查询 API 提供了基础的列表、详情、下载、导出与质量统计能力，并通过安全钩子与路径校验保障基本安全性。对于更复杂的查询需求，当前实现仍有明显缺口：
- 不支持分页参数。
- 不支持时间范围过滤。
- 不支持状态与备份类型精确过滤。
- 不支持流式传输与断点续传。

建议在后续迭代中：
- 在 `list_records` 中增加 `page`、`page_size`、`start_time`、`end_time`、`status`、`backup_type` 等参数。
- 在数据库层增加索引与时间范围查询优化。
- 在下载接口中引入 Range 头处理、分块传输与断点续传。
- 对超大文件导出与统计接口增加异步任务与进度查询。

[本节为总结性内容，不直接分析具体代码片段]