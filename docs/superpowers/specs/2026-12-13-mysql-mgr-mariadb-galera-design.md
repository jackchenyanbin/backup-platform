# MySQL MGR + MariaDB Galera 集群部署设计

- 日期：2026-12-13
- 状态：已批准（方案 A：原模块加模式）；探测完成，结论见 §2
- 目标版本：3.8.0

## 1. 背景与目标

mysql 现有 single/master_slave（GTID 主从），mariadb 仅 single。本次为两者增加**同步集群**部署模式：

- **MySQL MGR**（Group Replication）：3 节点固定、单主模式（single-primary），组复制同步认证
- **MariaDB Galera Cluster**：3 节点固定、多主同步（wsrep），SST 用 rsync

技术事实：MGR 是 MySQL 官方插件，MariaDB 不支持；Galera 是 MariaDB 生态对等方案（用户已确认此分支）。

架构原则（沿用）：组件独立模块、公共能力收敛 deploykit/common.py；预览与部署同一渲染来源；
不兼容项如实记录。参照 mongodb deploy_replica / opengauss openssl10 私有 lib 现成范式。

## 2. 真机探测结论（Rocky 10，192.168.100.134，2026-12-13）

| 项 | 结论 | 证据 |
|---|---|---|
| MGR 插件 | ✅ minimal 包自带 `lib/plugin/group_replication.so`（3.4MB） | tmp_mgr_probe.py |
| MGR openssl 依赖 | ✅ openssl1.1 由包内 `lib/private` RUNPATH 自解析，EL10 零额外配方 | ldd 无 not found |
| Galera 库 | ✅ bintar 自带 `lib/libgalera_smm.so` + `bin/galera_new_cluster` | tmp_galera_probe.py |
| **Galera 不兼容点** | ⚠️ galera 库依赖 `libssl.so.10/libcrypto.so.10`（openssl 1.0），EL10 仅 openssl3 → not found | ldd 实测 |
| 不兼容解法 | ✅ 复用 openGauss 配方：Ali vault openssl-libs-1.0.2k-26.el7_9 rpm → rpm2cpio 提取 so.10 入私有 lib + LD_LIBRARY_PATH；ldd 全解析，与系统 openssl3 共存无冲突 | tmp_galera_probe2.py |
| mysqld（mariadb） | ✅ 本身无 openssl10 依赖（仅 galera 库需要） | ldd MYSQLD_LDD_CLEAN |
| rsync（SST） | ✅ 目标机已装；DEPS 仍补 rsync 防缺失 | command -v rsync |
| SSL10 rpm 源 | ✅ Ali centos-vault 可达（1.2MB），同 openGauss 已验证源 | probe2 下载成功 |

**不兼容记录**：Galera 库 openssl10 依赖为唯一不兼容点，私有 lib 配方解决（不动系统 openssl3，
卸载随安装目录清理）；MGR 无 incompatibility。

## 3. MySQL MGR 设计（deploykit/components/mysql.py）

### 3.1 模式与表单
- `MODES["mgr"]`：label「MGR 集群」，hosts min=3 max=3，role「mgr」，stage_weights {"hosts":100}
- FORM modes 追加 "mgr"；无新增必填字段：
  - 组通信端口 = port+1 自动派生（同 qdrant grpc 先例），不新增表单字段
  - `mgr_group_name`：build_config 在 mgr 模式生成 uuid4 存 config（预览/部署同源）
- `_validate_params`：mgr 模式校验 hosts 恰 3 台（common.validate_params 已按 MODES 约束）

