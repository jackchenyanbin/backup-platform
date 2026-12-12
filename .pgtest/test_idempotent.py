# -*- coding: utf-8 -*-
"""验证 system_optimize 幂等性：连续调用两次，sysctl/sudoers/limits 不应重复追加。"""
import os
import subprocess
import sys

os.geteuid = lambda: 0  # type: ignore[attr-defined]
subprocess.call = lambda *a, **k: 0  # type: ignore[assignment]
subprocess.check_call = lambda *a, **k: 0  # type: ignore[assignment]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import main as pg  # noqa: E402
import patroni_ha as ha  # noqa: E402
import paramiko  # noqa: E402

HOST = "192.168.100.134"

CHECK = r"""
echo "SYSCTL_BLOCKS: $(grep -c '^kernel.sysrq' /etc/sysctl.conf)"
echo "SYSCTL_MARK_MAIN: $(grep -c 'add by pgclusterinstall$' /etc/sysctl.conf || true)"
echo "SYSCTL_MARK_HA: $(grep -c 'add by pgclusterinstall-ha' /etc/sysctl.conf || true)"
echo "SUDOERS_PG: $(grep -c '^postgres' /etc/sudoers || true)"
echo "LIMITS_PG: $(grep -c '^postgres' /etc/security/limits.conf || true)"
"""


def check(tag):
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(hostname=HOST, port=22, username="root", password="123456",
                timeout=20, look_for_keys=False, allow_agent=False)
    _, out, err = cli.exec_command(CHECK, timeout=60)
    out.channel.recv_exit_status()
    print(f"--- {tag} ---")
    print((out.read() + err.read()).decode("utf-8", "ignore"))
    cli.close()


check("调用前")
for i in (1, 2):
    ok1 = pg.system_optimize(HOST, "root", "123456", 22)
    ok2 = ha.system_optimize(HOST, "root", "123456", 22)
    print(f"第{i}次调用: main={ok1} ha={ok2}")
check("两次调用后（期望 SYSCTL_BLOCKS=3：原块+main块+ha块各1；SUDOERS_PG=1；LIMITS_PG=6）")