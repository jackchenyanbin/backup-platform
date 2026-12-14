# MySQL引擎实现

<cite>
**本文引用的文件**   
- [core/engines/mysql.py](file://core/engines/mysql.py)
- [core/engines/base.py](file://core/engines/base.py)
- [core/cdc/mysql_binlog.py](file://core/cdc/mysql_binlog.py)
- [core/plugins/manifests/percona-xtrabackup-80.json](file://core/plugins/manifests/percona-xtrabackup-80.json)
- [core/plugins/manifests/percona-xtrabackup-24.json](file://core/plugins/manifests/percona-xtrabackup-24.json)
- [core/plugins/manifests/mariabackup.json](file://core/plugins/manifests/mariabackup.json)
- [core/plugins/manifests/percona-toolkit.json](file://core/plugins/manifests/percona-toolkit.json)
- [api/restore_extras_api.py](file://api/restore_extras_api.py)
- [config.py](file://config.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与容量规划](#性能与容量规划)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：配置与参数速查](#附录配置与参数速查)

## 简介
本技术文档围绕 MySQL/MariaDB 备份引擎的实现，系统说明以下主题：
- 备份策略选择：mysqldump 逻辑备份 vs XtraBackup/MariaBackup 物理备份。
- 客户端工具检测与安装要求（含插件清单）。
- 全量、增量、差异备份的实现方式与参数配置。
- binlog 位置捕获机制与 PITR 时间点恢复。
- 多实例、单库、指定表等高级功能。
- 错误处理策略、性能优化建议与大数据库最佳实践。
- 常见问题定位与解决方案。

## 项目结构
MySQL 备份能力由“引擎层 + CDC 层 + 插件清单 + API”共同组成：
- 引擎层：`core/engines/mysql.py` 实现 MySQL 备份/恢复/校验/合成全量/binlog 抽取/PITR 脚本生成；继承 `core/engines/base.py` 的通用能力（压缩、远程优先回退、命令执行、前置检查等）。
- CDC 层：`core/cdc/mysql_binlog.py` 提供 mysqlbinlog 流式捕获守护，用于准 CDP 与 PITR。
- 插件清单：`core/plugins/manifests/*.json` 描述 xtrabackup、mariabackup、percona-toolkit 等工具的自动安装与验证。
- API 层：`api/restore_extras_api.py` 暴露 PITR 相关接口，并传递 binlog_dir 等上下文。

```mermaid
graph TB
subgraph "引擎层"
M["MySQL 引擎<br/>core/engines/mysql.py"]
B["备份基类<br/>core/engines/base.py"]
end
subgraph "CDC 层"
C["MySQL binlog 守护<br/>core/cdc/mysql_binlog.py"]
end
subgraph "插件清单"
P80["Percona XtraBackup 8.0<br/>percona-xtrabackup-80.json"]
P24["Percona XtraBackup 2.4<br/>percona-xtrabackup-24.json"]
MB["MariaBackup<br/>mariabackup.json"]
PT["Percona Toolkit<br/>percona-toolkit.json"]
end
subgraph "API"
R["PITR 高级恢复 API<br/>api/restore_extras_api.py"]
end
M --> B
M --> C
M --> P80
M --> P24
M --> MB
M --> PT
R --> M
```

**图示来源**
- [core/engines/mysql.py:30-41](file://core/engines/mysql.py#L30-L41)
- [core/engines/base.py:120-142](file://core/engines/base.py#L120-L142)
- [core/cdc/mysql_binlog.py:51-58](file://core/cdc/mysql_binlog.py#L51-L58)
- [core/plugins/manifests/percona-xtrabackup-80.json:1-39](file://core/plugins/manifests/percona-xtrabackup-80.json#L1-L39)
- [core/plugins/manifests/percona-xtrabackup-24.json:1-35](file://core/plugins/manifests/percona-xtrabackup-24.json#L1-L35)
- [core/plugins/manifests/mariabackup.json:1-34](file://core/plugins/manifests/mariabackup.json#L1-L34)
- [core/plugins/manifests/percona-toolkit.json:1-34](file://core/plugins/manifests/percona-toolkit.json#L1-L34)
- [api/restore_extras_api.py:13-59](file://api/restore_extras_api.py#L13-L59)

**章节来源**
- [core/engines/mysql.py:30-41](file://core/engines/mysql.py#L30-L41)
- [core/engines/base.py:120-142](file://core/engines/base.py#L120-L142)
- [core/cdc/mysql_binlog.py:51-58](file://core/cdc/mysql_binlog.py#L51-L58)
- [core/plugins/manifests/percona-xtrabackup-80.json:1-39](file://core/plugins/manifests/percona-xtrabackup-80.json#L1-L39)
- [core/plugins/manifests/percona-xtrabackup-24.json:1-35](file://core/plugins/manifests/percona-xtrabackup-24.json#L1-L35)
- [core/plugins/manifests/mariabackup.json:1-34](file://core/plugins/manifests/mariabackup.json#L1-L34)
- [core/plugins/manifests/percona-toolkit.json:1-34](file://core/plugins/manifests/percona-toolkit.json#L1-L34)
- [api/restore_extras_api.py:13-59](file://api/restore_extras_api.py#L13-L59)

## 核心组件
- MySQLEngine：封装 mysqldump 逻辑备份、xtrabackup/mariabackup 物理备份、恢复、校验、合成全量、binlog 抽取与 PITR 脚本生成。
- BackupEngine（基类）：统一客户端探测、网络重试、管道压缩/解压、远程优先回退、输出目录管理、跨主机恢复等。
- MySQLBinlogDaemon：基于 mysqlbinlog --read-from-remote-server --raw --stop-never 持续拉取 binlog，维护位点与延迟估算。
- 插件清单：定义 xtrabackup、mariabackup、percona-toolkit 的安装包、包管理器命令与安装后验证。

关键职责划分：
- 逻辑备份：mysqldump + mysql，支持分库/分表/仅结构/仅数据、GTID 兼容处理、压缩与限速。
- 物理备份：xtrabackup/mariabackup，支持全量/增量、远端 SSH 执行并打包 tar.gz 拉回、prepare 与临时实例校验。
- PITR：mysqlbinlog 抽取 + pitr_target_time 生成重放脚本；CDC 守护负责持续落盘与轮转促进。

**章节来源**
- [core/engines/mysql.py:30-41](file://core/engines/mysql.py#L30-L41)
- [core/engines/base.py:120-142](file://core/engines/base.py#L120-L142)
- [core/cdc/mysql_binlog.py:51-58](file://core/cdc/mysql_binlog.py#L51-L58)

## 架构总览
MySQL 引擎在运行时遵循“远程优先、失败回退本机”的策略，并在逻辑/物理两条路径上分别调用外部工具完成备份与恢复。

```mermaid
sequenceDiagram
participant U as "调用方"
participant E as "MySQLEngine"
participant S as "SSH 远端"
participant D as "目标 MySQL"
participant T as "外部工具"
U->>E : 调用 backup(backup_type)
alt 物理备份
E->>S : 尝试远端 xtrabackup/mariabackup
S-->>E : 成功/失败
alt 远端失败
E->>E : 回退本机 xtrabackup/mariabackup
end
E->>D : 执行物理备份
D-->>E : 返回结果
else 逻辑备份
E->>S : 尝试远端 mysqldump
S-->>E : 成功/失败
alt 远端失败
E->>E : 回退本机 mysqldump
end
E->>D : 执行逻辑备份
D-->>E : 返回 SQL 流
end
E-->>U : 返回 BackupResult
```

**图示来源**
- [core/engines/mysql.py:139-156](file://core/engines/mysql.py#L139-L156)
- [core/engines/base.py:629-681](file://core/engines/base.py#L629-L681)

## 详细组件分析

### 备份策略选择：mysqldump vs XtraBackup/MariaBackup
- 逻辑备份（mysqldump）：
  - 通过 `_backup_logical_local` / `_backup_logical_remote` 执行，默认启用 GTID_PURGED=OFF（5.6+），支持分库/分表/仅结构/仅数据。
  - 支持压缩算法自动选择（zstd > gzip > none），并可结合 pv 限速。
- 物理备份（XtraBackup/MariaBackup）：
  - 通过 `_backup_physical` / `_backup_physical_remote` 执行，支持全量/增量；远端执行时打包 tar.gz 拉回本地。
  - 物理备份产物可被 `_is_physical_backup` 识别，后续走 prepare 与临时实例校验流程。

```mermaid
flowchart TD
Start(["开始"]) --> Mode{"备份模式"}
Mode --> |物理| Phys["xtrabackup/mariabackup"]
Mode --> |逻辑| Log["mysqldump"]
Phys --> RemotePhys{"远端可用?"}
RemotePhys --> |是| ExecRemotePhys["远端执行物理备份"]
RemotePhys --> |否| ExecLocalPhys["本机执行物理备份"]
Log --> RemoteLog{"远端可用?"}
RemoteLog --> |是| ExecRemoteLog["远端执行 mysqldump"]
RemoteLog --> |否| ExecLocalLog["本机执行 mysqldump"]
ExecRemotePhys --> End(["结束"])
ExecLocalPhys --> End
ExecRemoteLog --> End
ExecLocalLog --> End
```

**图示来源**
- [core/engines/mysql.py:139-156](file://core/engines/mysql.py#L139-L156)
- [core/engines/base.py:629-681](file://core/engines/base.py#L629-L681)

**章节来源**
- [core/engines/mysql.py:159-236](file://core/engines/mysql.py#L159-L236)
- [core/engines/mysql.py:341-462](file://core/engines/mysql.py#L341-L462)
- [core/engines/base.py:195-270](file://core/engines/base.py#L195-L270)

### 客户端工具检测与安装要求
- 逻辑备份必需客户端：mysqldump、mysql。
- 物理备份工具：
  - 本机自带：xtrabackup。
  - 外部插件：percona-xtrabackup-80、percona-xtrabackup-24、mariabackup（任一就绪即可）。
- 插件清单定义了各工具的包管理器安装命令、离线包路径与安装后验证命令。

安装要点：
- Percona XtraBackup 8.0/2.4：apt/yum 或离线 tarball 安装，安装后需将 bin 加入 PATH。
- MariaBackup：apt/yum 安装 mariadb-backup。
- Percona Toolkit：可选，用于校验与诊断。

**章节来源**
- [core/engines/mysql.py:36-40](file://core/engines/mysql.py#L36-L40)
- [core/engines/base.py:310-314](file://core/engines/base.py#L310-L314)
- [core/plugins/manifests/percona-xtrabackup-80.json:1-39](file://core/plugins/manifests/percona-xtrabackup-80.json#L1-L39)
- [core/plugins/manifests/percona-xtrabackup-24.json:1-35](file://core/plugins/manifests/percona-xtrabackup-24.json#L1-L35)
- [core/plugins/manifests/mariabackup.json:1-34](file://core/plugins/manifests/mariabackup.json#L1-L34)
- [core/plugins/manifests/percona-toolkit.json:1-34](file://core/plugins/manifests/percona-toolkit.json#L1-L34)

### 全量、增量、差异备份实现与参数
- 全量备份：
  - 逻辑：mysqldump 导出完整 SQL。
  - 物理：xtrabackup --backup 全量目录。
- 增量备份：
  - 物理：xtrabackup --incremental-basedir=<最近全量>；若无全量基则自动退化全量。
  - 逻辑：mysqldump 不直接做增量，但可通过 binlog 回放实现增量恢复。
- 差异备份：
  - 代码中枚举包含 differential，但当前 MySQL 引擎未实现差异化物理备份分支；若任务传入差异类型，通常按既有逻辑处理或退化到全量。

参数与行为：
- 物理增量：自动查找最近带 `.success` 标记的全量目录作为基；找不到则降级为全量。
- 逻辑增量：mysqldump 在增量模式下追加 `--flush-logs`，配合 binlog 支撑增量恢复。

**章节来源**
- [core/engines/mysql.py:188-206](file://core/engines/mysql.py#L188-L206)
- [core/engines/mysql.py:423-425](file://core/engines/mysql.py#L423-L425)
- [core/engines/base.py:75-86](file://core/engines/base.py#L75-L86)

### binlog 位置捕获与 PITR 时间点恢复
- 抽取 binlog：
  - `backup_binlog` 使用 mysqlbinlog --read-from-remote-server --raw，支持 start_pos/stop_pos/start_datetime/stop_datetime。
  - 抽取成功后写入 .meta.json，记录起止位点/时间、host/port 等元数据。
- PITR 重放脚本：
  - `pitr_target_time` 根据目标时间生成 mysqlbinlog 重放脚本，供 DBA 在生产环境执行。
- CDC 守护：
  - `MySQLBinlogDaemon` 启动 mysqlbinlog --stop-never 持续拉流，维护位点、延迟估算，必要时触发 FLUSH BINARY LOGS 以推进封存周期。

```mermaid
sequenceDiagram
participant A as "API/上层"
participant E as "MySQLEngine"
participant M as "mysqlbinlog"
participant D as "MySQL 源库"
A->>E : backup_binlog(start_pos/stop_pos/datetime)
E->>M : 启动读取远端 binlog
M->>D : 连接并拉取 binlog
D-->>M : 返回 binlog 段
M-->>E : 落盘并生成 .meta.json
E-->>A : 返回抽取结果
A->>E : pitr_target_time(target_dt, binlog_path)
E->>E : 加载 .meta.json
E-->>A : 生成 PITR 重放脚本
```

**图示来源**
- [core/engines/mysql.py:1038-1130](file://core/engines/mysql.py#L1038-L1130)
- [core/engines/mysql.py:1132-1178](file://core/engines/mysql.py#L1132-L1178)
- [core/cdc/mysql_binlog.py:85-130](file://core/cdc/mysql_binlog.py#L85-L130)
- [core/cdc/mysql_binlog.py:221-256](file://core/cdc/mysql_binlog.py#L221-L256)

**章节来源**
- [core/engines/mysql.py:1038-1178](file://core/engines/mysql.py#L1038-L1178)
- [core/cdc/mysql_binlog.py:85-130](file://core/cdc/mysql_binlog.py#L85-L130)
- [core/cdc/mysql_binlog.py:221-256](file://core/cdc/mysql_binlog.py#L221-L256)
- [api/restore_extras_api.py:13-59](file://api/restore_extras_api.py#L13-L59)

### 多实例、单库、排除表等高级功能
- 多实例/全实例：
  - 逻辑备份：extra_options.use_all_db=true 时 mysqldump 使用 --all-databases。
  - 物理备份：xtrabackup 默认对整实例进行物理备份。
- 单库/多库：
  - 逻辑备份：mysqldump --databases db_name；或通过 extra_options.schemas 指定多个库。
- 指定表/排除表：
  - 逻辑备份：extra_options.tables=[...] 指定某库下的若干表；不支持直接排除表，可通过只导出所需表实现等效效果。
- 仅结构/仅数据：
  - 逻辑备份：schema_only=true 加 --no-data；data_only=true 加 --no-create-info。

注意：
- 指定表时 mysqldump 会附加 db_name 与表名列表；未指定表时默认按单库备份。

**章节来源**
- [core/engines/mysql.py:97-110](file://core/engines/mysql.py#L97-L110)
- [core/engines/mysql.py:396-421](file://core/engines/mysql.py#L396-L421)

### 恢复流程与校验
- 恢复入口：
  - 先判断是否为物理备份产物；若是，走 `_restore_physical`（解包/解压 -> prepare -> 临时实例校验）。
  - 否则走 `_restore_local`（mysql 客户端导入），失败再尝试 SSH 远端恢复。
- 物理恢复校验：
  - verify_record 对物理备份尝试 xtrabackup --prepare，对逻辑备份检查 SQL 头。
- 跨主机恢复：
  - restore() 支持 target_host_info 参数，调用基类 `_try_cross_host_restore` 通过 SFTP+SSH 在目标主机执行恢复。

```mermaid
flowchart TD
Start(["恢复入口"]) --> IsPhys{"是否物理备份?"}
IsPhys --> |是| Prep["解包/解压 -> prepare -> 临时实例校验"]
IsPhys --> |否| Local["本机 mysql 恢复"]
Prep --> Ok{"校验通过?"}
Ok --> |是| Done(["成功"])
Ok --> |否| Fail1["失败"]
Local --> LOK{"成功?"}
LOK --> |是| Done
LOK --> |否| Remote["SSH 远端恢复"]
Remote --> ROK{"成功?"}
ROK --> |是| Done
ROK --> |否| Fail2["失败"]
```

**图示来源**
- [core/engines/mysql.py:467-547](file://core/engines/mysql.py#L467-L547)
- [core/engines/mysql.py:616-776](file://core/engines/mysql.py#L616-L776)
- [core/engines/mysql.py:778-825](file://core/engines/mysql.py#L778-L825)
- [core/engines/mysql.py:830-916](file://core/engines/mysql.py#L830-L916)

**章节来源**
- [core/engines/mysql.py:467-547](file://core/engines/mysql.py#L467-L547)
- [core/engines/mysql.py:616-776](file://core/engines/mysql.py#L616-L776)
- [core/engines/mysql.py:778-825](file://core/engines/mysql.py#L778-L825)
- [core/engines/mysql.py:830-916](file://core/engines/mysql.py#L830-L916)

### 合成全量（增量链合并）
- 物理模式：
  - 使用 xtrabackup --prepare --incremental-dir 逐层合并增量至全量基，生成 synthetic_full。
- 逻辑模式：
  - 生成合成全量记录文件（SQL + 增量 binlog 重放占位），保证 BackupSet 链路闭环。

**章节来源**
- [core/engines/mysql.py:926-1033](file://core/engines/mysql.py#L926-L1033)

## 依赖关系分析
- MySQLEngine 依赖：
  - 外部工具：mysqldump、mysql、xtrabackup/mariabackup、mysqlbinlog。
  - Python 标准库与可选 zstandard 模块（用于 zstd 压缩/解压）。
  - 插件清单：percona-xtrabackup-80/24、mariabackup、percona-toolkit。
- CDC 依赖：
  - mysqlbinlog 为主路径；mysql-replication 为可选依赖，用于位点精确探测。

```mermaid
graph LR
ME["MySQLEngine"] --> MC["mysqldump/mysql"]
ME --> XB["xtrabackup/mariabackup"]
ME --> MBG["mysqlbinlog"]
ME --> ZS["zstandard(可选)"]
ME --> PL["插件清单(JSON)"]
CDC["MySQLBinlogDaemon"] --> MBG
CDC --> MR["mysql-replication(可选)"]
```

**图示来源**
- [core/engines/mysql.py:36-40](file://core/engines/mysql.py#L36-L40)
- [core/engines/mysql.py:1052-1057](file://core/engines/mysql.py#L1052-L1057)
- [core/cdc/mysql_binlog.py:51-58](file://core/cdc/mysql_binlog.py#L51-L58)
- [core/cdc/mysql_binlog.py:36-48](file://core/cdc/mysql_binlog.py#L36-L48)
- [core/plugins/manifests/percona-xtrabackup-80.json:1-39](file://core/plugins/manifests/percona-xtrabackup-80.json#L1-L39)
- [core/plugins/manifests/mariabackup.json:1-34](file://core/plugins/manifests/mariabackup.json#L1-L34)
- [core/plugins/manifests/percona-toolkit.json:1-34](file://core/plugins/manifests/percona-toolkit.json#L1-L34)

**章节来源**
- [core/engines/mysql.py:36-40](file://core/engines/mysql.py#L36-L40)
- [core/engines/mysql.py:1052-1057](file://core/engines/mysql.py#L1052-L1057)
- [core/cdc/mysql_binlog.py:51-58](file://core/cdc/mysql_binlog.py#L51-L58)
- [core/cdc/mysql_binlog.py:36-48](file://core/cdc/mysql_binlog.py#L36-L48)
- [core/plugins/manifests/percona-xtrabackup-80.json:1-39](file://core/plugins/manifests/percona-xtrabackup-80.json#L1-L39)
- [core/plugins/manifests/mariabackup.json:1-34](file://core/plugins/manifests/mariabackup.json#L1-L34)
- [core/plugins/manifests/percona-toolkit.json:1-34](file://core/plugins/manifests/percona-toolkit.json#L1-L34)

## 性能与容量规划
- 压缩算法：
  - 默认优先 zstd（系统二进制或 Python 库），兜底 gzip；关闭压缩返回 none。
  - 可通过 compress_level 控制级别（物理备份上限 19，逻辑备份跟随引擎默认）。
- 带宽限速：
  - 通过 bandwidth_limit（KB/s）与 pv 管道限速；缺 pv 时跳过限速。
- I/O 与吞吐：
  - 逻辑备份使用管道压缩，避免中间大文件；物理备份支持并行线程（如 xtrabackup --compress-threads）。
- 大数据库最佳实践：
  - 优先物理备份（XtraBackup/MariaBackup），减少锁与停机窗口。
  - 合理设置 binlog 轮转与 PITR 封存间隔，降低日志膨胀风险。
  - 使用远端执行（SSH）减轻备份平台 IO 压力。

[本节为通用指导，不直接分析具体文件]

## 故障排查指南
- 客户端缺失：
  - 逻辑备份缺少 mysqldump/mysql；物理备份缺少 xtrabackup/mariabackup；binlog 抽取缺少 mysqlbinlog。
  - 解决：通过插件清单安装对应工具，或将 bin 加入 PATH。
- 连接/网络错误：
  - 基类提供网络重试装饰器，对 connection/timeout/refused 等错误指数退避重试。
- GTID 冲突：
  - 恢复前会尝试 RESET MASTER / RESET BINARY LOGS AND GTID_EXECUTION，避免 1840 错误。
- 物理恢复失败：
  - 检查 xtrabackup --prepare 输出；确认临时 mysqld 启动与 socket 连通性。
- 远端执行失败：
  - 检查 SSH 连通性与远端工具可用性；查看 _try_remote_then_local 的回退日志。

**章节来源**
- [core/engines/base.py:28-72](file://core/engines/base.py#L28-L72)
- [core/engines/mysql.py:571-583](file://core/engines/mysql.py#L571-L583)
- [core/engines/mysql.py:616-776](file://core/engines/mysql.py#L616-L776)
- [core/engines/base.py:629-681](file://core/engines/base.py#L629-L681)

## 结论
MySQL 引擎通过统一的抽象基类与可扩展的插件体系，实现了逻辑与物理两种备份路径，并配套 binlog 捕获与 PITR 能力。推荐生产场景优先采用物理备份（XtraBackup/MariaBackup），并结合 CDC 守护实现准 CDP；逻辑备份适用于小库、快速迁移或跨版本迁移。通过合理的压缩、限速与远端执行策略，可在保障一致性的同时提升备份效率与可靠性。

[本节为总结性内容，不直接分析具体文件]

## 附录：配置与参数速查
- 备份模式：
  - backup_mode：logical | physical（默认 logical）。
- 压缩与限速：
  - compress：开启/关闭压缩。
  - compress_level：压缩级别（物理备份上限 19）。
  - bandwidth_limit：KB/s 限速（依赖 pv）。
- 逻辑备份扩展选项（extra_options）：
  - use_all_db：全实例。
  - schemas：多库。
  - tables：指定表。
  - schema_only/data_only：仅结构/仅数据。
  - gtid_purged：保留 GTID_PURGED（默认 OFF）。
- PITR：
  - backup_binlog：start_pos/stop_pos/start_datetime/stop_datetime。
  - pitr_target_time：target_dt + binlog_path（.sql 或 .meta.json）。
  - CDC：RT_DB_SEAL_INTERVAL_SEC、RT_DB_FLUSH_LOGS 影响轮转与 RPO。

**章节来源**
- [core/engines/base.py:151-157](file://core/engines/base.py#L151-L157)
- [core/engines/base.py:195-237](file://core/engines/base.py#L195-L237)
- [core/engines/mysql.py:97-110](file://core/engines/mysql.py#L97-L110)
- [core/engines/mysql.py:396-421](file://core/engines/mysql.py#L396-L421)
- [core/engines/mysql.py:1038-1178](file://core/engines/mysql.py#L1038-L1178)
- [config.py:106-146](file://config.py#L106-L146)