### 3.2 配置渲染（render_my_cnf 扩展）
签名加 `mgr_ip=None`；非 None 时追加 MGR 段（基础段已有 GTID/ROW/server-id）：
```
plugin-load-add=group_replication.so
log_replica_updates=ON
binlog_checksum=NONE
relay-log=relay-bin
report_host=<mgr_ip>
loose-group_replication_group_name=<config mgr_group_name>
loose-group_replication_start_on_boot=OFF
loose-group_replication_local_address=<mgr_ip>:<port+1>
loose-group_replication_group_seeds=<3 节点 ip:port+1 逗号串>
loose-group_replication_ip_allowlist=<3 节点 ip 逗号串>
loose-group_replication_single_primary_mode=ON
```
- CONF_RULES 追加 `mysql_mgr_conf`（readonly，modes=["mgr"]）；preview mgr 模式仅输出 mysql_mgr_conf（node1 视角，含 MGR 段）+ 说明「server-id/local_address 逐台派生」
- CONF_RULES["mysql_conf"] 加 modes=["single","master_slave"]（mgr 模式不输出可编辑主配置，MGR 段逐台不同、编辑易错）

### 3.3 编排 deploy_mgr
1. 逐台 `deploy_one(config, role="mgr", host=ip, server_id=i)`：复用安装/兼容库/初始化/systemd/账号
   （role="mgr" 分支：conf 用 mgr_ip 渲染；账号初始化同主库含 repl 用户；**不建主从复制、不设 read_only**——MGR 插件自管 secondary 只读）
2. 每台建恢复通道凭据：`CHANGE REPLICATION SOURCE TO SOURCE_USER='<REPL_USER>', SOURCE_PASSWORD='<pwd>', GET_SOURCE_PUBLIC_KEY=1 FOR CHANNEL 'group_replication_recovery'`
3. 首节点 bootstrap：`SET GLOBAL group_replication_bootstrap_group=ON; START GROUP_REPLICATION; SET GLOBAL group_replication_bootstrap_group=OFF`
4. 其余节点 `START GROUP_REPLICATION`，轮询 `performance_schema.replication_group_members` 至本行 ONLINE
5. 验证：3 行全 ONLINE + 主节点建表写、从节点读（跨节点同步断言）
- 防火墙：firewall_open [port, port+1]
- 失败语义：首节点失败则其余标记 failed 跳过（同 deploy_master_slave）

### 3.4 状态/卸载/离线
- query_status mgr 分支：replication_group_members 表 + 主成员（group_replication_primary_member）
- teardown：卸载前置 `STOP GROUP_REPLICATION`（逐台，忽略未加入节点报错）→ 现有声明式卸载
- 离线：复用现有 mysql BUNDLE（同一 minimal 包，零新增下载项）；DEPS 不变

## 4. MariaDB Galera 设计（deploykit/components/mariadb.py）

### 4.1 模式与表单
- `MODES["galera"]`：label「Galera 集群」，hosts min=3 max=3，role「galera」，stage_weights {"hosts":100}
- FORM modes 追加 "galera"；追加可选 file 字段 `ssl10_package`（本地 openssl-libs EL7 rpm，同 opengauss）
- DEPS 追加 rsync

### 4.2 openssl10 兼容配方（复用 openGauss 先例）
- 常量 SSL10_RPM_NAME/SSL10_URL 同 opengauss（Ali centos-vault 7.9.2009）
- `_compat_libs` galera 分支：下载/上传 ssl10 rpm → `rpm2cpio | cpio -idm` → `cp -L` so.10 入 `{bp}/lib/private` → `LD_LIBRARY_PATH={bp}/lib/private ldd libgalera_smm.so` 全量校验无 not found
- 不动系统 openssl3；卸载随安装目录清理

### 4.3 配置渲染（render_my_cnf 扩展）
签名加 `galera_ip=None, node_idx=1`；非 None 追加 wsrep 段（基础段 server-id 改逐台）：
```
wsrep_on=ON
wsrep_provider=<bp>/lib/libgalera_smm.so
wsrep_cluster_name=dk_galera
wsrep_cluster_address=gcomm://<3 节点 ip 逗号串>
wsrep_node_name=node<idx>
wsrep_node_address=<galera_ip>
wsrep_sst_method=rsync
default_storage_engine=InnoDB
innodb_autoinc_lock_mode=2
```
- CONF_RULES 追加 `mariadb_galera_conf`（readonly，modes=["galera"]）；preview galera 仅输出 mariadb_galera_conf（node1 视角）+ 逐台派生说明
- CONF_RULES["mariadb_conf"] 加 modes=["single"]（galera 模式不输出可编辑主配置）

