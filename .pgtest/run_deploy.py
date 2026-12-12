# -*- coding: utf-8 -*-
"""部署驱动：以非交互方式调用 main.py / patroni_ha.py 的部署流程。

用法：
    python .pgtest/run_deploy.py single
    python .pgtest/run_deploy.py master_slave
    python .pgtest/run_deploy.py ha
"""
import os
import subprocess
import sys

# --- 兼容 Windows 控制端：main.py 导入阶段会做 root 检查与 which/yum 检查 ---
os.geteuid = lambda: 0  # type: ignore[attr-defined]
subprocess.call = lambda *a, **k: 0  # type: ignore[assignment]
subprocess.check_call = lambda *a, **k: 0  # type: ignore[assignment]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import main as pg  # noqa: E402

PG_PACKAGE = os.path.join(ROOT, ".pgtest", "dist", "postgresql-16.16.tar.gz")
HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]


def base_config(**overrides):
    cfg = pg.DEFAULT_CONFIG.copy()
    cfg.update({
        "SSH_USER": "root",
        "SSH_PASS": "123456",
        "SSH_PORT": 22,
        "PG_PORT": 5785,
        "PG_PASS": "123456",
        "REPLICATOR_USER": "replicator",
        "REPLICATOR_PASS": "replicator",
        "PG_INSTALL_PACKAGE": PG_PACKAGE,
        "PG_VERSION": "16.16",
        "FIREWALL_PORTS": [22, 5785],
    })
    cfg.update(overrides)
    return cfg


def run_single():
    print(">>> 测试方式 1：单机部署 @ 192.168.100.134")
    return pg.pg_standalone_deploy(base_config(MASTER_IP=HOSTS[0]))


def run_master_slave():
    print(">>> 测试方式 2：主从流复制部署 @ .134(主) + .135/.136(从)")
    return pg.pg_master_slave_deploy(base_config(
        MASTER_IP=HOSTS[0], SLAVE_IPS=[HOSTS[1], HOSTS[2]],
    ))


def run_ha():
    print(">>> 测试方式 3：Patroni + etcd 同步复制高可用部署 @ 三节点")
    import patroni_ha as ha

    cfg = ha.DEFAULT_CONFIG.copy()
    cfg.update({
        "SSH_USER": "root",
        "SSH_PASS": "123456",
        "SSH_PORT": 22,
        "PG_PORT": 5785,
        "PG_PASS": "123456",
        "REPLICATOR_USER": "replicator",
        "REPLICATOR_PASS": "replicator",
        "PG_INSTALL_PACKAGE": PG_PACKAGE,
        "PG_VERSION": "16.16",
        "NODE_IPS": HOSTS,
        "NODE_NAMES": ["node1", "node2", "node3"],
        "CLUSTER_NODES": [
            {"name": f"node{i}", "ip": ip} for i, ip in enumerate(HOSTS, 1)
        ],
        "ETCD_VERSION": "3.5.12",
        "ETCD_LOCAL_PACKAGE": os.path.join(ROOT, ".pgtest", "dist", "etcd-v3.5.12-linux-amd64.tar.gz"),
        "ETCD_CLIENT_PORT": 2379,
        "ETCD_PEER_PORT": 2380,
        "PATRONI_API_PORT": 8008,
        "FIREWALL_PORTS": [22, 5785, 2379, 2380, 8008],
    })
    return ha.pg_ha_cluster_deploy(cfg)


MODES = {"single": run_single, "master_slave": run_master_slave, "ha": run_ha}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode not in MODES:
        print(f"用法: python {sys.argv[0]} [{'|'.join(MODES)}]")
        return 2
    ok = MODES[mode]()
    print(f"\n===== RESULT[{mode}] = {'SUCCESS' if ok else 'FAILED'} =====")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
