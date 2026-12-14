# ClickHouse 组件设计（单机 / 集群）

日期：2026-12-14 · 状态：已批准（用户授权"不用等我确认"，直接执行到验收）

## 1. 背景与目标

平台已有 17 组件（含 Kubernetes）。新增 ClickHouse：
- **单机**：1~8 台，每台独立 clickhouse-server 实例（同 Kafka/Redis 单机范式）
- **集群**：固定 3 节点，1 分片 3 副本（ReplicatedMergeTree）+ 每节点内置 clickhouse-keeper（Raft，免 ZooKeeper，对标 Kafka KRaft）
- 在线（Ali rpm 源）/ 离线（通用离线包）双链路；状态查询 / 声明式卸载 / 日志清理全范式对齐
- AIDBM 无 clickhouse 备份引擎 → **不做备份联动**（同 k8s 先例，aidbm/ 零改动）

## 2. 探测结论（真机 .134 实证，tmp_ck_probe*.py）

| 项 | 结论 |
|---|---|
| rpm 源 | **Ali 可用**：`https://mirrors.aliyun.com/clickhouse/rpm/stable/`（762 个 server 版本）；官方/清华 403、中科大/南大 404、华为云 repomd 返回 HTML 门户页（不可用）→ 单源 + repo baseurl 表单覆盖兜底 |
| 版本 | LTS 选定 **25.8.33.6**（25.8.x 最新；24.8.14.39 / 25.3.14.14 亦在仓）；全仓最新 26.11.18.10 |
| 依赖闭环 | `clickhouse-server → clickhouse-common-static = 同版本`；common-static **零外部依赖**（静态构建）→ EL10 无兼容风险，离线闭包 ≈ 3 个 rpm |
| 包体量 | common-static ~199MB（x86_64）+ server/client 各 ~0.1MB → 离线包约 200MB |
| 测速 | 目标机 8MB Range 实测 **~6MB/s**（HTTP 206）→ 单机下载 ~35s |
| 文件布局 | rpm 平铺目录、文件名带 arch 无 release（`clickhouse-common-static-25.8.33.6.x86_64.rpm`）；元数据 release=1、arch 字段正确（aarch64/x86_64 同仓） |

## 3. 安装路线（方案：rpm + config.d 覆盖）

- 在线：写 `/etc/yum.repos.d/dk-clickhouse.repo`（Ali baseurl，可表单覆盖）→ `dnf install -y clickhouse-server-{ver} clickhouse-client-{ver}`（common-static 自动依赖）
- rpm 自带 `clickhouse` 用户与 `clickhouse-server.service` unit，直接 enable + restart 托管，不自造 unit
- 配置不动 rpm 默认 config.xml/users.xml，写两个覆盖片段：
  - `/etc/clickhouse-server/config.d/dk-custom.xml`：listen 0.0.0.0 / http_port / tcp_port / interserver；集群另含 keeper_server + zookeeper + remote_servers + macros + distributed_ddl
  - `/etc/clickhouse-server/users.d/dk-user.xml`：default 用户密码（表单必填 ≥6 位）+ networks ::/0 + access_management
- 数据/日志沿用 rpm 默认：`/var/lib/clickhouse`、`/var/log/clickhouse-server`
- 离线：rpms 闭包即三件套本体，`prepare_hosts` 本地安装后部署侧仅 TOOL_CHECK（`command -v clickhouse-server && command -v clickhouse-client`）

### 集群拓扑（固定 3 节点）

- 每节点内置 keeper：`keeper_server.tcp_port=9181`、`server_id=节点序号`、raft 端口 9234、`four_letter_word_white_list=*`
- `zookeeper` 段指向 3 节点 9181；`remote_servers.dk_cluster`：1 shard × 3 replica（internal_replication=true，replica 带 default 用户密码）
- `macros`：shard=01、replica=node{i}；`distributed_ddl.path=/clickhouse/task_queue/ddl`
- 端口：8123 HTTP（表单 port）/ 9000 native（表单 tcp_port）/ 9009 interserver / 9181 keeper / 9234 raft，防火墙全开

## 4. 配置预览与编辑（CONF_RULES）