### 4.4 systemd bootstrap 机制
- unit ExecStart 改 wrapper 脚本 `{bp}/bin/dk-galera-start.sh`：
  `#!/bin/sh` + `exec {bp}/bin/mysqld --defaults-file={conf} ${_WSREP_NEW_CLUSTER}`
  （shell 变量未设时展开为空且 word-split 移除，安全）
- galera 模式 unit 追加 `Environment=LD_LIBRARY_PATH={bp}/lib/private`（galera 库 openssl10 解析）
- bootstrap：`systemctl set-environment _WSREP_NEW_CLUSTER=--wsrep-new-cluster` → start 首节点 → 清空 env；其余节点正常 start
  （bintar galera_new_cluster 脚本假设发行版 unit，不适用自定义 unit，故用 env+wrapper 标准机制）

### 4.5 编排 deploy_galera
1. 逐台 `deploy_one(config, role="galera_node", host=ip, node_idx=i)`：deps(含 rsync)/pkg/ssl10 兼容/conf wsrep/initialize/unit 安装（`install_systemd_unit(enable=False)` 只装不启）；**不启动服务、不做账号初始化**（wsrep_cluster_address 非空时普通启动会 join 失败）
2. 首节点 bootstrap（§4.4：set-environment → `systemctl enable --now mariadb` → 清空 env）→ wait_port → 账号初始化（root 密码 + root@%，同现有 verify 逻辑）
3. 其余节点正常 start → 轮询 `wsrep_cluster_size` 递增至 3
4. 验证：逐台 `wsrep_cluster_size=3` + `wsrep_cluster_status=Primary` + `wsrep_ready=ON` + 跨节点写读
- 防火墙：firewall_open [port, 4567, 4568, 4444]
- 失败语义：首节点失败其余跳过

### 4.6 状态/卸载/离线
- query_status galera 分支：wsrep_cluster_size/status/ready + 节点列表
- teardown：现有声明式卸载（3 台；wrapper/私有 lib 随目录清理）
- 离线：BUNDLE 双下载项（mariadb bintar + openssl10 rpm，参照 opengauss）；BUNDLE_FORM 加 ssl10_package

## 5. 共同收尾

- check_mariadb.py 补 galera 断言（MODES/渲染 wsrep 段/CONF_RULES/BUNDLE 双项）；check_merge.py 补 mysql mgr 断言（MODES/渲染 MGR 段/hosts=3 约束）
- 真机验证矩阵（.134/.135/.136）：
  - mysql mgr 在线 3 节点 → 3 ONLINE + 跨节点写读 → AIDBM 备份联动（mysqldump 接首节点）→ teardown 残留全净
  - mysql mgr 离线（复用 BUNDLE）→ 同上
  - mariadb galera 在线 3 节点 → wsrep_cluster_size=3 + 跨节点写读 → AIDBM 备份联动 → teardown 残留全净（含私有 lib/wrapper）
  - mariadb galera 离线（BUNDLE 双项）→ 同上
- 版本 3.8.0（app.js/app/index.html 徽章）；README 组件矩阵更新；全量回归绿
- aidbm/ 零改动（mysql/mariadb 引擎 mysqldump 备份接集群首节点即可，无需引擎改动）

## 6. 风险与缓解

| 风险 | 缓解 |
|---|---|
| MGR ip_allowlist 变量名版本差异（8.0.22+ allowlist，旧 whitelist） | 固定 8.0.x 且 ≥8.0.28，用 ip_allowlist；探测已确认 8.0.28 |
| Galera SST rsync 端口被防火墙拦 | firewall_open 4444/4567/4568 |
| wrapper env 残留导致重启误 bootstrap | bootstrap 后立即清空 systemctl env；unit 不持久化该 env |
| galera 库与系统 openssl3 符号冲突 | 私有 lib 仅 so.10（不同 soname），probe2 已验证共存 |
| 首节点 bootstrap 失败集群无法建立 | 失败即终止编排，其余节点标记 failed；teardown 可清 |