# CDC变更捕获引擎

<cite>
**本文引用的文件**   
- [core/cdc/base.py](file://core/cdc/base.py)
- [core/cdc/polling_base.py](file://core/cdc/polling_base.py)
- [core/cdc/mysql_binlog.py](file://core/cdc/mysql_binlog.py)
- [core/cdc/pg_wal.py](file://core/cdc/pg_wal.py)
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
7. [性能与可靠性特性](#性能与可靠性特性)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本CDC变更捕获引擎负责把不同数据库的事务日志持续搬运到本地仓库，并周期性封存为可恢复的“段”，最终进入恢复日志。其抽象基类定义了守护的生命周期契约：启动日志流、周期驱动、位点管理、段封存和进程生命周期管理；具体实现则按数据库差异选择合适工具或驱动：MySQL使用mysqlbinlog --stop-never拉取binlog，PostgreSQL使用pg_receivewal接收WAL，达梦通过DM_LOGMNR轮询归档，KingBase复用PG WAL实现并通过钩子覆盖客户端与SQL差异。

## 项目结构
CDC相关代码集中在core/cdc目录，采用“抽象基类 + 引擎实现”的分层组织：
- base.py：CDCDaemon抽象基类，定义start/tick/seal_ready_segments等核心接口与通用能力（子进程管理、错误处理、位点持久化）。
- polling_base.py：PollingLogMinerDaemon拉取式守护抽象层，统一Oracle/达梦的无子进程抽取骨架、.jsonl段落盘、位点同步与重连策略。
- mysql_binlog.py：MySQL/MariaDB binlog守护，基于mysqlbinlog --stop-never。
- pg_wal.py：PostgreSQL WAL守护，基于pg_receivewal，并提供T06钩子化扩展点。
- kingbase_wal.py：KingbaseES WAL守护，继承PG实现并通过类属性覆盖差异。
- dameng_logmnr.py：达梦DM_LOGMNR守护，继承PollingLogMinerDaemon并实现达梦专属钩子。

```mermaid
graph TB
subgraph "CDC引擎"
Base["CDCDaemon<br/>抽象基类"]
Polling["PollingLogMinerDaemon<br/>拉取式抽象层"]
MySQL["MySQLBinlogDaemon<br/>mysqlbinlog --stop-never"]
PG["PostgresWALDaemon<br/>pg_receivewal"]
Kingbase["KingbaseWALDaemon<br/>继承PG实现"]
Dameng["DamengLogMnrDaemon<br/>DM_LOGMNR轮询"]
end
Base --> MySQL
Base --> PG
Base --> Polling
Polling --> Dameng
PG --> Kingbase
```

图表来源
- [core/cdc/base.py:40-215](file://core/cdc/base.py#L40-L215)
- [core/cdc/polling_base.py:66-116](file://core/cdc/polling_base.py#L66-L116)
- [core/cdc/mysql_binlog.py:51-68](file://core/cdc/mysql_binlog.py#L51-L68)
- [core/cdc/pg_wal.py:76-118](file://core/cdc/pg_wal.py#L76-L118)
- [core/cdc/kingbase_wal.py:104-134](file://core/cdc/kingbase_wal.py#L104-L134)
- [core/cdc/dameng_logmnr.py:97-149](file://core/cdc/dameng_logmnr.py#L97-L149)

章节来源
- [core/cdc/base.py:1-24](file://core/cdc/base.py#L1-L24)
- [core/cdc/polling_base.py:1-32](file://core/cdc/polling_base.py#L1-L32)

## 核心组件
- CDCDaemon：定义守护契约与通用能力，包括：
  - start()：子类实现拉起日志流；失败返回False并写last_error，不抛异常。
  - tick()：周期驱动，刷新位点、封存完整段、汇报状态。
  - seal_ready_segments()：只封存已完整段，避免半截日志入journal导致恢复失败。
  - stop()：幂等回收子进程，先terminate再kill，并在停止前强制封存最后一个段。
  - is_alive()/lag_seconds()/current_position()/source_position()/resume_from()/state()：存活检查、滞后估算、位点读写与状态持久化。
  - _popen/_kill/_read_stderr_tail：子进程管理与stderr收集。
- PollingLogMinerDaemon：面向无子进程的拉取式守护（Oracle/达梦），提供：
  - 连接管理、周期抽取、.jsonl段原子写入、位点同步、重连策略。
  - 抽象钩子：_import_driver/_connect/_probe_source/_current_position_value/_fetch_changes。
- 引擎实现：
  - MySQLBinlogDaemon：mysqlbinlog --stop-never拉取binlog，FLUSH BINARY LOGS促进轮转，位点用binlog_file/binlog_pos。
  - PostgresWALDaemon：pg_receivewal接收WAL，.partial保护完整性，LSN推导基于WAL段名，支持复制槽。
  - KingbaseWALDaemon：继承PG实现，覆盖默认端口/用户/库、客户端候选、密码环境变量、LSN函数与驱动候选。
  - DamengLogMnrDaemon：继承PollingLogMinerDaemon，查询V$RLOG.CUR_LSN，挂载归档后START_LOGMNR读取V$LOGMNR_CONTENTS。

章节来源
- [core/cdc/base.py:40-215](file://core/cdc/base.py#L40-L215)
- [core/ccdc/polling_base.py:66-116](file://core/cdc/polling_base.py#L66-L116)
- [core/cdc/mysql_binlog.py:51-68](file://core/cdc/mysql_binlog.py#L51-L68)
- [core/cdc/pg_wal.py:76-118](file://core/cdc/pg_wal.py#L76-L118)
- [core/cdc/kingbase_wal.py:104-134](file://core/cdc/kingbase_wal.py#L104-L134)
- [core/cdc/dameng_logmnr.py:97-149](file://core/cdc/dameng_logmnr.py#L97-L149)

## 架构总览
CDC守护从源库捕获事务日志，写入本地仓库live目录，随后由Supervisor周期调用tick进行封存，将完整段移动到sealed/<day>/，并最终进入RecoveryJournal用于恢复。

```mermaid
sequenceDiagram
participant Source as "源数据库"
participant Daemon as "CDC守护(引擎实现)"
participant Repo as "本地仓库(LogRepository)"
participant Journal as "恢复日志(RecoveryJournal)"
Source-->>Daemon : "binlog/WAL/归档日志"
Daemon->>Repo : "写入 live/<engine>_<seq>.xxx"
Note over Daemon,Repo : "实时追加，可能未完成(.partial/.正在写入)"
Daemon->>Repo : "seal_ready_segments()"
Repo-->>Daemon : "移动至 sealed/<day>/<name>"
Repo->>Journal : "append(rp_kind='db-log')"
Journal-->>Source : "可用于PITR/增量恢复"
```

图表来源
- [core/cdc/base.py:5-13](file://core/cdc/base.py#L5-L13)
- [core/cdc/base.py:217-279](file://core/cdc/base.py#L217-L279)

## 详细组件分析

### CDCDaemon抽象基类
CDCDaemon是所有CDC守护的根抽象，封装了守护的生命周期、位点与封存逻辑、子进程管理以及错误处理。

- 启动与停止
  - start()：子类必须实现，拉起日志流；失败返回False并记录last_error。
  - stop(timeout)：幂等回收子进程，先terminate，超时则kill；停止前强制封存最后一个段，避免live残留。
- 周期驱动
  - tick()：检测存活、尝试封存完整段、汇总segments/position/error/sealed_bytes。
- 位点管理
  - current_position()/source_position()/lag_seconds()/resume_from()/state()：守护自身位点、源端位点、滞后估算、续传恢复与状态持久化。
- 封存机制
  - seal_ready_segments(force=False)：判定哪些段可封存：
    - seal_all_immediately或force=True时全部可封存；
    - 非live中字典序最后一个文件视为已完成；
    - 最后一个文件若守护已死或长时间无增长（stall_sec）则可封存。
  - _is_stalled(path)：基于_size_cache判断文件大小在stall_sec内是否未增长。
- 子进程管理
  - _popen(cmd,cwd,env)：启动子进程并将stderr重定向到仓库日志文件；失败写last_error。
  - _kill(timeout)：先terminate，等待后仍无响应则kill；清理proc引用。
  - _read_stderr_tail(limit)：读取stderr末尾若干字符用于错误上报。
- 安全与诊断
  - _auth_env()：构造带密码的环境变量副本，密码绝不出现在命令行。
  - describe()：守护自述，供API/UI展示。

```mermaid
classDiagram
class CDCDaemon {
+str engine_key
+str display_name
+str[] required_clients
+bool is_simulated
+bool seal_all_immediately
+dict task
+subprocess.Popen proc
+str started_at
+str last_error
+Dict position
+int segments_sealed
+int bytes_sealed
+check_client() (bool,str)
+is_available(task) (bool,str)
+start() bool
+stop(timeout) void
+is_alive() bool
+tick() dict
+current_position() dict
+source_position() dict
+lag_seconds() int
+resume_from(state) void
+state() dict
+seal_ready_segments(force) dict[]
-_position_for_segment(info) dict
-_is_stalled(path) bool
-_popen(cmd,cwd,env) Popen
-_kill(timeout) void
-_close_stderr() void
-_read_stderr_tail(limit) str
-_auth_env() dict
+describe() dict
}
```

图表来源
- [core/cdc/base.py:40-415](file://core/cdc/base.py#L40-L415)

章节来源
- [core/cdc/base.py:40-215](file://core/cdc/base.py#L40-L215)
- [core/cdc/base.py:217-300](file://core/cdc/base.py#L217-L300)
- [core/cdc/base.py:304-391](file://core/cdc/base.py#L304-L391)

### PollingLogMinerDaemon拉取式抽象层
PollingLogMinerDaemon面向无子进程的拉取式CDC（如Oracle/达梦），统一抽取骨架、.jsonl段落盘、位点同步与重连策略。

- 关键属性
  - POSITION_KEY/POSITION_END_KEY/POSITION_KIND/POSITION_LABEL/POSITION_ROW_KEY：位点键名与UI标签。
  - SEGMENT_EXT/FETCH_LIMIT/MAX_SEGMENT_BYTES：段扩展名、单轮行数上限、单段字节上限。
- 生命周期
  - start()：加载状态、导入驱动、建立连接、预检源端、确定起始位点、标记_running。
  - stop()：停止抽取、强制封存残留段、关闭连接、保存状态。
  - is_alive()：基于_running标志而非self.proc。
- 周期驱动
  - tick()：执行一轮_poll_once()，然后委托基类tick汇总结果。
  - _poll_once()：获取to_pos，比较_last_pos，调用_fetch_changes(rows, actual_to)，原子写段，更新位点与时间戳。
- 连接管理
  - _ensure_conn()：懒创建连接，失败记last_error。
  - _reconnect()：定期重连释放会话资源。
  - _query/_query_one/_execute：统一游标操作。
- 位点
  - resume_from()：优先wal_end_lsn，其次POSITION_KEY/POSITION_LABEL/POSITION_KIND。
  - _sync_position()/current_position()/source_position()/lag_seconds()：同步与导出位点，滞后用墙钟差近似。
- 落盘
  - _segment_name(pos_from,pos_to)：生成engine_key_seq_from_to.ext。
  - _write_segment(rows,pos_from,pos_to)：原子写.jsonl段，首行元信息，超过MAX_SEGMENT_BYTES截断。

```mermaid
flowchart TD
Start(["tick入口"]) --> Running{"_running?"}
Running --> |否| ReturnFalse["返回alive=False"]
Running --> |是| PollOnce["_poll_once()"]
PollOnce --> GetToPos["查询源端当前位点 to_pos"]
GetToPos --> Compare{"to_pos > _last_pos ?"}
Compare --> |否| NoChange["本轮无产物"]
Compare --> |是| Fetch["_fetch_changes(from,to)"]
Fetch --> WriteSeg["原子写 .jsonl 段"]
WriteSeg --> UpdatePos["更新 _last_pos / _pending_* / _last_fetch_at"]
UpdatePos --> Seal["交给基类 seal_ready_segments()"]
Seal --> End(["返回结果"])
NoChange --> End
```

图表来源
- [core/cdc/polling_base.py:215-275](file://core/cdc/polling_base.py#L215-L275)
- [core/cdc/polling_base.py:473-545](file://core/cdc/polling_base.py#L473-L545)

章节来源
- [core/cdc/polling_base.py:66-116](file://core/cdc/polling_base.py#L66-L116)
- [core/cdc/polling_base.py:137-211](file://core/cdc/polling_base.py#L137-L211)
- [core/cdc/polling_base.py:215-275](file://core/cdc/polling_base.py#L215-L275)
- [core/cdc/polling_base.py:346-443](file://core/cdc/polling_base.py#L346-L443)
- [core/cdc/polling_base.py:473-545](file://core/cdc/polling_base.py#L473-L545)

### MySQLBinlogDaemon（MySQL/MariaDB）
MySQL守护使用mysqlbinlog --stop-never以原样方式拉取binlog到live目录，利用binlog轮转天然保证旧文件不再被写，从而完成完整性判定。

- 启动流程
  - 加载状态并恢复位点；若无法获取源端binlog文件名则降级。
  - 组装命令：mysqlbinlog --read-from-remote-server --raw --stop-never --stop-never-slave-server-id=... --host --port --user ...，result-file参数被移除以避免部分版本报错。
  - 通过_auth_env注入MYSQL_PWD，避免明文出现在命令行。
- 位点
  - source_position()：通过SHOW MASTER STATUS获取最新binlog_file/binlog_pos。
  - _position_for_segment(info)：根据段文件名推导起止位点，并推进position到下一个binlog。
  - lag_seconds()：按binlog序号差乘以封间隔估算滞后。
- 轮转促进
  - tick()：必要时执行FLUSH BINARY LOGS促使轮转，使live中仅有一个停滞段，从而让基类判定其为完整。
  - _maybe_flush_logs()：当live只有一个长时间不增长的段且允许配置时触发FLUSH。

```mermaid
sequenceDiagram
participant Supervisor as "Supervisor"
participant MySQL as "MySQLBinlogDaemon"
participant Binlog as "mysqlbinlog 子进程"
participant Repo as "LogRepository"
Supervisor->>MySQL : "start()"
MySQL->>MySQL : "load_state()/resume_from()"
MySQL->>MySQL : "source_position() -> binlog_file"
MySQL->>Binlog : "启动 --stop-never 拉流"
loop 周期
Supervisor->>MySQL : "tick()"
MySQL->>Repo : "seal_ready_segments()"
alt 仅一个停滞段
MySQL->>MySQL : "_maybe_flush_logs() FLUSH BINARY LOGS"
end
MySQL-->>Supervisor : "{alive, segments, position, error}"
end
```

图表来源
- [core/cdc/mysql_binlog.py:85-130](file://core/cdc/mysql_binlog.py#L85-L130)
- [core/cdc/mysql_binlog.py:142-165](file://core/cdc/mysql_binlog.py#L142-L165)
- [core/cdc/mysql_binlog.py:221-256](file://core/cdc/mysql_binlog.py#L221-L256)

章节来源
- [core/cdc/mysql_binlog.py:51-68](file://core/cdc/mysql_binlog.py#L51-L68)
- [core/cdc/mysql_binlog.py:85-130](file://core/cdc/mysql_binlog.py#L85-L130)
- [core/cdc/mysql_binlog.py:142-198](file://core/cdc/mysql_binlog.py#L142-L198)
- [core/cdc/mysql_binlog.py:221-256](file://core/cdc/mysql_binlog.py#L221-L256)

### PostgresWALDaemon（PostgreSQL）
PostgreSQL守护使用pg_receivewal以流复制协议持续接收WAL段，WAL段固定16MB，接收中的段带.partial后缀，完成后自动去掉后缀，形成天然完整性判据。

- 启动流程
  - 可选创建物理复制槽（RT_PG_CREATE_SLOT=true），防止源库在客户端断开期间回收尚未接收的WAL。
  - 组装_receive_cmd()：--directory --host --port --username --no-password --no-loop，可选--slot。
  - 通过_auth_env注入PGPASSWORD。
- 封存
  - seal_ready_segments()：只封存符合24位十六进制命名的已完成WAL段，.partial一律跳过。
  - _position_for_segment(info)：根据WAL段名推导起始/结束LSN（逻辑号/段号*16MB）。
- 位点
  - source_position()：优先psycopg2驱动查询SELECT pg_current_wal_lsn()，回退psql命令行。
  - lag_seconds()：按LSN差值换算成段数再乘以封间隔估算滞后。
- T06钩子化
  - 类属性：DEFAULT_PORT/DEFAULT_USER/DEFAULT_DB/RECEIVE_CLIENT_CANDIDATES/QUERY_CLIENT_CANDIDATES/PASSWORD_ENV/POSITION_KIND/POSITION_LABEL/SLOT_PREFIX/CURRENT_LSN_SQL。
  - 钩子方法：_resolve_client()/check_client()/ _import_driver()/ _current_lsn_fallbacks()/ _auth_env()/ _receive_cmd()。

```mermaid
classDiagram
class PostgresWALDaemon {
+int DEFAULT_PORT
+str DEFAULT_USER
+str DEFAULT_DB
+Tuple RECEIVE_CLIENT_CANDIDATES
+Tuple QUERY_CLIENT_CANDIDATES
+Tuple PASSWORD_ENV
+str POSITION_KIND
+str POSITION_LABEL
+str SLOT_PREFIX
+Tuple CURRENT_LSN_SQL
+start() bool
+_receive_cmd() str[]
+_create_slot_cmd() str[]
+_auth_env() dict
+seal_ready_segments(force) list
+_position_for_segment(info) dict
+source_position() dict
+lag_seconds() int
+describe() dict
}
```

图表来源
- [core/cdc/pg_wal.py:76-118](file://core/cdc/pg_wal.py#L76-L118)
- [core/cdc/pg_wal.py:191-260](file://core/cdc/pg_wal.py#L191-L260)
- [core/cdc/pg_wal.py:289-368](file://core/cdc/pg_wal.py#L289-L368)
- [core/cdc/pg_wal.py:373-458](file://core/cdc/pg_wal.py#L373-L458)

章节来源
- [core/cdc/pg_wal.py:76-118](file://core/cdc/pg_wal.py#L76-L118)
- [core/cdc/pg_wal.py:191-260](file://core/cdc/pg_wal.py#L191-L260)
- [core/cdc/pg_wal.py:289-368](file://core/cdc/pg_wal.py#L289-L368)
- [core/cdc/pg_wal.py:373-458](file://core/cdc/pg_wal.py#L373-L458)

### KingbaseWALDaemon（KingbaseES）
KingbaseES V8内核基于PostgreSQL，流复制协议与WAL段格式完全兼容，因此直接继承PostgresWALDaemon，仅覆盖引擎差异点。

- 差异覆盖
  - 默认端口54321、默认用户system、默认库test。
  - 接收客户端候选：sys_receivewal/kb_receivewal/ksy_receivewal/pg_receivewal。
  - SQL客户端候选：ksql/sys_psql/psql。
  - 密码环境变量：KINGBASE_PASSWORD+PGPASSWORD。
  - 当前LSN函数：sys_current_wal_lsn()优先，回退pg_current_wal_lsn()。
  - Python驱动：ksycopg2优先，回退psycopg2。
- 行为契约
  - 封存判据、位点推导、复制槽逻辑、.partial保护全部沿用PG实现，不做改动。

```mermaid
classDiagram
class KingbaseWALDaemon {
+int DEFAULT_PORT = 54321
+str DEFAULT_USER = "system"
+str DEFAULT_DB = "test"
+Tuple RECEIVE_CLIENT_CANDIDATES
+Tuple QUERY_CLIENT_CANDIDATES
+Tuple PASSWORD_ENV
+Tuple CURRENT_LSN_SQL
+check_client() (bool,str)
+probe_psycopg2() dict
+describe() dict
}
KingbaseWALDaemon <|-- PostgresWALDaemon : "继承"
```

图表来源
- [core/cdc/kingbase_wal.py:104-134](file://core/cdc/kingbase_wal.py#L104-L134)
- [core/cdc/kingbase_wal.py:147-171](file://core/cdc/kingbase_wal.py#L147-L171)

章节来源
- [core/cdc/kingbase_wal.py:1-31](file://core/cdc/kingbase_wal.py#L1-L31)
- [core/cdc/kingbase_wal.py:104-134](file://core/cdc/kingbase_wal.py#L104-L134)
- [core/cdc/kingbase_wal.py:147-171](file://core/cdc/kingbase_wal.py#L147-L171)

### DamengLogMnrDaemon（达梦DM8）
达梦守护继承PollingLogMinerDaemon，通过dmPython驱动连接达梦，查询V$RLOG.CUR_LSN作为位点，挂载归档后START_LOGMNR读取V$LOGMNR_CONTENTS。

- 前置条件
  - 归档模式ARCH_MODE='Y'；建议开启逻辑日志RLOG_APPEND_LOGIC；账号具备V$RLOG/V$ARCH_FILE/V$LOGMNR_CONTENTS权限与DBMS_LOGMNR包。
- 驱动与连接
  - 惰性导入dmPython/dmpython；连接签名兼容新旧版本。
- 源端预检
  - 校验归档模式与挖掘视图权限；逻辑日志未开启仅告警不阻断。
- 位点
  - _current_position_value(conn)：查询V$RLOG.CUR_LSN，返回单调递增整数。
- 抽取
  - _fetch_changes(conn,from_pos,to_pos)：挂载归档→START_LOGMNR→读取V$LOGMNR_CONTENTS→END_LOGMNR。
  - _arch_files/_add_logfiles/_start_logmnr/_end_logmnr：归档路径查询与LogMiner会话管理。
  - _contents_sql()：排除系统Schema，捕获INSERT/UPDATE/DELETE/DD L。
  - _read_contents()：转换变更行为JSON结构，限制FETCH_LIMIT。

```mermaid
sequenceDiagram
participant Supervisor as "Supervisor"
participant Dameng as "DamengLogMnrDaemon"
participant DM as "达梦数据库"
Supervisor->>Dameng : "start()"
Dameng->>DM : "连接 dmPython"
Dameng->>DM : "预检 ARCH_MODE / RLOG_APPEND_LOGIC / 权限"
loop 周期
Supervisor->>Dameng : "tick()"
Dameng->>DM : "查询 CUR_LSN"
Dameng->>DM : "挂载归档 ADD_LOGFILE"
Dameng->>DM : "START_LOGMNR(from,to)"
Dameng->>DM : "SELECT * FROM V$LOGMNR_CONTENTS WHERE SCN BETWEEN from AND to"
Dameng->>DM : "END_LOGMNR"
Dameng->>Dameng : "原子写 .jsonl 段"
Dameng-->>Supervisor : "{alive, segments, position, error}"
end
```

图表来源
- [core/cdc/dameng_logmnr.py:180-218](file://core/cdc/dameng_logmnr.py#L180-L218)
- [core/cdc/dameng_logmnr.py:223-235](file://core/cdc/dameng_logmnr.py#L223-L235)
- [core/cdc/dameng_logmnr.py:239-360](file://core/cdc/dameng_logmnr.py#L239-L360)

章节来源
- [core/cdc/dameng_logmnr.py:97-149](file://core/cdc/dameng_logmnr.py#L97-L149)
- [core/cdc/dameng_logmnr.py:180-218](file://core/cdc/dameng_logmnr.py#L180-L218)
- [core/cdc/dameng_logmnr.py:223-360](file://core/cdc/dameng_logmnr.py#L223-L360)

## 依赖关系分析
CDC引擎之间的继承与依赖关系如下：
- CDCDaemon是所有实现的根抽象。
- PollingLogMinerDaemon继承CDCDaemon，为拉取式守护提供通用骨架。
- MySQLBinlogDaemon与PostgresWALDaemon直接继承CDCDaemon。
- KingbaseWALDaemon继承PostgresWALDaemon。
- DamengLogMnrDaemon继承PollingLogMinerDaemon。

```mermaid
classDiagram
class CDCDaemon
class PollingLogMinerDaemon
class MySQLBinlogDaemon
class PostgresWALDaemon
class KingbaseWALDaemon
class DamengLogMnrDaemon
CDCDaemon <|-- MySQLBinlogDaemon
CDCDaemon <|-- PostgresWALDaemon
CDCDaemon <|-- PollingLogMinerDaemon
PollingLogMinerDaemon <|-- DamengLogMnrDaemon
PostgresWALDaemon <|-- KingbaseWALDaemon
```

图表来源
- [core/cdc/base.py:40-215](file://core/cdc/base.py#L40-L215)
- [core/cdc/polling_base.py:66-116](file://core/cdc/polling_base.py#L66-L116)
- [core/cdc/mysql_binlog.py:51-68](file://core/cdc/mysql_binlog.py#L51-L68)
- [core/cdc/pg_wal.py:76-118](file://core/cdc/pg_wal.py#L76-L118)
- [core/cdc/kingbase_wal.py:104-134](file://core/cdc/kingbase_wal.py#L104-L134)
- [core/cdc/dameng_logmnr.py:97-149](file://core/cdc/dameng_logmnr.py#L97-L149)

章节来源
- [core/cdc/base.py:40-215](file://core/cdc/base.py#L40-L215)
- [core/cdc/polling_base.py:66-116](file://core/cdc/polling_base.py#L66-L116)
- [core/cdc/mysql_binlog.py:51-68](file://core/cdc/mysql_binlog.py#L51-L68)
- [core/cdc/pg_wal.py:76-118](file://core/cdc/pg_wal.py#L76-L118)
- [core/cdc/kingbase_wal.py:104-134](file://core/cdc/kingbase_wal.py#L104-L134)
- [core/cdc/dameng_logmnr.py:97-149](file://core/cdc/dameng_logmnr.py#L97-L149)

## 性能与可靠性特性
- 段完整性保障
  - MySQL：binlog轮转天然保证旧文件不再被写；必要时FLUSH BINARY LOGS促进轮转。
  - PostgreSQL：.partial后缀标识未完成段，24位十六进制命名表示已完成段。
  - 达梦：.jsonl段原子写入，单轮行数与单段字节上限保护。
- 位点管理
  - MySQL：binlog_file/binlog_pos与binlog_end_file/binlog_end_pos。
  - PostgreSQL：LSN字符串“X/Y”，基于WAL段名推导起止LSN。
  - 达梦：单调递增整数LSN，复用wal_lsn/wal_end_lsn列。
- 滞后估算
  - MySQL：按binlog序号差乘以封间隔。
  - PostgreSQL：按LSN差值换算段数再乘以封间隔。
  - 拉取式守护：用最近一次成功抽取时刻距今的墙钟差近似。
- 进程生命周期
  - 子进程守护：先terminate，超时再kill；停止前强制封存最后一个段。
  - 拉取式守护：_running标志控制存活，定期重连释放会话资源。
- 错误处理
  - 启动失败返回False并写last_error；周期驱动捕获异常并记录错误；stderr尾部用于错误上报。
  - 演示模式DEMO_MODE=on时不建立真实数据库连接，降级为仿真守护。

[本节为通用指导，不直接分析具体文件]

## 故障排查指南
- 客户端缺失
  - MySQL：缺少mysqlbinlog或mysql客户端；检查PATH与安装。
  - PostgreSQL：缺少pg_receivewal或psql；检查PATH与安装。
  - Kingbase：缺少sys_receivewal/ksy_receivewal/pg_receivewal或ksql；检查客户端工具包。
  - 达梦：缺少dmPython驱动；按提示安装达梦客户端drivers/python/dmPython。
- 位点查询失败
  - MySQL：SHOW MASTER STATUS失败；检查权限与主从配置。
  - PostgreSQL：psycopg2不可用时回落psql；确保psql可用或安装psycopg2-binary。
  - 达梦：V$RLOG.V$LOGMNR_CONTENTS权限不足；检查账号权限与DBMS_LOGMNR包。
- 段封存问题
  - MySQL：live中仅一个停滞段但未轮转；启用RT_DB_FLUSH_LOGS并确认FLUSH成功。
  - PostgreSQL：.partial段未被封存属正常；检查WAL接收是否正常。
  - 达梦：归档文件查询失败；检查V$ARCH_FILE视图与LSN区间。
- 进程退出与错误上报
  - 查看引擎stderr日志：{engine_key}_stderr.log；tick()会读取末尾内容并写入last_error。
  - 检查stop()是否触发强制封存；确认live残留是否被移动到sealed。

章节来源
- [core/cdc/mysql_binlog.py:72-80](file://core/cdc/mysql_binlog.py#L72-L80)
- [core/cdc/pg_wal.py:142-153](file://core/cdc/pg_wal.py#L142-L153)
- [core/cdc/kingbase_wal.py:147-160](file://core/cdc/kingbase_wal.py#L147-L160)
- [core/cdc/dameng_logmnr.py:85-94](file://core/cdc/dameng_logmnr.py#L85-L94)
- [core/cdc/base.py:379-391](file://core/cdc/base.py#L379-L391)

## 结论
CDC变更捕获引擎通过CDCDaemon抽象基类定义了统一的守护契约，结合PollingLogMinerDaemon拉取式抽象层，实现了MySQL、PostgreSQL、Kingbase与达梦的多引擎适配。位点管理、段完整性判定、进程生命周期与错误处理策略在各实现中保持一致语义，同时针对各数据库特性进行了优化：MySQL通过binlog轮转与FLUSH促进封存，PostgreSQL通过WAL段名与.partial保护完整性，Kingbase复用PG实现并覆盖差异，达梦通过DM_LOGMNR轮询归档并原子写入.jsonl段。该设计在保证数据一致性与可恢复性的同时，提供了良好的可扩展性与可维护性。

[本节为总结性内容，不直接分析具体文件]