| key | 模式 | 可编辑 | 说明 |
|---|---|---|---|
| ck_conf | single | ✅ | config.d/dk-custom.xml 整文件；`http_port/tcp_port/interserver_http_host` 按主机强制重写（同 kafka _force_host_keys 思路，XML 唯一标签正则） |
| ck_cluster_conf | cluster | 只读 | node1 视角预览；逐台派生 server_id / macros.replica / interserver_http_host（同 kubeadm_conf 先例） |
| ck_users | 全部 | 只读 | 密码来自表单，改密码回表单 |

校验器：须含 `<clickhouse>` 与 `</clickhouse>` 根标签。

## 5. 部署 / 验证口径

- **单机**：逐机 firewall → rpm 安装 → 写配置 → enable+restart → wait_port(9000/8123) → `SELECT version()`；多台互不影响（_HOST_RESULTS）
- **集群**：逐节点安装启动（verify=False，keeper 随节点上线逐步形成 quorum，server 无 quorum 也能起）→ 统一验证：
  1. node1 `SELECT count() FROM system.zookeeper WHERE path='/'` 重试至成功（keeper quorum 就绪）
  2. `CREATE DATABASE dk_check ON CLUSTER dk_cluster` + `CREATE TABLE ... ReplicatedMergeTree('/clickhouse/tables/{shard}/dk_check/t','{replica}')`
  3. node1 INSERT 3 行 → 3 节点 `SELECT count()` 均 =3（副本同步实证）
  4. `DROP DATABASE dk_check ON CLUSTER dk_cluster SYNC` 清理验证痕迹
- 首节点失败跳过其余（同 kafka）；其余节点失败即整体失败

## 6. 状态 / 卸载 / 日志

- 状态：systemctl is-active + `SELECT version()` + uptime；集群另附 keeper 角色（bash /dev/tcp 发 `srvr` 到 9181，Mode: leader/follower）与 system.clusters 拓扑 pre 块
- 卸载（声明式）：units=[clickhouse-server]；extra_cmd `dnf remove -y clickhouse-server clickhouse-client clickhouse-common-static` + 删 repo 文件；dirs=[/var/lib/clickhouse, /var/log/clickhouse-server, /etc/clickhouse-server, /etc/clickhouse-client, /soft/clickhouse_offline, /tmp/dk-clickhouse-*]；users=[clickhouse]；ports=[port, tcp_port, 9009, 9181, 9234]
- 日志清理：log_dirs=[/var/log/clickhouse-server]，clickhouse-log-clean.timer（30 天 / 5GB）

## 7. 离线包（BUNDLE）

- downloads=[]（无发行包，rpm 即本体）；无 extras
- **框架小扩展**：`make_bundle` 支持 `bspec["rpms"]` 为 callable(params)（一行，与 repo_setup/manifest/name 同口径）——clickhouse 版本来自制包表单，须参数化
- rpms：`clickhouse-server-{ver}-1.$(uname -m) clickhouse-client-{ver}-1.$(uname -m) clickhouse-common-static-{ver}-1.$(uname -m)`（NEVRA 全限定：锁版本 + 锁 arch，规避 k8s 实测的多架构 resolve 冲突；release=1 已 repoquery 实证）
- repo_setup：heredoc 注入 Ali repo（结束符前补 `\n`，k8s 实测教训）
- manifest：clickhouse_version；name：`clickhouse-offline-{ver}-el{el}-{date}.tar.gz`

## 8. 风险与备注

| 风险 | 对策 |
|---|---|
| 单源 Ali 不可达 | 表单 repo_url baseurl 覆盖；离线包兜底 |
| NEVRA download 解析异常 | 制包阶段真机验证；回退 NEV（元数据 arch 正确，install 侧无此问题） |
| keeper 数据残留致重装异常 | teardown 删 /var/lib/clickhouse 全目录（含 coordination） |
| 密码特殊字符 | XML 用 saxutils.escape；CLI 用 shlex.quote |
| EL10 SELinux | rpm 自带 policy 适配；若拦截按 k8s 先例 permissive 并如实记录 |

## 9. 验收清单

1. 静态套件 check_clickhouse.py 全绿；22+1 套件全量回归 GREEN
2. 在线单机真机 SUCCESS + 状态 + 卸载 ALL CLEAN
3. 在线集群真机 SUCCESS（keeper quorum + 3 副本同步实证）+ 卸载 ALL CLEAN
4. 离线制包 SUCCESS + 离线单机/集群 SUCCESS + 卸载 ALL CLEAN
5. 版本 3.10.0、README 组件矩阵、证据汇总、改动清单；aidbm/ 零改动；不主动 git commit