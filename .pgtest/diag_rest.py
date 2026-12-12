# -*- coding: utf-8 -*-
"""查看 .134 Patroni REST API 与日志。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=60):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    out.channel.recv_exit_status()
    return (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== REST API 原文 ==")
print(run("curl -s -m 3 http://127.0.0.1:8008/; echo; curl -s -m 3 http://127.0.0.1:8008/patroni; echo"))
print("\n== 进程 ==")
print(run("systemctl is-active patroni postgres; ps -ef | grep -E '[p]atroni|[p]ostgres:' | head -6"))
print("\n== journal 最后 25 行 ==")
print(run("journalctl -u patroni -n 25 --no-pager 2>&1"))
cli.close()
