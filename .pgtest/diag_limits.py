# -*- coding: utf-8 -*-
"""对比快照与 live limits.conf，并手动执行恢复拷贝定位差异。"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
CMD = r"""
B=/root/.pgtest_backup
echo ===SNAP_TAIL===; tail -8 $B/limits.conf
echo ===SNAP_PG===; grep -c '^postgres' $B/limits.conf || true
echo ===LIVE_TAIL===; tail -10 /etc/security/limits.conf
echo ===LIVE_PG===; grep -n '^postgres' /etc/security/limits.conf || true
echo ===COPY===; cp -a $B/limits.conf /etc/security/limits.conf && echo COPY_OK
echo ===AFTER_PG===; grep -c '^postgres' /etc/security/limits.conf || true
"""

for h in HOSTS:
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(hostname=h, port=22, username="root", password="123456",
                timeout=20, look_for_keys=False, allow_agent=False)
    _, out, err = cli.exec_command(CMD, timeout=60)
    out.channel.recv_exit_status()
    print(f"===== {h} =====")
    print((out.read() + err.read()).decode("utf-8", "ignore"))
    cli.close()