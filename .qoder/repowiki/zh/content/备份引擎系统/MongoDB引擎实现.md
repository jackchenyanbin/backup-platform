# MongoDB引擎实现

<cite>
**本文引用的文件**   
- [core/engines/mongodb.py](file://core/engines/mongodb.py)
- [core/engines/base.py](file://core/engines/base.py)
- [core/cross_host.py](file://core/cross_host.py)
- [skills/mongodb-backup/SKILL.md](file://skills/mongodb-backup/SKILL.md)
- [config.py](file://config.py)
- [core/scheduler.py](file://core/scheduler.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与优化](#性能与优化)
8. [运维最佳实践](#运维最佳实践)
9. [故障诊断](#故障诊断)
10. [结论](#结论)

## 引言
本文件面向 MongoDB 备份引擎的技术实现，聚焦以下目标：
- 说明 mongodump 逻辑备份与恢复流程。
- 解释远程优先执行、归档流压缩、跨主机恢复等机制。
- 明确增量/差异备份在 MongoDB 场景下的回退策略。
- 梳理认证参数、目标库映射、压缩算法选择等关键配置。
- 给出分片集群、事务一致性、副本集切换等高级能力的现状与建议。
- 提供监控指标、可观测性与常见故障定位方法。

MongoDB 引擎采用“外围 API 集成”模式，通过调用官方工具 mongodump / mongorestore 完成逻辑备份与恢复；物理备份能力由外部插件 mongodb-database-tools 声明预留，但当前默认路径仍为逻辑导出。

**章节来源**
- [core/engines/mongodb.py:1-14](file://core/engines/mongodb.py#L1-L14)
- [skills/mongodb-backup/SKILL.md:1-35](file://skills/mongodb-backup/SKILL.md#L1-L35)

## 项目结构
MongoDB 相关代码主要分布在以下位置：
- 引擎实现：`core/engines/mongodb.py`
- 通用引擎基类与结果模型：`core/engines/base.py`
- 跨主机恢复辅助：`core/cross_host.py`
- 技能文档与能力说明：`skills/mongodb-backup/SKILL.md`
- 全局配置（含默认压缩开关）：`config.py`
- 任务调度与记录落库：`core/scheduler.py`

```mermaid
graph TB
subgraph "备份平台"
Engine["MongoEngine<br/>逻辑备份/恢复"]
Base["BackupEngine<br/>通用基类"]
CrossHost["cross_host.py<br/>跨主机恢复"]
Config["config.py<br/>全局配置"]
Scheduler["scheduler.py<br/>任务调度/落库"]
end
subgraph "外部工具"
Mongodump["mongodump"]
Mongorestore["mongorestore"]
Zstd["zstd/gzip"]
end
subgraph "MongoDB 实例"
RS["副本集"]
Shard["分片集群"]
end
Engine --> Base
Engine --> Mongodump
Engine --> Mongorestore
Engine --> Zstd
Engine --> Config
Engine --> Scheduler
Engine --> CrossHost
Mongodump --> RS
Mongodump --> Shard
Mongorestore --> RS
Mongorestore --> Shard
```

**图表来源**
- [core/engines/mongodb.py:25-32](file://core/engines/mongodb.py#L25-L32)
- [core/engines/base.py:120-142](file://core/engines/base.py#L120-L142)
- [core/cross_host.py:105-116](file://core/cross_host.py#L105-L116)
- [config.py:83-106](file://config.py#L83-L106)
- [core/scheduler.py:328-357](file://core/scheduler.py#L328-L357)

**章节来源**
- [core/engines/mongodb.py:25-32](file://core/engines/mongodb.py#L25-L32)
- [core/engines/base.py:120-142](file://core/engines/base.py#L120-L142)
- [core/cross_host.py:1-20](file://core/cross_host.py#L1-L20)
- [skills/mongodb-backup/SKILL.md:48-50](file://skills/mongodb-backup/SKILL.md#L48-L50)

## 核心组件
- MongoEngine：MongoDB 专用备份恢复引擎，封装 mongodump / mongorestore 调用、认证参数拼接、归档解压、远程优先执行等逻辑。
- BackupEngine：所有数据库引擎的抽象基类，提供客户端检测、网络重试、命令执行、压缩管道、校验、跨主机恢复等通用能力。
- cross_host：跨主机恢复辅助模块，负责 SFTP 上传与 SSH 远端执行恢复命令。
- SKILL.md：MongoDB 备份技能文档，描述支持能力、依赖、API 与使用建议。

关键职责划分：
- MongoEngine 专注 MongoDB 语义（认证库、归档扩展名、--drop 恢复）。
- BackupEngine 统一处理失败重试、超时、环境变量注入、压缩算法选择。
- cross_host 统一处理目标主机的连接、上传与命令构造。

**章节来源**
- [core/engines/mongodb.py:25-32](file://core/engines/mongodb.py#L25-L32)
- [core/engines/base.py:120-142](file://core/engines/base.py#L120-L142)
- [core/cross_host.py:105-116](file://core/cross_host.py#L105-L116)
- [skills/mongodb-backup/SKILL.md:15-35](file://skills/mongodb-backup/SKILL.md#L15-L35)

## 架构总览
MongoDB 备份恢复的整体流程如下：

```mermaid
sequenceDiagram
participant User as "用户/调度器"
participant Engine as "MongoEngine"
participant Base as "BackupEngine"
participant Remote as "SSH 备份机/数据库服务器"
participant Tools as "mongodump/mongorestore"
participant DB as "MongoDB 实例"
User->>Engine : 创建并执行备份任务
Engine->>Base : _try_remote_then_local()
alt 存在 SSH 主机
Base->>Remote : 探测工具/执行远程备份
Remote->>Tools : mongodump --archive
Tools->>DB : 读取数据
Remote-->>Engine : 返回归档字节流
else 无 SSH 或远端失败
Engine->>Tools : mongodump --out <dir>
Tools->>DB : 读取数据
end
Engine-->>User : 返回 BackupResult(路径/大小/耗时/消息)
Note over Engine,DB : 恢复时同理，优先远端 mongorestore，否则本地恢复
```

**图表来源**
- [core/engines/mongodb.py:51-65](file://core/engines/mongodb.py#L51-L65)
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)
- [core/engines/mongodb.py:92-169](file://core/engines/mongodb.py#L92-L169)

**章节来源**
- [core/engines/mongodb.py:51-65](file://core/engines/mongodb.py#L51-L65)
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)

## 详细组件分析

### MongoEngine：逻辑备份与恢复
- 备份入口 backup()：
  - 演示模式与 DEMO_MODE 下直接返回仿真失败结果。
  - 优先尝试远程执行（SSH 备份机/数据库服务器），失败回退本机。
- 远程备份 _backup_remote()：
  - 通过 remote_dump.remote_db_dump 拉取归档流，按是否压缩写入 .archive 或 .archive.zst。
  - 固定使用 zstd 作为远端压缩算法（受 COMPRESS_BY_DEFAULT 控制）。
- 本机备份 _backup_local()：
  - 检查客户端 mongodump/mongorestore 是否存在。
  - 构造 mongodump 命令，包含 host/port/username/password/db_name。
  - 从 extra_options.authSource 追加 --authenticationDatabase。
  - 输出目录模式 --out {ts}，可选 --gzip。
  - 对 incremental/differential 类型自动降级为全量，并在 message 中提示 oplog/PITR 方案。
- 恢复 restore()：
  - 支持跨主机恢复（target_host_info），内部委托 _try_cross_host_restore。
  - 支持 .archive/.archive.gz/.archive.zst 三种归档格式，zstd/gzip 先解压再喂给 mongorestore --archive。
  - 非归档目录模式直接传入目录路径。
  - 始终使用 --drop 先删后恢复，并通过 target_db 指定目标库。
  - 同样支持 authSource 参数拼接。

```mermaid
flowchart TD
Start(["备份入口"]) --> DemoCheck{"demo_only 或 DEMO_MODE?"}
DemoCheck --> |是| SimFail["返回仿真失败"]
DemoCheck --> |否| TryRemote["优先远程执行"]
TryRemote --> RemoteOk{"远程成功?"}
RemoteOk --> |是| RemoteDone["返回远程归档结果"]
RemoteOk --> |否| LocalBackup["本机 mongodump"]
LocalBackup --> AuthArgs["拼接 authenticationDatabase"]
AuthArgs --> OutDir["--out {ts}"]
OutDir --> Compress{"compress=1 ?"}
Compress --> |是| Gzip["--gzip"]
Compress --> |否| NoGzip["不压缩"]
Gzip --> RunDump["执行 mongodump"]
NoGzip --> RunDump
RunDump --> Result["返回 BackupResult"]
```

**图表来源**
- [core/engines/mongodb.py:51-65](file://core/engines/mongodb.py#L51-L65)
- [core/engines/mongodb.py:92-169](file://core/engines/mongodb.py#L92-L169)

**章节来源**
- [core/engines/mongodb.py:34-49](file://core/engines/mongodb.py#L34-L49)
- [core/engines/mongodb.py:51-65](file://core/engines/mongodb.py#L51-L65)
- [core/engines/mongodb.py:67-90](file://core/engines/mongodb.py#L67-L90)
- [core/engines/mongodb.py:92-169](file://core/engines/mongodb.py#L92-L169)
- [core/engines/mongodb.py:171-275](file://core/engines/mongodb.py#L171-L275)

### 备份类型与一致性语义
- 支持的备份类型：
  - FULL：唯一原生支持。
  - INCREMENTAL / DIFFERENTIAL：自动回退为 FULL，并在 message 中提示改用 oplog 重放或 PITR。
- 一致性保证：
  - mongodump 逻辑备份基于快照式读取集合数据，不保证跨集合/跨库的事务级一致性；如需强一致，应结合应用层事务边界或时间点恢复。
  - 平台未内置事务一致性捕获逻辑，也不直接操作 oplog。

```mermaid
stateDiagram-v2
[*] --> Full : "FULL"
[*] --> FallbackFull : "INCREMENTAL/DIFFERENTIAL"
FallbackFull --> Full : "回退为全量"
Full --> Done : "mongodump 成功"
FallbackFull --> Done : "mongodump 成功"
```

**图表来源**
- [core/engines/mongodb.py:128-132](file://core/engines/mongodb.py#L128-L132)
- [skills/mongodb-backup/SKILL.md:27-35](file://skills/mongodb-backup/SKILL.md#L27-L35)

**章节来源**
- [core/engines/mongodb.py:128-132](file://core/engines/mongodb.py#L128-L132)
- [skills/mongodb-backup/SKILL.md:27-35](file://skills/mongodb-backup/SKILL.md#L27-L35)

### 认证机制与额外选项
- 密码传递：遵循 MongoDB 官方惯例，命令行显式传入 --password。
- 认证库：通过 extra_options.authSource 追加 --authenticationDatabase。
- 环境变量：基类在执行命令前注入解密后的密码到 DB_BACKUP_PASSWORD，避免明文出现在进程参数中（注意：MongoEngine 仍按 mongo 惯例使用 --password）。

```mermaid
classDiagram
class MongoEngine {
+_parse_extra_options() dict
+_build_auth_args(cmd) list
+backup(backup_type) BackupResult
+restore(backup_path, **kwargs) BackupResult
}
class BackupEngine {
+check_client() (bool,str)
+_run(cmd, env_extra, timeout, input_file) dict
+pipe_compress(algo, level) list
+pipe_decompress(algo) list
}
MongoEngine --> BackupEngine : "继承"
```

**图表来源**
- [core/engines/mongodb.py:34-49](file://core/engines/mongodb.py#L34-L49)
- [core/engines/base.py:485-515](file://core/engines/base.py#L485-L515)

**章节来源**
- [core/engines/mongodb.py:34-49](file://core/engines/mongodb.py#L34-L49)
- [core/engines/base.py:485-515](file://core/engines/base.py#L485-L515)

### 远程优先与跨主机恢复
- 远程优先：
  - 若任务配置了 SSH 主机，则优先在远端执行 mongodump --archive，并将归档流拉回本地落盘。
  - 远端失败（网络错误、工具缺失等）会按 BACKUP_RETRY_MAX/BACKUP_RETRY_DELAY 进行指数退避重试，最终回退本机。
- 跨主机恢复：
  - 当 restore() 收到 target_host_info，将走 cross_host.cross_host_restore。
  - 流程：SFTP 上传备份文件到目标主机 /tmp，SSH 执行 mongorestore --archive。
  - MongoDB 跨主机恢复命令固定使用 --gzip --archive={remote_pkg}。

```mermaid
sequenceDiagram
participant Engine as "MongoEngine.restore"
participant Cross as "cross_host.cross_host_restore"
participant Target as "目标主机"
participant Restore as "mongorestore"
Engine->>Cross : 传入 backup_path, target_host_info, target_db
Cross->>Target : SFTP 上传备份文件
Cross->>Target : SSH 执行 mongorestore --gzip --archive
Target-->>Cross : 返回执行结果
Cross-->>Engine : ok/message/rc
Engine-->>Engine : 包装为 BackupResult
```

**图表来源**
- [core/engines/mongodb.py:181-185](file://core/engines/mongodb.py#L181-L185)
- [core/cross_host.py:105-170](file://core/cross_host.py#L105-L170)
- [core/cross_host.py:254-258](file://core/cross_host.py#L254-L258)

**章节来源**
- [core/engines/base.py:628-681](file://core/engines/base.py#L628-L681)
- [core/engines/mongodb.py:171-185](file://core/engines/mongodb.py#L171-L185)
- [core/cross_host.py:105-170](file://core/cross_host.py#L105-L170)
- [core/cross_host.py:254-258](file://core/cross_host.py#L254-L258)

### 归档与压缩
- 远程归档：
  - 远端强制使用 zstd 压缩（受 COMPRESS_BY_DEFAULT 控制），落盘为 .archive.zst。
- 本机归档：
  - 本机逻辑备份默认输出目录模式 --out {ts}，可选 --gzip。
- 恢复解压：
  - 支持 .archive.zst 与 .archive.gz 两种历史归档，先解压为 .archive 再交给 mongorestore --archive。
- 压缩算法选择：
  - 基类提供 pipe_compress/pipe_decompress，优先级：zstd 系统二进制 > zstandard Python 库 > gzip Python 标准库。

```mermaid
flowchart TD
In[".archive.zst / .archive.gz / .archive"] --> Detect{"扩展名判断"}
Detect --> |zst| ZstdDec["zstd 解压"]
Detect --> |gz| GzipDec["gzip 解压"]
Detect --> |archive| Pass["直接透传"]
ZstdDec --> Feed["mongorestore --archive"]
GzipDec --> Feed
Pass --> Feed
```

**图表来源**
- [core/engines/mongodb.py:203-239](file://core/engines/mongodb.py#L203-L239)
- [core/engines/base.py:195-201](file://core/engines/base.py#L195-L201)
- [core/engines/base.py:239-290](file://core/engines/base.py#L239-L290)

**章节来源**
- [core/engines/mongodb.py:203-239](file://core/engines/mongodb.py#L203-L239)
- [core/engines/base.py:195-201](file://core/engines/base.py#L195-L201)
- [core/engines/base.py:239-290](file://core/engines/base.py#L239-L290)

### 分片集群、副本集与事务一致性
- 分片集群：
  - 当前实现未针对 config server / mongos / shard 做差异化处理；备份目标为 mongodump 能连接的地址（通常为 mongos 或特定 shard）。
  - 建议在 mongos 上执行以获取全局视图，或在分片维度分别备份。
- 副本集：
  - 可从 secondary 执行只读备份以减少主节点压力；需确保认证与 readPreference 正确。
- 事务一致性：
  - mongodump 不提供跨集合/跨库事务一致性保证；如需强一致，建议结合应用事务边界或 PITR。
- 增量/差异：
  - 平台对 MongoDB 的 incremental/differential 统一回退为 full，并在 message 中提示 oplog/PITR。

**章节来源**
- [core/engines/mongodb.py:128-132](file://core/engines/mongodb.py#L128-L132)
- [skills/mongodb-backup/SKILL.md:64-71](file://skills/mongodb-backup/SKILL.md#L64-L71)

### 兼容性考虑
- 客户端工具：
  - required_clients = ["mongodump", "mongorestore"]，由 base.check_client 检测 PATH。
- 物理备份插件：
  - physical_external_plugins = ["mongodb-database-tools"]，用于未来物理备份扩展。
- 版本兼容：
  - 当前未实现 MongoDB 版本探测与差异化行为；恢复侧也未根据版本调整命令。
- 认证库：
  - 通过 extra_options.authSource 动态追加 --authenticationDatabase。

**章节来源**
- [core/engines/mongodb.py:28-32](file://core/engines/mongodb.py#L28-L32)
- [core/engines/base.py:310-314](file://core/engines/base.py#L310-L314)
- [core/engines/mongodb.py:43-49](file://core/engines/mongodb.py#L43-L49)

## 依赖关系分析

```mermaid
graph LR
MongoEngine["MongoEngine"] --> Base["BackupEngine"]
MongoEngine --> Config["config.py"]
MongoEngine --> Scheduler["scheduler.py"]
MongoEngine --> CrossHost["cross_host.py"]
Base --> Subprocess["subprocess"]
Base --> OS["os/shutil"]
CrossHost --> Paramiko["paramiko"]
```

**图表来源**
- [core/engines/mongodb.py:15-22](file://core/engines/mongodb.py#L15-L22)
- [core/engines/base.py:13-25](file://core/engines/base.py#L13-L25)
- [core/cross_host.py:21-24](file://core/cross_host.py#L21-L24)

**章节来源**
- [core/engines/mongodb.py:15-22](file://core/engines/mongodb.py#L15-L22)
- [core/engines/base.py:13-25](file://core/engines/base.py#L13-L25)
- [core/cross_host.py:21-24](file://core/cross_host.py#L21-L24)

## 性能与优化
- 远程优先执行：
  - 减少备份平台与数据库之间的网络开销，利用数据库服务器本地 I/O 优势。
- 压缩算法：
  - 默认启用压缩（COMPRESS_BY_DEFAULT=true），优先 zstd，其次 gzip。
  - 可通过 compress_level 控制压缩级别（基类属性）。
- 带宽限速：
  - 支持 bandwidth_limit（KB/s），底层通过 pv 限速管道（若可用）。
- 并行导出：
  - 当前 MongoEngine 未启用 mongodump 的并行导出参数；如需提升吞吐，可在后续版本扩展 --numParallelCollections 等参数。
- 归档 vs 目录：
  - 远程归档更利于传输与存储；本机目录模式便于调试与选择性恢复。

**章节来源**
- [config.py:83-106](file://config.py#L83-L106)
- [core/engines/base.py:195-237](file://core/engines/base.py#L195-L237)
- [core/engines/mongodb.py:67-90](file://core/engines/mongodb.py#L67-L90)

## 运维最佳实践
- 副本集切换：
  - 建议在副本集主节点稳定期执行备份；必要时切换到 secondary 执行只读备份以降低主节点压力。
- 主从同步：
  - 备份期间避免大规模写放大；如可能，配合业务低峰期执行。
- 数据一致性验证：
  - 使用 verify_record 进行基础校验（文件大小、SHA256）。
  - 建议定期演练恢复，验证数据完整性与业务可用性。
- 目标服务器配置：
  - 确保目标主机已安装 mongorestore，且磁盘空间充足。
  - 跨主机恢复需配置目标主机 SSH 凭据（密码或私钥）。
- 安全与审计：
  - 谨慎管理 --password 与认证库；建议使用最小权限账户。
  - 审计日志中会脱敏 DB_BACKUP_PASSWORD，但仍需注意命令行可见性。

**章节来源**
- [core/engines/base.py:435-479](file://core/engines/base.py#L435-L479)
- [core/cross_host.py:26-49](file://core/cross_host.py#L26-L49)
- [core/engines/base.py:485-515](file://core/engines/base.py#L485-L515)

## 故障诊断
常见问题与定位要点：
- 客户端缺失：
  - 现象：提示缺少 mongodump/mongorestore。
  - 处理：安装 mongodb-database-tools 并确保 PATH 可找到。
- 认证失败：
  - 现象：mongodump/mongorestore 报认证错误。
  - 处理：确认 username/password/authSource 正确；必要时使用 URI 连接串方式。
- 远程不可用：
  - 现象：远程执行失败，回退本机也失败。
  - 处理：检查 SSH 连通性、远端工具、防火墙与 SELinux。
- 归档解压失败：
  - 现象：.archive.zst/.archive.gz 解压报错。
  - 处理：确认 zstd/gzip 可用；检查文件是否损坏。
- 恢复失败：
  - 现象：mongorestore 返回码非零。
  - 处理：查看 stderr；确认目标库权限、端口、--drop 影响范围。

可观测指标与日志：
- BackupResult.message/stdout/stderr：包含命令执行结果与错误信息。
- scheduler 落库字段：duration_sec、size_bytes、checksum、status、message。
- 跨主机恢复：stdout_tail/stderr_tail 保留最后日志片段。

**章节来源**
- [core/engines/mongodb.py:92-169](file://core/engines/mongodb.py#L92-L169)
- [core/engines/mongodb.py:203-275](file://core/engines/mongodb.py#L203-L275)
- [core/scheduler.py:328-357](file://core/scheduler.py#L328-L357)
- [core/cross_host.py:155-170](file://core/cross_host.py#L155-L170)

## 结论
MongoDB 引擎在当前实现中以逻辑备份为主，通过 mongodump/mongorestore 完成全量备份与恢复，具备远程优先执行、归档压缩、跨主机恢复与基础校验能力。增量/差异备份在 MongoDB 场景下统一回退为全量，并建议结合 oplog/PITR 实现时间点恢复。对于分片集群与事务一致性，当前未内置差异化处理与强一致保障，需在运维层面通过连接点选择与恢复演练来弥补。未来可扩展并行导出、版本探测、物理备份插件集成等能力，以提升吞吐与兼容性。