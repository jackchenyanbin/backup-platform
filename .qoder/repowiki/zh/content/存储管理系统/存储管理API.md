# 存储管理API

<cite>
**本文引用的文件**   
- [api/storage.py](file://api/storage.py)
- [auth.py](file://auth.py)
- [core/storage_backends/__init__.py](file://core/storage_backends/__init__.py)
- [core/storage_backends/base.py](file://core/storage_backends/base.py)
- [core/storage_backends/local.py](file://core/storage_backends/local.py)
- [core/storage_backends/minio.py](file://core/storage_backends/minio.py)
- [core/storage_backends/s3.py](file://core/storage_backends/s3.py)
- [core/storage.py](file://core/storage.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构与范围](#项目结构与范围)
3. [认证与授权](#认证与授权)
4. [通用约定](#通用约定)
5. [API 端点总览](#api-端点总览)
6. [详细接口文档](#详细接口文档)
7. [架构与依赖关系](#架构与依赖关系)
8. [错误码与排错指南](#错误码与排错指南)
9. [性能与容量建议](#性能与容量建议)
10. [版本兼容性与迁移指南](#版本兼容性与迁移指南)
11. [结论](#结论)

## 简介
本参考文档面向“存储管理”相关 RESTful API，覆盖存储目标（Storage Target）的增删改查、连接测试、默认目标设置、启用目标列表、统计与用量查询、跨层级复制触发与状态查询，以及复制策略配置。所有接口统一通过共享路由前缀 `/api/storage` 暴露，并基于 Flask 应用注册。

该模块支持三类存储后端：
- 本地文件系统（Tier 3，源端导出）
- MinIO（Tier 2，热数据对象存储）
- S3（Tier 3，冷数据归档存储）

敏感字段（如 `secret_key`）在写入时加密、返回时脱敏；额外选项 `extra_options` 支持字典或 JSON 字符串两种形态。

## 项目结构与范围
- API 层定义位于 `api/storage.py`，负责 HTTP 路由、参数校验、数据库读写、日志记录与响应封装。
- 存储后端抽象与实现位于 `core/storage_backends/`，提供统一的 `StorageBackend` 接口及具体驱动。
- 鉴权装饰器位于 `auth.py`，所有存储 API 均要求登录态。
- 旧版本地存储与保留策略逻辑位于 `core/storage.py`，主要服务于任务执行流程，不直接暴露为 API。

```mermaid
graph TB
Client["客户端"] --> API["Flask API<br/>/api/storage/*"]
API --> DB["数据库<br/>storage_targets / system_config / backup_records"]
API --> BackendFactory["存储后端工厂<br/>get_backend()"]
BackendFactory --> Local["LocalStorageBackend"]
BackendFactory --> MinIO["MinIOStorageBackend"]
BackendFactory --> S3["S3StorageBackend"]
```

**图表来源**
- [api/storage.py:55-391](file://api/storage.py#L55-L391)
- [core/storage_backends/__init__.py:14-52](file://core/storage_backends/__init__.py#L14-L52)
- [core/storage_backends/base.py:14-106](file://core/storage_backends/base.py#L14-L106)

**章节来源**
- [api/storage.py:1-391](file://api/storage.py#L1-L391)
- [core/storage_backends/__init__.py:1-76](file://core/storage_backends/__init__.py#L1-L76)
- [core/storage_backends/base.py:1-144](file://core/storage_backends/base.py#L1-L144)

## 认证与授权
- 所有 `/api/storage/*` 接口均使用 `@login_required` 装饰器保护。
- 未登录访问将返回 HTTP 401，响应体包含错误信息。
- 当前鉴权基于会话（Session），适用于 Web 前端与调用方携带有效会话的请求。

```mermaid
flowchart TD
Start(["请求进入 /api/storage/*"]) --> Check["检查会话是否已登录"]
Check --> |否| Deny["返回 401 未登录"]
Check --> |是| Allow["放行到对应处理器"]
```

**图表来源**
- [auth.py:7-15](file://auth.py#L7-L15)
- [api/storage.py:55-391](file://api/storage.py#L55-L391)

**章节来源**
- [auth.py:1-16](file://auth.py#L1-L16)
- [api/storage.py:55-391](file://api/storage.py#L55-L391)

## 通用约定
- 基础路径：`/api/storage`
- 内容类型：JSON
- 成功响应通常包含 `ok` 字段或业务数据对象。
- 失败响应通常包含 `error` 或 `message` 字段。
- 敏感字段：
  - `secret_key`：写入加密，读取脱敏为 `******`，并提供 `has_secret_key` 或 `secret_key_masked` 辅助字段。
  - `access_key`：部分后端在 `get_info()` 中会进行掩码处理。
- 时间字段：ISO 格式字符串。
- 分页：当前存储 API 未实现分页，返回列表可能较长。

## API 端点总览
| 方法 | URL | 功能 | 权限 |
|---|---|---|---|
| GET | `/api/storage/types` | 获取支持的存储类型与依赖状态 | 已登录 |
| GET | `/api/storage/targets` | 列出所有存储目标 | 已登录 |
| GET | `/api/storage/targets/<id>` | 获取单个存储目标详情 | 已登录 |
| POST | `/api/storage/targets` | 创建存储目标 | 已登录 |
| PUT | `/api/storage/targets/<id>` | 更新存储目标 | 已登录 |
| DELETE | `/api/storage/targets/<id>` | 删除存储目标 | 已登录 |
| POST | `/api/storage/targets/<id>/test` | 测试存储目标连接 | 已登录 |
| POST | `/api/storage/targets/<id>/default` | 将该目标设为同 Tier 默认目标 | 已登录 |
| GET | `/api/storage/targets/enabled` | 获取启用的存储目标列表 | 已登录 |
| GET | `/api/storage/stats` | 获取各 Tier 统计与依赖状态 | 已登录 |
| GET | `/api/storage/usage` | 获取本地存储磁盘用量概览 | 已登录 |
| POST | `/api/storage/replicate/<record_id>` | 手动触发备份记录跨 Tier 复制 | 已登录 |
| GET | `/api/storage/replicate/<record_id>/status` | 查询复制任务状态 | 已登录 |
| GET | `/api/storage/replication-config` | 获取复制策略配置 | 已登录 |
| POST | `/api/storage/replication-config` | 保存复制策略配置 | 已登录 |

## 详细接口文档

### 获取支持的存储类型
- 方法：GET
- URL：`/api/storage/types`
- 说明：返回系统支持的存储类型元信息，以及各后端依赖是否可用。
- 请求参数：无
- 响应字段：
  - `types`：存储类型数组，每项包含 `type`、`name`、`icon`、`tier`、`desc`。
  - `dependencies`：依赖检测对象，键为后端类型，值为布尔值。
- 成功示例：
```json
{
  "types": [
    {"type": "local", "name": "源端本地路径", "icon": "bi-hdd", "tier": 3, "desc": "服务端本地文件系统导出（可离线转移）"},
    {"type": "minio", "name": "MinIO", "icon": "bi-cloud-arrow-up", "tier": 1, "desc": "热数据对象存储（S3 兼容），备份第一落点"},
    {"type": "s3", "name": "S3", "icon": "bi-cloud-check", "tier": 2, "desc": "冷数据归档存储（AWS S3 / 兼容服务）"}
  ],
  "dependencies": {
    "local": true,
    "minio": false,
    "s3": false
  }
}
```
- 失败场景：未登录返回 401。

**章节来源**
- [api/storage.py:55-61](file://api/storage.py#L55-L61)
- [core/storage_backends/__init__.py:27-75](file://core/storage_backends/__init__.py#L27-L75)

### 列出所有存储目标
- 方法：GET
- URL：`/api/storage/targets`
- 说明：返回全部存储目标，敏感字段自动脱敏。
- 请求参数：无
- 响应字段：
  - `targets`：存储目标数组，每项包含 `id`、`name`、`type`、`tier`、`endpoint`、`bucket`、`region`、`prefix`、`enabled`、`is_default`、`remark`、`created_at`、`updated_at`、`last_error`、`last_test_at`、`display_name`、`tier_name`、`extra_options`、`secret_key_masked` 等。
- 成功示例：
```json
{
  "targets": [
    {
      "id": 1,
      "name": "MinIO 热存储",
      "type": "minio",
      "tier": 1,
      "endpoint": "http://minio.example.com",
      "bucket": "backups",
      "region": "",
      "prefix": "hot",
      "enabled": 1,
      "is_default": 1,
      "remark": "热备数据",
      "created_at": "2026-08-01T10:00:00Z",
      "updated_at": "2026-08-01T10:00:00Z",
      "last_error": "",
      "last_test_at": "2026-08-01T10:00:00Z",
      "display_name": "MinIO",
      "tier_name": "L1 MinIO 热数据",
      "extra_options": {},
      "secret_key_masked": "******"
    }
  ]
}
```
- 失败场景：未登录返回 401。

**章节来源**
- [api/storage.py:64-69](file://api/storage.py#L64-L69)
- [api/storage.py:23-37](file://api/storage.py#L23-L37)

### 获取单个存储目标
- 方法：GET
- URL：`/api/storage/targets/<target_id>`
- 路径参数：
  - `target_id`：整数，存储目标 ID。
- 响应字段：同“列出所有存储目标”的单条记录结构。
- 成功示例：
```json
{
  "id": 1,
  "name": "MinIO 热存储",
  "type": "minio",
  "tier": 1,
  "endpoint": "http://minio.example.com",
  "bucket": "backups",
  "region": "",
  "prefix": "hot",
  "enabled": 1,
  "is_default": 1,
  "remark": "热备数据",
  "created_at": "2026-08-01T10:00:00Z",
  "updated_at": "2026-08-01T10:00:00Z",
  "last_error": "",
  "last_test_at": "2026-08-01T10:00:00Z",
  "display_name": "MinIO",
  "tier_name": "L1 MinIO 热数据",
  "extra_options": {},
  "has_secret_key": true,
  "secret_key_masked": "******"
}
```
- 失败示例：
```json
{"error": "存储目标不存在"}
```
- 状态码：
  - 200：成功
  - 404：存储目标不存在
  - 401：未登录

**章节来源**
- [api/storage.py:72-88](file://api/storage.py#L72-L88)

### 创建存储目标
- 方法：POST
- URL：`/api/storage/targets`
- 请求体字段：
  - 必填：`name`、`type`
  - 可选：`tier`、`endpoint`、`access_key`、`secret_key`、`bucket`、`region`、`prefix`、`enabled`、`is_default`、`extra_options`、`remark`
- 行为说明：
  - `type` 必须为受支持类型之一。
  - `tier` 未提供时使用类型元信息中的默认 tier。
  - `secret_key` 会被加密存储。
  - `extra_options` 可为字典或 JSON 字符串。
- 成功响应：
```json
{"id": 1, "ok": true}
```
- 失败示例：
```json
{"error": "缺少必填字段: name"}
```
```json
{"error": "不支持的存储类型: unknown"}
```
- 状态码：
  - 201/200：创建成功（根据实现返回 200）
  - 400：参数缺失或类型不支持
  - 401：未登录

**章节来源**
- [api/storage.py:91-128](file://api/storage.py#L91-L128)
- [core/storage_backends/__init__.py:27-32](file://core/storage_backends/__init__.py#L27-L32)

### 更新存储目标
- 方法：PUT
- URL：`/api/storage/targets/<target_id>`
- 路径参数：`target_id`
- 请求体字段：允许更新的白名单包括 `name`、`type`、`tier`、`endpoint`、`access_key`、`bucket`、`region`、`prefix`、`enabled`、`is_default`、`remark`、`extra_options`；若提供 `secret_key`，则加密更新。
- 成功响应：
```json
{"ok": true}
```
- 失败示例：
```json
{"error": "存储目标不存在"}
```
- 状态码：
  - 200：更新成功
  - 404：存储目标不存在
  - 401：未登录

**章节来源**
- [api/storage.py:131-170](file://api/storage.py#L131-L170)

### 删除存储目标
- 方法：DELETE
- URL：`/api/storage/targets/<target_id>`
- 路径参数：`target_id`
- 成功响应：
```json
{"ok": true}
```
- 失败示例：
```json
{"error": "存储目标不存在"}
```
- 状态码：
  - 200：删除成功
  - 404：存储目标不存在
  - 401：未登录

**章节来源**
- [api/storage.py:173-182](file://api/storage.py#L173-L182)

### 测试存储目标连接
- 方法：POST
- URL：`/api/storage/targets/<target_id>/test`
- 路径参数：`target_id`
- 请求体字段：
  - 可选：`secret_key`，用于临时覆盖数据库中未保存的密钥以完成测试。
- 响应字段：
  - `ok`：是否连接成功
  - `message`：连接结果消息
  - `ms`：耗时毫秒数
- 成功示例：
```json
{"ok": true, "message": "MinIO 连接正常 (bucket=backups, endpoint=minio.example.com)", "ms": 120}
```
- 失败示例：
```json
{"ok": false, "message": "MinIO 连接失败: ..."}
```
- 副作用：
  - 更新 `last_error`、`last_test_at`、`updated_at`。
- 状态码：
  - 200：返回测试结果
  - 404：存储目标不存在
  - 401：未登录

```mermaid
sequenceDiagram
participant Client as "客户端"
participant API as "存储API"
participant DB as "数据库"
participant Backend as "存储后端"
Client->>API : POST /api/storage/targets/{id}/test
API->>DB : 查询存储目标配置
DB-->>API : 返回配置
API->>Backend : test_connection()
Backend-->>API : (ok, message)
API->>DB : 更新 last_error / last_test_at
API-->>Client : {ok, message, ms}
```

**图表来源**
- [api/storage.py:185-211](file://api/storage.py#L185-L211)
- [core/storage_backends/base.py:94-101](file://core/storage_backends/base.py#L94-L101)

**章节来源**
- [api/storage.py:185-211](file://api/storage.py#L185-L211)

### 设置为默认存储目标
- 方法：POST
- URL：`/api/storage/targets/<target_id>/default`
- 路径参数：`target_id`
- 行为说明：
  - 将同一 `tier` 下其他目标的 `is_default` 置为 0，并将当前目标置为 1。
- 成功响应：
```json
{"ok": true}
```
- 失败示例：
```json
{"error": "存储目标不存在"}
```
- 状态码：
  - 200：设置成功
  - 404：存储目标不存在
  - 401：未登录

**章节来源**
- [api/storage.py:214-224](file://api/storage.py#L214-L224)

### 获取启用的存储目标列表
- 方法：GET
- URL：`/api/storage/targets/enabled`
- 查询参数：
  - `tier`：可选整数，按 Tier 过滤。
- 响应字段：
  - `targets`：启用的存储目标数组，结构与“列出所有存储目标”一致。
- 成功示例：
```json
{
  "targets": [
    {
      "id": 1,
      "name": "MinIO 热存储",
      "type": "minio",
      "tier": 1,
      "enabled": 1,
      "is_default": 1,
      "display_name": "MinIO",
      "tier_name": "L1 MinIO 热数据"
    }
  ]
}
```
- 失败场景：未登录返回 401。

**章节来源**
- [api/storage.py:227-236](file://api/storage.py#L227-L236)
- [api/storage.py:40-50](file://api/storage.py#L40-L50)

### 获取存储统计
- 方法：GET
- URL：`/api/storage/stats`
- 响应字段：
  - `tiers`：每个 Tier 的统计对象，包含 `name`、`total`、`enabled`、`has_error`。
  - `dependencies`：后端依赖状态。
  - `all_tiers_configured`：是否三个 Tier 均已配置启用。
- 成功示例：
```json
{
  "tiers": {
    "tier_1": {"name": "L1 MinIO 热数据", "total": 1, "enabled": 1, "has_error": 0},
    "tier_2": {"name": "L2 S3 冷数据", "total": 1, "enabled": 1, "has_error": 0},
    "tier_3": {"name": "L3 源端导出", "total": 1, "enabled": 1, "has_error": 0}
  },
  "dependencies": {"local": true, "minio": false, "s3": false},
  "all_tiers_configured": true
}
```
- 失败场景：未登录返回 401。

**章节来源**
- [api/storage.py:239-268](file://api/storage.py#L239-L268)
- [core/storage_backends/__init__.py:20-32](file://core/storage_backends/__init__.py#L20-L32)

### 获取本地存储用量
- 方法：GET
- URL：`/api/storage/usage`
- 说明：查询启用的本地存储目标对应的磁盘用量；若无启用本地目标，则回退到默认路径。
- 响应字段：
  - `path`：本地路径
  - `total_bytes`：总字节数
  - `used_bytes`：已用字节数
  - `free_bytes`：剩余字节数
  - `used_percent`：已用百分比
- 成功示例：
```json
{
  "path": "/data/backups",
  "total_bytes": 1000000000000,
  "used_bytes": 200000000000,
  "free_bytes": 800000000000,
  "used_percent": 20.0
}
```
- 失败示例：
```json
{"error": "PermissionError or path not found"}
```
- 状态码：
  - 200：成功
  - 400：路径或权限异常
  - 401：未登录

**章节来源**
- [api/storage.py:271-291](file://api/storage.py#L271-L291)

### 手动触发备份记录复制
- 方法：POST
- URL：`/api/storage/replicate/<record_id>`
- 路径参数：`record_id`
- 行为说明：
  - 校验备份记录是否存在且包含有效备份路径与任务 ID。
  - 调用分层复制逻辑，将备份文件复制到配置的 Tier 目标。
- 成功响应：
```json
{"ok": true, "result": {...}}
```
- 失败示例：
```json
{"error": "备份记录不存在"}
```
```json
{"error": "该记录无有效备份文件或任务信息"}
```
```json
{"error": "关联任务不存在"}
```
- 状态码：
  - 200：触发成功
  - 400：记录无效
  - 404：记录或任务不存在
  - 500：复制过程异常
  - 401：未登录

**章节来源**
- [api/storage.py:294-316](file://api/storage.py#L294-L316)

### 查询复制状态
- 方法：GET
- URL：`/api/storage/replicate/<record_id>/status`
- 路径参数：`record_id`
- 响应字段：由复制状态查询逻辑返回，可能包含 `error` 字段表示未找到或异常。
- 成功示例：
```json
{"status": "completed", "details": "..."}
```
- 失败示例：
```json
{"error": "复制状态不存在"}
```
- 状态码：
  - 200：成功
  - 404：状态不存在或异常
  - 401：未登录

**章节来源**
- [api/storage.py:319-326](file://api/storage.py#L319-L326)

### 获取复制策略配置
- 方法：GET
- URL：`/api/storage/replication-config`
- 响应字段：复制策略对象，包含以下键：
  - `push_l1_minio`
  - `push_l2_s3`
  - `push_l3_local`
  - `timing`
  - `max_retries`
  - `retry_interval`
- 成功示例：
```json
{
  "push_l1_minio": 1,
  "push_l2_s3": 1,
  "push_l3_local": 1,
  "timing": "immediate",
  "max_retries": 3,
  "retry_interval": 30
}
```
- 失败场景：未登录返回 401。

**章节来源**
- [api/storage.py:331-365](file://api/storage.py#L331-L365)

### 保存复制策略配置
- 方法：POST
- URL：`/api/storage/replication-config`
- 请求体字段：仅允许白名单字段：
  - `push_l1_minio`
  - `push_l2_s3`
  - `push_l3_local`
  - `timing`
  - `max_retries`
  - `retry_interval`
- 行为说明：
  - 合并现有配置，缺失字段使用默认值。
  - `timing` 仅允许 `immediate`、`delay_5min`、`delay_30min`、`delay_1hour`、`manual`，非法值将被重置为默认。
- 成功响应：
```json
{"ok": true, "config": {...}}
```
- 失败场景：未登录返回 401。

**章节来源**
- [api/storage.py:368-391](file://api/storage.py#L368-L391)

## 架构与依赖关系

### 存储后端类图
```mermaid
classDiagram
class StorageBackend {
+display_name
+tier
+__init__(config, logger)
+save_file(file_path, object_key, dedup, chunked) bool
+get_file(object_key, dest_path) bytes|bool|None
+delete_file(object_key) bool
+test_connection() tuple
+file_exists(object_key) bool
+build_object_key(db_type, task_id, task_name, timestamp, filename) string
+get_info() dict
}
class LocalStorageBackend {
+save_file(...)
+get_file(...)
+delete_file(...)
+test_connection()
+file_exists(...)
+get_used_space() int
}
class MinIOStorageBackend {
+save_file(...)
+get_file(...)
+delete_file(...)
+test_connection()
+file_exists(...)
+list_objects(prefix_filter) list
+get_bucket_usage() dict
}
class S3StorageBackend {
+save_file(...)
+get_file(...)
+delete_file(...)
+test_connection()
+file_exists(...)
}
StorageBackend <|-- LocalStorageBackend
StorageBackend <|-- MinIOStorageBackend
StorageBackend <|-- S3StorageBackend
```

**图表来源**
- [core/storage_backends/base.py:14-144](file://core/storage_backends/base.py#L14-L144)
- [core/storage_backends/local.py:17-128](file://core/storage_backends/local.py#L17-L128)
- [core/storage_backends/minio.py:33-236](file://core/storage_backends/minio.py#L33-L236)
- [core/storage_backends/s3.py:17-169](file://core/storage_backends/s3.py#L17-L169)

### 存储类型与 Tier 映射
- `local`：Tier 3，源端本地导出。
- `minio`：Tier 1，热数据对象存储。
- `s3`：Tier 2，冷数据归档存储。

注意：代码中 `TYPE_META` 与 `TIER_NAMES` 的映射体现不同语义层级，实际使用时应以 API 返回的 `tier` 和 `tier_name` 为准。

**章节来源**
- [core/storage_backends/__init__.py:20-32](file://core/storage_backends/__init__.py#L20-L32)

## 错误码与排错指南

### 常见状态码
- 200：请求成功
- 400：请求参数错误或业务校验失败
- 401：未登录
- 404：资源不存在
- 500：服务器内部错误

### 典型错误与排查
- “未登录”：
  - 现象：所有 `/api/storage/*` 返回 401。
  - 排查：确认会话已建立，前端是否正确携带 Cookie 或 Session。
- “存储目标不存在”：
  - 现象：GET/PUT/DELETE/TEST/DEFAULT 返回 404。
  - 排查：确认 `target_id` 正确，目标未被删除。
- “缺少必填字段”：
  - 现象：创建目标时报错。
  - 排查：确保 `name`、`type` 存在。
- “不支持的存储类型”：
  - 现象：创建目标时报错。
  - 排查：使用 `/api/storage/types` 返回的合法类型。
- “MinIO/S3 连接失败”：
  - 现象：连接测试返回 `ok=false`。
  - 排查：检查 endpoint、bucket、access_key、secret_key、region、协议与安全设置。
- “本地存储无写入权限”：
  - 现象：连接测试或用量查询报错。
  - 排查：检查操作系统权限与路径有效性。

**章节来源**
- [api/storage.py:72-88](file://api/storage.py#L72-L88)
- [api/storage.py:91-128](file://api/storage.py#L91-L128)
- [api/storage.py:185-211](file://api/storage.py#L185-L211)
- [core/storage_backends/local.py:104-113](file://core/storage_backends/local.py#L104-L113)
- [core/storage_backends/minio.py:161-179](file://core/storage_backends/minio.py#L161-L179)
- [core/storage_backends/s3.py:143-159](file://core/storage_backends/s3.py#L143-L159)

## 性能与容量建议
- 大文件上传：
  - MinIO/S3 后端支持分块上传，可通过 `chunked` 参数优化吞吐。
  - 本地后端顺序写入避免一次性加载大文件到内存。
- 去重：
  - 后端在 `save_file` 中支持对象级去重，命中已存在 checksum 的对象时跳过写入并记录节省量。
- 依赖安装：
  - MinIO/S3 需要安装 `minio` SDK，否则依赖检测返回不可用。
- 本地磁盘监控：
  - 使用 `/api/storage/usage` 监控本地存储占用，结合告警机制防止磁盘写满。

**章节来源**
- [core/storage_backends/base.py:50-74](file://core/storage_backends/base.py#L50-L74)
- [core/storage_backends/local.py:37-73](file://core/storage_backends/local.py#L37-L73)
- [core/storage_backends/minio.py:86-124](file://core/storage_backends/minio.py#L86-L124)
- [core/storage_backends/s3.py:67-106](file://core/storage_backends/s3.py#L67-L106)
- [core/storage_backends/__init__.py:62-75](file://core/storage_backends/__init__.py#L62-L75)

## 版本兼容性与迁移指南

### API 兼容性
- 当前存储 API 未显式声明版本号，URL 中不包含版本段。
- 新增字段采用向后兼容方式：
  - 读取接口返回更多展示字段（如 `display_name`、`tier_name`）。
  - 配置接口对未知字段忽略，对缺失字段使用默认值。

### 数据模型变更
- `storage_targets` 表字段：
  - 新增/使用：`extra_options`、`last_error`、`last_test_at`、`is_default`、`tier`、`prefix`、`region`、`remark`。
- `system_config` 表：
  - 新增键 `replication_strategy`，用于存储复制策略配置。

### 迁移建议
- 从旧版本地存储迁移：
  - 旧版 `core/storage.py` 主要用于任务执行时的本地落盘与保留策略清理，不直接暴露 API。
  - 新存储 API 通过 `storage_targets` 表统一管理多后端目标，建议在迁移时将旧本地路径配置转换为 `type=local` 的目标。
- 依赖升级：
  - 如需使用 MinIO/S3，请安装 `minio` SDK。
- 配置迁移：
  - 复制策略配置通过 `/api/storage/replication-config` 管理，建议逐步将硬编码策略迁移至该配置项。

**章节来源**
- [api/storage.py:239-268](file://api/storage.py#L239-L268)
- [api/storage.py:331-391](file://api/storage.py#L331-L391)
- [core/storage.py:1-98](file://core/storage.py#L1-L98)

## 结论
存储管理 API 提供了完整的存储目标生命周期管理能力，涵盖类型查询、目标 CRUD、连接测试、默认目标设置、启用目标筛选、统计与用量查询、跨 Tier 复制触发与状态查询，以及复制策略配置。所有接口均要求登录态，敏感信息加密存储与脱敏返回，并通过统一的后端抽象支持本地、MinIO 与 S3 多种存储类型。建议在生产环境中结合依赖安装、权限控制与容量监控，确保存储链路稳定可靠。