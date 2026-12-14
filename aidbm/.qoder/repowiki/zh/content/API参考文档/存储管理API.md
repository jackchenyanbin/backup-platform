# 存储管理API

<cite>
**本文引用的文件**   
- [api/storage.py](file://api/storage.py)
- [core/storage.py](file://core/storage.py)
- [core/storage_backends/__init__.py](file://core/storage_backends/__init__.py)
- [core/storage_backends/base.py](file://core/storage_backends/base.py)
- [core/storage_backends/local.py](file://core/storage_backends/local.py)
- [core/storage_backends/minio.py](file://core/storage_backends/minio.py)
- [core/storage_backends/s3.py](file://core/storage_backends/s3.py)
- [core/scheduler.py](file://core/scheduler.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构与职责边界](#项目结构与职责边界)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细接口参考](#详细接口参考)
6. [依赖与扩展点分析](#依赖与扩展点分析)
7. [性能与容量特性](#性能与容量特性)
8. [故障排查与告警建议](#故障排查与告警建议)
9. [结论](#结论)

## 简介
本参考文档面向“存储管理API”，覆盖以下能力：
- 存储目标的生命周期管理：创建、查询、更新、删除。
- 连接测试与健康检查：验证本地、MinIO、S3 等后端连通性，并记录错误与时间戳。
- 存储类型与依赖探测：返回支持的存储类型、显示名称、层级以及可选依赖是否安装。
- 使用率与容量统计：本地磁盘用量概览；对象存储用量统计（按对象累加）。
- 三级复制策略：配置 L1/L2/L3 复制开关、触发时机、重试次数与间隔。
- 生命周期与清理：保留份数/天数策略、备份文件清理。
- 健康检查与监控：存储层依赖检测、错误计数、默认目标状态。
- 数据迁移与任务集成：备份成功后自动触发三级复制，支持手动触发与状态查询。

该API基于Flask路由注册，统一通过共享蓝图暴露；敏感字段在入库时加密、在响应中脱敏。

## 项目结构与职责边界
- API层：`api/storage.py` 提供HTTP端点，负责参数校验、数据库读写、日志记录、调用存储后端工厂。
- 存储抽象层：`core/storage_backends/base.py` 定义统一接口；`local.py`、`minio.py`、`s3.py` 分别实现本地、热数据、冷数据后端。
- 后端注册表：`core/storage_backends/__init__.py` 提供类型到实现的映射、依赖检测、元信息。
- 旧版存储管理器：`core/storage.py` 提供本地目录、SFTP上传、保留策略清理等能力，主要被调度器在备份流程中使用。
- 调度集成：`core/scheduler.py` 在备份成功后触发三级复制，并注册RT健康/清理等周期任务。

```mermaid
graph TB
Client["客户端"] --> API["Flask API<br/>/api/storage/*"]
API --> Registry["存储后端注册表<br/>get_backend / list_supported_types"]
API --> DB["数据库<br/>storage_targets / system_config"]
API --> BackendLocal["LocalStorageBackend"]
API --> BackendMinIO["MinIOStorageBackend"]
API --> BackendS3["S3StorageBackend"]
Scheduler["调度器"] --> TierReplication["三级复制入口"]
TierReplication --> BackendMinIO
TierReplication --> BackendS3
```

**图表来源**
- [api/storage.py:55-390](file://api/storage.py#L55-L390)
- [core/storage_backends/__init__.py:14-75](file://core/storage_backends/__init__.py#L14-L75)
- [core/storage_backends/base.py:14-144](file://core/storage_backends/base.py#L14-L144)
- [core/storage_backends/local.py:17-128](file://core/storage_backends/local.py#L17-L128)
- [core/storage_backends/minio.py:33-236](file://core/storage_backends/minio.py#L33-L236)
- [core/storage_backends/s3.py:17-169](file://core/storage_backends/s3.py#L17-L169)
- [core/scheduler.py:379-386](file://core/scheduler.py#L379-L386)

**章节来源**
- [api/storage.py:1-390](file://api/storage.py#L1-L390)
- [core/storage_backends/__init__.py:1-76](file://core/storage_backends/__init__.py#L1-L76)
- [core/storage_backends/base.py:1-144](file://core/storage_backends/base.py#L1-L144)
- [core/storage_backends/local.py:1-128](file://core/storage_backends/local.py#L1-L128)
- [core/storage_backends/minio.py:1-236](file://core/storage_backends/minio.py#L1-L236)
- [core/storage_backends/s3.py:1-169](file://core/storage_backends/s3.py#L1-L169)
- [core/storage.py:1-98](file://core/storage.py#L1-L98)
- [core/scheduler.py:379-386](file://core/scheduler.py#L379-L386)

## 核心组件
- 存储后端抽象基类：定义保存、读取、删除、连接测试、存在性检查、对象键构造、去重前置等统一方法。
- 本地存储后端：Tier 1，直接落盘，支持原子写入与分块顺序写。
- MinIO 热存储后端：Tier 2，S3兼容对象存储，支持分块上传、列举对象、用量统计。
- S3 冷存储后端：Tier 3，归档场景，支持存储类标记与更大分块大小。
- 注册表与工厂：根据类型返回对应后端实例，并提供依赖检测与类型元信息。
- 存储管理API：CRUD、连接测试、默认目标设置、启用列表、统计、使用率、复制策略、手动复制与状态查询。
- 旧版存储管理器：本地目录、SFTP上传、保留策略清理，供调度器在备份流程中调用。

**章节来源**
- [core/storage_backends/base.py:14-144](file://core/storage_backends/base.py#L14-L144)
- [core/storage_backends/local.py:17-128](file://core/storage_backends/local.py#L17-L128)
- [core/storage_backends/minio.py:33-236](file://core/storage_backends/minio.py#L33-L236)
- [core/storage_backends/s3.py:17-169](file://core/storage_backends/s3.py#L17-L169)
- [core/storage_backends/__init__.py:14-75](file://core/storage_backends/__init__.py#L14-L75)
- [api/storage.py:55-390](file://api/storage.py#L55-L390)
- [core/storage.py:16-98](file://core/storage.py#L16-L98)

## 架构总览
存储管理API采用“控制器 + 工厂 + 多后端”的架构：
- API层仅关注请求处理、权限校验、数据库操作与日志记录。
- 具体存储逻辑下沉到各后端实现，便于扩展新后端。
- 调度器在备份成功后异步触发三级复制，将数据推送到不同层级。

```mermaid
sequenceDiagram
participant C as "客户端"
participant A as "存储API"
participant R as "注册表"
participant B as "存储后端"
participant D as "数据库"
C->>A : POST /api/storage/targets
A->>D : INSERT storage_targets
A-->>C : {id, ok}
C->>A : POST /api/storage/targets/{id}/test
A->>R : get_backend(type, config)
R-->>A : 后端实例
A->>B : test_connection()
B-->>A : (ok, message)
A->>D : UPDATE last_error, last_test_at
A-->>C : {ok, message, ms}
```

**图表来源**
- [api/storage.py:91-128](file://api/storage.py#L91-L128)
- [api/storage.py:185-211](file://api/storage.py#L185-L211)
- [core/storage_backends/__init__.py:35-52](file://core/storage_backends/__init__.py#L35-L52)
- [core/storage_backends/base.py:94-101](file://core/storage_backends/base.py#L94-L101)

## 详细接口参考

### 存储类型与依赖
- GET `/api/storage/types`
  - 功能：返回支持的存储类型及其元信息，以及依赖是否已安装。
  - 返回：types数组（type、name、icon、tier、desc），dependencies字典（local/minio/s3可用性）。
  - 说明：用于前端渲染下拉选项与依赖提示。

**章节来源**
- [api/storage.py:55-61](file://api/storage.py#L55-L61)
- [core/storage_backends/__init__.py:27-32](file://core/storage_backends/__init__.py#L27-L32)
- [core/storage_backends/__init__.py:62-75](file://core/storage_backends/__init__.py#L62-L75)

### 存储目标管理（CRUD）
- GET `/api/storage/targets`
  - 功能：列出所有存储目标，包含脱敏后的敏感字段与显示名、层级名。
- GET `/api/storage/targets/{id}`
  - 功能：获取单个存储目标详情，包含是否存在密钥标志与脱敏字段。
- POST `/api/storage/targets`
  - 功能：创建存储目标。必填字段：name、type。可选：tier、endpoint、access_key、secret_key、bucket、region、prefix、enabled、is_default、extra_options、remark。
  - 行为：secret_key入库前加密；extra_options为dict时序列化为JSON；未指定tier时使用类型默认tier。
- PUT `/api/storage/targets/{id}`
  - 功能：更新存储目标。允许字段白名单：name、type、tier、endpoint、access_key、bucket、region、prefix、enabled、is_default、remark；secret_key与extra_options可单独更新。
- DELETE `/api/storage/targets/{id}`
  - 功能：删除存储目标。

**章节来源**
- [api/storage.py:64-88](file://api/storage.py#L64-L88)
- [api/storage.py:91-128](file://api/storage.py#L91-L128)
- [api/storage.py:131-170](file://api/storage.py#L131-L170)
- [api/storage.py:173-182](file://api/storage.py#L173-L182)

### 连接测试与健康检查
- POST `/api/storage/targets/{id}/test`
  - 功能：测试存储目标连接。支持临时传入secret_key覆盖库中缺失值。
  - 行为：调用后端test_connection()，记录last_error与last_test_at，返回耗时毫秒数。
- GET `/api/storage/targets/enabled`
  - 功能：查询启用的存储目标，可按tier过滤。
- GET `/api/storage/stats`
  - 功能：按层级统计总数、启用数、有错误数，并汇总依赖状态与是否全部层级已配置。

```mermaid
flowchart TD
Start(["开始"]) --> ReadCfg["读取存储目标配置"]
ReadCfg --> HasSecret{"请求体含secret_key且库中无密钥?"}
HasSecret --> |是| Override["用请求体secret_key覆盖"]
HasSecret --> |否| UseDB["使用库中密钥"]
Override --> GetBackend["get_backend(type, config)"]
UseDB --> GetBackend
GetBackend --> TestConn["backend.test_connection()"]
TestConn --> UpdateDB["更新last_error/last_test_at"]
UpdateDB --> Return["返回{ok,message,ms}"]
```

**图表来源**
- [api/storage.py:185-211](file://api/storage.py#L185-L211)
- [core/storage_backends/base.py:94-101](file://core/storage_backends/base.py#L94-L101)

**章节来源**
- [api/storage.py:185-211](file://api/storage.py#L185-L211)
- [api/storage.py:227-236](file://api/storage.py#L227-L236)
- [api/storage.py:239-268](file://api/storage.py#L239-L268)

### 默认目标设置
- POST `/api/storage/targets/{id}/default`
  - 功能：将某存储目标设为其所在tier的默认目标。同一tier内其他目标的is_default置0。

**章节来源**
- [api/storage.py:214-224](file://api/storage.py#L214-L224)

### 存储容量与使用率
- GET `/api/storage/usage`
  - 功能：返回本地存储（L1）所在磁盘的总量、已用、剩余与百分比。
  - 行为：查找enabled=1且type=local的目标，取endpoint作为路径；若不存在则回退至默认路径。
- 对象存储用量统计（MinIO/S3）
  - 后端提供get_bucket_usage()，返回used_bytes、object_count等；total/free/percent需外部配置或估算。

**章节来源**
- [api/storage.py:271-291](file://api/storage.py#L271-L291)
- [core/storage_backends/minio.py:209-236](file://core/storage_backends/minio.py#L209-L236)
- [core/storage_backends/s3.py:143-169](file://core/storage_backends/s3.py#L143-L169)

### 三级复制策略与手动复制
- GET `/api/storage/replication-config`
  - 功能：获取当前复制策略配置。
- POST `/api/storage/replication-config`
  - 功能：保存复制策略配置。支持字段：push_l1_minio、push_l2_s3、push_l3_local、timing、max_retries、retry_interval。
  - 校验：timing取值限定为immediate/delay_5min/delay_30min/delay_1hour/manual。
- POST `/api/storage/replicate/{record_id}`
  - 功能：手动触发对某备份记录的三级复制。
  - 行为：校验记录存在且有backup_path与task_id，调用tier_replication.replicate_to_tiers。
- GET `/api/storage/replicate/{record_id}/status`
  - 功能：查询复制任务状态。

```mermaid
sequenceDiagram
participant C as "客户端"
participant A as "存储API"
participant T as "tier_replication"
participant M as "MinIO后端"
participant S as "S3后端"
C->>A : POST /api/storage/replicate/{record_id}
A->>T : replicate_to_tiers(path, task, record_id)
T->>M : save_file(...)
T->>S : save_file(...)
T-->>A : result
A-->>C : {ok, result}
```

**图表来源**
- [api/storage.py:294-316](file://api/storage.py#L294-L316)
- [core/scheduler.py:379-386](file://core/scheduler.py#L379-L386)

**章节来源**
- [api/storage.py:329-390](file://api/storage.py#L329-L390)
- [api/storage.py:294-326](file://api/storage.py#L294-L326)
- [core/scheduler.py:379-386](file://core/scheduler.py#L379-L386)

### 生命周期管理与清理
- 保留策略清理
  - 功能：按“保留份数”和“保留天数”两者更严格者执行清理。
  - 行为：列出本地备份文件，按修改时间排序，计算过期集合后逐个删除。
- 调度器集成
  - 备份成功后调用StorageManager.upload_to_remote与apply_retention，确保远程传输与本地清理。

```mermaid
flowchart TD
Entry(["应用保留策略"]) --> ListFiles["列出本地备份文件(按mtime倒序)"]
ListFiles --> CountCheck{"是否设置保留份数?"}
CountCheck --> |是| TrimByCount["删除超出份数的旧文件"]
CountCheck --> |否| DayCheck{"是否设置保留天数?"}
TrimByCount --> DayCheck
DayCheck --> |是| TrimByDays["删除早于截止时间的文件"]
DayCheck --> |否| End(["结束"])
TrimByDays --> Delete["逐个删除并记录日志"]
Delete --> End
```

**图表来源**
- [core/storage.py:77-98](file://core/storage.py#L77-L98)
- [core/scheduler.py:371-377](file://core/scheduler.py#L371-L377)

**章节来源**
- [core/storage.py:77-98](file://core/storage.py#L77-L98)
- [core/scheduler.py:371-377](file://core/scheduler.py#L371-L377)

## 依赖与扩展点分析

### 存储后端类关系
```mermaid
classDiagram
class StorageBackend {
+display_name
+tier
+__init__(config, logger)
+save_file(file_path, object_key, dedup, chunked) bool
+get_file(object_key, dest_path) bytes|bool
+delete_file(object_key) bool
+test_connection() tuple
+file_exists(object_key) bool
+build_object_key(db_type, task_id, task_name, timestamp, filename) string
+get_info() dict
#_dedup_prepare(file_path) bool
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

### 类型注册与工厂
- BACKEND_REGISTRY：类型到类的映射。
- get_backend：根据类型创建后端实例。
- list_supported_types：返回类型元信息。
- check_dependencies：检测minio SDK是否安装。

**章节来源**
- [core/storage_backends/__init__.py:14-75](file://core/storage_backends/__init__.py#L14-L75)

### 对象级去重机制
- 去重前置：计算文件SHA256，查找已有备份集，命中则累加节省字节并跳过写入。
- 适用：所有后端save_file在dedup=True时均会先执行去重前置。

**章节来源**
- [core/storage_backends/base.py:50-74](file://core/storage_backends/base.py#L50-L74)
- [core/storage_backends/local.py:37-41](file://core/storage_backends/local.py#L37-L41)
- [core/storage_backends/minio.py:86-90](file://core/storage_backends/minio.py#L86-L90)
- [core/storage_backends/s3.py:67-71](file://core/storage_backends/s3.py#L67-L71)

## 性能与容量特性
- 本地存储
  - 原子写入：先写临时文件再rename，避免部分写入。
  - 分块顺序写：大文件按固定块大小顺序写入，降低内存占用。
  - 空间统计：遍历目录累加文件大小。
- MinIO热存储
  - 分块上传：默认16MB，chunked=True时提升到32MB。
  - 列举对象与用量统计：遍历对象累加size，free/percent需外部配置。
- S3冷存储
  - 分块上传：默认32MB，chunked=True时提升到64MB。
  - 存储类标记：metadata中标注storage-tier与storage-class。
- 调度器流量控制
  - 备份成功后进行带宽节流与避峰传输，随后执行远程上传与保留策略清理。

**章节来源**
- [core/storage_backends/local.py:37-73](file://core/storage_backends/local.py#L37-L73)
- [core/storage_backends/local.py:118-128](file://core/storage_backends/local.py#L118-L128)
- [core/storage_backends/minio.py:86-124](file://core/storage_backends/minio.py#L86-L124)
- [core/storage_backends/minio.py:209-236](file://core/storage_backends/minio.py#L209-L236)
- [core/storage_backends/s3.py:67-106](file://core/storage_backends/s3.py#L67-L106)
- [core/scheduler.py:371-377](file://core/scheduler.py#L371-L377)

## 故障排查与告警建议
- 连接测试失败
  - 现象：test_connection返回False与错误消息；last_error被更新。
  - 排查：检查endpoint、access_key/secret_key、bucket、region、协议与安全设置；确认minio SDK已安装。
- 依赖未安装
  - 现象：check_dependencies返回minio/s3为False。
  - 处理：安装minio SDK以启用MinIO与S3后端。
- 本地存储不可写
  - 现象：test_connection返回无写入权限。
  - 处理：检查目录权限与路径有效性。
- 对象存储用量未知
  - 现象：get_bucket_usage返回total/free/percent为0。
  - 处理：从外部配置获取配额或使用第三方指标系统估算。
- 复制策略异常
  - 现象：replicate_async启动失败不影响备份结果。
  - 处理：检查复制策略配置、后端可用性与网络连通性。

**章节来源**
- [api/storage.py:185-211](file://api/storage.py#L185-L211)
- [core/storage_backends/__init__.py:62-75](file://core/storage_backends/__init__.py#L62-L75)
- [core/storage_backends/local.py:104-113](file://core/storage_backends/local.py#L104-L113)
- [core/storage_backends/minio.py:161-179](file://core/storage_backends/minio.py#L161-L179)
- [core/storage_backends/s3.py:143-159](file://core/storage_backends/s3.py#L143-L159)
- [core/scheduler.py:381-386](file://core/scheduler.py#L381-L386)

## 结论
存储管理API提供了完整的存储目标管理能力，涵盖本地、MinIO与S3三类后端，并通过统一的抽象接口与工厂模式实现可扩展的后端接入。API不仅支持基础的CRUD与连接测试，还提供使用率统计、复制策略配置、生命周期清理与调度集成。对于生产环境，建议：
- 完善MinIO/S3依赖安装与网络连通性。
- 合理配置复制策略与重试参数。
- 结合外部监控系统采集对象存储用量与延迟指标。
- 定期执行连接测试与错误巡检，及时恢复异常存储目标。