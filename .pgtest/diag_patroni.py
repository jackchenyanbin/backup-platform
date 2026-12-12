# -*- coding: utf-8 -*-
"""诊断 .134 Patroni 启动后 PG 未初始化。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=120):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    out.channel.recv_exit_status()
    return (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== patroni 状态 ==")
print(run("systemctl is-active patroni; ps -ef | grep -E '[p]atroni|[p]ostgres' | head -8"))
print("\n== journalctl -u patroni (最后40行) ==")
print(run("journalctl -u patroni -n 40 --no-pager 2>&1"))
print("\n== 数据目录 ==")
print(run("ls -la /pgdb/data 2>/dev/null | head -10; ls -ld /pgdb /pgdb/data 2>/dev/null"))
cli.close()
