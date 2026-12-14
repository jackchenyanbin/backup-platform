# CDC捕获引擎

<cite>
**本文引用的文件**   
- [core/cdc/base.py](file://core/cdc/base.py)
- [core/cdc/mysql_binlog.py](file://core/cdc/mysql_binlog.py)
- [core/cdc/pg_wal.py](file://core/cdc/pg_wal.py)
- [core/cdc/polling_base.py](file://core/cdc/polling_base.py)
- [core/cdc/dameng_logmnr.py](file://core/cdc/dameng_logmnr.py)
- [core/cdc/kingbase_wal.py](file://core/cdc/kingbase_wal.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与配置](#性能与配置)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本技术文档面向 Change Data Capture（CDC）捕获引擎，聚焦以下目标：
- 解释 CDC 的核心概念与实现原理，包括 MySQL binlog、PostgreSQL WAL、Oracle LogMiner、达梦 DM_LOGMNR 与 Kingbase WAL 的差异化处理。
- 说明 MySQL binlog 捕获器的连接建立、事件落盘、位点跟踪与断点续传机制。
- 说明 PostgreSQL WAL 捕获器的工作流程，包括流复制、复制槽、日志归档与事务一致性保证。
- 说明 Oracle LogMiner 与达梦 DM_LOGMNR 的拉取式实现逻辑，以及 Kingbase WAL 对 PG 实现的复用策略。
- 给出 CDC 配置参数、性能优化建议与故障排查指南。
- 提供数据流图，展示从源数据库到增量数据的完整链路。

## 项目结构
CDC 相关代码集中在 `core/cdc` 目录下，采用“抽象基类 + 引擎实现”的分层组织方式：
- `base.py`：定义所有 CDC 守护的通用生命周期、子进程管理、段封存、位点持久化等基础能力。
- `mysql_binlog.py`：MySQL/MariaDB binlog 流式捕获实现。
- `pg_wal.py`：PostgreSQL WAL 流式接收实现，并作为 Kingbase 等 PG 协议兼容库的复用基类。
- `polling_base.py`：拉取式 CDC 抽象层，统一 Oracle LogMiner 与达梦 DM_LOGMNR 的生命周期、抽取、落盘与位点语义。
- `dameng_logmnr.py`：达梦 DM_LOGMNR 拉取式实现，基于 PollingLogMinerDaemon。
- `kingbase_wal.py`：KingbaseES WAL 流式接收实现，继承 PostgresWALDaemon 并通过钩子覆盖引擎差异。

```mermaid
graph TB
subgraph "CDC 捕获引擎"
Base["CDCDaemon<br/>通用守护基类"]
MySQL["MySQLBinlogDaemon<br/>binlog 流式捕获"]
PG["PostgresWALDaemon<br/>WAL 流式接收"]
Polling["PollingLogMinerDaemon<br/>拉取式抽象层"]
Dameng["DamengLogMnrDaemon<br/>DM_LOGMNR 拉取式"]
Kingbase["KingbaseWALDaemon<br/>KingbaseES WAL 流式接收"]
end
Base --> MySQL
Base --> PG
Base --> Polling
Polling --> Dameng
PG --> Kingbase
```

**图表来源**
- [core/cdc/base.py:40-212](file://core/cdc/base.py#L40-L212)
- [core/cdc/mysql_binlog.py:51-130](file://core/cdc/mysql_binlog.py#L51-L130)
- [core/cdc/pg_wal.py:76-215](file://core/cdc/pg_wal.py#L76-L215)
- [core/cdc/polling_base.py:66-191](file://core/cdc/polling_base.py#L66-L191)
- [core/cdc/dameng_logmnr.py:97-149](file://core/cdc/dameng_logmnr.py#L97-L149)
- [core/cdc/kingbase_wal.py:104-171](file://core/cdc/kingbase_wal.py#L104-L171)

**章节来源**
- [core/cdc/base.py:1-212](file://core/cdc/base.py#L1-L212)
- [core/cdc/mysql_binlog.py:1-130](file://core/cdc/mysql_binlog.py#L1-L130)
- [core/cdc/pg_wal.py:1-215](file://core/cdc/pg_wal.py#L1-L215)
- [core/cdc/polling_base.py:1-191](file://core/cdc/polling_base.py#L1-L191)
- [core/cdc/dameng_logmnr.py:1-149](file://core/cdc/dameng_logmnr.py#L1-L149)
- [core/cdc/kingbase_wal.py:1-171](file://core/cdc/kingbase_wal.py#L1-L171)

## 核心组件
CDC 捕获引擎由以下核心组件构成：
- CDCDaemon：通用守护基类，负责子进程管理、存活检查、周期驱动 tick、段封存 seal_ready_segments、位点 current_position/source_position/lag_seconds、状态持久化 state/resume_from、错误输出读取等。
- MySQLBinlogDaemon：MySQL/MariaDB binlog 流式捕获守护，使用 mysqlbinlog --read-from-remote-server --raw --stop-never 持续拉流，按 binlog 文件名推导起止位点，支持 FLUSH BINARY LOGS 促进轮转。
- PostgresWALDaemon：PostgreSQL WAL 流式接收守护，使用 pg_receivewal 以流复制协议接收 WAL 段，支持复制槽创建、LSN 查询增强、.partial 完整性保护。
- PollingLogMinerDaemon：拉取式 CDC 抽象层，统一 Oracle LogMiner 与达梦 DM_LOGMNR 的生命周期、tick 骨架、.jsonl 段命名与原子写、位点统一 wal_lsn/wal_end_lsn、单轮抽取上限与重连策略。
- DamengLogMnrDaemon：达梦 DM_LOGMNR 拉取式实现，复用 PollingLogMinerDaemon，通过 dmPython 驱动连接，挂载归档日志、启动挖掘会话、读取 V$LOGMNR_CONTENTS。
- KingbaseWALDaemon：KingbaseES WAL 流式接收守护，继承 PostgresWALDaemon，通过 T06 钩子化重构覆盖默认端口、用户、库名、客户端候选、SQL 客户端候选、密码环境变量、当前 LSN SQL、Python 驱动候选。

**章节来源**
- [core/cdc/base.py:40-415](file://core/cdc/base.py#L40-L415)
- [core/cdc/mysql_binlog.py:51-264](file://core/cdc/mysql_binlog.py#L51-L264)
- [core/cdc/pg_wal.py:76-483](file://core/cdc/pg_wal.py#L76-L483)
- [core/cdc/polling_base.py:66-592](file://core/cdc/polling_base.py#L66-L592)
- [core/cdc/dameng_logmnr.py:97-385](file://core/cdc/dameng_logmnr.py#L97-L385)
- [core/cdc/kingbase_wal.py:104-172](file://core/cdc/kingbase_wal.py#L104-L172)

## 架构总览
CDC 捕获引擎的整体架构分为三层：
- 抽象层：CDCDaemon 提供通用守护能力；PollingLogMinerDaemon 提供拉取式 CDC 的统一骨架。
- 引擎实现层：MySQLBinlogDaemon、PostgresWALDaemon、DamengLogMnrDaemon、KingbaseWALDaemon 分别实现不同数据库的日志捕获逻辑。
- 存储与仓库层：通过 repo.live_dir() 写入 live 目录，repo.seal() 将完整段移动到 sealed/<day>/，并由 RecoveryJournal.append(rp_kind='db-log') 入恢复日志。

```mermaid
sequenceDiagram
participant Source as "源数据库"
participant Daemon as "CDC守护(具体引擎)"
participant Repo as "日志仓库(LogRepository)"
participant Journal as "恢复日志(RecoveryJournal)"
Source-->>Daemon : "binlog/WAL/归档日志"
Daemon->>Repo : "live_dir() 写入原始段或.jsonl段"
Repo-->>Daemon : "段路径"
Daemon->>Repo : "seal(path, kind='db-log')"
Repo-->>Journal : "append(rp_kind='db-log')"
Daemon-->>Daemon : "更新position/segments_sealed/bytes_sealed"
```

**图表来源**
- [core/cdc/base.py:5-20](file://core/cdc/base.py#L5-L20)
- [core/cdc/base.py:217-279](file://core/cdc/base.py#L217-L279)
- [core/cdc/polling_base.py:473-545](file://core/cdc/polling_base.py#L473-L545)

## 详细组件分析

### MySQL binlog 捕获器
MySQLBinlogDaemon 使用 mysqlbinlog 客户端以流式模式持续拉取 binlog，原样落盘到 live 目录。其关键特性包括：
- 连接建立：通过 _popen 启动 mysqlbinlog --read-from-remote-server --raw --stop-never，密码通过 MYSQL_PWD 环境变量传递，避免命令行明文。
- 事件解析：不直接解析事件，而是依赖 mysqlbinlog 的原样落盘，段完整性由 binlog 轮转天然保证。
- 位点跟踪：通过 source_position 查询 SHOW MASTER STATUS 获取最新 binlog 文件名与位置；_position_for_segment 根据文件名推导起止位点，并推进 binlog_file/binlog_pos。
- 断点续传：start 时从 repo.load_state 恢复 position，若未获取起始文件名则降级；resume_from 从持久化状态恢复位点。
- 轮转促进：tick 中若 live 下只有一个长时间不增长的段，且 RT_DB_FLUSH_LOGS 开启，则执行 FLUSH BINARY LOGS 促使轮转，从而让非最后一个文件判定为完整，稳定 RPO。

```mermaid
flowchart TD
Start(["启动 MySQLBinlogDaemon"]) --> LoadState["加载持久化状态"]
LoadState --> Resume["恢复位点 resume_from"]
Resume --> CheckStartFile{"是否已有起始 binlog 文件?"}
CheckStartFile --> |否| QueryMaster["source_position 查询 SHOW MASTER STATUS"]
QueryMaster --> SetStartFile["设置 binlog_file/binlog_pos"]
CheckStartFile --> |是| BuildCmd["构建 mysqlbinlog 命令"]
SetStartFile --> BuildCmd
BuildCmd --> Popen["_popen 启动子进程"]
Popen --> Running["运行中: 落盘 binlog 段到 live/"]
Running --> Tick["tick: 封存完整段 + 可能 FLUSH BINARY LOGS"]
Tick --> Seal["seal_ready_segments: 非最后文件或停滞可封存"]
Seal --> UpdatePos["_position_for_segment 更新位点"]
UpdatePos --> SaveState["保存状态 save_state"]
```

**图表来源**
- [core/cdc/mysql_binlog.py:85-130](file://core/cdc/mysql_binlog.py#L85-L130)
- [core/cdc/mysql_binlog.py:142-188](file://core/cdc/mysql_binlog.py#L142-L188)
- [core/cdc/mysql_binlog.py:221-257](file://core/cdc/mysql_binlog.py#L221-L257)

**章节来源**
- [core/cdc/mysql_binlog.py:51-264](file://core/cdc/mysql_binlog.py#L51-L264)

### PostgreSQL WAL 捕获器
PostgresWALDaemon 使用 pg_receivewal 以流复制协议持续接收 WAL 段，落盘到 live 目录。其关键特性包括：
- 流复制与复制槽：可选 RT_PG_CREATE_SLOT=true 时先创建物理复制槽，防止源库在客户端断开期间回收尚未接收的 WAL，减少 WAL 缺口风险。
- 日志归档与完整性：WAL 段固定 16MB，接收中的段带 .partial 后缀，完成后自动去掉后缀；seal_ready_segments 只封存 24 位十六进制命名的完成段，绝不封存 .partial。
- 位点查询增强：优先使用 psycopg2 驱动查询 SELECT pg_current_wal_lsn()，缺失时回落 psql 命令行；CURRENT_LSN_SQL 支持回退语句序列。
- 事务一致性保证：WAL 段的天然完整性判据确保封存的段可参与恢复，半截 WAL 不入 journal，避免假可用性。
- 位点推导：_name_to_lsn 将 WAL 段名转换为起始 LSN，_shift_lsn 计算结束 LSN，lag_seconds 用字节差换算成秒估算落后程度。

```mermaid
sequenceDiagram
participant PG as "PostgreSQL 源库"
participant Daemon as "PostgresWALDaemon"
participant Client as "pg_receivewal"
participant Repo as "日志仓库"
Note over Daemon : "可选 : 创建复制槽"
Daemon->>Client : "启动流复制接收"
Client-->>Repo : "WAL 段(.partial -> 完成)"
Repo-->>Daemon : "seal_ready_segments 过滤 .partial"
Daemon->>Repo : "seal(完成段, kind='db-log')"
Daemon->>PG : "source_position 查询 LSN"
PG-->>Daemon : "当前 LSN"
Daemon->>Daemon : "_position_for_segment 推导起止 LSN"
```

**图表来源**
- [core/cdc/pg_wal.py:191-215](file://core/cdc/pg_wal.py#L191-L215)
- [core/cdc/pg_wal.py:289-331](file://core/cdc/pg_wal.py#L289-L331)
- [core/cdc/pg_wal.py:333-368](file://core/cdc/pg_wal.py#L333-L368)
- [core/cdc/pg_wal.py:373-437](file://core/cdc/pg_wal.py#L373-L437)

**章节来源**
- [core/cdc/pg_wal.py:76-483](file://core/cdc/pg_wal.py#L76-L483)

### Oracle LogMiner 与达梦 DM_LOGMNR
Oracle LogMiner 与达梦 DM_LOGMNR 均采用拉取式（pull）CDC 模式，由 PollingLogMinerDaemon 提供统一骨架，子类只需实现驱动导入、连接、源端预检、位点查询与变更抽取五个抽象钩子。

- PollingLogMinerDaemon：
  - 生命周期：start 建立连接、预检源端、确定起始位点；tick 执行一轮抽取；stop 强制封存残留段并关闭连接。
  - 位点统一：wal_lsn/wal_end_lsn 两列承载位点，position_kind 区分 scn/dm_lsn。
  - 落盘：.jsonl 段命名 engine_key_seq_from_to.jsonl，首行为元信息头，超过 MAX_SEGMENT_BYTES 截断，余量留给下一轮。
  - 重连策略：每 N 轮重连一次 LogMiner 会话，释放资源。
  - 安全：段文件保留 SQL_REDO 原文，但日志输出严禁打印 SQL_REDO。

- DamengLogMnrDaemon：
  - 驱动：dmPython（非 PyPI），缺失时降级为仿真日志流，绝不抛异常。
  - 预检：校验归档模式 ARCH_MODE、逻辑日志 RLOG_APPEND_LOGIC、V$LOGMNR_CONTENTS 权限。
  - 抽取：_fetch_changes 挂载归档 → START_LOGMNR → 查 V$LOGMNR_CONTENTS → END_LOGMNR，返回变更行列表与实际结束 LSN。
  - 位点：POSITION_KIND=dm_lsn，POSITION_ROW_KEY=lsn，复用 wal_lsn/wal_end_lsn 列。

```mermaid
classDiagram
class PollingLogMinerDaemon {
+POSITION_KEY
+POSITION_END_KEY
+POSITION_KIND
+POSITION_LABEL
+POSITION_ROW_KEY
+SEGMENT_EXT
+FETCH_LIMIT
+MAX_SEGMENT_BYTES
+start()
+tick()
+stop()
+_poll_once()
+_write_segment()
+_segment_name()
+_import_driver()
+_connect()
+_probe_source()
+_current_position_value()
+_fetch_changes()
}
class DamengLogMnrDaemon {
+POSITION_KIND="dm_lsn"
+POSITION_ROW_KEY="lsn"
+SEGMENT_EXT=".jsonl"
+DEFAULT_PORT=5236
+DEFAULT_USER="SYSDBA"
+DEFAULT_DB="DAMENG"
+DRIVER_NAMES=("dmPython","dmpython")
+EXCLUDED_SCHEMAS
+CAPTURED_OPERATIONS
+SQL_ARCH_MODE
+SQL_CURRENT_LSN
+SQL_ARCH_FILES
+SQL_ADD_LOGFILE_NEW
+SQL_START_LOGMNR
+SQL_END_LOGMNR
+_import_driver()
+_connect()
+_probe_source()
+_current_position_value()
+_fetch_changes()
+_arch_files()
+_add_logfiles()
+_start_logmnr()
+_end_logmnr()
+_contents_sql()
+_read_contents()
}
PollingLogMinerDaemon <|-- DamengLogMnrDaemon : "继承"
```

**图表来源**
- [core/cdc/polling_base.py:66-592](file://core/cdc/polling_base.py#L66-L592)
- [core/cdc/dameng_logmnr.py:97-385](file://core/cdc/dameng_logmnr.py#L97-L385)

**章节来源**
- [core/cdc/polling_base.py:1-592](file://core/cdc/polling_base.py#L1-L592)
- [core/cdc/dameng_logmnr.py:1-385](file://core/cdc/dameng_logmnr.py#L1-L385)

### Kingbase WAL 特殊处理逻辑
KingbaseWALDaemon 继承 PostgresWALDaemon，通过 T06 钩子化重构覆盖引擎差异：
- 默认端口：54321
- 默认用户：system
- 默认库名：test
- 接收客户端候选：sys_receivewal / kb_receivewal / ksy_receivewal / pg_receivewal
- SQL 客户端候选：ksql / sys_psql / psql
- 密码环境变量：KINGBASE_PASSWORD + PGPASSWORD
- 当前 LSN SQL：sys_current_wal_lsn() 优先，回退 pg_current_wal_lsn()
- Python 驱动：ksycopg2 优先，回退 psycopg2

Kingbase 的封存判据、位点推导、复制槽逻辑、.partial 保护全部沿用 PG 实现，不做改动，确保零复制复用。

**章节来源**
- [core/cdc/kingbase_wal.py:1-172](file://core/cdc/kingbase_wal.py#L1-L172)
- [core/cdc/pg_wal.py:76-483](file://core/cdc/pg_wal.py#L76-L483)

## 依赖关系分析
CDC 捕获引擎的依赖关系如下：
- CDCDaemon 是所有守护的基类，提供通用能力。
- MySQLBinlogDaemon 继承 CDCDaemon，依赖 mysqlbinlog 客户端。
- PostgresWALDaemon 继承 CDCDaemon，依赖 pg_receivewal 客户端，可选依赖 psycopg2。
- PollingLogMinerDaemon 继承 CDCDaemon，为拉取式 CDC 提供统一骨架。
- DamengLogMnrDaemon 继承 PollingLogMinerDaemon，依赖 dmPython 驱动。
- KingbaseWALDaemon 继承 PostgresWALDaemon，依赖 ksycopg2/psycopg2 驱动。

```mermaid
graph TB
Base["CDCDaemon"] --> MySQL["MySQLBinlogDaemon"]
Base --> PG["PostgresWALDaemon"]
Base --> Polling["PollingLogMinerDaemon"]
Polling --> Dameng["DamengLogMnrDaemon"]
PG --> Kingbase["KingbaseWALDaemon"]
MySQL -.-> "mysqlbinlog 客户端"
PG -.-> "pg_receivewal 客户端"
PG -.-> "psycopg2 可选"
Dameng -.-> "dmPython 驱动"
Kingbase -.-> "ksycopg2/psycopg2 驱动"
```

**图表来源**
- [core/cdc/base.py:40-212](file://core/cdc/base.py#L40-L212)
- [core/cdc/mysql_binlog.py:51-130](file://core/cdc/mysql_binlog.py#L51-L130)
- [core/cdc/pg_wal.py:76-215](file://core/cdc/pg_wal.py#L76-L215)
- [core/cdc/polling_base.py:66-191](file://core/cdc/polling_base.py#L66-L191)
- [core/cdc/dameng_logmnr.py:97-149](file://core/cdc/dameng_logmnr.py#L97-L149)
- [core/cdc/kingbase_wal.py:104-171](file://core/cdc/kingbase_wal.py#L104-L171)

**章节来源**
- [core/cdc/base.py:40-415](file://core/cdc/base.py#L40-L415)
- [core/cdc/mysql_binlog.py:51-264](file://core/cdc/mysql_binlog.py#L51-L264)
- [core/cdc/pg_wal.py:76-483](file://core/cdc/pg_wal.py#L76-L483)
- [core/cdc/polling_base.py:66-592](file://core/cdc/polling_base.py#L66-L592)
- [core/cdc/dameng_logmnr.py:97-385](file://core/cdc/dameng_logmnr.py#L97-L385)
- [core/cdc/kingbase_wal.py:104-172](file://core/cdc/kingbase_wal.py#L104-L172)

## 性能与配置
CDC 捕获引擎的性能优化与配置要点：
- MySQL binlog：
  - RT_DB_FLUSH_LOGS：开启后在 live 下只有一个停滞段时主动 FLUSH BINARY LOGS，促进轮转，稳定 RPO。
  - RT_DB_SEAL_INTERVAL_SEC：控制 stall_sec 判定阈值，影响滞后估算与轮转频率。
  - DEMO_MODE：演示模式下跳过真实连接与查询，仅用于测试。
- PostgreSQL WAL：
  - RT_PG_CREATE_SLOT：启用物理复制槽创建，防止 WAL 回收导致缺口。
  - psycopg2：安装后可精确查询 LSN，提升 lag 估算准确性。
- 拉取式 CDC（Oracle/达梦）：
  - FETCH_LIMIT：单轮最多抽取行数，默认 5000。
  - MAX_SEGMENT_BYTES：单段字节上限，默认 64MB，超出截断。
  - RT_LOGMNR_RECONNECT_ROUNDS：LogMiner 会话重连轮数，默认 50。
  - POSITION_KIND：scn/dm_lsn，区分位点语义。
- 通用：
  - 子进程 stderr 重定向到仓库内日志文件，便于错误排查。
  - 段文件原子写（先写 .tmp 再 os.replace），避免半截段入 journal。

**章节来源**
- [core/cdc/mysql_binlog.py:221-257](file://core/cdc/mysql_binlog.py#L221-L257)
- [core/cdc/pg_wal.py:200-215](file://core/cdc/pg_wal.py#L200-L215)
- [core/cdc/polling_base.py:82-90](file://core/cdc/polling_base.py#L82-L90)
- [core/cdc/polling_base.py:53-63](file://core/cdc/polling_base.py#L53-L63)
- [core/cdc/base.py:304-342](file://core/cdc/base.py#L304-L342)

## 故障排查指南
常见故障与排查步骤：
- 客户端工具缺失：
  - MySQL：缺少 mysqlbinlog 或 mysql 客户端，is_available 返回 False，工厂降级为 SimulatedCDCDaemon。
  - PostgreSQL：缺少 pg_receivewal 或 psql，check_client 返回 False，位点查询回落命令行。
  - Kingbase：缺少 sys_receivewal/kb_receivewal/ksy_receivewal/pg_receivewal，check_client 返回 False。
- 驱动不可用：
  - 达梦：dmPython 未安装，_import_dmpython 返回 None，start 抛出 RuntimeError，上层捕获降级仿真。
  - Kingbase：ksycopg2/psycopg2 未安装，位点查询回落命令行，守护照常运行。
- 源端预检失败：
  - 达梦：未开启归档模式、RLOG_APPEND_LOGIC=0、缺少 V$LOGMNR_CONTENTS 权限，degrade_reason 记录原因。
  - PostgreSQL：复制槽创建失败，degrade_reason 提示 WAL 回收风险。
- 子进程异常退出：
  - is_alive 检测 proc.poll()，last_error 读取 stderr 末尾，tick 汇报 error。
- 段封存失败：
  - seal_ready_segments 捕获异常，记录 warning，继续处理其他段。
- 位点查询失败：
  - source_position 捕获异常，返回空字典，lag_seconds 回退默认估算。

**章节来源**
- [core/cdc/base.py:95-115](file://core/cdc/base.py#L95-L115)
- [core/cdc/base.py:138-169](file://core/cdc/base.py#L138-L169)
- [core/ccdc/base.py:217-279](file://core/cdc/base.py#L217-L279)
- [core/cdc/dameng_logmnr.py:180-218](file://core/cdc/dameng_logmnr.py#L180-L218)
- [core/cdc/pg_wal.py:262-284](file://core/cdc/pg_wal.py#L262-L284)
- [core/cdc/pg_wal.py:373-437](file://core/cdc/pg_wal.py#L373-L437)

## 结论
CDC 捕获引擎通过分层抽象与引擎专用实现，覆盖了 MySQL binlog、PostgreSQL WAL、Oracle LogMiner、达梦 DM_LOGMNR 与 Kingbase WAL 的差异化需求。核心设计要点包括：
- 通用守护基类 CDCDaemon 提供子进程管理、段封存、位点持久化等基础能力。
- 流式捕获（MySQL/PostgreSQL/Kingbase）依赖外部客户端工具，利用原生协议拉流，天然保证段完整性。
- 拉取式捕获（Oracle/达梦）通过 PollingLogMinerDaemon 统一生命周期、落盘与位点语义，适配不同数据库的驱动与视图。
- 配置参数与性能优化围绕轮转促进、复制槽、抽取上限、重连策略展开，兼顾 RPO 与稳定性。
- 故障排查聚焦客户端工具、驱动、源端预检、子进程、段封存与位点查询等关键环节。

该架构在保证事务一致性与数据完整性的同时，提供了可扩展的引擎接入点，便于未来新增数据库类型的 CDC 支持。