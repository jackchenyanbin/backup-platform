# -*- coding: utf-8 -*-
"""检查三节点系统级配置现状（第二轮部署后、无快照可恢复时的人工核对）。"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
CMD = r"""
echo REPOS:; ls /etc/yum.repos.d/
echo SELINUX_CFG:; grep ^SELINUX= /etc/selinux/config
echo GETENFORCE:; getenforce
echo FIREWALLD:; systemctl is-active firewalld; systemctl is-enabled firewalld
echo ZONE_PORTS:; firewall-cmd --list-ports 2>/dev/null
echo SYSCTL_APPEND:; grep -nE 'tcp_tw|somaxconn|overcommit|swappiness|file-max' /etc/sysctl.conf
echo LIMITS_TAIL:; tail -5 /etc/security/limits.conf
echo LOGIND:; grep -v '^#' /etc/systemd/logind.conf | grep .
echo SUDOERS_TAIL:; tail -3 /etc/sudoers
echo DOT_SSH:; ls /root/.ssh 2>/dev/null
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