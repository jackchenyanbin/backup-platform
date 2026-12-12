# -*- coding: utf-8 -*-
"""环境探测脚本（第二轮）：ISO 挂载、包管理器、pip、passwd --stdin、外网源可用性"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
USER = "root"
PASS = "123456"

CHECKS = [
    ("MNT", "mount | grep -E ' /mnt| /media' ; ls /mnt 2>/dev/null | head -20"),
    ("ISOREPO", "ls /mnt/BaseOS /mnt/AppStream 2>&1 | head -12"),
    ("PKGMGR", "which yum dnf; yum --version 2>&1 | head -2"),
    ("PIP", "python3 -m pip --version 2>&1 | head -2; dnf -q list --available python3-pip 2>&1 | tail -2"),
    ("PASSWD", "passwd --help 2>&1 | grep -c 'stdin'; rpm -q shadow-utils"),
    ("DEPCHK", "rpm -q zlib-devel libaio cmake gcc gcc-c++ readline-devel perl bison flex libyaml net-tools expect "
               "openssl-devel ncurses-devel python3-devel openldap pam systemtap-sdt-devel perl-ExtUtils-Embed "
               "libxml2-devel libxslt-devel libuuid-devel 2>&1 | grep -c 'not installed'"),
    ("AVAIL", "for p in python python-devel uuid-devel readline lz4 wget expect; do printf '%s=' $p; "
              "dnf -q list --available $p 2>/dev/null | grep -c \"^$p\\.\" ; done"),
    ("HUAWEI", "curl -s -m 10 -o /dev/null -w 'etcd:%{http_code} ' "
               "https://mirrors.huaweicloud.com/etcd/v3.5.12/etcd-v3.5.12-linux-amd64.tar.gz; "
               "curl -s -m 10 -o /dev/null -w 'pgsrc:%{http_code}' https://ftp.postgresql.org/pub/source/v16.4/postgresql-16.4.tar.gz; echo"),
    ("PG16VER", "curl -s -m 10 https://ftp.postgresql.org/pub/source/ 2>/dev/null | grep -o 'v16\\.[0-9]*' | sort -V | tail -3"),
]


def main():
    for host in HOSTS:
        print("=" * 70)
        print(f"### {host}")
        print("=" * 70)
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        cli.connect(hostname=host, port=22, username=USER, password=PASS,
                    timeout=20, look_for_keys=False, allow_agent=False)
        for name, cmd in CHECKS:
            _, out, err = cli.exec_command(cmd, timeout=180)
            text = (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()
            print(f"--- {name} ---")
            print(text)
        cli.close()


if __name__ == "__main__":
    main()
