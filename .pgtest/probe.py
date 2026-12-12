# -*- coding: utf-8 -*-
"""环境探测脚本：检查三台虚拟机的系统信息与安装前提"""
import sys

import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
USER = "root"
PASS = "123456"

CHECKS = [
    ("OS", "cat /etc/redhat-release 2>/dev/null || cat /etc/os-release | head -3"),
    ("KERNEL/ARCH", "uname -r; uname -m"),
    ("CPU/MEM", "nproc; free -m | head -2 | tail -1"),
    ("DISK", "df -h / /tmp 2>/dev/null | tail -n +2"),
    ("SR0", "ls -l /dev/sr0 /dev/cdrom 2>&1 | head -3"),
    ("YUMREPO", "ls /etc/yum.repos.d/ 2>/dev/null"),
    ("YUMTEST", "yum repolist 2>&1 | tail -5"),
    ("PY3", "python3 --version 2>&1; pip3 --version 2>&1 | head -1"),
    ("NET", "curl -s -m 8 -o /dev/null -w 'pypi:%{http_code} ' https://pypi.org/simple/ 2>&1; "
            "curl -s -m 8 -o /dev/null -w 'github:%{http_code}' https://github.com 2>&1; echo"),
    ("PGEXIST", "ls -d /pgdb 2>/dev/null; id postgres 2>&1 | head -1; systemctl is-active postgres 2>&1 | head -1"),
    ("SELINUX/FW", "getenforce 2>/dev/null; systemctl is-active firewalld 2>&1 | head -1"),
    ("SSHKEY", "ls -l /root/.ssh 2>/dev/null | head -5"),
]


def main():
    for host in HOSTS:
        print("=" * 70)
        print(f"### {host}")
        print("=" * 70)
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            cli.connect(hostname=host, port=22, username=USER, password=PASS,
                        timeout=20, look_for_keys=False, allow_agent=False)
        except Exception as exc:  # noqa: BLE001
            print(f"连接失败: {exc}")
            continue
        for name, cmd in CHECKS:
            _, out, err = cli.exec_command(cmd, timeout=120)
            text = (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()
            print(f"--- {name} ---")
            print(text)
        cli.close()


if __name__ == "__main__":
    sys.exit(main())
