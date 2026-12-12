# -*- coding: utf-8 -*-
"""环境探测脚本（第三轮，仅 192.168.100.134）：dnf --skip-broken、locale、pip PEP668、patroni 可装性"""
import paramiko

HOST = "192.168.100.134"
USER = "root"
PASS = "123456"

CHECKS = [
    ("SKIPBROKEN", "dnf install -y --skip-broken python python-devel uuid-devel nosuchpkg-xyz 2>&1 | tail -6; echo EXIT=$?"),
    ("LOCALE", "locale -a 2>/dev/null | grep -i -E '^(en_US|C)\\.' | head -5"),
    ("MAKEDEPS", "rpm -q gcc make perl-ExtUtils-Embed readline-devel zlib-devel openssl-devel libxml2-devel libxslt-devel libicu-devel bison flex 2>&1 | sed 's/^/ /'"),
    ("PIPX", "dnf -q install -y python3-pip >/dev/null 2>&1; python3 -m pip --version"),
    ("PEP668", "ls /usr/lib/python3.12/EXTERNALLY-MANAGED 2>&1; python3 -m pip install --dry-run --no-deps psycopg2-binary 2>&1 | tail -5"),
    ("PATRONI_DRY", "python3 -m pip download --no-deps -d /tmp/pdl 'patroni[etcd]' 2>&1 | tail -3; rm -rf /tmp/pdl"),
    ("GRADE", "curl -s -m 10 -o /dev/null -w 'huawei:%{http_code} tsinghua:%{http_code}\\n' https://mirrors.huaweicloud.com/etcd/ ; "
              "curl -s -m 10 -o /dev/null -w 'tsinghua_pypi:%{http_code}\\n' https://pypi.tuna.tsinghua.edu.cn/simple/"),
]


def main():
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(hostname=HOST, port=22, username=USER, password=PASS,
                timeout=20, look_for_keys=False, allow_agent=False)
    for name, cmd in CHECKS:
        _, out, err = cli.exec_command(cmd, timeout=300)
        text = (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()
        print(f"--- {name} ---")
        print(text)
    cli.close()


if __name__ == "__main__":
    main()
