# RocketMQ 组件集成设计（单机 + DLedger 集群）

日期：2026-12-14 · 状态：已按用户授权直接执行（"按你推荐的来，不要询问，注意必要的优化"）

## 1. 背景与目标

平台已有 18 组件（含 Kafka/ClickHouse）。新增 RocketMQ：
- 单机：1~8 台逐机独立实例（NameServer + Broker 同机）
- 集群：固定 3 台，**DLedger（Raft）commitlog 多副本**——1 个 broker 组 3 节点自动选主/自动故障转移，免 ZooKeeper、免 Controller，是官方推荐的 3 节点高可用形态（2m-2s 需 4 台且手动主从，不选）
- 在线/离线双链路、配置预览编辑、状态、一键卸载，全部复用 kafka.py 二进制范式

## 2. 探测结论（真机 .134/.135/.136，tmp_rq_probe*.py）

| 项 | 结论 |
|---|---|
| 镜像源 | Ali / 华为云 / 清华三源目录一致（5.0.0~5.5.1 全在）；Ali ~12.9MB/s、华为 ~9.9MB/s、清华 ~9.7MB/s |
| 版本 | 默认 **5.3.4**（5.3 成熟稳定线；5.5.1 最新但激进，表单可覆盖）；zip 93.5MB |
| 包名 | rocketmq-all-{ver}-bin-release.zip，解包目录 rocketmq-all-{ver}-bin-release |
| JDK | 三台已装 java-21-openjdk-headless 21.0.9（kafka 同款 DEPS）；5.3.4 脚本已内置 JDK9+ 分支（G1 + -Xlog:gc* + IgnoreUnrecognizedVMOptions），JDK21 兼容 |
| JAVA_HOME 陷阱 | runserver.sh 靠 `which javac` 探测 JAVA_HOME，headless 无 javac → 必须 systemd/命令行显式注入（部署时 `readlink -f $(command -v java)` 派生） |
| 内存 | 三台均 16GB（可用 ~9GB）；默认 JVM namesrv 4g / broker 8g + DirectMemory 15g 必须调优 |
| DLedger 样例 | conf/dledger/broker-n0.conf 官方自带：enableDLegerCommitLog / dLegerGroup / dLegerPeers / dLegerSelfId |

## 3. 安装路线

zip 解包到 /opt/rocketmq（可改 base_path）→ JVM 脚本 sed 调优 → 写 conf/dk-broker.conf →
systemd 双 unit（rocketmq-namesrv / rocketmq-broker，User=rocketmq）→ 功能验证。
离线：BUNDLE downloads=[zip] + rpms=DEPS（kafka 同款，无自定义 repo，无需 repo_cleanup）。

## 4. 必要优化（用户强调）

1. **JVM 右尺寸**：runserver.sh 4g→512m（Xmn2g→256m）；runbroker.sh 8g→表单 heap_mb（默认 2048，最小 1024）；MaxDirectMemorySize 15g→与堆同值；tools.sh 1g→512m（mqadmin 高频调用）
2. **内核参数**：/etc/sysctl.d/99-dk-rocketmq.conf（vm.overcommit_memory=1 / vm.max_map_count=655360 / vm.swappiness=1）+ sysctl -p；卸载删文件并 sysctl --system 还原
3. **LimitNOFILE=655350**（官方建议 655350）
4. **commitlog 段 128MB**（mappedFileSizeCommitLog=134217728，默认 1G 预分配对小盘不友好）
5. **ASYNC_FLUSH** + DLedger 侧 sendMessageThreadPoolNums=16 / useReentrantLockWhenPutMessage=true（官方 DLedger 推荐）
6. **日志归位**：JAVA_OPT_EXT=-Duser.home={base_path}，logback 日志落 {bp}/logs/rocketmqlogs（默认落用户 home，卸载会残留）；GC 日志在 /dev/shm（tmpfs），卸载额外清理
7. brokerIP1 显式绑定主机 IP（多网卡防漂移）

## 5. 集群拓扑与端口

每节点：namesrv(9876) + broker(listenPort 10911，VIP=port-2，HA=port+1) + DLedger(40911)。
namesrvAddr=三台 9876 全列表；dLegerPeers=n0/n1/n2-各 IP:40911；dLegerSelfId 逐台派生。
brokerClusterName=RaftCluster，brokerName=RaftNode00（单组 3 副本）。

## 6. 配置预览

| 段 | 模式 | 可编辑 | 强制重写键 |
|---|---|---|---|
| rmq_conf（dk-broker.conf） | single | 是 | brokerIP1 / listenPort / namesrvAddr / storePathRootDir / storePathCommitLog |
| rmq_cluster_conf | cluster | 否（node1 视角，逐台派生 dLegerSelfId/brokerIP1/namesrvAddr） | — |

校验器：listenPort / namesrvAddr / storePathRootDir 三键必备。

## 7. 验证口径（真实功能）

- 单机：等 9876/10911 监听 → mqadmin clusterList 重试至 broker-a 注册 → updateTopic dk-check(8 队列) → deleteTopic
- 集群：逐节点装启（verify=False）→ 全节点等 broker 端口 → clusterList 见 RaftNode00 →
  example.Producer 真实发送 1000 条（SEND_OK）→ **三台 brokerStatus commitLogMaxOffset 相等且 >0**（DLedger 3 副本同步铁证）→ deleteTopic TopicTest 清场

## 8. 状态 / 卸载

- 状态：双 unit is-active + clusterList 总览（pre 块）+ 部署信息 kv（端口/目录/JVM 堆/日志清理）
- 卸载：units 双服务 + bp/离线目录/tmp 解包目录 + rocketmq 用户 + 5 端口 + sysctl 文件 + /dev/shm GC 日志；残留检查走通用 teardown_hosts
- 日志清理：rocketmq-log-clean.timer（框架自动，保留 30 天/上限 5GB），log_dirs={bp}/logs

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| headless 无 javac → JAVA_HOME 探测失败 | 部署时 readlink 派生并注入 unit/命令行（探测已证实路径存在） |
| 默认 8g 堆 + 15g DirectMemory 超卖 | sed 调优 + 表单 heap_mb 下限 1024 |
| DLedger 选主前 broker 端口未监听 | 集群统一验证阶段 tries=90 等端口 |
| Producer 走 tools.sh 读 stdin？ | example.Producer 不读 stdin（与 clickhouse-client INSERT VALUES 不同），仍设 600s 超时 |
| 5.5.x 激进版本 | 默认 5.3.4，版本表单可覆盖（^5\.\d+\.\d+$） |

## 10. 验收清单

在线单机/集群 + 离线制包/单机/集群 + 全部卸载零残留 + 23+1 套件全绿 + 版本 3.11.0 + README + 证据表。