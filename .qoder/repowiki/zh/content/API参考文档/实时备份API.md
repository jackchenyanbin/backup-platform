# 实时备份API

<cite>
**本文引用的文件**   
- [api/rt.py](file://api/rt.py)
- [core/rt_backup/supervisor.py](file://core/rt_backup/supervisor.py)
- [core/rt_backup/db_rt.py](file://core/rt_backup/db_rt.py)
- [core/rt_backup/file_rt.py](file://core/rt_backup/file_rt.py)
- [core/cdc/base.py](file://core/cdc/base.py)
- [core/cdc/__init__.py](file://core/cdc/__init__.py)
- [core/rt_backup/types.py](file://core/rt_backup/types.py)
- [core/rt_backup/journal.py](file://core/rt_backup/journal.py)
- [core/rt_backup/repo.py](file://core/rt_backup/repo.py)
- [core/rt_backup/health.py](file://core/rt_backup/health.py)
- [core/sync/engine.py](file://core/sync/engine.py)
- [core/sync/realtime_runners.py](file://core/sync/realtime_runners.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与容量特性](#性能与容量特性)
8. [故障恢复与一致性校验](#故障恢复与一致性校验)
9. [监控、延迟检测与指标查询](#监控延迟检测与指标查询)
10. [API 参考](#api-参考)
11. [排错指南](#排错指南)
12. [结论](#结论)

## 简介
本参考文档面向“实时备份”能力，覆盖以下目标：
- 实时备份任务的创建、启动、停止与状态查询接口
- CDC 捕获配置、日志轮转策略与 PITR 恢复点管理
- 实时备份监控、延迟检测与性能指标查询
- 文件变更监听、数据库变更捕获与增量同步接口
- 实时备份的故障恢复、数据一致性与完整性校验机制

系统通过 REST API 暴露统一入口，内部由守护进程（Supervisor）调度文件与数据库两类 worker，CDC 守护负责数据库日志流捕获，Recovery Journal 维护 PITR 恢复链，LogRepository 管理本地 Tier1 产物。

## 项目结构
实时备份相关代码主要分布在以下模块：
- API 层：REST 路由与参数校验
- 守护层：Supervisor 生命周期、对账与自愈
- Worker 层：文件近实时捕获、数据库 CDC 捕获
- CDC 层：多引擎适配与仿真兜底
- 存储层：日志仓库布局、原子写、配额守护
- 索引层：PITR 恢复点日志、时间轴聚合
- 健康层：健康灯、告警抑制
- 同步层：Binlog CDC 实时同步运行器

```mermaid
graph TB
Client["客户端"] --> API["REST API<br/>/api/rt/*"]
API --> Supervisor["RtSupervisor<br/>守护总控"]
Supervisor --> FileWorker["FileRtCapture<br/>文件近实时捕获"]
Supervisor --> DbWorker["DbRtCapture<br/>数据库 CDC 捕获"]
DbWorker --> CDCFactory["CDC 工厂<br/>create_daemon()"]
CDCFactory --> CDCBase["CDCDaemon 抽象基类"]
FileWorker --> Repo["LogRepository<br/>本地 Tier1 仓库"]
DbWorker --> Repo
FileWorker --> Journal["RecoveryJournal<br/>恢复点日志"]
DbWorker --> Journal
API --> Health["RtHealthMonitor<br/>健康与告警"]
```

**图示来源**
- [api/rt.py:158-461](file://api/rt.py#L158-L461)
- [core/rt_backup/supervisor.py:92-474](file://core/rt_backup/supervisor.py#L92-L474)
- [core/rt_backup/file_rt.py:75-261](file://core/rt_backup/file_rt.py#L75-L261)
- [core/rt_backup/db_rt.py:73-289](file://core/rt_backup/db_rt.py#L73-L289)
- [core/cdc/__init__.py:118-170](file://core/cdc/__init__.py#L118-L170)
- [core/cdc/base.py:40-169](file://core/cdc/base.py#L40-L169)
- [core/rt_backup/repo.py:50-199](file://core/rt_backup/repo.py#L50-L199)
- [core/rt_backup/journal.py:48-199](file://core/rt_backup/journal.py#L48-L199)
- [core/rt_backup/health.py:54-132](file://core/rt_backup/health.py#L54-L132)

**章节来源**
- [api/rt.py:1-461](file://api/rt.py#L1-L461)
- [core/rt_backup/supervisor.py:1-677](file://core/rt_backup/supervisor.py#L1-L677)

## 核心组件
- RtSupervisor：守护总控，单实例锁、周期 tick、worker 对账与自愈
- FileRtCapture：文件近实时捕获 worker，事件合并、配额守护、基准全量与增量归档
- DbRtCapture：数据库 CDC 捕获 worker，日志段封存、链头 db-full、位点连续性
- CDCDaemon：CDC 守护抽象基类，子进程管理、段完整性判定、位点与 lag
- LogRepository：本地 Tier1 仓库，live/sealed/base/inc/bundles 布局，原子写与配额
- RecoveryJournal：恢复点日志，append/list/resolve_chain/validate_chain/timeline/prune
- RtHealthMonitor：健康汇总、告警抑制、RPO 达标率
- CDC 工厂：按引擎选择 MySQL/PostgreSQL/信创三库或仿真实现
- SyncEngine 实时同步：MySQL Binlog CDC 实时同步线程管理

**章节来源**
- [core/rt_backup/supervisor.py:92-474](file://core/rt_backup/supervisor.py#L92-L474)
- [core/rt_backup/file_rt.py:75-261](file://core/rt_backup/file_rt.py#L75-L261)
- [core/rt_backup/db_rt.py:73-289](file://core/rt_backup/db_rt.py#L73-L289)
- [core/cdc/base.py:40-169](file://core/cdc/base.py#L40-L169)
- [core/rt_backup/repo.py:50-199](file://core/rt_backup/repo.py#L50-L199)
- [core/rt_backup/journal.py:48-199](file://core/rt_backup/journal.py#L48-L199)
- [core/rt_backup/health.py:54-132](file://core/rt_backup/health.py#L54-L132)
- [core/cdc/__init__.py:118-170](file://core/cdc/__init__.py#L118-L170)
- [core/sync/engine.py:326-498](file://core/sync/engine.py#L326-L498)

## 架构总览
实时备份的整体流程如下：
- API 接收请求，调用 rt_backup 模块进行任务控制、恢复点查询与 PITR 恢复
- Supervisor 根据任务类型创建并管理 FileRtCapture 或 DbRtCapture
- FileRtCapture 通过 watchers 监听文件变更，触发增量归档并写入 journal
- DbRtCapture 通过 CDC 守护拉取数据库日志流，封存在 repo 中并登记为 db-log 恢复点
- RecoveryJournal 提供恢复链解析、完整性校验与时间轴聚合
- LogRepository 提供本地 Tier1 产物管理与配额守护
- RtHealthMonitor 汇总健康与告警，供看板展示

```mermaid
sequenceDiagram
participant C as "客户端"
participant A as "REST API"
participant S as "RtSupervisor"
participant F as "FileRtCapture"
participant D as "DbRtCapture"
participant R as "LogRepository"
participant J as "RecoveryJournal"
C->>A : POST /api/rt/control {action : "start"}
A->>S : start()
S->>S : reconcile()
S->>F : spawn + start()
S->>D : spawn + start()
F->>R : ensure_base_full()
F->>J : append(base-full)
D->>R : seal_ready_segments()
D->>J : append(db-log)
A-->>C : {"ok" : true,"status" : ...}
```

**图示来源**
- [api/rt.py:438-461](file://api/rt.py#L438-L461)
- [core/rt_backup/supervisor.py:197-235](file://core/rt_backup/supervisor.py#L197-L235)
- [core/rt_backup/file_rt.py:150-184](file://core/rt_backup/file_rt.py#L150-L184)
- [core/rt_backup/db_rt.py:131-183](file://core/rt_backup/db_rt.py#L131-L183)
- [core/rt_backup/repo.py:138-199](file://core/rt_backup/repo.py#L138-L199)
- [core/rt_backup/journal.py:55-99](file://core/rt_backup/journal.py#L55-L99)

## 详细组件分析

### 守护总控 RtSupervisor
职责：
- 单实例保证：进程级文件锁，避免多 worker 部署时重复守护
- Worker 生命周期：按 backup_tasks.rt_enabled 对账，新增/删除/重建 worker
- 周期驱动：APScheduler IntervalTrigger，max_instances=1 + coalesce=True
- 自愈：退避重启，超过 RT_MAX_RESTART 后置 failed 并等待人工 restart_worker

关键方法：
- start()/stop()：守护生命周期
- reconcile()：对账 worker 集合
- tick()：周期驱动，对账→逐 worker tick→自愈
- trigger_now()/restart_worker()：手动触发与复位

```mermaid
classDiagram
class RtSupervisor {
+start(scheduler) bool
+stop(timeout) void
+reconcile() dict
+tick() dict
+trigger_now(task_id, reason) dict
+restart_worker(task_id) dict
+status() dict
+status_of(task_id) RtHealth
}
class FileRtCapture {
+start() bool
+stop(timeout) void
+is_alive() bool
+tick() dict
+trigger_now(reason) dict
+health() RtHealth
+config_fingerprint() str
}
class DbRtCapture {
+start() bool
+stop(timeout) void
+is_alive() bool
+tick() dict
+trigger_now(reason) dict
+health() RtHealth
+config_fingerprint() str
}
RtSupervisor --> FileRtCapture : "管理"
RtSupervisor --> DbRtCapture : "管理"
```

**图示来源**
- [core/rt_backup/supervisor.py:92-474](file://core/rt_backup/supervisor.py#L92-L474)
- [core/rt_backup/file_rt.py:75-261](file://core/rt_backup/file_rt.py#L75-L261)
- [core/rt_backup/db_rt.py:73-289](file://core/rt_backup/db_rt.py#L73-L289)

**章节来源**
- [core/rt_backup/supervisor.py:92-474](file://core/rt_backup/supervisor.py#L92-L474)

### 文件近实时捕获 FileRtCapture
职责：
- 文件变更监听：watchdog/polling 两种 watcher
- 事件合并：同一时刻只允许一次捕获在飞，其余合并为 pending
- 基准全量：ensure_base_full，失败不阻断
- 增量归档：capture_increment，空包不入账
- 配额守护：over_hard 暂停捕获，降级提示

关键方法：
- start()/stop()：启动/停止 watcher
- tick()：心跳、健康、配额、过期清理
- trigger_now()：立即捕获（异步或同步）
- ensure_base()：确保 base-full 恢复点
- _on_batch/_handle_batch：变更批次处理

```mermaid
flowchart TD
Start(["Watcher 回调"]) --> CheckLock{"捕获进行中?"}
CheckLock --> |是| Merge["记录 pending 并返回"]
CheckLock --> |否| HandleBatch["_handle_batch(batch)"]
HandleBatch --> BaseCheck{"是否基准构建?"}
BaseCheck --> |是| EnsureBase["ensure_base()"]
BaseCheck --> |否| QuotaCheck{"配额硬线?"}
QuotaCheck --> |是| Degrade["降级并返回"]
QuotaCheck --> |否| Capture["engine.capture_increment()"]
Capture --> ResultCheck{"是否成功且有产物?"}
ResultCheck --> |否| ReturnNone["返回 None"]
ResultCheck --> |是| AppendJournal["journal.append(file-inc)"]
AppendJournal --> UpdateState["更新 last_rp_id/at 等"]
UpdateState --> End(["完成"])
```

**图示来源**
- [core/rt_backup/file_rt.py:345-460](file://core/rt_backup/file_rt.py#L345-L460)

**章节来源**
- [core/rt_backup/file_rt.py:75-261](file://core/rt_backup/file_rt.py#L75-L261)
- [core/rt_backup/file_rt.py:298-460](file://core/rt_backup/file_rt.py#L298-L460)

### 数据库 CDC 捕获 DbRtCapture
职责：
- CDC 守护：create_daemon 选择 MySQL/PostgreSQL/信创三库或仿真
- 日志段封存：seal_ready_segments，完整性判定
- 链头 db-full：复用最近全量或自动执行真实全量，否则生成占位
- 位点连续性：binlog/WAL/SCN/DM_LSN 统一映射到 wal_lsn/wal_end_lsn
- 健康与状态持久化：rt_capture_state 更新

关键方法：
- start()/stop()：启动/停止 CDC 守护
- tick()：守护 tick → 段入账 → 健康/配额/清理
- trigger_now()：立即封存 + 入账
- ensure_base()：确保 db-full 链头
- _register_segments/_collect_orphan_segments：日志段入账与收尾

```mermaid
sequenceDiagram
participant W as "DbRtCapture"
participant D as "CDCDaemon"
participant R as "LogRepository"
participant J as "RecoveryJournal"
W->>D : start()
D->>R : live_dir()
loop tick
W->>D : tick()
D->>R : seal_ready_segments()
R-->>D : segments
D-->>W : segments
W->>J : append(db-log)
end
W->>J : append(db-full) via ensure_base()
```

**图示来源**
- [core/rt_backup/db_rt.py:131-183](file://core/rt_backup/db_rt.py#L131-L183)
- [core/rt_backup/db_rt.py:214-289](file://core/rt_backup/db_rt.py#L214-L289)
- [core/rt_backup/db_rt.py:326-440](file://core/rt_backup/db_rt.py#L326-L440)
- [core/cdc/base.py:217-279](file://core/cdc/base.py#L217-L279)

**章节来源**
- [core/rt_backup/db_rt.py:73-289](file://core/rt_backup/db_rt.py#L73-L289)
- [core/rt_backup/db_rt.py:326-440](file://core/rt_backup/db_rt.py#L326-L440)

### CDC 守护抽象 CDCDaemon
职责：
- 子进程管理：_popen/_kill，stderr 重定向
- 周期驱动：tick() 刷新位点、封存完整段、汇报状态
- 段完整性判定：非最后文件或守护已死/停滞可封存
- 位点与 lag：current_position/source_position/lag_seconds

关键方法：
- start()/stop()：子类实现
- tick()：封装封存与状态
- seal_ready_segments()：只封存已完整段
- describe()：守护自述

**章节来源**
- [core/cdc/base.py:40-169](file://core/cdc/base.py#L40-L169)
- [core/cdc/base.py:217-279](file://core/cdc/base.py#L217-L279)

### 恢复点日志 RecoveryJournal
职责：
- 追加恢复点：自动分配 pit_seq、计算 expires_at、补齐 size/checksum
- 查询与列表：list_points/latest/nearest_before/count
- 恢复链：resolve_chain/validate_chain
- 时间轴聚合：timeline（分桶+缺口检测）
- 清理：prune（保留有效 full 链头）

关键方法：
- append()：原子追加
- resolve_chain()：解析到 target_ts 的完整恢复链
- validate_chain()：校验链完整性（full 链头、parent 连续、DB 位点连续、产物存在与 checksum）
- timeline()：时间轴聚合（buckets/points/gaps）
- prune()：删除过期恢复点与磁盘产物

**章节来源**
- [core/rt_backup/journal.py:48-199](file://core/rt_backup/journal.py#L48-L199)
- [core/rt_backup/journal.py:264-329](file://core/rt_backup/journal.py#L264-L329)
- [core/rt_backup/journal.py:332-415](file://core/rt_backup/journal.py#L332-L415)

### 本地仓库 LogRepository
职责：
- 目录布局：live/sealed/base/inc/bundles/state.json
- 原子写：atomic_write/atomic_move_in
- 封存：seal（db-log/file-inc/base-full），空包不入 journal
- 续传状态：save_state/load_state
- 聚合上云：make_bundle（缓解对象存储写放大）
- 容量守护：disk_usage（80% 告警、100% 暂停封存）
- 清理：prune/remove_object/prune_empty_dirs/destroy

**章节来源**
- [core/rt_backup/repo.py:50-199](file://core/rt_backup/repo.py#L50-L199)
- [core/rt_backup/repo.py:308-336](file://core/rt_backup/repo.py#L308-L336)
- [core/rt_backup/repo.py:339-449](file://core/rt_backup/repo.py#L339-L449)

### 健康监控 RtHealthMonitor
职责：
- 健康快照：of/snapshot/summary
- 告警：check_alerts（RPO 超标、守护失败/降级、磁盘配额逼近）
- 抑制：进程内内存计时，避免刷屏

**章节来源**
- [core/rt_backup/health.py:54-132](file://core/rt_backup/health.py#L54-L132)
- [core/rt_backup/health.py:137-205](file://core/rt_backup/health.py#L137-L205)

### CDC 工厂 create_daemon
职责：
- 按任务与环境选择最合适的 CDC 守护
- DEMO_MODE/demo_only/sample 强制仿真
- 引擎选择：MySQL/PostgreSQL/信创三库
- 任何降级都不报错，degrade_reason 落到 UI

**章节来源**
- [core/cdc/__init__.py:118-170](file://core/cdc/__init__.py#L118-L170)
- [core/cdc/__init__.py:173-245](file://core/cdc/__init__.py#L173-L245)

### 实时同步 SyncEngine
职责：
- 实时同步（Binlog CDC）：全量快照 → 记录 binlog 位置 → 增量监听
- 线程管理：realtime_runners.start_runner/stop_runner
- 事件应用：WriteRowsEvent/UpdateRowsEvent/DeleteRowsEvent

**章节来源**
- [core/sync/engine.py:326-498](file://core/sync/engine.py#L326-L498)
- [core/sync/realtime_runners.py:1-97](file://core/sync/realtime_runners.py#L1-L97)

## 依赖关系分析
- API 依赖 models 与 rt_backup 模块
- Supervisor 依赖 types、models、cdc、repo、journal
- FileRtCapture 依赖 watchers、repo、journal、types
- DbRtCapture 依赖 cdc、repo、journal、types
- CDC 工厂依赖各引擎实现与仿真兜底
- RecoveryJournal 依赖 models、types
- LogRepository 依赖 config、db
- RtHealthMonitor 依赖 supervisor、models、types

```mermaid
graph LR
API["api/rt.py"] --> RTB["core/rt_backup/*"]
RTB --> TYPES["core/rt_backup/types.py"]
RTB --> MODELS["core/models.py"]
RTB --> REPO["core/rt_backup/repo.py"]
RTB --> JOURNAL["core/rt_backup/journal.py"]
RTB --> HEALTH["core/rt_backup/health.py"]
RTB --> CDC["core/cdc/*"]
SYNC["core/sync/engine.py"] --> RUNNERS["core/sync/realtime_runners.py"]
```

**图示来源**
- [api/rt.py:29-33](file://api/rt.py#L29-L33)
- [core/rt_backup/supervisor.py:33-46](file://core/rt_backup/supervisor.py#L33-L46)
- [core/rt_backup/file_rt.py:39-58](file://core/rt_backup/file_rt.py#L39-L58)
- [core/rt_backup/db_rt.py:33-56](file://core/rt_backup/db_rt.py#L33-L56)
- [core/cdc/__init__.py:30-36](file://core/cdc/__init__.py#L30-L36)
- [core/rt_backup/journal.py:14-26](file://core/rt_backup/journal.py#L14-L26)
- [core/rt_backup/repo.py:29-32](file://core/rt_backup/repo.py#L29-L32)
- [core/rt_backup/health.py:20-37](file://core/rt_backup/health.py#L20-L37)
- [core/sync/engine.py:18-29](file://core/sync/engine.py#L18-L29)
- [core/sync/realtime_runners.py:1-15](file://core/sync/realtime_runners.py#L1-L15)

**章节来源**
- [api/rt.py:29-33](file://api/rt.py#L29-L33)
- [core/rt_backup/supervisor.py:33-46](file://core/rt_backup/supervisor.py#L33-L46)

## 性能与容量特性
- 守护 tick 间隔：RT_SUPERVISOR_TICK_SEC，默认约 10s
- 文件任务 flush 上限：RT_FILE_INTERVAL_SEC
- 数据库封存间隔：RT_DB_SEAL_INTERVAL_SEC
- 日志保留天数：RT_DB_LOG_RETENTION_DAYS / RT_FILE_RETENTION_DAYS
- 磁盘配额：RT_DISK_QUOTA_GB，80% 告警、100% 暂停封存
- 上传批大小：RT_UPLOAD_BATCH_MB
- 最大扫描条目：_MAX_SCAN_ENTRIES = 200000，防止 disk_usage 卡死主循环

优化建议：
- 合理设置 RT_SUPERVISOR_TICK_SEC，避免 tick 堆积
- 调整 RT_DB_SEAL_INTERVAL_SEC 以平衡日志段大小与恢复粒度
- 使用 make_bundle 聚合上云，缓解对象存储写放大
- 定期 prune 过期恢复点，释放磁盘空间

**章节来源**
- [core/rt_backup/supervisor.py:237-287](file://core/rt_backup/supervisor.py#L237-L287)
- [core/rt_backup/repo.py:308-336](file://core/rt_backup/repo.py#L308-L336)
- [core/rt_backup/repo.py:231-305](file://core/rt_backup/repo.py#L231-L305)

## 故障恢复与一致性校验
- 链头缺失：RecoveryJournal.validate_chain 返回错误，需先补全量备份
- parent 连续性：相邻节点 parent_rp_id 必须连续
- DB 位点连续性：binlog/WAL/SCN/DM_LSN 必须连续
- 产物存在性：storage_tier=1 时检查 object_key 是否存在且非空
- 校验和匹配：checksum 与实际 sha256 比较
- 仿真模式：DEMO_MODE/demo_only/sample 使用 SimulatedCDCDaemon，降级但不报错

恢复流程：
1. 调用 /api/rt/preview 生成恢复计划
2. 检查 complete 与 gap_reason
3. 调用 /api/rt/recover 执行恢复（支持 dry_run/force）

**章节来源**
- [core/rt_backup/journal.py:183-228](file://core/rt_backup/journal.py#L183-L228)
- [core/rt_backup/db_rt.py:326-440](file://core/rt_backup/db_rt.py#L326-L440)
- [api/rt.py:306-370](file://api/rt.py#L306-L370)

## 监控、延迟检测与指标查询
- 守护总体状态：/api/rt/status
- 健康汇总卡片：/api/rt/health
- 任务列表与健康：/api/rt/tasks
- 环境自检：/api/rt/capabilities
- 恢复点列表：/api/rt/points
- 时间轴聚合：/api/rt/timeline
- 可恢复窗口：/api/rt/window

延迟检测：
- lag_sec：守护 current_position 与源库最新位点差值
- rpo_actual_sec：最近恢复点距今秒数
- is_breach：rpo_actual_sec > rpo_target_sec

性能指标：
- rp_count_today：今日恢复点数量
- bytes_today：今日捕获字节数
- usage.bytes/human/files/quota_gb/used_percent/level

**章节来源**
- [api/rt.py:158-224](file://api/rt.py#L158-L224)
- [api/rt.py:230-300](file://api/rt.py#L230-L300)
- [core/rt_backup/health.py:102-132](file://core/rt_backup/health.py#L102-L132)
- [core/rt_backup/types.py:303-357](file://core/rt_backup/types.py#L303-L357)

## API 参考

### 守护控制
- POST /api/rt/control
  - Body: {"action":"start"|"stop"|"reconcile"}
  - 返回：ok、message、status/result

**章节来源**
- [api/rt.py:438-461](file://api/rt.py#L438-L461)

### 任务操作
- POST /api/rt/tasks/{task_id}/trigger
  - Body: {"reason":"manual"}
  - 返回：ok、task_id、mode、recovery_points/message
- POST /api/rt/tasks/{task_id}/restart
  - 返回：ok、task_id、message
- PUT /api/rt/tasks/{task_id}/config
  - Body: {rt_mode, rt_interval_sec, rt_log_retention_days, ...}
  - 返回：ok、task、reconcile、rt_task、message

**章节来源**
- [api/rt.py:376-432](file://api/rt.py#L376-L432)

### 恢复点与时间轴
- GET /api/rt/points?task_id=&start=&end=&kind=&limit=&offset=&order=
  - 返回：ok、task_id、items、total、window
- GET /api/rt/timeline?task_id=&start=&end=&buckets=&detail_limit=
  - 返回：ok、task_id、kind、start、end、buckets、points、gaps、total、total_bytes
- GET /api/rt/window?task_id=
  - 返回：ok、earliest/latest

**章节来源**
- [api/rt.py:230-300](file://api/rt.py#L230-L300)

### PITR 恢复
- POST /api/rt/preview
  - Body: {task_id, target_ts, target, dry_run, force}
  - 返回：ok、plan
- POST /api/rt/recover
  - Body: {task_id, target_ts, target, dry_run, force}
  - 返回：ok、error、message

**章节来源**
- [api/rt.py:306-370](file://api/rt.py#L306-L370)

### 健康与能力
- GET /api/rt/status
  - 返回：running、enabled、has_lock、lock_file、started_at、last_tick_at、tick_count、tick_interval_sec、driver、worker_count、breach_count、workers、last_error
- GET /api/rt/health
  - 返回：ok、summary、items
- GET /api/rt/tasks
  - 返回：ok、items、total
- GET /api/rt/capabilities
  - 返回：ok、capabilities

**章节来源**
- [api/rt.py:158-224](file://api/rt.py#L158-L224)

## 排错指南
常见问题：
- 守护未启动：检查 RT_BACKUP_ENABLED 与单实例锁
- CDC 客户端缺失：/api/rt/capabilities 查看 implementations
- 日志段无增长：检查源库写入与日志轮转，STALL_SEC 判定
- 磁盘配额满：检查 RT_DISK_QUOTA_GB，清理过期恢复点
- 恢复链不完整：检查 full 链头与 parent 连续性

排查步骤：
1. 调用 /api/rt/status 查看守护状态与 workers
2. 调用 /api/rt/health 查看健康灯与 RPO 达标率
3. 调用 /api/rt/capabilities 检查 CDC 客户端与可选依赖
4. 检查 LogRepository 配额与 pruned 结果
5. 检查 RecoveryJournal 时间轴 gaps 与 validate_chain 结果

**章节来源**
- [core/rt_backup/supervisor.py:117-193](file://core/rt_backup/supervisor.py#L117-L193)
- [core/cdc/__init__.py:173-245](file://core/cdc/__init__.py#L173-L245)
- [core/rt_backup/repo.py:308-336](file://core/rt_backup/repo.py#L308-L336)
- [core/rt_backup/journal.py:183-228](file://core/rt_backup/journal.py#L183-L228)

## 结论
实时备份 API 提供了完整的任务控制、CDC 捕获、PITR 恢复、监控与排错能力。通过 Supervisor 统一管理 FileRtCapture 与 DbRtCapture，结合 CDC 工厂与仿真兜底，确保在不同环境下稳定运行。RecoveryJournal 与 LogRepository 保障恢复链完整性与本地产物安全。RtHealthMonitor 提供健康灯与告警抑制，帮助运维快速定位问题。建议合理配置 tick 间隔、封存间隔与磁盘配额，定期清理过期恢复点，确保系统性能与稳定性。