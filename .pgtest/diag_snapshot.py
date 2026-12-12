# -*- coding: utf-8 -*-
"""检查快照目录内容与当前系统配置状态。"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
CMD = r"""
echo ===BACKUP_LS===; ls /root/.pgtest_backup/
echo ===CUR_SELINUX===; grep ^SELINUX= /etc/selinux/config; getenforce
echo ===CUR_LIMITS_PG===; grep -c '^postgres' /etc/security/limits.conf || true
echo ===CUR_SYSCTL_BLOCKS===; grep -c '^kernel.sysrq' /etc/sysctl.conf
echo ===CUR_SUDOERS_PG===; grep -c '^postgres' /etc/sudoers || true
echo ===FIREWALLD===; systemctl is-active firewalld; systemctl is-enabled firewalld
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