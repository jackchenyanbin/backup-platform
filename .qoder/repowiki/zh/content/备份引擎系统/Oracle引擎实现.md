# Oracle 引擎实现

<cite>
**本文引用的文件**   
- [core/engines/oracle.py](file://core/engines/oracle.py)
- [core/engines/base.py](file://core/engines/base.py)
- [skills/oracle-backup/SKILL.md](file://skills/oracle-backup/SKILL.md)
- [probe_oracle_expdp.py](file://probe_oracle_expdp.py)
- [probe_oracle_rman.py](file://probe_oracle_rman.py)
- [probe_oracle_min.py](file://probe_oracle_min.py)
- [tests/test_oracle_real_backup.py](file://tests/test_oracle_real_backup.py)
- [README.md](file://README.md)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构定位](#项目结构定位)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与大数据集优化](#性能与大数据集优化)
8. [Oracle RAC 与多实例支持](#oracle-rac-与多实例支持)
9. [版本兼容性、许可证与权限](#版本兼容性许可证与权限)
10. [错误处理与故障恢复](#错误处理与故障恢复)
11. [结论](#结论)

## 引言
本技术文档聚焦备份平台中的 Oracle 备份引擎，围绕以下目标展开：
- 说明 expdp/exp 逻辑备份与 RMAN 物理备份的实现方式与技术特点。
- 解释表空间级别备份、数据泵导出、归档日志管理等核心能力。
- 描述 Oracle RAC 环境下的特殊处理与多实例支持现状。
- 说明 Oracle 版本兼容性、许可证要求与系统权限配置。
- 给出大数据集备份优化、并行度配置、存储路径规划等调优建议。
- 提供 Oracle 特有的错误处理与故障恢复方案。

## 项目结构定位
Oracle 引擎位于 `core/engines/oracle.py`，继承通用备份引擎基类 `core/engines/base.py`，对外暴露统一的 `backup()` / `restore()` / `rman_pitr()` / `archivelog_backup()` 接口；同时配套 `skills/oracle-backup/SKILL.md` 作为运维技能说明，以及若干探针脚本用于在真实 Oracle 主机上验证 expdp、RMAN、环境变量与用户切换行为。

```mermaid
graph TB
A["应用层<br/>任务调度/恢复流程"] --> B["通用引擎基类<br/>BackupEngine"]
B --> C["Oracle 引擎<br/>OracleEngine"]
C --> D["expdp / impdp<br/>Data Pump 逻辑备份/恢复"]
C --> E["exp / imp<br/>传统逻辑备份/恢复"]
C --> F["RMAN<br/>物理全量/增量/归档/PITR"]
C --> G["SSH + SFTP<br/>远端执行与拉回"]
```

**图表来源**
- [core/engines/base.py:120-140](file://core/engines/base.py#L120-L140)
- [core/engines/oracle.py:42-54](file://core/engines/oracle.py#L42-L54)

**章节来源**
- [core/engines/oracle.py:1-23](file://core/engines/oracle.py#L1-L23)
- [core/engines/base.py:120-140](file://core/engines/base.py#L120-L140)
- [skills/oracle-backup/SKILL.md:1-7](file://skills/oracle-backup/SKILL.md#L1-L7)

## 核心组件
- OracleEngine：Oracle 专用备份/恢复实现，封装 Data Pump、传统 exp/imp、RMAN 及 PITR、归档日志备份。
- BackupEngine：通用抽象基类，提供客户端探测、远程优先回退策略、命令执行、压缩管道、校验、跨主机恢复等公共能力。
- Oracle 备份技能文档：面向运维的 Oracle 备份能力清单、API 与使用示例。

关键职责划分：
- OracleEngine 负责 Oracle 特有逻辑（连接串构造、服务名解析、expdp/exp/RMAN 命令拼装、远端 SSH 执行、PITR 脚本生成）。
- BackupEngine 负责通用流程（重试、超时、输出目录、远程优先、结果对象、校验、跨主机恢复）。

**章节来源**
- [core/engines/oracle.py:42-54](file://core/engines/oracle.py#L42-L54)
- [core/engines/base.py:120-140](file://core/engines/base.py#L120-L140)
- [skills/oracle-backup/SKILL.md:15-28](file://skills/oracle-backup/SKILL.md#L15-L28)

## 架构总览
Oracle 引擎采用“远端优先、本机兜底”的执行模型：
- 逻辑备份优先通过 SSH 在数据库服务器以 oracle 用户执行 expdp，失败再回退本机 expdp/exp。
- 物理备份优先通过 SSH 在数据库服务器以 oracle 用户执行 RMAN，失败再回退本机 rman。
- 所有外部命令统一由基类 `_run` / `_run_with_stdin` 执行，带超时、标准输出/错误捕获与命令不存在处理。

```mermaid
sequenceDiagram
participant Scheduler as "调度器"
participant Engine as "OracleEngine"
participant Base as "BackupEngine"
participant SSH as "SSH/SFTP"
participant DB as "Oracle 服务端"
Scheduler->>Engine : backup(backup_type, backup_mode)
alt 物理备份
Engine->>Base : _try_remote_then_local(remote_fn, local_fn)
Base->>SSH : 远端执行 RMAN
SSH-->>DB : rman target / @script
DB-->>SSH : 备份片写入远端目录
SSH-->>Base : 拉回备份片并计算 checksum
Base-->>Scheduler : BackupResult(成功/失败)
else 逻辑备份
Engine->>Base : _try_remote_then_local(remote_fn, local_fn)
Base->>SSH : 远端执行 expdp
SSH-->>DB : expdp ... DIRECTORY=DATA_PUMP_DIR
DB-->>SSH : dmp/log 落盘
SSH-->>Base : 拉回 dmp/log 并计算 checksum
Base-->>Scheduler : BackupResult(成功/失败)
end
```

**图表来源**
- [core/engines/oracle.py:217-236](file://core/engines/oracle.py#L217-L236)
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)

**章节来源**
- [core/engines/oracle.py:217-236](file://core/engines/oracle.py#L217-L236)
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)

## 详细组件分析

### OracleEngine 类与方法
OracleEngine 定义了 Oracle 专属的备份模式、客户端依赖、连接串与服务名解析，并分别实现：
- 全量逻辑备份：expdp 到 DATA_PUMP_DIR。
- 传统逻辑备份：exp INCTYPE=INCREMENTAL/CUMULATIVE。
- 物理备份：RMAN 全量/增量 + 归档日志备份。
- 恢复：impdp（服务端）或 imp（本地）。
- PITR：生成并可选执行 RMAN 时间点恢复脚本。
- 归档日志备份：生成并可选执行归档备份脚本。

```mermaid
classDiagram
class BackupEngine {
+backup_mode
+extra
+check_client()
+preflight()
+_try_remote_then_local()
+_run()
+verify_record()
+list_databases()
}
class OracleEngine {
+db_type
+display_name
+required_clients
+physical_bundled_tools
+_parse_extra()
+_conn_string(service)
+_service_name()
+_client_available(name)
+_backup_full(conn, ts, extra)
+_backup_exp(conn, ts, out_dir, inc_type, label)
+backup(backup_type)
+_backup_physical(backup_type)
+_backup_physical_remote(ssh_host, backup_type)
+_backup_logical_remote(ssh_host, backup_type)
+_backup_logical_local(backup_type)
+restore(backup_path, **kwargs)
+rman_pitr(target_time)
+archivelog_backup()
}
BackupEngine <|-- OracleEngine
```

**图表来源**
- [core/engines/base.py:120-140](file://core/engines/base.py#L120-L140)
- [core/engines/oracle.py:42-54](file://core/engines/oracle.py#L42-L54)
- [core/engines/oracle.py:59-97](file://core/engines/oracle.py#L59-L97)
- [core/engines/oracle.py:98-213](file://core/engines/oracle.py#L98-L213)
- [core/engines/oracle.py:217-236](file://core/engines/oracle.py#L217-L236)
- [core/engines/oracle.py:238-400](file://core/engines/oracle.py#L238-L400)
- [core/engines/oracle.py:406-561](file://core/engines/oracle.py#L406-L561)
- [core/engines/oracle.py:563-659](file://core/engines/oracle.py#L563-L659)
- [core/engines/oracle.py:664-773](file://core/engines/oracle.py#L664-L773)

**章节来源**
- [core/engines/oracle.py:42-54](file://core/engines/oracle.py#L42-L54)
- [core/engines/oracle.py:59-97](file://core/engines/oracle.py#L59-L97)
- [core/engines/oracle.py:98-213](file://core/engines/oracle.py#L98-L213)
- [core/engines/oracle.py:217-236](file://core/engines/oracle.py#L217-L236)
- [core/engines/oracle.py:238-400](file://core/engines/oracle.py#L238-L400)
- [core/engines/oracle.py:406-561](file://core/engines/oracle.py#L406-L561)
- [core/engines/oracle.py:563-659](file://core/engines/oracle.py#L563-L659)
- [core/engines/oracle.py:664-773](file://core/engines/oracle.py#L664-L773)

### 逻辑备份：expdp 与 exp
- expdp（Data Pump）：
  - 全库：FULL=Y。
  - 指定模式：SCHEMAS=schema1,schema2。
  - 输出位置：数据库服务端 DIRECTORY=DATA_PUMP_DIR，本机记录 server-side 逻辑路径，size=0、checksum=""。
  - 远端优先：通过 SSH 在数据库服务器执行 expdp，SFTP 拉回 dmp/log，可计算真实 size/checksum。
- exp（传统）：
  - 支持增量（INCTYPE=INCREMENTAL）与累计增量（INCTYPE=CUMULATIVE）。
  - 输出在本机，可计算 size/checksum。
  - 若 exp 不可用，自动回退为 expdp 全量导出并在 message 中注明。

```mermaid
flowchart TD
Start(["逻辑备份入口"]) --> Mode{"备份类型"}
Mode --> |FULL/SNAPSHOT| Full["expdp FULL=Y<br/>或 SCHEMAS=..."]
Mode --> |INCREMENTAL| Inc["exp INCTYPE=INCREMENTAL"]
Mode --> |DIFFERENTIAL| Diff["exp INCTYPE=CUMULATIVE"]
Full --> RemoteCheck{"是否配置 SSH 远端?"}
Inc --> RemoteCheck
Diff --> RemoteCheck
RemoteCheck --> |是| RemoteExec["远端执行 expdp/exp<br/>SFTP 拉回 dmp/log"]
RemoteCheck --> |否| LocalExec["本机执行 expdp/exp"]
RemoteExec --> CheckFile{"dmp/log 存在?"}
LocalExec --> CalcSize["计算 size/checksum"]
CheckFile --> |是| CalcSize
CheckFile --> |否| Fail["返回失败"]
CalcSize --> Success["返回成功结果"]
Fail --> End(["结束"])
Success --> End
```

**图表来源**
- [core/engines/oracle.py:98-161](file://core/engines/oracle.py#L98-L161)
- [core/engines/oracle.py:162-213](file://core/engines/oracle.py#L162-L213)
- [core/engines/oracle.py:406-561](file://core/engines/oracle.py#L406-L561)

**章节来源**
- [core/engines/oracle.py:98-161](file://core/engines/oracle.py#L98-L161)
- [core/engines/oracle.py:162-213](file://core/engines/oracle.py#L162-L213)
- [core/engines/oracle.py:406-561](file://core/engines/oracle.py#L406-L561)

### 物理备份：RMAN 全量/增量与归档日志
- 全量/增量：
  - 远端优先：通过 SSH 以 oracle 用户执行 RMAN，显式 FORMAT 指定备份路径，避免 db_recovery_file_dest 未配置导致的 ORA-19801。
  - 拉回备份片：按时间戳前缀匹配 .bkp 文件，生成 manifest 清单，首个备份片作为主片计算 checksum。
  - 本机兜底：若无 SSH 且本机有 rman，则直接执行 RMAN 脚本。
- 归档日志备份：
  - 生成 RMAN 脚本：BACKUP ARCHIVELOG ALL NOT BACKED UP DELETE INPUT。
  - 若 rman 不可用，返回 SIMULATED 状态并仅生成脚本。

```mermaid
sequenceDiagram
participant Engine as "OracleEngine"
participant SSH as "SSH/SFTP"
participant OS as "远端操作系统"
participant RMAN as "RMAN"
participant FS as "远端文件系统"
Engine->>SSH : 创建备份目录并赋权 oracle
SSH->>OS : mkdir/chown oracle chmod
Engine->>SSH : 上传 RMAN 脚本
SSH->>OS : su - oracle -c "rman target / @script"
OS->>RMAN : 执行 BACKUP DATABASE/ARCHIVELOG
RMAN->>FS : 写入 .bkp 备份片
Engine->>SSH : SFTP 拉回所有匹配备份片
SSH-->>Engine : 返回本地路径列表与大小
Engine->>Engine : 计算 checksum 与 manifest
```

**图表来源**
- [core/engines/oracle.py:281-400](file://core/engines/oracle.py#L281-L400)
- [core/engines/oracle.py:238-280](file://core/engines/oracle.py#L238-L280)
- [core/engines/oracle.py:729-773](file://core/engines/oracle.py#L729-L773)

**章节来源**
- [core/engines/oracle.py:238-280](file://core/engines/oracle.py#L238-L280)
- [core/engines/oracle.py:281-400](file://core/engines/oracle.py#L281-L400)
- [core/engines/oracle.py:729-773](file://core/engines/oracle.py#L729-L773)

### 恢复与 PITR
- 恢复：
  - 服务端 Data Pump：impdp，从 server-side:DATA_PUMP_DIR/xxx.dmp 恢复。
  - 本机 exp：imp，从本地 dmp 恢复。
  - 跨主机恢复：通过 cross_host 模块在目标主机执行恢复。
- PITR：
  - 生成 RMAN 脚本：SET UNTIL TIME + RESTORE DATABASE + RECOVER DATABASE + ALTER DATABASE OPEN RESETLOGS。
  - 若 rman 不可用，返回 SIMULATED 状态并仅生成脚本。

```mermaid
flowchart TD
Start(["恢复入口"]) --> PathType{"备份路径类型"}
PathType --> |server-side| Impdp["impdp 服务端恢复"]
PathType --> |本地| Imp["imp 本地恢复"]
Impdp --> RunTool["执行 impdp"]
Imp --> RunTool["执行 imp"]
RunTool --> Result{"returncode==0?"}
Result --> |是| Success["返回成功"]
Result --> |否| Fail["返回失败"]
```

**图表来源**
- [core/engines/oracle.py:563-659](file://core/engines/oracle.py#L563-L659)
- [core/engines/oracle.py:664-728](file://core/engines/oracle.py#L664-L728)

**章节来源**
- [core/engines/oracle.py:563-659](file://core/engines/oracle.py#L563-L659)
- [core/engines/oracle.py:664-728](file://core/engines/oracle.py#L664-L728)

### 表空间级别备份与 schemas 过滤
- schemas 过滤：
  - expdp 支持 SCHEMAS=schema1,schema2，用于按模式导出。
  - 当前引擎未直接实现 TABLESPACES 参数；如需表空间级备份，可通过 schema 映射到对应表空间进行近似控制，或在 RMAN 层按表空间选择备份。
- 表空间级 RMAN：
  - 代码中未直接使用 TABLESPACES 参数；如需精确表空间备份，可在 RMAN 脚本中扩展 BACKUP TABLESPACE ...。

**章节来源**
- [core/engines/oracle.py:110-121](file://core/engines/oracle.py#L110-L121)
- [core/engines/oracle.py:425-436](file://core/engines/oracle.py#L425-L436)

### 测试与探针
- 探针脚本用于验证：
  - expdp 在远端以 oracle 用户执行并生成 dmp/log。
  - RMAN 在远端以 oracle 用户执行并报告 schema。
  - su - oracle 下环境变量 PATH/ORACLE_HOME 与 sqlplus/rman/expdp 可用性。
- 测试用例覆盖：
  - 逻辑备份：expdp SCHEMAS=bkptest 或 FULL，SFTP 拉回 dmp。

**章节来源**
- [probe_oracle_expdp.py:40-69](file://probe_oracle_expdp.py#L40-L69)
- [probe_oracle_rman.py:29-45](file://probe_oracle_rman.py#L29-L45)
- [probe_oracle_min.py:19-42](file://probe_oracle_min.py#L19-L42)
- [tests/test_oracle_real_backup.py:6-60](file://tests/test_oracle_real_backup.py#L6-L60)

## 依赖关系分析
- OracleEngine 依赖：
  - 外部工具：expdp、impdp、exp、imp、rman。
  - SSH/SFTP：通过 core.remote_dump 与 core.engines.file._ssh_exec_pipe 执行远端命令与拉回文件。
  - 通用基类：BackupEngine 提供的重试、超时、命令执行、远程优先回退、校验、跨主机恢复。
- 平台集成：
  - 任务调度与记录：由调度器调用 engine.backup()/restore()，成功后触发三级存储复制与保留策略。
  - 插件系统：RMAN 属于数据库自带工具，不在插件市场安装范围；但预检查会探测远端是否具备 rman。

```mermaid
graph LR
O["OracleEngine"] --> T["外部工具<br/>expdp/exp/imp/impdp/rman"]
O --> S["SSH/SFTP<br/>remote_dump/_ssh_exec_pipe"]
O --> B["BackupEngine<br/>重试/超时/远程优先/校验"]
B --> P["平台调度/存储/通知"]
```

**图表来源**
- [core/engines/oracle.py:25-33](file://core/engines/oracle.py#L25-L33)
- [core/engines/oracle.py:281-320](file://core/engines/oracle.py#L281-L320)
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)

**章节来源**
- [core/engines/oracle.py:25-33](file://core/engines/oracle.py#L25-L33)
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)

## 性能与大数据集优化
- 压缩与带宽：
  - 基类提供 pipe_compress/pipe_decompress，优先 zstd，其次 gzip，支持任务级 compress_level 与 bandwidth_limit（KB/s）。
  - 对于大数据集，建议在部署机安装 zstd 以获得更高吞吐与更好压缩率。
- 并行度：
  - expdp 支持 PARALLEL 参数（当前引擎未硬编码），可在任务 extra_options 中扩展传入。
  - RMAN 可使用 PARALLELISM 与 CHANNEL 配置提升吞吐（当前引擎未硬编码），可在 RMAN 脚本中扩展。
- 存储路径规划：
  - expdp 输出在服务端 DATA_PUMP_DIR，需确保该目录存在且授权给执行用户读写。
  - RMAN 备份片建议使用独立磁盘/挂载点，避免与归档日志混放；当前远端固定路径为 /u01/app/oracle/backup，可按环境调整。
- 传输优化：
  - 远端优先策略减少网络往返；SFTP 拉回时按前缀批量匹配备份片，减少 IO 开销。
  - 三级存储复制在备份成功后异步并行复制到 L2/L3，不阻塞主流程。

**章节来源**
- [core/engines/base.py:169-290](file://core/engines/base.py#L169-L290)
- [core/engines/base.py:217-237](file://core/engines/base.py#L217-L237)
- [core/engines/oracle.py:281-400](file://core/engines/oracle.py#L281-L400)
- [README.md:323-334](file://README.md#L323-L334)

## Oracle RAC 与多实例支持
- 服务名解析：
  - 优先 extra_options.service，其次 task.db_name，最后 task.host。
  - 连接串格式 user/password@//host:port/service_name，符合 Oracle 客户端惯例。
- RAC 场景：
  - 当前实现未显式处理 SCAN Listener、VIP、TAF 或 RAC 特定参数（如 INSTANCE_NAME、THREAD、UNDO_TABLESPACE）。
  - 在多实例环境中，建议通过 service_name 指向 RAC 服务，并确保 DNS/tnsnames.ora 正确解析。
- 多实例支持：
  - 当前引擎未提供实例枚举或自动切换逻辑；list_databases() 返回空列表，需手动填写 service/db_name。
  - 探针脚本展示了 ORACLE_SID 与 ORACLE_HOME 的设置方式，适用于单实例或明确 SID 的场景。

**章节来源**
- [core/engines/oracle.py:71-92](file://core/engines/oracle.py#L71-L92)
- [core/engines/oracle.py:653-659](file://core/engines/oracle.py#L653-L659)
- [probe_oracle_rman.py:15-27](file://probe_oracle_rman.py#L15-L27)
- [probe_oracle_min.py:19-24](file://probe_oracle_min.py#L19-L24)

## 版本兼容性、许可证与权限
- 版本兼容性：
  - 引擎基于 Oracle 官方客户端工具（expdp/exp/imp/impdp/rman），兼容常见 Oracle 版本；具体兼容性取决于客户端版本与数据库版本匹配。
  - README 指出 Oracle 客户端需安装到 PATH，缺少时平台以演示模式运行。
- 许可证要求：
  - Data Pump 与 RMAN 为 Oracle 数据库自带功能，受 Oracle 许可证约束；平台本身不引入额外 Oracle 许可证成本，但需遵守 Oracle 许可条款。
- 系统权限：
  - expdp：需在数据库服务端创建 DIRECTORY 对象并授予 READ/WRITE 权限；执行用户需具备 EXP_FULL_DATABASE 或相应角色。
  - RMAN：需以 oracle 用户执行，具备 SYSDBA 或通过操作系统认证；归档日志备份需数据库处于 ARCHIVELOG 模式。
  - SSH/SFTP：备份平台需纳管数据库服务器主机，具备 root 或 oracle 用户权限以创建目录与执行命令。

**章节来源**
- [README.md:120-132](file://README.md#L120-L132)
- [core/engines/oracle.py:5-22](file://core/engines/oracle.py#L5-L22)
- [core/engines/oracle.py:281-325](file://core/engines/oracle.py#L281-L325)
- [skills/oracle-backup/SKILL.md:52-73](file://skills/oracle-backup/SKILL.md#L52-L73)

## 错误处理与故障恢复
- 客户端缺失：
  - 逻辑备份：expdp/exp/imp/impdp 缺失时返回 FAILED，message 明确指出缺失工具。
  - 物理备份：rman 缺失时返回 FAILED，提示通过 SSH 纳管 Oracle 服务器走远端 RMAN。
- 远端执行失败：
  - expdp：若 primary 连接失败，回退 / as sysdba；仍失败则返回 rc 与 stderr 片段。
  - RMAN：检查 returncode 与输出中是否包含 "Finished backup"；否则返回失败。
- 文件缺失：
  - expdp 远端拉回：若 dmp/log 不存在，返回失败并提示路径问题。
  - RMAN 远端拉回：若未找到备份片前缀，返回失败并提示 FORMAT 路径可能不正确。
- 超时与命令不存在：
  - 基类 _run/_run_with_stdin 捕获 TimeoutExpired 与 FileNotFoundError，返回相应 returncode 与消息。
- PITR 与归档备份：
  - 若 rman 不可用，返回 SIMULATED 状态并仅生成脚本，便于后续手动执行。

```mermaid
flowchart TD
Start(["备份/恢复执行"]) --> ToolCheck{"工具可用?"}
ToolCheck --> |否| Missing["返回 FAILED + 缺失工具信息"]
ToolCheck --> |是| RemoteTry["尝试远端执行"]
RemoteTry --> RemoteOK{"远端成功?"}
RemoteOK --> |否| LocalFallback["回退本机执行"]
LocalFallback --> LocalOK{"本机成功?"}
LocalOK --> |否| FinalFail["返回 FAILED + 远程/本机错误摘要"]
LocalOK --> |是| Success["返回 SUCCESS"]
RemoteOK --> |是| Success
```

**图表来源**
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)
- [core/engines/oracle.py:492-507](file://core/engines/oracle.py#L492-L507)
- [core/engines/oracle.py:348-375](file://core/engines/oracle.py#L348-L375)
- [core/engines/base.py:485-540](file://core/engines/base.py#L485-L540)

**章节来源**
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)
- [core/engines/oracle.py:492-507](file://core/engines/oracle.py#L492-L507)
- [core/engines/oracle.py:348-375](file://core/engines/oracle.py#L348-L375)
- [core/engines/base.py:485-540](file://core/engines/base.py#L485-L540)

## 结论
Oracle 引擎在备份平台中提供了完整的逻辑与物理备份能力：
- 逻辑备份通过 expdp/exp 实现，支持全库与模式过滤，远端优先拉回 dmp/log 并计算校验和。
- 物理备份通过 RMAN 实现，支持全量/增量与归档日志备份，远端执行并以 oracle 用户运行，避免权限与环境变量问题。
- 恢复支持 impdp/imp 与跨主机恢复，PITR 通过 RMAN 脚本生成并可执行。
- 当前实现未直接支持表空间级备份与 RAC 高级特性，但可通过 schema 过滤与 service_name 适配部分场景。
- 性能方面，基类提供压缩与限速能力，建议结合 zstd、PARALLELISM、CHANNEL 与合理存储路径规划进行调优。
- 错误处理覆盖客户端缺失、远端失败、文件缺失、超时与命令不存在等常见场景，并提供 SIMULATED 状态便于脚本化与人工干预。