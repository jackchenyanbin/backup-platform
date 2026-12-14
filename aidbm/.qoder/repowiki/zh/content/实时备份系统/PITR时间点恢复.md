# PITR时间点恢复

<cite>
**本文引用的文件**   
- [README.md](file://README.md)
- [journal.py（core/rt_backup）](file://core/rt_backup/journal.py)
- [types.py（core/rt_backup）](file://core/rt_backup/types.py)
- [journal.py（core/rt）](file://core/rt/journal.py)
- [scheduler.py](file://core/scheduler.py)
- [restore.py（api）](file://api/restore.py)
- [base.py（core/engines）](file://core/engines/base.py)
- [test_rt_t02_t05.py](file://tests/test_rt_t02_t05.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与定位](#项目结构与定位)
3. [核心概念与数据模型](#核心概念与数据模型)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与并发控制](#性能与并发控制)
8. [错误处理与一致性校验](#错误处理与一致性校验)
9. [监控告警与SLA指标](#监控告警与sla指标)
10. [恢复命令与操作流程](#恢复命令与操作流程)
11. [故障排查指南](#故障排查指南)
12. [结论](#结论)

## 引言
本技术文档聚焦于平台中的PITR（Point-in-Time Recovery，时间点恢复）能力。系统通过“全量备份 + 增量日志”的组合策略，结合实时变更捕获（CDC）与恢复点日志（Recovery Journal），实现基于时间点的精确恢复。文档从体系结构、数据模型、恢复流程、性能优化、并发控制、回滚机制、监控告警、RPO/RTO指标与SLA保障等维度展开说明，帮助运维与研发人员理解并正确使用该能力。

## 项目结构与定位
PITR相关能力主要分布在以下模块：
- `core/rt_backup/`：实时备份、恢复点日志、类型定义、仓库与Supervisor等。
- `core/rt/`：面向T01验收的简化Journal适配层。
- `core/cdc/`：数据库变更日志解析（MySQL binlog、PostgreSQL WAL、Oracle LogMiner、达梦LogMinr）。
- `core/scheduler.py`：调度器中负责RT日志清理与看门狗对账。
- `api/restore.py`：通用数据恢复API入口。
- `core/engines/base.py`：引擎结果对象中包含CDC位点字段，用于PITR。
- `tests/test_rt_t02_t05.py`：覆盖T02~T05准CDP与PITR恢复测试用例。

```mermaid
graph TB
A["实时管控<br/>core/rt_backup"] --> B["恢复点日志<br/>RecoveryJournal"]
A --> C["CDC日志解析<br/>core/cdc"]
D["调度器<br/>core/scheduler.py"] --> E["日志清理<br/>prune RT 日志"]
F["恢复API<br/>api/restore.py"] --> G["引擎恢复<br/>BackupEngine.restore"]
H["类型定义<br/>core/rt_backup/types.py"] --> B
I["引擎结果<br/>core/engines/base.py"] --> J["CDC位点<br/>binlog/wal_lsn"]
```

**图示来源** 
- [journal.py（core/rt_backup）:48-181](file://core/rt_backup/journal.py#L48-L181)
- [types.py（core/rt_backup）:128-406](file://core/rt_backup/types.py#L128-L406)
- [scheduler.py:986-1012](file://core/scheduler.py#L986-L1012)
- [restore.py（api）:51-70](file://api/restore.py#L51-L70)
- [base.py（core/engines）:105-138](file://core/engines/base.py#L105-L138)

**章节来源**
- [README.md:100-103](file://README.md#L100-L103)
- [README.md:136-212](file://README.md#L136-L212)

## 核心概念与数据模型
### 恢复点类别与任务模式
- 恢复点类别：
  - `base-full`：文件基准全量。
  - `file-inc`：文件增量。
  - `db-full`：数据库全量。
  - `db-log`：数据库日志段（binlog/WAL/SCN/DM LSN）。
- 任务模式：
  - `file_watch`：文件近实时捕获（watchdog优先/polling兜底）。
  - `db_cdc`：数据库日志流持续捕获。
  - `mixed`：预留混合模式。
  - `file_polling`：历史值，等价于 `file_watch`。

```mermaid
classDiagram
class RtConfig {
+int task_id
+string capture_kind
+string engine
+bool enabled
+string mode
+int interval_sec
+int debounce_sec
+string consistency
+int rpo_target_sec
+int log_retention_days
+bool demo_only
+from_task(task) RtConfig
+is_file() bool
+can_stream() bool
}
class ChangeBatch {
+string detected_at
+string[] changed
+string[] deleted
+int total_files
+string trigger
+dict snapshot
+is_empty() bool
+to_dict() dict
}
class RecoveryPoint {
+int id
+int task_id
+int record_id
+int set_id
+int parent_rp_id
+string rp_kind
+string rp_type
+string pit_at
+int pit_seq
+string consistency
+string binlog_file
+int binlog_pos
+string binlog_end_file
+int binlog_end_pos
+string wal_lsn
+string wal_end_lsn
+string file_set_key
+int changed_files
+int deleted_files
+int storage_tier
+string object_key
+string bundle_key
+int size_bytes
+string checksum
+int verified
+string verify_msg
+int is_simulated
+string message
+string expires_at
+string created_at
+from_row(row) RecoveryPoint
+is_full() bool
+position_label() string
+exists_on_disk() bool
+to_dict() dict
}
class RestorePlan {
+int task_id
+string kind
+string engine
+string target_ts
+RecoveryPoint base_point
+RecoveryPoint[] chain
+string[] archives
+string stop_binlog_file
+int stop_binlog_pos
+string stop_lsn
+bool complete
+string gap_reason
+int total_bytes
+summary() string
+to_dict() dict
}
RtConfig --> RecoveryPoint : "配置影响恢复链"
ChangeBatch --> RecoveryPoint : "产生增量恢复点"
RestorePlan --> RecoveryPoint : "包含基准备份与增量链"
```

**图示来源** 
- [types.py（core/rt_backup）:128-406](file://core/rt_backup/types.py#L128-L406)

**章节来源**
- [types.py（core/rt_backup）:21-35](file://core/rt_backup/types.py#L21-L35)
- [types.py（core/rt_backup）:128-200](file://core/rt_backup/types.py#L128-L200)
- [types.py（core/rt_backup）:202-224](file://core/rt_backup/types.py#L202-L224)
- [types.py（core/rt_backup）:226-301](file://core/rt_backup/types.py#L226-L301)
- [types.py（core/rt_backup）:360-406](file://core/rt_backup/types.py#L360-L406)

## 架构总览
PITR整体由“实时变更捕获 → 恢复点日志 → 恢复计划构建 → 恢复执行”构成。

```mermaid
sequenceDiagram
participant Watcher as "文件Watcher/CDC守护"
participant Capture as "FileRtCapture/DbRtCapture"
participant Repo as "LogRepository"
participant Journal as "RecoveryJournal"
participant Plan as "PITRRestore.build_plan"
participant Engine as "BackupEngine.restore"
participant API as "RESTores API"
Watcher->>Capture : 变更批次/日志段
Capture->>Repo : 落盘增量/日志段
Capture->>Journal : 追加恢复点
API->>Plan : 选择目标时间点
Plan->>Journal : resolve_chain(target_ts)
Plan->>Plan : validate_chain(chain)
Plan-->>API : RestorePlan(完整/不完整+缺口原因)
API->>Engine : 按chain应用全量+增量
Engine-->>API : 恢复结果
```

**图示来源** 
- [journal.py（core/rt_backup）:148-181](file://core/rt_backup/journal.py#L148-L181)
- [journal.py（core/rt_backup）:183-228](file://core/rt_backup/journal.py#L183-L228)
- [types.py（core/rt_backup）:360-406](file://core/rt_backup/types.py#L360-L406)
- [restore.py（api）:51-70](file://api/restore.py#L51-L70)

**章节来源**
- [README.md:100-103](file://README.md#L100-L103)
- [README.md:52-55](file://README.md#L52-L55)

## 详细组件分析

### 恢复点日志（RecoveryJournal）
- 写入：原子追加恢复点，自动分配同秒序号 `pit_seq`，计算过期时间，本地Tier1产物自动补大小与checksum；支持幂等更新（object_key冲突时不报错）。
- 查询：按任务、时间范围、恢复点类别查询；最近恢复点；最接近目标时间的恢复点。
- 恢复链：根据任务是否存在 `db-log` 恢复点决定语义（文件 vs 数据库），返回 `[全量] + [增量/日志段]` 升序链。
- 校验链：检查链头是否全量、parent连续性、DB段位点连续性、产物存在性与checksum匹配。
- 清理：按保留天数删除过期恢复点，保护最新full链头不被误删，先删DB行再删磁盘文件。
- 时间轴聚合：为前端时间线提供桶统计、缺口检测（间隔超过中位数3倍视为缺口）。

```mermaid
flowchart TD
Start(["append(task_id, point)"]) --> Fill["补齐task_id/pit_at/retention/expires_at"]
Fill --> Tier1Check{"storage_tier==1且object_key是本地文件?"}
Tier1Check --> |是| Meta["size_bytes/checksum自动填充"]
Tier1Check --> |否| SeqLock["进程内互斥分配pit_seq"]
Meta --> SeqLock
SeqLock --> Insert["models.create_recovery_point(data)"]
Insert --> LoadRow["models.get_recovery_point(rp_id)"]
LoadRow --> Return(["返回RecoveryPoint"])
```

**图示来源** 
- [journal.py（core/rt_backup）:54-99](file://core/rt_backup/journal.py#L54-L99)

**章节来源**
- [journal.py（core/rt_backup）:48-181](file://core/rt_backup/journal.py#L48-L181)
- [journal.py（core/rt_backup）:183-228](file://core/rt_backup/journal.py#L183-L228)
- [journal.py（core/rt_backup）:263-329](file://core/rt_backup/journal.py#L263-L329)
- [journal.py（core/rt_backup）:331-416](file://core/rt_backup/journal.py#L331-L416)

### T01适配层（core/rt/journal.py）
- 提供简洁接口：record、list_by_task、list_by_time_range、get_latest、find_chain、delete_by_task。
- 底层委托 `core/rt_backup/journal.RecoveryJournal`，方法名对齐T01需求。

**章节来源**
- [journal.py（core/rt）:1-151](file://core/rt/journal.py#L1-L151)

### 恢复计划（RestorePlan）
- 包含任务ID、kind/engine、目标时间、基准备份、增量链、归档列表、停止位点（binlog或LSN）、完整性标志、缺口原因、总字节数。
- summary生成人类可读摘要，to_dict序列化供UI展示。

**章节来源**
- [types.py（core/rt_backup）:360-406](file://core/rt_backup/types.py#L360-L406)

### 引擎结果与CDC位点
- 引擎结果对象包含CDC基端子段：`binlog_file`、`binlog_pos`、`wal_lsn`，用于PITR/对象级恢复/克隆。

**章节来源**
- [base.py（core/engines）:105-138](file://core/engines/base.py#L105-L138)

### 调度器与日志清理
- 周期清理RT日志：读取所有RT任务，分别清理文件与数据库日志仓库，跳过仍被恢复链引用的活跃段。
- 看门狗：Supervisor仍在运行时做安全网对账。

**章节来源**
- [scheduler.py:986-1012](file://core/scheduler.py#L986-L1012)

### 恢复API
- `/restores` GET：列出恢复记录。
- `/records/enriched` GET：返回带任务/主机信息的备份记录（供恢复页面下拉使用）。
- `/restores` POST：创建恢复任务，调用调度器执行恢复。

**章节来源**
- [restore.py（api）:1-71](file://api/restore.py#L1-L71)

### 测试用例验证PITR行为
- 构造文件链：base-full + 多个file-inc，验证build_plan得到正确序列（base + inc1 + inc2）。
- 早于base的时间点恢复应标记为不完整。
- window返回最早/最晚时间与总数。

**章节来源**
- [test_rt_t02_t05.py:497-559](file://tests/test_rt_t02_t05.py#L497-L559)

## 依赖关系分析
```mermaid
graph LR
Types["types.py<br/>数据类型"] --> Journal["journal.py<br/>RecoveryJournal"]
Journal --> Models["models.py<br/>recovery_journal表访问"]
CDC["cdc/*<br/>日志解析"] --> Journal
Scheduler["scheduler.py<br/>prune/看门狗"] --> Journal
API["api/restore.py<br/>恢复API"] --> Engines["engines/base.py<br/>BackupEngine"]
Tests["test_rt_t02_t05.py<br/>PITR测试"] --> Journal
```

**图示来源** 
- [types.py（core/rt_backup）:128-406](file://core/rt_backup/types.py#L128-L406)
- [journal.py（core/rt_backup）:48-181](file://core/rt_backup/journal.py#L48-L181)
- [scheduler.py:986-1012](file://core/scheduler.py#L986-L1012)
- [restore.py（api）:51-70](file://api/restore.py#L51-L70)
- [base.py（core/engines）:105-138](file://core/engines/base.py#L105-L138)
- [test_rt_t02_t05.py:497-559](file://tests/test_rt_t02_t05.py#L497-L559)

**章节来源**
- [README.md:136-212](file://README.md#L136-L212)

## 性能与并发控制
- 并发安全：
  - 恢复点写入使用进程内互斥锁 `_seq_lock` 保证同秒序号分配；SQLite层还有唯一索引兜底。
  - 文件变更批次的合并逻辑避免重复写journal，pending计数用于去重。
- 批量与分页：
  - 恢复点查询默认limit=500，时间轴聚合bucket上限2000，detail_limit限制明细数量。
- 产物元数据：
  - 本地Tier1产物自动计算size_bytes与checksum，减少恢复阶段二次IO。
- 清理策略：
  - 按保留天数清理过期恢复点，保护最新full链头，避免误删恢复链。

**章节来源**
- [journal.py（core/rt_backup）:28-29](file://core/rt_backup/journal.py#L28-L29)
- [journal.py（core/rt_backup）:80-99](file://core/rt_backup/journal.py#L80-L99)
- [journal.py（core/rt_backup）:331-416](file://core/rt_backup/journal.py#L331-L416)
- [test_rt_t02_t05.py:269-310](file://tests/test_rt_t02_t05.py#L269-L310)

## 错误处理与一致性校验
- 恢复链校验规则：
  - 链头必须是全量。
  - 相邻节点parent_rp_id连续。
  - DB段位点连续（binlog/WAL LSN）。
  - 产物存在性与checksum匹配。
- 常见错误信息：
  - 恢复链为空、链头缺失基准全量、产物缺失、校验和不匹配、恢复链断裂、binlog/WAL位点不连续。
- 缺口检测：
  - 时间轴相邻恢复点间隔超过中位数3倍即视为缺口，用于前端可视化与告警。

```mermaid
flowchart TD
VStart(["validate_chain(chain)"]) --> CheckEmpty{"链是否为空?"}
CheckEmpty --> |是| FailEmpty["返回失败: 恢复链为空"]
CheckEmpty --> |否| HeadFull{"链头是否全量?"}
HeadFull --> |否| FailHead["返回失败: 链头缺失基准全量"]
HeadFull --> |是| Iterate["遍历链节点"]
Iterate --> DiskCheck{"Tier1产物存在且checksum匹配?"}
DiskCheck --> |否| FailDisk["返回失败: 产物缺失/损坏/空文件"]
DiskCheck --> |是| ParentCheck{"parent_rp_id连续?"}
ParentCheck --> |否| FailParent["返回失败: 恢复链断裂"]
ParentCheck --> |是| PosCheck{"DB段位点连续?"}
PosCheck --> |否| FailPos["返回失败: binlog/WAL位点不连续"]
PosCheck --> |是| OK["返回成功"]
```

**图示来源** 
- [journal.py（core/rt_backup）:183-228](file://core/rt_backup/journal.py#L183-L228)
- [journal.py（core/rt_backup）:230-261](file://core/rt_backup/journal.py#L230-L261)

**章节来源**
- [journal.py（core/rt_backup）:183-228](file://core/rt_backup/journal.py#L183-L228)
- [journal.py（core/rt_backup）:230-261](file://core/rt_backup/journal.py#L230-L261)

## 监控告警与SLA指标
- RPO目标：
  - `RtConfig.rpo_target_sec` 表示任务级RPO目标（秒），可被任务列覆盖。
- 实际RPO与健康灯：
  - `RtHealth.rpo_actual_sec` 与实际延迟比较，健康灯规则：绿≤target；黄≤2×target；红>2×target或守护异常。
- 守护状态：
  - stopped/starting/running/degraded/failed，影响健康灯判定。
- 告警渠道：
  - Webhook/钉钉/企业微信/飞书/邮件，可在系统设置中配置。

**章节来源**
- [types.py（core/rt_backup）:128-200](file://core/rt_backup/types.py#L128-L200)
- [types.py（core/rt_backup）:303-357](file://core/rt_backup/types.py#L303-L357)
- [README.md:337-359](file://README.md#L337-L359)

## 恢复命令与操作流程
### 选择目标时间点
- 通过时间轴接口获取恢复点窗口（earliest/latest/total），选择目标时间点。
- 若目标时间早于基准备份，恢复计划将标记为不完整并给出缺口原因。

**章节来源**
- [test_rt_t02_t05.py:525-549](file://tests/test_rt_t02_t05.py#L525-L549)

### 定位基准备份与应用增量日志
- `resolve_chain(target_ts)` 返回 `[全量] + [增量/日志段]` 升序链。
- `validate_chain(chain)` 校验链完整性，确保可恢复。

**章节来源**
- [journal.py（core/rt_backup）:148-181](file://core/rt_backup/journal.py#L148-L181)
- [journal.py（core/rt_backup）:183-228](file://core/rt_backup/journal.py#L183-L228)

### 验证数据一致性
- 校验产物存在性、checksum匹配、parent连续性、DB段位点连续性。
- 时间轴缺口检测辅助发现日志间隙。

**章节来源**
- [journal.py（core/rt_backup）:183-228](file://core/rt_backup/journal.py#L183-L228)
- [journal.py（core/rt_backup）:393-416](file://core/rt_backup/journal.py#L393-L416)

### 恢复执行
- 通过 `/restores` POST 触发恢复，传入record_id与目标实例信息。
- 调度器执行引擎恢复，按chain顺序应用全量与增量。

**章节来源**
- [restore.py（api）:51-70](file://api/restore.py#L51-L70)

## 故障排查指南
- 恢复链不完整：
  - 检查是否缺少基准备份或中间增量/日志段。
  - 查看缺口原因（gap_reason）与时间轴缺口检测。
- 产物缺失或损坏：
  - 检查Tier1本地文件是否存在、checksum是否匹配。
- 位点不连续：
  - MySQL binlog：前段end_file/end_pos应与后段起始file/pos一致，或切换至下一个binlog头部（pos<=4）。
  - PostgreSQL WAL：前段end_lsn应≤后段lsn。
- 守护异常：
  - 守护状态degraded/failed会导致健康灯变黄/红，需检查CDC客户端连通性与权限。

**章节来源**
- [journal.py（core/rt_backup）:183-228](file://core/rt_backup/journal.py#L183-L228)
- [journal.py（core/rt_backup）:230-261](file://core/rt_backup/journal.py#L230-L261)
- [types.py（core/rt_backup）:303-357](file://core/rt_backup/types.py#L303-L357)

## 结论
本平台PITR能力以“全量备份 + 增量日志”为核心，通过RecoveryJournal统一记录恢复点，结合CDC日志解析与恢复链校验，实现精确到时间点的恢复。系统在并发安全、产物校验、缺口检测、RPO健康灯等方面提供了完善机制。配合调度器的日志清理与看门狗对账，以及RESTores API的便捷操作，可满足生产环境对RPO/RTO与SLA的保障需求。建议在生产环境中启用三级存储、加密与重删，并结合通知告警与恢复演练，持续提升数据保护能力。