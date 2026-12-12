# -*- coding: utf-8 -*-
"""查看 bootstrap.py 中 initdb 的认证/密码处理细节。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)
F = "/usr/local/lib/python3.12/site-packages/patroni/postgresql/bootstrap.py"


def run(cmd, timeout=60):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    out.channel.recv_exit_status()
    return (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print(run(f"sed -n '95,150p' {F}"))
cli.close()
