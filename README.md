
# PostgreSQL 集群一键部署工具

![Python Version](https://img.shields.io/badge/python-3.6%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Platform](https://img.shields.io/badge/platform-CentOS%207%2B-lightgrey)

> 无需复杂配置，一键搭建 PostgreSQL 单机 / 主从流复制 / Patroni+etcd 高可用集群，支持批量部署，自动优化系统参数，内置备份脚本与巡检用户。

---

## 目录

- [简介](#简介)
- [功能特性](#功能特性)
- [系统要求](#系统要求)
- [快速开始](#快速开始)
- [使用指南](#使用指南)
  - [交互式菜单](#交互式菜单)
  - [单机部署](#单机部署)
  - [主从部署](#主从部署)
  - [HA 高可用部署](#ha-高可用部署)
  - [批量部署](#批量部署)
- [配置模板（Excel）](#配置模板excel)
- [日志与调试](#日志与调试)
- [HA 集群管理命令](#ha-集群管理命令)
- [常见问题](#常见问题)
- [许可证](#许可证)

---

## 简介

本项目是一个 **Python 自动化运维脚本**，用于快速部署 PostgreSQL 数据库的单机实例、一主多从流复制集群，以及基于 **Patroni + etcd + 同步复制** 的高可用集群。

它完全兼容原 Shell 脚本的所有配置逻辑，并扩展了以下能力：

- 支持 **交互式输入** 配置参数
- 支持 **Excel 配置模板**，实现多集群批量部署
- 自动完成系统环境检查、依赖安装、SSH 免密配置、编译安装、参数调优、服务注册、备份脚本生成等全流程
- 内置详细的日志记录，便于故障排查

**适用场景**：开发测试环境、生产环境快速搭建 PG 集群，尤其适合需要批量部署多套集群或高可用容灾的运维场景。

---

## 功能特性

- **单机部署** -- 快速安装单节点 PostgreSQL
- **主从部署** -- 一键搭建一主多从流复制集群（支持异步/同步）
- **HA 高可用部署** -- Patroni + etcd + 同步复制，3 节点全栈部署，自动故障转移
- **批量部署** -- 通过 Excel 模板配置多套集群，循环自动化部署
- **交互式配置** -- 部署前可自定义 SSH 端口、PG 端口、密码等
- **自动环境优化** -- 关闭 SELinux/防火墙、配置本地 yum 源、优化 sysctl/limits
- **编译安装 PG** -- 从源码包编译（支持 14.x/15.x/16.x 等主流版本）
- **完整主从配置** -- 自动创建复制用户、配置 pg_hba.conf、postgresql.conf、生成 standby.signal
- **内置运维工具** -- 自动生成逻辑备份脚本（pg_dump）和 crontab 任务
- **安全加固** -- 创建只读巡检用户 `zyjc_read`，支持业务库 `test`
- **彩色终端输出** -- 清晰展示部署进度和结果
- **详细日志** -- 所有操作记录到 `/var/log/pg_deploy/`，便于排查

---

## 系统要求

| 项目 | 要求 |
|------|------|
| **操作系统** | CentOS 7 / RHEL 7 及以上（支持其他 RPM 系发行版） |
| **Python** | 3.6+（推荐 3.8+） |
| **网络** | 所有节点之间网络互通，SSH 端口开放 |
| **用户权限** | **必须使用 root 用户执行**（脚本内部会创建系统用户和目录） |
| **依赖工具** | `ssh`、`scp`、`tar`、`lz4`（脚本会自动尝试安装缺失命令） |

> HA 高可用部署额外要求：3 个节点用于部署 etcd 集群 + Patroni + PostgreSQL，节点间网络延迟建议 < 1ms。

---

## 快速开始

### 1. 克隆仓库

```bash
git clone https://github.com/Zhh9126/pgclusterinstall.git
cd pgclusterinstall
```

### 2. 准备 PostgreSQL 源码包

从 [PostgreSQL 官网](https://www.postgresql.org/ftp/source/) 下载对应版本的源码包（如 `postgresql-14.12.tar.gz`），放置在**执行脚本的本地机器**上（脚本会自动上传到各节点）。路径可在部署时指定。

### 3. 安装 Python 依赖

脚本会自动检测并尝试安装缺失的模块（通过 pip），也可手动安装：

```bash
pip3 install paramiko openpyxl colorama
```

国内用户可添加镜像加速：

```bash
pip3 install paramiko openpyxl colorama -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 4. 执行脚本

```bash
chmod +x main.py
./main.py
```

然后根据交互菜单选择功能即可。

---

## 使用指南

### 交互式菜单

运行 `./main.py` 后，将显示如下菜单：

```
==================================================
      PG数据库主从集群搭建工具 V2.0
==================================================
1. 单机部署（单节点PG安装）
2. 主从部署（一主多从流复制）
3. HA高可用部署（Patroni + etcd + 同步复制）
4. 创建配置模板（Excel格式）
5. 批量部署（从Excel读取配置）
6. 退出工具
==================================================
```

输入对应数字即可执行相应功能。

---

### 单机部署

1. 选择 `1`
2. 根据提示输入 SSH 密码、PG 端口、PG 密码、复制用户密码、源码包路径、主库 IP 等
3. 脚本将自动完成所有步骤，最终输出部署成功信息和数据库访问凭证

---

### 主从部署

1. 选择 `2`
2. 输入 SSH 密码、PG 端口、PG 密码、复制用户密码、源码包路径
3. 输入主库 IP 和从库 IP（多个用逗号分隔，如 `192.168.1.10,192.168.1.11`）
4. 脚本将依次：
   - 部署主库（单机流程）
   - 配置所有节点 SSH 互免密
   - 为每个从库完成基础环境、依赖、编译安装
   - 配置主库流复制参数并创建复制用户
   - 配置每个从库，执行 `pg_basebackup` 并启动为 standby
   - 验证主从复制状态

---

### HA 高可用部署

基于 **Patroni + etcd + 同步复制** 的高可用方案，支持自动故障转移和数据零丢失。

**架构说明**：
- 3 节点全栈部署：每个节点同时运行 etcd + Patroni + PostgreSQL
- etcd 3 节点集群提供分布式一致性存储（quorum = 2）
- Patroni 管理 PostgreSQL 生命周期（启停、主从切换、故障转移）
- 同步复制模式：`synchronous_standby_names = "ANY 1 (node1,node2,node3)"`

**使用步骤**：

1. 选择 `3`
2. 输入 SSH 端口和密码
3. 依次输入 3 个节点的 IP 地址
4. 配置 PG 端口、密码、复制用户密码、源码包路径
5. 配置 etcd 版本（默认 3.5.12）、客户端端口（默认 2379）、Patroni API 端口（默认 8008）
6. 脚本将自动完成 6 个阶段的部署：
   - 阶段 1：基础环境配置（SELinux、yum 源、依赖工具）
   - 阶段 2：SSH 互免密配置
   - 阶段 3：系统参数优化（sysctl、limits、防火墙）
   - 阶段 4：PG 源码编译安装
   - 阶段 5：etcd 集群安装配置（下载二进制、systemd 服务、集群健康验证）
   - 阶段 6：Patroni 安装配置与启动（pip 安装、YAML 配置生成、systemd 服务、顺序启动）
7. 部署完成后自动验证集群状态（etcd 健康、Patroni 列表、同步复制状态）

> 也可通过 `patroni_ha.py` 独立运行：`./patroni_ha.py`

---

### 批量部署

1. 先选择 `4` 创建 Excel 配置模板（`pg_cluster_config.xlsx`）
2. 编辑模板，填写各集群的参数（主库 IP、从库列表、密码、版本、源码包路径等）
3. 选择 `5`，输入模板路径，脚本将读取并依次部署每一套集群

> 模板中包含示例数据，请确保 **复制用户密码** 列不为空（否则复制会失败）。

---

## 配置模板（Excel）

模板文件包含三个工作表：

### PG集群配置

填写主从集群参数，每行一套集群。

| 列名 | 说明 | 示例 |
|------|------|------|
| 集群名称 | 标识名称 | `cluster_1` |
| 主库IP | 主库 IP 地址 | `192.168.59.141` |
| 从库IP列表(逗号分隔) | 多个 IP 用英文逗号分隔 | `192.168.59.136,192.168.59.137` |
| SSH用户 | SSH 用户名 | `root` |
| SSH密码 | SSH 密码 | `123123` |
| SSH端口 | SSH 端口 | `22` |
| PG端口 | 数据库端口 | `5785` |
| PG版本 | 版本号（会自动从包名提取） | `14.12` |
| PG基础路径 | 安装根目录 | `/pgdb` |
| PG密码 | postgres 用户密码 | `123456` |
| 复制用户密码 | **必须填写** | `postgres` |
| PG安装包路径 | 本地源码包绝对路径 | `/root/postgresql-14.12.tar.gz` |
| 防火墙端口(逗号分隔) | 开放端口 | `22,5785` |

### HA高可用配置

填写 HA 集群参数，每行一套集群（固定 3 节点）。

| 列名 | 说明 | 示例 |
|------|------|------|
| 集群名称 | 标识名称 | `ha_cluster_1` |
| 节点1 IP | 第一个节点 IP | `192.168.59.141` |
| 节点2 IP | 第二个节点 IP | `192.168.59.136` |
| 节点3 IP | 第三个节点 IP | `192.168.59.137` |
| SSH用户 | SSH 用户名 | `root` |
| SSH密码 | SSH 密码 | `123123` |
| SSH端口 | SSH 端口 | `22` |
| PG端口 | 数据库端口 | `5785` |
| PG版本 | 版本号 | `14.12` |
| PG密码 | postgres 用户密码 | `123456` |
| 复制用户密码 | 复制用户密码 | `postgres` |
| PG安装包路径 | 本地源码包绝对路径 | `/root/postgresql-14.12.tar.gz` |
| etcd版本 | etcd 版本号 | `3.5.12` |
| etcd客户端端口 | etcd client port | `2379` |
| Patroni API端口 | Patroni REST API port | `8008` |

### 使用说明

字段含义参考。

> 可配合 Excel 的批量填充功能，快速生成大量集群配置。

---

## 日志与调试

- **操作日志**：所有输出均自动保存到 `/var/log/pg_deploy/pg_deploy_<时间戳>.log`
- **主机日志**：每个 SSH 会话的命令执行细节单独记录在 `/var/log/pg_deploy/<host>_<时间戳>.log`
- 若部署失败，可查看日志定位问题（如 `tail -f /var/log/pg_deploy/*.log`）

---

## HA 集群管理命令

部署完成后，可使用以下 Patroni 命令管理 HA 集群：

```bash
# 查看集群状态（显示主从角色、延迟等）
patronictl -c /etc/patroni/patroni.yml list

# 手动主从切换（switchover，计划内切换）
patronictl -c /etc/patroni/patroni.yml switchover

# 手动故障转移（failover，主库不可用时使用）
patronictl -c /etc/patroni/patroni.yml failover

# 重建从库（reinit，从库数据损坏后重新同步）
patronictl -c /etc/patroni/patroni.yml reinit <node_name>

# 查看 etcd 集群健康状态
ETCDCTL_API=3 etcdctl endpoint health --endpoints=http://<node1>:2379,http://<node2>:2379,http://<node3>:2379

# 查看同步复制状态（在主库执行）
su - postgres -c '/pgdb/pgsql/bin/psql -p 5785 -c "SELECT client_addr, state, sync_state FROM pg_stat_replication;"'
```

---

## 常见问题

### Q1: 执行时报 `No module named paramiko`

**A**: 运行 `pip3 install paramiko`，或使用脚本自动安装功能（需联网）。

### Q2: pg_basebackup 失败，提示 `could not connect to server`

**A**: 检查主库是否正常运行（`systemctl status postgres`），确认复制用户已创建，`pg_hba.conf` 允许从库 IP 连接，网络连通且密码正确。

### Q3: 从库启动后一直显示 `recovery is in progress`，但复制未同步

**A**: 查看从库日志（`/pgdb/data/log/`），通常是因为 `primary_conninfo` 配置错误。检查 `postgresql.auto.conf` 中的密码和主机 IP 是否正确。

### Q4: 如何修改默认的 PG 数据目录？

**A**: 修改脚本中 `DEFAULT_CONFIG` 字典的 `PG_BASE_PATH` 和 `PG_DATA_PATH`，或在交互输入时指定。

### Q5: 脚本支持其他 Linux 发行版吗？

**A**: 目前主要适配 CentOS/RHEL 系列。若需支持 Debian/Ubuntu，需要调整包管理命令（`apt`）和部分路径，欢迎提交 PR。

### Q6: HA 部署时 etcd 下载失败

**A**: 脚本内置了 GitHub、华为云、Google Storage 三个下载源自动切换。如果都失败，请手动下载 etcd 二进制包上传到各节点的 `/tmp/` 目录：
```bash
# 手动下载后上传到各节点
scp etcd-v3.5.12-linux-amd64.tar.gz root@<node_ip>:/tmp/
```

### Q7: HA 集群 Patroni 启动失败

**A**: 检查以下几点：
1. etcd 集群是否健康：`ETCDCTL_API=3 etcdctl endpoint health`
2. psycopg2 是否安装成功：`python3 -c 'import psycopg2'`
3. 查看 Patroni 日志：`journalctl -u patroni.service -n 50 --no-pager`
4. 确认数据目录为空（Patroni 需要空目录来初始化）

### Q8: HA 集群主从切换后，旧主库无法自动加入

**A**: 使用 `patronictl reinit <old_primary_node>` 重建旧主库为从库。确保 `use_pg_rewind: true` 已配置在 Patroni YAML 中。

---

## 许可证

本项目采用 [MIT License](LICENSE) 进行许可。您可以自由使用、修改和分发，但需保留版权声明。

---

**Happy Deploying!**
