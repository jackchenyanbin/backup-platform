# -*- coding: utf-8 -*-
"""HA 部署断点续跑：PG 编译与 etcd 安装已完成，从 etcd 集群配置继续。

用法：python .pgtest/resume_ha.py
"""
import os
import subprocess
import sys
import time

os.geteuid = lambda: 0  # type: ignore[attr-defined]
subprocess.call = lambda *a, **k: 0  # type: ignore[assignment]
subprocess.check_call = lambda *a, **k: 0  # type: ignore[assignment]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import patroni_ha as ha  # noqa: E402

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
NODE_NAMES = ["node1", "node2", "node3"]
SSH_USER, SSH_PASS, SSH_PORT = "root", "123456", 22
CLUSTER_NODES = [{"name": n, "ip": ip} for n, ip in zip(NODE_NAMES, HOSTS)]
ETCD_CLIENT_PORT, ETCD_PEER_PORT, PATRONI_API_PORT = 2379, 2380, 8008

cfg = ha.DEFAULT_CONFIG.copy()
cfg.update({
    "SSH_USER": SSH_USER, "SSH_PASS": SSH_PASS, "SSH_PORT": SSH_PORT,
    "PG_PORT": 5785, "PG_PASS": "123456",
    "REPLICATOR_USER": "replicator", "REPLICATOR_PASS": "replicator",
    "NODE_IPS": HOSTS, "NODE_NAMES": NODE_NAMES, "CLUSTER_NODES": CLUSTER_NODES,
    "ETCD_CLIENT_PORT": ETCD_CLIENT_PORT, "ETCD_PEER_PORT": ETCD_PEER_PORT,
    "PATRONI_API_PORT": PATRONI_API_PORT,
})


def main():
    # 停掉上一轮失败后处于重启循环的 etcd
    for ip in HOSTS:
        ssh = ha.SSHClient(ip, SSH_USER, SSH_PASS, port=SSH_PORT)
        if ssh.connect():
            ssh.exec_cmd("systemctl stop etcd.service >/dev/null 2>&1 || true", print_output=False)
            ssh.exec_cmd("systemctl reset-failed >/dev/null 2>&1 || true", print_output=False)
            ssh.close()

    # ---- 阶段5：etcd 集群配置与启动 ----
    print(ha.Fore.CYAN + f"\n{'='*40} 阶段5/6: etcd集群安装配置 {'='*40}")
    for node in CLUSTER_NODES:
        if not ha.config_etcd_cluster(node["ip"], node["name"], CLUSTER_NODES,
                                      SSH_USER, SSH_PASS, SSH_PORT,
                                      etcd_client_port=ETCD_CLIENT_PORT,
                                      etcd_peer_port=ETCD_PEER_PORT):
            return False
    print(ha.Fore.CYAN + "  [INFO] 等待 etcd 集群稳定...")
    time.sleep(10)
    ha.verify_etcd_cluster(CLUSTER_NODES, SSH_USER, SSH_PASS, SSH_PORT,
                            etcd_client_port=ETCD_CLIENT_PORT)

    # ---- 阶段6：Patroni 安装配置与启动 ----
    print(ha.Fore.CYAN + f"\n{'='*40} 阶段6/6: Patroni安装配置与启动 {'='*40}")
    for ip in HOSTS:
        if not ha.install_patroni(ip, SSH_USER, SSH_PASS, SSH_PORT):
            return False
    for node in CLUSTER_NODES:
        if not ha.config_patroni_full(node["ip"], SSH_USER, SSH_PASS, SSH_PORT,
                                      node_name=node["name"], cluster_nodes=CLUSTER_NODES,
                                      pg_port=cfg["PG_PORT"], pg_home=cfg["PG_HOME"],
                                      pg_data_path=cfg["PG_DATA_PATH"], pg_user=cfg["PG_USER"],
                                      replicator_user=cfg["REPLICATOR_USER"],
                                      replicator_pass=cfg["REPLICATOR_PASS"],
                                      superuser_pass=cfg["PG_PASS"],
                                      etcd_client_port=ETCD_CLIENT_PORT,
                                      patroni_api_port=PATRONI_API_PORT,
                                      cluster_scope=cfg["CLUSTER_SCOPE"]):
            return False
    for i, ip in enumerate(HOSTS):
        ok = ha.start_patroni_service(ip, SSH_USER, SSH_PASS, SSH_PORT,
                                      pg_user=cfg["PG_USER"], pg_home=cfg["PG_HOME"],
                                      pg_data_path=cfg["PG_DATA_PATH"], api_port=PATRONI_API_PORT)
        if not ok:
            if i == 0:
                print(ha.Fore.RED + "  [FAIL] 首个节点 Patroni 启动失败，集群无法初始化")
                return False
            print(ha.Fore.YELLOW + f"  [WARN] 节点 {ip} Patroni 启动可能延迟，继续...")
        if i == 0:
            print(ha.Fore.CYAN + "  [INFO] 等待首个节点完成 PG 初始化...")
            time.sleep(15)

    # ---- 验证 ----
    print(ha.Fore.CYAN + f"\n{'='*40} 验证 HA 集群状态 {'='*40}")
    time.sleep(10)
    ha.check_ha_cluster_status(cfg)
    return True


if __name__ == "__main__":
    ok = main()
    print(f"\n===== RESULT[ha_resume] = {'SUCCESS' if ok else 'FAILED'} =====")
    sys.exit(0 if ok else 1)
