# RT Backup架构设计

<cite>
**本文引用的文件**   
- [supervisor.py](file://core/rt_backup/supervisor.py)
- [base.py](file://core/rt_backup/watchers/base.py)
- [polling.py](file://core/rt_backup/watchers/polling.py)
- [watchdog_watcher.py](file://core/rt_backup/watchers/watchdog_watcher.py)
- [__init__.py](file://core/rt_backup/watchers/__init__.py)
- [db_rt.py](file://core/rt_backup/db_rt.py)
- [file_rt.py](file://core/rt_backup/file_rt.py)
- [repo.py](file://core/rt_backup/repo.py)
- [journal.py](file://core/rt_backup/journal.py)
- [types.py](file://core/rt_backup/types.py)
- [config.py](file://config.py)
- [scheduler.py](file://core/scheduler.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与容量特性](#性能与容量特性)
8. [故障恢复与自愈策略](#故障恢复与自愈策略)
9. [监控指标定义](#监控指标定义)
10. [排障指南](#排障指南)
11. [结论](#结论)

## 引言
RT Backup 是平台中的“准 CDP”实时备份子系统，负责两类任务：
- 文件型近实时捕获：基于文件系统变更事件或定时轮询，生成增量归档并登记恢复点。
- 数据库 CDC 日志流捕获：拉取 binlog/WAL/SCN 等日志段，封存入本地仓库并登记为 db-log 恢复点。

RtSupervisor 是进程级守护总控，保证单实例运行、按周期驱动 worker、对账任务集合、检测配置指纹变化并重建 worker，同时对掉线 worker 执行带退避的自愈重启。Watcher 层提供 watch 与 polling 两种实现，但统一通过快照 diff 产生最终变更真值，规避内核事件队列溢出导致的漏备风险。

## 项目结构
RT Backup 代码位于 `core/rt_backup`，围绕“守护总控 → worker → watcher → 仓库 → 恢复点日志”分层组织：
- 守护总控：`supervisor.py`
- Worker：`file_rt.py`（文件）、`db_rt.py`（数据库）
- Watcher：`watchers/base.py`、`watchers/polling.py`、`watchers/watchdog_watcher.py`、`watchers/__init__.py`
- 仓库与日志：`repo.py`、`journal.py`
- 类型与配置：`types.py`、`config.py`
- 调度集成：`core/scheduler.py`

```mermaid
graph TB
Supervisor["RtSupervisor<br/>单实例守护总控"] --> FileWorker["FileRtCapture<br/>文件worker"]
Supervisor --> DbWorker["DbRtCapture<br/>数据库CDC worker"]
FileWorker --> WatcherFactory["create_watcher<br/>watcher工厂"]
WatcherFactory --> Polling["PollingWatcher<br/>定时轮询"]
WatcherFactory --> Watchdog["WatchdogWatcher<br/>事件驱动"]
FileWorker --> Repo["LogRepository<br/>本地Tier1仓库"]
DbWorker --> Repo
FileWorker --> Journal["RecoveryJournal<br/>恢复点日志"]
DbWorker --> Journal
```

**图表来源**
- [supervisor.py:92-113](file://core/rt_backup/supervisor.py#L92-L113)
- [file_rt.py:75-122](file://core/rt_backup/file_rt.py#L75-L122)
- [db_rt.py:73-115](file://core/rt_backup/db_rt.py#L73-L115)
- [__init__.py:49-103](file://core/rt_backup/watchers/__init__.py#L49-L103)
- [polling.py:21-55](file://core/rt_backup/watchers/polling.py#L21-L55)
- [watchdog_watcher.py:72-119](file://core/rt_backup/watchers/watchdog_watcher.py#L72-L119)
- [repo.py:50-89](file://core/rt_backup/repo.py#L50-L89)
- [journal.py:48-99](file://core/rt_backup/journal.py#L48-L99)

**章节来源**
- [supervisor.py:1-17](file://core/rt_backup/supervisor.py#L1-L17)
- [file_rt.py:1-27](file://core/rt_backup/file_rt.py#L1-L27)
- [db_rt.py:1-23](file://core/rt_backup/db_rt.py#L1-L23)
- [types.py:1-11](file://core/rt_backup/types.py#L1-L11)

## 核心组件
- RtSupervisor：进程内单例，持有 workers、配置指纹、重启预算和下次重试时间；通过文件锁保证多 worker 部署下只有一个进程真正守护。
- FileRtCapture：文件任务 worker，封装 watcher、仓库、恢复点日志，处理变更批次、基准全量、配额保护与健康状态。
- DbRtCapture：数据库任务 worker，封装 CDC daemon、仓库、恢复点日志，处理日志段封存、链头 db-full、位点连续性与健康状态。
- FileChangeWatcher：文件变更抽象基类，统一 poll_once 与 _emit，子类只决定何时触发。
- PollingWatcher：默认兜底实现，按 interval_sec 轮询源文件列表并做快照 diff。
- WatchdogWatcher：可选加速实现，基于 watchdog 监听 inotify/RDCW/FSEvents，去抖后触发 poll_once，观察者异常时自动降级到 PollingWatcher。
- LogRepository：本地 Tier1 产物布局、原子写、封存、用量统计、清理与 bundle 聚合。
- RecoveryJournal：恢复点写入、链解析、完整性校验、过期清理与时间轴聚合。
- RtConfig / RtHealth / ChangeBatch / RecoveryPoint：跨模块共享的数据模型。

**章节来源**
- [supervisor.py:92-113](file://core/rt_backup/supervisor.py#L92-L113)
- [file_rt.py:75-122](file://core/rt_backup/file_rt.py#L75-L122)
- [db_rt.py:73-115](file://core/rt_backup/db_rt.py#L73-L115)
- [base.py:36-95](file://core/rt_backup/watchers/base.py#L36-L95)
- [polling.py:21-55](file://core/rt_backup/watchers/polling.py#L21-L55)
- [watchdog_watcher.py:72-119](file://core/rt_backup/watchers/watchdog_watcher.py#L72-L119)
- [repo.py:50-89](file://core/rt_backup/repo.py#L50-L89)
- [journal.py:48-99](file://core/rt_backup/journal.py#L48-L99)
- [types.py:128-200](file://core/rt_backup/types.py#L128-L200)

## 架构总览
RtSupervisor 通过 APScheduler 或内置线程周期性 tick，每次 tick 先低频 reconcile 对账任务集合，再逐 worker 调用 tick，最后对每个 worker 执行 heal 自愈。文件任务由 FileRtCapture 管理 watcher，数据库任务由 DbRtCapture 管理 CDC daemon。两者都通过 LogRepository 落盘，并通过 RecoveryJournal 登记恢复点。

```mermaid
sequenceDiagram
participant Sched as "调度器"
participant Sup as "RtSupervisor"
participant FileW as "FileRtCapture"
participant DbW as "DbRtCapture"
participant Repo as "LogRepository"
participant Jour as "RecoveryJournal"
Sched->>Sup : 注册tick job(IntervalTrigger)
loop 每RT_SUPERVISOR_TICK_SEC秒
Sup->>Sup : _safe_tick()
alt 每6个tick
Sup->>Sup : reconcile()
Sup->>FileW : start()/stop()/rebuild
Sup->>DbW : start()/stop()/rebuild
end
Sup->>FileW : tick()
FileW->>Repo : disk_usage()
FileW->>Jour : append(file-inc/base-full)
Sup->>DbW : tick()
DbW->>Repo : seal()/disk_usage()
DbW->>Jour : append(db-log/db-full)
Sup->>Sup : _heal(task_id, worker)
end
```

**图表来源**
- [supervisor.py:237-280](file://core/rt_backup/supervisor.py#L237-L280)
- [supervisor.py:437-474](file://core/rt_backup/supervisor.py#L437-L474)
- [file_rt.py:209-261](file://core/rt_backup/file_rt.py#L209-L261)
- [db_rt.py:214-289](file://core/rt_backup/db_rt.py#L214-L289)
- [repo.py:308-336](file://core/rt_backup/repo.py#L308-L336)
- [journal.py:55-99](file://core/rt_backup/journal.py#L55-L99)

## 详细组件分析

### RtSupervisor：单实例、生命周期与周期驱动
- 单实例保证：使用 `os.open(O_CREAT|O_EXCL)` 创建锁文件，失败则退出守护；心跳刷新 mtime，超过 `RT_LOCK_STALE_SEC` 允许抢占陈旧锁。
- 生命周期：start 中读取 `backup_tasks.rt_enabled` 对账，_spawn_worker 根据 db_type 选择 FileRtCapture 或 DbRtCapture；stop 中释放 scheduler、线程与所有 worker。
- 周期驱动：优先使用外部 APScheduler，失败回落到 daemon 线程；tick job 设置 `max_instances=1 + coalesce=True`，避免 tick 堆积撕裂状态机。
- 对账逻辑：reconcile 比较 wanted 与现有 workers，新增启动、下线停止、配置指纹变化重建。
- 自愈重启：_heal 检测 worker.is_alive，若失败则按 `RT_RESTART_BACKOFF_SEC` 退避，超过 `RT_MAX_RESTART` 后置 failed 并等待人工 restart_worker。

```mermaid
flowchart TD
Start(["RtSupervisor.start"]) --> AcquireLock["获取单实例锁"]
AcquireLock --> LockOK{"是否获得锁?"}
LockOK --> |否| ExitNoLock["本进程不启动守护"]
LockOK --> |是| Reconcile["reconcile() 对账任务集合"]
Reconcile --> StartDriver["_start_driver() 注册tick job"]
StartDriver --> TickLoop["周期tick循环"]
TickLoop --> Heal["_heal() 自愈重启"]
Heal --> TickLoop
```

**图表来源**
- [supervisor.py:117-193](file://core/rt_backup/supervisor.py#L117-L193)
- [supervisor.py:197-235](file://core/rt_backup/supervisor.py#L197-L235)
- [supervisor.py:237-280](file://core/rt_backup/supervisor.py#L237-L280)
- [supervisor.py:334-386](file://core/rt_backup/supervisor.py#L334-L386)
- [supervisor.py:476-521](file://core/rt_backup/supervisor.py#L476-L521)

**章节来源**
- [supervisor.py:117-193](file://core/rt_backup/supervisor.py#L117-L193)
- [supervisor.py:197-235](file://core/rt_backup/supervisor.py#L197-L235)
- [supervisor.py:237-280](file://core/rt_backup/supervisor.py#L237-L280)
- [supervisor.py:334-386](file://core/rt_backup/supervisor.py#L334-L386)
- [supervisor.py:437-474](file://core/rt_backup/supervisor.py#L437-L474)
- [supervisor.py:476-521](file://core/rt_backup/supervisor.py#L476-L521)

### FileRtCapture：文件变更捕获与增量归档
- 职责：把 watcher 产出的 ChangeBatch 粘合到增量归档与恢复点链路；确保 base-full 基准，空包不入账，配额硬线暂停捕获。
- 并发控制：同一时刻只允许一次 capture_increment，其余批次合并为 pending，结束后触发一次补捕。
- 健康与持久化：tick 中计算 health、更新 rt_tasks 行、写入 rt_capture_state；watcher.stats 暴露 impl、events_seen、polls、last_batch_size 等指标。
- 手动触发：alive 时 request_flush，否则同步 poll_once + _handle_batch，保证守护未启动也能立即捕获。

```mermaid
classDiagram
class FileRtCapture {
+int task_id
+string capture_kind
+string rt_mode
+start() bool
+stop(timeout) void
+is_alive() bool
+tick() dict
+trigger_now(reason) dict
+ensure_base(force) RecoveryPoint
-_on_batch(batch) void
-_handle_batch(batch) RecoveryPoint
+health() RtHealth
-_persist_state(health) void
}
class FileChangeWatcher {
+impl_key string
+display_name string
+start() void
+stop(timeout) void
+is_alive() bool
+request_flush(reason) void
+stats() dict
+poll_once(trigger) ChangeBatch
}
class LogRepository {
+disk_usage() dict
+seal(src_path, kind, day, keep_source) dict
+prune(before_ts, protect_paths) int
}
class RecoveryJournal {
+append(task_id, point) RecoveryPoint
+latest(task_id, kind) RecoveryPoint
+prune(task_id, retention_days, repo) int
}
FileRtCapture --> FileChangeWatcher : "管理"
FileRtCapture --> LogRepository : "落盘"
FileRtCapture --> RecoveryJournal : "登记恢复点"
```

**图表来源**
- [file_rt.py:75-122](file://core/rt_backup/file_rt.py#L75-L122)
- [file_rt.py:150-184](file://core/rt_backup/file_rt.py#L150-L184)
- [file_rt.py:209-261](file://core/rt_backup/file_rt.py#L209-L261)
- [file_rt.py:298-340](file://core/rt_backup/file_rt.py#L298-L340)
- [file_rt.py:345-460](file://core/rt_backup/file_rt.py#L345-L460)
- [base.py:36-95](file://core/rt_backup/watchers/base.py#L36-L95)
- [repo.py:138-199](file://core/rt_backup/repo.py#L138-L199)
- [journal.py:55-99](file://core/rt_backup/journal.py#L55-L99)

**章节来源**
- [file_rt.py:75-122](file://core/rt_backup/file_rt.py#L75-L122)
- [file_rt.py:150-184](file://core/rt_backup/file_rt.py#L150-L184)
- [file_rt.py:209-261](file://core/rt_backup/file_rt.py#L209-L261)
- [file_rt.py:298-340](file://core/rt_backup/file_rt.py#L298-L340)
- [file_rt.py:345-460](file://core/rt_backup/file_rt.py#L345-L460)

### DbRtCapture：CDC 日志流与恢复链头
- 职责：启动 CDC daemon，tick 中 seal_ready_segments，将完整日志段登记为 db-log 恢复点；确保存在 db-full 链头。
- 链头定位：优先复用最近成功 full 备份记录，其次尝试自动执行一次真实全量，最后生成仿真占位归档以保证恢复链有头。
- 停滞判定：连续 N 个 tick 无新段且守护存活则降级提示；磁盘超配额暂停封存。
- 位点展示：兼容 MySQL binlog、PostgreSQL WAL LSN、Oracle SCN、达梦 LSN，统一映射到 wal_lsn/wal_end_lsn 列，UI 前缀由 position_kind 决定。

```mermaid
flowchart TD
Start(["DbRtCapture.start"]) --> EnsureBase["ensure_base() 建立db-full链头"]
EnsureBase --> DaemonStart["daemon.start() 启动CDC守护"]
DaemonStart --> TickLoop["tick() 周期驱动"]
TickLoop --> Seal["seal_ready_segments() 封存日志段"]
Seal --> Register["_register_segments() 登记db-log恢复点"]
Register --> Health["health() 计算RPO/滞后/健康灯"]
Health --> TickLoop
```

**图表来源**
- [db_rt.py:131-183](file://core/rt_backup/db_rt.py#L131-L183)
- [db_rt.py:214-289](file://core/rt_backup/db_rt.py#L214-L289)
- [db_rt.py:326-367](file://core/rt_backup/db_rt.py#L326-L367)
- [db_rt.py:445-487](file://core/rt_backup/db_rt.py#L445-L487)
- [db_rt.py:524-579](file://core/rt_backup/db_rt.py#L524-L579)

**章节来源**
- [db_rt.py:131-183](file://core/rt_backup/db_rt.py#L131-L183)
- [db_rt.py:214-289](file://core/rt_backup/db_rt.py#L214-L289)
- [db_rt.py:326-367](file://core/rt_backup/db_rt.py#L326-L367)
- [db_rt.py:445-487](file://core/rt_backup/db_rt.py#L445-L487)
- [db_rt.py:524-579](file://core/rt_backup/db_rt.py#L524-L579)

### Watcher机制：watchdog与polling双模式
- 抽象契约：FileChangeWatcher 规定 on_batch 回调在独立线程调用，poll_once 返回 ChangeBatch，stop 幂等且超时返回。
- 真值路径：无论事件还是定时器，最终都走 poll_once 内部快照 diff，规避 inotify IN_Q_OVERFLOW 与 RDCW 缓冲溢出导致静默漏备。
- PollingWatcher：默认兜底，interval_sec 轮询，适合远程 SSH 源与全平台覆盖。
- WatchdogWatcher：事件驱动，去抖 debounce_sec，强制 flush 上限 interval_sec；inotify 不足或 watchdog 不可用时降级 PollingWatcher，并记录 degrade_reason。

```mermaid
classDiagram
class FileChangeWatcher {
+impl_key string
+display_name string
+required_packages list
+is_available(source_cfg) (bool, str)
+start() void
+stop(timeout) void
+is_alive() bool
+request_flush(reason) void
+stats() dict
+poll_once(trigger) ChangeBatch
#_run() void
#_teardown() void
}
class PollingWatcher {
+impl_key = "polling"
+display_name = "定时轮询"
+_run() void
}
class WatchdogWatcher {
+impl_key = "watchdog"
+display_name = "事件驱动(inotify/RDCW)"
+_on_any_event(event) void
+_debounce_loop() void
+_activate_fallback(reason) void
+is_alive() bool
+stats() dict
}
FileChangeWatcher <|-- PollingWatcher
FileChangeWatcher <|-- WatchdogWatcher
```

**图表来源**
- [base.py:36-95](file://core/rt_backup/watchers/base.py#L36-L95)
- [base.py:108-154](file://core/rt_backup/watchers/base.py#L108-L154)
- [base.py:184-216](file://core/rt_backup/watchers/base.py#L184-L216)
- [polling.py:21-55](file://core/rt_backup/watchers/polling.py#L21-L55)
- [watchdog_watcher.py:72-119](file://core/rt_backup/watchers/watchdog_watcher.py#L72-L119)
- [watchdog_watcher.py:121-147](file://core/rt_backup/watchers/watchdog_watcher.py#L121-L147)
- [watchdog_watcher.py:187-244](file://core/rt_backup/watchers/watchdog_watcher.py#L187-L244)

**章节来源**
- [base.py:36-95](file://core/rt_backup/watchers/base.py#L36-L95)
- [base.py:108-154](file://core/rt_backup/watchers/base.py#L108-L154)
- [base.py:184-216](file://core/rt_backup/watchers/base.py#L184-L216)
- [polling.py:21-55](file://core/rt_backup/watchers/polling.py#L21-L55)
- [watchdog_watcher.py:72-119](file://core/rt_backup/watchers/watchdog_watcher.py#L72-L119)
- [watchdog_watcher.py:121-147](file://core/rt_backup/watchers/watchdog_watcher.py#L121-L147)
- [watchdog_watcher.py:187-244](file://core/rt_backup/watchers/watchdog_watcher.py#L187-L244)

### 任务对账、配置指纹与自愈重启
- 对账：reconcile 从 models.list_rt_tasks(only_enabled=True) 得到 wanted，对比 self.workers，新增启动、下线停止。
- 配置指纹：FileRtCapture.config_fingerprint 包含 engine、interval_sec、rpo_target_sec、retention、consistency、file_set_key；DbRtCapture.config_fingerprint 包含 engine、mode、interval_sec、rpo_target_sec、retention、host/port。指纹变化时 stop 旧 worker 并 spawn 新 worker。
- 自愈：_heal 检查 is_alive，若失败则按 RT_RESTART_BACKOFF_SEC 退避，超过 RT_MAX_RESTART 置 failed 并记录错误，等待人工 restart_worker。

```mermaid
flowchart TD
Reconcile["reconcile()"] --> Wanted["读取enabled任务"]
Wanted --> Compare{"task_id是否在workers中?"}
Compare --> |否| Spawn["_spawn_worker() 启动"]
Compare --> |是| Fingerprint["worker.config_fingerprint()"]
Fingerprint --> Changed{"指纹是否变化?"}
Changed --> |是| StopOld["_stop_worker() 停止旧worker"]
StopOld --> Spawn
Changed --> |否| Next["继续下一个task"]
Spawn --> Next
Next --> Heal["_heal() 自愈重启"]
```

**图表来源**
- [supervisor.py:334-386](file://core/rt_backup/supervisor.py#L334-L386)
- [file_rt.py:139-145](file://core/rt_backup/file_rt.py#L139-L145)
- [db_rt.py:119-126](file://core/rt_backup/db_rt.py#L119-L126)
- [supervisor.py:476-521](file://core/rt_backup/supervisor.py#L476-L521)

**章节来源**
- [supervisor.py:334-386](file://core/rt_backup/supervisor.py#L334-L386)
- [file_rt.py:139-145](file://core/rt_backup/file_rt.py#L139-L145)
- [db_rt.py:119-126](file://core/rt_backup/db_rt.py#L119-L126)
- [supervisor.py:476-521](file://core/rt_backup/supervisor.py#L476-L521)

## 依赖关系分析
- 守护总控依赖 types 中的常量与数据模型，依赖 core.db 与 core.models 读写任务与状态。
- FileRtCapture 依赖 watchers.create_watcher、LogRepository、RecoveryJournal。
- DbRtCapture 依赖 core.cdc.create_daemon、LogRepository、RecoveryJournal。
- Watcher 工厂依赖 config 与 platform 能力探测，动态选择 PollingWatcher 或 WatchdogWatcher。
- 调度器在 SCHEDULER_ENABLED 开启时注册 RT 周期任务，并把外部 APScheduler 传给 RtSupervisor.start。

```mermaid
graph LR
Config["config.py"] --> Types["types.py"]
Types --> Supervisor["supervisor.py"]
Types --> FileWorker["file_rt.py"]
Types --> DbWorker["db_rt.py"]
Supervisor --> FileWorker
Supervisor --> DbWorker
FileWorker --> Watchers["watchers/__init__.py"]
Watchers --> Polling["polling.py"]
Watchers --> Watchdog["watchdog_watcher.py"]
FileWorker --> Repo["repo.py"]
DbWorker --> Repo
FileWorker --> Journal["journal.py"]
DbWorker --> Journal
Scheduler["scheduler.py"] --> Supervisor
```

**图表来源**
- [config.py:149-180](file://config.py#L149-L180)
- [types.py:18-98](file://core/rt_backup/types.py#L18-L98)
- [supervisor.py:37-46](file://core/rt_backup/supervisor.py#L37-L46)
- [file_rt.py:39-58](file://core/rt_backup/file_rt.py#L39-L58)
- [db_rt.py:38-56](file://core/rt_backup/db_rt.py#L38-L56)
- [__init__.py:49-103](file://core/rt_backup/watchers/__init__.py#L49-L103)
- [scheduler.py:1048-1068](file://core/scheduler.py#L1048-L1068)

**章节来源**
- [config.py:149-180](file://config.py#L149-L180)
- [types.py:18-98](file://core/rt_backup/types.py#L18-L98)
- [supervisor.py:37-46](file://core/rt_backup/supervisor.py#L37-L46)
- [file_rt.py:39-58](file://core/rt_backup/file_rt.py#L39-L58)
- [db_rt.py:38-56](file://core/rt_backup/db_rt.py#L38-L56)
- [__init__.py:49-103](file://core/rt_backup/watchers/__init__.py#L49-L103)
- [scheduler.py:1048-1068](file://core/scheduler.py#L1048-L1068)

## 性能与容量特性
- 周期驱动：RT_SUPERVISOR_TICK_SEC 默认 10 秒，reconcile 每 6 个 tick 执行一次，降低 DB 查询压力。
- 文件扫描：LogRepository.disk_usage 限制最大条目数防止极端目录卡死主循环；FileChangeWatcher.poll_once 复用 FileBackupEngine 扫描与 diff，避免重复造轮子。
- 事件去抖：WatchdogWatcher 使用 debounce_sec 与 force_interval_sec，事件风暴下只在静默后触发一次，减少 IO 抖动。
- 配额守护：RT_DISK_QUOTA_GB 默认 200GB，80% 告警、100% 暂停封存；FileRtCapture 与 DbRtCapture 均据此降级。
- 原子写：LogRepository 使用临时文件 + os.replace，避免 Windows 防病毒/索引器锁文件问题。
- Bundle 聚合：RT_UPLOAD_BATCH_MB 默认 64MB，缓解对象存储写放大。

**章节来源**
- [config.py:149-180](file://config.py#L149-L180)
- [supervisor.py:237-280](file://core/rt_backup/supervisor.py#L237-L280)
- [repo.py:308-336](file://core/rt_backup/repo.py#L308-L336)
- [base.py:108-154](file://core/rt_backup/watchers/base.py#L108-L154)
- [watchdog_watcher.py:205-244](file://core/rt_backup/watchers/watchdog_watcher.py#L205-L244)
- [repo.py:92-117](file://core/rt_backup/repo.py#L92-L117)
- [repo.py:231-305](file://core/rt_backup/repo.py#L231-L305)

## 故障恢复与自愈策略
- 单实例锁：RT_LOCK_FILE 与 RT_LOCK_STALE_SEC 保证多进程部署下仅一个守护，陈旧锁可被清理并重新抢占。
- 守护线程回落：APScheduler 不可用时回落到 daemon 线程，保证守护能力不依赖可选依赖。
- Worker 自愈：_heal 按 RT_RESTART_BACKOFF_SEC 退避重启，超过 RT_MAX_RESTART 后置 failed 并记录错误，等待人工复位。
- Watcher 降级：WatchdogWatcher 观察者异常时自动切换到 PollingWatcher，degrade_reason 写入 UI。
- CDC 降级：DbRtCapture 真实守护启动失败时降级到 SimulatedCDCDaemon，保证链路不中断。
- 恢复链校验：RecoveryJournal.validate_chain 检查链头、parent 连续性、DB 位点连续性、产物存在性与 checksum。

```mermaid
stateDiagram-v2
[*] --> Stopped
Stopped --> Starting : "start()"
Starting --> Running : "daemon.is_alive()"
Running --> Degraded : "quota_over / stall / watcher_degrade"
Running --> Failed : "daemon crash / max restart exceeded"
Degraded --> Running : "recover"
Degraded --> Failed : "persistent failure"
Failed --> Stopped : "manual reset"
```

**图表来源**
- [supervisor.py:117-193](file://core/rt_backup/supervisor.py#L117-L193)
- [supervisor.py:237-280](file://core/rt_backup/supervisor.py#L237-L280)
- [supervisor.py:476-521](file://core/rt_backup/supervisor.py#L476-L521)
- [watchdog_watcher.py:174-185](file://core/rt_backup/watchers/watchdog_watcher.py#L174-L185)
- [db_rt.py:155-172](file://core/rt_backup/db_rt.py#L155-L172)
- [journal.py:183-228](file://core/rt_backup/journal.py#L183-L228)

**章节来源**
- [supervisor.py:117-193](file://core/rt_backup/supervisor.py#L117-L193)
- [supervisor.py:237-280](file://core/rt_backup/supervisor.py#L237-L280)
- [supervisor.py:476-521](file://core/rt_backup/supervisor.py#L476-L521)
- [watchdog_watcher.py:174-185](file://core/rt_backup/watchers/watchdog_watcher.py#L174-L185)
- [db_rt.py:155-172](file://core/rt_backup/db_rt.py#L155-L172)
- [journal.py:183-228](file://core/rt_backup/journal.py#L183-L228)

## 监控指标定义
- 守护状态：running、enabled、has_lock、lock_file、started_at、last_tick_at、tick_count、tick_interval_sec、driver、worker_count、breach_count、last_error。
- Worker 健康：daemon_status、degrade_reason、watcher_impl、lag_sec、rpo_actual_sec、rpo_target_sec、last_rp_at、last_capture_at、restart_count、consecutive_fail、rp_count_today、bytes_today、last_error、last_heartbeat_at。
- Watcher 统计：impl、display_name、events_seen、polls、last_poll_at、last_batch_size、degrade_reason、last_error、alive、source_root。
- 仓库用量：bytes、human、files、quota_gb、used_percent、level、over_soft、over_hard。
- 恢复点：id、task_id、rp_kind、pit_at、size_bytes、checksum、object_key、is_simulated、message、expires_at。

**章节来源**
- [supervisor.py:525-550](file://core/rt_backup/supervisor.py#L525-L550)
- [types.py:303-357](file://core/rt_backup/types.py#L303-L357)
- [base.py:230-243](file://core/rt_backup/watchers/base.py#L230-L243)
- [repo.py:308-336](file://core/rt_backup/repo.py#L308-L336)
- [types.py:226-300](file://core/rt_backup/types.py#L226-L300)

## 排障指南
- 守护未启动：检查 RT_BACKUP_ENABLED、RT_LOCK_FILE 权限、RT_LOCK_STALE_SEC 是否过长导致陈旧锁未被清理。
- Watcher 降级：查看 watcher.degrade_reason，确认是否为远程源、watchdog 未安装、inotify 不足或源目录不存在。
- CDC 停滞：检查 DbRtCapture.stall_ticks 与 daemon.lag_seconds，确认源库是否有写入或日志是否轮转。
- 配额超限：查看 LogRepository.disk_usage 的 over_soft/over_hard，调整 RT_DISK_QUOTA_GB 或清理过期恢复点。
- 恢复链断裂：使用 RecoveryJournal.validate_chain 检查链头、parent 连续性、DB 位点连续性、产物存在性与 checksum。

**章节来源**
- [supervisor.py:117-193](file://core/rt_backup/supervisor.py#L117-L193)
- [watchdog_watcher.py:80-105](file://core/rt_backup/watchers/watchdog_watcher.py#L80-L105)
- [db_rt.py:245-259](file://core/rt_backup/db_rt.py#L245-L259)
- [repo.py:308-336](file://core/rt_backup/repo.py#L308-L336)
- [journal.py:183-228](file://core/rt_backup/journal.py#L183-L228)

## 结论
RT Backup 通过 RtSupervisor 的单实例守护、周期驱动与自愈重启，结合 FileRtCapture 与 DbRtCapture 两类 worker，实现了文件与数据库的持续保护。Watcher 层以 watch 与 polling 双模式适配不同环境，并以快照 diff 作为最终真值，从根本上规避事件丢失风险。LogRepository 与 RecoveryJournal 提供可靠的本地 Tier1 落盘与恢复点索引，配合配额守护与链校验，形成完整的 PITR 能力。监控指标与健康灯为运维提供直观的可观测性，便于快速定位与恢复。