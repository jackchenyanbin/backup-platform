# 中间件组件扩展设计（部署侧 × AIDBM 备份联动）

日期：2026-12-13 · 状态：已批准（三节逐节确认）
关联：`docs/superpowers/specs/2026-12-13-aidbm-merge-design.md`（合并架构）

## 背景与目标

AIDBM 备份引擎覆盖 30+ 种数据库/中间件（`aidbm/core/engines/`），部署侧现有 8 组件
（PG/MySQL/Redis/MinIO/Nginx/Kafka/Nacos/JDK）仅覆盖其中 4 种。本期在部署侧补齐
8 个组件，实现「部署侧装得上、备份侧备得走」的闭环。

**范围（用户确认）**：MongoDB、Elasticsearch、MariaDB、openGauss、OceanBase、
Neo4j、Chroma、Qdrant。商业库（达梦/金仓/Oracle）本期不做。

**深度（用户确认）**：全部单机；MongoDB 副本集（3 节点）与 ES 集群（3 节点）
额外支持集群模式。

**路线（用户确认）**：路线 A——纯复用现有组件框架，每组件独立模块，不引入新抽象层；
分三批实施，每批真机验证后交付 checkpoint。

## §1 组件矩阵

| 组件 | 默认版本 | 模式 | 默认端口 | 包来源 | 功能验证 |
|---|---|---|---|---|---|
| MongoDB | 7.0.x（rhel9 tarball） | 单机 + 副本集(3) | 27017 | fastdl.mongodb.org + 本地包回落 | mongosh 建库写读；副本集 rs.status() 三成员 |
| Elasticsearch | 8.x（自带 JDK） | 单机 + 集群(3) | 9200 | artifacts.elastic.co + 镜像 | 建索引写读查；_cluster/health 非 red |
| MariaDB | 10.11 LTS | 单机 | 3306 | archive.mariadb.org 二进制 tarball | SQL 建表写读 + 版本断言 |
| openGauss | 6.0.0 企业版 | 单机 | 5432 | 官方 OBS 安装包 ⚠ Rocky10 风险 | gsql 建表写读 |
| OceanBase | 4.3.x all-in-one | 单机 | 2881 | 官方 all-in-one ⚠ Rocky10 风险 | obclient SQL 写读 |
| Neo4j | 5.x community | 单机 | 7474/7687 | dist.neo4j.org + 私有 JDK21 | HTTP Cypher CREATE/MATCH 回读 |
| Chroma | 稳定版(pip) | 单机 | 8000 | pip wheels（离线闭包） | REST heartbeat + collection 增查 |
| Qdrant | 1.x | 单机 | 6333/6334 | GitHub release 静态二进制 | REST collection 建/点写/搜索 |

安全默认值：MongoDB 强制 auth + admin 密码必填；ES 开 xpack.security + elastic
密码必填；MariaDB root 密码必填；Neo4j 初始密码必填；openGauss/OceanBase 密码
复杂度表单校验；Chroma/Qdrant 可选 token/API key（默认关，提示内网风险）。

集群语义：MongoDB 副本集 = 逐机部署后主节点 rs.initiate（keyFile 内部鉴权，
生成一次分发三机）；ES 集群 = certutil 自动生成传输证书分发 + discovery 组网。
版本表单可改；多机凭据复用现有 hosts/_HOST_CREDS 模式。

## §2 架构接入与离线包

### 2.1 纯增量接入（现有代码零改动）

- 每组件一个 `deploykit/components/<key>.py`，`deploykit/__init__.py:register_all`
  追加两行即注册；server/app.py、前端、store、engine 零改动（schema 驱动）
- 完整 ComponentSpec：modes（stage_weights）/form/build_config/preview/conf_rules/
  status/run_deploy/run_teardown/teardown/log_dirs（约定见 registry.py 头注）
- 公共能力全走 common.py；组件模块只写自身怪癖；redis.py 为标准模板

### 2.2 组件特殊处理

- MongoDB：mongod 专用用户 + keyFile；mongosh 作为第二下载项（验证用）
- ES：非 root 用户、vm.max_map_count=262144、heap 表单可调（默认 min(4G, 内存一半)）；
  单机 reset-password -b 取临时密码后 API 改为表单密码；集群 certutil 证书分发
