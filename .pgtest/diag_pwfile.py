# -*- coding: utf-8 -*-
"""定位 bootstrap 密码认证失败：查看 initdb 调用参数与 Patroni initdb 实现。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=60):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    out.channel.recv_exit_status()
    return (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== journal 中 initdb / pwfile 相关 ==")
print(run("journalctl -u patroni --no-pager 2>&1 | grep -iE 'initdb|pwfile|superuser|password' | tail -15") or "(无)")
print("\n== Patroni initdb.py 中 pwfile 逻辑 ==")
print(run("grep -n -A4 -B4 'pwfile' /usr/local/lib/python3.12/site-packages/patroni/postgresql/initdb.py 2>/dev/null") or "(未找到)")
print("\n== 残留数据目录 ==")
print(run("ls -d /pgdb/data.failed 2>/dev/null && ls /pgdb/data.failed | head -5; ls /pgdb 2>/dev/null"))
print("\n== patroni.yml authentication 段 ==")
print(run("sed -n '/^postgresql:/,/^tags:/p' /etc/patroni/patroni.yml 2>/dev/null | head -30"))
cli.close()
