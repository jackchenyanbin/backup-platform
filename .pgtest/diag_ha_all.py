# -*- coding: utf-8 -*-
"""诊断 HA 集群：三节点 patroni/postgres 状态与日志。"""
import paramiko

HOSTS = ["192.168.100.134", "192.168.100.135", "192.168.100.136"]
for host in HOSTS:
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(host, 22, "root", "123456", timeout=20,
                look_for_keys=False, allow_agent=False)

    def run(cmd, timeout=60):
        _, out, err = cli.exec_command(cmd, timeout=timeout)
        out.channel.recv_exit_status()
        return (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()

    print(f"########## {host} ##########")
    print(run("systemctl is-active patroni postgres etcd 2>&1; ps -ef | grep -E '[p]atroni|[p]ostgres' | head -5"))
    print("-- patroni journal (25行) --")
    print(run("journalctl -u patroni -n 25 --no-pager 2>&1"))
    print("-- 数据目录 --")
    print(run("ls -A /pgdb/data 2>/dev/null | head -5; du -sh /pgdb/data 2>/dev/null"))
    cli.close()
    print()