- MariaDB：mysql_install_db 初始化；独立目录/用户/unit，与 MySQL 组件互不干扰
- openGauss：omm 用户 + 官方安装器脚本化；Rocky10 尽力适配
- OceanBase：obd 单机配置改生产参数（内存/磁盘准入表单可调）；root@sys 密码必填
- Neo4j：私有 JDK21 装独立目录（不动系统 alternatives，避免与 JDK 组件冲突）
- Chroma：目标机 python3 + venv，chroma run systemd 化
- Qdrant：静态二进制直装

### 2.3 离线包（bundle_generic 声明式）

- 7 组件声明 bspec（downloads 多源回落 / rpms 辅助机闭包 / manifest / name），
  制作/解压校验/NVR 过滤/逐机准备全走现成引擎；每组件配 tool_check
- Chroma 例外：离线主体为 pip wheel 闭包，复用 pgdeploy.bundle 两阶段 wheel
  收集策略（--only-binary 优先、失败回退 sdist+平台 wheel，含 wheel/setuptools）
- 集群与单机共用一份离线包；日志清理定时器 30 天/5GB 同现有组件

### 2.4 配置预览与卸载

- 主配置文件整文件渲染预览（mongod.conf/elasticsearch.yml/my.cnf/neo4j.conf/
  qdrant config.yaml 等），引擎生成段（副本集成员/discovery/鉴权）只读——conf_rules 机制
- 卸载走通用 teardown_hosts：停 unit → 删目录/用户 → 端口残留检查，零残留

## §3 分批实施与真机验证

### 3.1 批次

| 批 | 组件 | 说明 |
|---|---|---|
| 1 | MongoDB(单机+副本集)、ES(单机+集群)、MariaDB | 含两个集群编排，先啃硬骨头 |
| 2 | openGauss、OceanBase | Rocky10 兼容风险集中批 |
| 3 | Neo4j、Chroma、Qdrant | 最轻收尾 |

每批：实现 → 回归套件 → 真机矩阵 → 卸载清理 → checkpoint 汇报，批间可暂停。

### 3.2 每组件真机矩阵（.134/.135/.136 Rocky 10）

1. 在线单机：部署 → 功能验证 → 状态查询 → 卸载零残留
2. 离线闭环：辅助机(.135)制包 → 断源离线部署 → 验证 → 卸载
3. 集群（MongoDB 副本集/ES 集群）：三机部署 → rs.status()/_cluster/health → 卸载
4. **AIDBM 备份联动**：纳管实例 → 建备份任务 → 立即备份 SUCCESS → 记录可见 → 清理；
   每组件至少一轮备份闭环
5. 卸载残留检查（unit/目录/用户/端口）

### 3.3 回归体系

- 每组件新增 `.pgtest/check_<key>.py`（对齐 check_redis 风格：meta 注册/schema/
  参数校验/配置预览/离线规格/卸载派生键），纳入 run_regression.py
- 每批结束全量回归 + check_merge，现有 8 组件与合并平台零回归

### 3.4 风险与处理

- 下载：官方 + 国内镜像多源回落；大包（ES ~600MB、OB ~1GB+）耗时计入预期
- Rocky10 兼容（openGauss/OceanBase）：选官方最高 EL 支持版本 + 补依赖；
  确实不兼容则如实记录「未通过真机验证」及原因，不造假通过
- 内存准入：ES/OB 表单暴露 heap/内存参数，验证用最小可行配置
- 版本：三批完成后统一升 3.7.0（README/meta/前端缓存版本号）

## 测试计划汇总

- API 级：8 个新回归套件（每组件 30~60 项）+ 现有 446 项 + check_merge 21 项
- 真机：8 组件 ×（在线单机 + 离线单机）+ 2 集群模式 + 8 轮 AIDBM 备份闭环
- 交付证据：每批验证表（任务 ID/耗时/备份产物校验）

## 实施顺序

批 1（MongoDB → ES → MariaDB）→ 批 2（openGauss → OceanBase）→
批 3（Neo4j → Chroma → Qdrant）→ 3.7.0 收尾。
实施计划：`docs/superpowers/plans/2026-12-13-middleware-components.md`