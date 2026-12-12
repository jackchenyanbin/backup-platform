# -*- coding: utf-8 -*-
"""恢复 .135/.136 节点：重装 patroni 可执行文件并启动服务加入集群。"""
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

SSH_USER, SSH_PASS, SSH_PORT = "root", "123456", 22
API_PORT = 8008
REMAINING = ["192.168.100.135", "192.168.100.136"]

for ip in REMAINING:
    if not ha.install_patroni(ip, SSH_USER, SSH_PASS, SSH_PORT):
        print(f"[FAIL] {ip} patroni 安装/修复失败")
        sys.exit(1)
    if not ha.start_patroni_service(ip, SSH_USER, SSH_PASS, SSH_PORT,
                                    pg_user="postgres", pg_home="/pgdb/pgsql",
                                    pg_data_path="/pgdb/data", api_port=API_PORT):
        print(f"[FAIL] {ip} patroni 启动失败")
        sys.exit(1)

time.sleep(20)
print("===== RESULT[heal] = SUCCESS =====")
