# -*- coding: utf-8 -*-
"""诊断 .134 etcd 启动失败。"""
import paramiko

cli = paramiko.SSHClient()
cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
cli.connect("192.168.100.134", 22, "root", "123456", timeout=20,
            look_for_keys=False, allow_agent=False)


def run(cmd, timeout=120):
    _, out, err = cli.exec_command(cmd, timeout=timeout)
    code = out.channel.recv_exit_status()
    return code, (out.read().decode("utf-8", "ignore") + err.read().decode("utf-8", "ignore")).strip()


print("== systemctl status etcd ==")
print(run("systemctl status etcd --no-pager -l 2>&1 | head -20")[1])
print("\n== journalctl -u etcd (最后30行) ==")
print(run("journalctl -u etcd --no-pager -n 30 2>&1")[1])
print("\n== unit 文件 ==")
print(run("cat /usr/lib/systemd/system/etcd.service")[1])
cli.close()
