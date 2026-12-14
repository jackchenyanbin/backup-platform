# PostgreSQL引擎实现

<cite>
**本文引用的文件**   
- [postgresql.py](file://core/engines/postgresql.py)
- [base.py](file://core/engines/base.py)
- [pg_wal.py](file://core/cdc/pg_wal.py)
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
7. [性能与容量调优](#性能与容量调优)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本文面向PostgreSQL备份引擎的技术文档，聚焦以下目标：
- 说明逻辑备份（pg_dump）与物理备份（pg_basebackup）的实现差异、产物形态与适用场景。
- 解释WAL日志捕获机制与PITR时间点恢复能力。
- 说明并发备份选项、自定义格式备份、流式备份等高级功能在代码中的体现。
- 梳理与PostgreSQL版本兼容性考虑和权限要求。
- 给出备份性能调优、连接池配置、内存使用优化等最佳实践。
- 提供故障排查指南与常见问题解决方案。

## 项目结构
本项目中PostgreSQL相关实现主要分布在以下模块：
- 备份引擎：`core/engines/postgresql.py`
- 引擎抽象基类与通用能力：`core/engines/base.py`
- WAL流式捕获守护：`core/cdc/pg_wal.py`
- 全局配置与实时CDC开关：`config.py`
- 任务调度与CDC基线记录：`core/scheduler.py`

```mermaid
graph TB
subgraph "备份引擎层"
PGEngine["PostgreSQLEngine<br/>逻辑/物理备份"]
BaseEngine["BackupEngine<br/>通用重试/压缩/远程回退"]
end
subgraph "CDC层"
PGWAL["PostgresWALDaemon<br/>pg_receivewal 流式接收"]
end
subgraph "调度与配置"
Scheduler["Scheduler<br/>任务执行/CDC基线"]
Config["Config<br/>RT_PG_CREATE_SLOT/带宽/重试"]
end
PGEngine --> BaseEngine
PGEngine --> Scheduler
PGWAL --> Scheduler
Scheduler --> Config
PGEngine --> Config
PGWAL --> Config
```

**图表来源**
- [postgresql.py:27-57](file://core/engines/postgresql.py#L27-L57)
- [base.py:120-143](file://core/engines/base.py#L120-L143)
- [pg_wal.py:76-108](file://core/cdc/pg_wal.py#L76-L108)
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)
- [config.py:162-171](file://config.py#L162-L171)

**章节来源**
- [postgresql.py:1-57](file://core/engines/postgresql.py#L1-L57)
- [base.py:120-143](file://core/engines/base.py#L120-L143)
- [pg_wal.py:1-41](file://core/cdc/pg_wal.py#L1-L41)
- [config.py:141-171](file://config.py#L141-L171)
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)

## 核心组件
- PostgreSQLEngine：封装pg_dump/pg_restore/psql/pg_basebackup，负责逻辑备份、物理备份、恢复、校验与数据库列举。
- BackupEngine：提供客户端探测、网络重试、命令执行、压缩管道、远程优先回退策略、跨主机恢复等通用能力。
- PostgresWALDaemon：基于pg_receivewal持续拉取WAL段，支持复制槽、LSN位点查询、封存归档与延迟估算。
- 调度器：执行备份任务，成功后自动抓取CDC基线（PG WAL LSN），并触发存储上传与保留策略。
- 配置：控制实时CDC开关、复制槽创建、封间隔、RPO目标、重试次数与延迟等。

**章节来源**
- [postgresql.py:27-57](file://core/engines/postgresql.py#L27-L57)
- [base.py:120-143](file://core/engines/base.py#L120-L143)
- [pg_wal.py:76-108](file://core/cdc/pg_wal.py#L76-L108)
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)
- [config.py:162-171](file://config.py#L162-L171)

## 架构总览
PostgreSQL备份引擎采用“引擎+CDC”的双通道设计：
- 逻辑备份通道：通过pg_dump导出为纯文本SQL或自定义格式.dump；恢复侧用psql或pg_restore。
- 物理备份通道：通过pg_basebackup拷贝数据目录；恢复侧直接替换数据目录或使用工具准备后启动。
- CDC通道：通过pg_receivewal持续接收WAL段，结合复制槽保证不丢日志，用于PITR。

```mermaid
sequenceDiagram
participant User as "用户/调度器"
participant Engine as "PostgreSQLEngine"
participant Tool as "pg_dump/pg_basebackup"
participant WAL as "PostgresWALDaemon"
participant Store as "本地/远端存储"
User->>Engine : 发起备份(逻辑/物理)
Engine->>Tool : 执行 pg_dump / pg_basebackup
Tool-->>Engine : 返回备份产物(.sql/.dump/目录)
Engine->>Store : 计算大小/校验和并上传
Note over Engine,Store : 备份成功
User->>WAL : 启动WAL流式接收
WAL->>WAL : pg_receivewal 拉取WAL段
WAL-->>User : 定期封存已完成的WAL段
Note over WAL : 可用于PITR时间点恢复
```

**图表来源**
- [postgresql.py:38-82](file://core/engines/postgresql.py#L38-L82)
- [pg_wal.py:191-236](file://core/cdc/pg_wal.py#L191-L236)
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)

## 详细组件分析

### PostgreSQLEngine：逻辑备份与物理备份
- 逻辑备份（pg_dump）
  - 输出格式：根据compress参数选择-Fp纯文本.sql或-Fc自定义格式.dump。
  - 增量/差异语义：逻辑备份无真正增量，incremental/differential会回退为full并在message中提示改用WAL归档+物理备份。
  - 远程优先：优先SSH远端执行pg_dump，失败回退本机。
  - 恢复：.dump走pg_restore，.sql走psql；先确保目标库存在且干净（DROP+CREATE）。
- 物理备份（pg_basebackup）
  - 默认使用-Ft -z生成tar.gz压缩包，checkpoint=fast，no-password。
  - 远程优先：优先SSH远端执行pg_basebackup，再SFTP拉回本地落盘。
  - 额外参数：支持extra_options中pg_basebackup_extra_args扩展参数。

```mermaid
flowchart TD
Start(["进入 backup()"]) --> Mode{"backup_mode"}
Mode --> |PHYSICAL| Phys["调用 _try_remote_then_local(_backup_physical_remote, _backup_physical)"]
Mode --> |LOGICAL| Log["调用 _try_remote_then_local(_backup_logical_remote, _backup_logical_local)"]
Phys --> RemotePhys{"远端可用?"}
RemotePhys --> |是| ExecRemotePhys["远端 pg_basebackup -Ft -z"]
RemotePhys --> |否| LocalPhys["本机 pg_basebackup -Ft -z"]
Log --> RemoteLog{"远端可用?"}
RemoteLog --> |是| ExecRemoteLog["远端 pg_dump -Fc/-Fp"]
RemoteLog --> |否| LocalLog["本机 pg_dump -Fc/-Fp"]
ExecRemotePhys --> Pull["SFTP拉回 tar[.gz] 并计算 size/sha256"]
ExecRemoteLog --> WriteDump["落盘 .dump/.sql 并计算 checksum"]
LocalPhys --> Done["返回 BackupResult"]
LocalLog --> Done
Pull --> Done
WriteDump --> Done
```

**图表来源**
- [postgresql.py:38-82](file://core/engines/postgresql.py#L38-L82)
- [postgresql.py:126-223](file://core/engines/postgresql.py#L126-L223)

**章节来源**
- [postgresql.py:38-82](file://core/engines/postgresql.py#L38-L82)
- [postgresql.py:126-223](file://core/engines/postgresql.py#L126-L223)
- [postgresql.py:279-403](file://core/engines/postgresql.py#L279-L403)

### PostgresWALDaemon：WAL日志捕获与PITR
- 流式接收：通过pg_receivewal将WAL段写入live目录，已完成段名为24位十六进制，未完成带.partial后缀。
- 复制槽：可选创建物理复制槽（RT_PG_CREATE_SLOT=true），避免源库回收未消费WAL导致缺口。
- 位点查询：优先psycopg2驱动查询pg_current_wal_lsn()，失败回落psql命令行。
- 封存策略：仅封存完整WAL段，.partial绝不封存；按段名推导起止LSN，更新position。
- 延迟估算：以源端LSN与已接收LSN差值换算成秒级估计。

```mermaid
classDiagram
class PostgresWALDaemon {
+DEFAULT_PORT : int
+DEFAULT_USER : str
+DEFAULT_DB : str
+RECEIVE_CLIENT_CANDIDATES : Tuple
+QUERY_CLIENT_CANDIDATES : Tuple
+PASSWORD_ENV : Tuple
+POSITION_KIND : str
+POSITION_LABEL : str
+SLOT_PREFIX : str
+CURRENT_LSN_SQL : Tuple
+start() bool
+_receive_cmd() str[]
+seal_ready_segments(force) list
+source_position() dict
+lag_seconds() int
+stop(timeout) void
}
```

**图表来源**
- [pg_wal.py:76-108](file://core/cdc/pg_wal.py#L76-L108)
- [pg_wal.py:191-236](file://core/cdc/pg_wal.py#L191-L236)
- [pg_wal.py:289-344](file://core/cdc/pg_wal.py#L289-L344)
- [pg_wal.py:373-458](file://core/cdc/pg_wal.py#L373-L458)

**章节来源**
- [pg_wal.py:1-41](file://core/cdc/pg_wal.py#L1-L41)
- [pg_wal.py:76-108](file://core/cdc/pg_wal.py#L76-L108)
- [pg_wal.py:191-236](file://core/cdc/pg_wal.py#L191-L236)
- [pg_wal.py:289-344](file://core/cdc/pg_wal.py#L289-L344)
- [pg_wal.py:373-458](file://core/cdc/pg_wal.py#L373-L458)

### 调度与CDC基线
- 备份成功后，调度器尝试抓取CDC基线：MySQL记录binlog_file/pos，PostgreSQL记录wal_lsn。
- 该基线用于后续PITR时间轴展示与恢复选点。

```mermaid
sequenceDiagram
participant Scheduler as "Scheduler"
participant Engine as "PostgreSQLEngine"
participant Extras as "restore_extras"
participant Models as "models"
Scheduler->>Engine : 执行备份
Engine-->>Scheduler : BackupResult(success=True)
Scheduler->>Extras : capture_pg_cdc(task, pwd)
Extras-->>Scheduler : {lsn}
Scheduler->>Models : update_record_cdc(rec_id, wal_lsn=lsn)
```

**图表来源**
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)

**章节来源**
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)

## 依赖关系分析
- PostgreSQLEngine依赖：
  - 外部工具：pg_dump、pg_restore、psql、pg_basebackup。
  - 通用能力：BackupEngine提供的重试、远程优先、压缩、命令执行等。
- PostgresWALDaemon依赖：
  - 外部工具：pg_receivewal（必需）、psql（可选回退）。
  - 可选依赖：psycopg2（精确LSN探测）。
- 调度器依赖：
  - restore_extras.capture_pg_cdc用于抓取WAL LSN。
  - models.update_record_cdc持久化CDC基线。

```mermaid
graph LR
PGEngine["PostgreSQLEngine"] --> Base["BackupEngine"]
PGEngine --> Tools["pg_dump/pg_restore/psql/pg_basebackup"]
PGWAL["PostgresWALDaemon"] --> PgRecv["pg_receivewal"]
PGWAL --> PSQL["psql(可选)"]
PGWAL --> Psycopg2["psycopg2(可选)"]
Scheduler["Scheduler"] --> Extras["restore_extras"]
Extras --> PGWAL
```

**图表来源**
- [postgresql.py:27-35](file://core/engines/postgresql.py#L27-L35)
- [pg_wal.py:76-108](file://core/cdc/pg_wal.py#L76-L108)
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)

**章节来源**
- [postgresql.py:27-35](file://core/engines/postgresql.py#L27-L35)
- [pg_wal.py:76-108](file://core/cdc/pg_wal.py#L76-L108)
- [scheduler.py:343-357](file://core/scheduler.py#L343-L357)

## 性能与容量调优
- 备份模式选择
  - 逻辑备份（pg_dump）：适合跨版本迁移、对象级恢复、细粒度恢复；对源库有锁与扫描开销。
  - 物理备份（pg_basebackup）：恢复速度快、一致性高；需与源环境兼容，适合整机恢复与PITR基础。
- 压缩与I/O
  - 逻辑备份：-Fc自带压缩；-Fp纯文本不压缩。可通过extra_options追加pg_dump参数。
  - 物理备份：-Ft -z生成tar.gz；可通过pg_basebackup_extra_args追加参数。
  - 通用压缩：BaseEngine支持zstd/gzip管道压缩与限速（pv），可结合bandwidth_limit限制KB/s。
- 并发与吞吐
  - pg_dump支持-j并行导出（可通过extra_options传入）；注意目标磁盘与CPU压力。
  - pg_basebackup的-w/--write-partial等参数可通过pg_basebackup_extra_args调整。
- 连接与认证
  - 密码通过环境变量注入（PGPASSWORD/DB_BACKUP_PASSWORD），不出现在命令行。
  - 建议为备份账号授予最小必要权限（如replication角色用于WAL）。
- 内存与资源
  - pg_dump/j参数会增加内存占用；根据实例规格调整-j与work_mem。
  - pg_basebackup会读取数据目录，注意磁盘IO与缓存命中率。
- 实时CDC
  - RT_PG_CREATE_SLOT=true可防止WAL被回收导致缺口；但可能增加源库堆积风险，需监控slot lag。
  - RT_DB_SEAL_INTERVAL_SEC控制WAL段封存间隔，影响RPO与磁盘占用。

**章节来源**
- [postgresql.py:160-168](file://core/engines/postgresql.py#L160-L168)
- [postgresql.py:569-591](file://core/engines/postgresql.py#L569-L591)
- [base.py:169-290](file://core/engines/base.py#L169-L290)
- [config.py:162-171](file://config.py#L162-L171)

## 故障排查指南
- 客户端缺失
  - 现象：preflight或check_client失败，提示缺少pg_dump/pg_restore/psql/pg_basebackup/pg_receivewal。
  - 处理：安装对应客户端并确保PATH；或通过SSH纳管数据库服务器执行。
- 认证失败
  - 现象：pg_dump/pg_basebackup报认证错误。
  - 处理：检查PG_HBA配置与账号权限；确认PGPASSWORD正确注入；必要时授予replication角色。
- 物理备份产物无效
  - 现象：verify_record报base backup结构无效或缺少PG_VERSION。
  - 处理：检查pg_basebackup是否成功完成；确认tar解压路径；若使用backup_manifest，确保pg_verifybackup可用。
- 逻辑备份头无效
  - 现象：verify_record报invalid dump header。
  - 处理：确认备份文件是否为.pg自定义格式（PGDMP头）或纯文本SQL头。
- WAL缺口与复制槽
  - 现象：WAL缺失导致PITR不可用。
  - 处理：开启RT_PG_CREATE_SLOT=true；监控slot lag；必要时清理过期slot或扩容磁盘。
- 远程执行失败
  - 现象：远程pg_dump/pg_basebackup失败，回退本机仍失败。
  - 处理：检查SSH连通性、远端工具可用性、网络重试配置（BACKUP_RETRY_MAX/DELAY）。

**章节来源**
- [postgresql.py:405-496](file://core/engines/postgresql.py#L405-L496)
- [pg_wal.py:262-284](file://core/cdc/pg_wal.py#L262-L284)
- [base.py:310-314](file://core/engines/base.py#L310-L314)
- [base.py:628-681](file://core/engines/base.py#L628-L681)

## 结论
PostgreSQL备份引擎在本项目中实现了逻辑备份与物理备份双通道，并通过WAL流式捕获提供PITR能力。逻辑备份适合灵活恢复与跨版本迁移，物理备份适合快速恢复与一致性保障；两者配合CDC可实现从全量到时间点的完整保护链。通过远程优先、重试、压缩与限速等通用能力，系统在稳定性与性能之间取得平衡。生产部署建议：
- 明确RTO/RPO目标，选择合适的备份模式与CDC策略。
- 合理配置复制槽与WAL留存，避免缺口与磁盘耗尽。
- 使用自定义格式.dump与物理备份组合，兼顾恢复灵活性与速度。
- 监控pg_dump并行度、pg_basebackup吞吐与WAL lag，动态调优资源与参数。