# -*- coding: utf-8 -*-
"""查看 yum 源内容与 sysctl/limits/sudoers 结构，判断原始基线与追加块边界。"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
CMD = r"""
echo ===REPO_CONTENT===; cat /etc/yum.repos.d/centos.repo
echo ===MOUNT===; mount | grep -E 'sr0|iso|mnt' || echo no-cd-mount
echo ===SYSCTL_HEAD===; head -35 /etc/sysctl.conf
echo ===SYSCTL_MARKERS===; grep -n 'kernel.sysrq\|add by\|postgres' /etc/sysctl.conf
echo ===SYSCTL_WC===; wc -l /etc/sysctl.conf
echo ===LIMITS_MARKERS===; grep -n 'add by postgres\|postgres' /etc/security/limits.conf
echo ===SUDOERS_PG===; grep -n 'postgres' /etc/sudoers || echo none
echo ===SELINUX===; cat /etc/selinux/config | grep -v '^#' | grep .
echo ===FIREWALL_CONF===; ls /etc/firewalld/zones/ 2>/dev/null; cat /etc/firewalld/zones/public.xml 2>/dev/null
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